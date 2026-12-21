# Program Design

## Purpose

Light Workbench is a Windows optical-test application. Its current primary
workflow controls supported Santec OSX-100/OSX-150 optical switches and an
ILM-100 exposed as an OP815 power meter. It supports operator-selected SM
(1310/1550 nm) and MM (850/1300 nm) insertion-loss modes, guides the operator
through channel testing, stores accepted readings in SQL Server, and provides
analysis and COC export tools. OSX-150 MM data can be measured and analyzed but
does not have an approved COC workflow.

The long-term design must also support an OPM and separate laser source. The
application should therefore describe the test capabilities rather than being
hardcoded around the current ILM hardware.

## Current runtime boundaries

OSX-150 band control uses `application/switch_band.py` for transient asynchronous
state, `domain/switch_band.py` for band values/evidence, and
`ui/switch_band.py` plus `ui/switch_band_workflow.py` for main-window presentation.
The existing hardware manager owns serialized register operations; vendor
commands remain in `hardware/santec_band.py` and the optical-switch adapter.
Automatic detection, explicit manual fallback, both board contracts and restart
rules are specified in HARDWARE_ARCHITECTURE. The setup band describes the
loaded run, while the separate panel describes connected hardware. Loading a
run never writes hardware. Run band is immutable across stop/continue/retest;
changing band requires a separate run or restoring the original device band.
Band metadata uses the existing hardware snapshot; no new table is needed.
Automatic-readback runs verify band once per measurement save attempt, after
locking the selected pair and before requesting persistence. Each save retry
checks again; acquisition/live updates do not poll the band. Unavailable band
readback blocks the save and stops acquisition with normal cleanup, then shows
a communication-failure message separate from confirmed mismatch resolution.
Accepted data and the existing run remain available for verified continuation.

OSX-150 CLI firmware information uses `domain/switch_firmware.py`,
`application/switch_firmware.py` and `ui/switch_firmware.py`. The read-only
Tools/Run information Switch Firmware dialog distinguishes a current connection
observation from the loaded run's historical snapshot and labels SCPI identity
firmware separately. Its Refresh never saves to the database. Optional fw reads
are serialized by the hardware manager and nonblocking for testing on failure;
connection-bound observations are saved by new-run switch identity resolution,
retaining their original query timestamp. Successful observations and failed
attempts are reused for the same verified context; reconnect/verification,
confirmed physical-serial changes and explicit refresh invalidate reuse. Generation
and setup binding prevent late results from starting another unit or updating a
historical switch. No credentials or Admin Mode are involved in reading firmware.
`domain/switch_metadata.py` carries independent band/fw results from one
connection-metadata read. The adapter shares one freshly queried IP within that
operation; the manager holds one exclusive switch lease and publishes both
results only after release. Later save-time checks and routes obtain fresh IPs.
Automatic connection notifications coalesce into one collection request.

Start Run makes local validation and operator choices before requesting CLI
work. The confirmed start intent is retained across asynchronous checks;
unchanged setup resumes without replaying dialogs. Clear/load/reconnect and
setup/reference/configuration changes cancel obsolete intent. A final pure
preflight rechecks current readiness/reference state before any run creation
or acquisition. Band evidence remains fresh at each acquisition start and each
measurement save attempt; firmware reuse cannot authorize a band.

The desktop composition and main window remain centered in `ilm_app.py`, with
supporting application, domain, hardware, infrastructure, and UI packages.
Root-level modules retained for older imports are compatibility surfaces, not
the preferred location for new responsibilities.

The current entry point is `ilm_app.py`. `ILMReadLoss.py` is an older console
workflow and should be treated as legacy unless a change explicitly requires
maintaining it.

**Desktop operator session**

Every normal desktop launch confirms tester initials and a positive station
number in `ui/operator_session.py` before constructing the main window or
initializing its database workflow. Initials start blank and are normalized to
uppercase; only the last station is remembered in per-user QSettings. Exit or
closing the startup dialog ends startup. The standalone `--check-dependencies`
utility does not start a testing session.

`domain/operator_session.py` holds the immutable current identity, injected by
the entry point into `MainWindow`. The header displays that identity and
`User > Change User/Station...` explicitly replaces it. Cancel preserves it.
Changing identity is blocked during acquisition, reference calculation, leased
hardware tools, and pending measurement/timing saves. This attribution is
independent of Admin Mode and database authentication.

Hardware Test Setup shows read-only session initials/station for a new run,
or the original saved initials/station for a loaded run. Loading history never
changes the current session. New runs use the session identity; continuation
and retests retain original run identity and attribute new accepted attempts
to the current user. A session/run mismatch explicitly offers a new run,
continuation retaining original attribution, or cancellation. Starting a new
run still follows the normal compatibility, criteria, and channel checks.
New analyses and reference context use the session operator; notes and
replacement dialogs default to that operator rather than a historical tester.
Existing explicit operator-entry fields in those dialogs remain available.

