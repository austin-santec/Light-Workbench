# Testing and Release

## Test layers

### Unit tests

Persistent logging checks in `tests/test_support_logging.py` use temporary
folders, injected streams and synchronized fake writers. Cover one append open
across repeated events, immediate readability/per-event flush, size/date rotation
and old-handle release before compression, open/write/flush/close failures,
fallback/memory behavior, same-thread write/flush/final-close ownership, and
bounded shutdown with a full queue/blocked write. Verify one size scan per
status request and fresh totals after external inactive-file deletion.
`tests/test_support_bundle.py` verifies active-file export after a successful
barrier and matching manifest hashes; `tests/test_support_logs_ui.py` verifies
that a failed/timed-out flush warns without creating a bundle. Preserve existing
redaction, raw evidence, event ordering and overflow reporting.
Before packaged deployment, check continuous logging, rollover, support export,
unavailable primary/fallback locations, the size-warning/status display and
normal close on a target workstation. A flush is not a guarantee against power
loss or native process termination; no acquisition-speed gain is inferred from
temporary-file benchmarks.

`tests/test_reading_table.py` uses offscreen Qt and in-memory runs to cover
zero full-table rebuilds/column resizes during repeated provisional readings,
stable cell identities/selection/scroll, filtered pending-channel transitions,
comparison columns, SM/MM headers, failure-brush reset and Clear Workspace.
Accepted-reading publication is also checked in the existing main-window write
test. Repeating a full refresh without content/structure changes must not resize
columns. These checks establish rendering operations, not real acquisition speed.
Before release, inspect live updates, saves/retests, filtered/comparison views,
selection and scrolling in both themes and target display scaling. Verify the
pending placeholders remain distinct from accepted values and column widths
stay stable during live updates. Packaged/manual behavior needs its own check.

Desktop operator-session checks use fake startup dialogs, temporary QSettings,
and memory repositories; they must not require SQL Server or hardware. Cover
mandatory confirmation on each normal launch, blank initials/remembered station,
exit before database/window initialization, normalization and validation, User
menu placement, apply/cancel and busy guards, loaded versus session identity,
Clear Workspace retention, continuation/retest mismatch choices, and current
authors on new accepted attempts. Before release, manually check startup and
User > Change User/Station... in the packaged app, both themes/display scaling,
new runs, loaded history, cross-user continuation, and reference/device retention
after clearing. Automated memory/fake tests do not qualify deployed SQL or
hardware acquisition behavior.

Use for calculations, validation, parsing, persistence transformations, and
domain models. These tests should be fast and hardware-free.

### Adapter contract tests

`tests/test_idle_live.py` covers automatic preview using fake meters and
offscreen Qt: raw power versus session-authorized IL, SM/MM pairs, one pending
read, profile pacing, malformed pairs, stale replies, error retry suppression,
exclusive ownership, native-thread serialization, source cleanup, foreground
handoff, workspace cancellation, local/remote transitions and asynchronous
close. UI checks ensure preview does not create a pending write or table rows,
does not authorize historical references, and does not disable foreground
controls. A failed legacy-file load must resume preview.

Before release, qualify the connected OP815 with and without a valid session
reference, both modes and representative timing/averaging profiles. Verify
live display without a switch/database, checkbox pause, local/remote control,
Start Run, reference calculation, Live IL/diagnostics dialogs, reconnect/device
swap, history loads/Clear Workspace and closing mid-pair. Confirm sources turn
off before each handoff and no preview can be written to a run. Exercise loss
of communication and explicit retry without an automatic reconnect loop. Check
both themes/scaling and the packaged application. Fake tests establish none of
these physical or deployment observations.

Low-loss replacement recovery uses `tests/test_effective_replacement_analysis.py`,
`tests/test_low_loss_recovery.py`, and the replacement-analysis/batch suites.
Synthetic 36-front/37-physical data must recommend 37 for failing logical 26
despite a 0.3004 dB candidate wavelength, retain displaced 26 as failing unused
inventory, preserve append-only analysis history and links, and require a real
post-recording logical retest before COC eligibility. Check zero IL, mixed
low/failing wavelengths, invalid/newest evidence without favorable fallback,
assignment isolation, restart/reload, advisory display and spare ranking.
Unversioned snapshots must be stale and rejected before direct/batch SQL writes;
use a DB-API fake for SQL orchestration and the isolated integration database
for real integration tests. Read-only inspection of a production run is not an
integration test and must never save a new analysis or replacement. Manual
recording/retest and packaged UI checks remain separate release gates.

