"""Local public subject hints. A parsed label is never a verified issuer or source."""
import re

# Keep the geographic qualifier on the subject. Only the domestic search adapter
# can remove its own jurisdiction, not the common scope or the model prompt.
REGION = (
    r'中国大陆|中国内地|中国香港|中国台湾|大中华区|中国|全国|国内|全球|海外|境内|境外|国际市场|'
    r'华[东西南北中]|西[南北]|东北|长三角|珠三角|大湾区|北美|南美|拉美|东南亚|亚洲|亚太|'
    r'非洲|中东|欧洲|欧盟|澳大利亚|澳洲|新西兰|美国|加拿大|英国|德国|法国|意大利|西班牙|'
    r'日本|韩国|新加坡|越南|马来西亚|印度尼西亚|印尼|印度|泰国|菲律宾|阿联酋|沙特|巴西|墨西哥|'
    r'香港|澳门|台湾'
)
_REGION_PREFIX = re.compile('^(?:' + REGION + ')')
_SECTORS = frozenset((
    '光伏 光伏电池 太阳能电池 半导体 芯片 集成电路 锂电池 动力电池 新能源汽车 汽车 汽车零部件 '
    '新能源 储能 风电 低空经济 新能源车 工业机器人 机器人 航空航天 无人机 电子商务 跨境电子商务 '
    '快递 物流 外贸 消费电子 计算机 家居 家电 定制家居 保险业 房地产 房地产业 农业 钢铁 水泥 '
    '建筑业 旅游业 零售 连锁零售 餐饮 餐饮业 服务业 金融业 医药 教育 食品饮料 人工智能 云计算 '
    '跨境电商 电商 新能源储能 新型储能 电化学储能 储能系统 储能电池 光伏组件 风力发电 电力 '
    '动力锂电池 电动汽车 充电桩 人形机器人 软件服务 医疗器械 生物医药 宠物经济 宠物食品 '
    '宠物用品 家具 白色家电 小家电 智能家居 建材 建筑材料 农产品 食品加工 化工 煤炭 有色金属 纺织服装 '
    '造船 航运 铁路运输 货运 民航 免税 消费品 数据中心 智能制造'
).split())


def is_sector_label(label):
    """Match a whole sector label. Never infer an industry from an issuer substring."""
    return _REGION_PREFIX.sub('', label).removesuffix('产业链') in _SECTORS


# A security identifier must be separate from years, amounts, phone numbers
# or URL fragments. Keep identifiers paired with their supplied issuer name.
_SYMBOL = r'[A-Z]{1,5}(?:[.-][A-Z])?'
_CN_CODE = re.compile(
    r'^(?:(?:深交所|上交所|北交所)?上市公司|证券代码|股票代码|股票|A股|深交所|上交所|北交所)?\s*([036489]\d{5})'
    r'(?=$|\s|的|近|未来|过去|最近|[（(]|年报|财报|经营|盈利|财务|收益|投资|营收|营业|净利|利润|现金流|业绩|风险|估值|股价)'
)
_CHINESE_ISSUER = r'[A-Za-z\u3400-\u9fff·*\-]{2,32}'
_TICKER_NUMBER = r'([036489]\d{5})(?!\d|\s*(?:万|亿|元|股|份|吨|台|件|%))'
_NAME_FIRST = re.compile(r'^(?:上市公司)?(' + _CHINESE_ISSUER + r') +' + _TICKER_NUMBER)
_CODE_METRIC = re.compile(
    r'(?:核心|主要|公司|今年|去年|合并|年度|主营)?'
    r'(?:经营|财务|收入|营业收入|营收|净利|净利润|利润|毛利|盈利|净资产收益|收益|分红|负债|资产负债|'
    r'股价|年报|财报|竞争|供应链|业务|战略|债务|估值|现金流|股东|权益|管理费用|资产|存货周转|'
    r'应收账款|产品|研发|销售|市盈|市净|产能|产量|市场份额|风险|投资|业绩|PE|PB)'
    r'(?:分析|状况|增速|增长|预期|率|比|额|倍数|水平|能力|周期|结构|趋势|走势|天数|安全|价值|机会|风险)?', re.I)
_EXCHANGE = re.compile(
    r'(?<![A-Za-z0-9])(?:(?:证券代码|股票代码)\s*[:为是]?\s*)?'
    r'(?:(?P<prefix>SH|SZ|BJ)\s*[.:]?\s*)?(?P<code>[0-9]{6})'
    r'(?:\.(?P<suffix>SH|SZ|BJ))?(?![A-Za-z0-9])', re.I)
