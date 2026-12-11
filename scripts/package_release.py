"""Package the existing Streamlit entry point without local data or credentials."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo

root = Path(__file__).resolve().parents[1]
dest = root / 'output/release'
dest.mkdir(parents=True, exist_ok=True)
# Explicit application and data allowlists exclude user uploads and future case records.
source_names = [
    'app.py', 'ui.py', 'state.py', 'settings_ui.py', 'providers.py',
    'provider_catalog.py', 'research_options.py', 'case_library.py', 'hosted.py',
    'engine.py', 'evidence.py', 'analysis.py', 'financial_import.py', 'demo.py',
    'reporting.py', 'research.py', 'workflow.py', 'requirements.txt', 'README.md',
    '.gitignore', '.streamlit/config.toml', '启动网站.command',
    'data/financial_template.csv', 'data/financial_template.xlsx',
    'data/sample_financials.csv', 'data/sample_financials.xlsx',
]
files = [root / name for name in source_names]
for directory, suffixes in [
    ('assets/fonts', {'.ttf', '.txt', '.md'}),
    ('docs', {'.md'}), ('tests', {'.py'}), ('scripts', {'.py'}),
]:
    files.extend(p for p in (root / directory).rglob('*')
                 if p.is_file() and p.suffix in suffixes and '__pycache__' not in p.parts)
files = sorted(set(files))
missing = [str(p.relative_to(root)) for p in files if not p.exists()]
if missing:
    raise SystemExit('Missing required release files: ' + str(missing))
# A generated package is local evidence only. Update deployment verification separately
# after merging and inspecting the original running app; never infer it from packaging.
manifest = {
    'release': '2.2',
    'prepared_on': datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat(),
    'status': 'local_verified_pending_deployment',
    'deployment': {
        'url': 'https://linwenli-strategy-lab.streamlit.app/',
        'repository': 'linwenli154/strategy-lab',
        'branch': 'main',
        'entrypoint': 'app.py',
        'release_branch': 'release-2-2',
        'previous_deployed_commit': '9ce5b732e19afcce452ae6b6b979e59300d72f56',
        'release_commit': None,
        'deployed_on': None,
        'verification': '2.2_not_yet_deployed_or_cloud_verified',
        'root_access': '2.2_not_yet_verified; historical_proxy_source_ip_restriction_not_declared_fixed',
        'real_model_calls': 0,
        'real_search_calls': 0,
        'real_redis_calls': 0,
        'hosted_status': 'disabled_not_real_verified',
    },
    'local_verification': {
        'automated_tests': '225 passed in 6.23s',
        'test_kind': 'local_and_mocked_services; not_real_AI_or_Redis',
        'browser': 'desktop_Chromium_375_390_430_viewports; not_physical_mobile',
        'exports': 'downloaded_PDF_5_pages_and_DOCX_LibreOffice_5_pages_checked; not_Microsoft_Word',
        'source_read': 'failed_current_network_private_address_rejected',
    },
    'package_note': 'Local source package. These hashes do not prove the package matches a deployed commit. Credentials, uploads and verification output are excluded.',
    'remote_preserved_extras': ['.streamlit/.gitignore'],
    'files': {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
}
archive = dest / 'Strategy-Lab-2.2-deploy.zip'
with ZipFile(archive, 'w', ZIP_DEFLATED) as z:
    for p in files:
        z.write(p, p.relative_to(root))
    z.writestr('release-manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
with ZipFile(archive) as z:
    assert z.testzip() is None
    assert set(source_names).issubset(z.namelist())
    assert 'assets/fonts/NotoSansSC.ttf' in z.namelist()
    assert not any(name.startswith(('.venv/', 'output/'))
                   or Path(name).name == 'secrets.toml'
                   or Path(name).name.startswith('.env')
                   or '__pycache__' in Path(name).parts for name in z.namelist())
    assert {name for name in z.namelist() if name.startswith('data/')} == {
        name for name in source_names if name.startswith('data/')
    }
(dest / 'release-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
(dest / 'SHA256.txt').write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n')
print(f'{archive}\n{len(files)} source files; {archive.stat().st_size / 1024 / 1024:.2f} MiB')