OP815 wavelength checks in `tests/test_op815_driver.py` cover both normal and
diagnostic reads with zero-based, one-based and observed 3/5-of-7 metadata.
Matching wavelengths must not emit index-mapping warnings, and raw index/count
must remain logged. Unavailable metadata stays nonblocking; actual wavelength
mismatch still blocks ReadPower, including a mismatch at the final pre-read
check. Rebuild and confirm the warning is absent on the real ILM before calling
the packaged behavior verified. No vendor-specific index table is inferred.

Explicit connection refresh is covered in `tests/test_connection_refresh.py`
using fake VISA/DLL calls, a real manager executor and offscreen Qt signals.
Check fresh same-unit probes, changed identity at the same USB address, stale
session cleanup/rediscovery, unavailable hardware, ambiguity and lease guards.
UI coverage includes loaded-history mismatch, same-unit retention, automatic
clear/autofill order, operator/station retention, meter reference invalidation,
late lookup/band/firmware replies, refilling a cleared workspace and pending-save
guards. No acquisition, routing, band writes or database writes belong in a
connection-verification test.

Before deployment, manually connect unit A, load/measure its data, unplug it
without software disconnect, attach unit B and click Connect Hardware. Confirm
the old run/table/comparison/analysis/setup disappear, B's identity and part lookup
appear, physical switch serial is blank, and user/station remain. Repeat for
OSX-100/150, individual Connect Optical Switch, same-unit reconnect, no device,
meter replacement and multiple devices. Confirm switch-only reference retention
and meter-loss invalidation. Exercise busy/pending-save guards and both themes;
do not treat the hardware-free suite as physical USB/VISA or packaged validation.

OSX-150 CLI firmware checks live in `tests/test_switch_firmware.py`. Fakes cover
the supplied fw field format, zero/partial versions, date-only builds, complete
hashes, duplicate/error replies, multiline packet gaps/status footers, OSX-100
exclusion, fresh IP queries, lease cleanup, reconnect cancellation, setup-bound
start resumption, nonblocking failure, read-only historical details, preservation
of known switch metadata and immutable snapshots across main-board pairings.
The repository contract also exercises nullable/preserved CLI JSON through the
memory repository and opt-in SQL repository path. Migration integration tests
check null defaults, JSON constraint and separation from SCPI firmware.

`tests/test_cli_metadata_coordination.py` adds fake-only coverage for one fresh
IP per combined band/fw operation, independent success/failure results, native
executor ownership and lease cleanup, OSX-100 exclusion, and fresh IPs for later
save-time checks/routes. Verify connection-bound firmware reuse with original
timestamps, first physical-serial confirmation, changed identities, same-device
verification, explicit refresh, failed-query suppression, IP recovery and joining
an in-flight query without a second request. Local-start tests cover rejection
and cancellation before CLI work, deferred confirmation reuse, changed-setup
cancellation, final preflight and an in-memory run creation retaining the saved
firmware snapshot and current-band write guard. These tests do not qualify real
network, USB/VISA or SQL execution.

Before deployment, apply migrations 0008-0011 to the target database using the
normal administrator workflow; do not edit migrations 0001-0010. Migration 0011
only redefines the `vw_ConfirmedExtraPorts` view. Migration 0010
replaces the extra-attempt unique index with a no-switch variant plus a
per-switch index and adds one CHECK; it alters no data. Migration 0009
is additive (new nullable columns, a `single` default for existing assignments,
new tables, a replaced per-unit index and an altered current-measurements view). Run SQL checks only on
the isolated integration database. Capture a real read-only fw reply on each
supported board/firmware, then manually verify connection collection and reuse,
start/continue/retest band refresh, explicit firmware refresh, unset
IP/Continue Without and query-failure operation, changing physical Switch serial,
same-switch/new-main-board pairing, old-run reload after a firmware update and
read-only Details/Refresh in both themes. Screenshot-based parser tests are not
physical qualification. The 2026-12-01 capture attempt at the last-known endpoint
timed out; actual fw collection and packaged deployment remain pending.

