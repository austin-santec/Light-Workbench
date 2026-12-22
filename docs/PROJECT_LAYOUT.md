# Project Layout

This project is a Windows PyQt application with a hardware-free test suite.
The layout is intentionally incremental: the current UI and compatibility
modules remain at the repository root while new responsibilities are placed in
packages.

## Source responsibilities

OSX-150 band capability/evidence: `domain/switch_band.py`; transient asynchronous
coordination: `application/switch_band.py`; operator presentation:
`ui/switch_band.py` and `ui/switch_band_workflow.py`; fixed CLI band commands:
`hardware/santec_band.py`. The existing hardware manager serializes these calls.

OSX-150 CLI board layout: `domain/switch_boards.py` parses the `boards` reply
and models the safety-gate result. `hardware/santec_boards.py` exposes the fixed
read-only `boards` query. The optical-switch adapter applies the multi-board
gates (see HARDWARE_ARCHITECTURE).

OSX-150 CLI firmware metadata: `domain/switch_firmware.py`; asynchronous
collection: `application/switch_firmware.py`; read-only presentation and start
binding: `ui/switch_firmware.py`. Band and fw clients share the bounded text/status
transport in `hardware/santec_cli_transport.py`; `hardware/santec_firmware.py`
exposes the fixed fw query. Migration 0008 adds nullable switch-level JSON.
Multi-board setup rules (roles, ranges, local ports, validation): `domain/switch_setup.py`;
per-switch assignment, run-switch and attestation records: `domain/database_records.py`;
schema: migrations 0009-0011.
Switch Setup load/compare/save: `application/switch_setup_workflow.py`; dialog:
`ui/switch_setup_dialog.py`; main-window button and async board scan:
`ui/switch_setup_workflow.py` (mixin).
Multi-switch run start (per-switch band evidence, run-switch snapshots, band
summary, save-time expectations) and per-channel eligibility for analysis and
COC, and extras-test targets: `domain/multi_switch_run.py`; main-window
start gate and band dialog: `ui/multi_switch_run_workflow.py`.
`domain/switch_metadata.py` models independent band/fw outcomes from a single
operation. The optical-switch adapter shares one fresh IP within that operation;
the manager and existing band/firmware controllers coordinate its request IDs.
Connection/confirmed-serial binding and cached observation reuse remain in the
firmware workflow, while the main window retains/cancels confirmed start intent.

Automatic non-recording preview: `application/idle_live.py` owns scheduling,
context generations and asynchronous handoff; `ui/idle_live_workflow.py` owns
main-window presentation and foreground pause/resume. Reads execute through
`application/hardware_connection.py`, sharing its existing exclusive leases
and hardware executor. Preview has no persistence boundary.

Readings-table publication: `ui/reading_table.py` owns in-place cells,
pending-row updates, view-state restoration and content-driven sizing.
`ilm_app.py` resolves records, criteria, filters and comparison display values;
the presenter never acquires hardware or writes measurements.

```text
ilm_app.py, ILMReadLoss.py       Application entry points
application/                     Workflow controllers, persistent hardware ownership/leases, measurement workers, support logging, run-start preflight/planning boundaries, and diagnostic tracing
config/                          Application paths and user-facing release metadata
ui/                              Qt dialogs, status panels, and presentation workers
tools/                           Optional dependency and environment diagnostics
domain/                          Vendor-neutral models and business rules
hardware/                        Hardware contracts, identity, adapters, factories, and sessions
infrastructure/                  File/SQL persistence, migrations, support logs, loaders, exports, queries, and reports
tests/                            Hardware-free automated tests
```

The root-level driver, persistence, analysis, and UI modules are compatibility
surfaces or legacy entry points. New code should normally be added to the
appropriate package first, then exposed through a root-level facade only when
existing imports need to remain compatible.

## Non-source content

Desktop operator attribution is modeled in `domain/operator_session.py`;
`ui/operator_session.py` owns the startup/change dialog. `ilm_app.py` composes
the confirmed session and keeps it separate from loaded run identity.

```text
assets/                          Application images and icon
Templates/                       COC templates used by the exporter
docs/                            Architecture and contributor documentation
docs/ILM_DLL_FUNCTION_REFERENCE.md  OP815M.dll command inventory and usage rules
dist/LightWorkbench/             Generated one-folder executable distribution
build/                           Generated PyInstaller intermediates
releases/                        Generated versioned deployment ZIPs
IL-Reads/ or ILM-Reads/          Legacy/sample run files and explicit exports
sample_data/scenarios/           Declarative synthetic database seed scenarios
```

`build`, `dist`, `releases`, `__pycache__`, and legacy/sample run directories
are generated or machine-specific content. They are not architecture
boundaries and should not be used as source locations. New recorded hardware
runs are stored in SQL Server; local run files are compatibility inputs or explicit
outputs, not the authoritative write path. The release scripts keep deployment
output in `dist` and `releases` without mixing it into `docs` or application
packages.

