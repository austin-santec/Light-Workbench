# Engineering Support Logging

## Purpose and scope

Light Workbench includes always-on, local engineering support logs. Their
purpose is to help engineering reconstruct operator workflows, hardware
communication, two-wavelength measurements, insertion-loss calculations,
connection ownership, persistence, exports, and failures.

Support logging is best-effort instrumentation. It does not control hardware,
change measurement timing or calculations, commit readings, or replace the
authoritative SQL Server run record. The files are local and editable; they are
not a tamper-proof audit trail and do not replace authoritative database
history for accepted attempts, run voids, replacements, spares, or saved
replacement analyses.

## Location, naming, and lifecycle

The normal per-user directory is:

```text
%LOCALAPPDATA%\LightWorkbench\logs\
```

Files are newline-delimited JSON (JSONL):

```text
light-workbench-YYYY-MM-DD.jsonl
light-workbench-YYYY-MM-DD-part02.jsonl
light-workbench-YYYY-MM-DD-part03.jsonl
```

The date is the workstation's local calendar date. Multiple application
launches append to the same daily file. A new file is selected at midnight
while the program remains open. A part rolls at 25 MB. Inactive files older
than seven days are gzip-compressed and retained indefinitely. No managed log
is automatically deleted. When the combined managed-log size exceeds 500 MB,
the application displays a warning asking the operator to archive or delete
older files. Cleanup and compression only consider names matching the Light
Workbench support-log pattern; the active file is never compressed.

If the normal folder is unavailable, the writer tries the operating system's
temporary directory under `LightWorkbench\logs`. If neither folder can be
written, a bounded in-memory buffer retains recent events. The main window
shows a non-blocking degraded-status warning; testing continues normally.

## Event schema and correlation

Each line is one JSON object using `schema_version: 1`. Core fields are:

- `timestamp_utc`: ISO-8601 UTC time with millisecond precision.
- `local_date`: local date used for daily file selection.
- `level`, `category`, and `event`.
- `application_name`, `application_version`, and `app_instance_id`.
- Optional `workflow_id` and `operation_id`.

Each launch receives a new `app_instance_id`. Normal runs, reference
calculations, Live IL, Red Light Test, and Power Diagnostics receive workflow
identifiers. Hardware operations and complete measurements use operation or
measurement identifiers when available. Useful searches therefore include:

```powershell
Select-String -Path "$env:LOCALAPPDATA\LightWorkbench\logs\*.jsonl" `
  -Pattern '"workflow_id":"wf-'
