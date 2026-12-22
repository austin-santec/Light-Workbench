# Data Architecture

Always-on engineering support JSONL is intentionally separate from production
run persistence. It may contain temporary readings, hardware commands, and
workflow context, but it does not modify SQL run records, legacy files, or COC
outputs and is not an authoritative result or immutable audit record. See
`SUPPORT_LOGGING.md` for
the event schema, redaction, retention, and bundle policy.

## Unit and run ownership

A unit represents the device being built and may contain multiple tests. A run
represents one switch test of that unit.

### Unit-level data

- Main board serial
- Part number
- Main-board identity and product metadata
- Historical assignments that connect a specific switch installation to the unit
- Replacement and spare history scoped to each assignment
- Other information that should remain consistent for the main board

### Run-level data

Physical-switch CLI firmware belongs to `SWITCHES.cli_firmware_json`, independent
of main-board assignments. Each new run also retains an immutable observed
firmware snapshot in its existing hardware JSON. The observation can be reused
within the same verified connection/confirmed physical-serial context, with its
original queried_at_utc; a new run does not invent a new firmware-query time.
Reconnect, explicit verification/refresh or a changed confirmed switch identity
requires new collection. Failed collection preserves
the switch's last known observation but records firmware unavailable for that
run, never stale data presented as a fresh read. Historical views use the run
snapshot rather than the current switch value. See DATABASE_ARCHITECTURE.

- Run number
- Switch serial
- Operating band
- Tested-by initials
- Station number and run purpose
- Wavelength mode and immutable hardware/limit snapshots
- Start, stop, and accumulated switch-test timing
- Accepted channel measurements
- Run-specific metadata

Operating band is fixed when a run is created and retained on continuation and
retest. OSX-150 band provenance is stored within the existing run hardware JSON;
see DATABASE_ARCHITECTURE. Readback, operator-confirmed boot state and manual
selection are distinct evidence sources, not interchangeable verification.
Replacement analysis and effective measurement/verification projections exclude
opposite-band runs and extra candidates; mapping history remains shared within
the assignment. COC/composite qualification also requires matching bands.
Changing the device band never relabels stored attempts. See HARDWARE_ARCHITECTURE
for mismatch, restart, manual fallback and provisional-reading discard behavior.

**Multi-switch units (Stage 2d).** Switch identity and band are checked per
channel instead (`domain/multi_switch_run.py`, `MultiSwitchEligibility`). The
reference is the context run's `IL_RUN_SWITCHES` (for COC: the newest run on
the active main selector, dropping channels whose serving switch was replaced
since). A run's measurement on a channel counts only if the run shares the main
selector assignment and the switch serving that channel had the same
assignment and band. A placeholder-era run (no switch snapshots) counts only on
channels an attestation covers, for the assignment now serving them, in that
run's band, while the main selector installed at the attestation is still
installed. Board-only replacements change neither. Mixed bands never block:
COC sources marked `per_channel_hardware` skip the run-level assignment,
"Switch serial" and "Operating band" checks, and their measurements are
already limited to eligible channels. Extra candidates are not yet used by
analysis or COC on these units (replacements and spares are Stage 3b).

Multi-switch extra readings (Stage 3a) are `extra_candidate` rows naming their
run switch with `physical_port = local_port`. `DatabaseRunSnapshot` keeps them
in `switch_extras` (current attempt per switch and local port) and out of
`measurements`/`measurement_attempts`, because local port 37 of b2 is not
customer channel 37. The run table, CSV/JSON projections and COC do not show
them; the main window's "Switch Extras..." dialog lists them per switch.

Multi-switch replacements and spares (Stage 3b; user decisions 2026-12-21):
**D17** a failing customer channel can only move to an extra port of the
same internal switch; **D18** one designated spare per switch; **D19** they
are stored on that switch's assignment in local ports (customer channel ->
local port). `build_switch_replacement_projections` runs the existing
effective projection once per installed channel-serving switch, in that
switch's local space (`build_switch_projection`): customer readings become
local channels, candidates are only that switch's extras, and the result's
channels are offset back to customer channels in the "Switch replacements"
dialog (Analyze Replacements on a multi-switch run). The operator remaps
outside Light Workbench (D16) and ticks what was done; each switch is saved
as one atomic routing change. Eligibility then treats readings taken through
a channel's previous local port as predating the replacement
(`MultiSwitchEligibility.local_routes`), so the unit-level projection and COC
need a retest of that channel; new readings store the replacement local
port. The unit-level (customer channel) projection still shows no
replacement verifications for these units; the per-switch dialog does.