OSX-150 band tests in `tests/test_switch_band.py` use fake sockets, manager
leases, workers and Qt dialogs. Cover both register contracts, exact allowlisted
commands, echoed/partial replies, unknown/binary/invalid reads, explicit
unsupported-register fallback versus timeout, .99.10/no-IP/manual/cancel paths,
unchanged USB availability on CLI failure, current/default readback invariants,
restart warnings and Change Current Band Too, immutable loaded band, fresh
continuation checks, late results, pending-write retry checks and opposite-band
analysis exclusion. Save-time policy regressions count zero band queries during
live/repeated acquisition and channel routing, one query per measurement save
attempt, and a fresh check per retry with the same sample/UUID. Matching-band
saves retain the acknowledgement handshake; opposite-band and timeout failures
block writes and clean up. Both SCPI and CLI extra-port save paths must propagate
band failures to run-level handling instead of optical-signal prompts. Unavailable
readback shows the underlying error without mismatch/new-run/band-write choices;
confirmed mismatches retain their existing resolution. Manual/default-only
workflows retain their original evidence requirements.
Captured-response regressions cover the text plus four-byte
status footer, fragmented success frames, exact Invalid register address errors,
nonzero/unknown status, truncated frames and footer-only payload rejection.
These automated tests use no physical hardware or live SQL. Read-only physical
detection on one default-only board was separately recorded on 2026-11-30;
it does not qualify writes, reboot behavior or the other board version.

Before deployment, capture actual raw register responses and verify command
framing on each board version. Exercise assigned/unassigned/unavailable IP,
manual selection, actual O/C changes, default-only restart/boot confirmation,
dual-board default and current independently, reboot reverting to default,
stop/reconnect/continue mismatch resolution, and temporary-read discard with a
database retry. For the start-and-save policy, inspect trace logs while allowing
multiple live updates on one channel: there should be no band requests until
Write IL, then one check per save attempt. On controlled test data, qualify
matching, opposite-band and unavailable-readback save outcomes, both extra-port
routing methods and continuation after failure. Confirm source/reference behavior and optical settling with
qualified equipment; do not infer it from register readback or invent a delay.
Review the panel and dialogs in both themes at workstation scaling. The normal
SCPI routing and extra-port CLI paths must retain their existing qualification.

Use the same behavioral checks for simulated and vendor adapters where
possible: connect, read, channel selection, invalid responses, and cleanup.

### Integration tests

Use for Qt worker lifecycle, controller state transitions, run continuation,
file persistence, COC export, and dialog behavior. Use fakes rather than real
hardware.

SQL Server migration and repository tests must use a dedicated disposable
integration database such as `LWBTestDB_Integration`, never the development or
production database. Cover migrations, constraints, transaction rollback, UUID
idempotency, atomic two-wavelength writes, attempt numbering, current-value
views, and database-unavailable behavior. Historical bulk-import tests are not
required by the approved clean-start design.

Recommendation-linked replacement batches must verify that multiple queued
recommendations save against one pre-save source state, retain their adoption
links, and do not invalidate each other during the transaction. Cover genuine
source changes and rollback after a later invalid candidate or insert failure.
`tests/test_replacement_batch_save.py` exercises memory and fake DB-API paths;
it does not establish actual SQL Server lock or concurrency behavior. Complete
isolated SQL and packaged manual verification before closing that qualification.
For the manual check, reload the saved run, confirm the analysis is current
(recalculate if source data has changed), queue the intended recommendation
pairs, save once, and reload to verify every recorded mapping and link. Record
physical replacements already performed rather than repeating them. A new
verification run must supply post-replacement measurements before they can
qualify the new mappings for COC output.

