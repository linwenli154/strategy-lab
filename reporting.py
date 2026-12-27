"""Local report assembly and portable exports; never performs a network request.

Model statements are kept distinct from verified records and deterministic
calculations. Only allowlisted project results enter exports, never configuration,
raw uploads, private conversation history, or model reasoning.
"""
from __future__ import annotations

from datetime import datetime
from html import escape
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import json
import math
import re

FONT_PATH = Path(__file__).parent / 'assets' / 'fonts' / 'NotoSansSC.ttf'
SECRET_NAMES = re.compile(r'(api[_ -]?key|authorization|access[_ -]?token|password|secret|credential)', re.I)
PRIVATE_QUERY = re.compile(r'(?:^|[-_])(?:key|token|sig|signature|auth|session|sessionid|email|phone|mobile)$', re.I)
_LINK = re.compile(r"""https?://[^\s<>"'，。；、）\])]+""", re.I)
_CREDENTIAL = re.compile(
    r"""(?i)["']?(?:api[_ -]?key|(?:access|refresh)[_ -]?token|password|secret|authorization|密码|密钥|令牌)"""
    r"""["']?\s*[:=：]\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:bearer\s+)?[^\s,;，；。}\]]+)"""
)
_CONTACT = re.compile(
    r'[a-zA-Z0-9._%+-]{1,64}@[a-zA-Z0-9.-]{1,200}\.[a-zA-Z]{2,63}'
    r'|(?<![\d.])(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d|\.\d|\s*(?:元|万|亿|件|股))'
    r'|(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)'
)
_FINANCIAL_LABEL = re.compile(r'(?:营收|收入|利润|现金流|负债|资产|总额|销售额|金额|成本|市值|规模|产量|销量|股本)\s*[为=:：]?\s*$')


def redact(value, secrets=()):
    """Last-line export protection, in addition to strict result allowlisting."""
    text = str(value if value is not None else '')
    for secret in secrets:
        if secret and len(str(secret)) >= 4:
            text = text.replace(str(secret), '[密钥已移除]')
    text = re.sub(r'\b(?:sk-(?:or-v1-)?|tvly-)[A-Za-z0-9_-]{8,}', '[密钥已移除]', text)
    text = re.sub(r'(?i)bearer\s+\S+', 'Bearer [密钥已移除]', text)
    text = re.sub(r'(?i)((?:api[_ -]?key|access[_ -]?token|password|secret)\s*[:=]\s*)(?:\[已移除\]|[^\s,;\]}]+)', r'\1[已移除]', text)
    return text


def _secrets(project):
    found = []
    def walk(v):
        if isinstance(v, dict):
            for k, item in v.items():
                if (SECRET_NAMES.search(str(k)) or str(k).lower() in ('key', 'model_key', 'search_key')) and isinstance(item, str):
                    found.append(item)
                elif isinstance(item, (dict, list, tuple)):
                    walk(item)
        elif isinstance(v, (list, tuple)):
            for item in v:
                walk(item)
    for key in ('config', 'connection', 'model_config', 'search_config'):
        walk(project.get(key, {}))
    return found


def safe_url(url):
    """Public source links only, with authentication query fields removed."""
    try:
        parts = urlsplit(str(url))
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
            return ''
        pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if not SECRET_NAMES.search(k) and not PRIVATE_QUERY.search(k) and not _CONTACT.search(v)]
        # Preserve numeric PDF page citations through both hyperlink exporters.
        page = (parts.fragment if parts.path.lower().endswith('.pdf') and
                re.fullmatch(r'page=[1-9][0-9]{0,4}', parts.fragment) else '')
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), page))
    except ValueError:
        return ''


def public_text(value):
    """Redact export text without changing stored source material or signed votes."""
    def mask(match):
        # A labelled 64-character edition digest can contain a phone-shaped
        # run of digits. Never exempt an adjacent contact or a free-form ID.
        line = match.string[match.string.rfind('\n', 0, match.start()) + 1:].split('\n', 1)[0]
        if re.fullmatch(r'(?:首稿|上版)?审议指纹 [a-f0-9]{64} *', line) and re.search('[a-f]', line):
            return match[0]
        # A reported whole-yuan revenue can have exactly the shape of a mobile number.
        if match[0].isdigit() and len(match[0]) == 11:
            prefix = match.string[max(0, match.start() - 24):match.start()]
            if _FINANCIAL_LABEL.search(prefix):
                return match[0]
        return '[个人信息已移除]'

    text = str(value if value is not None else '')
    text = _LINK.sub(lambda m: safe_url(m[0]) or '[链接已移除]', text)
    text = _CREDENTIAL.sub('[凭据已移除]', text)
    text = re.sub(r'(?<![a-zA-Z0-9])(?:sk-|tvly-)[A-Za-z0-9_-]{8,}', '[密钥已移除]', text)
    return _CONTACT.sub(mask, redact(text))


def _records(value):
    if isinstance(value, dict):
        return list(value.values())
    return value if isinstance(value, list) else []


