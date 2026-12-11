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
    'status': 'post_deployment_local_package',
    'deployment': {
        'url': 'https://linwenli-strategy-lab.streamlit.app/',
        'repository': 'linwenli154/strategy-lab',
        'branch': 'main',
        'entrypoint': 'app.py',
        'release_branch': 'release-2-2',
        'previous_deployed_commit': '9ce5b732e19afcce452ae6b6b979e59300d72f56',
        'release_commit': 'e48bee48a38a678c2e77cabecd55cdb230d6e045',
        'verified_runtime_commit': '9dfb15e4e87f2a7b786008fbb9274e7330c8f85b',
        'pull_request': 'https://github.com/linwenli154/strategy-lab/pull/2',
        'deployed_on': '2026-12-11',
        'verification': 'cloud_2.2_home_wizard_demo_followup_downloads_verified_via_embed',
        'verified_url': 'https://linwenli-strategy-lab.streamlit.app/?embed=true',
        'root_access': 'blocked_by_source_ip_at_streamlit_auth_in_current_network',
        'management_access': 'blocked_by_same_source_ip_restriction',
        'cloud_logs_read': False,
        'cloud_source_read': 'not_tested_without_search_credentials',
        'responsive_verification': 'cloud_desktop_CDP_375_390_430_no_page_overflow; not_physical_mobile',
        'cloud_evidence': 'output/verification/v22/cloud-verification.json',
        'connection_fix_evidence': 'output/verification/v22/connection-flow-fix.json',
        'connection_fix_verification': 'original_site_optional_access_key_inputs_navigation_close_and_390px_verified',
        'cloud_exports': 'downloaded_PDF_5_pages_DOCX_rendered_5_pages_and_SVG_independently_checked',
        'runtime_rebuild': 'requirements_comment_only; eight_dependency_versions_unchanged',
        'real_model_calls': 0,
        'real_search_calls': 0,
        'real_redis_calls': 0,
        'hosted_status': 'disabled_not_real_verified',
    },
    'local_verification': {
        'automated_tests': '249 passed in 6.69s',
        'test_kind': 'local_and_mocked_services; not_real_AI_or_Redis',
        'browser': 'desktop_Chromium_375_390_430_viewports; not_physical_mobile',
        'exports': 'downloaded_PDF_5_pages_and_DOCX_LibreOffice_5_pages_checked; not_Microsoft_Word',
        'source_read': 'failed_current_network_private_address_rejected',
    },
    'package_note': 'Local package prepared after the recorded cloud verification; documentation may be newer than that commit. These hashes do not by themselves prove the package matches a deployed commit. Credentials, uploads and verification output are excluded.',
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
