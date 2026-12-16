"""Public-case evidence only. No account controls, credential path, or paid actions."""

from collections import Counter
from datetime import datetime
import json
from zoneinfo import ZoneInfo
import streamlit as st

from cloud_review import REVISION_ROOT, public_case, read_record, public_result
from dispute_review import archive, published_revision, report, revision_export
from private_download import download_button


def _disputes(p):
    try:
        record = read_record(REVISION_ROOT, revision=True)
        published = published_revision()
        if record and published:
            local = revision_export(record)
            if local['review']['totals']['attempts'] and local != published:
                raise ValueError('本机复审记录和公开复审副本存在差异，暂缓展示复审。')
        display = report(None if published else record)
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.subheader('争议裁决与复审')
    st.caption(display['status'] + '　·　' + display['count'])
    if published:
        st.caption('修订稿使用已封存的独立复审记录，查看和下载都不会再次调用模型。')
    with st.expander('查看两项异议、证据与处理理由', expanded=True):
        st.markdown(display['decisions'])
    with st.expander('查看完整修订稿'):
        st.markdown(display['manuscript'])
    download_button('下载裁决与完整修订稿', display['download'], 'changhong-revision.md',
                    'text/markdown', key='audit_revision_' + p['id'], public=True)
    if display['review']:
        download_button('下载首次独立复审记录', json.dumps(display['review'], ensure_ascii=False, indent=2),
                        'changhong-revote.json', 'application/json',
                        key='audit_revote_' + p['id'], public=True)
    if display['supplement']:
        download_button('下载同稿补发记录与累计用量', json.dumps(display['supplement'], ensure_ascii=False, indent=2),
                        'changhong-supplement.json', 'application/json',
                        key='audit_supplement_' + p['id'], public=True)


def render(p):
    if not public_case(p):
        return
    st.subheader('公开稿会审 · 四川长虹')
    st.caption(
        '仅核对上市公司 600839 的公开财务摘要。个人追问、修订意见和上传文件均不外发。项目会签单独保留。'
    )
    try:
        record = read_record()
        archived = archive()['original']
    except ValueError as exc:
        st.warning(str(exc))
        return
    result = public_result(record) if record else archived
    if result == archived:
        _disputes(p)
        st.subheader('历史会审 · 原稿')
        st.caption('以下为原始会审的公开脱敏记录，未触发新请求。')
    totals = result['totals']
    if not totals['attempts']:
        label = '尚未发起'
    elif totals['unanimous']:
        label = '六席一致通过'
    elif totals['complete']:
        label = '意见已收齐，仍有保留意见'
    else:
        label = '意见未收齐'
    date = datetime.fromisoformat(result['checked']).astimezone(ZoneInfo('Asia/Shanghai'))
    st.caption(f'底稿 {result["manuscript"]["version"][:10]}　·　{date:%m-%d %H:%M} 北京时间')
    with st.container(border=True):
        st.markdown(f'**{label}**　·　有效意见 {totals["valid"]} / 6　·　通过 {totals["agreed"]} 票')
        if not totals['attempts']:
            listed = any(v['status'] == 'not_listed' for v in record['votes'])
            note = '当前凭据未确认可用型号。' if listed else '实际调用权限待核实。'
            st.write(f'公开目录中有 {totals["eligible"]} 个端点符合要求。{note}未产生模型费用。')
        else:
            line = f'已回传费用 {totals["known_usd"]} 美元'
            if totals['unpriced']:
                line += f'　·　另有 {totals["unpriced"]} 笔费用待核'
            st.caption(line)
            missing = Counter(v['status'] for v in result['seats'] if 'choice' not in v)
            if missing:
                st.write('　·　'.join(f'{reason} {n} 席' for reason, n in missing.items()))
            if totals['complete'] and not totals['unanimous']:
                objections = [s['family'] + ' ' + s['choice'] for s in result['seats'] if s['choice'] != '通过']
                st.write('、'.join(objections) + '。本稿未获全员通过。')
    if result['post_review_checks']:
        checks = result['post_review_checks']
        with st.expander('会后复算 · 利润增速与净资产收益率', expanded=not totals['unanimous']):
            st.caption('以下按年报原值独立复算，未回传给模型，不改变原票。')
            for item in ('growth', 'roe'):
                st.markdown('**' + checks[item] + '**')
                st.write(checks[item + '_basis'])
            for ref in checks['sources']:
                st.markdown(f'[{ref["title"]} · 第 7 页]({ref["url"]})')
        st.caption('以下为各模型独立审阅同一份公开摘要的原话。模型未直接查阅年报全文。')
    for seat in result['seats']:
        if 'choice' in seat:
            with st.container(border=True):
                st.markdown(f'**{seat["family"]}　·　{seat["choice"]}**')
                st.text(seat['reason'])
                st.caption(f'{seat["model"]}　·　{seat["provider"]}　·　{seat["usage"]["cost"]} 美元')
    with st.expander('查看会审用的公开摘要与计算依据'):
        st.text(result['manuscript']['text'])
    download_button(
        '下载公开稿核验记录',
        json.dumps(result, indent=2, ensure_ascii=False),
        'changhong-review.json',
        'application/json',
        key='audit_cloud_' + p['id'],
        public=True,
    )