Typed, vendor-neutral domain models are defined in `domain/models.py`.
Shared default paths and injectable path bundles are defined in
`config/app_config.py`. Existing persistence modules retain compatibility facades
while the application migrates to those models.

The hardware-run lifecycle is owned by `application/run_controller.py`. The
controller owns the worker thread and exposes queued commands and UI-facing
signals; `MainWindow` owns presentation and operator prompts.

`application/live_controller.py` and `application/red_light_controller.py`
provide the same separation for the meter-only Live IL and switch-only Red
Light workflows. Red Light switch I/O no longer runs directly in the dialog's
UI thread.

`application/power_diagnostics_controller.py` provides the same worker boundary
for the non-recording Power Measurement Diagnostics tool. Its dialog can own a
meter controller and an optional independent switch controller; raw readings,
reference math, and history remain in memory and never enter run persistence.

`application/support_logging.py` owns the always-on support-event queue,
application/workflow/operation correlation, exception hooks, and trace fan-out.
Typed event envelopes live in `domain/support_events.py`; JSONL writing,
redaction, daily/size rotation, compression, retention, and support bundles
live in `infrastructure/`. Hardware adapters publish structured events but do
not know where logs are stored. UI code starts semantic events and exposes
status/export actions. Logging is best effort and may never become a hardware,
measurement, or persistence dependency.
The logging worker retains the active append handle and flushes each event.
It owns export flush barriers and final close; bounded shutdown leaves an
in-flight write with its owner until queued work drains. File rotation/date/
identity changes and fallback replace the retained handle. Status derives total
size and its over-limit flag from one scan. See SUPPORT_LOGGING for durability,
fallback and export-failure limits.

`application/hardware_planning.py` contains the pure channel-selection rules
for hardware runs. It converts UI selections into a `HardwareRunPlan` before
hardware is created, while preserving the worker's existing full-pass and
explicit-channel behavior.

`application/hardware_session.py` groups the transient operator state for an
active hardware run, including the pending uncommitted reading and the
configured channel count. This state is separate from persisted measurements:
only the existing commit path writes a reading to the run.

For a new automatic full pass, the required logical-channel plan comes from
the validated three-digit front-panel count in the part number. The switch's
`CFG:SWT:END?` value is only a configured-logical-channel check: a value below
the required count blocks the run, while a larger value does not add channels
to the required pass. After all required channels are explicitly written, the
worker can offer one optional extra-channel phase. The administrator-selected
method is captured in run hardware metadata and remains fixed. OSX-150 defaults
to `cli_direct`, which probes unknown physical capacity sequentially with
`set_physical_port()`. An administrator can select `scpi_mapped` to test the
finite configured range `N + 1..M` with `set_channel()` when those extras are
registered in the module map. Declining finishes the run. Partial,
manual-order, retest-only, loaded-only, failed, and canceled runs do not make
this offer; a continued full pass can offer it after completing all missing
front-panel channels.

The channel planner also supports `Extra channels only`. This explicit
supplemental mode is independent of a completed front-panel pass: it starts at
the first channel after the part-number front-panel count and bypasses
front-panel coverage in that run. A new run uses the current administrator-
selected SCPI or CLI method; a stopped or incomplete extra-only run continues
with the method saved in its hardware metadata. A front-panel run cannot be
continued as extra-only, and OSX-100 is rejected before hardware work begins.
Extra-only completion uses the normal database lifecycle, while its result is
supplemental rather than a standalone COC result.

`domain/extra_ports.py` owns routing-method identity, route confidence,
phase-state, and administrator safety values. `hardware/santec_cli.py` owns the
bounded raw TCP/2323 transport for the fixed
`b0 writereg mems.ch <physical port>\r\n` command. It separates the initial
response timeout from a short post-byte idle timeout so short binary frames do
not become false transport failures. The application worker
owns method dispatch, finite SCPI sequencing, CLI sequential probing, and
operator decisions; Qt owns only presentation.
The normal `set_channel()` path remains logical VISA/SCPI routing and returns a
typed logical-route confirmation. `CLOSe?` confirms the active logical channel;
it is never physical-mapping evidence. The worker resolves the documented
physical port independently from the assignment's effective channel map. The
distinct `set_physical_port()` capability cannot change or reinterpret this
contract. Both paths are serialized by the persistent hardware manager.

CLI extra-channel testing has a worker-owned IP-readiness gate before the
first extra route. The exact sentinel `192.168.99.10` means the switch still
needs an operator-assigned IP; a LAN-query failure is also actionable through
the `Recheck IP` prompt. The gate does not cache or independently probe the
address, and the route adapter continues to query the current address before
every `writereg` operation.

An extra candidate remains provisional after routing and measurement. Retry,
Stop Extra Testing, rejected readings, and route failures discard it; CLI mode
also supports No More Physical Ports. Only the existing Write IL commit path
creates one atomic two-wavelength database attempt. In SCPI mode, the requested
configured extra channel is also the physical candidate identity; `CLOSe?`
confirms only that logical target. CLI mode uses the explicit physical-port
request and does not call `CLOSe?`. This allows replacement analysis to use
accepted extras without making them required channels or direct COC rows.

