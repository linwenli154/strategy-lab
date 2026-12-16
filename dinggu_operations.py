"""Day 18 · 顶固集创经营复盘。公开年报摘数，离线复算，不触发模型或网络。"""
from decimal import Decimal as D, ROUND_HALF_UP, localcontext


# Each pair is FY24 comparative / FY25, RMB, as disclosed on p. 18 of S1.
_TOTAL = (D('1026653379.65'), D('846889988.87'))
_MANUFACTURING = (D('1008283297.67'), D('826075542.71'))
_OTHER = ('其他业务', D('18370081.98'), D('20814446.16'))
_PRODUCTS = (
    ('定制衣柜及配套家居', D('548101008.51'), D('409560645.52')),
    ('精品五金', D('398756125.82'), D('358643255.75')),
    ('定制门窗', D('61426163.34'), D('57871641.44')),
    _OTHER,
)
_CHANNELS = (
    ('经销', D('603438743.55'), D('507875134.42')),
    ('大宗', D('394533204.79'), D('307334070.89')),
    ('直营', D('10311349.33'), D('10866337.40')),
    _OTHER,
)
# FY24 original presentation, S2 pp. 22–23.
_DEALER_24, _FITOUT_24 = D('535248446.90'), D('68190296.65')
_AREA = (D('287.55'), D('196.77'))  # 万平方米, S1 p. 19 / S2 p. 23
_COSTS = (D('433766978.73'), D('301032996.50'))  # 元, S2 p. 23 / S1 p. 19
_INDUSTRY_PCT = D('-10.7')  # NBS, S3, annual turnover change (%)
_WAN = D('10000')


def _sources():
    cninfo = 'https://static.cninfo.com.cn/finalpage/'
    nbs = 'https://www.stats.gov.cn/sj/zxfb/202601/'
    return [
        dict(id='S1', title='顶固集创 2025 年年度报告',
             url=cninfo + '2026-04-27/1225185869.PDF',
             locator='第 18–20 页收入、成本、实物销量与合并范围，第 121 页收入确认',
             excerpt='2025 年营业收入 846,889,988.87 元。经销上年比较数 603,438,743.55 元。'),
        dict(id='S2', title='顶固集创 2024 年年度报告',
             url=cninfo + '2025-04-21/1223149737.PDF',
             locator='第 22–23 页营业收入构成、分产品成本、销售模式和实物销量',
             excerpt='2024 年经销 535,248,446.90 元，整装 68,190,296.65 元。'),
        dict(id='S3', title='国家统计局 · 2025 年全国规模以上工业企业利润增长 0.6%',
             url=nbs + 't20260127_1962382.html',
             locator='表 3 分行业，家具制造业，营业收入及同比',
             excerpt='2025 年规上家具制造业营业收入 6,125.1 亿元，同比下降 10.7%。'),
        dict(id='S4', title='国家统计局 · 2025 年全国房地产市场基本情况',
             url=nbs + 't20260119_1962324.html',
             locator='表 1 房屋竣工面积，其中住宅',
             excerpt='2025 年住宅竣工 42,830 万平方米，同比下降 20.2%。'),
        dict(id='S5', title='国家统计局 · 2025 年 12 月份社会消费品零售总额增长 0.9%',
             url=nbs + 't20260119_1962323.html',
             locator='主要数据表，限额以上单位商品零售，家具类，1–12 月累计列',
             excerpt='全年家具类零售额 2,092 亿元，名义增速 14.6%。'),
    ]


def _change(old, new):
    return (new - old) * 100 / old


def _fmt(number):
    return f"{number.quantize(D('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _wan(amount):
    return _fmt(amount / _WAN)


def _line(label, old, new):
    return [label, _wan(old), _wan(new), _wan(new - old), _fmt(_change(old, new)) + '%',
            _fmt((new - old) * 100 / _TOTAL[0])]


def _bridge(items):
    # Reconcile both periods before rounding. Never use a balancing plug.
    for index, total in enumerate(_TOTAL, 1):
        segment = sum(row[index] for row in items[:-1])
        if segment != _MANUFACTURING[index - 1] or segment + items[-1][index] != total:
            raise ValueError(f'请复核 {2023 + index} 年收入分类，分项与原表不一致。')
    return [_line(*item) for item in items] + [_line('合计', *_TOTAL)]


def _wardrobe():
    _, r0, r1 = _PRODUCTS[0]
    q0, q1 = _AREA
    # Base-period implied RMB per m². Preserve the interaction in the mix term.
    p0, p1 = r0 / (q0 * _WAN), r1 / (q1 * _WAN)
    volume = r0 * (q1 - q0) / q0
    mix = (r1 - r0) - volume
    return dict(p0=p0, p1=p1, volume=volume, mix=mix, gross0=r0-_COSTS[0], gross1=r1-_COSTS[1])


