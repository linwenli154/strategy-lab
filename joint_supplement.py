"""Map objections to a small public evidence search, never to external free text."""

from __future__ import annotations

import re
from unicodedata import normalize

from official_transport import research_original as original_url


# Short, fixed directions to the local document reader. Only a public label
# and year in the study scope determine the actual directory lookups.
_MIX = '年报全文 分地区 收入构成 境外收入'
_SHARE = '年报全文 海外市占率 市场份额 行业地位'
_MARKET = '年报全文 市场份额 行业地位'
_CASH = '年报全文 经营活动现金流 变动原因 销售回款'
_COLLECTIONS = '年报全文 合并现金流量表 销售商品 提供劳务'
_BRIDGE = '年报全文 合并现金流量表 销售收现与经营净流量'
_BALANCE = '年报全文 合并资产负债表 应收账款 存货'
_WORKING = '年报全文 现金流量表补充资料 经营性应收应付'
_DEPTH = (
    ('销售收现与经营现金收支', _BRIDGE),
    ('期末应收账款与存货', _BALANCE),
    ('营运资金对经营现金流的调节', _WORKING),
)
_EXPENSES = '年报全文 合并利润表 期间费用'
_PURCHASES = '年报全文 合并现金流量表 购建长期资产支付的现金'
_CASH_REASON = '年报全文 经营现金流变动原因原句'
_EXPENSE_ROWS = ('销售费用', '管理费用', '研发费用', '财务费用')
_PURCHASE_ROW = '购建固定资产、无形资产和其他长期资产支付的现金'
# These are directions within the same annual filing. The paired operational
# tables use the same typed readers and reconciliations as the opening round.
_ADDITIONAL = (
    ('合并利润表期间费用', _EXPENSES, '盈利|费用|利润|杜邦|经营成本', {'expenses'}),
    ('购建长期资产支付的现金', _PURCHASES,
     '购建|固定资产|资本开支|资本支出|设备投资|投资活动|扩产(?:投资|投入|预算|资金|支出|决策)|资金约束|现金预算', {'purchases'}),
    ('产品与地区收入构成', '年报全文 专项组合',
     '产品|品类|收入结构|销售增长|销售增速|地区|区域收入|外销|内销|出口代工|需求疲软', {'product_mix', 'region_mix'}),
    ('实物产销存与分行业收入', '年报全文 专项量价', '实物|产销|销量|库存|量价', {'quantity', 'business_mix'}),
    ('销售模式收入与毛利', '年报全文 专项渠道', '渠道|销售模式|直销|经销|分销', {'channel_mix', 'margin'}),
    ('经营现金流变动的公司解释', _CASH_REASON,
     '现金流.{0,18}(?:归因|原因|源于|解释|回款|驱动|带动)|(?:回款|归因).{0,12}现金流', {'cash_reason'}),
)
FULL_REPORT_QUERIES = frozenset(q for _, q, _, _ in _ADDITIONAL)
_HEDGE = '年报全文 套期业务实际损益金额'
_RISK = '年报全文 风险因素 汇率波动'
_CLIENTS = '年报全文 海外客户定点'
_CAPACITY = '年报全文 在建产能与利用率'
_PROJECT = '年报全文 境外在建项目投资进度'
_RIVALS = '年报全文 市场竞争加剧风险'
_STRATEGY = '年报全文 海外产能建设战略'
_BASELINE = '营业收入 归母净利润 海外投资年度基准'
_INVESTMENT = (_CLIENTS, '年报全文 分地区 境外收入', _CAPACITY, _BASELINE, _PROJECT, _RIVALS)
_STRATEGY_SHARE = _SHARE + ' 海外产能建设战略'
EXACT_QUERIES = frozenset((_MIX, _SHARE, _MARKET, _CASH, _COLLECTIONS, _HEDGE, _RISK,
                          _CLIENTS, _CAPACITY, _PROJECT, _RIVALS, _STRATEGY, _BRIDGE, _BALANCE, _WORKING)) | FULL_REPORT_QUERIES
