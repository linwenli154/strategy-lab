"""Only curated real-run archives can appear as historical enterprise research."""
import json
from pathlib import Path

CASE_DIR=Path(__file__).parent/'data'/'research_cases'

def historical_cases(directory=None):
    cases=[]
    directory=Path(directory or CASE_DIR)
    if not directory.exists(): return cases
    for path in sorted(directory.glob('*.json')):
        try:
            record=json.loads(path.read_text())
            run=record['run']; model='、'.join(run.get('actual_models',[])); metrics=run['metrics']
            if record.get('verification')!='real_verified' or not record.get('reviewed') or not record.get('redacted'): continue
            if not all(record.get(k) for k in ('title','research_date','data_cutoff','report')): continue
            search_calls=sum(1 for entry in run.get('log',[]) if entry.get('action')=='search')
            if not model or metrics.get('model_calls',0)<1 or max(metrics.get('search_calls',0),search_calls)<1: continue
            if not run.get('sources') or not all(s.get('url','').startswith('https://') and (s.get('accessed_at') or s.get('retrieved_at')) for s in run['sources']): continue
            if not any(f.get('status')=='verified' for f in run.get('facts',[])): continue
            # Only display a minimal publication record, not raw runs or private context.
            cases.append({k:record[k] for k in ('title','research_date','data_cutoff','report')} | {'model':model,'sources':[{'title':s.get('title','原始资料'),'url':s['url']} for s in run['sources']]})
        except (ValueError,TypeError,KeyError,OSError):
            continue
    return cases