Database run-load performance instrumentation is hardware-free and must be
tested with fake repositories, factories, clocks, and support loggers. The
read-only benchmark is `tools/benchmark_database_run_load.py`; it must never
target a production database in automated tests or modify schema/run data.
Phase 1 baseline measurements from the host laptop are retained under
`build/database-run-load-baseline-99190-run1.json` and
`build/database-run-load-cold-baseline-99190-run1.json`. Phase 2 uses a bounded
rollback-only read session and bulk related-run measurement retrieval. Repeat
the benchmark on both the host and remote workstation after connection-scope
changes; do not infer remote Wi-Fi performance from host-local timing alone.
Phase 3 enriches the loaded context with the unit run index and related-run
snapshots. Tests must prove that automatic UI publication and repeated status
refreshes issue no repository calls, while an explicit comparison selection
still performs a fresh database load.

Example read-only source-tree benchmark:

```powershell
& 'C:\Users\Austin\AppData\Local\Programs\Python\Python311-32\python.exe' `
    tools\benchmark_database_run_load.py `
    --main-board-serial 99190 `
    --run-number 1 `
    --warmups 1 `
    --iterations 3 `
    --output-json .\build\database-run-load-baseline.json
```

Replace the interpreter path and serial/run values for the workstation being
tested. The command reads the existing per-user database configuration and
does not write to the database. The application logs remain the authoritative
place for packaged-application timing from a target computer.

For a Phase 2 comparison, retain both warm and cold output:

```powershell
python tools\benchmark_database_run_load.py --main-board-serial 99190 --run-number 1 --warmups 2 --iterations 10 --output-json .\build\database-run-load-phase2.json
python tools\benchmark_database_run_load.py --main-board-serial 99190 --run-number 1 --warmups 0 --iterations 5 --output-json .\build\database-run-load-phase2-cold.json
```

Confirm that `database_connection_count` and `database_transaction_count` are
one, `projection_measurement_query_count` is one when related runs exist, and
all measurement/routing/analysis row counts match the Phase 1 baseline. A load
session always rolls back on exit, including successful reads, and must close
before the context is published to the UI.

For Phase 3, also inspect `connection_open` and `read_session_cleanup` in the
workflow stage map and the context/publication stages in
`database.run_load_ui_completed`. Preserve row counts and status/COC results
from Phase 2. On a remote workstation, compare total workflow time with
`connection_open`; a dominant connection stage is an endpoint, authentication,
driver, or network concern rather than evidence that additional repository
queries remain.

Database-health-monitor tests use injected probes, task runners, and clocks;
they must not wait for the real 60-second interval or contact SQL Server.
Cover disabled/checking/ready/unavailable transitions, startup and manual
requests, recovery, single-in-flight coalescing, periodic log suppression,
credential-safe tooltips, and shutdown with a late result. UI checks must
verify readable light/dark styling and that clicking queues a check without a
modal dialog. Release smoke testing must confirm that startup remains
responsive and the packaged monitor uses short-lived connections with the
same settings as normal database operations.

Routine monitor probes must execute only the configured-database identity query,
without migration-file discovery or migration-history reads. Fake connection/
cursor tests verify command/connection timeouts, database identity, error
classification, credential-safe results and deterministic cleanup. Injected
monitor tests verify separate connectivity/schema timestamps, full startup/manual
checks, full verification after connectivity recovery, preservation of known
schema failures (including after an intervening network failure), coalesced
manual requests during a ping, and newer operation results superseding late
background responses. A successful ordinary operation alone cannot clear a
failure or supply missing full verification. No SQL migration is needed.
Before deployment, test cold startup, network/authentication outages and recovery,
schema incompatibility, manual recheck and close during a probe on controlled
test environments. Confirm routine checks do not re-read migration history;
the indicator remains advisory and does not bypass operation readiness checks.

Database configuration tests must cover the default Windows Authentication
mode and explicit SQL-password mode. Use synthetic credentials only. Assert
that SQL-password connection strings contain UID/PWD without
`Trusted_Connection`, that Windows strings contain `Trusted_Connection` without
UID/PWD, and that usernames/passwords with ODBC metacharacters are safely
quoted. Support-log and diagnostic tests must prove that passwords, PWD values,
connection strings, and settings representations never appear in output.

Administrator migrations remain Windows-authenticated even when runtime
stations use SQL-password authentication. No test may modify the live SQL
login, `LWBTestDB`, or a workstation's real `database.ini`.

Run the current migration integration tests explicitly on Windows:

