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
    'case_ui.py', 'company_case.py', 'showcase_service.py',
    'local_materials.py', 'research_tasks.py', 'free_model_router.py', 'internal_legacy_app.py',
    'ui.py', 'state.py', 'settings_ui.py', 'providers.py',
    'provider_catalog.py', 'research_options.py', 'case_library.py', 'hosted.py',
    'engine.py', 'evidence.py', 'analysis.py', 'financial_import.py', 'demo.py',
    'reporting.py', 'research.py', 'workflow.py', 'requirements.txt', 'README.md',
    '.gitignore', '.streamlit/config.toml', '启动网站.command',
    'data/financial_template.csv', 'data/financial_template.xlsx',
    'data/sample_financials.csv', 'data/sample_financials.xlsx', 'data/changhong.json',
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
    'status': 'archived_research_deployed_live_AI_not_passed',
    'deployment': {
        'url': 'https://linwenli-strategy-lab.streamlit.app/',
        'verified_url': 'https://linwenli-strategy-lab.streamlit.app/?embed=true',
        'repository': 'linwenli154/strategy-lab', 'branch': 'main', 'entrypoint': 'app.py',
        'archive_runtime_commit': 'ccfb39cc9ad805b921cd9ac02d14d7bb86a0bcb8',
        'latest_runtime_patch': '949de67e983032e913dc74d8d6bce0b555a84c12',
        'deployed_on': '2026-12-11',
        'verification': 'archive_sources_PDF_JSON_and_versioned_real_data_update_verified; live_AI_4_requests_rate_limited_no_answer',
        'evidence': 'output/verification/changhong-research/cloud-verification.json',
        'latest_model_requests': 4, 'latest_model_responses': 0,
        'paid_showcase_enabled': False,
        'paid_acceptance': 'awaiting_concrete_amount_approval_funding_configuration_and_real_test',
        'dependency_pins': 'eight_versions_unchanged',
    },
    'local_verification': {
        'automated_tests': '593 passed in 12.43s; pytest -q tests',
        'test_kind': 'real_local_files_calculations_exports_SQLite_and_explicit_mock_model_transports; not_live_AI',
        'archive': '84_verified_values_3_missing_records; 47_valid_calculations_match_independent_Decimal; 12_unavailable',
        'accounting_reconciliations': '9_zero_differences',
        'exports': 'PDF_14_pages_DOCX_render_18_pages_all_visually_checked; full_values_formulas_sources_verified',
        'export_evidence': 'output/verification/changhong-research/export-verification.json',
    },
    'package_note': 'Local source package; hashes alone do not prove cloud execution. No secrets, uploaded data, runtime ledgers or raw verification PDFs included.',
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
    assert not any(name.startswith(('.venv/', 'output/', '.strategy_runtime/'))
                   or Path(name).name == 'secrets.toml'
                   or Path(name).name.startswith('.env')
                   or '__pycache__' in Path(name).parts for name in z.namelist())
    assert {name for name in z.namelist() if name.startswith('data/')} == {
        name for name in source_names if name.startswith('data/')
    }
(dest / 'release-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
(dest / 'SHA256.txt').write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n')
print(f'{archive}\n{len(files)} source files; {archive.stat().st_size / 1024 / 1024:.2f} MiB')