def _num(value, decimals=0):
    if value is None:
        return '不适用'
    try:
        n = float(value)
        return f'{n:,.{decimals}f}' if math.isfinite(n) else '不适用'
    except (ValueError, TypeError):
        return '不适用'


def _plain(value):
    if isinstance(value, (list, tuple)):
        return '\n'.join(_plain(v) for v in value)
    if isinstance(value, dict):
        return '\n'.join(f'{k}：{_plain(v)}' for k, v in value.items()
                         if not SECRET_NAMES.search(str(k)))
    return str(value) if value is not None else ''


def _scenario(project):
    """Recalculate from current inputs, never trust an old report snapshot."""
    from analysis import simulate
    s = project.get('scenario') or {}
    baseline, current = s.get('baseline'), s.get('current')
    if not baseline or not current:
        return None
    keys = ('price', 'volume', 'cost', 'fixed', 'marketing', 'other')
    def params(v):
        missing=[k for k in keys[:4] if k not in v or v[k] is None]
        if missing:
            raise ValueError('缺少必要参数：'+', '.join(missing)+'；不能按零填补。')
        return {k: v.get(k, 0) for k in keys}
    try:
        bp, cp = params(baseline), params(current)
        base = simulate(**bp)
        now = simulate(**cp, target_profit=base['profit'])
    except (TypeError, ValueError, KeyError) as exc:
        return {'error': '情景参数无效，请返回战略推演核对：' + str(exc)}
    # The same Decimal-based calculation drives UI and exports, including edges.
    required = now['target_volume']
    increase = (required / bp['volume'] - 1) if required is not None and bp['volume'] else None
    rows = [
        ['售价（元/件）', _num(bp['price'], 2), _num(cp['price'], 2)],
        ['月销量（件）', _num(bp['volume']), _num(cp['volume'])],
        ['单位变动成本（元/件）', _num(bp['cost'], 2), _num(cp['cost'], 2)],
        ['月固定费用（元）', _num(bp['fixed']), _num(cp['fixed'])],
        ['额外营销及其他费用（元）', _num(bp['marketing'] + bp['other']), _num(cp['marketing'] + cp['other'])],
        ['月营业收入（元）', _num(base['revenue']), _num(now['revenue'])],
        ['月经营利润（元）', _num(base['profit']), _num(now['profit'])],
        ['经营利润率', f'{base["margin"]:.1%}' if base['margin'] is not None else '不适用', f'{now["margin"]:.1%}' if now['margin'] is not None else '不适用'],
        ['盈亏平衡销量（件）', _num(base['break_even']), _num(now['break_even'])],
        ['维持基准利润所需销量（件）', _num(simulate(**bp,target_profit=base['profit'])['target_volume']), _num(required)],
    ]
    return {'baseline': bp, 'current': cp, 'base_result': base, 'result': now,
            'target_volume': required, 'growth_required': increase, 'rows': rows,
            'source': s.get('source', '虚构月度数据' if project.get('mode') == 'demo' else '用户自定义假设'),
            'saved': s.get('saved', [])}