# Only these fixed pairs may share one retrieval. Both passages must come
# from the same filing. Nothing supplied by the panel becomes a URL.
_WITH_HEDGE = {_SHARE: _SHARE + ' 套期损益', _MARKET: _MARKET + ' 套期损益'}
PAIRED_QUERIES = {q: (k, _HEDGE) for k, q in _WITH_HEDGE.items()}
PAIRED_QUERIES[_CASH] = (_CASH, _COLLECTIONS)
PAIRED_QUERIES[_BRIDGE] = (_BRIDGE, _CASH)
PAIRED_QUERIES[_STRATEGY_SHARE] = (_SHARE, _STRATEGY)
_FINANCE = '营业收入 归母净利润 年报核对'
_FOCI = (
    ('分地区收入与毛利率', _MIX, '境外|海外|出口|国外|分地区|分地域|国际市场|地域结构'),
    ('海外市场份额', _SHARE, '海外|境外|出口|国外|国际市场'),
    ('行业地位与市场份额', _MARKET, '市占|份额|占有率|同业|同行|竞争|行业地位'),
    ('经营现金流变动原因', _CASH, '现金流|经营现金|回款|现金净额|营运资[金本]|应收'),
    ('套期业务实际损益', _HEDGE, '套期|套保|对冲损益'),
    ('风险因素与对策', _RISK, '汇率|政策|关税|原材料|地缘|贸易壁垒|价格波动'),
    ('投资与资本支出', '年报全文 投资 资本支出', '资本支出|扩产|投资回报|项目投资|资本开支'),
    ('技术与研发', '年报全文 研发费用 技术创新', '研发|创新|技术|专利'),
    ('财务变化与口径', _FINANCE, '营收|营业收入|利润|盈利|归母|财务|净利|复算'),
    ('产品与经营模式', '年报全文 主营业务 主要产品', '业务|经营模式|客户|规模|产品'),
    ('战略与发展趋势', '年报全文 战略 发展趋势', '战略|发展趋势|行业趋势|发展规划'),
)
_CURRENT = ('年度统计原文', '统计公报 全年 产量 规模 收入')
_PREVIOUS = ('上年原值与同比口径', '统计公报 上年基数 规模 同比')


def investment_query(index, query):
    """Keep the panel's own search text, with a precise filing direction per seat."""
    prefix = _INVESTMENT[index]
    if query.startswith(prefix + ' ') or query == prefix:
        return query
    if prefix == _BASELINE:
        query = query.removeprefix('营业收入 归母净利润 ')
    elif index == 1:
        query = query.removeprefix('分地区 境外收入 ')
    return (prefix + ' ' + query).strip()


def investment_focus(query):
    return next((q for q in _INVESTMENT if query.startswith(q + ' ')), query)


def _investment_tasks(target):
    return [dict(topic=topic, query=q, target=target) for topic, q in (
        ('分地区收入与毛利率', _MIX), ('海外市场份额与产能战略', _STRATEGY_SHARE),
        ('经营现金流变动原因', _CASH))]


def _depth_tasks(target):
    return [dict(topic=topic, query=query, target=target) for topic, query in _DEPTH]


def _additional_tasks(run, tables=()):
    """No generic filler. A question can break ties but never manufacture a dispute."""
    from joint_rulings import _DISAGREE

    j = run['joint']
    concerns = ' '.join([str(v.get('reason', '')) for v in j.get('votes', ())
                         if v.get('choice') in ('保留', '退回')] + list(j.get('gaps', ())))
    challenges = ' '.join(text for row in j.get('challenges', ()) if (text := str(row.get('text', '')))
                          and (_DISAGREE.search(text) or re.search('待核|需核|尚未核|未能证实', text)))
    choices = []
    for topic, query, pattern, kinds in _ADDITIONAL:
        if not kinds.difference(tables):
            continue
        score = 8 * bool(re.search(pattern, concerns)) + 2 * bool(re.search(pattern, challenges))
        if score:
            score += bool(re.search(pattern, run.get('question', '')))
            choices.append((score, dict(topic=topic, query=query, target=j['target'])))
    choices.sort(key=lambda item: -item[0])
    return [task for _, task in choices]


def _uncovered_topics(run, topics, year):
    """Spend covered depth slots on different statements, without adding calls."""
    from joint_factcheck import _source, _cash_rows
    from joint_operations import _table
    from joint_professional import _sources, active

    if not active(run):
        return topics
    target = run['joint']['target']
    covered, tables = set(), set()
    for source in _sources(run):
        data = _source(source, normalize('NFKC', target))
        if not data or data[:2] != ('composition', year) or source['title'].endswith('摘要'):
            continue
        text = data[2]
        rows = depth_rows(text, year)
        if '存货' in rows:
            covered.add(_BALANCE)
        elif '经营性应收项目的减少' in rows:
            covered.add(_WORKING)
        elif any(r['kind'] == 'cash_bridge' and r['verified'] for r in _cash_rows(source['id'], year, text)):
            covered.add(_BRIDGE)
        elif item := _table(text, year):
            tables.add(item[0])
        elif text.startswith('合并利润表 ') and all(k in text for k in _EXPENSE_ROWS):
            tables.add('expenses')
        elif text.startswith('合并现金流量表 ') and _PURCHASE_ROW in text:
            tables.add('purchases')
    kept = [t for t in topics if t['query'] not in covered]
    if len(kept) == len(topics):
        return topics
    return (kept + _additional_tasks(run, tables))[:3]