For automatic current-band readback, each new/continued/retested acquisition
refreshes band evidence. During acquisition, the band is checked once before
each accepted-measurement save attempt, including retries of the same UUID.
Provisional live readings do not trigger band queries. A mismatch or unavailable
readback blocks persistence; previously accepted rows remain intact. This is
save-time verification and does not establish the band's state during an earlier
provisional reading or detect intervening changes that have already reversed.

Reference values are measurement-session inputs and should not be treated as
permanent unit data. Replacement analysis is derived from assignment-scoped
source data, but each database calculation is persisted as an immutable
snapshot with normalized recommendations. A saved analysis is historical
evidence, not routing authority; source changes make it stale and require a new
calculation.

## Database test time and interruptions

Database runs record individual active intervals in `IL_RUN_SESSIONS` rather
than deriving testing effort from the original run start and latest end.
Stopping closes an interval; continuing/retesting opens another under the same
run. Cable movement, review, and waits while active count; explicit stopped
gaps, pre-run references, standalone tools, and between-run repairs do not.
Monotonic elapsed milliseconds are authoritative for active effort, while UTC
timestamps establish chronology. Existing file-backed timing remains unchanged.

Checkpoints run in the background about every 30 seconds and after accepted
writes, without changing the atomic measurement handshake. Normal final timing
and run status save together. Failed final saves retain their frozen payload
for Retry Timing Save, not a growing duration or a local fallback file.
Crashes recover only through the last durable checkpoint and are labeled
estimated; legacy/partially tracked runs are unavailable/partial, not invented
full histories. Loading/reporting never closes an interrupted session as a side
effect; recovery occurs on an explicit later start/continuation.

Run information provides timing totals and View Test Sessions. Reports expose
active, elapsed, stopped, session count, and quality; assignment rows separate
filtered summed effort from the union of covered intervals. Parallel intervals
must not be naively summed as chronological test time. See DATABASE_ARCHITECTURE
for fields, migration 0007, quality rules, and recovery constraints.

## Canonical data model

New code should work with typed domain models first and serialize them second.
The storage format should not determine how business logic represents data.

The current CSV and JSON formats remain supported for legacy compatibility.
Opening them does not upload their contents or make them writable database
runs. If a future file schema changes, include a
`schema_version` and provide a migration path.
Run JSON currently uses schema version 6; unit JSON uses schema version 3.
Migration helpers reject newer versions instead of silently dropping fields.

Schema version 6 stores wavelength-aware measurements without assigning SM
names to MM values. Each reading and accepted attempt records the operator-
selected mode, ordered OPM wavelengths, nominal source wavelengths and source
IDs, classification metadata, and a wavelength-keyed loss map. New records do
not claim that SM/MM was detected from hardware; historical compatibility
classifications remain readable.
Legacy `loss_1310_db` and `loss_1550_db` fields remain available only for SM
records. CSV measurement and reference headers are generated from the run's
actual OPM wavelength pair. Files without wavelength metadata or generic maps
continue to load as native SM 1310/1550 runs.

## Read-only product-log lookup

The optional part-number lookup reads `SN<main-board serial>_<part number>`
directory names under `U:\Product Log\Units-COCs-Param Files`:

- OSX-100 (SM or MM): `OSX-100` subdirectory.
- OSX-150: `OSX-150` subdirectory.

`config/app_config.py` owns the shared parent default;
`infrastructure/coc_export.py` resolves roots and performs read-only directory
enumeration through the application-facing `FileCocExporter`. An explicit
single-root argument remains available for legacy callers and local tests.
Lookup never creates directories, opens files, writes, copies, renames, or
deletes anything in the product log. It does not export COCs or change SQL data.