def build_report(project):
    """Build a current, auditable report without reading credentials or calling AI."""
    mode = project.get('mode', 'live')
    demo = mode == 'demo'
    secrets = _secrets(project)
    clean = lambda v: redact(_plain(v), secrets)
    run = project.get('run') or {}
    raw_model_report = run.get('report') or {}
    content = raw_model_report.get('content', raw_model_report.get('summary', '')) if isinstance(raw_model_report, dict) else raw_model_report
    stale_reasons=project.get('stale') or []
    model_stale=bool(run.get('data_stale'))
    has_evidence=any(isinstance(s,dict) and s.get('original_read') for s in _records(run.get('sources'))) or any(isinstance(c,dict) and c.get('status')=='valid' for c in _records(run.get('calculations')))
    if model_stale:
        content=''
        raw_model_report={}
    elif content and not has_evidence:
        content='尚无已读取原文或有效计算支持本次模型回答，暂不将其作为经营结论导出。请补齐证据后重新研究。'
        raw_model_report={}
    scenario = _scenario(project)
    sections, tables = [], []
    def section(title, text, table=None):
        entry = {'title': title, 'text': clean(text)}
        if table:
            entry['table'] = table
            tables.append(table)
        sections.append(entry)
    status = '预置案例，本地实时计算。全部企业、市场与财务数据均为虚构。未调用外部模型或联网服务。' if demo else 'AI 辅助研究平台。公开记录、模型分析、程序测算与用户假设分别标注。模型判断与行动建议仍需结合引用材料复核，不因读取了来源即视为全部结论已核验。'
    if model_stale:
        status+=' 旧模型结论已失效，已从本次报告移除；需根据更新后的证据重新研究。'
    if stale_reasons:
        status+=' 待更新事项：'+clean(stale_reasons)+'。本报告情景数值已按当前参数重算，仍需重新确认依赖旧数据的分析。'
    core = '尚无足够成果形成经营结论。请完成企业研究、核对财务数据或补充情景参数。'
    if scenario and not scenario.get('error'):
        current, base = scenario['result'], scenario['base_result']
        diff = current['profit'] - base['profit']
        target = scenario['target_volume']
        growth = scenario['growth_required']
        core = f'【程序测算】当前方案月经营利润 {_num(current["profit"])} 元，基准为 {_num(base["profit"])} 元，变化 {diff:+,.0f} 元。'
        if current['contribution'] <= 0:
            core += ' 单位贡献毛利不为正，扩大销量不会改善利润，不适用至少销量门槛。'+current.get('target_reason','')
        elif target is not None:
            core += f' 要维持基准利润，当前参数下月销量至少达到 {_num(target)} 件。'
            if current.get('target_reason'):
                core+=' '+current['target_reason']
            if growth is not None and growth > 0:
                core += f' 相对基准需增加 {_num(target - scenario["baseline"]["volume"])} 件，增长 {growth:.2%}。'
            core += ' 这是条件测算的达标门槛，不是市场需求预测。'
        else:
            core += ' 当前单位贡献毛利不为正，不能用扩大销量实现该正向利润目标。'
    if not demo and content:
        core = '【模型分析】\n' + clean(content) + ('\n\n' + core if scenario else '')
    section('执行摘要', status + '\n\n' + core)
    if demo:
        section('企业经营现状', '【预置内容】某虚构消费电子企业经营一款标准化产品。案例初始售价为 299 元/件，月销量为 10,000 件；经营分析采用月度人民币元口径。用户调整后的基准以本报告方案表为准。所有数字用于演示计算方法，不对应真实企业。')
        section('行业与竞争', '【预置内容】案例假设消费者对价格敏感，企业考虑降价扩大销量。竞争价格、需求弹性、渠道增量和市场总容量尚未实测，不能据此推断市场份额增幅。')
    else:
        section('企业经营现状', _plain(raw_model_report.get('business', '')) if isinstance(raw_model_report, dict) and raw_model_report.get('business') else '以本项目已读取的原始材料为依据；没有材料支持的企业或行业判断保持待核实。')
        section('行业与竞争', _plain(raw_model_report.get('industry', '')) if isinstance(raw_model_report, dict) and raw_model_report.get('industry') else '详见研究结论中的已引用证据。缺少同行、分部或市场原文时，不给出确定性竞争判断。')
    financial = project.get('financial') or {}
    metrics = _records(financial.get('metrics'))
    usable = [m for m in metrics if isinstance(m, dict)]
    if usable:
        periods = [str(m.get('period', '')) for m in usable if re.fullmatch(r'\d{4}(?:-\d{2}|-Q[1-4])?',str(m.get('period','')))]
        latest = max(periods) if periods else ''
        rows, input_rows, input_seen = [], [], set()
        for m in usable:
            if str(m.get('period', '')) != latest:
                continue
            val = m.get('value')
            unit = m.get('unit', '')
            name=m.get('name',m.get('id',''))
            percent=unit=='%' or (unit=='比率' and name not in ('流动比率','速动比率','现金流利润比','权益乘数'))
            value = (f'{float(val):.1%}' if percent and val is not None and math.isfinite(float(val)) else _num(val, 2))
            display_unit='%' if percent else ('倍' if unit=='比率' else unit)
            rows.append([clean(name), value, clean(display_unit), clean(m.get('reason') or m.get('formula', ''))])
            for record in m.get('inputs',[]):
                if not isinstance(record,dict):
                    continue
                identifier=(record.get('record_id',record.get('id','')),record.get('field',''))
                if identifier not in input_seen and record.get('value') is not None:
                    input_seen.add(identifier)
                    input_rows.append([clean(identifier[0]),clean(identifier[1]),clean(record.get('value'))])
        meta=financial.get('metadata',{})
        financial_text = f'【程序计算】期间 {latest}。来源：{clean(meta.get("source","用户提供"))}；币种：{clean(meta.get("currency","待确认"))}；金额单位：{clean(meta.get("unit","待确认"))}；期间口径：{clean(meta.get("period_basis","待确认"))}；范围：{clean(meta.get("scope","待确认"))}。'
        if demo:
            financial_text+=' 样例净利润采用经营利润减 25% 所得税的简化假设，不含利息；战略推演展示税前经营利润，两者不能混用。'
        if financial.get('issues'):
            financial_text += '\n数据检查：' + clean(financial['issues'])
        section('财务诊断', financial_text, {'headers': ['指标', '数值', '单位', '公式或不适用原因'], 'rows': rows})
        if input_rows:
            section('财务计算输入记录', '以下记录对应上表公式。空值表示缺少数据，不按零处理。', {'headers':['记录编号','字段','输入值'],'rows':input_rows})
    else:
        section('财务诊断', '尚未载入经核对的财务数据。缺少字段的指标不按零填补；条件测算中的经营利润与财报净利润不同。')
    if demo:
        section('核心问题与增长机会', '【预置假设】降价可以降低购买门槛，但必须用增量贡献毛利覆盖价格下降和新增费用。拟验证路径包括小范围价格测试、降本、渠道转化改善；机会排序需要实测数据。')
    else:
        section('核心问题与增长机会', _plain(raw_model_report.get('opportunities', '')) if isinstance(raw_model_report, dict) and raw_model_report.get('opportunities') else '以执行摘要中的证据和分析为准。仍需补齐：' + clean(run.get('gaps', run.get('missing', ['尚无独立核验的增长机会排序']))))
    if scenario and not scenario.get('error'):
        section('战略方案对比', f'【条件测算】参数来源：{scenario["source"]}。基准保持固定；当前方案使用最新参数。费用口径：单位变动成本、固定费用以及尚未计入前两项的额外营销和其他费用分别扣减。', {'headers': ['月度指标', '基准方案', '当前方案'], 'rows': scenario['rows']})
        saved_rows = []
        from analysis import simulate
        for saved in scenario['saved']:
            try:
                params = saved.get('params', saved)
                values = simulate(**{k: params.get(k, 0) for k in ('price','volume','cost','fixed','marketing','other')})
                saved_rows.append([clean(saved.get('name', '已保存方案')), clean(saved.get('kind', '自定义')), _num(values['revenue']), _num(values['profit'])])
            except (TypeError, ValueError, KeyError):
                continue
        if saved_rows:
            section('已保存方案', '各方案按保存时的参数计算，比较时需保持相同期间和口径。', {'headers': ['名称', '类型', '收入（元）', '经营利润（元）'], 'rows': saved_rows})
        section('情景测算', '计算记录 SC-01：营业收入 = 售价 × 销量。\n计算记录 SC-02：单位贡献毛利 = 售价 − 单位变动成本。\n计算记录 SC-03：经营利润 = 单位贡献毛利 × 销量 − 固定费用 − 额外营销费用 − 其他经营费用。\n计算记录 SC-04：当单位贡献毛利为正，盈亏平衡销量 = 向上取整［（固定费用 + 额外费用）÷ 单位贡献毛利］。\n计算记录 SC-05：维持基准利润销量 = 向上取整［（基准利润 + 当前固定费用 + 当前额外费用）÷ 当前单位贡献毛利］。\n金额保留到元展示，内部不提前舍入；件数向上取整。以上记录输入即本报告“战略方案对比”表。')
        recommendation = '先小范围测试选定方案，只有实测销量、单位贡献及新增费用满足利润门槛后，才扩大实施。'
        if scenario['result']['profit'] >= scenario['base_result']['profit']:
            recommendation = '当前假设下达到或超过基准经营利润；先验证销量和成本假设，再扩大实施。'
        if scenario['result']['contribution'] <= 0:
            recommendation = '先改善售价与单位变动成本的差额，重新核对固定及额外费用；暂不以扩大销量作为改善盈利的方案。'
        section('最终建议', '【条件建议】' + recommendation + ' 情景模型没有自动预测需求、产能、竞争反应或市场份额；不能将经营利润直接解释为税后净利润。')
    else:
        section('战略方案对比', scenario.get('error') if scenario else '尚未确认业务级参数。公司整体营收与成本不能直接转换为单品售价、销量和单位成本。')
        section('情景测算', '尚未形成可复核的经营测算。可以补充用户假设，或从已核验事实生成有来源的计算。')
        section('最终建议', '证据不足时暂不作确定性经营建议。优先核对关键数值及口径，再比较有明确成立条件的方案。')
    section('实施计划与 KPI', '【建议行动】先核对数据和费用口径；再以限定范围开展方案测试；最后按实测结果决定扩大、调整或停止。\n跟踪指标：实际销量、单位贡献毛利、经营利润、增量营销费用、退货率与产能占用。达到财务门槛不代表一定能够达到市场销量。责任人与执行周期由业务团队确认。')
    section('风险与待核实事项', '参数线性、产销一致等假设可能失效。需求弹性、竞争响应、库存、税费与融资成本尚需单独评估。财务输入或主体口径改变后，应重新计算并核对旧结论。\n' + clean(run.get('gaps', [])))
    sources = []
    for index, src in enumerate(_records(run.get('sources')), 1):
        if not isinstance(src, dict):
            continue
        url = safe_url(src.get('url', src.get('original_url', '')))
        if not url:
            continue
        sources.append({k: clean(v) for k, v in {
            'id': src.get('id', f'S{index}'), 'title': src.get('title', '公开资料'), 'url': url,
            'period': src.get('period') or src.get('report_period') or '待核实',
            'published': src.get('published') or src.get('published_at') or src.get('published_date') or '待核实',
            'accessed': src.get('accessed') or src.get('retrieved_at') or src.get('accessed_at') or '待核实',
            'locator': src.get('page') or src.get('locator') or src.get('table') or '未记录定位',
            'status': src.get('status', '已读取原文' if src.get('original_read') else '检索线索，未读取原文')}.items()})
    source_text = '\n\n'.join(f'[{s["id"]}] {s["title"]}\n{s["url"]}\n报告期：{s["period"]}；发布日期：{s["published"]}；访问：{s["accessed"]}；定位：{s["locator"]}；状态：{s["status"]}' for s in sources)
    section('参考资料', source_text or ('本报告使用内置虚构案例，没有外部来源。' if demo else '尚无可列示的原始公开资料，不能声称已完成实时联网核验。'))
    facts = _records(run.get('facts'))
    if facts:
        fact_rows = []
        for f in facts:
            if not isinstance(f, dict):
                continue
            fact_rows.append([clean(f.get('id')), clean(f.get('metric')), clean(f.get('value')) + ' ' + clean(f.get('unit')), clean(f.get('period')), clean(f.get('source_id')) + ' ' + clean(f.get('locator')) + '\n' + clean(f.get('status'))])
        section('原始数值记录', '仅 verified 状态的数据可作为已核验计算输入。needs_review、conflict、superseded 和 stale 分别表示待核对、冲突、已被替代和已失效；不能据此作确定性结论。企业主体、币种、范围及原文引用在下文逐项列明。', {'headers':['记录','字段','数值与单位','期间','来源和状态'],'rows':fact_rows})
        for fact in facts:
            if not isinstance(fact, dict):
                continue
            section('记录 ' + clean(fact.get('id')), f'主体：{clean(fact.get("company"))}；币种：{clean(fact.get("currency"))}；范围：{clean(fact.get("scope"))}；期间类型：{clean(fact.get("period_type"))}。\n原文：{clean(fact.get("quote"))}\n核验说明：{clean(fact.get("reasons",[]))}')
    calculations = _records(run.get('calculations', run.get('computations')))
    if calculations:
        rows = [[clean(c.get('id')), clean(c.get('formula')), clean(c.get('inputs', c.get('input_ids', []))), clean(c.get('value', c.get('result'))), clean(c.get('unit')) + '\n' + clean(c.get('status', '')) + '\n精度：' + clean(c.get('precision','未记录'))] for c in calculations if isinstance(c, dict)]
        section('研究计算记录', '数值对应下列计算记录。输入记录应关联同一企业、期间、单位和合并范围；缺少关联时不得视作已核实。', {'headers': ['记录', '公式', '输入记录', '输出', '单位'], 'rows': rows})
    if demo:
        method = '预置内容：虚构企业背景、研究假设和测试建议。\n实际模型：无。联网来源：无。\n程序计算：财务指标及 SC-01 至 SC-05；调整参数后重新计算。\n人工假设：售价、销量、成本和费用，不代表真实预测。'
    else:
        provider = run.get('provider', (run.get('config') or {}).get('provider', '未记录'))
        model = run.get('model', (run.get('config') or {}).get('model', '未记录'))
        actual='、'.join(run.get('actual_models',[])) or '未返回或未记录'
        method = f'预置内容：无企业事实预置，仅通用报告结构及风险提示。\n执行服务商：{provider}；所选型号或路由：{model}；服务返回实际型号：{actual}；运行状态：{run.get("status", "未开始")}。\n来源数量：{len(sources)}。是否真实完成外部调用须查研究记录，不以本地测试代替。\n程序计算：财务公式与情景公式。用户假设：以参数来源说明为准。'
    section('本次分析如何完成', method)
    title = f'{clean(project.get("company", "当前项目"))}经营决策报告'
    metadata = {'project_id': clean(project.get('id', '')), 'run_id': clean(run.get('id', '')),
                'mode': mode, 'data_version': project.get('data_version', 0),
                'generated_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                'stale': bool(project.get('report_stale', False) or stale_reasons or model_stale)}
    md = [f'# {title}', f'项目编号：{metadata["project_id"]}　数据版本：{metadata["data_version"]}', '']
    for s in sections:
        md.extend([f'## {s["title"]}', s['text'], ''])
        if 'table' in s:
            t = s['table']
            md.append('| ' + ' | '.join(t['headers']) + ' |')
            md.append('| ' + ' | '.join(['---'] * len(t['headers'])) + ' |')
            md.extend('| ' + ' | '.join(str(v).replace('|', '/') for v in row) + ' |' for row in t['rows'])
            md.append('')
    return {'title': title, 'summary': core, 'markdown': '\n'.join(md), 'sections': sections,
            'tables': tables, 'sources': sources, 'metadata': metadata, 'scenario': scenario,
            'chart_png': scenario_chart_png(scenario) if scenario and not scenario.get('error') else None}


def scenario_chart_png(scenario):
    """Portable labelled chart without a Chrome/Kaleido dependency."""
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('RGB', (1400, 620), 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(FONT_PATH), 30)
    small = ImageFont.truetype(str(FONT_PATH), 25)
    title = ImageFont.truetype(str(FONT_PATH), 37)
    draw.text((45, 28), '月经营利润对比（元）', font=title, fill='#0F172A')
    values = [scenario['base_result']['profit'], scenario['result']['profit']]
    labels = ['基准方案', '当前方案']
    maxval = max(abs(v) for v in values) or 1
    zero = 470 if min(values) >= 0 else (280 if max(values) > 0 else 160)
    available = min(zero - 120, 470 - zero) if min(values) < 0 < max(values) else 300
    draw.line((140, zero, 1260, zero), fill='#94A3B8', width=2)
    for idx, (value, label) in enumerate(zip(values, labels)):
        x = 340 + idx * 600
        h = value / maxval * available
        y = zero - h
        draw.rectangle((x - 130, min(y, zero), x + 130, max(y, zero) + 1), fill=['#94A3B8', '#2563EB'][idx])
        draw.text((x - 100, 520), label, font=font, fill='#0F172A')
        draw.text((x - 110, y - 45 if value >= 0 else y + 8), _num(value), font=font, fill='#0F172A')
    draw.text((45, 575), '程序计算；当前参数下的条件测算，非销量预测。', font=small, fill='#64748B')
    out = BytesIO(); image.save(out, format='PNG'); return out.getvalue()


def chart_svg(report):
    """SVG is an additional editable/downloadable local figure."""
    s = report.get('scenario')
    if not s or s.get('error'):
        return b''
    values = [s['base_result']['profit'], s['result']['profit']]
    scale = max(abs(v) for v in values) or 1
    y0 = 240 if min(values) < 0 else 420
    chunks = ['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="540" viewBox="0 0 1000 540"><rect width="1000" height="540" fill="white"/><g font-family="Noto Sans SC, sans-serif" fill="#0F172A"><text x="40" y="50" font-size="28">月经营利润对比（元）</text>']
    chunks.append(f'<path d="M100 {y0} H900" stroke="#94A3B8"/>')
    for i, v in enumerate(values):
        x=300+i*400; height=v/scale*150; top=min(y0,y0-height)
        chunks.append(f'<rect x="{x-80}" y="{top}" width="160" height="{abs(height)}" fill="{["#94A3B8","#2563EB"][i]}"/><text x="{x}" y="{top-12}" text-anchor="middle" font-size="22">{escape(_num(v))}</text><text x="{x}" y="470" text-anchor="middle" font-size="22">{["基准方案","当前方案"][i]}</text>')
    chunks.append('</g></svg>'); return ''.join(chunks).encode('utf-8')


def _column_widths(table, total):
    """Optional relative widths; preserve existing report layouts by default."""
    count = len(table['headers'])
    requested = table.get('col_widths')
    if (isinstance(requested, (list, tuple)) and len(requested) == count
            and all(type(value) in (int, float) and math.isfinite(value) and value > 0
                    for value in requested)):
        weight = sum(requested)
        if math.isfinite(weight):
            return [total * value / weight for value in requested]
    return ([total * .44, total * .28, total * .28] if count == 3 else
            [total * .24, total * .16, total * .12, total * .48] if count == 4 else
            [total / count] * count)


def export_pdf(report):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    if 'StrategyCJK' not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont('StrategyCJK', str(FONT_PATH)))
    body = ParagraphStyle('body', fontName='StrategyCJK', fontSize=10.2, leading=16, spaceAfter=7, wordWrap='CJK', textColor=colors.HexColor('#0F172A'))
    heading = ParagraphStyle('heading', parent=body, fontSize=14, leading=20, spaceBefore=13, spaceAfter=8, keepWithNext=True)
    title = ParagraphStyle('title', parent=body, fontSize=21, leading=28, spaceAfter=15)
    cell = ParagraphStyle('cell', parent=body, fontSize=8.5, leading=13, spaceAfter=0)
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, rightMargin=43, leftMargin=43, topMargin=44, bottomMargin=45,
                            title=report['title'], author='Strategy Lab', subject='可复核的企业经营决策报告')
    byline=report['metadata'].get('byline') or f'项目 {report["metadata"]["project_id"]}　数据版本 {report["metadata"]["data_version"]}'
    flow = [Paragraph(escape(report['title']), title), Paragraph(escape(byline), body)]
    for section in report['sections']:
        if section.get('new_page'):
            from reportlab.platypus import PageBreak
            flow.append(PageBreak())
        flow.append(Paragraph(escape(section['title']), heading))
        for paragraph in section['text'].split('\n'):
            if paragraph.strip():
                text = escape(re.sub(r'^#{1,6}\s*', '', paragraph))
                text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
                if safe_url(paragraph.strip()) == paragraph.strip():
                    text = f'<link href="{escape(paragraph.strip(),quote=True)}" color="#2563EB">{text}</link>'
                flow.append(Paragraph(text, body))
        if section.get('table'):
            t = section['table']; count = len(t['headers'])
            width = A4[0] - 86
            widths = _column_widths(t, width)
            rows = [[Paragraph(escape(str(v)).replace('\n', '<br/>') if t.get('col_widths') else escape(str(v)), cell)
                     for v in row] for row in [t['headers']] + t['rows']]
            table = Table(rows, colWidths=widths, repeatRows=1, hAlign='LEFT', splitInRow=1)
            table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E2E8F0')),('GRID',(0,0),(-1,-1),.4,colors.HexColor('#CBD5E1')),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
            flow.extend([table, Spacer(1,8)])
        if section['title'] == '战略方案对比' and report.get('chart_png'):
            flow.append(Image(BytesIO(report['chart_png']), width=490, height=217))
    def footer(canvas, doc):
        canvas.setFont('StrategyCJK',8); canvas.setFillColor(colors.HexColor('#64748B'))
        canvas.drawString(43,25,'Strategy Lab　经营决策报告')
        canvas.drawRightString(A4[0]-43,25,f'第 {doc.page} 页')
    doc.build(flow,onFirstPage=footer,onLaterPages=footer)
    return out.getvalue()


