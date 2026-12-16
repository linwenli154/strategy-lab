"""Xiaomi strategy case. Source snapshots, program calculations and proposed tests.

Read-only, offline. The two HKEX filings use thousands of RMB in the segment
tables, while the auto business review rounds revenue to the nearest RMB 100m.
Never add a segment subtotal to its own components or mix Q3 and YTD figures.
"""
from decimal import Decimal, ROUND_HALF_UP, localcontext


_ANNUAL = 'https://www.hkexnews.hk/listedco/listconews/sehk/2026/0324/2026032400609_c.pdf'
_QUARTER = 'https://www.hkexnews.hk/listedco/listconews/sehk/2026/1124/2026112400539_c.pdf'

# [S1] FY25 results p.49, Note 2. Columns are smartphones, IoT, internet,
# other, Smartphone × AIoT subtotal, innovative businesses segment, total.
_LINES = ('智能手机', 'IoT与生活消费产品', '互联网服务', '手机分部其他', '手机×AIoT 小计', '汽车及AI等创新业务', '集团合计')
_FY24 = (191_759_315, 104_103_874, 34_115_373, 3_174_148, 333_152_710, 32_753_640, 365_906_350)
_FY25 = (186_439_777, 123_200_191, 37_440_346, 4_136_860, 351_217_174, 106_069_513, 457_286_687)
_GP25 = (20_266_156, 28_423_382, 28_640_277, -1_287_429, 76_042_386, 25_763_461, 101_805_847)
# [S2] p.13. Deliveries and disclosed average selling prices in whole RMB.
_UNITS = (136_854, 411_082)
_ASP = (234_479, 251_171)
# [S4] Q3 results p.38, three months only. Comparative figures as presented
# under the new segment name, not the nine-month figures in the same table.
_Q3_REVENUE = (29_010_088, 23_883_565)
_Q3_GROSS = (7_384_006, 4_585_054)


def _sources():
    return [
        dict(id='S1', title='小米集团 2025 年度业绩公告 · 分部及合并数据',
             url=_ANNUAL + '#page=49', locator='2026-03-24 发布，第 49 页附注 2，2025 与 2024 年分部收入、毛利',
             excerpt='2025 年分部收入 351,217,174 和 106,069,513，合计 457,286,687 千元。'),
        dict(id='S2', title='小米集团 2025 年度业绩公告 · 汽车产品与创新业务分部',
             url=_ANNUAL + '#page=13', locator='第 13 页汽车交付量与均价，第 7 页分部收入及脚注 11',
             excerpt='2025 年交付 411,082 辆，均价 251,171 元。汽车收入约 1,033 亿元，分部经营收益约 9 亿元。'),
        dict(id='S3', title='小米集团 2025 年度业绩公告 · 既有业务资源',
             url=_ANNUAL + '#page=6', locator='第 6 页 IoT 与生活消费产品，第 7 页互联网服务，第 12 页智能手机',
             excerpt='2025 年手机出货 1.652 亿台，年底联网 IoT 设备 10.792 亿台，12 月米家月活约 1.127 亿。'),
        dict(id='S4', title='小米集团 2026 年第三季度业绩公告 · 分部变化',
             url=_QUARTER + '#page=38', locator='2026-11-24 发布，第 38 页单季分部业绩，第 6 页分部更名及脚注 8，第 10、13 页变动说明',
             excerpt='2026 年第三季度新分部收入 23,883,565 千元，毛利 4,585,054 千元。汽车收入约 227 亿元。'),
    ]


def _fmt(value):
    return f"{Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _yi(thousands):
    return _fmt(Decimal(thousands) / 100_000)


def _pct(n, d):
    return _fmt(Decimal(n) * 100 / d) + '%'


def _section(title, body, columns, rows, note):
    return dict(title=title, body=body, columns=columns, rows=rows, note=note)


def build():
    """Always return a fresh JSON-compatible document; never contact a service."""
    with localcontext() as ctx:
        ctx.prec = 32
        return _build()