Automatic lookup uses detected model/serial identity. Manual lookup uses saved
identity for a loaded run, otherwise the connected model for the matching
serial or a valid entered part number. Conflicting identities require review,
not a guessed model. COC fallback uses the selected context run's model. No
path uses the unrelated fake-hardware OSX-150 fallback to decide lookup scope.

When the model is unknown, search both model subdirectories and require one
unambiguous match. An unavailable directory means an incomplete lookup, even
if the other contains a match; do not interpret it as no match. Known-model
searches never fall back across families. Duplicate serial matches and
part-number/folder/model disagreements are rejected. Manual part-number entry
remains available after failure. Open Lookup Folder opens the selected model
directory, or their shared parent when the model is unknown; this launches
File Explorer only and performs no application write to the share.

Tools > Lookup Unit Folder opens a separate, asynchronous directory lookup.
Its serial is prefilled only from currently connected hardware; a loaded run
does not supply a disconnected default. The matching connected serial uses
its detected model, while other serials search both OSX-100 and OSX-150.
The shared `find_unit_folders` resolver returns actual validated directory
paths. Unlike part-number lookup, the folder dialog lets the user explicitly
choose between multiple matches. It opens the unit directory itself in File
Explorer so the Genesis subfolder is visible. Cancellation and stale background
results do not launch Explorer. No product-log file contents are read or edited.

## Format responsibilities

- SQL Server: canonical structured application data for new recorded hardware runs on
  the database branch. Runtime connections use Windows Authentication by default;
  explicit SQL-password authentication is supported for approved workgroup
  deployments.
- JSON/CSV: legacy viewing, explicit exports, and compatibility with existing
  tools; they are not an automatic authoritative write path on this branch.
- Clipboard raw-data copy: transient tab-separated text from accepted readings;
  it is not persisted and excludes metadata and pending readings.
- Diagnostic history export: an explicit operator-selected CSV or JSON export
  of temporary Power Measurement Diagnostics samples; it is separate from run
  persistence and never changes the active run. The export can optionally
  include the diagnostic session's in-memory hardware trace. CSV uses a
  companion `<history-stem>-hardware-trace.csv`; JSON adds a `hardware_trace`
  object. Trace events are investigative data only and are not part of run
  persistence. Automatically suggested diagnostic filenames use local time in
  the form `diagnostic-history-YYYYMMDD-HHMMSS` with deterministic `-01`,
  `-02`, and later suffixes when a same-second export already exists.
- XLSX: COC/report output only; it is not the primary application database.
- Replacement analysis: calculated presentation data.
- Manually recorded replacements and spares: persistent assignment data. For
  database runs, the logical channel, current effective port, assignment,
  related run, identity context, and UTC timestamp are derived automatically.
  The operator supplies or confirms the proposed port, reason, operator,
  optional details, and that the physical reroute was completed externally.
  Replacement history is append-only, so `logical 14: 14 -> 41 -> 43` remains
  available for audit while COC and normal UI consumers receive the effective
  `14 -> 43` projection. Corrections/reversals append another SQL row. Legacy
  void events remain readable only for file-backed compatibility.

Accepted reading history is stored separately from the latest-reading
projection. SQL Server stores every accepted attempt in `IL_MEASUREMENTS` and
exposes the current projection through `vw_CurrentILMeasurements`. Legacy run
JSON schema version 6 contains `measurement_attempts`, an
append-only record for every accepted two-wavelength Write IL result. Each
record has a stable attempt ID, run ID, logical channel, physical port, attempt
number, both losses, UTC acceptance time, operator, write context, reference
snapshot, and the prior attempt ID when it supersedes a reading. The existing
`measurements` collection remains the latest/effective value per channel and
continues to drive the table, analysis, raw export, and COC workflows.

The desktop session user supplies the author of new accepted attempts and
saved analyses, including retests on runs started by someone else. Original
run tester/station remain unchanged. The current user/station is displayed in
the header separately from the loaded run's identity; it survives workspace
clearing and history loads. See PROGRAM_DESIGN for startup and mismatch prompts.

`View Reading History...` in the Run information box is a read-only viewer for
current and superseded attempts. It does not require connected hardware.
Temporary live readings, rejected readings, failed readings, and diagnostic
readings are not accepted attempts. Legacy runs without this collection are
loaded by synthesizing one `legacy_import` attempt per existing effective row;
the legacy file is not rewritten until a later save changes the run.