def _company_topics(target, ranked, question):
    """Respect explicit non-cash subjects, then cover distinct statement types."""
    defaults = _depth_tasks(target)
    direct = {q for _, q, pattern in _FOCI if re.search(pattern, question)}
    if re.search('回款|现金流|现金净额|营运资[金本]|应收|存货|库存|经营质量', question):
        # The same cash-flow change should not consume all three lookups.
        direct &= {_MIX, _SHARE, _MARKET, _HEDGE, _RISK}
    else:
        direct.discard(_FINANCE)
    focus = [task for _, task in ranked
             if task['query'] in direct or task['query'] in {_WITH_HEDGE[q] for q in direct if q in _WITH_HEDGE}]
    if not focus and not direct and not re.search('经营质量|盈利|营收|财务|存货|库存', question):
        focus = [task for score, task in ranked if score >= 8 and task['query'] not in (_CASH, _FINANCE)]
    return (focus[:2] + defaults)[:3]


def _scope(run):
    from joint_search import _target, _text

    target = run['joint']['target']
    safe = _text(target, 2048)
    return _target(safe, '') if safe else None


def _industry_tasks(target, year, *, trend=False):
    tasks = [dict(topic=_CURRENT[0], query=_CURRENT[1], target=target)]
    # A single specified year allows the prior-year denominator. Never
    # replace part of a ticker, a different year or a multi-period target.
    if re.findall(r'(?<!\d)20\d{2}(?!\d)', target) == [str(year)] and year > 2000:
        prior = re.sub(rf'(?<!\d){year}(?!\d)', str(year - 1), target)
        tasks.append(dict(topic=_PREVIOUS[0], query=_PREVIOUS[1], target=prior))
        # Re-reading the two opening bulletins cannot resolve a trend
        # objection. Retrieve a third independent vintage in the same scope.
        if trend and year > 2001:
            older = re.sub(rf'(?<!\d){year}(?!\d)', str(year - 2), target)
            tasks.append(dict(topic='再上年原值与趋势', query='统计公报 再上年原值 趋势核对', target=older))
    return tasks


_POSTAL_COMPLEMENT = {'快递': '快递业务收入', '快递业务量': '快递业务收入', '快递业务收入': '快递业务量'}


def complement(scope):
    if scope and scope[2] and (metric := _POSTAL_COMPLEMENT.get(scope[0])):
        return '统计公报 补查' + metric


def _industry_plan(run, scope):
    j = run['joint']
    target = j['target']
    tasks = _industry_tasks(target, scope[3], trend=j.get('ballot_quality_version') == 1)
    if j.get('cross_version') == 1 and (query := complement(scope)):
        tasks.insert(0, dict(topic='同年快递量收核对', query=query, target=target))
    return tasks[:3]