def export_docx(report):
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin=sec.bottom_margin=Inches(.75)
    sec.left_margin=sec.right_margin=Inches(.75)
    sec.page_width=Inches(8.27);sec.page_height=Inches(11.69)
    for name in ('Normal','Title','Heading 1','Heading 2','Caption'):
        st=doc.styles[name];st.font.name='Noto Sans SC';st.font.size=Pt(10.5)
        st.font.color.rgb=RGBColor.from_string('0F172A')
        st.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'),'Noto Sans SC')
        st.paragraph_format.line_spacing=1.15;st.paragraph_format.space_after=Pt(6)
    doc.styles['Title'].font.size=Pt(21)
    doc.styles['Heading 1'].font.size=Pt(14)
    doc.styles['Heading 1'].paragraph_format.space_before=Pt(12)
    doc.styles['Heading 1'].paragraph_format.keep_with_next=True
    for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr/w:bottom'):
        border.set(qn('w:val'),'nil')
    doc.core_properties.author='Strategy Lab';doc.core_properties.title=report['title']
    doc.add_paragraph(report['title'],'Title')
    doc.add_paragraph(report['metadata'].get('byline') or f'项目编号 {report["metadata"]["project_id"]}　数据版本 {report["metadata"]["data_version"]}')
    for section in report['sections']:
        heading=doc.add_heading(section['title'],1)
        if section.get('new_page'):
            heading.paragraph_format.page_break_before=True
        for line in section['text'].split('\n'):
            if line.strip():
                text=re.sub(r'\*\*(.*?)\*\*',r'\1',re.sub(r'^#{1,6}\s*','',line))
                if safe_url(text.strip()) == text.strip():
                    from docx.opc.constants import RELATIONSHIP_TYPE
                    p=doc.add_paragraph()
                    hyperlink=OxmlElement('w:hyperlink')
                    hyperlink.set(qn('r:id'),p.part.relate_to(text.strip(),RELATIONSHIP_TYPE.HYPERLINK,is_external=True))
                    run=OxmlElement('w:r');props=OxmlElement('w:rPr');color=OxmlElement('w:color');color.set(qn('w:val'),'2563EB');props.append(color);run.append(props)
                    element=OxmlElement('w:t');element.text=text;run.append(element);hyperlink.append(run);p._p.append(hyperlink)
                else:
                    doc.add_paragraph(text)
        if section.get('table'):
            t=section['table'];table=doc.add_table(rows=1,cols=len(t['headers']));table.autofit=False
            table.style='Table Grid'
            count=len(t['headers']);total=6.77
            widths=_column_widths(t,total)
            for i,width in enumerate(widths):
                table.columns[i].width=Inches(width)
            for i,name in enumerate(t['headers']):
                table.rows[0].cells[i].text=str(name)
            pr=table.rows[0]._tr.get_or_add_trPr();repeat=OxmlElement('w:tblHeader');repeat.set(qn('w:val'),'true');pr.append(repeat)
            for raw in t['rows']:
                for c,v in zip(table.add_row().cells,raw):
                    c.text=str(v)
            for row_i,row in enumerate(table.rows):
                no_split=OxmlElement('w:cantSplit');row._tr.get_or_add_trPr().append(no_split)
                for col_i,c in enumerate(row.cells):
                    c.width=Inches(widths[col_i])
                    for p in c.paragraphs:
                        p.paragraph_format.space_after=Pt(3)
                        for run in p.runs:
                            run.font.size=Pt(9)
                    if row_i==0:
                        shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'E2E8F0');c._tc.get_or_add_tcPr().append(shade)
            doc.add_paragraph('')
        if section['title']=='战略方案对比' and report.get('chart_png'):
            doc.add_picture(BytesIO(report['chart_png']),width=Inches(6.7))
    footer=sec.footer.paragraphs[0]
    footer.alignment=1
    footer.add_run('Strategy Lab　')
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    out=BytesIO();doc.save(out);return _embed_docx_font(out.getvalue())