For database-backed hardware runs, a displayed reading has an immutable
provisional payload before it is written. The payload keeps the two loss
values together with the operation ID, measurement UUID, logical channel,
physical port, and database run ID. Write IL first asks the worker to accept
that exact payload. A newer live acquisition does not invalidate a sample
already presented for the current routed channel. The worker rejects unknown,
cross-run, or cross-channel payloads without writing them, pauses live
remeasurement for an accepted payload, and then asks the UI to persist it. The
worker advances only after the database commit returns an acknowledgement
containing the same identity plus the allocated attempt number. Commit
failures leave the same payload and measurement UUID retryable; retrying does
not create a second attempt or send another advance command. This two-phase
handshake prevents a fast live-update cycle or repeated button clicks from
saving one reading while advancing a different one. The UI also
refreshes persisted coverage before setting a run to `complete`; missing
planned channels leave the run open and are reported for retest.

For legacy file review, numbered-run navigation keeps the loaded unit directory
as its preferred repository context, even when that directory is nested under a descriptive
folder or has been renamed. Before using it, the application validates the
persisted unit identity against the setup fields: matching main-board serials
are authoritative, part number is a fallback only when both serials are
missing, and switch serial is intentionally ignored because switches can be
replaced. If the context is absent or does not validate, navigation falls back
to the canonical `Documents/ILM-Reads/Unit-*` location and reports the exact
folder searched when a requested run is unavailable.

## Run completion and result assessment

The desktop UI displays two derived statuses beside the `Compare with:` control
above the readings table. `completion_status` describes whether the run
collected the channels in its own saved plan; it does not mean that the data
passes production limits. The supported completion values are
`not_started`, `in_progress`, `complete`, `incomplete`, `interrupted`, and
`unknown`. A two-channel retest can therefore be `complete` at 2/2 even when
it is not a complete standalone production dataset.

The separate result status describes the accepted readings: `pass`,
`pass_optimization_available`, `pass_review_recommended`,
`fail_recoverable`, `fail_unrecoverable`, `composite_pass_available`,
`supplemental_run`, `not_evaluated`, or `review_required`. A composite or
supplemental value remains available for compatibility with older persisted
data, but a current valid passing multi-run projection is displayed as
`composite_pass_available`, including when the loaded run is partial. The
status detail identifies the loaded run's supplemental role and contributing
run numbers. The green composite status also indicates that COC creation is
available, but it does not create a COC automatically. A composite status is
shown only when the existing validated COC preparation rules find a compatible
persisted run and a passing combination. This assessment uses the same
latest-measurement projection as COC preparation. It
never creates a COC, changes a measurement, or changes switch mapping data. It
is recalculated when readings, replacements, criteria, or compatible runs
change. A newer failing retest therefore supersedes an older passing reading
in the displayed result.

Legacy run JSON files use a `run_status` object containing the completion
state, reason, planned/completed counts, and terminal UTC timestamp. Database
runs persist the lifecycle vocabulary `in_progress`, `complete`, `stopped`, or
`failed` in `IL_RUNS.completion_status`; the UI derives its richer display
states from that lifecycle plus the saved channel plan and accepted coverage.
Older files remain loadable; when their original channel plan cannot be
reconstructed, completion is reported as `unknown` rather than inferred from
the current table filter.

## Validated COC view

A COC can use any number of compatible persisted runs. This creates a
temporary report view, not another run. For each logical channel, the newest
complete saved wavelength pair wins and is then validated; individual wavelengths
are never mixed and a newer failing pair never falls back to an older pass.
Database recency is written UTC time, attempt number, then measurement ID.
Legacy file records without timestamps use deterministic run/attempt order.
Changed physical ports must agree with the unit's completed replacement
records. Source measurements, references, replacement records, and hardware
state remain unchanged.

