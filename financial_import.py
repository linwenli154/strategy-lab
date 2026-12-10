"""Local-only CSV/XLSX ingestion, mapping, templates and legacy CSV extraction."""
from io import BytesIO, StringIO
from pathlib import Path
import re
import zipfile

import pandas as pd
from analysis import analyze_financials, NUMERIC_FIELDS

MAX_BYTES = 10 * 1024 * 1024
FIELD_ALIASES = {
    '期间': ['报告期', '年度', '日期', 'period', 'year'],
    '营业收入': ['营收', '销售收入', 'revenue', 'sales'],
    '营业成本': ['销售成本', '成本', 'cost_of_sales', 'cogs'],
    '营业利润': ['经营利润', 'operating_profit'],
    '净利润': ['合并净利润', 'net_income', 'net_profit'],
    '归母净利润': ['归属于母公司股东的净利润'],
    '资产总额': ['总资产', 'assets', 'total_assets'],
    '负债总额': ['总负债', 'liabilities', 'total_liabilities'],
    '净资产': ['所有者权益', '股东权益', 'equity'],
    '经营现金流': ['经营活动现金流量净额', '经营性现金流', 'operating_cash_flow'],
    '资本开支': ['资本支出', 'capex'],
    '币种': ['currency'], '单位': ['unit', '金额单位'], '合并范围': ['scope', '报表口径'],
    '期间口径': ['basis', 'period_basis', '期间类型'], '企业': ['公司', 'company', 'entity'], '记录编号': ['record_id'],
}
ALL_FIELDS = ['期间'] + NUMERIC_FIELDS + ['币种', '单位', '合并范围', '期间口径', '企业', '记录编号']
METADATA_FIELDS = ['币种', '单位', '合并范围', '期间口径', '企业', '记录编号']


def _check(data, filename):
    if len(data) > MAX_BYTES:
        raise ValueError('文件超过 10 MB，请缩小后再上传。')
    if not data:
        raise ValueError('上传文件为空。')
    suffix = Path(filename).suffix.lower()
    if suffix not in {'.csv', '.xlsx'}:
        raise ValueError('仅支持 .csv 或 .xlsx 文件。')
    if suffix == '.xlsx':
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                if sum(z.file_size for z in archive.infolist()) > 60 * 1024 * 1024:
                    raise ValueError('Excel 解压后过大，请只保留需要的财务工作表。')
                if any(z.filename.endswith('vbaProject.bin') for z in archive.infolist()):
                    raise ValueError('不支持包含宏的 Excel 文件。')
        except zipfile.BadZipFile as exc:
            raise ValueError('Excel 文件无效，请另存为 .xlsx 后上传。') from exc
    return suffix


def upload_sheets(data, filename):
    if _check(data, filename) == '.csv':
        return []
    try:
        with pd.ExcelFile(BytesIO(data), engine='openpyxl') as book:
            return list(book.sheet_names)
    except Exception as exc:
        raise ValueError('无法读取 Excel 工作表，请检查文件是否损坏或有密码保护。') from exc


def suggest_mapping(columns):
    """Returns target field -> existing column; never invents columns."""
    columns = [str(c).strip() for c in columns]
    lower = {c.casefold(): c for c in columns}
    result = {}
    for field in ALL_FIELDS:
        if field in columns:
            result[field] = field
        else:
            for alias in FIELD_ALIASES.get(field, []):
                if alias.casefold() in lower:
                    result[field] = lower[alias.casefold()]
                    break
    return result


def _normalize_metadata(raw):
    """Never let an unmapped language alias hide currency/unit/entity conflicts."""
    result = raw.copy()
    result.columns = result.columns.astype(str).str.strip()
    if result.columns.duplicated().any():
        raise ValueError('存在重复列名，请确保每个字段只有一列。')
    renames = {}
    for field in METADATA_FIELDS:
        names = {name.casefold() for name in [field] + FIELD_ALIASES.get(field, [])}
        matches = [column for column in result.columns if column.casefold() in names]
        if len(matches) > 1:
            raise ValueError(f'{field}存在歧义别名列：' + '、'.join(matches) + '。请合并核对后仅保留一列。')
        if matches:
            renames[matches[0]] = field
    return result.rename(columns=renames), renames


def apply_mapping(raw, mapping):
    """Explicit numeric mapping, with mandatory normalization of metadata.

    ``mapping`` maps canonical target names to source columns. Unselected or
    explicitly skipped financial columns cannot silently participate in ratios.
    Currency, unit, period-basis and entity metadata remain compulsory checks.
    """
    normalized, renames = _normalize_metadata(raw)
    if any(target not in ALL_FIELDS for target in mapping):
        raise ValueError('字段映射包含不支持的目标字段。')
    chosen = {target: renames.get(source, source) for target, source in mapping.items()
              if source and source != '不映射'}
    if len(set(chosen.values())) != len(chosen):
        raise ValueError('同一原始列不能同时映射到多个财务字段。')
    missing = set(chosen.values()) - set(normalized.columns)
    if missing:
        raise ValueError('映射列不存在：' + '、'.join(sorted(missing)))
    for target in METADATA_FIELDS:
        if target in normalized and target in chosen and chosen[target] != target:
            raise ValueError(f'{target}已存在元数据列，不能通过映射覆盖；请先核对合并。')
    # Build only selected financial columns; preserve every normalized metadata
    # column even if an explicit mapping attempts to omit it.
    result = pd.DataFrame(index=normalized.index)
    for target, source in chosen.items():
        result[target] = normalized[source]
    for field in METADATA_FIELDS:
        if field in normalized:
            result[field] = normalized[field]
    for field in ['字段记录', 'source_fields']:
        if field in normalized:
            result[field] = normalized[field]
    return result