```powershell
$env:LWB_TEST_SQL_CONNECTION_STRING = "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost\SQLEXPRESS;DATABASE=LWBTestDB_Integration;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
python -m tools.migrate_database --server "localhost\SQLEXPRESS" --database "LWBTestDB_Integration" --trust-server-certificate
python -m unittest tests.test_database_migrations tests.test_database_maintenance
Remove-Item Env:LWB_TEST_SQL_CONNECTION_STRING
```

Without that environment variable, SQL integration cases are skipped while
the hardware-free migration-runner tests still run. Never substitute
`LWBTestDB` or a production database in the integration-test command.

To prove that the integration environment can be recreated and restored, use
the guarded maintenance commands. Both commands reject any database name other
than `LWBTestDB_Integration` and require the name to be repeated explicitly:

```powershell
python -m tools.reset_integration_database --server "localhost\SQLEXPRESS" --database "LWBTestDB_Integration" --confirm-reset "LWBTestDB_Integration" --trust-server-certificate
python -m tools.verify_database_backup --server "localhost\SQLEXPRESS" --database "LWBTestDB_Integration" --confirm-database "LWBTestDB_Integration" --trust-server-certificate
```

The verification command creates a temporary SQL Server backup, restores it as
`LWBTestDB_RestoreVerification`, runs `DBCC CHECKDB`, verifies the migration
and object counts, then removes both the restored database and temporary backup.
Use `--keep-backup` only when an administrator intentionally wants to retain
that integration backup.

COC coverage must include whole-pair multi-run overrides, run/criteria/physical
port compatibility, model-specific strict publication limits, optimization
confirmation, 45/48 base-template selection, row trimming, continuation pages,
merged ranges, print area and pagination, source-template immutability, and
preservation of source run readings. Verify expanded COCs in Excel and on the
target printer before deployment; workbook round trips alone do not establish
printed layout.

For current-unit COC export, run `tests.test_coc_current_database`,
`tests.test_coc_report_modes`, `tests.test_coc_export_dialog`, and
`tests.test_database_connection`, alongside existing COC/main-window suites.
Cover fresh reads from an older displayed run, newer failing retests, voids,
assignment isolation, source changes during confirmation/output selection,
read failures, and restoration of read isolation without commits. Check Both
(default), 1310-only, and 1550-only against their actual templates; unsupported
model/mode choices must remain unavailable. Single scope never changes the
acquired pair or main-table status.
COC regression coverage must also combine an older full pass and newer partial
retests with different saved failure/warning limits. All measured channels must
remain present; the newest failing reading must block publication rather than
falling back. Assert that the selected context's criteria are applied uniformly
and its failure limit appears in the preview, failure messages, export
provenance, and every printed continuation header. Hardware identity, band,
assignment, and replacement verification exclusions still apply.
Administrator override coverage must verify controls hidden for normal users,
authorization at preparation/final export (including revocation during output
selection), finite positive input, preview updates, scope changes, and reset
on reopening. Verify unchanged source criteria, accurate printed/exported
limits, original/effective criteria and operator/UTC audit attribution. The
override must not suppress missing/invalid readings or replace newer failures
with older passes; it must not inherit replacement-analysis numeric bounds.

Workbook checks include 36, 45, 46, 48, 49, and 288 channels in all three
OSX-150 SM report scopes, repeated headers/logos, row styles/merges, exactly one
row per channel, scope filenames/provenance, and unchanged source templates.
The two single templates must be present in the packaged Templates directory.
Excel PDF rendering of synthetic 288-channel reports in all three scopes on
2026-12-18 produced seven pages each; representative first, continuation, and
last pages were visually inspected. This does not qualify a physical printer
or a live SQL Server deployment: those manual checks remain required. See the
dated COC handoff for the exact automated results and remaining validation.
Normal Excel opening without recovery is a separate required check: PDF
rendering and openpyxl parsing alone do not establish package acceptance.
Use realistic full per-channel provenance, not only a small source-run list.
Verify a short document description, hidden lossless provenance JSON, and
30,000-character chunks for records exceeding one cell. Excel round-trip
copies must retain all measurement IDs and criteria, have no repair-load flag,
and keep the report's expected page count. The 2026-12-18 repair follow-up
verified these checks in all three 288-channel scopes using 19259's saved data.