Database Write COC reads fresh SQL history across all runs for the unit, even
when an older run is displayed. `application/coc_database.py` selects the latest
eligible run in the current active assignment as the metadata context; it does
not choose the run with the best coverage. Other assignments are reported as
incompatible, not combined. The displayed table and its historical context do
not change. Source data is refreshed on confirmation and again after output
selection; changed fingerprints require another review instead of exporting
the previous snapshot. No cached-data fallback is permitted on a read failure.
Different historical warning/failure limits or profile revisions do not exclude
raw readings. Select the newest measurements first, then evaluate every selected
channel with the report context's one saved criteria snapshot (the latest
eligible context for database exports). Older passing readings cannot replace
newer failures, even when their original criteria differ. Source-run criteria
and measurements are not rewritten.

The numeric channel field (at least three digits) in the report's context
run's supported OSX-100 or OSX-150 part number defines the confirmed front-panel
count and required logical channels `1..N`. The operator does not enter this
value manually.
Every required channel must be present and valid, and each loss rounded to the
established four-decimal display precision must be below the report context's
saved fail limit. Defaults are 0.8000 dB for OSX-100 and 2.5000 dB for OSX-150.
The preview identifies the applied boundary and context run. The generated
workbook prints that same limit on every page and records the criteria/run in
its provenance, rather than retaining a conflicting source-template limit.
Readings above the
front-panel count may support replacement analysis but are excluded from the
workbook.

An active administrator can enable `Override COC failure limit (admin)` in
Prepare COC and enter a finite positive dB value for that export. The option
starts unchecked, initially displays the context's saved limit, and resets on
the next dialog. It applies uniformly to the requested report wavelengths;
the preview, failure messages and all printed limit headers use that value.
Saved run criteria, acquisition/status limits and measurements remain unchanged.
Authorization is checked during preparation and again immediately before export.
The audit records original/export limits, session operator and UTC time, plus
both source and effective criteria. Missing/invalid readings, assignment/band/
mapping checks, replacement retests and newest-failure precedence still apply.
Custom-limit exports omit replacement-optimization advice; that separate
analysis retains its saved criteria and does not constrain the export limit.

The export metadata records the COC output path, front-panel count, all
compatible runs considered, contributing runs, excluded-run reasons, and each
effective logical-channel/physical-port source. This provenance does not
change any source run's accepted measurement list. Full JSON provenance is in
the hidden `COC Provenance` worksheet: checked UTC time, report wavelengths,
criteria/context, contributing run IDs/numbers, and per-channel measurement/
attempt IDs. The document description contains a short pointer, not the large
JSON payload; large description properties caused Excel recovery/truncation.
Concatenate column B from row 4 in part order and parse JSON format version 1;
`provenance` contains the export record and `template_description` preserves
the original description. ASCII JSON chunks of at most 30,000 characters stay
below Excel's cell limit; the audit sheet is hidden and excluded from printing.
This is an export snapshot, not a new database run or an added schema table.

For database runs, compatibility is additionally scoped to one immutable
unit/switch assignment. Voided (`analysis_status = excluded`) and superseded
runs cannot contribute. Replacement analysis, status assessment, and COC
preparation use the same newest whole-pair/current-map selection rules, so an
older passing attempt cannot override a newer accepted failure. A replacement
is considered verified only by a later accepted reading for the same logical
channel on its recorded replacement physical port.

Run voiding is non-destructive. `void_info_json` records UTC time, operator,
and reason while all measurements, retests, replacements, and saved analyses
remain queryable. The application offers no unvoid action.
Both wavelengths remains the default report scope. OSX-150 SM additionally
supports 1310-only and 1550-only using the supplied single-wavelength templates.
The newest complete saved pair is still selected first; only the requested
wavelengths are checked and printed. Pair acquisition, main-table status,
model/mode compatibility, mapping checks, and required replacement retests remain
unchanged. OSX-100 and MM workflows do not gain unapproved single-wavelength
templates. Single reports do not display dual-wavelength optimization advice.

Both-wavelength reports use the matching 45/48 base template; single reports
use their 45-channel base template. Every output has up to 45 measurement rows
per page with repeated identity/table headers and logos. Continuation pages
copy row styles and merged return-loss specifications; unused rows are trimmed.
A 288-channel report has seven pages, ending with channels 271-288. Manual
page breaks and percentage scaling avoid Excel's fit-to-page override. The
bundled source templates are never edited. Output files use the local-time name format
`COC <OSX-100 or OSX-150> <Main Board serial>_YYMMDD-HHMMSS.xlsx`, with a
numeric collision suffix when multiple exports occur in the same second.
Single reports add `_1310only` or `_1550only` after the serial.