```

Python and common JSONL tools can parse one line at a time without loading an
entire day into memory.

### COC attempt diagnostics

Every explicit **Write COC...** action receives a `coc_attempt_id`. All
application-level COC events for that action carry the ID as both the
`operation_id` and `coc_attempt_id`, so a support engineer can reconstruct one
attempt without relying on popup text or timestamps alone. The workflow ends
with exactly one `export.coc_attempt_completed` event containing:

- `outcome`: `success`, `blocked`, `canceled`, `failed`, or `partial_success`.
- `failure_stage`: the precondition, source discovery, preparation, validation,
  optimization confirmation, template selection, workbook export, or metadata
  persistence stage where the attempt ended.
- `reason_code` and bounded validation evidence such as missing channels,
  validation issue codes, failing channel/wavelength values, all considered
  and contributing run numbers, excluded-run reasons, front-panel count, and
  template capacity. Successful or partially successful attempts also include
  bounded per-channel provenance so support can see which run supplied each
  COC measurement and confirm that the newest valid measurement won.

Validation blocks and operator cancellations are separate from technical
failures. If the workbook is created but provenance metadata cannot be saved,
the attempt is recorded as `partial_success` and the operator is shown the
created file path. The support log never contains workbook contents, free-form
notes, passwords, or clipboard data.

## Categories and collected data

Current categories are `application`, `workflow`, `measurement`, `hardware`,
`connection`, `persistence`, `export`, `operator`, and `logging`.

Depending on the event, logs may contain:

- Application version, launch instance, workflow, and operation identifiers.
- Tested-by initials and unit, switch, or instrument serial numbers.
- Hardware manufacturer, model, firmware, resource address, connection state,
  discovery method, and lease owner.
- Sanitized OP815 DLL and switch SCPI events, status codes, bounded responses,
  source state, requested/verified wavelengths, and command timing.
- Classified switch VISA failures, including the VISA status name and code,
  failed operation/command, error category, and whether physical
  disconnection is confirmed, suspected, or unknown.
- Requested and reported logical channel, documented effective physical port,
  raw optical power, reference power, calculated insertion loss, and whether
  both wavelengths completed. When scheduled averaging is enabled, the trace
  also records each raw power sample, its requested/actual offset, sample
  count, average, minimum, maximum, and spread. A `CLOSe?` response is never
  logged as a physical mapping result.
- Whether a reading was temporary, repeated, accepted, written, overwritten,
  diagnostic-only, or failed.
- Measurement commit lifecycle events, including commit start/success/failure,
  provisional payload presentation, token-bound write acceptance, unknown or
  cross-target write rejection, persistence-waiting, acknowledgement
  mismatch/blocking, duplicate
  click suppression, and final completion-coverage reconciliation with missing
  channels when applicable.
- Run/unit/database save requests and results, transaction or legacy atomic-file
  outcomes, measurement counts, export results, and sanitized destinations.
- Database configuration lifecycle events, including whether the per-user
  `database.ini` was created or loaded, its sanitized path, endpoint metadata,
  and validation failures. Credentials and complete connection strings are
  never logged.
- Database run-load diagnostics, including the load source, a bounded
  operation-correlated stage-timing map, operation-scoped connection and
  transaction counts, related-run and measurement counts, the number of bulk
  projection-measurement queries, routing/history counts, and the stage at
  which a load failed.
- New hardware-pairing lifecycle events, including conflict detection,
  confirmation shown/canceled/accepted, affected assignment IDs, stopped-run
  counts, fresh identity-map creation, transaction completion, and rollback
  failure. These events contain bounded IDs, serials, counts, and outcomes;
  they do not contain credentials, complete channel-map JSON, or measurement
  records.
- Warning bypasses such as continuing without metadata or with both references
  at zero.
- Post-run replacement-analysis offers record whether the operator accepted or
  declined. Analysis events record whether the analysis was manual or launched
  from the post-run offer, its summary counts, each advisory recommendation,
  and each designated-spare recommendation. These events do not make the
  recommendation authoritative and do not replace the unit replacement audit.
- Replacement save planning records assignment/run context, bounded requested
  mappings, request/spare counts, and validation failures such as stale
  mappings, no-op replacements, duplicate logical channels, or duplicate
  candidate ports. Failed plans explicitly record that no routing changes were
  committed.

The OP815 trace uses independent subscribers. The global logger remains
subscribed while Power Diagnostics temporarily records the same events in
memory. Closing that tool removes only its own callback. The optical-switch
adapter emits equivalent discovery, identity, configuration, routing, and
cleanup events without changing its commands or timeouts.

## Redaction and excluded data

The event model uses an allowlist. The writer removes prohibited key names,
limits raw responses and detail text, and replaces the current user-profile
prefix in paths with `%USERPROFILE%`.

Support logs never intentionally include passwords, tokens, credentials,
environment-variable dumps, clipboard contents, free-form notes, screenshots,
native handles, arbitrary object representations, or complete run/COC files.
Raw hardware responses are length-limited. Logs may contain internal equipment
identifiers, operator initials, and measurement evidence because those values
are needed for engineering correlation.

### Database run-load timing

The events `database.run_load_started`, `database.run_load_completed`, and
`database.run_load_failed` use `operation_id` to correlate one database-backed
load. Completed and failed events include `load_source`, `elapsed_ms`,
`stage_timings_ms`, and operation-scoped counts. The source identifies whether
the load came from a unit/run-number lookup, a run ID, a comparison load, or a
refresh.

Run loads reuse one context-local physical connection and one rollback-only
read transaction across readiness and repository reads. Related-run histories
are fetched in one bulk operation for the effective replacement projection.
The counters represent physical connections/transactions, not repository
method calls; `projection_measurement_query_count` records the bulk-query
fan-out. No readiness cache, SQL index change, permanent connection, or worker
thread is introduced. `database.run_load_ui_completed` measures the
user-visible unit/run-number load through UI publication. The workflow timing
and UI timing are separate so database work can be distinguished from widget
population.

Infrastructure timing includes `connection_open` and `read_session_cleanup`.
The UI-completed event includes bounded publication stages such as
`context_state_publication`, `comparison_selector`, `status_composite`,
`analysis_calculation`, `table_analysis_refresh`, `analysis_controls`, and
`context_publication`. These values identify connection latency and unexpected
post-load UI work without logging credentials or measurement payloads.

### Database health monitoring

The top-row database indicator runs a quiet read-only preflight after startup,
approximately every 60 seconds, and when the operator clicks the indicator.
Startup and manual requests/outcomes are logged, as are transitions between
ready and unavailable. An unchanged successful periodic check is intentionally
not logged. Events may include the check source, prior/current health state,
elapsed time, schema versions, a sanitized error category, and whether an
overlapping request was coalesced. They never include credentials, complete
connection strings, or raw unbounded driver output.

`Database: Ready` means the most recent check or real operation succeeded. It
does not mean that Light Workbench retains a permanent SQL connection. A
background failure updates the indicator and log without displaying a modal
warning; a real operator-requested database operation retains its existing
authoritative validation and error dialog.

## Support Logs menu

`Help > Support Logs` provides:

- **Open Logs Folder**: opens the active log directory.
- **Export Support Bundle...**: exports an explicit local-date range.
- **Copy Logs Folder Path**: copies only the folder path.
- **Logging Status...**: shows health, active file/folder, application instance,
  schema, queue depth, dropped count, last error, current managed-log size,
  retention/size limits, and fallback state.

There is intentionally no operator control that disables logging.

## Support bundles

The export dialog defaults to today and the previous two days. Its ZIP contains
only matching managed support logs, `manifest.json`, `dependency-report.txt`,
`sanitized-configuration.json`, and `README.txt`. The manifest records the
selected dates, versions, file list, and SHA-256 hash of each included file.

Bundles do not automatically include run CSV/JSON, COC workbooks, diagnostic
history, or clipboard data. They are never uploaded and require no network
connection. Existing destinations receive a collision-safe numeric suffix.
The logger is flushed before export, and the result is logged only after the
ZIP closes successfully.
The flush barrier reports completion and failure to the caller. If it times
out or the active stream cannot be flushed, export shows a retry message and
does not create a bundle from pending log data. This barrier covers queued
events before the request; it does not freeze ongoing acquisition or guarantee
recovery of earlier events held only in the bounded memory fallback.

## Failure and shutdown behavior

Producers use a bounded background queue and do not wait for disk I/O. Queue
overflow increments a dropped-event counter; warning/error events displace an
older queued event where practical, and a later `logging.events_dropped` event
records the loss. Serialization, redaction, maintenance, subscriber, and writer
errors are isolated from production operations.

The logging worker retains an append handle for the selected active JSONL file
and still flushes after every event; no batching interval or delayed-flush window
is introduced. The existing path/size selection supplies the file identity;
rotation, a date/path/identity change or fallback closes the old handle before
opening the new destination. Inactive-file compression runs after the prior
active handle has been released. Write/open/flush failures retain the existing
fallback and bounded-memory behavior. Close failures remain diagnostic errors.

Flush requests and final close execute on the logging worker. A bounded service
shutdown does not close a stream from the GUI while a write is running. If the
queue is full and a stop marker cannot be added, the worker exits and closes
after the queued work drains. A blocked writer can outlive the shutdown wait;
the existing forced-termination/power-loss limits below still apply.

Each Logging Status request calculates managed-log size once and derives the
over-limit flag from that same total and writer threshold. The approximately
30-second size-warning interval is unchanged. Totals are not permanently cached;
operator deletion of inactive managed files is reflected by the next request.

Normal shutdown performs a bounded flush and records cleanup. Uncaught Python
exceptions are captured through preserving main- and worker-thread hooks.
Events still in memory cannot be guaranteed to survive power loss, forced
termination, native DLL abort, or operating-system process termination.

Validation events include dark-reference failures and negative insertion-loss
episodes. A dark-reference event records the affected wavelength, measured
power, strict -40.0 dBm threshold, and validation reason where available. A
negative episode records one start event, counts consecutive invalid live
samples in memory, and records one cleared/ended event; each explicit invalid
Write IL attempt is also recorded. This avoids flooding the daily log while
preserving enough raw evidence for engineering support. Logging failures never
change the validation or persistence decision.

## Relationship to other records

- **SQL Server run records**: authoritative accepted results for new
  database-backed runs of every purpose.
- **Legacy run CSV/JSON**: view-only compatibility records or explicit outputs;
  opening one does not upload it or make it a writable database run.
- **Diagnostic export**: explicit Power Diagnostics history and optional
  session trace selected by the operator.
- **Support logs**: always-on, local engineering evidence that includes
  temporary measurements and workflow/hardware context.
- **Database audit history**: run voids, accepted attempts, replacements,
  spares, and saved replacement analyses are authoritative database records;
  support events only provide bounded troubleshooting correlation.

Iterative replacement workflows emit bounded events for void requests/results,
effective projection summaries, included/excluded source-run decisions,
replacement verification, verification-run startup, completed analyses, saved
analysis identity, confirmed extra-candidate commits, SCPI/front-panel count
mismatches, rejected unconfirmed candidate ports, atomic routing-save outcomes,
and freshness changes. Events contain IDs, counts, states, and concise reasons,
not complete database records or raw measurement history.

A future release may add controlled central collection, authentication,
authorization, and database ingestion. The current application performs no
support-log upload and has no graphical log viewer.