def plan(run):
    """Stable, at most three topics. Panel statements affect ranking only."""
    j = run['joint']
    target = j['target']
    scope = _scope(run)
    if not scope:
        return []
    if scope[2]:
        return _industry_plan(run, scope)
    if (j.get('continuation') or {}).get('action') == 'overseas_investment':
        return _investment_tasks(target)

    def records(key, field):
        return ' '.join(str(row.get(field, '')) for row in j.get(key, ())
                        if row.get('choice') != '同意')

    concerns = records('votes', 'reason') + ' ' + ' '.join(j.get('gaps', ()))
    challenges = records('challenges', 'text')
    question = run['question']
    context = ' '.join((question, concerns, challenges))
    overseas = bool(re.search('海外|境外|国外|国际市场|出口', context))
    ranked = []
    for topic, query, pattern in _FOCI:
        if query == _MARKET and overseas:
            continue
        if query == _SHARE:
            if not overseas:
                continue
            pattern = '竞争|市占|份额|市场地位|行业地位|占有率|同业'
        score = sum(weight for body, weight in ((concerns, 8), (question, 4), (challenges, 2))
                    if re.search(pattern, body))
        # Prioritize segment/market/causal claims explicitly requested by the
        # reader over generic mentions of strategy anywhere in the debate.
        if query in (_MIX, _SHARE, _MARKET, _CASH, _HEDGE) and re.search(pattern, question):
            score += 9
        # An already verified annual table is not a reason to revisit the
        # same page at the expense of a missing explanation or segment.
        if query == _FINANCE and any('营业收入同比' in x['label'] for x in j.get('checks', ())):
            score = min(1, score)
        if score:
            ranked.append((score, dict(topic=topic, query=query, target=target)))
    # Keep the two cash-flow excerpts together. If market evidence and
    # hedging are both requested, use the vacant second market slot.
    market = next((t for _, t in ranked if t['query'] in _WITH_HEDGE), None)
    if market and any(t['query'] == _HEDGE for _, t in ranked):
        market['query'] = _WITH_HEDGE[market['query']]
        market['topic'] += '与套期损益'
        priority = max(score for score, t in ranked if t is market or t['query'] == _HEDGE)
        ranked = [(priority if t is market else score, t) for score, t in ranked if t['query'] != _HEDGE]
    ranked.sort(key=lambda pair: -pair[0])
    baseline = dict(topic='财务变化与口径', query=_FINANCE, target=target)
    if j.get('research_depth_version') in (1, 2):
        topics = _company_topics(target, ranked, question)
    else:
        topics = [task for _, task in ranked[:3]] or [baseline]
    if j.get('cross_version') == 1:
        from joint_cross import comparisons
        pairs = comparisons(run.get('sources', []))
        if any(p['label'].endswith('数据冲突') for p in pairs):
            # The same cover table cannot resolve its own discrepancy. Look
            # for statement-level evidence, leaving the disputed rows flagged.
            topics = [t for t in _depth_tasks(target) if t not in topics] + topics
        elif not pairs and any(s.get('publisher') == '巨潮资讯网' and s.get('original_read')
                               and s.get('title','').endswith('年度报告摘要') for s in run.get('sources', [])):
            topics = [baseline] + [t for t in topics if t['query'] != _FINANCE]
    if j.get('research_depth_version') == 2:
        if j.get("opinion_format") == 2 and not j.get("continuation"):
            # A label at a page break is not a usable number. Revisit the
            # annual highlights before peripheral statements if a requested
            # metric did not reach the common evidence packet.
            rows = j.get("publication", {}).get("quote_choices", {})
            quoted = " ".join(re.sub(r"\s+", "", row["quote"]) for row in rows.values())
            missing = any(re.search(asked, question) and metric not in quoted for asked, metric in (
                ("营业收入|营收", "营业收入"), ("利润|盈利|归母", "净利润"),
                ("现金流|回款|经营现金", "经营活动产生的现金流量净额")))
            if missing and not any(p["label"].endswith("数据冲突") for p in j.get("checks", [])):
                topics = [baseline] + [t for t in topics if t["query"] != _FINANCE]
        return _uncovered_topics(run, topics[:3], scope[3])
    return topics[:3]


def lookup(run, task, searcher):
    """Use the live turn's existing metered session. No model-supplied URLs."""
    if not isinstance(task, dict):
        return []
    scope = _scope(run)
    if not scope:
        return []
    target = run['joint']['target']
    allowed = (_industry_plan(run, scope)
               if scope[2] else
               [dict(topic=name, query=q, target=target) for name, q, _ in _FOCI] +
               [dict(topic=name + '与套期损益', query=_WITH_HEDGE[q], target=target)
                for name, q, _ in _FOCI if q in _WITH_HEDGE])
    if not scope[2] and (run['joint'].get('continuation') or {}).get('action') == 'overseas_investment':
        allowed += _investment_tasks(target)
    elif not scope[2] and run['joint'].get('research_depth_version') in (1, 2):
        allowed += _depth_tasks(target)
        from joint_professional import active
        if run['joint']['research_depth_version'] == 2 and active(run):
            allowed += _additional_tasks(run)
    selected = next((t for t in allowed if all(task.get(k) == v for k, v in t.items())), None)
    if not selected:
        return []
    rows = searcher(selected['target'], selected['query'], limit=2)
    seen = {(s.get('url'), s.get('excerpt') or s.get('text')) for s in run.get('sources', ())}
    fresh = []
    for row in rows[:2]:
        if (not isinstance(row, dict) or row.get('original_read') is not True or row.get('joint_upload')
                or not original_url(row.get('url')) or row.get('kind') != '原文摘录'
                or not row.get('location') or not re.fullmatch('[a-f0-9]{64}', str(row.get('content_hash')))
                or not isinstance(row.get('text'), str) or not 12 <= len(row['text'].strip()) <= 550):
            continue
        key = row['url'], row['text'].strip()
        if key not in seen:
            fresh.append(dict(row))
            seen.add(key)
    return fresh