OSX-100 SM and MM runs can be merged into their matching COC workflows.
OSX-150 MM remains reviewable and analyzable as run data, but is blocked from
COC export because no approved OSX-150 MM template/profile exists.

## Reference authorization and audit model

Idle `Live preview` uses only the authorized matching session reference for
its displayed IL; otherwise it displays absolute power in dBm. Loaded-run
references and reference-widget values cannot authorize it. Preview pairs
never enter accepted-attempt history, pending Write IL payloads, run timing,
SQL persistence, replacement analysis, or COC projections. Loading/clearing
run data invalidates outstanding preview replies without changing saved data;
the next eligible preview remains separate from the historical results table.

Reference values are not authorized merely because numbers appear in the main
window. The Reference panel is beside Hardware Controls below Current
readings, while the application keeps a session-only reference bank with these
important states:
not referenced, calculating, valid calculated, valid manual admin, and
invalidated. A recorded hardware run requires a valid reference for the exact current
measurement context.

The session bank can hold separate SM (1310/1550) and MM (850/1300)
references for the connected meter/source configuration. Changing mode selects
the matching cached reference when one exists; it does not erase the other
mode's reference. Loading a run or CSV never imports its historical reference
into the active session and never invalidates the session bank. Historical
reference snapshots remain attached to their saved readings for auditability.

A confirmed ILM/power-meter disconnection clears the session reference bank and
requires a new reference after reconnection. Optical-switch-only changes do
not clear it. A transient command failure is not treated as a confirmed
disconnection. Reference recalculation is transactional: a failed replacement
calculation leaves the previous valid reference active, and partial
two-wavelength results are never applied.

`Calculate Reference` creates an immutable snapshot containing a unique ID,
both wavelength values, method, UTC timestamp, and connected meter/laser
identity. Admin Mode can create a `manual_admin` snapshot only through the
explicit `Apply Manual Reference` action. The normal reference fields are
read-only; diagnostic tools may use temporary values, and only an explicit
diagnostic Apply action can authorize a calculated diagnostic snapshot.

Every database measurement stores the bounded reference snapshot used for its
IL calculation in `reference_snapshot_json`. Legacy CSV uses a run-local
`Reference used` value such as `Ref 1` and
stores each complete immutable snapshot once in a reference catalog beside the
metadata. A run can therefore use `Ref 1`, `Ref 2`, and later references
without repeating the values, method, timestamp, or device identity on every
measurement row. The JSON contains both the labeled `reference_snapshots`
history and an explicit `reference_catalog`; superseded accepted attempts keep
their references available for audit. Loaded historical references are
displayed for audit context but never authorize new hardware acquisition or
replace the active session reference.

## Persistence rules

- New hardware runs are SQL Server-primary; do not create automatic local
  CSV/JSON run files or use support logs as an outbox.
- Save only accepted/written readings. A database reading is accepted only
  after its complete two-wavelength transaction commits.
- Legacy/explicit file output must be written atomically where possible and
  must not become a second authoritative copy of a database run.
- Do not create empty legacy run files for runs with no written measurements.
- Validate serials and path components before using them in filenames.
- Preserve older run layouts while loading them.
- Keep legacy per-row reference CSVs readable; explicit compatible file output
  uses a deduplicated run-level reference catalog.
- Avoid modifying the original COC template; create a copy for each export.
- Preserve template graphics and unrelated cell content during COC export.
- Keep clipboard exports read-only with respect to run and unit persistence.
- Copy Raw Data rounds the clipboard-only tab-separated values to the operator's
  selected 0-4 decimal places (two by default). Database IL values are stored
  at four decimal places; legacy in-memory floats do not reliably retain their
  original textual precision. Cancellation does not change clipboard contents.
- Database replacement records are assignment-scoped documentation. Legacy
  file-backed replacement records remain unit-level for compatibility. The
  replacement editor does not use `CLOSe?`, change switch mappings, or verify a
  manually performed hardware change. During measurement, `CLOSe?` confirms
  only the requested logical route; the assignment map supplies the physical
  port written with the reading.