Run-purpose coverage must verify the Production default, production-report
filtering, terminal completion policy, purpose display for loaded runs,
continuation/retest preservation, and purpose-neutral COC/replacement-analysis
eligibility. Purpose alone must never create a void record. Legacy file-backed
runs without a purpose remain loadable for historical review.

Iterative replacement coverage must verify assignment isolation, newest
whole-pair selection, current-map matching, unused-extra carry-forward,
replacement chains and verification states, every persisted result state,
deterministic source fingerprints, permanent run voiding, and COC/status
consistency. Migration tests must discover migration 0005, preserve old rows,
convert excluded reasons to valid JSON, and retain legacy analysis statuses.
They must also discover migration 0006, preserve ambiguous historical rows,
and reclassify only unambiguous extra-candidate measurements.

Persistent-connection tests must verify partial connection success, duplicate
session prevention, exclusive lease conflicts, release without disconnect,
single-thread native calls, laser-safe shutdown, and application-close cleanup.

Extra-channel coverage must remain hardware-free. Verify that missing admin
configuration defaults OSX-150 to CLI tunneling while preserving an explicitly
saved SCPI selection. SCPI extras use the exact finite configured
range, call only `set_channel()`, treat the requested configured channel as the
physical candidate identity, confirm the same logical value through `CLOSe?`,
skip accepted continuation rows, hide No More Physical Ports, and never save a
failed route. Preserve CLI coverage for exact `b0 writereg mems.ch <port>\r\n`
formatting, TCP port 2323, raw (not Telnet) transport, bounded reads, separate
initial/idle timeouts, text and binary response classification, binary hex
capture, acknowledgement/error/unverified classification, optional readback, sequential
unknown-capacity probing, retry/discard behavior, and safety-ceiling
enforcement. Both methods must verify routing serialization, part-number
front-panel planning, explicit-write-only persistence, support provenance, and
no automatic method fallback. Fake hardware/sockets must be used; CI must never
require a reachable switch LAN interface.

Extra-channel coverage must also verify the `Extra channels only` mode: a new
OSX-150 database run starts at `N + 1` without front-panel readings, a stopped
or incomplete extra-only run can resume while preserving its saved routing
method, a front-panel run cannot be continued in that mode, OSX-100 is blocked,
SCPI reaches its configured endpoint, CLI starts sequential probing, explicit
Write IL is required for persistence, and the result is supplemental rather
than a false missing-front-panel failure. No normal post-full-pass offer should
be shown for an explicitly selected extra-only run.

### Manual hardware smoke tests

Required before a release that changes driver behavior, worker lifecycle, or
measurement timing. Verify the ILM, switch, driver, VISA resource ownership,
reference calculation, start/stop, and clean close behavior.

For scheduled averaging, verify one-, two-, and three-sample profiles at
distinct absolute offsets. Confirm that every wavelength takes the configured
number of samples, the displayed/calculated value is their arithmetic mean,
and the hardware trace retains raw samples and actual offsets. Confirm that
reference calculation and Live IL use the same schedule, while a continuation
or retest uses the saved run profile even if the active administrator profile
has changed.

For SCPI-mapped extras, verify the configured range on representative OSX-150
firmware, including `CLOSe?` logical-channel confirmation and mismatch failure
handling. Confirm that no test treats its response as a physical port. For
direct physical-port routing, additionally verify TCP/2323 framing and
termination on both supported models/firmware families, capture actual success
and error responses, confirm whether an approved readback exists, test the
operator-confirmed unverified path, and prove that returning to a normal
channel uses `CLOSe` and logical `CLOSe?` confirmation.

## Required checks

Database session-timing coverage uses deterministic monotonic/UTC clocks and
fake repositories/connections. Cover explicit stop/continue gaps, UUID retries,
late/coalesced checkpoints, atomic final close/rollback, failed/uncertain saves,
stale-session recovery at the last checkpoint, partial/legacy timing, pairing
transitions, numeric report export, and assignment interval union. Migration
0007 must preserve prior migrations and enforce one open session per run.
The opt-in SQL migration cases verify the actual summary view and unique index
only against `LWBTestDB_Integration`; fake SQL tests do not qualify T-SQL execution.
Before deployment, manually test stop/continue across application restarts,
forced termination on controlled test data, database outage/retry, concurrent
station ownership, Run information/history, and the report columns in light/dark
mode. Do not declare interrupted estimates exact or claim the update is ready
on a target database until migration 0007 is applied and verified there.

