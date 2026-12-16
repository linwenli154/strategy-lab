"""Portable Day 23 exports from one authorized, versioned report.

No project, uploads, chat logs or credentials enter this adapter. Each writer
walks the same ordered blocks. The data table remains available even if a
reader does not support embedded Word charts or Markdown extensions.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from io import BytesIO
from math import isfinite
import re
from threading import RLock
import unicodedata

from reporting import FONT_PATH, _embed_docx_font, redact, safe_url

_INK = '163256'
_BLUE = '1556AD'
_PLOT = ('2364B5', '00867B', 'CC7324')
_FONT = 'Noto Sans SC'
_PDF_LOCK = RLock()  # ReportLab's TTFont subsets and registry are shared across threads.


def _text(value):
    # Filter disallowed XML code points once, before any of the writers runs.
    return (
        re.sub(r'[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]', '', redact(value))
        .replace('\r\n', '\n')
        .replace('\r', '\n')
    )


def _url(value):
    url = safe_url(value)
    if not url or re.search(r'[<>"\s\\\x00-\x1f]', url) or _text(url) != url:
        return ''
    return url


@dataclass(frozen=True)
class _Block:
    kind: str
    text: str = ''
    rows: tuple = ()
    url: str = ''


def _table(cols, rows):
    """For wide tables repeat the row label alongside each group of columns."""
    lines = [tuple(map(_text, row)) for row in [cols, *rows]]
    width = max(map(len, lines), default=0)
    if not width:
        return
    if not lines[0]:
        lines[0] = tuple(f'列 {i+1}' for i in range(width))
    for start in range(1, max(width, 2), 5):
        keep = (0, *range(start, min(start + 5, width)))
        yield _Block('table', rows=tuple(tuple(r[i] if i < len(r) else '' for i in keep) for r in lines))


def _plots(doc):
    chart = doc.get('chart') or {}
    series = chart.get('series') or {}
    labels = chart.get('labels') or []
    if not labels and not series:
        return
    if not labels or not series or any(len(v) != len(labels) for v in series.values()):
        raise ValueError('图表标签和数据不一致，请核对后导出。')
    try:
        if not all(isfinite(float(x)) for col in series.values() for x in col):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError('图表数值无效，请核对后导出。') from None
    cols = ('项目', *map(_text, series))
    data = tuple(zip(map(_text, labels), *(map(_text, v) for v in series.values())))
    caption = _text(chart.get('source')).strip() or {
        'capacity': '根据本版虚构项目的年度现金流假设计算。',
        'changhong': '依据合并报表 [S1][S2][S3] 计算。',
        'dinggu': '依据年度报告产品分类数据 [S1]。单位为万元。',
        'xiaomi': '依据年度业绩分部数据 [S1] 计算。单位为亿元。',
    }.get(doc.get('code'), '数值详见下表。')
    title = _text(chart.get('title')) or '指标对比'
    for i in range(0, len(labels), 8):
        for j in range(1, len(cols), 3):
            rows = tuple((r[0], *r[j : j + 3]) for r in (cols, *data[i : i + 8]))
            yield _Block('heading', title)
            yield _Block('plot', caption, rows)
            yield _Block('note', caption)
            yield _Block('table', rows=rows)


def _blocks(doc):
    yield _Block('title', _text(doc.get('title')) or '研究报告')
    for keys in [('subject', 'period'), ('edition', 'status')]:
        text = '　/　'.join(_text(doc[k]) for k in keys if doc.get(k))
        if text:
            yield _Block('meta', text)
    boundary = _text(doc.get('boundary'))
    if not boundary:
        boundary = {
            'xiaomi': '公开资料案例，未执行实时研究或模型会签。',
            'dinggu': '公开资料案例，未执行实时研究或模型会签。',
            'changhong': '公开资料案例，未执行实时研究或模型会签。',
            'capacity': '虚构项目，全部参数均为演示假设，未执行实时研究或模型会签。',
        }.get(doc.get('code'), '结论以本版所列材料与假设为限。')
    yield _Block('note', '研究边界　' + boundary)
    if doc.get('question'):
        yield _Block('question', _text(doc['question']))
    if doc.get('summary'):
        yield _Block('body', _text(doc['summary']))
    if doc.get('kpis'):
        yield from _table(('指标', '结果', '口径'), doc['kpis'])
    yield from _plots(doc)
    for s in doc.get('sections') or ():
        if s.get('title'):
            yield _Block('heading', _text(s['title']))
        if s.get('body'):
            yield _Block('body', _text(s['body']))
        yield from _table(s.get('columns') or (), s.get('rows') or ())
        if s.get('note'):
            yield _Block('note', _text(s['note']))
    if doc.get('author_note'):
        yield _Block('heading', '分析师个人观点')
        yield _Block('body', _text(doc['author_note']))
    if doc.get('checks'):
        yield _Block('heading', '计算底稿')
        yield from _table(('项目', '代入与公式', '结果'), doc['checks'])
    if doc.get('gaps'):
        yield _Block('heading', '下一步要核对的资料')
        for gap in doc['gaps']:
            yield _Block('gap', _text(gap))
    if doc.get('sources'):
        yield _Block('heading', '原始资料')
    for i, source in enumerate(doc.get('sources') or (), 1):
        ref = _text(source.get('id') or f'S{i}')
        title = _text(source.get('title')) or '资料'
        yield _Block('reference', f'[{ref}] {title}', url=_url(source.get('url')))
        for key in ('locator', 'excerpt'):
            if source.get(key):
                yield _Block('note', _text(source[key]))


def _measure(s):
    return sum(2 if unicodedata.east_asian_width(x) in 'WF' else 1 for x in s)


def _layout(rows):
    if rows[0] == ('项目', '代入与公式', '结果'):
        return (0.235, 0.54, 0.225), (False, False, True)
    widths, align = [], []
    for j, column in enumerate(zip(*rows)):
        vals = [v for v in column[1:] if v]
        numbers = (
            j > 0 and bool(vals) and all(re.match(r'^[+−(\d.\-—]', v) and _measure(v) <= 20 for v in vals)
        )
        align.append(numbers)
        desired = max(map(_measure, column))
        widths.append(max(10, min(32 if len(column) > 1 else 16, desired + 1)))
    # Reserve room for labels and amounts before giving extra space to prose.
    total = sum(widths)
    return tuple(n / total for n in widths), align


def _range(rows):
    data = [float(v) for row in rows[1:] for v in row[1:]]
    lo, hi = min(0, *data), max(0, *data)
    return (lo, hi) if lo < hi else (0, 1)


def _section_ends(blocks):
    """Keep short sections together. Let genuinely long ones wrap normally."""
    starts = [i for i, b in enumerate(blocks) if b.kind == 'heading'] + [len(blocks)]
    for start, end in zip(starts, starts[1:]):
        group = blocks[start:end]
        if (
            len(group) <= 24
            and sum(len(b.rows) for b in group) <= 16
            and sum(_measure(b.text) + sum(_measure(v) for row in b.rows for v in row) for b in group) < 1650
        ):
            yield start, end


def _md(blocks):
    def plain(s):
        # Do not let a user note insert HTML, external image URLs or headings.
        s = escape(s, quote=False).replace('\\', '\\\\')
        s = re.sub(r'([!\x60*_~|])', r'\\\1', s)
        s = re.sub(r'\](?=\()', r'\\]', s)
        return re.sub(r'^(\s*)(#|[-+](?=\s))', r'\1\\\2', s, flags=re.M).replace('\n', '  \n')

    out = []
    for block in blocks:
        kind, text, rows = block.kind, plain(block.text), block.rows
        if kind == 'table':
            lines = ['| ' + ' | '.join(plain(v).replace('  \n', '<br>') for v in row) + ' |' for row in rows]
            lines.insert(1, '| ' + ' | '.join('---:' if a else '---' for a in _layout(rows)[1]) + ' |')
            out.append('\n'.join(lines))
        elif kind == 'plot':
            lo, hi = _range(rows)
            x = lambda n: round(30 * (n - lo) / (hi - lo))
            zero = x(0)
            lines = ['~~~text']
            for row in rows[1:]:
                for label, v in zip(rows[0][1:], row[1:]):
                    a, b = sorted((zero, x(float(v))))
                    bar = ' ' * a + '█' * (b - a) + ' ' * (30 - b)
                    name = ' '.join((row[0] + ' ' + label + ' ' + v).replace('~', '～').split())
                    lines.append(bar[:zero] + '│' + bar[zero:] + '  ' + name)
            out.append('\n'.join([*lines, '~~~']))
        elif block.url:
            out.append(f'[{text}](<{block.url}>)')
        else:
            out.append({'title': '# ', 'heading': '## ', 'gap': '- '}.get(kind, '') + text)
    return ('\n\n'.join(out) + '\n').encode('utf-8')


def _pdf_plot(rows, width, font):
    from reportlab.graphics.shapes import Drawing, Rect, String, Line
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase.pdfmetrics import stringWidth

    def fit(s, room):
        if stringWidth(s, font, 9) <= room:
            return s
        return s[: max(1, int(room / 9) - 1)] + '…'

    lo, hi = _range(rows)
    left, right = 90, width - 74
    coord = lambda v: left + (right - left) * (v - lo) / (hi - lo)
    n = len(rows[0]) - 1
    step = n * 12 + 6
    height = step * (len(rows) - 1) + 24
    chart = Drawing(width, height)

    def label(x, y, text, color=_INK, anchor='start'):
        chart.add(
            String(x, y, text, fontName=font, fontSize=9, textAnchor=anchor, fillColor=HexColor('#' + color))
        )

    for i, c in enumerate(rows[0][1:]):
        x = i * width / n
        chart.add(Rect(x, height - 11, 7, 7, fillColor=HexColor('#' + _PLOT[i]), strokeColor=None))
        label(x + 12, height - 11, fit(c, width / n - 18))
    y = height - 20
    for row in rows[1:]:
        label(0, y - step / 2 - 2, fit(row[0], left - 5))
        for i, v in enumerate(row[1:]):
            a, b = sorted((coord(0), coord(float(v))))
            base = y - (i + 1) * 12
            chart.add(Rect(left, base, right - left, 8, fillColor=HexColor('#F0F4FA'), strokeColor=None))
            chart.add(Rect(a, base, b - a, 8, fillColor=HexColor('#' + _PLOT[i]), strokeColor=None))
            num = f'{float(v):,.2f}'
            label(width, base, num if len(num) <= 13 else f'{float(v):.3g}', _PLOT[i], 'end')
        y -= step
    chart.add(Line(coord(0), y + 5, coord(0), height - 19, strokeWidth=0.45, strokeColor=HexColor('#43576C')))
    return chart


def _pdf(blocks):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle, KeepTogether

    font = 'LabReportSC'
    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font, str(FONT_PATH)))
    out = BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        leftMargin=40,
        rightMargin=40,
        topMargin=49,
        bottomMargin=43,
        title=blocks[0].text,
        author='Strategy Lab',
    )
    width = doc.width - 12
    color = lambda s: colors.HexColor('#' + s)

    def style(size, leading, ink=_INK, before=0, after=6, keep=False, right=False):
        return ParagraphStyle(
            'report',
            fontName=font,
            fontSize=size,
            leading=leading,
            wordWrap='CJK',
            textColor=color(ink),
            spaceAfter=after,
            spaceBefore=before,
            keepWithNext=keep,
            alignment=2 if right else 0,
            allowWidows=0,
            allowOrphans=0,
        )

    styles = {
        'title': style(20, 27, before=4, after=10, keep=True),
        'meta': style(9, 13, _BLUE, after=3),
        'question': style(12, 18, _BLUE, before=4, keep=True),
        'heading': style(14, 20, before=11, after=7, keep=True),
        'body': style(10.5, 16),
        'note': style(9, 13.5, '455C75', before=1, after=5),
        'gap': style(10, 15, after=4),
        'reference': style(10.5, 16, _BLUE, before=4, keep=True),
    }

    def para(s):
        return escape(s, quote=False).replace('\n', '<br/>')

    flow, offsets = [], []
    for block in blocks:
        offsets.append(len(flow))
        kind, rows = block.kind, block.rows
        if kind == 'table':
            widths, align = _layout(rows)
            cell = {
                (head, right): style(9, 13, 'FFFFFF' if head else _INK, after=0, right=right)
                for head in (True, False)
                for right in (True, False)
            }
            data = [
                [Paragraph(para(v), cell[i == 0, align[j]]) for j, v in enumerate(r)]
                for i, r in enumerate(rows)
            ]
            table = LongTable(
                data, colWidths=[width * s for s in widths], repeatRows=1, splitInRow=1, hAlign='LEFT'
            )
            table.setStyle(
                TableStyle(
                    [
                        ('BACKGROUND', (0, 0), (-1, 0), color(_INK)),
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, color('F1F6FC')]),
                        ('LINEBELOW', (0, 0), (-1, -1), 0.3, color('D6E1EE')),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ]
                )
            )
            flow.extend([table, Spacer(1, 5)])
        elif kind == 'plot':
            chart = _pdf_plot(rows, width, font)
            flow.append(chart)
        else:
            text = para(block.text)
            if block.url:
                text = f'<link href="{escape(block.url,quote=True)}">{text}</link>'
            if kind == 'gap':
                text = '•　' + text
            flow.append(Paragraph(text, styles[kind]))
    offsets.append(len(flow))
    for start, end in reversed(list(_section_ends(blocks))):
        bounds = slice(offsets[start], offsets[end])
        flow[bounds] = [KeepTogether(flow[bounds])]

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(color(_INK))
        canvas.setFont(font, 10)
        canvas.drawString(46, A4[1] - 31, 'STRATEGY LAB')
        canvas.setStrokeColor(color('CBD9E8'))
        canvas.setLineWidth(0.5)
        canvas.line(46, A4[1] - 39, A4[0] - 46, A4[1] - 39)
        canvas.setFillColor(color('506883'))
        canvas.setFont(font, 8.5)
        canvas.drawRightString(A4[0] - 46, 26, f'第 {doc.page} 页')
        canvas.restoreState()

    doc.build(flow, onFirstPage=page, onLaterPages=page)
    return out.getvalue()


def _word_chart(document, block, caption, width):
    """Native chart and an embedded workbook. Neither has a live external data connection."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT, CONTENT_TYPE as CT
    from docx.opc.part import Part
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    from openpyxl import Workbook
    from openpyxl.chart import BarChart
    from openpyxl.chart.data_source import (
        NumVal,
        StrVal,
        NumData,
        StrData,
        NumDataSource,
        AxDataSource,
        StrRef,
        NumRef,
    )
    from openpyxl.chart.series import Series, SeriesLabel
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.text import CharacterProperties, Font as ChartFont, Paragraph, ParagraphProperties
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.xml.functions import tostring
    from lxml import etree

    sheetfile = Workbook()
    sheet = sheetfile.active
    sheet.title = 'Data'
    data = block.rows
    cols = list(zip(*data))
    for j, col in enumerate(cols, 1):
        sheet.column_dimensions[get_column_letter(j)].width = min(60, max(18, max(map(_measure, col)) + 4))
        for i, v in enumerate(col, 1):
            c = sheet.cell(i, j)
            c.font = Font(name=_FONT, size=11, bold=i == 1)
            if i == 1 or j == 1:
                c.value = v
                c.data_type = 's'  # Treat every user label, including "=...", as literal text.
                c.alignment = Alignment(horizontal='center' if i == 1 else 'left')
            else:
                c.value = float(v)
                c.number_format = '#,##0.00'
    for i, desc in enumerate((caption, block.text), len(data) + 2):
        c = sheet.cell(i, 1)
        c.value = desc
        c.data_type = 's'
        c.font = Font(name=_FONT, size=10)
    book = BytesIO()
    sheetfile.save(book)
    chart = BarChart()
    chart.type = 'col'
    chart.roundedCorners = False
    chart.gapWidth = 70
    chart.x_axis.tickLblPos = chart.y_axis.tickLblPos = 'low'
    chart.x_axis.axPos = 'b'
    chart.y_axis.axPos = 'l'
    chart.y_axis.numFmt = '#,##0.00'
    if len(cols) == 2:
        chart.legend = None
    else:
        chart.legend.position = 'b'
    face = ChartFont(typeface=_FONT)
    text = CharacterProperties(sz=900, latin=face, ea=face, solidFill=_INK)
    for axis in (chart.x_axis, chart.y_axis, chart.legend):
        if axis is not None:
            axis.txPr = RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=text), endParaRPr=text)])
    for obj in (chart, chart.plot_area):
        shape = GraphicalProperties(noFill=True)
        shape.line.noFill = True
        if obj is chart:
            chart.graphical_properties = shape
        else:
            obj.spPr = shape
    grid = GraphicalProperties()
    grid.line.solidFill = 'DFE7F0'
    chart.y_axis.majorGridlines.spPr = grid

    def strings(values, ref):
        cache = StrData(ptCount=len(values), pt=[StrVal(idx=i, v=v) for i, v in enumerate(values)])
        return StrRef(f='Data!' + ref, strCache=cache)

    for j, col in enumerate(cols[1:], 2):
        letter = get_column_letter(j)
        labels = AxDataSource(strRef=strings(cols[0][1:], f'$A$2:$A${len(data)}'))
        cache = NumData(
            formatCode='#,##0.00',
            ptCount=len(col) - 1,
            pt=[NumVal(idx=i, v=float(v)) for i, v in enumerate(col[1:])],
        )
        values = NumDataSource(numRef=NumRef(f=f'Data!${letter}$2:${letter}${len(data)}', numCache=cache))
        series = Series(
            tx=SeriesLabel(strRef=strings(col[:1], f'${letter}$1')),
            cat=labels,
            val=values,
            invertIfNegative=False,
        )
        series.graphicalProperties.solidFill = _PLOT[j - 2]
        series.graphicalProperties.line.noFill = True
        chart.series.append(series)
    package = document.part.package
    n = document.part.next_id
    target = Part(package.next_partname('/word/charts/chart%d.xml'), CT.DML_CHART, package=package)
    embedded = Part(
        package.next_partname('/word/embeddings/data%d.xlsx'), CT.SML_SHEET, book.getvalue(), package
    )
    relation = target.relate_to(embedded, RT.PACKAGE)
    root = etree.fromstring(tostring(chart._write()))
    external = etree.SubElement(root, qn('c:externalData'))
    external.set(qn('r:id'), relation)
    etree.SubElement(external, qn('c:autoUpdate'), val='0')
    target._blob = etree.tostring(root, encoding='UTF-8', xml_declaration=True, standalone=True)
    ref = document.part.relate_to(target, RT.CHART)
    drawing = OxmlElement('w:drawing')
    inline = etree.SubElement(drawing, qn('wp:inline'))
    etree.SubElement(inline, qn('wp:extent'), cx=str(width), cy=str(Pt(152)))
    etree.SubElement(inline, qn('wp:docPr'), id=str(n), name=f'Chart {n}', descr=caption)
    graphic = etree.SubElement(inline, qn('a:graphic'))
    chart_data = etree.SubElement(graphic, qn('a:graphicData'), uri=etree.QName(qn('c:chart')).namespace)
    etree.SubElement(chart_data, qn('c:chart')).set(qn('r:id'), ref)
    p = document.add_paragraph()
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.line_spacing = 1
    p.add_run()._r.append(drawing)