- A new main-board/switch pairing is confirmed once during Start Run. The
  application assumes the required external module-map reset, creates a fresh
  identity map, automatically stops unfinished runs on affected assignments,
  and preserves all prior data under its original assignment. No mapping,
  replacement, spare, extra-port, analysis, or COC state crosses the pairing.
- Database replacement analyses are append-only snapshots tied to a context
  run and its assignment-scoped source state. The JSON snapshot records every
  accepted measurement considered across included runs, including superseded
  attempts and replaced-channel rows, plus run states, replacements, spare
  events, selected results, and a deterministic fingerprint. The scalar source
  measurement ID is the maximum considered ID for compatibility and referential
  integrity; it is not required to belong to the context run. Any source-state
  change marks the latest snapshot stale and requires a new calculation.
- Replacement-analysis snapshots include `analysis_rules_version` in their
  existing source JSON and fingerprint. Older/unversioned calculations remain
  historical and cannot supply current recommendation links; Analyze
  Replacements appends a new result without rewriting them. Nonnegative low IL
  is valid, including zero; too-good warnings remain advisory for front-panel
  measurements, extra candidates and post-replacement retests. Negative,
  nonfinite or missing values remain invalid and never fall back to an older
  favorable candidate.
- The analysis result's `unused_physical_ports` records measured classification
  and provenance for unused extras and displaced production ports, including
  physical numbers below the front-panel boundary. Before replacement recording,
  displacement is projected; after recording it follows the effective map.
  Original measurement roles and readings are retained. This inventory does not
  designate spares or turn logical-channel evidence into confirmed extra-candidate
  evidence; recommendations and spare designations retain those evidence checks.
- A database run load constructs one immutable UI read model containing the
  selected run, its current measurements, a lightweight unit run index, and
  assignment-scoped related-run snapshots. Related snapshots are built from
  one bulk measurement-history result. Comparison selectors and automatic
  composite, COC, and replacement-analysis publication reuse this read model;
  explicit loads fetch a new model rather than retaining a cross-load cache.
- A completed replacement may reference the recommendation that informed it
  through `source_recommendation_id`. This records recommendation usage without
  claiming that Light Workbench commanded or verified the physical reroute.
  Optional operator details use `CHANNEL_REPLACEMENTS.notes`; no local routing
  fallback is created if the database write fails.

## Rejected measurement evidence

Calculated reference readings below **-40.0 dBm** are rejected before a
recording reference snapshot is authorized; exactly -40.0 dBm is not rejected
by this rule. Negative insertion loss is evaluated after rounding to the
application's four-decimal display precision. Such samples remain temporary
screen/support evidence only: they do not replace an accepted channel or alter
SQL records, legacy files, COC output, comparison, or replacement-analysis
data. The active
reference is not automatically invalidated by one negative sample.

Support logs may retain the raw evidence and a coalesced negative-reading
episode, including its start, invalid-sample count, and cleared/ended outcome.

## Extra physical-port attempts

Extra-channel route attempts above the part-number-derived front-panel count
are not database measurement records. Route attempts, unverified routes,
temporary readings, retries, invalid/dark results, Stop Extra Testing, and the
CLI-only No More Physical Ports action remain local support evidence. The
program never updates authoritative switch capacity from one of these outcomes.

An extra candidate enters `IL_MEASUREMENTS` only after a complete valid
two-wavelength sample and explicit Write IL. It is stored with
`measurement_role = extra_candidate`, `logical_channel = NULL`, and the tested
positive `physical_port`. Normal and post-replacement readings use
`measurement_role = logical_channel`; after a replacement, the customer-facing
logical channel is retained while its new effective physical port is recorded.
The normal atomic commit, append-only attempt history, reference snapshot, and
operator identity rules are unchanged.
Extra rows are available to replacement analysis but are excluded from
front-panel completion and direct COC rows.

An explicitly selected `Extra channels only` run uses the same `IL_RUNS` and
`IL_MEASUREMENTS` persistence path. Its `measurement_hardware_json` records
`channel_mode: extra_channels_only`, the immutable front-panel boundary, and
the selected extra routing method. It may contain only channels above that
boundary; its completion status remains `in_progress`, `complete`, `stopped`,
or `failed`, while the read-model result is `supplemental_run`. This avoids a
fake missing-front-panel failure and keeps the readings available to later
replacement analysis without treating the extra-only run itself as a direct
COC source.

