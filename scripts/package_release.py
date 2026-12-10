"""Package the existing Streamlit entry point without local data or credentials."""
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo

root=Path(__file__).resolve().parents[1]
dest=root/'output/release';dest.mkdir(parents=True,exist_ok=True)
# An explicit allowlist makes secrets, user uploads, runtimes and caches ineligible.
files=[root/name for name in ['app.py','ui.py','state.py','settings_ui.py','providers.py','engine.py','evidence.py','analysis.py','financial_import.py','demo.py','reporting.py','research.py','workflow.py','requirements.txt','README.md','.gitignore','.streamlit/config.toml','启动网站.command']]
for directory,suffixes in [('assets/fonts',{'.ttf','.txt','.md'}),('data',{'.csv','.xlsx'}),('docs',{'.md'}),('tests',{'.py'}),('scripts',{'.py'})]:
    files.extend(p for p in (root/directory).rglob('*') if p.is_file() and p.suffix in suffixes and '__pycache__' not in p.parts)
files=sorted(set(files));missing=[str(p) for p in files if not p.exists()]
if missing: raise SystemExit('Missing required release files: '+str(missing))
# This is a new local package, not proof that every packaged byte is already online.
# Documentation may be updated locally after the verified production deployment.
manifest={'release':'2.1','prepared_on':datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat(),'status':'post_deployment_local_package','deployment':{'url':'https://linwenli-strategy-lab.streamlit.app/','repository':'linwenli154/strategy-lab','branch':'main','entrypoint':'app.py','deployed_on':'2026-12-10','verified_commit':'051ffe22384237e994a28f2fc9a20400c0d89bc2','pull_request':'https://github.com/linwenli154/strategy-lab/pull/1','verification':'cloud_demo_verified_via_embed_url','root_access':'blocked_by_source_ip_in_current_proxy_network','real_model_calls':0,'real_search_calls':0},'package_note':'Local package prepared after the recorded deployment; these file hashes do not by themselves prove the package matches the deployed commit.','files':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
archive=dest/'Strategy-Lab-2.1-deploy.zip'
with ZipFile(archive,'w',ZIP_DEFLATED) as z:
    for p in files:z.write(p,p.relative_to(root))
    z.writestr('release-manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
with ZipFile(archive) as z:
    assert z.testzip() is None
    assert 'app.py' in z.namelist() and 'assets/fonts/NotoSansSC.ttf' in z.namelist()
    assert not any(name.startswith(('.venv/','output/')) or name.endswith('secrets.toml') or name.startswith('.env') for name in z.namelist())
(dest/'release-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
(dest/'SHA256.txt').write_text(hashlib.sha256(archive.read_bytes()).hexdigest()+'  '+archive.name+'\n')
print(f'{archive}\n{len(files)} source files; {archive.stat().st_size/1024/1024:.2f} MiB')