def _composition(pages, year):
    """Take two labelled slices of one table, even across a PDF page break."""
    header = re.compile(
        rf'单位\s*[：:]\s*(?:人民币)?(?:百万元|千元|万元|亿元|元)\s+(?:项目\s+)?'
        rf'{year}\s*年\s+{year-1}\s*年\s+同比增减\s+金额\s+占营业收入比重\s+金额\s+占营业收入比重\s+'
        r'营业收入合计\s+[\d,.]+\s+100(?:\.0+)?%\s+[\d,.]+\s+100(?:\.0+)?%\s+[+-]?[\d.]+%')
    geography = re.compile(
        r'分(?:地区|地域|区域)\s+(?:(?:境内|国内)\s+[\d,.\s%+-]{5,110}?)?'
        r'(?:境外|国外|海外)\s+[\d,.]+\s+[\d.]+%\s+[\d,.]+\s+[\d.]+%\s+[+-]?[\d.]+%')
    for i, page in enumerate(pages):
        body = page['text']
        first = header.search(body)
        if not first:
            continue
        n = page['page']
        rest = body[first.end():]
        length = len(rest)
        if i+1 < len(pages) and pages[i+1]['page'] == n+1:
            rest += '\n' + pages[i+1]['text']
        last = geography.search(rest[:1600])
        if not last or re.search(r'单位\s*[：:]|调整前|调整后|季度|半年度|营业收入合计|毛利率', rest[:last.start()]):
            continue
        place = f'{n}–{n+1}' if last.end() > length else str(n)
        # The omission is explicit. No column/year/unit is inferred.
        return n, f'第 {place} 页（节选）', first[0] + ' 〔中间行省略〕 ' + last[0]
    return None


def _collections(pages, year, *, continuation=False):
    """Consolidated operating cash rows, never the parent statement or a note."""
    from joint_checks import _NUMBER

    heading = re.compile(
        rf'(?:^|[\n、.．])\s*(合并现金流量表\s+单位\s*[：:]\s*(?:人民币\s*)?(?:百万元|千元|万元|亿元|元)'
        rf'\s+项目\s+{year}\s*年度?\s+{year-1}\s*年度?\s+一、经营活动产生的现金流量[：:]'
        rf'\s+销售商品、提供劳务收到的现金\s+{_NUMBER}\s+{_NUMBER})[ \t]*(?=\n|$)')
    pair = rf'\s+{_NUMBER}\s+{_NUMBER}[ \t]*(?=\n|$)'
    inflow = re.compile('经营活动现金流入小计' + pair)
    outflow = re.compile('经营活动现金流出小计' + pair +
                         rf'\s+经营活动产生的现金流量净额\s+-?{_NUMBER}\s+-?{_NUMBER}[ \t]*(?=\n|$)')
    matches = [(i, m) for i, p in enumerate(pages) for m in heading.finditer(p['text'])]
    if len(matches) != 1:
        return None
    i, start = matches[0]
    n = pages[i]['page']
    rest = pages[i]['text'][start.end():]
    boundary = len(rest)
    if i + 1 < len(pages) and pages[i + 1]['page'] == n + 1:
        following = pages[i + 1]['text']
        if continuation:
            # Ignore only a repeated page header and the exact next folio.
            # Never strip a new statement, a unit declaration or a numeric row.
            title = pages[i]['text'].splitlines()[0].strip()
            if re.fullmatch(rf'[\u3400-\u9fffA-Za-z]{{2,46}}股份有限公司 *{year} *年年度报告全文', title):
                following = re.sub(rf'^\s*{re.escape(title)}[ \t]*\n\s*{n+1}[ \t]*\n', '', following, count=1)
        rest += '\n' + following
    # An adjacent page may already belong to another table. Stop before
    # new headings and keep only the sales row if the bridge is ambiguous.
    rest = re.split(r'单位\s*[：:]|调整前|调整后|重述|追溯|季度|半年度|母公司|现金流量表|'
                    r'二、投资活动|销售商品、提供劳务收到的现金', rest[:1600], maxsplit=1)[0]
    first, last = inflow.search(rest), outflow.search(rest)
    if not first or not last or first.end() > last.start() or any(
            rest[:last.end()].count(label) != 1 for label in
            ('经营活动现金流入小计', '经营活动现金流出小计', '经营活动产生的现金流量净额')):
        return n, f'第 {n} 页（节选）', start[1]
    place = f'{n}–{n+1}' if last.end() > boundary else str(n)
    excerpt = ' 〔中间行省略〕 '.join((start[1], first[0], last[0]))
    return n, f'第 {place} 页（节选）', excerpt


_OMIT = ' 〔中间行省略〕 '
_LOCAL_UNIT = r'单位\s*[:：]\s*(?:人民币\s*)?(百万元|千元|万元|亿元|元)'
_BALANCE_LABELS = ('应收账款', '存货')
_WORKING_LABELS = ('存货的减少', '经营性应收项目的减少', '经营性应付项目的增加')
_WORKING_HEADER = (r'现金流量表补充资料\s+' + _LOCAL_UNIT +
                   r'\s+补充资料\s+本期金额\s+上期金额\s+1[.．、]\s*将净利润调节为经营活动现金流量[：:]?')


