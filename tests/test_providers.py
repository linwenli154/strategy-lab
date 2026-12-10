from unittest.mock import Mock, patch
import json
import pytest
from providers import ModelAdapter, TavilySearch, ServiceError, public_url, parse_action
from evidence import SourceReader


def response(content='OK'):
 return {'choices':[{'message':{'content':content},'finish_reason':'stop'}],'usage':{'total_tokens':4}}


@pytest.mark.parametrize('provider,model,endpoint,expected',[('OpenRouter','vendor/model-a','','https://openrouter.ai/api/v1/chat/completions'),('DeepSeek','model-b','','https://api.deepseek.com/chat/completions'),('兼容 API','model-c','https://example.com/v1/chat/completions','https://example.com/v1/chat/completions')])
def test_requests_actually_target_selected_service(provider,model,endpoint,expected):
 transport=Mock(return_value=response())
 a=ModelAdapter(provider,model,'mock-key',endpoint=endpoint,transport=transport)
 result=a.chat([{'role':'user','content':'question'}])
 assert transport.call_args.args[0]==expected
 assert transport.call_args.args[1]['model']==model
 assert result['model']==model and 'mock-key' not in json.dumps(result)


def test_native_and_json_actions_and_no_arbitrary_code():
 transport=Mock(return_value={'choices':[{'message':{'tool_calls':[{'function':{'name':'plan','arguments':'{"tasks":[]}'}}]}}]})
 a=ModelAdapter('OpenRouter','x','mock',native_tools=True,transport=transport)
 assert a.decide([], [{'type':'function'}])['action']=='plan'
 assert transport.call_args.args[1]['tools']
 a.native_tools=False; transport.return_value=response('{"action":"search","arguments":{"query":"年报"}}')
 assert a.decide([],[])['action']=='search'
 assert 'tools' not in transport.call_args.args[1]
 with pytest.raises(ServiceError): parse_action('import os; os.system("...")')


@pytest.mark.parametrize('url',['http://example.com','https://127.0.0.1','https://10.1.1.1','https://localhost','https://user:pass@example.com','https://example.com:8080'])
def test_private_urls_rejected(url):
 with pytest.raises(ServiceError): public_url(url,resolve=False)


def test_separate_search_and_actual_html_read():
 t=Mock(return_value={'results':[{'title':'公司年报','url':'https://example.com/report','content':'摘要仅为线索'}]})
 result=TavilySearch('mock',transport=t).search('公司年报')
 assert t.call_args.args[0]=='https://api.tavily.com/search'
 assert not result['results'][0]['original_read']
 html='<html><title>测试报告</title><script>do not execute</script><body>'+'2025年虚构公司报告正文。'*10+'</body></html>'
 read=SourceReader(transport=Mock(return_value=(html.encode(),{'Content-Type':'text/html; charset=utf-8'},'https://example.com/report'))).read('https://example.com/report')
 assert read['original_read'] and 'do not execute' not in read['text'] and read['content_hash']
