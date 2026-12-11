"""Parse real in-memory files and verify calculations; no model mocks/results."""
from io import BytesIO
import json
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas

from local_materials import MAX_BYTES, MAX_CONTEXT_CHARS, MAX_ROWS, MAX_TEXT_CHARS, parse_material, prepare_material_context


def workbook_bytes():
    workbook=Workbook(); sheet=workbook.active; sheet.title='销售'
    sheet.append(['项目','金额','数量','公式'])
    sheet.append(['A',100,2,'=B2*C2'])
    sheet.append(['B',200,None,None])
    other=workbook.create_sheet('其他'); other.append(['人数']); other.append([7])
    output=BytesIO(); workbook.save(output); workbook.close()
    return output.getvalue()


def docx_bytes(xml=None):
    body=xml or b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Actual uploaded paragraph.</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Revenue 123</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'
    output=BytesIO()
    with ZipFile(output,'w',ZIP_DEFLATED) as archive: archive.writestr('word/document.xml',body)
    return output.getvalue()


def pdf_bytes():
    output=BytesIO(); canvas=Canvas(output)
    canvas.drawString(40,700,'Revenue 123; operating margin 10 percent.')
    canvas.showPage(); canvas.drawString(40,700,'Second page actual uploaded content.')
    canvas.save(); return output.getvalue()


def test_csv_actual_counts_missing_and_numeric_statistics():
    raw='项目,金额,数量,比例\nA,100,2,10%\nB,200,,20%\nC,,6,\n'.encode()
    result=parse_material(raw,'销售.csv')
    summary=result['summary']
    assert result['kind']=='csv' and summary['rows']==3 and summary['columns']==4
    assert summary['missing_cells']==3
    assert summary['numeric_stats']['金额']=={'count':2,'sum':300.0,'min':100.0,'max':200.0,'mean':150.0,'median':150.0}
    assert summary['numeric_stats']['数量']['mean']==4
    assert '比例' not in summary['numeric_stats']
    assert 'A,100,2,10%' in result['text']
    assert len(result['fingerprint'])==64


def test_csv_header_disambiguation_and_encoding_preserve_actual_data():
    material=parse_material('金额,金额,\n1,2,3\n'.encode('gb18030'),'../资料.csv')
    assert material['name']=='资料.csv'
    assert material['summary']['column_names']==['金额','金额_2','未命名列3']
    assert material['summary']['encoding']=='gb18030'
    assert any('重复列名' in warning for warning in material['warnings'])
    semicolon=parse_material(b'item;amount\nA;12\nB;18\n','localized.csv')
    assert semicolon['summary']['numeric_stats']['amount']['sum']==30
    assert semicolon['summary']['delimiter']==';'


def test_xlsx_actual_sheet_and_uncached_formula_are_not_zero():
    material=parse_material(workbook_bytes(),'销售.xlsx')
    summary=material['summary']
    assert summary['sheet']=='销售' and summary['rows']==2
    assert summary['numeric_stats']['金额']['sum']==300
    assert summary['formula_cells']==summary['uncached_formulas']==1
    assert '公式' not in summary['numeric_stats']
    assert any('没有缓存' in warning for warning in material['warnings'])
    assert parse_material(workbook_bytes(),'销售.xlsx',sheet='其他')['summary']['numeric_stats']['人数']['sum']==7
    with pytest.raises(ValueError,match='不存在'): parse_material(workbook_bytes(),'销售.xlsx',sheet='不存在')


def test_xlsx_cached_formula_and_missing_dimension_metadata():
    output=BytesIO()
    with ZipFile(BytesIO(workbook_bytes())) as source, ZipFile(output,'w',ZIP_DEFLATED) as target:
        for item in source.infolist():
            body=source.read(item)
            if item.filename=='xl/worksheets/sheet1.xml':
                import re
                body=re.sub(br'<dimension[^>]*/>',b'',body)
                body=body.replace(b'<f>B2*C2</f><v></v>',b'<f>B2*C2</f><v>200</v>')
            target.writestr(item,body)
    result=parse_material(output.getvalue(),'cached.xlsx')
    assert result['summary']['columns']==4
    assert result['summary']['numeric_stats']['公式']['sum']==200
    assert result['summary']['uncached_formulas']==0


@pytest.mark.parametrize('name',['notes.txt','notes.md'])
def test_text_and_markdown_are_bounded_unverified_user_materials(name):
    material=parse_material(('真实上传文字\n'*5000).encode(),name)
    assert len(material['text'])==MAX_TEXT_CHARS
    assert material['summary']['truncated']
    assert any('截断' in warning for warning in material['warnings'])
    assert '未调用 AI' in material['summary']['description']


