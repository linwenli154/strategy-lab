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
    'status': 'core_live_flow_passed',
    'deployment': {
        'url': 'https://linwenli-strategy-lab.streamlit.app/',
        'verified_url': 'https://linwenli-strategy-lab.streamlit.app/?embed=true',
        'repository': 'linwenli154/strategy-lab', 'branch': 'main', 'entrypoint': 'app.py',
        'archive_runtime_commit': 'ccfb39cc9ad805b921cd9ac02d14d7bb86a0bcb8',
        'latest_runtime_patch': '5bd5a55c7de3b1a48dcd6622f12c5833af63724f',
        'latest_runtime_file_hashes_verified': 1,
        'prior_runtime_hash_verification': {
            'commit': 'd0301a662188b30b23b8c30d69617c8e9bf127d9', 'files': 3},
        'latest_test_patch': '344bdbb',
        'deployed_on': '2026-12-11',
        'verification': 'current_archive_real_research_context_followup_and_version2_updated_answer_completed; latest_Markdown_downloaded; previous_failures_preserved',
        'evidence': 'output/verification/changhong-research/cloud-verification.json',
        'historical_free_attempt': {'model_requests': 4, 'model_responses': 0,
                                    'result': 'rate_limited_no_report'},
        'paid_showcase_enabled': True,
        'paid_acceptance': 'current_archive_core_flow_passed; no_new_announcement_fetch; automatic_paid_failover_not_verified; bounded_citation_repair_regression_only_not_triggered_in_final_live_request',
        'paid_primary': 'openai/gpt-4.1-mini',
        'paid_backup': 'qwen/qwen3.5-flash-02-23',
        'paid_history': [
            'Qwen_first_real_response_received_but_group_and_subsidiary_scope_confused_quality_failed',
            'GPT_first_real_report_received_minor_wording_issue',
            'GPT_context_followup_received_and_explicitly_corrected_previous_wording',
            'version2_equivalent_currency_unit_update_preserved_all_59_calculations',
            'GPT_updated_answer_rejected_with_case_citation_invalid_not_counted_as_valid_report',
            'citation_fix_deployed_then_one_GPT_request_completed_version2_answer_with_valid_current_references_and_Markdown_download',
        ],
        'final_updated_answer': {
            'actual_model': 'openai/gpt-4.1-mini', 'physical_requests': 1,
            'status': 'completed', 'citation_existence_check': 'passed',
            'automatic_citation_repair_triggered': False,
            'scope': 'same_Chrome_session_current_version2_archive_not_new_network_research',
            'verified_answer': '1194.880693574_yi_CNY_equivalent_revenue; trends_unchanged; hypothetical_1pp_margin_uplift_11.9488069357_yi_CNY_equals_1194880693.57_CNY',
        },
        'billing': {
            'user_authorized_initial_payment_total_usd_max': 7,
            'user_authorized_event_model_spend_usd_max': 2,
            'credits_purchased_usd': 5,
            'balance_before_enable_usd': 4.98,
            'key_total_limit_usd': 1.8,
            'key_usage_display_usd': 0.018,
            'key_usage_display_percent': 1.0,
            'previous_four_request_usage_snapshot_usd': 0.014,
            'usage_note': 'supplier_UI_rounded_display_not_exact_full_invoice',
            'physical_model_requests': 5,
            'model_request_counts': {'qwen/qwen3.5-flash-02-23': 1, 'openai/gpt-4.1-mini': 4},
            'conservative_reserved_usd': 0.25,
            'remaining_request_reservations_max': 35,
            'auto_recharge_enabled': False,
            'ledger_initialized_once': True,
            'initialize_ledger': False,
            'ledger_id_preserved': True,
            'expires_at': '2026-12-12T23:59:59+08:00',
        },
        'dependency_pins': 'eight_versions_unchanged',
    },
    'local_verification': {
        'automated_tests': '661 passed in 15.71s; pytest -q tests',
        'citation_regression_tests': '86 passed in 4.54s; bounded_repair_uses_explicit_mock_transport_not_live_evidence',
        'test_kind': 'real_local_files_calculations_exports_SQLite_and_explicit_mock_model_transports; not_live_AI',
        'archive': '84_verified_values_3_missing_records; 47_valid_calculations_match_independent_Decimal; 12_unavailable',
        'accounting_reconciliations': '9_zero_differences',
        'live_version2_update': 'downloaded_original_app_JSON_recomputed_all_59_value_unit_status_reason_fields_identical; one_percentage_point_uplift_1194880693.57_CNY',
        'live_version2_evidence': 'output/verification/changhong-research/live-update-version2.json',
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