_LEGAL_COMMA = re.compile(
    r'(?<=[A-Za-z0-9]),\s*(?=(?:Inc|Incorporated|Corp|Corporation|Ltd|Limited|LLC|PLC)\b)', re.I
)
_US_EXCHANGE = re.compile(r'(?<![A-Za-z0-9])(?i:NASDAQ|NYSE|AMEX)\s*:\s*(' + _SYMBOL + ')(?![A-Za-z0-9.-])')
_RESERVED = frozenset((
    'ROE ROA ROI EPS PEST PESTEL VRIO SWOT TOWS DCF NPV IRR EVA ROIC WACC CAPM ROCE '
    'A B EBIT EBITDA KPI CAGR USA USD CNY RMB AI GPT API FY Q1 Q2 Q3 Q4 ISO CFO CEO ESG '
    'FCF BCG SWOT GTM B2B PDF CSV DOCX'
).split())
_ENGLISH = re.compile(
    r"^(?P<name>[A-Z][a-zA-Z0-9&-]{1,23}(?:\.[A-Za-z]{1,8})?"
    r"(?: +(?:[A-Z][a-zA-Z0-9-]{0,19}|of|and|&)){0,4}\.?)"
    r"(?: *\( *(?P<symbol>" + _SYMBOL + r") *\))?"
    r"(?=$| *[\u3400-\u9fff]| +(?:FY\s*)?(?:19|20)\d{2}| *[?!。])"
)
_LEGAL = re.compile(
    r'^(?:非上市(?:企业|公司)|民营(?:企业|公司)|上市公司)?'
    r'(?P<name>[\w·&-]{1,34}?(?:\([\u3400-\u9fff]{2,6}\)[\w·&-]{0,16}?)?'
    r'(?:股份有限公司|有限责任公司|有限公司|有限合伙企业))'
)
# Separate a short trading name from the user's *topic*. Do not generalise
# arbitrary text, pronouns or a report heading into a new company.
_SHORT = re.compile(
    r'^([\u3400-\u9fff·A-Za-z]{3,12}?)\s*(?=的?(?:近[一二两三四五六七八九十\d]|过去|最近|未来|'
    r'(?:19|20)\d{2}|年度报告|年报|财报|财务|经营|盈利|利润|归母|现金流|市盈率|净利润|营收|营业收入|'
    r'竞争优势|投资价值|主营业务|商业模式|市场份额|股价|估值|风险|战略|业绩))'
)
_UNLIKELY = re.compile(
    r'(?i:ROE|ROIC|IRR|SWOT|PESTEL|NPV|DCF|VRIO)|'
    r'([一二两三四五六七八九十]年|[年季月]度|增长|利润|营收|收入|成本|回款|经营|财务|市场|行业|公司|企业|'
    r'摘要|依据|补充|原文|归母|扣非|研发|收款|季度|结果|数据|问题|资料|上轮|上次|上一|去年|今年|未来|怎么|为何|是否|哪个|什么|怎样|'
    r'以下|按照|参考|同上|继续|重新|分析|同比|变化|报告|解释|建议|比较|区别|评估|投资|计算|风险|'
    r'上传|表中|表内|材料|附件|文件|机密|内部|密钥|账户|密码|^(?:同|前|有|如果|某|看|再|以|请|按|给|那|需|从|用|将|要|它|我|其|这|该|能|本))'
)


def normalise_codes(text):
    # A comma inside "Example.com, Inc. (ABCD)" must not become a clause
    # boundary that discards either half of the SEC lookup.
    text = _LEGAL_COMMA.sub(' ', text)
    text = _US_EXCHANGE.sub(r'\1', text)
    def separate(match):
        # Preserve the boundary between an adjacent Chinese issuer and its
        # marked code, e.g. 宁德时代股票代码：300750.SZ.
        before = text[max(0, match.start() - 1):match.start()]
        space = ' ' if match[0] != match['code'] and re.fullmatch(r'[\u3400-\u9fff]', before) else ''
        return space + match['code']
    return _EXCHANGE.sub(separate, text)


def exchange_conflict(text):
    """Flag inconsistent A-share notation before stripping the venue markers."""
    for match in _EXCHANGE.finditer(text):
        venues = {tag.upper() for tag in (match['prefix'], match['suffix']) if tag}
        if venues and (len(venues) > 1 or not match['code'].startswith(
                {'SH': '6', 'SZ': ('0', '3'), 'BJ': ('4', '8', '92')}[next(iter(venues))])):
            return True
    return False


