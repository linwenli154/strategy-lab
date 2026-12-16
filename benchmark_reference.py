"""Frozen context for 2025 cases. Sector totals do not establish firm performance."""

from decimal import Decimal as D, ROUND_HALF_UP

URL = 'https://www.stats.gov.cn/sj/zxfb/202601/t20260127_1962382.html'
# The comparable growth rates in NBS table 3 are published rates. Never infer
# national base-year totals by dividing this year's totals by the rates.
SECTORS = {
    'xiaomi': [('汽车制造业', '111,795.6', '+7.1%')],
    'changhong': [
        ('计算机、通信和其他电子设备制造业', '174,051.6', '+7.4%'),
        ('电气机械和器材制造业', '117,387.4', '+6.4%'),
    ],
}


def append_reference(doc, code):
    if code not in SECTORS:
        return doc
    if code == 'xiaomi':
        company, base, current, ref = '小米智能电动汽车', '321', '1,033', 'S2'
        description = (
            '小米的汽车业务仍在交付爬坡期。行业收入包含成熟车企与零部件企业，需结合交付量与售价核对增长来源。'
        )
        constraint = '汽车产品收入为公告约数，增速为估算。不能把不同基数下的增速差解释成市场份额变化。'
    else:
        company, base, current, ref = '四川长虹上市公司合并', *doc['sections'][0]['rows'][0][-2:], 'S1'
        description = '合并收入覆盖多类业务。分行业收入提供需求背景，利润和经营现金流仍要回到合并报表核对。'
        constraint = '两类行业的企业范围与合并范围不同。缺少各业务可比权重，不计算加权行业线或同业排名。'
    growth = ((D(current.replace(',', '')) / D(base.replace(',', '')) - 1) * 100).quantize(
        D('.01'), rounding=ROUND_HALF_UP
    )
    doc['sections'].append(
        dict(
            title='行业对标 · 2025 年营业收入',
            body=description,
            columns=['统计范围', '收入（亿元）', '同比'],
            rows=[
                [
                    company + ' [' + ref + ']',
                    '约 ' + current if code == 'xiaomi' else current,
                    f'约 {growth:+.2f}%',
                ]
            ]
            + [['全国规上' + industry + ' [S5]', total, rate] for industry, total, rate in SECTORS[code]],
            note=f'企业增速复算　（{current} ÷ {base} − 1）× 100%。' + constraint,
        )
    )
    doc['sources'].append(
        dict(
            id='S5',
            title='国家统计局 · 2025 年全国规模以上工业企业利润增长 0.6%',
            url=URL,
            locator='2026 年 1 月 27 日发布，表 3 分行业营业收入及同比增速，可比口径。',
            excerpt='。'.join(
                f'{label}营业收入 {amount} 亿元，同比 {rate}' for label, amount, rate in SECTORS[code]
            )
            + '。',
        )
    )
    return doc