`domain/measurement.py` owns the instrument-independent insertion-loss formula.
`domain/wavelengths.py` independently models the operator-selected OPM/source
wavelength pair. The selected mode is authoritative for new runs; historical
compatibility classifications remain readable for migration and review.
Workers provide absolute measurements and reference powers to this service,
which keeps calculation logic reusable for an integrated ILM or separate OPM
and laser source.

`domain/measurement_timing.py` defines the administrator-controlled timing
profile, including one to three strictly increasing absolute power-sample
offsets after source settling. The OP815 driver reads every scheduled sample
for each wavelength and returns the arithmetic mean while preserving raw
sample and timing diagnostics in the hardware trace. The same profile is
passed to normal runs, retests, Live IL, diagnostics, repeatability, and
reference calculation. A new run stores the full profile snapshot; a
continuation or retest uses the original snapshot, and a legacy run without
one uses the Standard profile.

`domain/diagnostic_analysis.py` owns the in-memory diagnostic sample model and
variation statistics. Manual samples and automatic monitoring samples carry
different acquisition methods so repeatability and stability analysis cannot
silently mix their populations. This module has no Qt, hardware, or
persistence dependencies.

`infrastructure/diagnostic_export.py` owns the explicit CSV/JSON export of
diagnostic history. The export is initiated by the operator and is separate
from run persistence; no diagnostic file is created merely by taking readings.
The operator may optionally include the in-memory OP815 hardware trace. CSV
exports write a companion `<history-stem>-hardware-trace.csv`; JSON exports
add a `hardware_trace` object containing session metadata and chronological
events. The trace is linked to each complete history reading by measurement ID
and is never collected or written by normal recorded hardware runs. Automatically
suggested filenames use local time and deterministic numeric collision suffixes.
The diagnostic hardware sequence performs a final `GetWavelength` verification
after source settling and immediately before `ReadPower`; an unsupported or
reported-OPM-wavelength mismatch blocks that sample. Index/count convention
differences are retained as diagnostic warnings and do not stop a normal
recorded run when the reported OPM wavelength is correct. This readback does
not verify the physical laser wavelength.

`domain/reference.py` owns the zero-reference-to-offset conversion and the
immutable reference snapshot model. `application/reference_session.py` owns
the session-only authorization bank, keyed by connected measurement context
and selected SM/MM configuration. Live IL and Power Measurement Diagnostics
may display temporary values, but only the main calculated-reference workflow,
Admin Mode's explicit manual-apply action, or an explicit diagnostic Apply
action can authorize recorded hardware acquisition. Accepted readings persist
the snapshot used for their calculation. Loading historical runs never changes this bank;
a confirmed ILM/power-meter disconnect clears it.

`domain/reference_catalog.py` owns legacy-file `Ref N` labels for immutable
reference snapshots. SQL-backed accepted attempts store a bounded reference
snapshot with the measurement. The file compatibility layer writes each unique
reference once in the CSV catalog and keeps a compact reference key on each
measurement row, while older per-row reference CSVs remain loadable.

`application/run_preflight.py` is the side-effect-free gate for production
Start Run entry points. It normalizes channel selection through the existing
planner and validates setup metadata, positive run number, connection
readiness, and reference authorization before the UI can create a run or hand
control to a worker. Normal operators must resolve every issue. Admin Mode may
explicitly continue with missing descriptive metadata, but cannot bypass an
unavailable instrument or an absent, invalidated, stale, or mismatched
reference. The preflight result contains structured issue codes so the Qt UI
can present one technician-friendly message and focus the first affected
control without putting validation or side effects in the UI layer.

`domain/replacements.py` owns replacement recommendations, designated-spare
selection, normalization of manually recorded replacements, append-only
replacement events, and derivation of the effective replacement projection.
It is kept independent of Qt, hardware adapters, and CSV/JSON file formats.
Replacement events document changes performed outside Light Workbench; this
workflow deliberately does not use `CLOSe?` or send mapping commands.

Replacement analysis treats finite, nonnegative low-loss measurements as valid.
The configured too-good limit produces an advisory, not a candidate exclusion,
review-required result or invalid verification retest. Formal failure and
optimization limits retain their existing meaning. The result dialog separately
shows projected/recorded unused physical ports with their measured classification;
a displaced failing port remains visible and is not described as a passing spare.
Only explicitly recorded replacements change assignment routing, and matching
post-replacement retests are still required for a verified pass and COC.

Database hardware identity transitions are handled by the assignment workflow.
The same active unit/switch pair is reused. A different pairing is confirmed
once at Start Run, then one database transaction closes every affected active
assignment, stops unfinished runs, and creates a fresh identity channel map
and run. The workflow assumes the external module-map reset protocol; it does
not command or verify the hardware map. Assignment-scoped measurements,
replacements, spares, analyses, and COC inputs never cross the transition.