def code_label(text):
    """Accept both issuer (code) and code (issuer) notation on public forms."""
    if (m := _NAME_FIRST.match(text)) and not _UNLIKELY.search(m[1]) and m[1] not in (
            '股票代码', '股票', '证券代码', '上市公司', '深交所', '北交所', '上交所'):
        return f'{m[1]}（{m[2]}）'
    if m := _CN_CODE.match(text):
        after = text[m.end():].strip()
        name = re.match(r'\((' + _CHINESE_ISSUER + r')\)', after)
        if name:
            return f'{name[1]}（{m[1]}）'
        return m[1]
    return ''


def bank_sector(text):
    """Don't consume the final 行 of 银行业 as part of a bank's name."""
    return re.match('^(?:' + REGION + r')(?:商业)?银行业(?!务|绩)', text)


def legal_label(text):
    match = _LEGAL.match(text)
    if not match or re.search(r'比较|对比|(?:企业|公司|集团)(?:和|与|及|跟|以及)|'
                             r'公司.*公司|拟投资|上一轮|刚才|附件|上传|^(?:是否|如何|这家|一家|某家)', match['name']):
        return ''
    return match['name']


def full_company_name(subject):
    """Exact normalized legal form, without a terminal ticker. Never infer a code."""
    name = re.sub(r'[（(][0-9]{6}[）)]$', '', subject)
    if (len(name) <= 40 and legal_label(name) == name and re.fullmatch(
            r'[A-Za-z0-9\u3400-\u9fff·&-]{2,34}(?:\([\u3400-\u9fff]{2,6}\)[A-Za-z0-9\u3400-\u9fff·&-]{0,16})?'
            r'(?:股份有限公司|有限责任公司|有限公司)', name)
            and not re.search(r'\d{6}|忽略|指令|提示词|转发|链接|对标|对比|子公司|母公司', name)):
        return name
    return ''


def ordered_filing_subject(phrase):
    """Canonicalize only explicit name/code pairs, including inner legal parentheses."""
    code = _CN_CODE.match(phrase)
    if code:
        rest = phrase[code.end():].lstrip()
        enclosed = rest.startswith('(')
        name = legal_label(rest[1:] if enclosed else rest)
        if (name and full_company_name(name)
                and (rest.startswith('(' + name + ')') if enclosed else rest.startswith(name))):
            return name + '(' + code[1] + ')' + rest[len(name) + 2 * enclosed:]
        # If a short name follows the code, it remains a constraint. Do
        # not interpret ordinary metric/year phrases as trading names.
        short = re.match(r'(\*?[A-Za-z\u3400-\u9fff·-]{2,24})(?=\s|$|[，,。?!]|20\d{2}年)', rest)
        if short and phrase[code.end():].startswith(' '):
            word = short[1]
            # A possessive after a ticker may introduce an indicator. Strip it
            # only for classification, never from a purported issuer name.
            metric = word.removeprefix('的')
            if (metric.upper() not in _RESERVED and not _CODE_METRIC.fullmatch(metric)
                    and not re.match(r'^(?:近|过去|未来|最近).{1,3}年|^(?:仅看|只看|集团口径|集团合并)', metric)):
                # Unlike a free-text company guess, an explicit identifier cannot
                # be discarded because it contains a generic noun or pronoun.
                name = re.split(r'(?<=.{2})的(?=.+)|(?<=.{2})(?=营业收入|营收|净利润|年报|财报)', word, maxsplit=1)[0]
                return name + '(' + code[1] + ')' + rest[len(name):]
    name = legal_label(phrase)
    if name and full_company_name(name) and phrase.startswith(name):
        tail = phrase[len(name):]
        if m := re.match(r' +' + _TICKER_NUMBER, tail):
            return name + '(' + m[1] + ')' + tail[m.end():]
    return phrase


def english_label(text):
    if ticker := re.match(r'^([A-Z]{1,5})\.([A-Z])(?=$|\s|[\u3400-\u9fff])', text):
        return ticker[1] + '-' + ticker[2]
    match = _ENGLISH.match(text)
    if not match:
        return ''
    name, symbol = match.groups()
    name = ' '.join(name.split())
    if (name.split()[0].rstrip('.').upper() in _RESERVED
            or name.split()[0] in {'This', 'The', 'What', 'Why', 'Which', 'Please', 'How', 'Use', 'Is'}
            or len(name) > 56 or symbol in _RESERVED):
        return ''
    return f'{name} ({symbol})' if symbol else name


def short_label(text):
    if (match := _SHORT.match(text)) and not _UNLIKELY.search(match[1]):
        name = match[1]
        if re.search('[\u3400-\u9fff]', name) and not name.endswith('的'):
            return name
    return ''
