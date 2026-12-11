"""User-level acceptance with Streamlit AppTest. All external calls forbidden."""
# The retired five-module shell remains an internal compatibility harness only.
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from state import new_project


def button(at,label):
    aliases={'快速体验':'免配置快速体验','配置模型与检索':'连接个人 API（可选）'}
    return next(x for x in at.button if x.label==aliases.get(label,label))
def start(): return AppTest.from_file('internal_legacy_app.py').run(timeout=30)


def test_first_visit_demo_and_all_modules_without_network():
    with patch('providers.post_json',side_effect=AssertionError('demo network forbidden')):
        at=start()
        assert at.radio(key='page').value=='工作台'
        button(at,'快速体验').click().run(timeout=30)
        assert not at.exception
        assert at.metric[0].value=='590,000 元'
        button(at,'降价 20 元').click().run(timeout=30)
        assert [x.value for x in at.metric]==['390,000 元','13.98%','6,061 件','12,021 件','2,021 件']
        for page in ['企业研究','财务分析','决策报告','工作台','战略推演']:
            at.radio(key='page').set_value(page).run(timeout=30)
            assert not at.exception
        assert at.metric[0].value=='390,000 元'
        button(at,'恢复基准').click().run()
        assert at.metric[0].value=='590,000 元'


def test_synced_widgets_saved_baseline_and_report_latest():
    at=start(); button(at,'快速体验').click().run()
    pid=at.session_state['active_project']
    at.number_input(key='num_'+pid+'_price').set_value(279.).run()
    assert at.slider(key='slide_'+pid+'_price').value==279.
    button(at,'保存当前方案').click().run()
    p=at.session_state['projects'][pid]
    assert p['scenario']['baseline']['price']==299 and p['scenario']['saved'][0]['params']['price']==279
    at.slider(key='slide_'+pid+'_volume').set_value(12021).run()
    assert at.number_input(key='num_'+pid+'_volume').value==12021
    button(at,'更新决策报告').click().run()
    text='\n'.join(x.value for x in at.markdown)
    assert '590,079' in text and not at.exception


def test_missing_credentials_no_request_no_demo_substitution():
    with patch('providers.post_json') as api:
        at=start()
        assert button(at,'开始研究').disabled
        next(x for x in at.text_area if x.label=='研究问题').set_value('分析自定义企业').run()
        assert button(at,'开始研究').disabled
        button(at,'创建本地分析项目').click().run()
        api.assert_not_called()
    p=at.session_state['projects'][at.session_state['active_project']]
    assert p['mode']=='live' and p['financial'] is None
    assert p['run'] is None and not at.exception


def test_new_research_after_demo_selects_project_without_widget_warning():
    with patch('streamlit.elements.lib.policies._shown_default_value_warning',False):
        at=start(); button(at,'快速体验').click().run()
        demo_id=at.session_state['active_project']
        at.radio(key='page').set_value('工作台').run()
        next(x for x in at.text_area if x.label=='研究问题').set_value('核验另一家企业的公开财报')
        with patch('providers.post_json') as api:
            button(at,'创建本地分析项目').click().run()
            api.assert_not_called()
        new_id=at.session_state['active_project']
        assert new_id!=demo_id
        assert at.selectbox(key='project_selector').value==new_id
        assert not at.exception
        assert not any('Session State API' in x.value for x in at.warning)


def test_demo_assistant_no_model_and_project_restore():
    at=start(); button(at,'快速体验').click().run()
    demo_id=at.session_state['active_project']
    button(at,'打开 AI 助手').click().run()
    next(x for x in at.text_area if x.label=='继续追问').set_value('降价10%后需增加多少销量？')
    with patch('providers.post_json',side_effect=AssertionError('forbidden')):
        button(at,'发送问题').click().run()
    assert len(at.chat_message)==2
    assert '本地规则计算' in at.chat_message[1].markdown[0].value
    other=new_project('未内置企业乙','测试主体','渠道扩张')
    projects=at.session_state['projects']; projects[other['id']]=other
    at.run()
    at.selectbox(key='project_selector').set_value(other['id']).run()
    assert len(at.chat_message)==0 and not at.exception
    at.selectbox(key='project_selector').set_value(demo_id).run()
    assert len(at.chat_message)==2


def test_model_switch_clears_credentials_and_consent_but_keeps_project():
    at=start(); button(at,'快速体验').click().run()
    pid=at.session_state['active_project']
    at.session_state['projects'][pid]['consent']=True
    at.radio(key='page').set_value('工作台').run()
    button(at,'配置模型与检索').click().run()
    at.radio(key='connection_step_picker').set_value(2).run()
    at.text_input(key='model_secret_editor').set_value('mock-only').run()
    at.radio(key='connection_step_picker').set_value(4).run()
    at.checkbox(key='model_authorized').check().run()
    at.radio(key='connection_step_picker').set_value(1).run()
    at.selectbox(key='provider_editor').set_value('DeepSeek').run()
    assert at.session_state['credentials']['model']==''
    assert at.session_state['connection']['authorized'] is False
    assert at.session_state['projects'][pid]['consent'] is False
    assert at.session_state['projects'][pid]['financial'] is not None
    assert not at.exception


def test_reset_drops_old_widgets_and_scenario_changes_invalidate_ai():
    at=start(); button(at,'快速体验').click().run()
    pid=at.session_state['active_project']; p=at.session_state['projects'][pid]
    p['run']={'report':'Old judgment'}
    at.number_input(key='num_'+pid+'_price').set_value(279.).run()
    assert p['run']['data_stale']
    # Reset is restricted to this project and has a fresh widget identity.
    at.checkbox(key='reset_'+pid).check().run()
    button(at,'重置项目').click().run()
    assert at.session_state['active_project']!=pid
    assert pid not in at.session_state['projects']
    at.radio(key='page').set_value('战略推演').run()
    assert at.metric[0].value=='590,000 元' and not at.exception
