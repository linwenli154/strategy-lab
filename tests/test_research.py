import io
import json
import urllib.error
from unittest.mock import patch
import pytest
from research import research
from streamlit.testing.v1 import AppTest

def test_api_request_and_sources():
    response={'choices':[{'message':{'content':'研究结果','annotations':[{'url_citation':{'url':'https://example.com','title':'证据'}}]},'finish_reason':'stop'}]}
    with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(response).encode())) as call:
        result=research('小米','1810.HK','test-key','test-model')
    payload=json.loads(call.call_args.args[0].data)
    assert payload['plugins'][0]['id']=='web'
    assert 'test-key' not in json.dumps(result)
    assert result['citations'][0]['title']=='证据'

@pytest.mark.parametrize('code',[401,402,429,500])
def test_safe_errors(code):
    with patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError('url',code,'secret',{},None)):
        with pytest.raises(ValueError) as exc:
            research('公司','代码','secret','model')
        assert 'secret' not in str(exc.value)


@pytest.mark.parametrize('provider,online,host',[('DeepSeek',True,'api.deepseek.com'),('OpenRouter',False,'openrouter.ai')])
def test_offline_routes(provider,online,host):
    response={'choices':[{'message':{'content':'分析'},'finish_reason':'stop'}]}
    with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(response).encode())) as call:
        result=research('公司','代码','key','model',provider=provider,online=online)
    request=call.call_args.args[0]
    assert host in request.full_url
    assert 'plugins' not in json.loads(request.data)
    assert result['online'] is False




def test_followup_has_report_history_and_online_setting():
    response={'choices':[{'message':{'content':'回答'},'finish_reason':'stop'}]}
    history=[{'role':'user','content':'上一轮问题'},{'role':'assistant','content':'上一轮回答'}]
    with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(response).encode())) as call:
        research('苹果','AAPL','key','model','继续解释',online=False,history=history,context='苹果研究报告')
    payload=json.loads(call.call_args.args[0].data)
    assert '苹果研究报告' in payload['messages'][1]['content']
    assert payload['messages'][-1]['content']=='继续解释'
    assert payload['messages'][-2]['content']=='上一轮回答'
    assert 'plugins' not in payload




def test_financial_import_validates_data():
    from financial_import import extract_financials
    df=extract_financials('```csv\n期间,营业收入,营业成本,净利润\n2023,100,60,10\n2024,120,70,15\n```')
    assert df.iloc[-1]['收入增长率']==pytest.approx(.2)
    with pytest.raises(ValueError):
        extract_financials('未查到完整数据')