`domain/part_numbers.py` owns supported OSX part-number parsing. Its validated
numeric channel field (at least three digits) is the authoritative front-panel
production count. There is no arbitrary 48-channel application ceiling.
The switch's SCPI-configured count is only a diagnostic/routing snapshot and is
not physical capacity. Replacement analysis and COC preparation consume the
part-number count and confirmed committed extra-port measurements; they do not
expose a manual count override.

`domain/coc_preparation.py` owns the report-publication boundary. It projects
all compatible persisted runs into one effective measurement set, selecting
the newest saved reading for each logical channel by written UTC time, attempt
number, and measurement ID. Legacy file records use deterministic run/attempt
order when timestamps are unavailable. The projection preserves whole
two-wavelength samples and provenance, validates physical-port changes against
completed replacements, requires every front-panel channel, applies the
model-specific fail limit, and derives non-blocking optimization
recommendations when the selected profile enables them. It validates the
approved COC combinations: OSX-100 SM (1310/1550), OSX-100 MM (850/1300),
and OSX-150 SM (1310/1550). OSX-150 MM remains unsupported. It has no Qt,
filesystem, workbook, or hardware dependency.
OSX-150 SM also supports explicit 1310-only and 1550-only reports. These select
the newest whole saved pair before validating the requested wavelength; the
acquisition workflow and default two-wavelength status are unchanged. Generated
workbooks repeat headers, logos, and formatting on 45-channel pages (288
channels require seven pages), without editing the source templates.
Historical numeric criteria differences do not exclude raw COC measurements.
The newest readings are assessed uniformly against the report context's saved
criteria; database exports use the latest eligible context. The preview names
this context and failure boundary, and output-copy limit headers and provenance
match it. Source criteria remain immutable. Identity, assignment, band,
model/mode, mapping and post-replacement verification checks remain enforced.
Prepare COC exposes a session-only failure-limit override only in Admin Mode.
The dialog defaults to the saved limit with override unchecked. Application
and domain preparation enforce admin authorization and finite positive input;
the controller checks authorization again at the final export boundary. A copy
of the report criteria carries the override, preserving source runs and global
configuration. Preview, validation, workbook headers and provenance use the
same value. The audit includes source/effective criteria and original/override
limits, operator and UTC timestamp. This export-only path omits replacement
optimization recommendations and preserves all other COC qualification checks.
Large export provenance is stored as lossless, chunked JSON in a hidden
`COC Provenance` worksheet, with a short document-description pointer. It must
not be placed in full in document properties, where Excel may require recovery
and truncate it. This audit sheet does not add report pages. Verify normal
Excel loading without recovery as well as workbook/PDF round trips.
COC preparation is operator-initiated only: the main window's explicit
Write COC... button and File-menu action call the validated workflow. Run
completion, manual stop, failure, and worker cleanup do not offer or prepare a
COC automatically.

The COC UI also owns a support-diagnostics boundary. Each explicit COC attempt
gets one correlation ID and ends with one canonical terminal event describing
whether it succeeded, was blocked by validation, was canceled by the
operator, failed technically, or produced a workbook with metadata persistence
incomplete. Validation evidence is structured and bounded; export failures
include the stage, exception type/message, selected template/output context,
and actionable operator guidance. These diagnostics do not change COC
eligibility rules, workbook contents, run persistence, or the explicit-only
COC workflow.

`application/coc_workflow.py` loads candidate runs through repository
interfaces and hydrates JSON-only physical-port and criteria details. The
`ui/coc_export_dialog.py` dialog presents the projection and report-wavelength
selection without a manual supplemental-run picker. For database data,
`application/coc_database.py` reads all unit runs fresh in a bounded serializable
read session, chooses the latest eligible run in the current assignment as
metadata context, and retains each source's actual hardware identity. It does
not inherit the displayed historical run's cutoff or cached projection.
`ui/coc_snapshot_loader.py` runs those reads off the GUI thread in a bounded
modal progress dialog. Confirmation and final export recheck a stable source
fingerprint; changes require review, and read failures block export. The
historical table remains unchanged. Legacy file review retains its context
selector and existing file-backed source behavior. Neither layer edits source
measurements or creates a synthetic combined run.

`infrastructure/run_repository.py` is the legacy-file boundary for CSV/JSON
run loading, explicit file persistence, and numbered-run lookup. New hardware
runs use the database-primary workflows and repository contracts under
`application/` and `infrastructure/database/`. The established `run_data.py`
and `run_persistence.py` import paths remain compatibility facades.

A database-backed run load owns one bounded, context-local read session. The
application workflow orchestrates the load while infrastructure reuses one
physical connection, rolls the read transaction back on exit, and bulk-loads
related-run measurement history. The session ends before the loaded context is
published to Qt and does not alter ordinary write transaction ownership.

