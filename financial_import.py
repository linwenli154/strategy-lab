"""Explicit review boundary between generated financial figures and calculations."""
import re
from io import StringIO
import pandas as pd
import streamlit as st
from analysis import analyze_financials

def extract_financials(content):
    match=re.search(r'```csv\s*\n(.*?)```',content,re.S|re.I)
    if not match:
        raise ValueError('报告没有提供完整的 CSV 数据，请继续追问补齐年度收入、成本及净利润，或使用上传数据模式。')
    return analyze_financials(pd.read_csv(StringIO(match.group(1)),dtype={'期间':str}))

def review_financial_report(report, company_key):
    st.subheader('财报数据核对与计算')
    if not report.get('online') or not report.get('citations'):
        st.info('仅有联网引用的报告可进入数据核对；也可以下载财报后上传结构化数据。')
        return
    try:
        df=extract_financials(report['content'])
    except ValueError as exc:
        st.caption(str(exc))
        return
    st.warning('以下数字由 AI 从公开资料整理，尚未人工核实。请核对报告期、币种、单位与来源后查看计算。')
    st.dataframe(df[['期间','营业收入','营业成本','净利润']],hide_index=True)
    if st.checkbox('我已核对以上数据的来源、币种与统一金额单位',key=f'verify_{company_key}_{report["time"]}_{hash(report["content"])}'):
        st.dataframe(df,hide_index=True)
        st.line_chart(df.set_index('期间')[['营业收入','营业成本','净利润']])
        st.line_chart(df.set_index('期间')[['收入增长率','毛利率','净利率']])
        st.caption('比率按小数表示；增长率按相邻年度记录计算。零分母不适用。')
        st.download_button('导出计算结果',df.to_csv(index=False).encode('utf-8-sig'),'financial_analysis.csv')