def _embed_docx_font(document_bytes):
    """Embed a document-specific subset of the bundled OFL font, entirely in memory."""
    from zipfile import ZipFile, ZIP_DEFLATED
    from uuid import uuid4
    from lxml import etree
    w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    rel='http://schemas.openxmlformats.org/package/2006/relationships'
    ct='http://schemas.openxmlformats.org/package/2006/content-types'
    with ZipFile(BytesIO(document_bytes)) as source:
        files={name:source.read(name) for name in source.namelist()}
    # Keep editing basics, punctuation and generated page numbers. Include all Word
    # text parts (headers, footers, footnotes, tables, chart caches and shapes).
    # Never cache user-derived glyph sets across visitors.
    raw = FONT_PATH.read_bytes()
    subsetted = False
    try:
        from fontTools import subset
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError:
        pass  # Older deployments can still produce the full-font Word export.
    else:
        try:
            chars = set(range(0x20, 0x7F)) | set(range(0xA0, 0x180))
            chars.update(map(ord, '　、。，：；！？“”‘’「」『』《》〈〉【】（）［］％＋＝－…—–·•￥€√×÷≈≤≥±−→←↑↓'))
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            for name, blob in files.items():
                if name.startswith('word/') and name.endswith('.xml'):
                    for text in etree.fromstring(blob, parser).itertext():
                        chars.update(map(ord, text))
            with TTFont(BytesIO(raw), recalcTimestamp=False) as ttf:
                # Respect the no-subsetting bit, and preserve the font's licensing
                # records, language variants, layout substitutions and dependencies.
                if not (ttf['OS/2'].fsType & 0x100):
                    covered = chars.intersection(ttf.getBestCmap())
                    options = subset.Options()
                    options.name_IDs = ['*']
                    options.name_languages = ['*']
                    options.name_legacy = True
                    options.layout_features = ['*']
                    options.notdef_outline = True
                    shrink = subset.Subsetter(options=options)
                    shrink.populate(unicodes=covered)
                    shrink.subset(ttf)
                    stream = BytesIO()
                    ttf.save(stream)
                    if stream.tell() < len(raw):
                        stream.seek(0)
                        with TTFont(stream) as check:
                            if covered.issubset(check.getBestCmap()):
                                raw = stream.getvalue()
                                subsetted = True
        except (TTLibError, subset.Subsetter.SubsettingError, ValueError, KeyError, ImportError):
            pass  # Never discard the complete original on a failed subset.
    guid=uuid4(); key=guid.bytes[::-1]
    data=bytearray(raw)
    for i in range(32):
        data[i]^=key[i%16]
    table=etree.fromstring(files['word/fontTable.xml'])
    font = table.find(f"{{{w}}}font[@{{{w}}}name='Noto Sans SC']")
    if font is None:
        font=etree.SubElement(table,f'{{{w}}}font');font.set(f'{{{w}}}name','Noto Sans SC')
    regular = font.find(f'{{{w}}}embedRegular')
    if regular is None:
        regular=etree.SubElement(font,f'{{{w}}}embedRegular')
    if subsetted:
        regular.set(f'{{{w}}}subsetted','true')
    else:
        regular.attrib.pop(f'{{{w}}}subsetted', None)
    regular.set(f'{{{r}}}id','rStrategyFont');regular.set(f'{{{w}}}fontKey','{'+str(guid).upper()+'}')
    rels=etree.fromstring(files['word/_rels/fontTable.xml.rels']) if 'word/_rels/fontTable.xml.rels' in files else etree.Element(f'{{{rel}}}Relationships',nsmap={None:rel})
    link=rels.find(f"{{{rel}}}Relationship[@Id='rStrategyFont']")
    if link is None:
        link=etree.SubElement(rels,f'{{{rel}}}Relationship')
    link.set('Id','rStrategyFont');link.set('Type',r+'/font');link.set('Target','fonts/strategy.odttf')
    types=etree.fromstring(files['[Content_Types].xml'])
    item=types.find(f"{{{ct}}}Override[@PartName='/word/fonts/strategy.odttf']")
    if item is None:
        item=etree.SubElement(types,f'{{{ct}}}Override')
    item.set('PartName','/word/fonts/strategy.odttf');item.set('ContentType','application/vnd.openxmlformats-officedocument.obfuscatedFont')
    settings=etree.fromstring(files['word/settings.xml'])
    if settings.find(f'{{{w}}}embedTrueTypeFonts') is None:
        etree.SubElement(settings,f'{{{w}}}embedTrueTypeFonts')
    if subsetted and settings.find(f'{{{w}}}saveSubsetFonts') is None:
        etree.SubElement(settings,f'{{{w}}}saveSubsetFonts')
    for path,tree in [('word/fontTable.xml',table),('word/_rels/fontTable.xml.rels',rels),('[Content_Types].xml',types),('word/settings.xml',settings)]:
        files[path]=etree.tostring(tree,xml_declaration=True,encoding='UTF-8',standalone=True)
    files['word/fonts/strategy.odttf']=bytes(data)
    output=BytesIO()
    with ZipFile(output,'w',ZIP_DEFLATED) as target:
        for name,value in files.items():
            target.writestr(name,value)
    return output.getvalue()


def report_manifest(report):
    """Machine-readable result-only manifest, excluding charts and credentials."""
    allowed = {k: report[k] for k in ('title','metadata','sources','sections')}
    return json.dumps(allowed,ensure_ascii=False,indent=2).encode('utf-8')
