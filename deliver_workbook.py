"""Offline case models. Export only the selected, access-checked document.

Formulas use fixed cell addresses and never interpolate study or user text.
Only the editable assumptions drive the live expansion model. Text, approvals
and source excerpts are immutable exports of the selected report edition.
"""

from io import BytesIO
from decimal import Decimal
import re
from unicodedata import east_asian_width

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.utils import get_column_letter as col
from openpyxl.worksheet.datavalidation import DataValidation

from reporting import redact, safe_url

NAVY, MUTED, BLUE, LINK, INK = '153352', '425C72', '144FC8', '08744D', '162B3C'
BAND, LIGHT, PEACH = 'E5EDF6', 'F3F7FA', 'FFF1BE'
MONEY, PCT, INTEGER = '#,##0.00;[Red](#,##0.00);0.00', '0.00%;[Red](0.00%);0.00%', '#,##0'
RAW, CALC, INPUT = '原始数据', '计算底稿', '输入假设'
_BAD = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _length(s):
    return sum(2 if east_asian_width(c) in 'WFA' else 1 for c in s)


def _literal(s):
    return _BAD.sub('', redact(s))


def _style(cell, color, *, bold=False, bg=None, size=10, align='left', wrap=False):
    cell.font = Font(name='Noto Sans SC', size=size, bold=bold, color=color)
    cell.alignment = Alignment(horizontal=align, vertical='center', wrap_text=wrap)
    if bg:
        cell.fill = PatternFill('solid', fgColor=bg)