def _word(blocks):
    from docx import Document
    from docx.shared import Mm, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    doc = Document()
    doc.core_properties.author = 'Strategy Lab'
    doc.core_properties.title = blocks[0].text[:240]
    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.left_margin = section.right_margin = Mm(17)
    section.top_margin = section.bottom_margin = Mm(19)
    section.header_distance = section.footer_distance = Mm(9)
    width = section.page_width - section.left_margin - section.right_margin
    for name, size in [
        ('Normal', 10.5),
        ('Title', 19),
        ('Heading 1', 14),
        ('List Bullet', 10.5),
        ('Header', 9),
        ('Footer', 9),
    ]:
        style = doc.styles[name]
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        fonts.attrib.clear()
        style.font.name = _FONT
        fonts.set(qn('w:eastAsia'), _FONT)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(_INK)
        style.paragraph_format.line_spacing = 1.1
        style.paragraph_format.space_before = Pt(10 if name == 'Heading 1' else 0)
        style.paragraph_format.space_after = Pt(5)
        if name in ('Heading 1', 'Title'):
            style.paragraph_format.keep_with_next = True
            style.font.bold = True
    for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr/w:bottom'):
        border.set(qn('w:val'), 'nil')
    section.header.paragraphs[0].add_run('STRATEGY LAB').bold = True
    footer = section.footer.paragraphs[0]
    footer.alignment = 2
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    keep = {i for start, end in _section_ends(blocks) for i in range(start, end - 1)}
    for i, b in enumerate(blocks):
        if b.kind == 'plot':
            _word_chart(doc, b, blocks[i - 1].text, width)
            continue
        if b.kind == 'table':
            fractions, align = _layout(b.rows)
            table = doc.add_table(rows=0, cols=len(fractions))
            table.autofit = False
            for j, fraction in enumerate(fractions):
                table.columns[j].width = int(width * fraction)
            for k, raw in enumerate(b.rows):
                row = table.add_row()
                props = row._tr.get_or_add_trPr()
                if k == 0:
                    props.append(OxmlElement('w:tblHeader'))
                if max(map(_measure, raw)) < 400:
                    props.append(OxmlElement('w:cantSplit'))
                for j, (cell, v) in enumerate(zip(row.cells, raw)):
                    cell.width = int(width * fractions[j])
                    shade = OxmlElement('w:shd')
                    shade.set(qn('w:fill'), _INK if k == 0 else 'F0F5FB' if k % 2 else 'FAFCFE')
                    cell._tc.get_or_add_tcPr().append(shade)
                    p = cell.paragraphs[0]
                    p.alignment = 2 if align[j] else 0
                    p.paragraph_format.space_before = Pt(3)
                    p.paragraph_format.space_after = Pt(3)
                    p.paragraph_format.keep_with_next = k == 0 or (i in keep and len(b.rows) <= 12)
                    r = p.add_run(v)
                    r.font.size = Pt(9)
                    if k == 0:
                        r.font.color.rgb = RGBColor.from_string('FFFFFF')
                        r.bold = True
            continue
        p = doc.add_paragraph(
            style={'title': 'Title', 'heading': 'Heading 1', 'gap': 'List Bullet'}.get(b.kind, 'Normal')
        )
        r = p.add_run(b.text)
        if i in keep:
            p.paragraph_format.keep_with_next = True
        if b.kind in ('question', 'reference'):
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(5)
            r.bold = True
            r.font.color.rgb = RGBColor.from_string(_BLUE)
        if b.kind in ('meta', 'note'):
            r.font.size = Pt(9)
            r.font.color.rgb = RGBColor.from_string(_BLUE if b.kind == 'meta' else '465976')
            p.paragraph_format.space_after = Pt(3)
            if i and blocks[i - 1].kind == 'table':
                p.paragraph_format.space_before = Pt(4)
        if b.url:
            link = OxmlElement('w:hyperlink')
            link.set(qn('r:id'), p.part.relate_to(b.url, RT.HYPERLINK, is_external=True))
            link.append(r._r)
            p._p.append(link)
    stream = BytesIO()
    doc.save(stream)
    return _embed_docx_font(stream.getvalue())


def build(doc, fmt):
    """Serialize a single authorized report snapshot without contacting any service."""
    blocks = tuple(_blocks(doc))
    if fmt == 'pdf':
        with _PDF_LOCK:
            return _pdf(blocks)
    if fmt == 'docx':
        return _word(blocks)
    if fmt == 'md':
        return _md(blocks)
    raise ValueError('请选择 PDF、Word 或 Markdown。')