def read_upload(data, filename, sheet_name=0, mapping=None):
    suffix = _check(data, filename)
    try:
        if suffix == '.xlsx':
            # Detect duplicate headers before pandas can silently suffix them.
            from openpyxl import load_workbook
            book = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                worksheet = book.worksheets[sheet_name] if isinstance(sheet_name, int) else book[sheet_name]
                first_row = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
                headers = [str(c).strip() for c in first_row if c is not None]
                if len(headers) != len(set(headers)):
                    raise ValueError('存在重复列名，请确保每个字段只有一列。')
            finally:
                book.close()
            raw = pd.read_excel(BytesIO(data), sheet_name=sheet_name, engine='openpyxl', dtype=object, nrows=10001)
        else:
            try:
                text = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = data.decode('gb18030')
            # pandas mangles duplicate CSV headers; detect before parsing.
            import csv
            headers = next(csv.reader(StringIO(text)))
            headers = [str(c).strip() for c in headers]
            if len(headers) != len(set(headers)):
                raise ValueError('存在重复列名，请确保每个字段只有一列。')
            raw = pd.read_csv(StringIO(text), dtype=object, nrows=10001)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法读取文件，请检查格式、编码、工作表名称及密码保护。') from exc
    if raw.empty or len(raw) > 10000:
        raise ValueError('请提供 1–10,000 行数据。')
    raw.columns = raw.columns.astype(str).str.strip()
    if raw.columns.duplicated().any():
        raise ValueError('存在重复列名，请确保每个字段只有一列。')
    return apply_mapping(raw, mapping) if mapping is not None else _normalize_metadata(raw)[0]


def template_frame():
    return pd.DataFrame([
        {'期间': '2025', '企业': '请填写同一企业', '营业收入': 1000000, '营业成本': 600000, '营业利润': 150000, '净利润': 112500,
         '销售费用': 100000, '管理费用': 80000, '研发费用': 60000, '财务费用': 10000,
         '资产总额': 2000000, '期初资产总额': 1800000, '负债总额': 800000, '净资产': 1200000, '期初净资产': 1100000,
         '存货': 200000, '期初存货': 180000, '应收账款': 150000, '期初应收账款': 140000,
         '流动资产': 900000, '流动负债': 400000, '经营现金流': 170000, '资本开支': 60000,
         '币种': 'CNY', '单位': '元', '合并范围': '合并', '期间口径': '单期'},
    ])


def template_bytes(kind='xlsx'):
    raw = template_frame()
    if kind == 'csv':
        return raw.to_csv(index=False).encode('utf-8-sig')
    if kind != 'xlsx':
        raise ValueError('模板格式仅支持 csv 或 xlsx。')
    buf = BytesIO()
    instructions = pd.DataFrame({'填写说明': [
        '模板数字为虚构示例，请全部替换为同一企业的资料。',
        '期间：YYYY 为完整年度；YYYY-MM 为月份；YYYY-Q1 为季度，不混用。',
        '期间口径：单期或累计（年初至今）。累计不与单期直接比较。',
        '金额必须统一币种、单位和合并范围，缺失留空，不填零。',
        '净利润采用合并净利润；归母净利润另设一列，不互相替代。',
        '期初资产、净资产、存货、应收账款用于平均余额与周转指标。',
        '资本开支填正的现金流出额。每个期间只保留一行。',
        '上传内容在应用服务器的当前会话中处理；未经授权不发往模型。',
    ]})
    with pd.ExcelWriter(buf, engine='openpyxl') as writer:
        raw.to_excel(writer, sheet_name='财务数据', index=False)
        instructions.to_excel(writer, sheet_name='填写说明', index=False)
        for sheet in writer.book.worksheets:
            sheet.freeze_panes = 'A2'
            for column in sheet.columns:
                letter = column[0].column_letter
                sheet.column_dimensions[letter].width = 28 if sheet.title == '财务数据' else 100
    return buf.getvalue()


def extract_financials(content):
    """Legacy parser only: its results are *not* verified public facts."""
    match = re.search(r'```csv\s*\n(.*?)```', content, re.S | re.I)
    if not match:
        raise ValueError('报告没有提供完整的 CSV 数据，请补齐字段或上传结构化数据。')
    return analyze_financials(pd.read_csv(StringIO(match.group(1)), dtype={'期间': str}))
