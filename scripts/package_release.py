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
    'app.py', 'workspace_ui.py', 'research_workspace.py', 'auto_service.py',
    'local_materials.py', 'research_tasks.py', 'internal_legacy_app.py',
    'ui.py', 'state.py', 'settings_ui.py', 'providers.py',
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
        'release_branch': 'main',
        'previous_deployed_commit': 'b1a8f62db3dcf26680a2931309431376801cbe40',
        'verified_runtime_commit': '58f8c32f9ce6020b7ed45dd42c895b824ed9638a',
        'public_live_verification_commit': 'ea476a5ef4aca863b986f40e2745b09851f9b5b2',
        'deployed_on': '2026-12-11',
        'verification': 'public_research_followup_original_source_PDF_DOCX_passed_on_previous_fix; local_AI_followup_Markdown_passed_on_latest_runtime; latest_public_recheck_rate_limited',
        'verified_url': 'https://linwenli-strategy-lab.streamlit.app/?embed=true',
        'root_access': 'original_app_loaded_in_Chrome_after_exact_share.streamlit.io_DIRECT_rule',
        'management_access': 'My_apps_and_original_app_Secrets_access_verified; both_keys_persisted',
        'cloud_logs_read': False,
        'cloud_source_read': 'https://www.tencent.com/index.php/zh-cn/business.html at 2026-12-11T08:45:09+00:00',
        'responsive_verification': 'CDP_390_outer_and_386_iframe_no_horizontal_overflow; not_physical_mobile',
        'cloud_evidence': 'output/verification/service-setup/progress.json',
        'cloud_exports': 'actual_public_report_PDF_DOCX_downloaded_and_content_and_rendering_checked',
        'runtime_rebuild': 'requirements_comment_only; eight_dependency_versions_unchanged',
        'successful_public_model_responses': 8,
        'successful_local_model_responses': 2,
        'model_count_note': 'Public research 6 and followup 2; failures and an interrupted session are separately recorded, not successful responses.',
        'real_search_calls': 2,
        'real_redis_calls': 0,
        'hosted_status': 'STRATEGY_FREE_AI_saved_in_original_Secrets; public_and_local_live_verified_in_recorded_runs; intermittent_upstream_429',
    },
    'local_verification': {
        'automated_tests': '345 passed in 9.93s; pytest -q tests',
        'test_kind': 'local_and_mocked_services; not_real_AI_or_Redis',
        'browser': 'local_and_cloud_Chromium_actual_upload_and_390_viewport; not_physical_mobile',
        'exports': 'new_UI_AppTest_actual_PDF_DOCX_generation_and_content_checks; explicit_mock_model_result',
        'source_read': 'Separate cloud live original-source read passed; unit tests still use explicit substitutes.',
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