That immutable context includes the unit's lightweight run index and the
assignment's related run snapshots. Qt publication derives comparison choices,
composite/COC status, and replacement-analysis display data from the context,
without repository calls. A user-requested comparison or numbered-run load
creates a new context and therefore observes current database state.

`application/database_health_monitor.py` owns the advisory database-health
lifecycle. After the main window is ready it runs a short-lived schema
preflight outside the Qt GUI thread. Manual rechecks also perform full preflight;
approximately once per minute, routine checks confirm the configured database
identity without reading migrations/history. After a failure, successful
connectivity is followed by full verification before Ready can return. Immutable
disabled/checking/ready/unavailable snapshots track connectivity and last schema
verification independently; known schema failures remain visible and successful
ordinary operations do not establish schema compatibility. The
compact top-row control in `ui/database_status.py` renders those snapshots and
allows a manual recheck. Every probe closes its connection, may warm normal
ODBC pooling, and never replaces the authoritative preflight performed by a
database operation. Shutdown stops scheduling and ignores late daemon-probe
results without waiting on the network timeout.

`domain/run_status.py` owns the derived two-part run assessment. Completion is
based on accepted readings compared with the saved hardware plan, while result
quality is based on the active criteria, front-panel coverage, replacement
analysis, and the shared latest-measurement COC projection. The main window
renders the assessment beside the table filters and persists only additive
completion metadata. Cross-run analysis is read-only and never creates a COC
or changes source run data.

Accepted measurement history is modeled by `domain/measurement_attempts.py`.
The application appends an immutable attempt only after a complete two-
wavelength reading is accepted with Write IL. The current `measurements`
projection remains latest-only for existing table, analysis, CSV, raw-copy,
and COC behavior. `ui/reading_history.py` presents the append-only history in
the Run information box, while support JSONL remains diagnostic evidence and
is not needed to reconstruct retests.

`infrastructure/unit_repository.py` provides the corresponding legacy-file
boundary for unit JSON records, unit-level replacement/spare data, and numbered
run-folder resolution. Database runs instead use assignment-scoped unit/switch
identity and routing repositories. Unit identity remains separate from switch
identity.
When `Load Run` follows an already loaded numbered run, the repository first
reuses that run's validated unit directory. This preserves nested or renamed
sample-unit folders while requiring the persisted main-board serial to match;
part number is used only when both sides have no serial, and switch serial is
never used as the unit identity.

`infrastructure/coc_exporter.py` provides the COC/report boundary for part
lookup, serial normalization, and XLSX generation. Template preservation and
graphics restoration remain infrastructure concerns rather than UI logic.

`domain/comparison.py` owns read-only measurement indexing and comparison-value
formatting. `domain/timing.py` owns switch-test session duration and metadata
rules; Live IL and Red Light tools do not instantiate that timer.
Database timing additionally uses `domain/run_sessions.py` for immutable
checkpoints and summaries, `application/run_session_timing.py` for a monotonic
clock and single-in-flight background checkpoint writes, and
`infrastructure/database/run_sessions.py` for SQL/memory repository contracts.
One interval is saved per acquisition start/continuation; normal session close
and run lifecycle closure are atomic. Frozen final payloads survive in-memory
retries; interrupted or historically incomplete timing is explicitly labeled.
Run information and reports consume loaded timing records without adding
repository calls during automatic UI publication. No hardware timing settings,
measurement acceptance rules, or COC eligibility are changed by this feature.

`domain/raw_export.py` owns pure formatting of accepted measurements for
clipboard transfer. It produces Excel-compatible tab-separated text and has no
Qt, filesystem, or hardware dependencies. Copy Raw Data asks for 0-4 decimal
places, defaults to two, and rounds only the clipboard text; cancelling leaves
the clipboard unchanged. The four-place maximum matches SQL's saved IL scale.

`domain/run_data.py` owns the loaded-run model and over-limit rules. CSV
formatting and compatibility parsing live in
`infrastructure/csv_run_loader.py`; the root `run_data.py` module remains a
compatibility facade for existing imports.

`domain/limit_profiles.py` owns model-specific quality criteria. OSX-100 and
OSX-150 profiles classify too-good, optimization-warning, and formal-failure
conditions using strict comparisons. `infrastructure/limit_profile_repository.py`
stores administrator-controlled profiles in the per-user INI file, while
`application/admin_session.py` keeps authorization in memory only and
`ui/admin_config.py` provides the editing dialog. A new run stores a criteria
snapshot so later review uses the rules that were active when the run began.
When a saved run is loaded, valid criteria snapshots are restored for both SM
and MM. Older runs without a snapshot infer the model from persisted metadata,
primarily the part number, and combine it with the run's wavelength mode. A
contradictory or unresolved MM profile produces unavailable limits rather than
silently inheriting the connected device or an OSX-150 default. Older runs
remain loadable through a legacy single-warning-limit profile where that is
safe.

