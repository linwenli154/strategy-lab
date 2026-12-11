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
    'local_materials.py', 'research_tasks.py', 'free_model_router.py', 'internal_legacy_app.py',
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
        'previous_deployed_commit': '05b695e42fbd1206640feb5064a919fa1bf67fcf',
        'verified_runtime_commit': '7275a8438403cfc2883f41f156d08db7ff5d85a8',
        'deployed_on': '2026-12-11',
        'verification': 'latest_original_public_question_failed_after_4_attempts_3_switches; counts_preserved; no_model_response_or_report; cross_model_success_not_verified',
        'verified_url': 'https://linwenli-strategy-lab.streamlit.app/?embed=true',
        'management_access': 'original_app_Secrets_previously_verified; credentials_not_exported',
        'cloud_logs_read': False,
        'cloud_evidence': 'output/verification/research-timeout/live.json',
        'cloud_exports': 'no_new_report; prior_exports_are_historical_only',
        'runtime_rebuild': 'requirements_comment_only; eight_dependency_versions_unchanged',
        'latest_successful_model_responses': 0,
        'model_count_note': 'Latest public question attempted Muse 429, Nvidia Super 404, Gemma26B 429, Gemma31B 429. Four requests and three switches were visibly recorded. No response; prior successes not reused.',
        'latest_cross_model_success': False,
        'final_retry': 'no_additional_manual_retry_after_observed_upstream_rate_limit',
        'public_recheck': 'original_Sichuan_Changhong_question_no_report; provider_log_confirms_Gemma31B_upstream_429_at_Google_AI_Studio; account_wide_quota_exhaustion_not_confirmed',
        'hosted_status': 'existing_STRATEGY_FREE_AI; explicit_free_model_fallback_enabled; no_paid_fallback_or_privacy_relaxation',
    },
    'local_verification': {
        'automated_tests': '489 passed in 9.45s; pytest -q tests',
        'test_kind': 'local_socket_absolute_deadlines_and_mocked_services; not_real_AI_or_Redis',
        'browser': 'original_cloud_Chromium_public_question_attempted; historical_responsive_checks_not_repeated',
        'exports': 'new_UI_AppTest_actual_PDF_DOCX_generation_and_content_checks; explicit_mock_model_result',
        'source_read': 'New_source_failure_recovery_verified_with_explicit_offline_transport_and_actual_HTML_parser; current_cloud_run_did_not_reach_source_read.',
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