def _balance_header(year):
    return (r'合并资产负债表\s+编制单位\s*[：:]\s*'
            rf'(?P<issuer>[\u3400-\u9fffA-Za-z]{{2,40}}股份有限公司)\s+{year}\s*年\s*12\s*月\s*31\s*日\s+'
            + _LOCAL_UNIT + r'\s+项目\s+期末余额\s+期初余额\s+流动资产[：:]')


def _depth_line(label):
    from joint_checks import _NUMBER

    if label in _BALANCE_LABELS:
        return rf'{label}[ \t]+({_NUMBER})[ \t]+({_NUMBER})'
    opposite = '减少' if label.endswith('增加') else '增加'
    return rf'{label}[(（]{opposite}以“[-－−]”号填列[）)][ \t]+(-?{_NUMBER})[ \t]+(-?{_NUMBER})'


def depth_rows(text, year):
    """Only accept an entire, ordered excerpt. Periods are explicitly labelled;
    year-end balances are not cash-flow reconciliation items."""
    if not isinstance(text, str) or len(text) > 550 or type(year) is not int:
        return {}
    text = ' '.join(normalize('NFKC', text).split())
    header, _, body = text.partition(_OMIT)
    if sheet := re.fullmatch(_balance_header(year), header):
        if sheet['issuer'].count('有限公司') != 1:
            return {}
        labels, unit, sep = _BALANCE_LABELS, sheet[2], _OMIT
    elif bridge := re.fullmatch(_WORKING_HEADER, header):
        labels, unit, sep = _WORKING_LABELS, bridge[1], ' '
    else:
        return {}
    values = re.fullmatch(sep.join(_depth_line(label) for label in labels), body)
    if not values:
        return {}
    return {name: (values[2*i+1], values[2*i+2], unit) for i, name in enumerate(labels)}


def _depth_passage(pages, query, year):
    """One original page and one statement. Require issuer or consolidated-note
    context before keeping exact labelled rows and their own column headings."""
    if not pages or type(year) is not int:
        return
    sheet = query == _BALANCE
    prefix = r'(?:^|\n)\s*(?:\d+[、.．]|\s*[（(]\d+[）)])?\s*'
    pattern = re.compile(prefix + r'(?P<heading>' + (_balance_header(year) if sheet else _WORKING_HEADER)
                         + r')[ \t]*\n')
    lines = _BALANCE_LABELS if sheet else _WORKING_LABELS
    cover = ''.join(pages[0]['text'][:1200].split())
    notes = False
    candidates = []
    for page in pages:
        body = page['text']
        if not sheet:
            # Only the supplemental table in the consolidated notes qualifies.
            for title in re.finditer(
                    r'(?m)^\s*[一二三四五六七八九十\d]+[、.．]\s*(合并|母公司)财务报表(?:主要)?项目注释\s*$',
                    body.split('现金流量表补充资料', 1)[0]):
                notes = title[1] == '合并'
            if not notes or '母公司财务报表' in body or '母公司现金流量表' in body:
                continue
        for match in pattern.finditer(body):
            if sheet and match['issuer'] not in cover:
                continue
            rest = body[match.end():]
            section = re.split('流动资产合计|非流动资产[：:]' if sheet else '经营活动产生的现金流量净额',
                               rest, maxsplit=1)[0]
            if re.search(r'单位\s*[:：]|调整前|调整后|母公司|重述|追溯|季度|半年度|资产负债表|现金流量表', section):
                continue
            cells = []
            for label in lines:
                hits = list(re.finditer(r'(?m)^[ \t]*(' + _depth_line(label) + r')[ \t]*$', section))
                if len(hits) != 1 or len(re.findall(r'(?m)^[ \t]*' + label + r'(?=[ \t（(]|$)', section)) != 1:
                    break
                cells.append(hits[0])
            if len(cells) != len(lines):
                continue
            if any(a.end() >= b.start() or (not sheet and section[a.end():b.start()].strip())
                   for a, b in zip(cells, cells[1:])):
                continue
            data = _OMIT.join(cell[1] for cell in cells) if sheet else section[cells[0].start():cells[-1].end()]
            excerpt = ' '.join((match['heading'] + _OMIT + data).split())
            if len(excerpt) <= 320 and depth_rows(excerpt, year):
                n = page['page']
                candidates.append((n, f'第 {n} 页（节选）', excerpt))
    if len(candidates) == 1:
        return candidates[0]