The optional phase has a transient/support state of `not_offered`, `declined`,
`in_progress`, `completed`, `stopped`, `failed`,
`end_of_installed_ports_reported`, or `safety_ceiling_reached`. A phase failure
does not delete or invalidate accepted front-panel data, and final required-run
quality remains based on front-panel channels.

`IL_RUNS.measurement_hardware_json` snapshots `extra_channel_routing.method`,
the immutable front-panel count, and the last reported SCPI-configured channel
count when known. SCPI count is diagnostic and never defines replacement
capacity. Confirmed extras, their count, and the highest confirmed physical
port are derived from committed measurements through `vw_ConfirmedExtraPorts`.
Old runs without this object remain readable and use the safe historical
default. The selected method is run provenance and is not replaced by a later
administrator-setting change. Engineering support events additionally retain
the method, requested/reported logical channel, documented or explicitly
requested physical candidate, route outcome, and failure reason. No dedicated
database column or schema migration is needed.

## Current SQL Server persistence

This branch uses SQL Server as the authoritative store for new run data.
Existing CSV/JSON runs are legacy, development, or test data; no historical
bulk-import milestone is planned. CSV and JSON remain explicit export,
diagnostic, or compatibility formats, but database-backed application queries
do not scan run folders.

`Tools > Database Reports...` uses read-only database repository services for
joined assignment/run history, measurements and retests, replacements, saved
analysis status, and per-tab CSV export. SQL remains inside the infrastructure
layer; UI code consumes typed report records.

The approved design intentionally does not add SQLite, a shared database file,
or a local synchronization outbox. SQL Server writes belong behind repository
interfaces. Database-backed Start Run requires a
successful database/schema preflight and an accepted Write IL operation is not
complete until its atomic two-wavelength transaction commits. Red Light Test
and Power Measurement Diagnostics may remain available without the run
database because they do not create run records.

The older `domain/reporting.py`, `infrastructure/run_query.py`, and
`infrastructure/run_reports.py` modules remain file-compatibility/reporting
utilities. They do not define the authoritative database-backed reporting
path. Repeatability and Power Diagnostics samples remain outside accepted run
measurements unless a future requirement explicitly changes that boundary.

The implemented schema is documented in `docs/DATABASE_ARCHITECTURE.md`; its
milestone history and remaining network rollout are in
`docs/DATABASE_ROADMAP.md`. It stores new units,
switches, assignments, runs, accepted attempts, replacement records, and spare
events. Support logs and raw power remain local. Database-backed replacement
analysis is stored as append-only snapshots with normalized recommendations;
file-backed legacy runs retain session-local analysis behavior.

## Controlled quality criteria

Production criteria are separate from hardware-driver configuration. The
current profiles are stored at `%LOCALAPPDATA%\\LightWorkbench\\config\\limit_profiles.ini`
and can be changed only through `Edit > Admin Mode...` followed by
`Edit > Admin Config...`. Admin authorization is session-only and the
password is never persisted or written to support logs.

The shipped defaults are:

| Model | Too-good warning | Optimization warning | Formal failure |
| --- | ---: | ---: | ---: |
| OSX-100 | below 0.2000 dB | not applicable | above 0.8000 dB |
| OSX-150 | below 0.5000 dB | above 2.2500 dB | above 2.5000 dB |

Equality at any boundary is not flagged. Too-good and optimization warnings
do not turn a table row red or prevent writing a reading; only formal failures
are red and are selected by the failure-selection control. Each new run stores
the resolved model, profile name/revision, and all threshold values in its JSON
criteria snapshot. Legacy run JSON remains readable through its original
warning limit. Loading a run restores that snapshot for both SM and MM; the
active connected switch is not used to reinterpret historical data. Legacy
runs without a snapshot infer a model from persisted metadata and the mode
from the run wavelengths. If a snapshot is contradictory or a safe model/mode
profile cannot be found, limits are unavailable and the run remains viewable
without an unsafe OSX-150 fallback. Legacy SM files may still use their
original single warning limit when no better identity is available.