def test_docx_actual_xml_paragraphs_and_table_text():
    material=parse_material(docx_bytes(),'report.docx')
    assert 'Actual uploaded paragraph.' in material['text']
    assert 'Revenue 123' in material['text']
    assert material['summary']['paragraphs_read']==2
    assert material['summary']['tables']==1


def test_pdf_actual_text_and_pages_and_scan_without_ocr():
    material=parse_material(pdf_bytes(),'report.pdf')
    assert 'Revenue 123' in material['text'] and 'Second page' in material['text']
    assert material['summary']['pages']==material['summary']['pages_read']==2
    output=BytesIO(); writer=PdfWriter(); writer.add_blank_page(width=200,height=200); writer.write(output)
    with pytest.raises(ValueError,match='OCR'): parse_material(output.getvalue(),'scan.pdf')


def test_password_protected_pdf_rejected():
    output=BytesIO(); writer=PdfWriter(); writer.add_blank_page(width=200,height=200); writer.encrypt('private-pass'); writer.write(output)
    with pytest.raises(ValueError,match='密码保护'): parse_material(output.getvalue(),'locked.pdf')


@pytest.mark.parametrize('raw,name',[(b'', 'empty.txt'), (b'anything','unknown.exe'), (b'broken zip','bad.xlsx'), (b'bad pdf','bad.pdf')])
def test_invalid_files_fail_with_safe_value_error(raw,name):
    with pytest.raises(ValueError): parse_material(raw,name)


def test_size_zip_bomb_entities_and_unsafe_paths_are_rejected():
    with pytest.raises(ValueError,match='10 MB'): parse_material(b'x'*(MAX_BYTES+1),'huge.txt')
    output=BytesIO()
    with ZipFile(output,'w',ZIP_DEFLATED) as archive: archive.writestr('word/document.xml',b'x'*(3*1024*1024))
    with pytest.raises(ValueError,match='压缩比例'): parse_material(output.getvalue(),'bomb.docx')
    output=BytesIO()
    with ZipFile(output,'w') as archive: archive.writestr('../outside',b'bad')
    with pytest.raises(ValueError,match='不安全路径'): parse_material(output.getvalue(),'unsafe.docx')
    xml=b'<!DOCTYPE x [<!ENTITY x "secret">]><x>&x;</x>'
    with pytest.raises(ValueError,match='实体'): parse_material(docx_bytes(xml),'entity.docx')


def test_rows_and_overflow_have_explicit_limits_and_finite_json():
    material=parse_material(('amount\n'+'1\n'*(MAX_ROWS+3)).encode(),'many.csv')
    assert material['summary']['rows']==MAX_ROWS and material['summary']['row_limit_reached']
    assert material['summary']['numeric_stats']['amount']['sum']==MAX_ROWS
    huge=parse_material(b'amount\n1e308\n1e308\n','large.csv')
    assert huge['summary']['numeric_stats']['amount']['sum'] is None
    json.dumps(huge,allow_nan=False)
    long_cell=parse_material(('notes\n'+'x'*3000+'\n').encode(),'long.csv')
    assert long_cell['summary']['truncated']
    assert any('单元格' in warning for warning in long_cell['warnings'])


def test_context_five_file_limit_bounded_total_and_no_mutation():
    originals=[parse_material(('文本'*MAX_TEXT_CHARS).encode(),f'file{i}.txt') for i in range(5)]
    before=json.dumps(originals,ensure_ascii=False)
    result=prepare_material_context(originals)
    assert len(result['materials'])==5
    assert len(json.dumps(result,ensure_ascii=False))<=MAX_CONTEXT_CHARS
    assert all(material['text'] for material in result['materials'])
    assert all('未经公开来源核验' in material['provenance'] for material in result['materials'])
    assert before==json.dumps(originals,ensure_ascii=False)
    with pytest.raises(ValueError,match='5'): prepare_material_context(originals+[originals[0]])
    assert prepare_material_context([])=={'materials':[],'warnings':[]}


def test_parsing_never_calls_model_network_or_writes_uploaded_contents():
    fixtures=[(b'field\n12\n','a.csv'),(workbook_bytes(),'a.xlsx'),(b'private text','a.txt'),(pdf_bytes(),'a.pdf'),(docx_bytes(),'a.docx')]
    with patch('providers.post_json',side_effect=AssertionError('model/network forbidden')), \
         patch('builtins.open',side_effect=AssertionError('filesystem writes forbidden')):
        for data,name in fixtures:
            result=parse_material(data,name)
            assert result['text']