`infrastructure/run_persistence.py` owns legacy run-folder naming, atomic
CSV/JSON recording, continuation renaming, and JSON loading. It is not the
automatic write path for new database-backed runs. The root
`run_persistence.py` module remains a compatibility facade for older callers.

`infrastructure/unit_persistence.py` owns legacy unit JSON records, numbered-run
paths, and compatibility persistence/migration of shared replacement history
and designated spares. The root `unit_persistence.py` module remains a
compatibility facade.

`infrastructure/coc_export.py` owns model/mode/capacity-aware template
validation, COC workbook creation, merged-cell/row cleanup, print-area
adjustment, and preservation of the template's drawing package. The
root `coc_export.py` module remains a compatibility facade, while
`infrastructure/coc_exporter.py` remains the application-facing adapter.

`hardware/factory.py` is the composition point for selecting concrete meter
and switch adapters. The current default remains the integrated Santec ILM and
OSX-150, while a future OPM-plus-laser setup can be introduced without
spreading vendor selection through the UI.

`application/hardware_connection.py` owns persistent application hardware.
It serializes every native adapter call on one long-lived executor thread and
provides managed capability proxies to existing workflow workers. A proxy
acquires an exclusive lease when its session connects and releases that lease
when the workflow closes; it never closes the manager-owned DLL or VISA
session. This allows normal runs, reference calculation, Live IL, Red Light,
and Power Diagnostics to reuse one connection without exposing native handles
across worker threads or allowing simultaneous control.

`application/idle_live.py` owns the non-recording idle preview scheduler and
immutable reading context; `ui/idle_live_workflow.py` renders it in Current
readings. The default-on, session-only `Live preview` checkbox permits one
complete pair at a time on the hardware manager's executor, using the selected
SM/MM configuration and active timing/averaging profile. Without an authorized
matching session reference it displays power in dBm; with one it displays IL
in dB. Historical run references never authorize the preview.

Foreground meter tools, reference calculation, Start Run, connection changes,
and local-mode requests suspend preview and resume their action only after the
pending pair has cleaned up and released its lease. This handoff is asynchronous;
the preview owner does not disable Start Run or reference controls. Context
changes discard old replies. Clear Workspace retains the checkbox choice and
can resume preview on the connected ILM. Preview updates do not create pending
Write IL payloads, alter the table, or persist measurements. Acquisition errors
stop automatic retries; the operator must reconnect or explicitly retry.

The optional switch network-information capability is exposed through the
persistent manager as an asynchronous `Tools > Get IP...` operation. It acquires
a short-lived lease against the existing switch session, performs
`:SYSTem:COMMunicate:LAN:ADDRess?` on the hardware executor, validates the
address at the adapter boundary, and releases the lease without changing
routing or persistence. The UI only presents the result and owns clipboard
interaction.

`application/part_number_lookup.py` owns background execution for the optional
network-backed part-number lookup. The main window projects the serial from a
newly connected supported switch into the setup form only when no run is
loaded or active, then applies a lookup result only if its request, serial,
and detected model are still current. Automatic lookup, manual lookup, the
folder-opening action, and the COC missing-part fallback share model-specific
directory resolution through `infrastructure/coc_exporter.py`. Loaded runs
and COCs use saved identity rather than an unrelated connected switch; unknown
models require an unambiguous search of both model directories. The lookup
only enumerates directory names and never opens or modifies product-log files.
Lookup failure remains separate from hardware readiness and never writes run
data. See DATA_ARCHITECTURE for the lookup roots and failure rules.

`ui/unit_folder_lookup.py` presents Tools > Lookup Unit Folder. Its dedicated
`UnitFolderLookupController` uses the existing background lookup lifecycle,
including closed-dialog and stale-request suppression. It shares read-only
directory resolution with part-number lookup and opens only the selected unit
directory in File Explorer. Its connected-unit prefill and manual searches
do not modify setup fields, saved run data, or product-log files.

`ui/unit_notes.py` presents unit notes stored in SQL `UNITS.notes`. It opens
from the Run information `Unit Notes...` button for the loaded database run's
unit, or from Tools > Unit Notes..., which finds an existing unit by
main-board serial and never creates one. Saved notes are read-only; `Add Note`
appends an entry headed with local time and the required `Added by` name
(prefilled from the current session user). Only an active administrator session may rewrite
the existing text. `application/unit_notes_workflow.py` passes the text the
dialog loaded with every save; if another station changed it, the dialog
reloads the latest notes and keeps the operator's draft. Note text is never
written to support logs. Starting a run does not change unit or switch notes.

`domain/hardware_connection.py` defines capability, readiness, snapshot, and
ownership errors without importing Qt or vendor drivers. Normal-run readiness
requires available measurement hardware (plus a separate laser when configured)
and an available optical switch. Data viewing and analysis do not depend on
hardware readiness.