```powershell
python -m unittest discover -s tests
python -m py_compile path\to\changed_module.py
git diff --check
```

The full test suite should pass before building an executable.

The repository workflow at `.github/workflows/tests.yml` repeats the
hardware-free test suite and static validation on push and pull request. It
uses Linux CI intentionally because these checks use simulated/fake hardware;
the real OP815 DLL and Windows packaging remain local Windows release steps.

## Optional contributor checks

Install the optional tools with `python -m pip install -r
requirements-dev.txt`. Then run the checks directly or install the local
pre-commit hooks:

```powershell
python -m black --check --config pyproject.toml .
python -m ruff check --config pyproject.toml .
python -m mypy --config-file pyproject.toml
python -m pre_commit install
python -m pre_commit run --all-files
```

These checks are development conveniences only. They are not required on a
machine that only runs the packaged executable.

## Build rules

- Build using the documented 32-bit Python environment.
- Use `build_windows.ps1` and `ilm_app.spec` rather than ad-hoc PyInstaller
  commands.
- Run `verify_release.ps1` against `dist\LightWorkbench` before creating a
  deployment ZIP.
- Use `package_release.ps1` to create the versioned ZIP after the distribution
  has been manually smoke-tested.
- Build from a clean or controlled environment when preparing a release.
- Verify that support files, templates, assets, documentation, and
  `OP815M.dll` are present beside/in the packaged application as intended.
- Require the Microsoft Visual C++ 2015-2022 Redistributable (x86) on build and
  target computers. Do not package application-local `VCRUNTIME140.dll`,
  `MSVCP140.dll`, or `MSVCP140_1.dll`; stale private copies can force ODBC
  Driver 18 to load an incompatible runtime and fail with a generic `HY000`.
- Treat every file in `infrastructure/database/sql_migrations/` as a required
  immutable runtime resource. `ilm_app.spec` discovers the `.sql` files
  dynamically and places them under
  `_internal/infrastructure/database/sql_migrations/` in the one-folder build.
- Smoke-test the packaged executable separately from running the source.

## Generated files

`build/`, `dist/`, `__pycache__/`, packaged ZIP files, explicit exports, and
legacy/sample local run data are generated artifacts. They should not be
treated as source modules or used as the location for architecture decisions.

## Release checklist

- Version updated in `config/app_info.py` when appropriate.
- Support logging tests cover JSONL validity, date/size rollover, compression,
  indefinite retention, over-size warnings, redaction, bounded queues, fallback writing,
  trace fan-out, bundles, and UI dialogs without using real hardware.
- Tests pass.
- Start Run preflight tests cover normal-operator field blocking,
  channel-mode validation, reference authorization, the Admin metadata-only
  exception, and no-file/no-hardware-side-effect failures.
- Build succeeds.
- Packaged executable starts on a clean target machine.
- Dependency check is included.
- `Check Dependencies.cmd` reports a missing system x86 Visual C++ runtime
  before attempting to launch the packaged application.
- README and installation instructions are current.
- No production measurements or machine-specific paths are packaged.
- Release notes describe behavior changes and migration concerns.

`build_windows.ps1` calls `verify_release.ps1` automatically after copying the
support files. The verifier checks the executable, installation guide,
dependency checker, operator guide, PyInstaller `_internal` directory, and COC
templates. It also requires the source and packaged SQL migration directories
to exist, verifies that the source set is nonempty, and compares every packaged
migration with source by filename and SHA-256 hash. Missing, altered, or stale
packaged migrations fail verification; the verifier never repairs a release.
The verifier also rejects application-local Visual C++ runtime DLLs that could
override the supported system x86 redistributable.

`build_windows.ps1` also copies the standalone updater and launcher into the
distribution and invokes `tools/release_metadata.py` to write `release-build.json`.
This inventory includes every payload file's size/hash, version, unique build ID,
build timestamp, source revision and required schema version. The Git revision
identifies the checkout's HEAD, not proof that its worktree was clean. The unique
build ID distinguishes builds with the same application version. Release
verification rejects modified, added, missing or linked payload files; a version
change in source requires rebuilding rather than relabeling an old executable.