def _statement_passage(pages, query, year):
    """A two-period consolidated statement, optionally across one verified folio."""
    from joint_checks import _NUMBER

    if not pages or type(year) is not int:
        return
    expenses = query == _EXPENSES
    title = '合并利润表' if expenses else '合并现金流量表'
    labels = _EXPENSE_ROWS if expenses else (_PURCHASE_ROW,)
    header = re.compile(r'(?m)^[ \t]*(?:\d+[、.．][ \t]*)?(' + title + r'\s+' + _LOCAL_UNIT
                        + rf'\s+项目\s+{year}\s*年度\s+{year-1}\s*年度)[ \t]*$')
    hits = [(i, m) for i, p in enumerate(pages) for m in header.finditer(p['text'])]
    if len(hits) != 1:
        return
    i, head = hits[0]
    n = pages[i]['page']
    body = pages[i]['text'][head.end():]
    boundary = len(body)
    if i + 1 < len(pages) and pages[i+1]['page'] == n + 1:
        running = pages[i]['text'].splitlines()[0].strip()
        nxt = pages[i+1]['text'].splitlines()
        if (len(nxt) > 2 and nxt[0].strip() == running and nxt[1].strip() == str(n + 1)
                and re.fullmatch(rf'[\u3400-\u9fffA-Za-z]{{2,46}}股份有限公司 *{year} *年年度报告全文', running)
                and running.split(str(year))[0].strip() in pages[0]['text'][:1200]):
            body += '\n' + '\n'.join(nxt[2:])
    body = re.split(r'单位\s*[:：]|调整[前后]|追溯|重述|母公司|合并(?:利润表|现金流量表|资产负债表)|季度|半年度',
                    body, maxsplit=1)[0]
    value = ('-?' if expenses else '') + _NUMBER
    pair = rf'[ \t]+{value}[ \t]+{value}[ \t]*'
    block = r'\n[ \t]*'.join(label + pair for label in labels)
    matched = re.search(r'(?m)^[ \t]*' + block + '$', body)
    if not matched or any(len(re.findall(r'(?m)^[ \t]*' + label, body)) != 1 for label in labels):
        return
    if not expenses:
        sections = re.findall(r'(?m)^[ \t]*([一二三四五六]、[^\n：:]+)[：:]', body[:matched.start()])
        if not sections or sections[-1] != '二、投资活动产生的现金流量':
            return
    place = f'{n}–{n+1}' if matched.end() > boundary else str(n)
    excerpt = ' '.join((head[1] + _OMIT + matched[0]).split())
    return n, f'第 {place} 页（节选）', excerpt


def _projects(pages):
    """Extract named projects only under the original unit and exact column order."""
    from joint_checks import _NUMBER

    # Line breaks split the project names and column labels. Preserve numeric
    # separators and do not combine numbers across pages or unrelated tables.
    def compact(raw):
        return re.sub(r'(?<=[\u3400-\u9fff，：、]) +(?=[\u3400-\u9fff，：、])',
                      '', ' '.join(raw.split()))

    start = re.compile(r'正在进行的重大的非股权投资情况.{0,20}?'
                       r'(单位[：:]\s*(?:人民币)?(?:百万元|千元|万元|亿元|元))')
    header = ('项目名称投资方式是否为固定资产投资投资项目涉及行业本报告期投入金额'
              '截至报告期末累计实际投入金额资金来源项目进度')
    row = re.compile(
        r'(?<![\u3400-\u9fff])(?:海外|境外|匈牙利|印度尼西亚|德国|西班牙|越南|墨西哥|泰国|马来西亚|美国)'
        r'[\u3400-\u9fff]{1,32}?项目自建是[\u3400-\u9fff]{2,24} '
        rf'{_NUMBER} {_NUMBER} [\u3400-\u9fff、]{{1,18}}资金建设中')
    for i, page in enumerate(pages):
        body = compact(page['text'])
        first = start.search(body)
        if not first:
            continue
        n = page['page']
        rest = body[first.end():]
        place = str(n)
        if not rest.strip() and i + 1 < len(pages) and pages[i + 1]['page'] == n + 1:
            rest = compact(pages[i + 1]['text'])
            place = f'{n}–{n+1}'
        lead, sep, table = rest.partition(header)
        if not sep or len(lead) > 90 or re.search('单位|调整|重述', lead):
            continue
        table = re.split(r'合计|单位[：:]|项目名称|调整前|调整后|重述', table, maxsplit=1)[0]
        rows = row.findall(table)
        if rows and len(rows) == len(set(rows)):
            excerpt = first[1] + ' ' + sep + ' 〔节选〕 ' + ' 〔节选〕 '.join(rows[:2])
            if len(excerpt) <= 255:
                return n, f'第 {place} 页（节选）', excerpt
    return None