`domain/models.py` defines transient vendor-neutral `DeviceInfo`,
`DeviceCategory`, and `ConnectionState` values. Hardware adapters report those
identities through the optional `DeviceIdentifiable` capability, the run
controller relays lifecycle updates, and `ui/hardware_status.py` renders them
in the compact Connected hardware panel in the main window header, keeping the
hardware-controls layout focused on operator actions.
The optional `RemoteControllable` capability separates an ILM's connected
state from its remote-control readiness. The OP815 connects in remote mode by
default, while the `ILM Remote Mode` checkbox can temporarily return control to
the front panel without closing the managed session. Local or unknown remote
state blocks automated measurement commands but does not invalidate the active
session reference; only the existing confirmed-disconnect rules do that.
Switch recognition uses adapter-owned capability profiles: only a model with a
verified command profile is accepted, while unknown and recognized-but-
unsupported models fail explicitly.

`HardwareRunController.is_active` is the authoritative lifecycle check for a
normal hardware run. The main window uses it for command routing, tool guards,
and shutdown; legacy thread/worker references remain only as compatibility
fallbacks during the migration.

## Target layers

```text
UI widgets and dialogs
        ↓
Application controllers and workflow state
        ↓
Domain models and measurement/analysis services
        ↓
Hardware and persistence interfaces
        ↓
Vendor adapters, files, and external instruments
```

### UI layer

Responsible for displaying state, collecting operator input, and sending user
commands to controllers. UI code should not calculate insertion loss, write
CSV files, or call vendor drivers directly.

The main window remains in `ilm_app.py` as the application entry point. The
standalone Live IL and Red Light dialogs live in `ui/`; their root-level module
names remain compatibility facades for existing callers.

The main workspace uses two resizable columns. Hardware Test Setup and the
readings table share the left column; Hardware Test Setup can be collapsed
without clearing its fields. Current Readings is at the top of the right
column, followed by a horizontal row containing Hardware Controls and the
session Reference panel, then the vertically scrollable
analysis/replacement/run-information area. This is a presentation-only
arrangement; the existing widgets and workflow callbacks remain the source of
behavior.

`ui/reading_table.py` owns in-place publication of readings-table cells and
same-run view state. Repeated provisional samples refresh only the already
rendered pending row; they do not rebuild accepted rows, reclassify all channels,
or resize columns. Channel transitions may change filtered membership and use a
full refresh, as do saves, loads, filter/comparison changes and other accepted-
data updates. Full refreshes reuse existing cells, preserve visible selection by
logical channel and scroll position for the same run, and resize columns only
when displayed text or structure changes. Pending values remain placeholders;
temporary measurements are shown in Current Readings and become accepted table
values only through the existing save workflow. Clear Workspace resets the
presenter's run/row bindings. This layer performs no hardware or database I/O.

`File > Clear Workspace...` is an in-memory unload boundary. It resets the
loaded run context, setup form, pending reading state, table, comparison,
analysis, and run-specific controls to their startup presentation without
deleting persisted data. It deliberately retains hardware-manager connections,
database-health state, wavelength mode, settings, the current user/station,
and the session-scoped reference bank. The action is unavailable while acquisition, reference
calculation, or measurement persistence is active.

Connect Hardware and its individual Connect actions now verify actual hardware
instead of accepting a cached device object. A confirmed switch model/main-board
serial change, including a mismatch with loaded run identity, automatically uses
the same workspace unload without a confirmation prompt, then autofills the new
main-board serial and starts its model-specific, read-only part-number lookup.
The operator-entered physical switch serial is cleared, never inferred from the
main-board identity. Same-unit verification retains loaded run data; failed
discovery retains history but leaves the connection unavailable. No database
run, assignment, measurement or replacement record is created or rewritten by
this operation. Changing only an internal switch under the same main board is
not detectable from this identity check.

User/station, settings, wavelength mode, unaffected device sessions and valid
meter references survive a switch-only swap. Confirmed meter/source replacement
or connection loss invalidates references. Verification is blocked during active
work or pending saves; Start Run and run loading are blocked while it is in
flight. Connection-bound band/firmware observations and deferred starts are
invalidated on a fresh switch verification, and old part-number results cannot
repopulate a changed workspace. A matching in-flight part lookup is retained for
the same unit. Database run loads remain synchronous; no asynchronous database
load cache is introduced here.

The Power Measurement Diagnostics dialog places its in-memory variation
analysis beside the history table in a resizable splitter. The panel is
presentation-only and can be hidden without clearing readings or analysis
results; collection, statistics, and export behavior remain in their existing
application/domain/infrastructure boundaries.

The panel also provides a presentation-only `Copy Analysis` action for the
currently displayed formatted summary. It does not create a file or alter
diagnostic history.

### Application layer

Responsible for workflows such as a hardware run, live IL reading, red light
testing, repeatability testing, and comparison runs. It owns state transitions,
worker lifecycle, cancellation, and user-facing error events.

### Domain layer

Responsible for instrument-independent concepts and rules: measurements,
references, insertion-loss calculation, limit analysis, replacements, spares,
run identity, and unit identity.