`package_release.ps1` repeats verification and creates:

- `releases\LightWorkbench-v<version>.zip` (application payload).
- `releases\LightWorkbench-release.json` (matching archive size/hash and build ID).
- `releases\LightWorkbench-Installer.zip` (standalone bootstrap, no Python/Qt).

It does not build the executable; build first, then manually smoke-test it.
Use `-Force` to replace existing local artifacts, including another build with
the same version. `-DatabaseNotice '...'` adds an operator-facing deployment
notice; it never executes SQL. `package_updater.ps1 -Force` creates just the
portable bootstrap from source without building the application. Application
packaging uses the updater files from the verified distribution.

### Managed updater publication and installation

Build/package from the repository with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\package_release.ps1 -Force
```

Publisher only: copy the versioned application ZIP into the release share as
`LightWorkbench.zip`. Complete that copy under a temporary name, then replace
the published ZIP and publish its matching `LightWorkbench-release.json` last.
Do not edit the sidecar to describe a different archive. Supply the installer
ZIP to new stations as well. A client seeing an inconsistent publication fails
verification and retains its application; it can retry after publication finishes.
The default share is `V:\Austin's Work\Light Workbench\database version`;
clients can enter a UNC path instead. No publishing/network write is performed
by the build, packaging, or station updater commands.

Users extract the installer locally and double-click
`Install or Update Light Workbench.cmd`; do not run inside a ZIP. See
README_INSTALL for the operator procedure. Windows PowerShell 5.1/Windows Forms
are used; Python is not required on stations. Scripts run without requesting
elevation; organization-enforced script restrictions still apply. Prerequisite
installation and database migrations remain separate administrator tasks.

The per-user root `%LOCALAPPDATA%\Programs\LightWorkbench` is claimed only if
empty/new or already marked as owned. The updater owns Application, Previous,
Updater, its journal and GUID staging folders, and the two explicitly named
desktop shortcuts. Every deletion is restricted to owned slots with canonical
path/reparse-point guards. Old manual installations, arbitrary desktop links,
the existing `%LOCALAPPDATA%\LightWorkbench` settings/log tree, QSettings and
exports remain outside its ownership. Updater settings/logs live in Updater.
The stable updater engine is installed create-only and is not self-updated by
payload replacement; deploy future engine upgrades separately from a current
bootstrap after closing the updater, preserving its settings/logs.

One named mutex serializes updates for the installation. Checks run in a
background PowerShell runspace, never the Forms UI thread. Active applications
must close normally; the updater never terminates processes. It verifies a
local ZIP copy's size/hash and unchanged publication, rejects unsafe/duplicate/
linked archive entries, verifies all payload hashes and required layout, then
switches complete folders on the same volume with a recovery journal. Shortcuts
are backed up before activation. Startup recovers interrupted switches before
network access; failed recovery retains evidence rather than guessing. The
previous application is retained, but neither binary fallback nor startup alone
qualifies database compatibility or a hardware workflow. Hashes provide package
integrity/consistency; the release share remains the publisher trust boundary.

Automated checks: `python -B -m unittest tests.test_release_metadata
tests.test_windows_updater`. The latter runs actual Windows PowerShell ZIP,
filesystem, COM shortcut, background runspace, package-script and lock scenarios
inside temporary folders (including spaces/apostrophes), with synthetic payloads
that are never executed and fake running-process checks. It is skipped outside
Windows. No real share, user desktop, SQL or hardware is contacted.

Manual qualification remains required: bootstrap dialog/layout and progress on
a target workstation, actual share access, real application close/launch,
prerequisite messages, copy interruption and restart/recovery, station settings/
logs retention and successful use of the installed packaged application. Neither
fake payloads nor a prepared installer ZIP establish deployment acceptance.

`smoke_test_release.ps1` is an optional Windows GUI startup check. It verifies
the distribution, starts the packaged executable without connecting to
hardware, confirms that it remains alive through startup, and then closes it.
Run it before packaging when a clean-machine or release smoke test is needed.