## Change placement guide

- UI display, dialogs, and Qt signal wiring: `ilm_app.py` or `ui/`.
- Workflow state, worker ownership, and asynchronous metadata lookup:
  `application/`.
- Persistent connection serialization and exclusive hardware leases:
  `application/hardware_connection.py` and `domain/hardware_connection.py`.
- Calculations, validation, and rules that do not need Qt or hardware:
  `domain/`.
- Accepted reading/retest identity, immutable attempt chains, and current
  measurement projection: `domain/measurement_attempts.py` and
  `domain/run_data.py`.
- Two-part run completion/result assessment and stable status labels:
  `domain/run_status.py`.
- Active test sessions and summaries: `domain/run_sessions.py`; monotonic clock
  and background checkpoint worker: `application/run_session_timing.py`;
  SQL/memory timing persistence: `infrastructure/database/run_sessions.py`.
- Operator-selected SM/MM OPM/source profiles and legacy classification support:
  `domain/wavelengths.py`. UI and hardware adapters consume the resolved
  configuration rather than duplicating wavelength maps. Hardware identity is
  not used to infer the selected mode.
- OSX-100/OSX-150 part-number parsing and front-panel channel-count resolution:
  `domain/part_numbers.py`. This count remains separate from the switch's
  last reported SCPI-configured channel count; this is diagnostic and not a
  physical-capacity authority.
- Multi-run COC merging and publication rules: `domain/coc_preparation.py`;
  repository coordination: `application/coc_workflow.py`; operator selection:
  `ui/coc_export_dialog.py`; report scopes: `domain/coc_report.py`; fresh SQL
  snapshots: `application/coc_database.py`; background read presentation:
  `ui/coc_snapshot_loader.py`; workbook mechanics: `infrastructure/coc_export.py`.
- Model-specific insertion-loss criteria: `domain/limit_profiles.py`.
- Assignment-wide effective measurement selection, replacement verification,
  iterative result classification, and source fingerprints:
  `domain/effective_replacement_analysis.py`.
- Stable run-purpose values and production-analysis policy:
  `domain/run_purpose.py`.
- Vendor-neutral contracts and composed hardware lifecycle: `hardware/`.
- Hardware identity/status presentation: `hardware/device_identity.py` and
  `ui/hardware_status.py`.
- CSV/JSON/XLSX/filesystem adapters and SQL Server infrastructure:
  `infrastructure/`. Forward-only migration logic is in
  `infrastructure/database/migrations.py`; immutable SQL scripts are in
  `infrastructure/database/sql_migrations/`; guarded integration reset and
  backup/restore operations are in `infrastructure/database/maintenance.py`.
  Database SQL remains private to this layer. Repository contracts, SQL-primary
  orchestration, and read-only reporting live under `application/`; reporting
  records/CSV formatting live under `domain/`; the report dialog lives in
  `ui/database_reports.py`. Database replacement editor state and atomic
  change orchestration live in `application/replacement_persistence_workflow.py`;
  its SQL-aware dialog lives in `ui/database_replacements.py`.
- Administrator criteria INI persistence: `infrastructure/limit_profile_repository.py`.
- Unit notes: entry formatting and conflict errors in `domain/unit_notes.py`;
  save orchestration in `application/unit_notes_workflow.py`; dialog in
  `ui/unit_notes.py`; optimistic SQL/memory saves in the database repositories.
- Session-only administrator authorization and dialogs:
  `application/admin_session.py` and `ui/admin_config.py`.
- Read-only accepted-reading history presentation and clipboard/export actions:
  `ui/reading_history.py`.
- Reference authorization lifecycle:
  `application/reference_session.py` and `domain/reference.py`; run-local
  reference labels and deduplication: `domain/reference_catalog.py`.
- Typed support events: `domain/support_events.py`; queue/correlation ownership:
  `application/support_logging.py`; rotation/redaction/bundles:
  `infrastructure/support_log_writer.py` and `infrastructure/support_bundle.py`;
  support dialogs: `ui/support_logs.py`.
- Compatibility behavior for older callers: existing root-level facades.
- Packaging and deployment behavior: `ilm_app.spec` and the PowerShell release
  scripts, not application runtime modules. SQL migrations are required runtime
  resources: `ilm_app.spec` discovers every source `.sql` migration through
  `tools/release_resources.py` and packages it under
  `_internal/infrastructure/database/sql_migrations/`. Release verification
  requires the packaged filenames and SHA-256 hashes to match source.
- Standalone per-user installer/updater: `tools/updater/Updater.Core.ps1`
  (verification, staging, transaction/recovery and shortcuts) and
  `tools/updater/Update-LightWorkbench.ps1` (Windows Forms and background runspace).
  Root `Install or Update Light Workbench.cmd` launches it. `package_updater.ps1`
  creates the bootstrap ZIP; `tools/release_metadata.py` creates/verifies built
  file inventories and publication metadata. These are deployment tools, not
  application runtime or database migration modules.