### Infrastructure layer

Responsible for concrete hardware drivers, VISA/DLL communication, SQL Server
repositories and migrations, legacy CSV/JSON compatibility, XLSX export,
configuration paths, and packaging. Storage details remain behind repository
interfaces so domain reporting does not execute SQL or parse file layouts.

## Important workflow rules

- Only accepted or written measurements belong in the saved run data.
- A read that is not written may update the screen but must not alter persisted
  run results.
- Live IL reading and red light testing are independent tools and must not add
  switch-test timing or run measurements.
- A database run belongs to one immutable unit/switch assignment. Legacy file
  runs retain their historical unit and run-specific switch metadata.
- Database replacements and designated spares are assignment-scoped. A new
  main-board/switch pairing starts with a fresh identity map and no replacement
  history, spare events, extra-port readings, analyses, or COC eligibility from
  the prior assignment. Historical records remain available under the closed
  assignment.
- Database-backed replacement analysis is saved as an append-only snapshot with
  normalized recommendation rows, criteria, operator, assignment-wide source
  provenance, and a deterministic source-state fingerprint. New measurements,
  replacements, spare events, run dispositions, or criteria mark an older
  analysis stale.
  Manually recorded replacements remain authoritative, and may reference the
  recommendation that informed them for usage reporting.
- Replacement analysis, run status, and database COC preparation share the
  same assignment boundary, latest-whole-pair rule, and effective recorded
  physical mapping. No analysis action commands or queries switch routing.
- Normal replacement and spare records require assignment-scoped evidence from
  a committed extra-candidate measurement. Correction/reversal mode remains an
  explicit audited exception because it may return to a previously used
  front-panel port.
- A replacement is verified only by a compatible accepted post-replacement
  measurement on the recorded new physical port. The UI can start an ordinary
  selected-channel run for replacements still awaiting that evidence.
- Manage Port Replacements keeps one authoritative pending record per logical
  channel. Save planning reloads the assignment map, compares each request
  with the expected current port captured when it was queued, validates the
  complete batch before persistence, and retains the queue when validation or
  the atomic save fails.
- Replacement save diagnostics record bounded logical/current/replacement port
  summaries and identify stale, duplicate, or no-op requests without logging
  free-form replacement notes.
- Admin Mode may permanently mark an inactive database run `excluded`
  (displayed as Voided). Its rows and analysis history remain visible, but it
  cannot contribute to later effective calculations.
- Existing run formats should remain readable when storage changes.

## Managed Windows deployment

`tools/updater/` owns the standalone PowerShell/Windows Forms installer and
updater, outside the Qt application. Its UI runs checking/copying/extraction in
an independent PowerShell runspace, publishes progress, and waits for completion
before closing. It never connects to hardware or SQL Server. The managed per-user
root is `%LOCALAPPDATA%\Programs\LightWorkbench`, with Application, Previous and
an independently installed Updater. Settings/logs at the existing application
locations remain outside deployment ownership. Source/release metadata describes
package compatibility, not tested database availability or operator acceptance.

`build_windows.ps1` copies bootstrap tooling and writes an exact file inventory
with a unique build identity through `tools/release_metadata.py`. Verification
rejects changed payloads. `package_release.ps1` emits the application ZIP, matching
release sidecar and portable installer ZIP; `package_updater.ps1` can produce
the bootstrap alone. The updater validates a local copy before replacing the
whole Application folder, journals the folder switch and snapshots the two
managed shortcuts for recovery. One previous application is retained. No database
migrations or prerequisite installers run automatically. See TESTING_AND_RELEASE
and README_INSTALL for publishing and qualification, including engine upgrades.

## Refactoring strategy

Use an incremental migration. Move one responsibility behind a stable
interface, add regression tests, and then update callers. Avoid a complete
rewrite because the current behavior has been tested in the field and includes
many important operator workflows.

## Measurement validation boundary

The domain measurement module owns two hardware-independent recording rules:
calculated reference power below -40.0 dBm is a dark-reference failure, and
insertion loss is invalid when either wavelength is negative after rounding to
four decimal places. The application presents these results and gates controls;
the worker repeats the write guard so a disabled button or keybind bypass cannot
commit invalid data. Invalid readings remain temporary and are never sent to
run persistence. Live Write Mode keeps sampling without repeated modal dialogs.

### Run purpose and production analysis

New runs explicitly record one of four purposes: `production`, `engineering`,
`training`, or `calibration`. Production is the default. Purpose is part of the
run record rather than a hardware identity field, so it does not create a new
unit/switch assignment or alter channel measurements. Purpose does not automatically void
a run; production-only reports still filter by purpose, while purpose-neutral
COC and replacement analysis use technical compatibility and explicit run
disposition. A completed run becomes included; stopped or failed runs remain
pending. The selector is disabled for
active and loaded historical runs, and continuation/retest operations retain the
original purpose.