def build():
    """Return a fresh JSON-compatible archive, with evidence separate from interpretation."""
    with localcontext() as ctx:
        ctx.prec = 40
        ctx.rounding = ROUND_HALF_UP
        return _build()


def _build():
    old, new = _TOTAL
    drop = old - new
    _, r0, r1 = _PRODUCTS[0]
    share = _fmt((r0 - r1) * 100 / drop)
    growth = _fmt(_change(old, new))
    industry = _change(*_MANUFACTURING)
    gap = _fmt(industry - _INDUSTRY_PCT)
    product_rows = _bridge(_PRODUCTS)
    channel_rows = _bridge(_CHANNELS)
    _, dealer0, dealer1 = _CHANNELS[0]
    if _DEALER_24 + _FITOUT_24 != dealer0:
        raise ValueError('经销上年比较数与原列经销、整装之和不一致，请复核两份年报。')
    q0, q1 = _AREA
    wardrobe = _wardrobe()
    p0, p1 = wardrobe['p0'], wardrobe['p1']
    gp0, gp1 = wardrobe['gross0'], wardrobe['gross1']
    volume, mix = wardrobe['volume'], wardrobe['mix']
    columns = ['项目', '2024 万元', '2025 万元', '增减万元', '同比', '影响百分点']

    return dict(
        title='顶固集创 · 收入下滑的主因',
        subject='广东顶固集创家居股份有限公司（300749）',
        period='2024–2025 年度 · 合并口径',
        question='顶固集创收入降在哪里？行业走弱能解释多少，下一步应先查什么？',
        summary=(f'2025 年收入减少 {_wan(drop)} 万元，定制衣柜及配套家居占净降额 {share}%。'
                 '该品类销量下滑，单位面积收入上升只抵消了部分损失。优先核查经销终端订单与大宗项目验收，'
                 '现有数据不足以把缺口分配给行业和企业自身。[S1][S2][S3]'),
        kpis=[
            ['营业收入', f'{_fmt(new / 10**8)} 亿元', f'合并口径同比 {growth}% [S1]'],
            ['衣柜及配套家居', f'{share}%', '占公司收入净降额 [S1]'],
            ['制造业务增速差', f'{gap} 个百分点', '相对全国规上家具制造业 [S1][S3]'],
        ],
        chart=dict(title='各产品收入对比（万元）[S1]', labels=['衣柜及配套', '精品五金', '定制门窗', '其他业务'],
                   series={str(2023+i) + ' 年': [float(row[i] / _WAN) for row in _PRODUCTS] for i in (1, 2)}),
        sections=[
            dict(title='产品拆分 · 衣柜及配套家居贡献最大',
                 body=(f'衣柜及配套家居少收 {_wan(r0-r1)} 万元，拖累合并收入增速 {product_rows[0][5].lstrip("-")} 个百分点。'
                       '五金也下滑，其他业务增长提供小幅抵消。[S1]'),
                 columns=columns.copy(), rows=product_rows,
                 note=('影响百分点按分项增减额除以上年总收入计算。按元核对两年合计，表内万元独立舍入。'
                       '2024 年原列“定制生态门”，2025 年报以相同上年金额列为“定制门窗”。'
                       '2025 年新增纳尺家居并表，未剔除新增主体影响。[S1][S2]')),
            dict(title='量价拆分 · 销量下降，单位收入提高',
                 body=(f'公司将该品类销量下降主要归因于订单减少。[S1] 按上年单位收入估算，'
                       f'销量减少使收入下降 {_wan(-volume)} 万元，单位收入与结构变化抵消 {_wan(mix)} 万元。'
                       f'毛利率上升，毛利额仍减少 {_wan(gp0-gp1)} 万元。[S1][S2]'),
                 columns=['衣柜及配套家居', '2024 年', '2025 年', '变化'],
                 rows=[
                     ['销售面积（万平方米）', _fmt(q0), _fmt(q1), _fmt(_change(q0, q1)) + '%'],
                     ['单位收入（元/平方米）', _fmt(p0), _fmt(p1), _fmt(_change(p0, p1)) + '%'],
                     ['毛利率', _fmt(100*gp0/r0)+'%', _fmt(100*gp1/r1)+'%',
                      _fmt(100*(gp1/r1 - gp0/r0)) + ' 个百分点'],
                     ['毛利额（万元）', _wan(gp0), _wan(gp1), _wan(gp1-gp0)],
                 ],
                 note=('以收入表“家居”对应销量表“家具”估算，销售面积有舍入。单位收入混合折扣、品类和渠道结构，'
                       '不能据此认定单品提价。先算销量，交互影响归入单位收入与结构项。')),
            dict(title='渠道拆分 · 经销与大宗都需要核查',
                 body=(f'2024 年原报经销加整装等于后一年经销比较数。若直接拿原报经销作基数，会得到 '
                       f'{_fmt(_change(_DEALER_24, dealer1))}%，采用年报比较列则为 {_fmt(_change(dealer0, dealer1))}%。'
                       '经销少收金额较大，大宗降幅更深。[S1][S2]'),
                 columns=columns.copy(), rows=channel_rows,
                 note=('金额相等只能核对列示，不能反推 2025 年整装单独业绩。产品和渠道分属同一笔营收的两种拆法，'
                       '不能相加，也不能断定衣柜降额集中于经销。')),
            dict(title='行业参照 · 需求承压，企业原因还需另证',
                 body=('规上家具制造业收入下降与公司制造业务同向。住宅竣工收缩可能影响新房订单，'
                       '同期家具零售仍增长，需区分生产、交付与终端消费。[S1][S3][S4][S5]'),
                 columns=['2025 年指标', '同比', '能回答的问题'],
                 rows=[
                     ['公司家具制造业收入 [S1]', _fmt(industry)+'%', '剔除其他业务后的收入变化'],
                     ['规上家具制造业收入 [S3]', f'{_INDUSTRY_PCT}%', '全国生产端参照'],
                     ['住宅竣工面积 [S4]', '-20.2%', '新房交付环境'],
                     ['限上单位家具类零售额 [S5]', '+14.6%', '部分终端名义销售变化'],
                 ],
                 note=('公司制造收入含五金，产品结构、地区及统计范围与全国样本有别。增速差只提示调查方向，'
                       '不能认定为市场份额损失、执行失误或行业冲击的金额。')),
            dict(title='经营建议 · 先分清订单、库存和收入确认',
                 body=('经销收入按交运确认。大宗按合同履约责任分别核对签收、验收或对账。[S1] '
                       '建议先用订单号串联两年的签单、发货和确认日期，再决定是否调整促销。'),
                 columns=['优先核查', '若观察到', '拟采取的行动'],
                 rows=[
                     ['经销同店', '终端销量稳定，进货与库存同步下降', '先查去库存，暂缓全渠道降价'],
                     ['终端转化', '同店客流平稳，签单率下降', '按品类复盘流失订单和报价'],
                     ['大宗履约', '签单稳定，验收延期增加', '按项目排查安装与验收积压'],
                 ],
                 note='以上情形是待验证假设。若同期订单本身下降，应转查获客和中标率，不能继续用验收延迟解释。'),
        ],
        checks=[
            ['营业收入 [S1]', f'({new:,.2f} − {old:,.2f}) ÷ {old:,.2f}，金额为元', f'{growth}%'],
            ['衣柜占净降额 [S1]', f'({r0:,.2f} − {r1:,.2f}) ÷ {drop:,.2f}，金额为元', f'{share}%'],
            ['产品增减合计 [S1]', ' + '.join(f'({_fmt(b-a)})' for _, a, b in _PRODUCTS) + '，按表序，元', f'{_fmt(-drop)} 元'],
            ['渠道增减合计 [S1]', ' + '.join(f'({_fmt(b-a)})' for _, a, b in _CHANNELS) + '，按表序，元', f'{_fmt(-drop)} 元'],
            ['销量影响 [S1]', f'({q1} − {q0}) ÷ {q0} × {r0:,.2f} 元', f'{_fmt(volume)} 元'],
            ['单位收入与结构 [S1]', f'{r1:,.2f} − {r0:,.2f} − ({_fmt(volume)})，金额为元', f'{_fmt(mix)} 元'],
            ['衣柜毛利额 [S2]', f'2024 年 {r0:,.2f} − {_COSTS[0]:,.2f}，金额为元', f'{_fmt(gp0)} 元'],
            ['衣柜毛利额 [S1]', f'2025 年 {r1:,.2f} − {_COSTS[1]:,.2f}，金额为元', f'{_fmt(gp1)} 元'],
            ['经销比较基数 [S1][S2]', f'{_DEALER_24:,.2f} + {_FITOUT_24:,.2f}，金额为元', f'{dealer0:,.2f} 元'],
            ['制造增速差 [S1][S3]', f'({_MANUFACTURING[1]:,.2f} ÷ {_MANUFACTURING[0]:,.2f} − 1) × 100 − ({_INDUSTRY_PCT})',
             f'{gap} 个百分点'],
        ],
        gaps=[
            '缺少按产品和渠道交叉的订单明细。请按月、区域、门店和品类核对净签单、退单、折扣与实际交付。',
            '缺少同店客流、转化及经销商期初期末库存。先按门店编号匹配两期存续门店，隔离开关店影响。',
            '缺少大宗项目合同、验收、确认和回款台账。核对跨年项目，再区分订单流失、交付延期和回款风险。',
            '缺少同地区、同品类、同渠道的可比样本。取得可比数据前，不给行业因素与企业因素分摊降额。',
        ],
        sources=_sources(),
    )