def _build():
    for line in (_FY24, _FY25, _GP25):
        if sum(line[:4]) != line[4] or line[4] + line[5] != line[6]:
            raise ValueError('分部数据无法与集团合计勾稽。请先核对年度公告第 49 页。')

    delta = [y - x for x, y in zip(_FY24, _FY25)]
    contribution = _pct(delta[5], delta[6])
    legacy_gp_share = _pct(_GP25[4], _GP25[6])
    volume = Decimal((_UNITS[1] - _UNITS[0]) * _ASP[0]) / 100_000_000
    price_mix = Decimal(_UNITS[1] * (_ASP[1] - _ASP[0])) / 100_000_000
    q_yoy = _pct(_Q3_REVENUE[1] - _Q3_REVENUE[0], _Q3_REVENUE[0])
    margins = [_pct(g, r) for g, r in zip(_Q3_GROSS, _Q3_REVENUE)]
    annual_rows = [
        [label, _yi(_FY24[i]), _yi(_FY25[i]), _yi(delta[i]), _yi(_GP25[i])]
        for i, label in enumerate(_LINES)
    ]
    sections = [
        _section(
            '收入增量和毛利来自哪里',
            f'2025 年集团收入增加 {_yi(delta[6])} 亿元。其中创新业务分部增加 {_yi(delta[5])} 亿元，'
            f'手机×AIoT 分部增加 {_yi(delta[4])} 亿元。后者内部，智能手机收入回落，IoT 和互联网服务对冲了下滑。[S1]',
            ['业务（亿元）', '2024 收入', '2025 收入', '收入增减', '2025 毛利'],
            annual_rows,
            '前四项构成手机×AIoT 分部。两大分部直接相加得到集团合计。人民币千元原值先计算后换算为亿元，尾差来自显示舍入。毛利还需覆盖研发、销售等费用。[S1]'
        ),
        _section(
            '先隔离汽车业务，再拆解量价',
            '智能电动汽车收入约从 321 亿元升至 1,033 亿元。按 2024 年均价固定计算交付量影响，再按 2025 年交付量计算均价影响，增长主要来自交付量。[S2]',
            ['因素', '2024 年', '2025 年', '收入增量估计'],
            [
                ['交付量', *(f'{n:,} 辆' for n in _UNITS), _fmt(volume) + ' 亿元'],
                ['平均售价', *(f'{n:,} 元' for n in _ASP), _fmt(price_mix) + ' 亿元'],
                ['两项合计', '—', '—', _fmt(volume + price_mix) + ' 亿元'],
            ],
            '披露均价已取整，估算先合计后舍入。均价变化包含车型结构，不能归为提价。2025 年创新业务分部还包含约 28 亿元其他相关收入，分部经营收益约 9 亿元，均不可当作整车利润。[S2]'
        ),
        _section(
            '用新季度检验扩张假设',
            f'2026 年第三季度，汽车及AI等创新业务分部收入同比 {q_yoy}，经营亏损约 34 亿元。'
            '公司将毛利率下滑主要归因于车型组合、核心零部件涨价和 AI 成本增加。应先拆开车型与 AI 支出，再决定下一批产能。[S4]',
            ['指标', '2025 年第三季度', '2026 年第三季度'],
            [
                ['汽车产品收入（约，亿元）', '283', '227'],
                ['分部收入（亿元）', *map(_yi, _Q3_REVENUE)],
                ['分部毛利（亿元）', *map(_yi, _Q3_GROSS)],
                ['分部毛利率', *margins],
            ],
            '单季数据未经审核，按同一季报比较列计算。自 2026 年第三季度起，分部名称从“智能电动汽车及AI等创新业务”更新为“新能源汽车及AI等创新业务”。一个季度的变化不足以推断全年趋势。[S4]'
        ),
        _section(
            'VRIO 检验 · 已有资源能否转化为汽车优势',
            '2025 年手机出货 1.652 亿台，年底平台连接 10.792 亿台 IoT 设备，12 月米家月活约 1.127 亿。[S3] '
            '这些规模数据说明存在触点。要判断资源是否有价值且稀缺，需要将未开通联动的相似客户作为对照，比较竞品复制成本，并核对销售与售后团队能否兑现体验。',
            ['可用资源', '协同假设', '验证和反证'],
            [
                ['手机与账号', '授权后预约试驾，减少重复登记', '按城市和车型配对门店。若只提高预约量，交付获客成本未下降，停止扩大投放。'],
                ['米家与 IoT', '车家联动提高持续使用率', '对自愿参与者分批开放。观察 90 天留存、联动成功率和投诉。若故障抵消留存改善，先修复再推广。'],
                ['互联网服务', '车机服务产生后续贡献', '按车主批次核对收入，扣除内容、云和支持成本。若新增贡献为负，缩减付费功能范围。'],
            ],
            'IoT 设备数排除手机、平板和笔记本电脑。设备、出货台数及活跃用户不可相加，也不能直接用于推算车主渗透率。[S3] 表内均为待验证假设。'
        ),
        _section(
            'TOWS 策略选择 · 下一笔投入如何分配',
            '既有用户触点提供交叉销售机会，零部件涨价与车型结构变化会压缩利润空间。[S3][S4] 建议先用一个季度验证，汽车团队跟踪交付与服务，生态团队核对跨端体验，财务团队分开核算整车、软件和共用研发。',
            ['路径', '资源安排', '改判条件'],
            [
                ['优先 · 分批验证', '限定城市和车型，保护现有手机与 IoT 项目的研发排期。', '先对照获客成本、质保后单车贡献和维修等待时间。数据不齐不扩围。'],
                ['上行 · 增加产能', '先追加可分期采购的设备，同步扩充售后工位。', '连续两个季度单车增量贡献为正，扣除退订后的有效订单覆盖新增产量，且维修等待未恶化。'],
                ['下行 · 暂缓扩张', '推迟新产线，把资源用于良率、备件与已有车主服务。', '若质保后单车贡献转负，或新增订单不足以覆盖产量，暂停追加固定投入并重算。'],
            ],
            '以上为案例提出的决策条件，未获公司确认。涉及产品安全或用户授权的事项需单独审查，不能用短期盈利替代。'
        ),
    ]
    return dict(
        title='小米汽车如何带动既有业务',
        subject='小米集团（01810.HK）',
        period='2024–2025 全年，另核对 2026 年第三季度同比',
        question='小米集团汽车业务能否借助手机、IoT 与互联网服务形成持续优势？应如何取舍扩张速度和投入顺序？',
        summary=(
            f'建议分批验证协同，暂缓一次性扩产。创新业务分部贡献了 2025 年集团收入净增量的 {contribution}，'
            f'手机×AIoT 分部仍贡献集团毛利的 {legacy_gp_share}。[S1] '
            '2026 年第三季度创新业务分部出现经营亏损。[S4] 先核对整车贡献和售后能力，再决定增量投入。'
        ),
        kpis=[
            ['创新业务增收贡献', contribution, '2025 年占集团收入净增量 [S1]'],
            ['手机×AIoT 毛利占比', legacy_gp_share, '2025 年占集团毛利 [S1]'],
            ['创新业务收入同比', q_yoy, '2026 年第三季度单季 [S4]'],
        ],
        chart=dict(title='2025 年各业务收入变动（亿元）[S1]',
                   labels=['手机', 'IoT及生活', '互联网服务', '手机分部其他', '创新业务分部'],
                   series={'同比增减': [float(Decimal(delta[i]) / 100_000) for i in (0, 1, 2, 3, 5)]}),
        sections=sections,
        checks=[
            ['创新业务增收贡献 [S1]', f'（{_FY25[5]:,} − {_FY24[5]:,}）÷（{_FY25[6]:,} − {_FY24[6]:,}），均为千元', contribution],
            ['手机×AIoT 毛利占比 [S1]', f'{_GP25[4]:,} 千元 ÷ {_GP25[6]:,} 千元', legacy_gp_share],
            ['交付量影响 [S2]', f'（{_UNITS[1]:,} − {_UNITS[0]:,}）辆 × {_ASP[0]:,} 元/辆 ÷ 1 亿', _fmt(volume) + ' 亿元'],
            ['均价及结构影响 [S2]', f'{_UNITS[1]:,} 辆 ×（{_ASP[1]:,} − {_ASP[0]:,}）元/辆 ÷ 1 亿', _fmt(price_mix) + ' 亿元'],
            ['分部单季收入同比 [S4]', f'（{_Q3_REVENUE[1]:,} 千元 ÷ {_Q3_REVENUE[0]:,} 千元）− 1', q_yoy],
            ['分部单季毛利率 [S4]', f'{_Q3_GROSS[1]:,} 千元 ÷ {_Q3_REVENUE[1]:,} 千元', margins[1]],
        ],
        gaps=[
            '汽车财务团队需提供分车型折扣、材料、物流、质保及分摊成本，区分整车、AI 与其他业务贡献。',
            '渠道团队需提供经用户授权并脱敏的触达、试驾、订单、退订和交付记录，以及同期可比门店成本。',
            '交付与服务团队需补充订单覆盖期、可用产能、返修率和维修等待时间，核对扩张是否超出履约能力。',
        ],
        sources=_sources(),
    )
