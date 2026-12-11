"""Opt-in real service verification. Never run in pytest or the demo route."""
from pathlib import Path
import argparse
import json
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine import create_run,step_run,export_run
from providers import make_model,TavilySearch,ServiceError
from evidence import SourceReader
from state import LIVE_QUESTION


def main():
    parser=argparse.ArgumentParser(description='使用自己的密钥验证真实研究；会产生服务商费用。')
    parser.add_argument('--authorize',action='store_true',help='明确允许向配置的模型和Tavily发出付费请求')
    parser.add_argument('--provider',choices=['OpenRouter','DeepSeek','通义千问','豆包','Kimi','兼容 API'],default='OpenRouter')
    parser.add_argument('--model',required=True)
    parser.add_argument('--endpoint',default='')
    parser.add_argument('--region',default='',help='百炼地域，须与官方 API Host 和密钥一致')
    parser.add_argument('--max-tokens',type=int,default=5000,help='单次模型输出上限；Kimi 包含思考用量')
    parser.add_argument('--timeout',type=int,default=60)
    parser.add_argument('--structured-actions',action='store_true',help='明确使用结构化动作，不能作为原生工具调用验收')
    parser.add_argument('--budget',type=float,default=.5,help='每轮请求预留预算美元；首问与追问分别计算，实际账单以服务商为准')
    parser.add_argument('--output',default='output/verification/real-research.json')
    args=parser.parse_args()
    model_key=os.environ.get('STRATEGY_MODEL_API_KEY','')
    search_key=os.environ.get('TAVILY_API_KEY','')
    if not args.authorize or not model_key or not search_key:
        parser.error('需要 --authorize，以及 STRATEGY_MODEL_API_KEY 和 TAVILY_API_KEY。未发出请求。')
    if not 0<args.budget<=5: parser.error('每轮预留预算应大于0且不超过5美元。')
    if not 64<=args.max_tokens<=8000: parser.error('模型输出上限应在64到8000之间。')
    if not 5<=args.timeout<=120: parser.error('超时应在5到120秒之间。')
    cfg={'provider':args.provider,'model':args.model,'endpoint':args.endpoint,'region':args.region,
         'native_tools':not args.structured_actions,'max_tokens':args.max_tokens,
         'authorized':True,'online':True,'search_authorized':True,'context_authorized':False,
         'max_tools':30,'max_model_calls':32,'max_rounds':3,'timeout':args.timeout,
         'estimated_request_usd':.05,'max_cost_usd':args.budget}
    model=make_model(cfg,model_key); search=TavilySearch(search_key,timeout=40); reader=SourceReader(timeout=40)
    previous=None; runs=[]; actual_models=set()
    for question in (LIVE_QUESTION,'如果保持基期营业收入不变，净利率提高1个百分点，需要新增多少净利润？有哪些经营路径可以实现？'):
        run=create_run('四川长虹电器股份有限公司','600839.SH',question,cfg,previous=previous)
        for _ in range(150):
            step_run(run,model,search,reader,expected_revision=run['revision'])
            if model.last_actual_model: actual_models.add(model.last_actual_model)
            if run['status']!='running': break
        runs.append(export_run(run))
        if run['status']!='completed': break
        previous=run
    verified=bool(len(runs)==2 and all(r['status']=='completed' for r in runs)
                  and runs[0]['sources'] and runs[0]['facts'] and runs[1]['calculations'])
    payload={'test_kind':'真实服务实际调用记录；需人工复核原文与判断质量',
             'provider':args.provider,'requested_model':args.model,'actual_models':sorted(actual_models),
             'requested_tool_mode':'structured' if args.structured_actions else 'native',
             'automatic_chain_complete':verified,'runs':runs}
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(payload,ensure_ascii=False,indent=2))
    print('已保存脱敏记录：'+str(path))
    print('流程完成，仍需人工核验' if verified else '未完成验收；查看记录中的状态与缺口')
    return 0 if verified else 2


if __name__=='__main__':
    try: sys.exit(main())
    except ServiceError as exc:
        print('服务失败：'+str(exc),file=sys.stderr);sys.exit(2)