def _capacity(pages):
    """Company product capacity is not a particular plant's utilization."""
    from joint_checks import _NUMBER

    pattern = re.compile(
        r'(?:^|\n)\s*(项目\s+产能\s+在建产能\s+产能利用率\s+产量\s+'
        rf'[\u3400-\u9fff]{{2,16}}[（(][A-Za-z\u3400-\u9fff]{{1,12}}[）)]\s+'
        rf'{_NUMBER}\s+{_NUMBER}\s+{_NUMBER}[%％]\s+{_NUMBER})[ \t]*(?=\n|$)')
    for page in pages:
        match = pattern.search(page['text'])
        if match:
            n = page['page']
            return n, f'第 {n} 页（节选）', match[1]
    return None


def passage(pages, query, year):
    """Narrow to an actual filing statement without splicing unrelated data."""
    if query == _CASH_REASON:
        # The sales row is a subset of the existing cash bridge. A new
        # management explanation is required; another crop is not evidence.
        query = _CASH
    if query == _MIX:
        return _composition(pages, year)
    if query == _COLLECTIONS:
        return _collections(pages, year)
    if query == _BRIDGE:
        return _collections(pages, year, continuation=True)
    if query in (_BALANCE, _WORKING):
        return _depth_passage(pages, query, year)
    if query in (_EXPENSES, _PURCHASES):
        return _statement_passage(pages, query, year)
    if query == _PROJECT:
        return _projects(pages)
    if query == _CAPACITY:
        return _capacity(pages)
    if query not in (_SHARE, _MARKET, _CASH, _RISK, _HEDGE, _CLIENTS, _STRATEGY, _RIVALS):
        return None
    candidates = []
    for page in pages:
        for raw in re.split(r'[。；！？]', page['text']):
            if query == _CASH:
                # A table often directly precedes the first narrative
                # sentence, separated by a newline rather than a full stop.
                starts = list(re.finditer(
                    r'(?:^|\n)\s*(?:(?:报告期内|本期|本年度|20\d{2}\s*年)[，, ]*)?(?:公司|本集团)?经营活动产生的现金', raw))
                if starts:
                    raw = raw[starts[-1].start():]
            sentence = ' '.join(raw.split())
            if not 12 <= len(sentence) <= 300:
                continue
            has_date = bool(re.search(rf'(?<!\d){year}\s*年', sentence))
            if query == _CLIENTS:
                if not (re.search('海外客户|境外客户', sentence) and re.search('定点|签约|订单', sentence)):
                    continue
                score = 3 * ('报告期内' in sentence) + 2 * ('定点' in sentence)
            elif query == _STRATEGY:
                if not (re.search('海外产能|境外产能', sentence) and re.search('建设|运营|规划', sentence)):
                    continue
                score = 3 * ('全球化' in sentence) + 2 * ('公司将' in sentence)
            elif query == _RIVALS:
                if not (re.search('竞争加剧|竞争激烈', sentence) and re.search('产能|供需|供给', sentence)):
                    continue
                score = 3 * ('风险' in sentence) + 2 * ('扩张' in sentence)
            elif query in (_MARKET, _SHARE):
                if not re.search('市场份额|市占率|市场占有率', sentence) or not re.search(r'\d\s*[%％]', sentence):
                    continue
                regional = bool(re.search('海外|境外|国外|国际市场', sentence))
                if query == _SHARE and not regional:
                    continue
                score = 3 * has_date + 2 * bool(re.search('根据|据|统计|来源', sentence))
            elif query == _CASH:
                if not (re.search(r'经营活动产生的现金流(?:量)?净额|经营现金流|经营活动现金流', sentence)
                        and re.search('主要|系|原因|导致|由于|回款', sentence)):
                    continue
                score = 3 * has_date + 2 * ('回款' in sentence)
            elif query == _HEDGE:
                compact = sentence.replace(' ', '')
                if (not re.search(r'套期(?:保值)?业务实际损益金额[为约]?[+-]?[\d,.]+(?:亿|万|千)?元', compact)
                        or re.search(r'预测|预计|季度|半年|上年|去年', compact)
                        or any(int(y) != year for y in re.findall(r'(?<!\d)(20\d\d)年', compact))):
                    continue
                score = 3 * has_date + 2 * ('报告期内' in compact)
            else:
                if not re.search('汇率波动|汇率风险|贸易壁垒|关税风险|原材料价格波动|地缘政治', sentence):
                    continue
                score = 3 * ('公司' in sentence) + 2 * ('风险' in sentence)
            n = page['page']
            candidates.append((score, (n, f'第 {n} 页', sentence)))
    return max(candidates, key=lambda x: x[0])[1] if candidates else None