def _text(w, row, n, s, *, end=None, color=INK, bg=None, bold=False, size=10, align='left'):
    if end and end > n:
        w.merge_cells(start_row=row, end_row=row, start_column=n, end_column=end)
    c = w.cell(row, n)
    text = _literal(s)
    c.value = text
    c.data_type = 's'  # even "=...", "+...", "@...", and Excel error-like strings
    _style(c, color, bold=bold, bg=bg, size=size, align=align, wrap=True)
    available = sum(w.column_dimensions[col(i)].width for i in range(n, (end or n) + 1))
    width = max(1, int((available - 1) * 8 / size))
    lines = sum(1 + max(0, _length(line) - 1) // width for line in text.split('\n'))
    height = max(20, lines * 16 + 6)
    w.row_dimensions[row].height = min(390, max(w.row_dimensions[row].height or 0, height))
    return c


def _note(w, row, content, *, bold=False, bg=None):
    """Split long paragraphs; Excel silently clips very tall wrapped rows."""
    for line in _literal(content).splitlines():
        for offset in range(0, len(line), 370):
            _text(
                w,
                row,
                2,
                line[offset : offset + 370],
                end=w.max_column,
                color=NAVY if bold else MUTED,
                bg=bg,
                bold=bold,
            )
            row += 1
    return row


def _header(w, row, *labels):
    for n, label in enumerate(labels, 2):
        _text(w, row, n, label, bold=True, color=NAVY, bg=BAND, align='center')


def _value(w, row, n, value, fmt=MONEY, *, entry=False):
    cell = w.cell(row, n, value)
    cell.number_format = fmt
    _style(cell, BLUE, bg=PEACH if entry else LIGHT, align='right')
    if entry:
        cell.protection = Protection(locked=False)
    return cell


def _formula(w, row, n, expr, fmt=MONEY, *, link=False, end=None, align='right'):
    if end:
        w.merge_cells(start_row=row, end_row=row, start_column=n, end_column=end)
    cell = w.cell(row, n, '=' + expr)
    cell.number_format = fmt
    _style(cell, LINK if link else INK, bold=link, align=align, wrap=align != 'right')
    return cell


def _sheet(book, name, title, subtitle, widths, freeze='C6'):
    w = book.create_sheet(name)
    w.sheet_view.showGridLines = False
    w.sheet_properties.pageSetUpPr.fitToPage = True
    w.page_setup.orientation = 'landscape'
    w.page_setup.paperSize = w.PAPERSIZE_A4
    w.page_setup.fitToWidth = 1
    w.page_setup.fitToHeight = 0
    w.page_margins.left = w.page_margins.right = 0.28
    w.oddFooter.left.text = 'Strategy Lab'
    w.oddFooter.right.text = '&P / &N'
    w.sheet_properties.tabColor = BLUE if name == '研究结论' else ('B6781B' if name == INPUT else LINK)
    w.freeze_panes = freeze
    for i, width in enumerate((2, *widths), 1):
        w.column_dimensions[col(i)].width = width
    _text(w, 2, 2, title, end=len(widths) + 1, color=NAVY, bold=True, size=14)
    w.row_dimensions[2].height = max(30, w.row_dimensions[2].height)
    _text(w, 3, 2, subtitle, end=len(widths) + 1, color=MUTED)
    return w


def _chart(w, src, header, nrows, series, title):
    chart = BarChart()
    chart.type = 'col'
    chart.title = title
    chart.width = 21
    chart.height = 8
    chart.gapWidth = 65
    chart.y_axis.numFmt = '#,##0.##'
    chart.x_axis.tickLblPos = 'low'
    chart.legend.position = 'b'
    chart.add_data(
        Reference(src, min_col=3, max_col=2 + series, min_row=header, max_row=header + nrows),
        titles_from_data=True,
    )
    chart.set_categories(Reference(src, min_col=2, min_row=header + 1, max_row=header + nrows))
    for s, color in zip(chart.series, ('2365C2', '079686')):
        # Preserve the below-zero bars on the LibreOffice print path as well as Excel.
        s.invertIfNegative = False
        s.graphicalProperties.solidFill = color
        s.graphicalProperties.line.noFill = True
    w.add_chart(chart, 'B15')
    w.print_area = 'B2:G31'
    w.page_setup.fitToHeight = 1


def _output(w, labels, origin):
    _header(w, 6, '指标', '本次计算', '单位', '解释', '', '')
    for row, (name, ref, unit, context, fmt) in enumerate(labels, 7):
        _text(w, row, 2, name, bold=True)
        _formula(w, row, 3, f"'{origin}'!{ref}", fmt, link=True)
        _text(w, row, 4, unit, align='center')
        _text(w, row, 5, context, end=7, color=MUTED)
    _text(w, 11, 2, '判断依据', bold=True, color=NAVY, bg=BAND)
    _formula(w, 11, 3, f"'{origin}'!C29", 'General', end=7, align='left', link=True)
    w.row_dimensions[11].height = 40
    _text(
        w,
        13,
        2,
        '查看计算底稿可逐项复核。报告快照保留导出时的观点和数字，离线试算不会改写原报告。',
        end=7,
        color=MUTED,
    )


def _diagram_data(w, start, labels, headers, refs):
    _header(w, start, '项目', *headers)
    for i, (label, row) in enumerate(zip(labels, refs), start + 1):
        _text(w, i, 2, label)
        for n, expr in enumerate(row, 3):
            _formula(w, i, n, expr)


def _drivers(book, params):
    from capacity_project import FIELDS, RAMPS

    w = _sheet(
        book,
        INPUT,
        '扩产假设  /  虚构项目',
        '修改 C6 至 C13 后返回研究结论。利用率与折现率填整数，例如 12 代表 12%。D 列保留原方案。',
        (31, 16, 16, 12, 12, 18),
    )
    _header(w, 5, '输入项', '试算值', '原方案', '最小值', '最大值', '检查')
    keys = ('util', 'rate', 'price', 'variable', 'capex', 'fixed', 'wc', 'capacity')
    for r, key in enumerate(keys, 6):
        label, lo, hi, _, _ = FIELDS[key]
        _text(w, r, 2, label)
        for n, x in enumerate((params[key], params[key], lo, hi), 3):
            _value(w, r, n, x, INTEGER, entry=n == 3)
        _formula(
            w,
            r,
            7,
            f'IF(ISNUMBER(C{r}),IF(AND(C{r}>=E{r},C{r}<=F{r},C{r}=INT(C{r})),"可用","请修正"),"请补数")',
            'General',
            align='center',
        )
        dv = DataValidation(
            type='whole',
            operator='between',
            formula1=str(lo),
            formula2=str(hi),
            allow_blank=False,
            showErrorMessage=True,
        )
        dv.error = f'请填写 {lo} 至 {hi} 之间的整数。'
        w.add_data_validation(dv)
        dv.add(w[f'C{r}'])
    w.conditional_formatting.add(
        'G6:G13', CellIsRule(operator='notEqual', formula=['"可用"'], fill=PatternFill('solid', fgColor='FFE1DB'))
    )
    _text(w, 15, 2, '八项输入齐全且有效', bold=True)
    _formula(w, 15, 3, 'COUNTIF(G6:G13,"可用")=8', 'General')
    _note(w, 17, '固定口径  /  五年期，税前，无杠杆，经营收支发生在每年末。', bold=True, bg=BAND)
    _text(w, 18, 2, '设备残值率')
    _value(w, 18, 3, 0.05, PCT)
    _text(w, 18, 4, '第 5 年末同时回收全部营运资金。', end=7)
    _header(w, 20, '销量爬坡', *[f'第 {i} 年' for i in range(1, 6)])
    _text(w, 21, 2, '占达产销量')
    for n, value in enumerate(RAMPS, 3):
        _value(w, 21, n, value / 100, PCT)
    _note(w, 23, '假定产量全部售出并于当年收款，未计入利息、所得税、通胀和追加投入。')
    # Prevent accidentally overwriting the initial conditions. No password.
    w.protection.sheet = True


def _capacity(book, out, params):
    _drivers(book, params)
    w = _sheet(
        book,
        CALC,
        '五年现金流与决策  /  虚构项目',
        '单位为万元，数量为万件。首期投入为负数。只对展示结果舍入。',
        (30, 17, 15, 15, 15, 15, 15),
    )
    _header(w, 5, '现金流项目', '期初', *[f'第 {i} 年末' for i in range(1, 6)])
    ready = "'输入假设'!$C$15"

    def put(r, n, expr, fmt=MONEY, link=False):
        _formula(w, r, n, f'IF({ready},{expr},"")', fmt, link=link)

    for i, label in enumerate(
        (
            '年序',
            '爬坡比例',
            '产能（万件）',
            '达产利用率',
            '实际销量（万件）',
            '单位贡献（元/件）',
            '固定支出',
            '经营净流入',
            '期初投入或期末收回',
            '净现金流',
            '折现系数',
            '折现值',
            '累计未折现净现金流',
            '累计已回本（1 为是）',
            '零利用率折现值',
            '满产折现值',
        ),
        6,
    ):
        _text(w, i, 2, label, bold=i in (15, 17, 18))
    for n in range(3, 9):
        x, prev = col(n), col(n - 1)
        _value(w, 6, n, n - 3, INTEGER)
        if n > 3:
            put(7, n, f"'输入假设'!{prev}21", PCT, True)
            put(8, n, "'输入假设'!$C$13", INTEGER, True)
            put(9, n, "'输入假设'!$C$6/100", PCT)
            put(10, n, f'{x}7*{x}8*{x}9', '0.0000')
            put(11, n, "'输入假设'!$C$8-'输入假设'!$C$9")
            put(12, n, "'输入假设'!$C$11", MONEY, True)
            put(13, n, f'{x}10*{x}11-{x}12')
        if n == 3:
            put(14, n, "-'输入假设'!$C$10-'输入假设'!$C$12")
        elif n == 8:
            put(14, n, "'输入假设'!$C$10*'输入假设'!$C$18+'输入假设'!$C$12")
        put(15, n, f'SUM({x}13:{x}14)')
        put(16, n, f"1/(1+'输入假设'!$C$7/100)^{x}6", '0.000000')
        put(17, n, f'{x}15*{x}16')
        put(18, n, f'ROUND(SUM($C15:{x}15),4)')
        if n > 3:
            put(19, n, f'IF({x}18>=0,1,0)', INTEGER)
            put(20, n, f'({x}14-{x}12)*{x}16')
            put(21, n, f'{x}20+{x}7*{x}8*{x}11*{x}16')
        else:
            put(20, n, 'C17')
            put(21, n, 'C17')
    for r, (name, expr, fmt, detail) in enumerate(
        (
            (
                '项目净现值',
                'ROUND(ROUND(SUM(C17:H17),9),2)',
                MONEY,
                '折现值合计。先消除浮点尾差，再舍入至 0.01 万元。',
            ),
            (
                '静态回收期',
                'IF(SUM(D19:H19)=0,"期内未回收","第 "&MATCH(1,D19:H19,0)&" 年末")',
                'General',
                '累计现金流首次非负的年末，不进行年内插值。',
            ),
            ('零利用率净现值', 'SUM(C20:H20)', MONEY, '利用率为零时，仍承担固定现金支出。'),
            ('满产净现值', 'SUM(C21:H21)', MONEY, '按年度爬坡生产，达产利用率等于 100%。'),
            (
                '保本利用率',
                'IF(OR(C27<=C26,ROUND(C27,9)<0),"无可行值",ROUND(-C26/(C27-C26),12))',
                PCT,
                '线性插值。满产仍亏损或单位贡献非正时无解。',
            ),
        ),
        24,
    ):
        _text(w, r, 2, name, bold=True)
        put(r, 3, expr, fmt)
        _text(w, r, 4, detail, end=8, color=MUTED)
    _text(w, 29, 2, '投资判断', bold=True)
    _formula(
        w,
        29,
        3,
        f'IF(NOT({ready}),"请先补齐或修正输入假设。",IF(C24=0,"接近盈亏平衡，先验证订单和成本，不立即承诺整线投入。",IF(C24>0,"可进入订单与设备报价核验阶段，先锁定需求，再决定是否下单。","暂缓整线投入，先比较外协、分期购置和小规模试产。")))',
        'General',
        end=8,
        align='left',
    )
    _output(
        out,
        [
            ('项目净现值', 'C24', '万元', '年末税前增量现金流折现后减去期初投资。', MONEY),
            ('静态回收期', 'C25', '年末', '包含末年收回的设备残值和营运资金。', 'General'),
            ('保本利用率', 'C28', '比例', '其余条件不变，使净现值为零的达产利用率。', PCT),
        ],
        CALC,
    )
    _diagram_data(
        w,
        31,
        ['期初'] + [f'第 {i} 年' for i in range(1, 6)],
        ('净现金流', '折现值'),
        [[f'{x}15', f'{x}17'] for x in 'CDEFGH'],
    )
    _chart(out, w, 31, 6, 2, '逐年净现金流与折现值（万元）')


def _records(book, subtitle):
    return _sheet(book, RAW, '披露原数  /  按年报或单季列示', subtitle, (32, 23, 23, 23, 16, 19))


def _row(w, r, name, values, unit, source):
    _text(w, r, 2, name)
    for n, value in enumerate(values, 3):
        if value is not None:
            _value(w, r, n, value, INTEGER if isinstance(value, int) else ('0.0000' if unit == '%' else MONEY))
    _text(w, r, 6, unit, align='center')
    _text(w, r, 7, source, color=MUTED, align='center')


def _operations(book, items, valid, decision):
    w = _sheet(
        book,
        CALC,
        '指标复算  /  从披露原数出发',
        '差异项应为零。引用编号对应「来源与边界」。',
        (32, 24, 16, 25, 24),
    )
    _header(w, 5, '项目', '复算值', '单位', '口径', '')
    _text(w, 27, 2, '所需原数完整', bold=True)
    _formula(w, 27, 3, valid, 'General')
    for r, (name, expr, fmt, unit, note) in enumerate(items, 6):
        _text(w, r, 2, name)
        _formula(w, r, 3, f'IF($C$27,{expr},"缺原数")', fmt)
        _text(w, r, 4, unit, align='center')
        _text(w, r, 5, note, end=6, color=MUTED)
    _text(w, 29, 2, '指标解读', bold=True)
    _formula(w, 29, 3, f'IF(C27,{decision},"缺少原始数据，暂停解读。")', 'General', end=6, align='left')
    w.row_dimensions[29].height = 45
    return w


def _xiaomi(book, out):
    import xiaomi_strategy as x

    a = _records(book, '[S1] 分部收入及毛利为人民币千元。智能电动汽车单独列交付量与均价，避免扩大汽车口径。')
    _header(a, 5, '分部', '2024 收入', '2025 收入', '2025 毛利', '单位', '披露')
    for r, (name, *vals) in enumerate(zip(x._LINES, x._FY24, x._FY25, x._GP25), 6):
        _row(a, r, name, vals, '千元', 'S1')
    _header(a, 16, '汽车业务', '2024 年', '2025 年', '', '单位', '披露')
    _row(a, 17, '交付量', x._UNITS, '辆', 'S2')
    _row(a, 18, '平均售价', x._ASP, '元 / 辆', 'S2')
    _header(a, 20, '创新业务单季', '2025 年 Q3', '2026 年 Q3', '', '单位', '披露')
    _row(a, 21, '收入', x._Q3_REVENUE, '千元', 'S4')
    _row(a, 22, '毛利', x._Q3_GROSS, '千元', 'S4')
    w = _operations(
        book,
        [
            (
                '创新业务增收贡献',
                "(原始数据!D11-原始数据!C11)/(原始数据!D12-原始数据!C12)",
                PCT,
                '占比',
                '分部收入增量 ÷ 集团收入增量 [S1]',
            ),
            ('手机×AIoT 毛利占比', "原始数据!E10/原始数据!E12", PCT, '占比', '分部毛利 ÷ 集团毛利 [S1]'),
            (
                '交付量影响',
                "(原始数据!D17-原始数据!C17)*原始数据!C18/100000000",
                MONEY,
                '亿元',
                '交付增量 × 原均价 [S2]',
            ),
            (
                '均价及结构影响',
                "原始数据!D17*(原始数据!D18-原始数据!C18)/100000000",
                MONEY,
                '亿元',
                '本期交付量 × 均价变化 [S2]',
            ),
            ('分部单季收入同比', "原始数据!D21/原始数据!C21-1", PCT, '增长率', '2026 年第三季度对上年同期 [S4]'),
            ('分部单季毛利率', "原始数据!D22/原始数据!D21", PCT, '比例', '单季毛利 ÷ 单季收入 [S4]'),
            *[
                (
                    title,
                    f'SUM(原始数据!{x}10:{x}11)-原始数据!{x}12',
                    INTEGER,
                    '千元',
                    '两分部合计减集团披露值 [S1]',
                )
                for x, title in zip('CDE', ('2024 收入差额', '2025 收入差额', '2025 毛利差额'))
            ],
        ],
        'AND(COUNT(原始数据!C6:E12)=21,COUNT(原始数据!C17:D18)=4,COUNT(原始数据!C21:D22)=4,原始数据!D12<>原始数据!C12,原始数据!E12<>0,原始数据!C21<>0,原始数据!D21<>0)',
        'IF(COUNTIF(C12:C14,0)<>3,"分部未对平，请核对原数。",IF(C10<0,"单季创新业务收入回落。先核对汽车贡献与售后能力，再决定增量投入。","结合交付量和均价判断增长质量。"))',
    )
    _output(
        out,
        [
            ('创新业务增收贡献', 'C6', '占比', '2025 年占集团收入净增量 [S1]。', PCT),
            ('手机×AIoT 毛利占比', 'C7', '占比', '2025 年占集团毛利 [S1]。', PCT),
            ('创新业务收入同比', 'C10', '增长率', '2026 年第三季度单季 [S4]。', PCT),
        ],
        CALC,
    )
    _diagram_data(
        w,
        31,
        ('智能手机', 'IoT 及生活', '互联网服务', '手机分部其他', '创新业务'),
        ('收入变化',),
        [[f'(原始数据!D{r}-原始数据!C{r})/100000'] for r in (6, 7, 8, 9, 11)],
    )
    _chart(out, w, 31, 5, 1, '2025 年各业务收入变动（亿元）')


def _dinggu(book, out):
    import dinggu_operations as d

    a = _records(book, '产品与渠道各自解释同一笔营业收入，请勿累加。2024 年经销基数采用 2025 年报的可比口径。')
    _header(a, 5, '项目', '2024 年', '2025 年', '', '单位', '披露')
    for r, (name, *vals) in enumerate(
        [('营业收入', *d._TOTAL), ('制造业务', *d._MANUFACTURING), *d._PRODUCTS, *d._CHANNELS], 6
    ):
        _row(a, r, ('产品 / ' if 8 <= r <= 11 else '渠道 / ' if 12 <= r <= 15 else '') + name, vals, '元', 'S1')
    _row(a, 16, '衣柜及配套销量', d._AREA, '万平方米', 'S2、S1')
    _row(a, 17, '衣柜及配套成本', d._COSTS, '元', 'S2、S1')
    _row(a, 18, '原报经销', [d._DEALER_24], '元', 'S2')
    _row(a, 19, '原报整装', [d._FITOUT_24], '元', 'S2')
    _row(a, 20, '规上家具制造业收入增速', [None, d._INDUSTRY_PCT], '%', 'S3')
    w = _operations(
        book,
        [
            ('营业收入同比', '原始数据!D6/原始数据!C6-1', PCT, '增速', '同一合并范围的全年营业收入 [S1]'),
            (
                '衣柜占净降额',
                '(原始数据!D8-原始数据!C8)/(原始数据!D6-原始数据!C6)',
                PCT,
                '占比',
                '品类减少额 ÷ 全部减少额 [S1]',
            ),
            (
                '产品增减合计',
                'SUM(原始数据!D8:D11)-SUM(原始数据!C8:C11)',
                MONEY,
                '元',
                '各产品合计的本年与上年差额 [S1]',
            ),
            (
                '渠道增减合计',
                'SUM(原始数据!D12:D15)-SUM(原始数据!C12:C15)',
                MONEY,
                '元',
                '各渠道合计的本年与上年差额 [S1]',
            ),
            ('销量影响', '(原始数据!D16/原始数据!C16-1)*原始数据!C8', MONEY, '元', '销量变化率 × 原衣柜收入 [S1]'),
            ('单位收入与结构', '原始数据!D8-原始数据!C8-C10', MONEY, '元', '衣柜增减额扣除销量影响 [S1]'),
            ('2024 年衣柜毛利额', '原始数据!C8-原始数据!C17', MONEY, '元', '品类收入减去成本 [S2]'),
            ('2025 年衣柜毛利额', '原始数据!D8-原始数据!D17', MONEY, '元', '品类收入减去成本 [S1]'),
            ('经销比较基数', 'SUM(原始数据!C18:C19)', MONEY, '元', '2024 年原报经销加整装 [S2]'),
            (
                '制造增速差',
                '(原始数据!D7/原始数据!C7-1)*100-原始数据!D20',
                MONEY,
                '百分点',
                '制造业务增速减去规上行业增速 [S1][S3]',
            ),
            ('产品拆分差额', 'ROUND(C8-(原始数据!D6-原始数据!C6),2)', MONEY, '元', '产品增减额与收入总变动的差额'),
            ('渠道拆分差额', 'ROUND(C9-(原始数据!D6-原始数据!C6),2)', MONEY, '元', '渠道增减额与收入总变动的差额'),
            ('经销比较差额', 'ROUND(C14-原始数据!C12,2)', MONEY, '元', '原报合计与比较数的差异'),
            ('2025 年营业收入', '原始数据!D6/100000000', MONEY, '亿元', '将原数由元换算为亿元。'),
        ],
        'AND(COUNT(原始数据!C6:D17)=24,COUNT(原始数据!C18:C19)=2,ISNUMBER(原始数据!D20),原始数据!C6<>0,原始数据!C7<>0,原始数据!C16<>0,原始数据!D6<>原始数据!C6)',
        'IF(COUNTIF(C16:C18,0)<>3,"拆分未对平，请核对原数。",IF(C10<0,"衣柜销量下滑。优先核实经销订单和项目验收，暂无依据分摊行业和企业原因。","结合品类结构和终端订单进一步验证。"))',
    )
    _output(
        out,
        [
            ('营业收入', 'C19', '亿元', '2025 年合并口径 [S1]。', MONEY),
            ('衣柜及配套家居', 'C7', '占比', '占公司收入净降额 [S1]。', PCT),
            ('制造业务增速差', 'C15', '百分点', '相对全国规上家具制造业 [S1][S3]。', MONEY),
        ],
        CALC,
    )
    _diagram_data(
        w,
        31,
        ('衣柜及配套', '精品五金', '定制门窗', '其他业务'),
        ('2024 年', '2025 年'),
        [[f'原始数据!{x}{r}/10000' for x in 'CD'] for r in range(8, 12)],
    )
    _chart(out, w, 31, 4, 2, '各产品收入对比（万元）')


def _changhong(book, out):
    import changhong_finance as ch

    a = _records(
        book, '上市公司 600839 的合并口径。2023 年以 2024 年报的比较列复算，2022 年末余额来自 2023 年报。'
    )
    _header(a, 5, '项目', *ch._YEARS, '单位', '披露')
    keys = (
        ('revenue', '营业收入'),
        ('net', '合并净利润'),
        ('parent', '归母净利润'),
        ('minority', '少数股东损益'),
        ('recurring', '扣非归母净利润'),
        ('inflow', '经营现金流入'),
        ('outflow', '经营现金流出'),
        ('cfo', '经营净现金流'),
        ('assets', '总资产'),
        ('parent_equity', '归母权益'),
        ('weighted_roe_pct', '披露加权 ROE'),
        ('asset_impairment', '资产减值'),
        ('credit_loss', '信用减值'),
        ('depreciation', '折旧'),
        ('amortization', '摊销'),
        ('deferred_expense', '长期待摊费用'),
        ('disposal', '处置损失'),
        ('writeoff', '报废损失'),
        ('fair_value', '公允价值变动损失'),
        ('finance_cost', '财务费用'),
        ('investment', '投资损失'),
        ('deferred_asset', '递延所得税资产减少'),
        ('deferred_liability', '递延所得税负债增加'),
        ('inventory', '存货减少'),
        ('receivables', '经营性应收减少'),
        ('payables', '经营性应付增加'),
    )
    raw = {**ch._STATEMENTS, **ch._ADJUSTMENTS}
    for r, (k, name) in enumerate(keys, 6):
        _row(a, r, name, [Decimal(s) for s in raw[k]], '%' if r == 16 else '元', 'S2、S1')
    _row(a, 32, '2022 年末总资产', [ch._OPEN_ASSETS], '元', 'S3')
    _row(a, 33, '2022 年末归母权益', [ch._OPEN_EQUITY], '元', 'S3')
    _note(a, 35, '第 17 至 31 行是从合并净利润调节到经营现金流的附注项目，按原披露保留正负号。')
    w = _sheet(
        book,
        CALC,
        '利润归属与收现质量  /  杜邦分解',
        '前三年逐列计算。金额按元录入，亿元列另作换算。差额行均应为零。',
        (30, 23, 23, 23, 37),
    )
    _header(w, 5, '指标', *ch._YEARS, '计算依据')
    calcs = [
        ('合并利润（元）', '原始数据!@8+原始数据!@9', MONEY, '归母与少数股东损益之和'),
        ('利润归属差额（元）', 'ROUND(@6-原始数据!@7,2)', MONEY, '复算利润减原数'),
        ('经营净现金流（元）', '原始数据!@11-原始数据!@12', MONEY, '经营现金流入减流出'),
        ('现金收支差额（元）', 'ROUND(@8-原始数据!@13,2)', MONEY, '收支推算净额减原数'),
        ('附注还原现金流（元）', '@6+SUM(原始数据!@17:@31)', MONEY, '合并利润加十五项有符号调整'),
        ('现金流附注差额（元）', 'ROUND(@10-原始数据!@13,2)', MONEY, '附注复算净额减原数'),
        ('现金利润比（倍）', '@8/@6', '0.0000', '经营现金流净额 ÷ 合并净利润'),
        ('期初总资产（元）', '原始数据!#14', MONEY, '首年取 2022 年末的余额'),
        ('期初归母权益（元）', '原始数据!#15', MONEY, '后续年度取上年末的余额'),
        ('平均总资产（元）', 'AVERAGE(@13,原始数据!@14)', MONEY, '期初、期末均值'),
        ('平均归母权益（元）', 'AVERAGE(@14,原始数据!@15)', MONEY, '期初、期末均值'),
        ('归母净利率', '原始数据!@8/原始数据!@6', '0.0000%', '归母净利润 ÷ 收入'),
        ('资产周转率（次）', '原始数据!@6/@15', '0.0000', '收入 ÷ 平均资产'),
        ('资产权益比（倍）', '@15/@16', '0.0000', '平均资产 ÷ 平均归母权益'),
        ('简化归母 ROE', '@17*@18*@19', PCT, '三个因子相乘，口径不同于加权 ROE'),
        ('归母净利润（亿元）', '原始数据!@8/100000000', MONEY, '归母盈利口径'),
        ('扣非归母利润（亿元）', '原始数据!@10/100000000', MONEY, '扣除非经常性损益后'),
        ('经营净现金流（亿元）', '@8/100000000', MONEY, '经营收支净额'),
        ('现金同比变动（元）', '@10-#10', MONEY, '按附注还原的现金流同比变动'),
        ('归母净利润同比', '@21/#21-1', PCT, '与上年相比'),
        ('扣非净利润同比', '@22/#22-1', PCT, '与上年相比'),
        ('经营净现金流同比', '@23/#23-1', PCT, '与上年相比'),
    ]
    for r, (name, expr, fmt, context) in enumerate(calcs, 6):
        _text(w, r, 2, name)
        _text(w, r, 6, context, color=MUTED)
        for n in range(3, 6):
            if n == 3 and r >= 24:
                continue
            code = expr.replace('@', col(n)).replace('#', col(n - 1))
            if n == 3 and r in (13, 14):
                code = '原始数据!C' + str(r + 19)
            _formula(w, r, n, code, fmt, link=(r in (13, 14)))
    _text(w, 29, 2, '指标解读', bold=True)
    valid = 'AND(COUNTIF(C7:E7,0)=3,COUNTIF(C9:E9,0)=3,COUNTIF(C11:E11,0)=3)'
    _formula(
        w,
        29,
        3,
        f'IF(NOT({valid}),"三表未对平，先核对披露原数。",IF(AND(E25>0,E27<0),"归母利润增加，经营现金流下降，须结合扣非盈利和应收应付变化验证。","比较利润来源与收款情况。"))',
        'General',
        end=6,
        align='left',
    )
    w.row_dimensions[29].height = 40
    _output(
        out,
        [
            ('归母净利润', 'E21', '亿元', '2025 年归属母公司股东的净利润 [S1]。', MONEY),
            ('扣非归母净利润', 'E22', '亿元', '剔除非经常性损益后的归母利润 [S1]。', MONEY),
            ('经营净现金流', 'E23', '亿元', '经营现金流入与流出的差额 [S1]。', MONEY),
        ],
        CALC,
    )
    _diagram_data(w, 31, ch._YEARS, ('合并净利润', '经营净现金流'), [[f'{x}6/100000000', f'{x}23'] for x in 'CDE'])
    _chart(out, w, 31, 3, 2, '合并净利润与经营净现金流（亿元）')


def _number(raw):
    """Preserve text for values which would silently lose precision in Excel."""
    from audit_trail import decimal_cell

    try:
        value = decimal_cell(raw)
    except ValueError:
        return None
    return value if len(value.as_tuple().digits) <= 15 else None


def _generic(book, out, doc):
    rows = doc.get('audit_rows') or []
    if not rows:
        _note(out, 6, '本版未提供可复算的两期原值。请从报告快照和来源与边界核对已披露资料。', bold=True, bg=BAND)
        _note(out, 8, doc.get('summary', ''))
        return
    a = _sheet(
        book,
        RAW,
        '可核对的原始记录',
        '按同一资料的两个期间列出原数，不从报告文字反推缺失数据。',
        (27, 20, 20, 16, 16, 19, 32),
    )
    w = _sheet(
        book,
        CALC,
        '同期变化复算',
        '同比按原值计算。原版标为冲突、不可比或未批准计算的行保留说明。',
        (29, 20, 20, 20, 17, 40),
    )
    _header(a, 5, '主体与指标', '上年同期', '本期', '上期标记', '本期标记', '单位 / 币种', '资料位置')
    _header(w, 5, '指标', '同期值', '本期值', '变化额', '同比', '导出时复核情况')
    _header(out, 6, '指标', '变化额', '同比', '单位', '本期', '主体')
    for r, item in enumerate(rows, 6):
        year = item.get('year', '')
        prior = item.get('prior', '')
        values = item.get('values') or {}
        entity = item.get('entity', '')
        metric = item.get('metric', '')
        raw = (values.get(prior), values.get(year))
        nums = list(map(_number, raw))
        _text(a, r, 2, str(entity) + ' / ' + str(metric))
        _text(w, r, 2, metric)
        for n, (s, v) in enumerate(zip(raw, nums), 3):
            if v is not None:
                _value(a, r, n, v, '#,##0.00##########')
                _formula(
                    w,
                    r,
                    n,
                    f'IF(ISNUMBER(原始数据!{col(n)}{r}),原始数据!{col(n)}{r},"")',
                    '#,##0.00##########',
                    link=True,
                )
            elif s is not None:
                _text(a, r, n, s)
        _text(a, r, 5, prior)
        _text(a, r, 6, year)
        _text(a, r, 7, str(item.get('unit', '')) + ' / ' + str(item.get('currency', '')))
        _text(a, r, 8, ' · '.join(str(item[k]) for k in ('source_id', 'location', 'scope') if item.get(k))[:180])
        reason = item.get('note', '')
        ok = (
            not item.get('alert')
            and not item.get('blocked')
            and not item.get('conflicts')
            and None not in nums
            and prior != year
            and bool(prior)
        )
        if ok and (item.get('formulas') or item.get('change') not in ('', None) or item.get('result')):
            _formula(w, r, 5, f'IF(COUNT(C{r}:D{r})=2,D{r}-C{r},"")')
            _formula(out, r + 1, 3, f"'{CALC}'!E{r}", link=True)
            if item.get('result') and nums[0] > 0:
                rate = str(item['result']).rstrip('%')
                fmt = '0' + ('.' + '0' * min(10, len(rate.split('.')[-1])) if '.' in rate else '') + '%'
                _formula(w, r, 6, f'IF(AND(COUNT(C{r}:D{r})=2,C{r}>0),E{r}/C{r},"")', fmt)
                _formula(out, r + 1, 4, f"'{CALC}'!F{r}", fmt, link=True)
        elif any(v is None and s is not None for s, v in zip(raw, nums)):
            reason = '原数超出可安全复算的精度，按原文保留。'
        _text(w, r, 7, reason)
        for n, v in ((2, metric), (5, item.get('unit', '')), (6, year), (7, entity)):
            _text(out, r + 1, n, v)
    if any(item.get('roe_equity') for item in rows):
        _roe_sheet(book, rows)


def _roe_sheet(book, rows):
    sheet = _sheet(book, '净资产收益率', '归母净资产收益率核对',
                   '简化值按两个时点的平均净资产计算。加权平均值直接摘自年报，两种口径分别保留。',
                   (24, 23, 23, 23, 23, 16, 16, 36))
    _header(sheet, 5, '主体 / 年度 / 单位', '期初归母净资产', '期末归母净资产', '平均归母净资产',
            '归母净利润', '简化 ROE', '加权平均 ROE', '原表位置')
    n = 6
    for r, item in enumerate(rows, 6):
        if not item.get('roe_equity') or item.get('blocked') or item.get('alert'):
            continue
        _text(sheet, n, 2, ' / '.join(item[k] for k in ('entity', 'year', 'unit')))
        for i, raw in enumerate(reversed(item['roe_equity']), 3):
            number = _number(raw)
            if number is None:
                _text(sheet, n, i, raw)
            else:
                _value(sheet, n, i, number, '#,##0.00##########')
        _formula(sheet, n, 5, f'IF(AND(COUNT(C{n}:D{n})=2,MIN(C{n}:D{n})>0),AVERAGE(C{n}:D{n}),"")',
                 '#,##0.00##########')
        _formula(sheet, n, 6, f'IF(ISNUMBER(原始数据!D{r}),原始数据!D{r},"")', link=True)
        _formula(sheet, n, 7, f'IF(COUNT(E{n}:F{n})=2,F{n}/E{n},"")', '0.0000%')
        if item['roe_weighted']:
            _text(sheet, n, 8, item['roe_weighted'])
        _text(sheet, n, 9, item['source_id'] + ' · ' + item['roe_location'])
        n += 1


def _snapshot(book, doc):
    w = _sheet(
        book,
        '报告快照',
        '导出时的报告  /  保留原版',
        '用户署名意见单独标注。原版的数字与结论不会随试算更新。',
        (24, 24, 24, 24, 24),
        freeze='B4',
    )
    row = 5

    def block(content, head=False):
        nonlocal row
        if content:
            row = _note(w, row, content, bold=head, bg=BAND if head else None)

    def table(headers, rows):
        nonlocal row
        if not rows:
            return
        for line in (headers, *rows):
            if not line:
                continue
            if len(line) > 5 or any(_length(str(s)) > 280 for s in line):
                block('  /  '.join(map(str, line)), line is headers)
            else:
                for n, value in enumerate(line, 2):
                    _text(
                        w,
                        row,
                        n,
                        value,
                        end=6 if n == len(line) + 1 else None,
                        bg=LIGHT if line is headers else None,
                        bold=line is headers,
                    )
                row += 1

    block(doc.get('question'), True)
    block(doc.get('summary'))
    table(('指标', '结果', '口径'), doc.get('kpis'))
    for part in doc.get('sections') or ():
        block(part.get('title'), True)
        block(part.get('body'))
        table(part.get('columns') or (), part.get('rows'))
        block(part.get('note'))
    if doc.get('author_note'):
        block('分析师个人观点', True)
        block(doc['author_note'])
    if doc.get('checks'):
        block('原版计算记录', True)
        for t, expr, result in doc['checks']:
            block(f'{t}　/　{result}', True)
            block(expr)
    a = _sheet(
        book,
        '来源与边界',
        '原始资料及待核事项',
        '按报告中的编号追溯原文，查看外部原文需要联网。',
        (24, 24, 24, 24, 24),
        freeze='B4',
    )
    boundary = doc.get('boundary') or (
        '虚构项目，全部参数为演示假设，未执行实时研究或模型会签。'
        if doc.get('code') == 'capacity'
        else (
            '公开资料案例，未执行实时研究或模型会签。'
            if doc.get('code') in ('xiaomi', 'changhong', 'dinggu')
            else '结论以本版所列材料与假设为限。'
        )
    )
    row = _note(a, 5, boundary, bold=True, bg=BAND)
    for i, source in enumerate(doc.get('sources') or (), 1):
        title = str(source.get('title') or '原始资料')
        ref = source.get('id') or f'S{i}'
        row = _note(a, row, f'[{ref}] {title}', bold=True, bg=BAND)
        for k in ('locator', 'excerpt'):
            if source.get(k):
                row = _note(a, row, source[k])
        url = safe_url(source.get('url') or '')
        if url and len(url) < 2000 and _literal(url) == url and not re.search(r'[\s<>\\"]', url):
            cell = _text(a, row, 2, url, end=6, color=BLUE)
            cell.hyperlink = url
            row += 1
        row += 1
    if doc.get('gaps'):
        row = _note(a, row, '下一步要核对的资料', bold=True, bg=BAND)
        for gap in doc['gaps']:
            row = _note(a, row, gap)


def _matches(doc):
    from study_examples import EXAMPLES, report_for

    code = doc.get('code')
    if code not in EXAMPLES or (code == 'capacity' and not doc.get('params')):
        return False
    current = report_for({'study_example': {'code': code, 'params': doc.get('params')}})
    # A historical edition cannot silently borrow a later revision's inputs.
    same = all(doc.get(k) == current[k] for k in ('subject', 'checks', 'kpis'))
    limit = 4 if code in ('xiaomi', 'changhong') else len(current['sources'])
    return same and list(doc.get('sources') or ())[:limit] == current['sources'][:limit]


def build(doc):
    """Build a private XLSX in memory. All external links are explicit citations."""
    book = Workbook()
    book.remove(book.active)
    book.calculation.fullCalcOnLoad = True
    book.calculation.forceFullCalc = True
    book.calculation.calcMode = 'auto'
    book.properties.creator = 'Strategy Lab'
    code = doc.get('code')
    live = _matches(doc)
    subject = doc.get('subject') or '研究项目'
    out = _sheet(
        book,
        '研究结论',
        str(subject) + '  /  ' + str(doc.get('title') or '研究复核'),
        '　·　'.join(str(doc[k]) for k in ('period', 'edition', 'status') if doc.get(k)),
        (28, 22, 14, 20, 18, 24),
        freeze='B4',
    )
    if live:
        hint = (
            '虚构项目。前往输入假设调整参数，金额以万元计。'
            if code == 'capacity'
            else '公开资料案例。数字来自披露与程序复算，研究口径见来源与边界。'
        )
        _note(out, 4, hint, bg=LIGHT)
        if code == 'capacity':
            _capacity(book, out, doc['params'])
        else:
            {'xiaomi': _xiaomi, 'dinggu': _dinggu, 'changhong': _changhong}[code](book, out)
    else:
        _generic(book, out, doc)
        if code in ('xiaomi', 'dinggu', 'changhong', 'capacity'):
            _note(out, 4, '本版底稿与现有案例参数不一致，已保留原报告，未套用新版计算。', bg=PEACH)
    _snapshot(book, doc)
    for w in book.worksheets:
        # Accidental-edit protection only. Actual access checks run before export.
        if w.title == RAW and live:
            w.protection.sheet = True
        if live and w.title in (RAW, INPUT, CALC):
            w.page_setup.fitToHeight = 1
        elif w.max_row > 35:
            w.print_title_rows = '1:3'
    target = BytesIO()
    book.save(target)
    return target.getvalue()
