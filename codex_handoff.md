# Light Workbench - Project Status and Handoff

Timing implementation reviewed: 2026-11-10 on `cleanup`, against source revision
`2aa4967` plus uncommitted timing changes. The broader governance review was
2026-11-03 against `11a0068`. Start with [AGENTS.md](AGENTS.md)
and the [documentation authority guide](docs/README.md).
Source inspection confirms implementation; it does not establish runtime acceptance.

## Current Baseline

- **Application:** Light Workbench **1.36.0**, from
  [config/app_info.py](config/app_info.py). Record the Git revision as well as
  the version when reporting results.
- **Architecture:** PyQt desktop composition remains in [ilm_app.py](ilm_app.py),
  with application controllers/workers, domain rules, hardware adapters, and
  infrastructure repositories. Root facades and the console entry point remain
  compatibility surfaces. See [PROGRAM_DESIGN](docs/PROGRAM_DESIGN.md) and
  [PROJECT_LAYOUT](docs/PROJECT_LAYOUT.md); do not duplicate their module inventory here.
- **Persistence:** SQL Server is authoritative for new recorded runs of every
  purpose. Run creation precedes acquisition; accepted two-wavelength attempts
  commit atomically and remain append-only. The worker advances after a matching
  persistence acknowledgement, and completion reconciles saved coverage.
  See [database workflow](application/database_primary_workflow.py),
  [measurement workflow](application/measurement_persistence_workflow.py), and
  [DATA_ARCHITECTURE](docs/DATA_ARCHITECTURE.md).
- **Schema in source:** eight forward-only migrations, `0001` through
  [0008_switch_cli_firmware.sql](infrastructure/database/sql_migrations/0008_switch_cli_firmware.sql),
  define **eleven tables (including tracking) and five views**, including persisted analyses,
  recommendations, confirmed extras, and active test sessions. Migration 0007
  was applied to `localhost\SQLEXPRESS / LWBTestDB` on 2026-11-10 at the user's
  request; read-only preflight and schema checks passed (see deployment record below).
  Migration 0008 adds nullable switch-owned CLI firmware JSON without new tables;
  it was applied to `localhost\\SQLEXPRESS / LWBTestDB` on 2026-12-02 with
  migration-history and read-only column/constraint verification (see deployment
  record below). Other targets still require their own deployment. SQL source version 8 is distinct
  from legacy run JSON version 6/unit JSON version 3.
  [DATABASE_ARCHITECTURE](docs/DATABASE_ARCHITECTURE.md) owns the schema;
  [migration scripts](infrastructure/database/sql_migrations/) and the
  [preflight](infrastructure/database/preflight.py) establish the source contract.
  Hardware timing workflows and isolated SQL integration tests remain unverified.
- **Configuration and compatibility:** default development target is
  `localhost\SQLExpress / LWBTestDB`. Windows Authentication is the default;
  explicit SQL-password authentication uses the per-user `database.ini`.
  These defaults are not evidence of any station's actual endpoint or credentials.
  Historical CSV/JSON runs remain review inputs, not automatic imports or a second
  write path. Logs, explicit diagnostic/report exports, COC workbooks, and
  per-user configuration remain local. See
  [database configuration](docs/DATABASE_ARCHITECTURE.md#approved-deployment-direction)
  and [data formats](docs/DATA_ARCHITECTURE.md#format-responsibilities).
- **Measurements and routing:** SM/MM is operator-selected, with independent
  model/mode criteria and session-scoped references. Loading runs preserves
  session references; a confirmed meter disconnect clears them. Part number
  determines front-panel count; SCPI-configured count is not physical capacity.
  `CLOSe?` confirms the logical channel only; assignment records supply the
  documented physical map. OSX-150 extras default to CLI for new settings,
  with explicit SCPI selection retained and the method fixed per run.
  Extra-only runs, CLI IP-readiness checking, and configurable timing/scheduled
  averaging are implemented. See [HARDWARE_ARCHITECTURE](docs/HARDWARE_ARCHITECTURE.md)
  and [timing profiles](domain/measurement_timing.py).
- **Analysis and COC:** replacement analysis uses assignment-wide effective
  evidence, persists immutable snapshots/recommendations, and detects staleness.
  Replacements document external reroutes; post-replacement readings verify
  their measured result. New hardware pairings start fresh assignment history.
  Compatible runs can contribute to COC without a two-run limit; the latest
  eligible whole wavelength pair wins, including newer failures. Purpose alone
  does not block technical analysis/COC. COC supports OSX-100 SM/MM and OSX-150
  SM, with all front-panel channels required; OSX-150 MM COC remains unsupported.
  Explicit database Write COC now reads all unit runs fresh using the current
  assignment's latest eligible metadata context, independently of the displayed
  run. OSX-150 SM offers Both (default), 1310-only, and 1550-only reports;
  45-channel continuation pages support 288 channels in seven pages. See the
  2026-12-18 implementation record for verification and deployment limits.
  See [effective analysis](domain/effective_replacement_analysis.py),
  [COC preparation](domain/coc_preparation.py), and DATA_ARCHITECTURE.
- **Other implemented surfaces:** database reports, purpose/station capture,
  accepted-reading history, managed persistent hardware leases, Live IL/Red Light/
  diagnostics, database health monitoring, and Clear Workspace. Clear Workspace
  unloads UI data while retaining connections and session references.
  [PROGRAM_DESIGN](docs/PROGRAM_DESIGN.md) owns workflow boundaries;
  [SUPPORT_LOGGING](docs/SUPPORT_LOGGING.md) owns local diagnostic evidence.
- **Milestones:** [DATABASE_ROADMAP](docs/DATABASE_ROADMAP.md) records 0-10A
  implemented and managed network Milestone 11 deferred.
  [REFACTOR_ROADMAP](docs/REFACTOR_ROADMAP.md) records the current refactor through
  Phase 6 complete. Those are implementation/history claims, not blanket manual
  acceptance. Separate real OPM/laser support remains future expansion.

Evidence labels used below:

- **Implemented:** located in current source/migrations; execution not implied.
- **Automated Verified:** an identified automated check passed at its stated
  revision/environment; test code alone does not earn this label.
- **Manual Verification Pending:** required physical, operator, SQL, or target
  environment checks have no sufficient completion record for this baseline.
- **Manually Verified:** a scoped, dated observation is recorded; it does not
  qualify other devices, firmware, stations, or later revisions.
- **Blocked:** a stated dependency prevents progress; include the dependency.
- **Superseded:** an older claim/workflow has been replaced, with its successor
  identified. Unknown issues remain open rather than being silently closed.

## Active Work

- Documentation governance Phases 1 and 2 are implemented (records below).
  No additional feature implementation or priority order is established by this
  review; Phase 3 needs a separate task.
- Supported pending work consists of the unresolved items and required manual
  verification below. The old generic contribution order is superseded by the
  completed refactor and SQL-primary cutover; it is not an approved backlog.
- Managed network rollout remains deferred under DATABASE_ROADMAP Milestone 11.
  Implemented temporary workgroup authentication does not establish production
  readiness or authorize that rollout.

## Open Bugs and Decisions

### LWB-DOC-001 - Conflicting requirements and workflow descriptions

- **Status/evidence:** Open documentation discrepancy; confirmed by text/source inspection.
- **Observed/expected:** [Requirements.md](Requirements.md) and the
  [checklist](docs/REQUIREMENTS_CHECKLIST.md) contain mixed-age statuses;
  [README.md](README.md) still describes desktop CSV storage. HARDWARE_ARCHITECTURE
  still calls live pacing a fixed 250 ms and mentions external-completion
  confirmation, while [timing profiles](domain/measurement_timing.py),
  [Live IL dialog](ui/live_il_reading.py), and the
  [replacement dialog](ui/database_replacements.py) implement configurable pacing
  and no bottom confirmation gate. Documents should describe their actual scope.
- **Next:** reconcile owning documents in separately approved work; preserve RevB
  as original intent, not current acceptance. No requirement statuses changed here.

### LWB-UI-001 - Unreachable legacy simulation UI

- **Status/evidence:** Needs decision; static issue remains present, not UI-reproduced.
- **Observed/expected:** `start_demo()`, `measure_demo()`, and `accept_demo()` in
  [ilm_app.py](ilm_app.py) reference demo widgets absent from `_build_ui()`;
  no current action wiring for `start_demo()` was found. A supported entry point
  should be usable or explicitly retired; this does not show a production-run failure.
- **Next:** decide whether to restore or remove the stale UI path, then verify
  that choice. Retain simulated adapters needed by tests.

### LWB-RET-001 - Historical opened-run retest concern

- **Status/evidence:** Needs investigation; inherited recommendation lacks a
  reproducible failure or a documented closure.
- **Observed/expected:** the old handoff recommended fixing persistence when
  retesting an opened run. Current [SQL workflow](application/database_primary_workflow.py)
  and [lifecycle](application/run_lifecycle_workflow.py) reopen retained runs;
  [lifecycle tests](tests/test_run_lifecycle_workflow.py) and
  [UI tests](tests/test_database_primary_ui.py) cover related behavior.
  Their existence does not resolve the unidentified historical case.
- **Next:** determine whether the report concerned legacy-file or SQL continuation,
  reproduce that case, and record persistence/attempt identity before closing.

### LWB-ENV-001 - Historical launcher and packaging warnings

- **Status/evidence:** Needs investigation; historical environment observations only.
- **Observed/expected:** the old handoff reports `py -3.11-32` could not find
  Python, a direct 32-bit interpreter worked, and a non-fatal `sip` hidden-import
  warning accompanied a successful build. Those observations do not describe
  today's interpreter registration or package readiness.
  [ilm_app.spec](ilm_app.spec) now names `PyQt5.sip`; the inspected local
  `build/ilm_app/warn-ilm_app.txt` did not contain that old warning.
- **Next:** when a build is requested, check interpreter bitness/registration and
  perform the documented clean-target smoke test. No build was run here.

### LWB-OPS-001 - Production operations and stale-run policy

- **Status/evidence:** Open decision; deployment acceptance remains pending.
- **Observed/expected:** DATABASE_ARCHITECTURE's remaining decisions include host/
  ownership, authentication/groups, backup/retention, and stale `in_progress`
  policy. [Run lifecycle](application/run_lifecycle_workflow.py) implements stale
  lookup/resume/close decisions, but no automatic startup stale-run prompt was
  located in [ilm_app.py](ilm_app.py). Service support is not proof of that UI.
- **Next:** agree production operations and recovery behavior; verify UI wiring
  and outage recovery before accepting Milestone 11. Do not assume the temporary
  workgroup setup resolves every production decision.

### LWB-HW-001 - Firmware coverage and diagnostic identity ambiguity

- **Status/evidence:** Open vendor/validation question; no new hardware testing.
- **Observed/expected:** [DLL reference](docs/ILM_DLL_FUNCTION_REFERENCE.md)
  records USB description OP815 but module ID 14 mapped to OP930 by vendor HTML.
  HARDWARE_ARCHITECTURE also leaves CLI response/readback qualification firmware-
  dependent; no default physical-port readback is approved.
- **Next:** retain the diagnostic evidence, seek vendor clarification, and test
  supported firmware before expanding capability claims. Do not infer model,
  mode, physical mapping, or command success from ambiguous fields.

## Pending Manual Verification

All rows are **Manual Verification Pending for this reviewed baseline** unless
a later scoped record supplies results. This does not erase earlier limited
observations. [TESTING_AND_RELEASE](docs/TESTING_AND_RELEASE.md) owns procedures.

| Area | Required evidence still to record |
| --- | --- |
| ILM/switch/firmware | Representative OSX-100/150 discovery, logical routing/mismatch handling, SCPI versus CLI extras, binary/unknown/error responses, unverified-route confirmation, IP recheck, return to normal routing, source-off cleanup, and stop/close/reconnect behavior. |
| Timing and references | One-, two-, and three-sample schedules, actual offsets/raw samples/mean, shared reference and Live IL behavior, saved-profile continuation/retest, manual SM/MM selection, dark/negative-reading gates, local/remote transitions, and disconnect invalidation. |
| Writes and iterative replacement | Rapid Live Write acceptance and channel advancement, retry after a failed commit, saved coverage, assignment isolation, replacement retest state, analysis reload/staleness/adoption history, and multi-run COC consistency using an actual run. |
| SQL network/deployment | Correct live schema, both approved authentication modes on target stations, permissions, concurrent creation/writes, cold-start/outage recovery, and measured remote load timings. DATABASE_ROADMAP records historical local integration backup/restore/`DBCC CHECKDB` success; it is not a current deployment result. Production backup/restore, retention, and stale-run recovery remain to qualify. |
| Packaging/target environment | Supported Windows/32-bit runtime, installed x86 VISA/ODBC/Visual C++ dependencies, packaged migration integrity, no private stale runtime DLLs, responsive startup/health indicator, and clean close. Follow the release verifier and packaged smoke test; no rebuild was requested here. |
| COC workbook and print | OSX-100 SM/MM and OSX-150 SM, 1-45 base and 46+ expandable 48-row base, replacement/composite provenance, graphics, merges, print area, and actual target-printer appearance. Check the environment-dependent part lookup/manual fallback. Workbook round-trip coverage is not printer qualification. |
| Operator presentation | Clear Workspace retaining hardware/reference, light/dark dialogs, and layouts on target monitors/DPI. Follow the applicable workflow checks rather than treating source/UI test inspection as operator acceptance. |

## Recent Implementation Records

### 2026-12-22 — Switch Setup: a rescan no longer counts as a change

- **Status:** Implemented / Automated Verified (memory). Stage 2b defect found
  by the full suite before the Stage 3b commit; not caused by Stage 3b.
- **Cause:** the firmware comparison included `queried_at_utc`, so any rescan
  marked every MEMS board as corrected (audit entries, and a required reason on
  switches used by earlier runs). The test passed only when both scans fell in
  the same clock tick.
- **Change:** [application/switch_setup_workflow.py](application/switch_setup_workflow.py)
  ignores the query time when comparing firmware; regression test in
  [tests/test_switch_setup_workflow.py](tests/test_switch_setup_workflow.py).
- **Effect:** when only the query time differs, the saved query time is kept.
- **Checks:** full suite 1174 OK, 16 skipped (no SQL connection configured; the
  SQL tests were not rerun for this change).
- **Not verified:** not exercised by hand or on hardware.

### 2026-12-21 — Multi-switch Stage 3b: replacements and spares per switch, migration 0011 (committed on `multi-switch-handling`, base `91f587e`)

- **Approval/status:** "Commit and start 3b" (user, 2026-12-21). User decisions
  D17 (same switch only), D18 (1 spare per switch), D19 (per switch, local
  ports; no new table) recorded in DATA_ARCHITECTURE. **Implemented /
  Automated Verified (memory and isolated SQL, offscreen window) / Hardware and
  manual verification pending.**
- **Change:**
  - [infrastructure/database/sql_migrations/0011_per_switch_confirmed_extras.sql](infrastructure/database/sql_migrations/0011_per_switch_confirmed_extras.sql):
    `vw_ConfirmedExtraPorts` lists switch extras under the switch's assignment
    (view only); memory repository mirrors it.
  - [domain/database_records.py](domain/database_records.py): `serving_channel_map`
    (customer channel -> local), `range_changed`; a regular reading may store a
    replacement local port above the customer count.
  - [application/switch_setup_workflow.py](application/switch_setup_workflow.py):
    channel-serving installs store that map; both repositories rewrite it on a
    range correction and refuse the correction once the switch has replacements.
  - Both repositories: a replacement's related/source run may be any run that
    recorded the switch; SQL routing context tolerates switches without an
    SCPI channel count.
  - [domain/multi_switch_run.py](domain/multi_switch_run.py): `build_switch_projection`,
    `switch_local_measurements`, `replaced_local_routes`, eligibility
    `local_routes` / `local_port_for` / stale readings.
  - [domain/effective_replacement_analysis.py](domain/effective_replacement_analysis.py):
    a per-switch projection may take extras (`allows_extra`).
  - [application/database_primary_workflow.py](application/database_primary_workflow.py):
    `build_switch_replacement_projections`, `serving_routings`.
  - [ui/multi_switch_run_workflow.py](ui/multi_switch_run_workflow.py)
    `SwitchReplacementsDialog` + `show_switch_replacements`;
    [ilm_app.py](ilm_app.py): Analyze Replacements opens it on multi-switch runs;
    regular readings store the replaced local port.
- **Checks:** `tests.test_multi_switch_run` 31 OK; full suite 1173 OK, 16
  skipped; `LWBTestDB_Integration` reset and migrated to 0011,
  `tests.test_database_migrations tests.test_database_maintenance
  tests.test_database_repositories` 36 OK (the multi-switch contract now
  covers per-switch confirmed extras and a replacement on b2);
  `tools.verify_database_backup` passed (11 migrations, 13 tables, 5 views,
  DBCC clean). Running `tests.test_database_preflight` in the same process as
  the SQL integration tests makes their connections fail
  ("driver did not supply an error"); each passes separately. Pre-existing,
  not investigated.
- **Limits:** recommendations from the per-switch dialog are not stored as
  analysis history (no `source_recommendation_id`); no manual (free-entry)
  replacement in that dialog; the unit-level projection shows no replacement
  verifications for multi-switch units. Switches installed before this change
  have an empty channel map until their setup is saved again with a range change.
- **Not verified:** dialog not exercised by hand; nothing on hardware;
  0009-0011 not applied to `LWBTestDB`.

### 2026-12-21 — Multi-switch Stage 3a: extras test on multi-board units, migration 0010 (committed on `multi-switch-handling`)

- **Approval/status:** "Commit and start Stage 3" (user, 2026-12-21). User
  decisions D13–D16 recorded in HARDWARE_ARCHITECTURE; display decision
  "Separate extras list" (user, 2026-12-21). **Implemented / Automated Verified
  (fakes, memory and isolated SQL, offscreen widgets) / Hardware and manual
  verification pending.**
- **Change:**
  - [hardware/santec_cli.py](hardware/santec_cli.py) `route_board`,
    [hardware/optical_switch.py](hardware/optical_switch.py) `route_board_port`,
    manager proxy: `b0 writereg mot.gotoch <output>` then `bN writereg mems.ch <local>`.
  - [domain/database_records.py](domain/database_records.py): multi-switch
    extra candidates allowed (channel-serving switch, `physical_port = local_port`,
    above the customer count); both repositories skip the front-panel rule for them.
  - [infrastructure/database/sql_migrations/0010_per_switch_extra_attempts.sql](infrastructure/database/sql_migrations/0010_per_switch_extra_attempts.sql):
    index/constraint only.
  - [domain/multi_switch_run.py](domain/multi_switch_run.py): `SwitchExtraTarget`,
    `switch_extra_targets`.
  - [application/measurement_worker.py](application/measurement_worker.py):
    `switch_extra_targets` / `existing_switch_extras`, per-switch loop,
    `switch_extras_finished`, token `run_switch_id`, band check on the switch
    under test; plumbed through `run_controller.py` / `run_start.py`.
  - [application/database_run_read_model.py](application/database_run_read_model.py):
    `DatabaseRunSnapshot.switch_extras`, kept out of channel projections.
  - [ui/multi_switch_run_workflow.py](ui/multi_switch_run_workflow.py),
    [ilm_app.py](ilm_app.py): switch selection in Extra channels only mode,
    commit of switch extras, "Switch Extras..." list, post-run Extra channels
    correction; regular multi-switch runs never offer extras.
- **Checks:** `tests.test_multi_switch_run` 26 OK; full suite 1168 OK, 16
  skipped; `LWBTestDB_Integration` reset and migrated to 0010, SQL tests OK;
  `tools.verify_database_backup` passed (10 migrations, 13 tables, 5 views,
  DBCC clean).
- **Not done (3b):** extra-port replacements and spares per switch; analysis
  and COC do not use multi-switch extras. The new dialogs were not rendered or
  exercised manually.
- **Not verified:** no route sent to hardware; 0009/0010 not applied to `LWBTestDB`.

### 2026-12-21 — Multi-switch Stage 2d: per-channel eligibility and COC (committed on `multi-switch-handling`)

- **Approval/status:** "commit then continue" (user, 2026-12-21), after 2c
  (`490fc64`). **Implemented / Automated Verified (in-memory repositories,
  offscreen window) / Manual, hardware and SQL-backend run of this path
  pending.**
- **Change:**
  - [domain/multi_switch_run.py](domain/multi_switch_run.py):
    `channel_references`, `eligible_ports`, `MultiSwitchEligibility`,
    `build_multi_switch_eligibility` (proposal §10, D6, D10–D12).
  - [domain/effective_replacement_analysis.py](domain/effective_replacement_analysis.py):
    optional `multi_switch` eligibility replaces the run-level assignment and
    band checks and filters measurements per channel.
  - [application/database_primary_workflow.py](application/database_primary_workflow.py):
    `multi_switch_scope` adds attested placeholder runs; the run context and
    `build_replacement_projection` use it; `DatabaseRunContext.multi_switch_eligibility`.
  - [application/coc_database.py](application/coc_database.py),
    [domain/coc_preparation.py](domain/coc_preparation.py), [ilm_app.py](ilm_app.py):
    COC snapshot limits each run to eligible channels (reference: newest run on
    the active main selector, minus replaced switches); `CocSourceRun.per_channel_hardware`
    skips the run-level assignment / Switch serial / Operating band checks.
  - Docs: DATA_ARCHITECTURE, DATABASE_ARCHITECTURE, HARDWARE_ARCHITECTURE
    (routing correction), PROJECT_LAYOUT.
- **New fact (user, 2026-12-21):** `b0 writereg mot.gotoch` and
  `bN writereg mems.ch` return no output. Recorded for Stage 3 (extras).
- **Checks:** `tests.test_multi_switch_run` 18 OK; full suite 1160 OK,
  16 skipped (opt-in SQL); SQL on `LWBTestDB_Integration` (migrations,
  maintenance, repositories) OK. The eligibility/COC path ran on the in-memory
  backend only.
- **Not done / not verified:** no COC generated for a real multi-switch unit;
  placeholder runs now appear in `assignment_run_snapshots` for multi-switch
  contexts (status/COC option lists) — check this in the UI; multi-switch
  extras and replacements are Stage 3; 0009 still not applied to `LWBTestDB`.

### 2026-12-21 — Multi-switch Stage 2c: run start, per-switch bands and snapshots (committed on `multi-switch-handling`)

- **Approval/status:** "Commit and start 2c" (user, 2026-12-21).
  **Implemented / Automated Verified (fakes, in-memory repositories, offscreen
  widgets) / Hardware and manual verification pending.**
- **Change:**
  - [hardware/santec_band.py](hardware/santec_band.py),
    [hardware/optical_switch.py](hardware/optical_switch.py),
    [application/hardware_connection.py](application/hardware_connection.py):
    board-prefixed band reads (`b<N> readreg ...`, captured form), MEMSx-only
    `get_board_band_states` / `read_board_current_band`, manager
    `request_switch_board_bands` -> `switch_board_bands_finished`.
  - [domain/multi_switch_run.py](domain/multi_switch_run.py): band resolution
    (readback / confirmed boot default / manual; unavailable is never treated
    as default-only), `RunSwitchSpec` snapshots, O/C/Mixed summary, save-time
    expectations, continuation conflicts, port -> switch lookup.
  - [application/database_primary_workflow.py](application/database_primary_workflow.py):
    multi-switch run start anchored on the main selector; `run_switches` on
    `DatabaseRunContext`.
  - [application/measurement_worker.py](application/measurement_worker.py),
    `run_controller.py`, `run_start.py`: `expected_switch_bands`; before each
    save only the owning switch is re-read, and only if it supports readback.
  - [ui/multi_switch_run_workflow.py](ui/multi_switch_run_workflow.py),
    [ilm_app.py](ilm_app.py), [ui/switch_band_workflow.py](ui/switch_band_workflow.py):
    for units with a saved Switch Setup the single-switch band/firmware gates
    are bypassed; "Switch setup unchanged?" once per switch connection (Edit...
    opens Switch Setup); background band read of the serving switches; ONE
    dialog for default-only and unavailable switches; measurements carry
    `run_switch_id`/`local_port`; per-switch band failures show their own message.
- **Decisions made in this slice (for review):** no separate "Refresh Bands"
  control: bands are re-read at every start/continue/retest. Band changes on
  multi-switch units are not offered (no `writereg` capture).
- **Checks:** `tests.test_multi_switch_run` 14 OK; full
  `python -B -m unittest discover -s tests` 1156 OK, 16 skipped (opt-in SQL);
  SQL on `LWBTestDB_Integration` (`test_database_migrations`,
  `test_database_maintenance`, `test_database_repositories`) 36 OK. The new
  workflow path itself was exercised on the in-memory backend only.
- **Routing (corrected after commit):** regular multi-switch runs route customer
  channels through global SCPI `CLOSe`/`CLOSe?` (unchanged `set_channel`), as
  proposal §7 rule 3 requires; they do not need CLI routing. CLI routing (D8)
  is for multi-board extra-port tests (Stage 3) and is not implemented. The
  user reports `b0 writereg mot.gotoch` and `bN writereg mems.ch` return no
  output (2026-12-21). An earlier version of this entry wrongly said runs stop
  at the first route.
- **Not verified:** no hardware run; the start dialogs were not exercised
  manually; 0009 is still not applied to `LWBTestDB`.

### 2026-12-21 — Multi-switch Stage 2b: Switch Setup dialog, board scan and attestation (committed on `multi-switch-handling`)

- **Approval/status:** "Commit and start 2b" (user, 2026-12-21).
  **Implemented / Automated Verified (fakes, in-memory repositories, offscreen
  dialog) / Manual and hardware verification pending.**
- **Change:**
  - [application/switch_setup_workflow.py](application/switch_setup_workflow.py):
    load a unit's setup and any single-switch (placeholder) record, merge a
    scan, compare saved vs scanned boards (board serial changed / new / missing),
    copy a layout from another unit, and build one atomic `SwitchSetupChangeSpec`
    (corrections, board-only replacements, switch replacements with reason,
    placeholder hand-over with attestations).
  - [ui/switch_setup_dialog.py](ui/switch_setup_dialog.py): per-board table (b0
    fixed main selector; others Channel-serving / Not used), Scan Boards, Apply
    Layout, Copy From Unit, reason, per-board decisions, attestation checkboxes.
  - [ui/switch_setup_workflow.py](ui/switch_setup_workflow.py) and
    [ilm_app.py](ilm_app.py): "Switch Setup..." button in Hardware test setup
    (row 4, left); creates the database unit on confirmation if missing.
  - Board scan: `SantecOpticalSwitch.scan_switch_boards`,
    `SantecFirmwareClient.query(address, board_number)` (`b<N> fw`, MEMSx only,
    per the 2026-12-21 capture), manager `request_switch_board_scan`.
- **Checks:** `tests.test_switch_setup_workflow` 17 OK; full
  `python -B -m unittest discover -s tests` 1142 OK, 16 skipped (opt-in SQL).
  The dialog was rendered off-screen and inspected.
- **Not verified / not done:** no real scan on 19259 or any unit; the
  main-window button was not exercised manually; Refresh Bands and the
  pre-run "Switch setup unchanged?" prompt belong to 2c; 0009 is still not
  applied to `LWBTestDB`, so the button fails there until it is.

### 2026-12-21 — Multi-switch Stage 2a: migration 0009, records and repositories (committed on `multi-switch-handling`)

- **Approval/status:** the user approved "Start Stage 2" of the multi-switch
  proposal (revision 4). Slice 2a only. **Implemented / Automated Verified
  (memory and isolated SQL) / Not applied to `LWBTestDB`**, branch
  `multi-switch-handling`.
- **Design decision (deviation from proposal §7, recorded here for review):**
  `IL_RUNS.assignment_id` stays `NOT NULL` and anchors multi-switch runs on the
  main-selector (b0) assignment instead of adding `IL_RUNS.unit_id` and making
  `assignment_id` nullable. b0 is a real switch every path passes through (D10),
  so run numbering, channel maps, views and assignment-scoped history keep
  working unchanged. Details: DATABASE_ARCHITECTURE, Multi-switch units.
- **Change:**
  - [0009_multi_switch_units.sql](infrastructure/database/sql_migrations/0009_multi_switch_units.sql):
    assignment roles and board/range/output fields, replaced per-unit active
    index, `IL_RUN_SWITCHES`, measurement `run_switch_id`/`local_port`,
    `vw_CurrentILMeasurements` re-created, `ASSIGNMENT_ATTESTATIONS`, nullable
    internal-switch model/SCPI count, grants.
  - [domain/switch_setup.py](domain/switch_setup.py): setup rows, equal layout,
    validation (b0 main selector, coverage, serials, outputs), local-port mapping.
  - [domain/database_records.py](domain/database_records.py): role fields and
    validators, `RunSwitchSpec/Record`, `AttestationSpec/Record`,
    `SwitchSetupChangeSpec`, corrections/board replacement history,
    `RunStartSpec.run_switches`, measurement switch validation.
  - SQL and memory repositories: `active_for_unit`, primary-only `get_active`,
    atomic `apply_switch_setup`, run switches written with `create_next`,
    `run_switches_for_run(s)`, `attestations_for_unit`, measurement switch fields.
  - Fixed pre-existing defects: backup verification expected 10 tables/4 views
    (now named constants, 13/5); SQL migration tests still used the pre-0006
    `physical_channel_count` column and a measurement insert without
    `physical_port`.
- **Checks (Python 3.11-32):** full `python -B -m unittest discover -s tests`
  1125 OK, 16 skipped (opt-in SQL). With `LWB_TEST_SQL_CONNECTION_STRING` on
  `LWBTestDB_Integration` after `tools.reset_integration_database`:
  `tests.test_database_migrations tests.test_database_maintenance
  tests.test_database_repositories` 36 OK; `tools.verify_database_backup`
  passed (9 migrations, 13 tables, 5 views, DBCC clean).
- **Not done:** Switch Setup dialog/reconnect comparison/attestation UI (2b),
  run start with snapshots and per-switch bands (2c), per-channel eligibility
  and COC (2d). Migration 0009 must not be applied to `LWBTestDB` without user
  approval. `get_active` now returns only the primary assignment; existing
  single-switch callers are unaffected, multi-switch callers come in 2c.

### 2026-12-21 — Multi-switch Stage 1: CLI board layout safety gates (commit `1717391`)

- **Approval/status:** the user approved "Start Stage 1" of the multi-switch
  proposal (revision 4, `temp docs/MULTI_SWITCH_UNITS_PROPOSAL.md`, which is
  git-ignored and not an approval record for later stages).
  **Implemented / Automated Verified / Manual Verification Pending**, branch
  `multi-switch-handling`, app 1.36.0.
- **Change:**
  - [domain/switch_boards.py](domain/switch_boards.py) strictly parses the captured
    `boards` reply.
  - [hardware/santec_boards.py](hardware/santec_boards.py) sends only `boards`.
  - [hardware/optical_switch.py](hardware/optical_switch.py) reads the layout once
    per verified connection; connect, verify and close clear it. On a multi-board
    layout it sends no unprefixed band, `fw` or `b0 writereg mems.ch` commands, and
    reports band and firmware unavailable so the band is selected manually. On an
    unreadable layout, reads are unchanged, but band writes and direct-port routes
    are refused.
  - [application/measurement_worker.py](application/measurement_worker.py) does not
    offer CLI-direct extras on those layouts (`NOT_OFFERED`, reason
    `multi_board_unit` / `board_layout_unavailable`); `Extra channels only` fails
    with the explanation before any route.
  - [application/hardware_connection.py](application/hardware_connection.py) adds an
    optional `get_board_layout` proxy.
  - [ilm_app.py](ilm_app.py) adds the status-bar message.
  - HARDWARE_ARCHITECTURE and PROJECT_LAYOUT are updated.
- **Evidence:**
  - Read-only `LWBTestDB` inspection showed that unit 19259's unprefixed `fw`
    recorded `motor_xcs` in 6 runs and `mems_rsc_base` in run 8.
  - Python 3.11 32-bit, `QT_QPA_PLATFORM=offscreen`:
    - `python -B -m unittest tests.test_switch_boards tests.test_cli_metadata_coordination tests.test_optical_switch tests.test_switch_band tests.test_switch_firmware tests.test_santec_cli tests.test_measurement_worker`:
      184 tests OK.
    - `python -B -m unittest discover -s tests`: 1110 OK, 13 skipped (the
      existing opt-in SQL integration tests).
  - Ruff and mypy are not installed in either local interpreter: **not run**.
    The changed modules byte-compile.
  - Four existing adapter tests now inject a single-board fake.
- **Manual checks pending:**
  - Connect 19259: the band falls back to manual with the multi-board message,
    firmware is shown unavailable, and extras are not offered.
  - A single-switch OSX-150: the `boards` reply, band detection, fw and CLI extras
    behave as before.
  - `boards` framing on other firmware versions.
  - Packaged build.
- **Behavior change to note:** multi-board units no longer record CLI firmware
  or automatic band evidence, by design, because the previous values could not be
  attributed to a board. If `boards` fails on a single-switch unit, its band
  writes and CLI extras are refused until it succeeds.
- **Next:** capture the single-switch `boards` reply and the prefixed
  `b0 readreg/fw` replies, then Stage 2 (Switch Setup, migration 0009) after its
  approval.
- **Commit:** uncommitted.

### 2026-12-18 — Administrator-only COC failure-limit override (uncommitted against `d954c76`)

- **Approval/status:** user requested a configurable failure limit available
  only when exporting as an administrator. **Implemented / Automated Verified /
  Manual Verification Pending**, branch `connection-cleanup`, app 1.36.0.
- **Workflow:** Prepare COC shows `Override COC failure limit (admin)` and a
  numeric text field only in Admin Mode. Override starts unchecked at the
  context's saved limit, accepts finite positive dB values, refreshes validation
  immediately, follows wavelength-scope changes, and resets on reopening.
  Application/domain authorization is required and checked again just before
  file export, including after destination selection. Revoked authorization
  prevents file creation.
- **Boundaries/audit:** a copied report-context criteria snapshot applies the
  override; source criteria, global profiles, readings and normal status remain
  unchanged. Newest-reading precedence, missing/invalid input checks, model/
  assignment/band/mapping checks and replacement verification remain enforced.
  Custom-limit exports omit replacement-optimization advice so its separate
  numeric constraints do not restrict this export option. Preview, failure
  messages and all printed limit headers agree. Hidden provenance records
  original/export limits, source/effective criteria, session operator and UTC
  time; support-log details identify the override.
- **Files:** `domain/coc_preparation.py`, `application/coc_workflow.py`,
  `ui/coc_export_dialog.py`, `ilm_app.py`, their COC preparation/dialog/current-
  database tests, data/design/testing docs, IL Instructions and install notes.
  No schema/configuration-format migration is needed.
- **Evidence:** Python 3.11 x86/offscreen Qt:
  `python -B -m unittest discover -s tests` — **1,091 tests, zero failures/
  errors, 13 SQL integration skips** (`LWB_TEST_SQL_CONNECTION_STRING` unset).
  Focused preparation/dialog/current-database suite passed 57 tests before the
  final numeric-range regression was added; the full run includes it.
  Coverage includes hidden/rejected non-admin controls, authorization revocation,
  invalid numbers, reset/scope changes, source immutability, provenance and
  newer failure/missing/invalid-reading safeguards. A synthetic 288-channel
  workbook round trip verified `< 3.25 dB` on all seven page headers, complete
  channel numbering, six breaks and original/custom audit limits. Seven Python
  files compiled in memory, operator-guide HTML is balanced, and diff checking
  passed (only the existing unrelated PowerShell line-ending warning).
- **Pending:** rebuild/reopen and manually exercise the admin/non-admin dialog
  in the installed application and normal target Excel/printer workflow. No
  hardware/SQL operations, application build, commit or publication occurred.
  Existing unrelated updater, generated build/dist and other edits preserved.

### 2026-12-18 — Excel recovery on large COC provenance (uncommitted against `d954c76`)

- **Approval/cause:** user reported Excel's content-recovery prompt for
  `COC OSX-150 19259_1310only_261218-133707.xlsx`. Read-only inspection found
  25,445 characters of per-channel JSON in the document description; the
  user's recovered/saved copy retained only 2,082 truncated characters there.
  Earlier small-provenance/PDF checks did not qualify normal Excel loading
  with the real full audit record. The exact failing export was preserved.
- **Implemented:** `infrastructure/coc_export.py` now writes full provenance
  to a hidden `COC Provenance` worksheet, keeping the document description a
  short pointer. Version-1 JSON preserves the complete audit record and source
  template description. Column B from row 4 holds ordered ASCII chunks of at
  most 30,000 characters, explicitly stored as text. No measurement source
  IDs are discarded, and the hidden sheet does not add report pages. Existing
  template sheets are preserved; name collisions use openpyxl's unique naming.
- **Automated Verified:** `python -B -m unittest discover -s tests` —
  **1,081 tests, zero failures/errors, 13 SQL integration skips** (123.163 s,
  Python 3.11 x86/offscreen Qt). `tests/test_coc_report_modes.py` now checks
  hidden lossless provenance in every existing scope/boundary case plus a
  realistic 288-channel record with long Unicode notes requiring multiple
  cells. Two changed Python files compile in memory, guide HTML is balanced,
  and `git diff --check` passes. Both supplied single-template hashes remain
  unchanged. Optional formatting/type tools are not installed.
- **Manually Verified, limited scope:** hidden Excel COM opened the exact
  failing user export read-only with normal loading and reproduced failure.
  Fresh direct-export copies using its real 288-channel measurement IDs and
  full provenance then opened normally in Both/1310-only/1550-only modes;
  hidden-sheet visibility was confirmed. Excel saved only temporary round-trip
  copies. Reopened copies retained identical complete JSON for all 288 channels
  and had no repair-load flag; each report-only PDF contains seven pages.
  Macros/events were disabled, source templates and user exports were never
  saved. Investigation included temporary package-part variants; conclusions
  rely on the exact failing file and fresh full-export/Excel round trips, not
  successful XML parsing or a nonexistent Excel RepairMode property.
- **Artifacts:** `%TEMP%/lwb-coc-repair-7ruw_cce/` contains fresh validated
  exports `COC OSX-150 19259_1310only_261218-134907.xlsx`,
  `COC OSX-150 19259_1550only_261218-134908.xlsx`, and
  `COC OSX-150 19259_261218-134909.xlsx`, their Excel round-trip copies/PDFs,
  and disposable diagnostic variants. Test log:
  `%TEMP%/lwb-coc-excel-repair-tests.txt`.
- **Docs/remaining:** data/database/design/testing docs and IL Instructions
  describe the new audit storage and normal-open validation. Rebuild/reopen
  before exporting from the installed application; packaged-station and
  physical-printer checks remain pending. No database access/migration/write,
  hardware commands, application build, commit or publication occurred here.
  Existing unrelated source/updater/build/dist work was preserved.

### 2026-12-18 — Correct COC coverage across historical limit changes (uncommitted against `d954c76`)

- **Approval/cause:** user reiterated that every channel's latest reading must
  contribute after 19259 still reported missing channels. The preceding COC
  implementation loaded all nine runs but retained a numeric-criteria filter:
  runs 1-4 used 2.5/2.25 dB failure/warning limits, runs 5-9 used 3.0/2.5 dB.
  This excluded the full run and left only 72 channels. The prior explanation
  identified the issue but did not implement the correction; this entry does.
- **Implemented:** COC source compatibility no longer rejects historical
  numeric criteria/profile changes. The newest raw readings are selected
  first, then validated against the report context's one saved criteria
  snapshot. Database context selection remains the latest eligible run. Unit,
  switch, assignment, band, model/mode, source classification, mapping, void,
  supersession and required replacement-retest checks remain in force. No
  older-pass fallback is allowed. Replacement-analysis history rules did not
  change. Shared COC-based composite assessment also retains newer readings
  across historical limit changes.
- **Files:** `domain/coc_preparation.py`, `ui/coc_export_dialog.py`,
  `ilm_app.py`, `infrastructure/coc_export.py` and its exporter adapter; COC
  preparation/current-database/report-mode tests; owning data/database/design/
  testing docs, operator guide and install notes. Preview/failure messages
  identify the applied limit; output copies print that same limit on every
  page and retain criteria/run provenance. Bundled source templates are not
  edited, and historical SQL criteria/readings are not rewritten.
- **Automated Verified:** Python 3.11 x86/offscreen Qt,
  `python -B -m unittest discover -s tests`: **1,080 tests, OK, 13 SQL
  integration skips** (`LWB_TEST_SQL_CONNECTION_STRING` unset). The earlier
  focused COC/main-window suite passed 179 tests. Regressions cover an older
  full pass with newer partial runs under changed limits, newer failure
  precedence, export criteria provenance, and updated limits on every page
  for all 18 existing actual-template boundary/scope export cases.
- **Read-only actual-data verification:** SQL client queries confirmed 19259
  has nine runs, assignment 30, all 288 logical channels measured, and no
  replacement/spare events. A temporary JSON snapshot was evaluated with the
  corrected domain code: Both, 1310-only and 1550-only each returned 288
  channels, zero missing/excluded channels/runs, zero failures/issues, and
  eligibility under context Run 9's 3.0 dB limit. Independently sorted every
  measurement's UTC time/attempt/ID and matched all 288 selected IDs in every
  scope. A local 1310-only workbook was reopened to verify channels 1-288,
  six page breaks and `< 3 dB` on every table header. Artifacts are under
  `%TEMP%/lwb-coc-19259-criteria-regression-20261218.json` and
  `%TEMP%/lwb-coc-19259-regression-output/`; these are local regression evidence,
  not released certificates.
- **Environment limits:** Python ODBC inspection returned generic HY000;
  read-only SQLCMD/.NET SqlClient succeeded. The first SqlClient snapshot
  attempt used an invalid connection-key spelling; corrected to
  `ApplicationIntent`. Empty-run JSON omitted its measurement array; the
  disposable verification command was corrected to treat it as empty. These
  inspection issues did not mutate SQL or affect the corrected app source.
- **Remaining:** rebuild/reopen and repeat Write COC in the packaged app on
  19259, then qualify physical output as required. No database migration,
  SQL writes, hardware commands, build, commit, or network publication occurred.
  Existing updater, generated build/dist files and unrelated edits preserved.

### 2026-12-18 — Fresh current-unit COC and wavelength scopes (uncommitted against `d954c76`)

- **Approval/status:** user approved implementation of fresh all-run COC
  preparation, optional 1310-only/1550-only reports using supplied templates,
  and 288-channel pagination. **Implemented / Automated Verified / Manual
  Verification Pending** on `connection-cleanup`, application 1.36.0.
- **Change:** `application/coc_database.py` reads unit history and current
  routing in a bounded rollback-only SERIALIZABLE session, retaining actual
  assignment/switch identities. The latest eligible run in the active
  assignment supplies metadata. `ui/coc_snapshot_loader.py` owns background
  reads; explicit preparation, confirmation, and final export check fresh
  fingerprints. Changes require review; read failure cannot use cached data.
  Historical table/status refreshes keep their existing query-free path.
- **Report rules:** `domain/coc_report.py`, preparation, workflow, and dialog
  support Both (default) and OSX-150 SM single-wavelength scopes. Selection
  still chooses the newest whole accepted pair before validation, without
  older-pass fallback. Voids, supersession, hardware/criteria/band compatibility,
  current routing and post-replacement verification remain enforced. Single
  scope changes report validation/output only, not acquisition/table status.
- **Workbook/package:** exporter repeats 45-channel pages with table headers,
  logos, row styles and merges; 288 channels produce seven pages. Scope suffixes
  distinguish single filenames; workbook description JSON records scope/check
  time and source run/measurement/attempt IDs. Both new templates are included
  by `ilm_app.spec` and required by `verify_release.ps1`; their original bytes
  remain unchanged. Existing updater packaging fixture was extended to match.
  Owning architecture/layout/testing docs, operator guide, and install notes
  were updated; unrelated updater and existing build/dist work was preserved.
- **Automated evidence:** Python 3.11 x86, Windows, offscreen Qt:
  `python -B -m unittest discover -s tests` — **1,077 tests, zero failures or
  errors, 13 skipped** (SQL integration requires
  `LWB_TEST_SQL_CONNECTION_STRING`). New scope/current-database/dialog suite:
  **25 passed**. Actual-template checks export 36/45/46/48/49/288 channels in
  all three scopes and verify coverage, source-template hashes, drawings,
  formatting, breaks and provenance. A UI-level single-scope export test checks
  the selected template/scope and fresh source provenance.
- **Static checks:** 20 changed/new Python/spec files compiled in memory with
  no bytecode output; both changed PowerShell scripts parsed successfully;
  operator-guide HTML tags are balanced; `git diff --check` passed. The only
  Git warning concerns pre-existing line-ending normalization in the unrelated
  `package_release.ps1` work.
- **Failures corrected:** UI tuple matching could reset scope on refresh;
  scalar combo data fixed it. A shared helper initially introduced fresh reads
  into status refreshes and broke a mocked database UI test; explicit export
  now has a separate helper, and database UI plus full regression checks pass.
- **Manual evidence:** hidden Excel COM opened only synthetic output copies
  read-only and exported Both/1310-only/1550-only 288-channel workbooks to PDF.
  Each PDF has exactly seven pages. Rendered first/continuation/last-page
  samples show readable headers, logos, values, final channels 271-288, and
  page numbering. Temporary artifacts:
  `%TEMP%/lwb-coc-preview-aaba1855eee44a629e53e8a0c3b58d1a`.
- **Remaining:** qualify actual SQL Server reads/concurrency and the rebuilt
  application on the target station, plus physical-printer output. No hardware
  commands, live SQL operations, schema migration, build, commit, or network
  publication occurred in this task. Rebuild normally when ready to try the
  feature; no migration is needed. Multi-switch setup remains separate work.

### 2026-12-17 — Standalone managed installer/updater (uncommitted against `d954c76`)

- **Approval/scope:** implemented the accepted user-run shared-ZIP installer/
  updater proposal. Deployment tooling only; no application acquisition/UI,
  hardware commands, SQL data/schema, or migration behavior changed.
- **Implemented:** root `Install or Update Light Workbench.cmd` launches
  `tools/updater/Update-LightWorkbench.ps1`. Windows Forms uses a background
  PowerShell runspace and progress queue for checking/installing. It supports
  the supplied V: release folder or a user-entered UNC/local source, displays
  available/installed build identity and database notices, confirms installation,
  offers launch afterward, and permits same-build shortcut repair. Stations need
  Windows PowerShell 5.1, not Python. No elevation/prerequisite installer is run.
- **Ownership/recovery:** `Updater.Core.ps1` owns the new/empty or marked per-user
  Programs/LightWorkbench root, a complete Application folder, one Previous,
  independent Updater, journal and GUID staging. A named mutex serializes updates;
  running applications must close normally and are never terminated. A local
  ZIP copy must match publication size/hash and unchanged release identity.
  Unsafe/duplicate/linked entries, unexpected files, changed hashes, missing
  templates/migrations and private VC runtimes are rejected before activation.
  Canonical paths/reparse guards restrict cleanup. Same-volume directory moves
  and an atomically replaced journal recover interrupted switches before network
  access; the two managed desktop shortcuts are snapshotted/restored as well.
  Damaged current metadata preserves the existing backup. Unrecognized recovery
  state is retained for review rather than deleted. Stable updater scripts are
  create-only; engine upgrades remain a separate bootstrap deployment, preserving
  settings/logs. Station configs/logs/QSettings/exports/manual installations are
  outside update ownership. Ordinary update access to the release share is read-only.
- **Release tooling:** build copies bootstrap files and writes a unique build ID/
  exact file inventory through `tools/release_metadata.py`; verification checks
  payload integrity and source/built version agreement. Packaging retains the
  existing versioned application ZIP and adds LightWorkbench-release.json plus
  LightWorkbench-Installer.zip. Publisher copies the application ZIP as the fixed
  LightWorkbench.zip and publishes the matching JSON last. Metadata reports the
  required database schema; no database migration is performed. The standalone
  `package_updater.ps1` creates the bootstrap without rebuilding the application.
- **Automated verified:** Python 3.11 x86 `-B -m unittest discover -s tests`:
  **1,059 tests OK, 13 opt-in SQL integration skips**, 38.117 s. Final focused
  metadata/updater run: **9 tests OK**, 17.015 s. The Windows test exercises
  **25 scenarios** in disposable paths containing spaces/apostrophes, including
  actual ZIP/filesystem/COM shortcuts, background runspace, process-list fakes,
  update serialization, locked files, rollback/offline recovery, shortcut backup,
  corrupt/unsafe archives, preserved unrelated data and complete synthetic release
  packaging/install. Synthetic executables were never launched. Earlier test runs
  exposed the .NET null-string File.Replace binding and mixed verifier output;
  both were corrected and retested. Seven PowerShell files parse successfully;
  three Python files compile without bytecode; diff checks pass.
- **Artifact:** generated ignored `releases/LightWorkbench-Installer.zip`, 9,960
  bytes, SHA-256 `620079d1b88ee38b75f5f6b7bc13d1d529c75722a2a08ae3e6f192b90420ca84`.
  Its three entries pass CRC checks and match source bytes exactly. Only this
  requested bootstrap artifact was generated; existing build/dist payloads were
  not edited. README_INSTALL, PROGRAM_DESIGN, PROJECT_LAYOUT and TESTING_AND_RELEASE
  describe operator/publisher workflow, ownership and qualification limits.
- **Manual verification pending / next:** rebuild and smoke-test the actual
  application, package it with the matching JSON, publish the release explicitly,
  and qualify the bootstrap UI/share access/close-and-launch/settings retention
  on one target workstation before rollout. No actual share access/publication,
  real user desktop changes, installed application upgrade, hardware/SQL test,
  app build, deployment acceptance or commit was performed. Retained binaries do
  not reverse SQL migrations or prove compatibility. Changes await user review.

### 2026-12-04 — Efficiency chunk 4: lightweight database monitoring (uncommitted against `dbcf766`)

- **Approval/scope:** user requested the final efficiency chunk after committing
  chunk 3. Routine monitoring now checks connectivity without repeatedly reading
  migrations. No schema, database data, hardware, acquisition or write-boundary
  changes; no build or commit performed.
- **Implemented:** `infrastructure/database/preflight.py` exposes a distinct
  connectivity-only result and bounded `SELECT DB_NAME()` probe. It verifies the
  configured database identity, closes its cursor/connection, classifies failures
  and returns no raw driver details. Diagnostics/runtime/workflow composition
  inject separate full and lightweight probes; existing callers without a light
  probe retain full checking. No connection opens eagerly during composition.
- **Monitor/UI:** startup and manual rechecks use full schema preflight. Routine
  checks use connectivity only; after any failure, reachable connectivity triggers
  full verification in the same serialized background task before Ready returns.
  An unsuccessful ping does not add another schema query. Snapshots/tooltips keep
  connectivity and last completed schema verification separate. Known schema
  failures survive pings, successful ordinary operations and later network errors.
  Single-flight/coalesced manual checks, newer operation result precedence,
  bounded background execution and nonblocking shutdown remain enforced.
  Authoritative database-operation preflights are unchanged; the indicator is
  advisory, and a ping cannot detect a schema change by itself.
- **Automated verified:** Python 3.11 x86, injected probes/clocks/task runners,
  fake DB-API connections and offscreen Qt. Focused monitor/preflight/settings/
  main-window suite: **172 tests OK**, 5.335 s. Final
  `python -B -m unittest discover -s tests`: **1,050 tests OK, 13 opt-in SQL
  integration skips**, 19.750 s. Nineteen added cases cover lightweight query/
  cleanup/timeouts/errors/identity, composition, full versus light scheduling,
  recovery, schema failure preservation, timestamps, overlapping requests,
  operation races and shutdown. An earlier focused run found the old expectation
  that ordinary operation success could restore Ready without full verification;
  that assertion now follows the approved recovery contract. Eleven changed
  Python files passed syntax compilation without bytecode; `git diff --check`
  passed. No migration files or generated artifacts changed.
- **Documentation:** DATABASE_ARCHITECTURE, PROGRAM_DESIGN, DATABASE_ROADMAP and
  TESTING_AND_RELEASE describe the check boundaries and remaining qualification.
- **Manual verification pending:** controlled SQL startup, authentication/network
  outage and recovery, schema incompatibility, manual recheck, target light/dark
  presentation and close during a probe. No live SQL/hardware, target deployment
  or latency benchmark was performed. All four approved efficiency chunks are
  implemented; deployment acceptance remains pending. Await user direction.

### 2026-12-04 — Efficiency chunk 3: support-log I/O (uncommitted against `ad49588`)

- **Approval/scope:** user requested the next chunk after committing chunk 2.
  Implemented persistent log handles and single-scan size status. Chunk 4
  (lighter database monitoring) was not started. No build/commit requested.
- **Implemented:** `infrastructure/support_log_writer.py` retains the active
  JSONL append handle and still flushes every event. Existing path/size selection
  supplies file identity; a path/date/identity change replaces the handle.
  Rotation and fallback close the previous handle; midnight maintenance closes
  old active handles before compression. Open/write/flush/close errors remain
  isolated, with existing fallback/bounded-memory handling and diagnostic state.
  No batching window, event suppression, raw-data reduction, schema/redaction
  changes, retention-policy changes or automatic deletion were introduced.
- **Lifecycle/export:** `application/support_logging.py` retains handle ownership
  on the logging thread through explicit flush and final close. Bounded shutdown
  does not close a file from the GUI during an in-flight write. If a full queue
  prevents adding STOP, the listener closes after draining. Flush barriers now
  return actual completion/failure rather than merely processing a marker;
  legacy test/adaptor flush methods returning None remain successful. Support
  export in `ilm_app.py` checks the barrier and creates no ZIP on failure/timeout,
  directing the operator to Logging Status and retry. A successful barrier covers
  preceding queued events, not all concurrent/future events or recovery of prior
  memory-only failures. Forced termination/power-loss limits remain unchanged.
- **Status:** total managed-log size is read once per status request. The
  over-limit flag and displayed threshold use that total and the writer's
  actual configured limit. The warning interval remains unchanged; totals are
  not persistently cached, so inactive-file deletion is detected next time.
- **Automated verified:** Python 3.11 x86, temporary directories, fake streams,
  synchronized writers and offscreen Qt. Focused logging/bundle/UI/main-window
  suite: **164 tests OK**, 5.559 s. Full
  `python -B -m unittest discover -s tests`: **1,031 tests OK, 13 SQL integration
  skips**, 19.837 s. Final focused
  `python -B -m unittest tests.test_support_logging tests.test_support_bundle
  tests.test_support_logs_ui`: **40 tests OK**, 0.540 s. Fifteen new cases cover
  one append open/multiple immediately readable events, per-event flush, size/
  date rotation/compression, open/write/flush/close errors, fallback/memory,
  same-thread ownership, blocked/full-queue shutdown, flush failure propagation,
  one size scan with deletion detection, active-file bundle content/hash and
  export rejection on a failed barrier. Existing writer fixtures now close
  persistent resources before temporary-directory cleanup. Initial new-test
  assertions were corrected to retain the expected overflow diagnostic and
  include the fake Logging Status fallback field. Six changed Python modules
  passed syntax compilation without bytecode; documentation references exist;
  `git diff --check` passed.
- **Measured, limited scope:** isolated temporary local-disk benchmark, five
  batches of 200 synthetic events after warm-up: median **1.3901 ms/event** for
  the committed baseline writer versus **0.9435 ms/event** with persistent
  handles, retaining per-event flush. No helper/artifact was left in the repo.
  This does not measure acquisition speed, SQL latency or deployed workstation
  performance, and no real support logs were modified for the benchmark.
- **Documentation:** PROGRAM_DESIGN, SUPPORT_LOGGING and TESTING_AND_RELEASE
  describe ownership, flush/export boundaries and release checks. No generated
  output, database schema/data, hardware commands/timing or monitor code changed.
- **Manual verification pending:** qualify continuous logging, rollover,
  unavailable destinations, support export/status and clean shutdown in the
  packaged target application. No real hardware/SQL operations, target visual
  walkthrough, build or commit performed. **Next:** report chunk 3 implemented
  and wait for user direction before chunk 4.

### 2026-12-03 — Efficiency chunk 2: coordinated CLI metadata (uncommitted against `ef75b80`)

- **Approval/scope:** user requested the next chunk after committing chunk 1.
  Implemented firmware-observation reuse, coordinated connection metadata/IP
  reads and local-first startup. Logging and database-health optimization remain
  chunks 3/4 and were not started. No commit/build was requested for this chunk.
- **Implemented:** `domain/switch_metadata.py` carries independent band/fw
  results. The optional `SantecOpticalSwitch.get_connection_metadata` capability
  reads one fresh IP under the routing lock, then attempts both existing CLI
  queries independently. `application/hardware_connection.py` uses one exclusive
  switch lease on its native executor, releases it before publishing band/fw
  responses, and preserves existing adapters through a standalone-call fallback.
  Actual USB/VISA communication failures retain connection-error handling;
  optional CLI failures preserve the usable USB connection. No command strings,
  framing, timeout/settling constants or routing safety constraints changed.
- **Firmware lifecycle:** existing controllers coordinate request IDs and a
  single-in-flight attempt. Automatic connection notifications coalesce.
  Successful observations and failed attempts are reused for the same verified
  connection/main-board/confirmed physical-switch context; query timestamps are
  retained. Initially unbound observations may bind to the first operator-
  confirmed physical serial. Changing an already-confirmed serial, including
  editing away and back, invalidates reuse. Same-device explicit verification,
  reconnect and explicit firmware refresh also require collection. Failed
  optional queries remain nonblocking without repeated fw on each start;
  recovery from an unset/unavailable IP permits another attempt. Clear/load
  cancel deferred starts/publication binding while connection observations can
  remain visible. Main-board IDs/IPs do not identify a physical switch.
- **Start lifecycle:** `ilm_app.py` performs local validation and operator
  confirmation before requesting CLI checks. A confirmed intent is retained
  across asynchronous callbacks and bound to run/setup, selected plan, operator,
  reference, wavelength/timing and criteria configuration. Reentry does not
  repeat confirmation dialogs; changed context cancels the obsolete start.
  A final pure preflight repeats readiness/reference validation before run
  creation/acquisition. Band mismatch redirection obtains a new start decision;
  manual/default-only confirmations remain. Idle preview yields during deferred
  startup. Fresh start/continue/retest band checks and per-save/retry band checks
  remain intact. Later standalone band checks, explicit refreshes and physical
  routes obtain fresh IPs; no endpoint is cached across those operations.
- **Data:** new runs retain their own immutable bound firmware snapshot with the
  original queried_at_utc. Failed collection does not substitute an older known
  SWITCHES observation. No SQL schema/migration or historical-data edits.
- **Automated verified:** Python 3.11 x86, offscreen Qt, fake devices and memory
  repositories. `python -B -m unittest tests.test_cli_metadata_coordination
  tests.test_switch_firmware tests.test_switch_band tests.test_idle_live
  tests.test_operator_session tests.test_hardware_connection
  tests.test_optical_switch`: **172 tests OK**, 2.684 s. Final
  `python -B -m unittest discover -s tests`: **1,016 tests OK, 13 SQL integration
  skips**, 18.918 s. The new suite adds 22 cases, including independent metadata
  failures, single-IP/native-lease ownership, USB error propagation, stale/cache
  identity handling, suppressed/recovered attempts, joined in-flight requests,
  local rejection/cancellation and an in-memory run creation retaining firmware
  and the current-band write guard. Initial regressions expected standalone
  controller calls/the old start-gate location; assertions were updated to the
  coordinated boundaries. A deferred-resume test found an uninitialized routing
  local, which was corrected before final checks. A new reference fixture also
  required its explicit method argument. Twelve changed/new Python modules
  passed syntax compilation without bytecode; operator-guide HTML tags are
  balanced; new module/test references exist; `git diff --check` passed.
- **Documentation:** PROGRAM_DESIGN, PROJECT_LAYOUT, HARDWARE_ARCHITECTURE,
  DATA_ARCHITECTURE, DATABASE_ARCHITECTURE, TESTING_AND_RELEASE and IL Instructions
  now distinguish reused observations from newly queried data. Firmware details
  explain that reuse retains Queried UTC. No generated artifacts were edited.
- **Manual verification pending:** no real network, hardware, SQL, packaged
  visual walkthrough, build or commit performed. Qualify OSX-150 connection
  collection, repeat start/continue/retest, physical-serial/reconnect invalidation,
  explicit refresh, unset-IP/manual/cancel/recovery paths, source cleanup and
  setup changes during pending checks on representative boards. Inspect traces
  for one IP per combined collection, no unnecessary fw on unchanged starts,
  and fresh IP/band at save attempts and later routing. OSX-100 must send no
  CLI metadata. No acquisition-speed improvement is claimed from fake request
  counts. **Next:** report chunk 2 implemented and wait for user direction before
  chunk 3 (logging overhead and duplicate size scans).

### 2026-12-03 — Efficiency chunk 1: live readings table (uncommitted against `e4b21cb`)

- **Approval/scope:** user approved the four-chunk efficiency proposal and
  explicitly requested only chunk 1, with a report before further work. CLI/IP
  coordination, firmware caching, logging and database-monitor changes remain
  future chunks; none were started here.
- **Implemented:** `ui/reading_table.py` owns immutable display rows, in-place
  cell updates, pending-row bindings, same-run selection by logical channel,
  scroll retention and content-driven column sizing. `ilm_app.py` resolves
  filters/criteria/comparison values and delegates rendering. Repeated
  provisional samples update only the existing pending row (normally no cell
  contents change); no full-table render, reclassification, cell replacement,
  row-count reset or column resize occurs. Channel transitions may change
  filtered membership and perform a full refresh; saves, loads and other
  accepted-data/filter/comparison changes retain their full-refresh boundaries.
  Full refreshes reuse cells, reset obsolete failure brushes, retain same-run
  view state and resize only for changed text/structure. Clear Workspace resets
  row/run bindings. Pending table values remain placeholders, and committed
  values still arrive through the existing acceptance workflow. No acquisition,
  hardware timing, SQL/data schema or persistence-handshake behavior changed.
- **Automated verified:** Python 3.11 x86/offscreen Qt with in-memory runs:
  `python -B -m unittest tests.test_reading_table tests.test_ilm_app
  tests.test_idle_live`: **154 tests OK**, 6.901 s. Full
  `python -B -m unittest discover -s tests`: **994 tests OK, 13 SQL integration
  skips**, 21.017 s. Final focused rendering suite: **7 tests OK**, 0.351 s.
  Coverage includes item/selection/scroll retention, zero rebuild/resize during
  repeated samples, filter transitions, comparisons, MM headers, light/dark
  failure-brush reset, accepted-value publication, unchanged-content sizing and
  clear/new-run invalidation. Four changed/new Python modules passed syntax
  compilation without bytecode; documentation module/test references exist;
  `git diff --check` passed. Optional Black is unavailable and was not installed.
- **Measured, limited scope:** a temporary in-memory benchmark compared the
  committed baseline refresh function with the new pending-row path for 48
  rows, five batches of 50 updates after warm-up. Median table-only time was
  **1.6947 ms/update baseline versus 0.0114 ms/update incremental**. No physical
  acquisition, SQL, visible painting or target-workstation latency was measured.
  An initial benchmark attempt failed decoding Git output with the Windows
  default encoding; explicit UTF-8 corrected it. Initial new-test failures
  exposed out-of-range comparison cells without a comparison and a fixture
  missing its channel-routing notification; both were corrected before the
  passing checks. No benchmark helper/artifact was left in the repository.
- **Documentation:** PROGRAM_DESIGN, PROJECT_LAYOUT and TESTING_AND_RELEASE
  describe the presenter and verification boundaries. No operator action or
  guide change was needed.
- **Manual verification pending:** no real hardware/SQL, packaged build,
  target-display visual walkthrough or commit performed. Qualify live updates,
  accepted writes/retests, filtered/comparison views, scrolling and selection
  in both themes/scaling on the deployed application. **Next:** report chunk 1
  implemented and wait for the user's direction before chunk 2.

### 2026-12-03 — Start-and-save band verification (uncommitted against `9dfa63d`)

- **Approval/evidence:** user approved checking at start/continue/retest and
  once per measurement save attempt, with no polling during live acquisition.
  Read-only inspection of local `light-workbench-2026-12-03-part02.jsonl`
  identified two CLI timeouts for unit 19123/run 2 at 15:11:03 and 15:19:28
  Pacific. Successful preceding reads all reported O band (16 and 264 reads in
  the respective acquisition sessions). This establishes read failures, not a
  confirmed band change or a specific network/device root cause.
- **Implemented:** removed the per-pair check from
  `application/measurement_worker.py`. Existing fresh-start detection and
  worker-side checks after locking the selected sample/before persistence remain,
  including retries with the same UUID and the persistence acknowledgement
  handshake. Live updates, repeat reads, routing and operator waits no longer
  poll the band. SCPI/CLI extra-port handlers propagate band failures through
  normal run cleanup instead of treating them as optical-signal problems.
  `domain/switch_band.py` retains the communication detail and distinguishes
  unreadable-band errors in logs; `ui/switch_band_workflow.py` shows Could not
  verify operating band with the failure detail and explains that the reading
  was not saved. It offers no band write or forced new run for an unreadable
  band. Confirmed mismatches retain their existing resolution choices.
- **Data/safety:** a failed check blocks the save, discards the temporary sample
  and stops acquisition with existing cleanup. Accepted data and immutable run
  band remain intact; continuation needs fresh verification. Default-only/manual
  behavior is unchanged. This is save-time verification; it does not establish
  the band's state throughout an earlier provisional pair or detect transient
  changes that reverse between checks. No hardware commands, transport timeout
  constants, SQL schema/data, or source-settling rules changed.
- **Automated verified:** Python 3.11 x86, fake hardware/offscreen Qt:
  `python -B -m unittest tests.test_switch_band tests.test_measurement_worker
  tests.test_idle_live`: **102 tests OK**, 1.601 s. Final
  `python -B -m unittest discover -s tests`: **987 tests OK, 13 SQL integration
  skips**, 26.875 s. Eight added tests cover zero acquisition polling, exact
  save counts, new/continue/retest detection, timeout/mismatch handling and both
  extra routing paths; existing UUID retry checks remain and assert counts.
  Four changed Python modules passed syntax compilation without bytecode;
  operator-guide HTML tags are balanced and `git diff --check` passed.
- **Documentation/handoff:** updated PROGRAM_DESIGN, HARDWARE_ARCHITECTURE,
  DATA_ARCHITECTURE, TESTING_AND_RELEASE and IL Instructions. Earlier uncommitted
  automatic-preview work is preserved. No real hardware/SQL commands, build,
  commit, generated-artifact edits or target visual walkthrough performed.
  **Manual verification pending:** rebuild when requested, then qualify a real
  dual-register board: no band queries during live updates, one per Write IL/save
  retry, matching-band save, blocked mismatch/timeout with proper cleanup and
  verified continuation, including SCPI/CLI extras. Physical/deployment behavior
  remains unqualified.

### 2026-12-03 — Automatic idle live preview (uncommitted against `9dfa63d`)

- **Approval:** user approved automatic non-recording live IL after connecting
  the ILM and requested continuation after the usage interruption.
- **Implemented:** `application/idle_live.py` schedules one complete pair at a
  time with immutable device/mode/reference/timing context and stale-result
  rejection. `application/hardware_connection.py` performs reads on its existing
  native executor with an exclusive measurement lease. No routing, discovery,
  run creation, measurement persistence, or SQL migration is added.
  `ui/idle_live_workflow.py` and `ilm_app.py` provide the default-on session-only
  Live preview checkbox, LIVE display, dBm without an authorized matching
  session reference, and dB with one. Historical run references and widget
  values cannot authorize live IL; preview never creates a Write IL payload or
  alters accepted data/table rows.
- **Lifecycle:** foreground meter tools, reference calculation, Start Run,
  Connect/Disconnect, local-mode requests and timing edits suspend preview and
  wait asynchronously for pair cleanup/lease release. Modal tools retain that
  pause until closing. Clear/load/device changes discard old results; failed
  file loads resume preview. Errors stop automatic retries and show an explicit
  retry/reconnect message. Main-window close waits for the pending pair before
  disconnecting devices. Existing OP815 source-off/wavelength cleanup is reused;
  no native commands, settling rules, or firmware assumptions changed.
- **Automated verified:** Python 3.11 x86 with offscreen Qt and fake hardware:
  `python -B -m unittest tests.test_idle_live` **23 tests OK**, 0.838 s;
  final `python -B -m unittest discover -s tests` **979 tests OK, 13 SQL
  integration skips**, 27.076 s. Earlier focused manager/connection/window/
  preview run: **188 tests OK**, 9.687 s. Initial continuation work found an
  existing synchronous-close assertion incompatible with asynchronous preview
  cleanup; it now waits for fake-device closure and retains disconnect checks.
  Six changed/new Python modules passed syntax compilation without bytecode;
  operator-guide HTML tags are balanced, new module references exist, and
  `git diff --check` passed. Optional Black is unavailable; not installed.
- **Documentation:** PROGRAM_DESIGN, PROJECT_LAYOUT, HARDWARE_ARCHITECTURE,
  DATA_ARCHITECTURE, TESTING_AND_RELEASE and ILM_READING_GUIDE describe ownership,
  non-recording/reference boundaries, foreground handoff and pending release
  qualification. No generated artifacts or database files were edited.
- **Manual verification pending:** no real hardware/SQL, visual walkthrough,
  packaged/deployment testing, build or commit performed. Next: manually verify
  real OP815 raw/referenced SM/MM display, timing/averaging, checkbox/local-mode
  pause, source-off cleanup, start/reference/tool handoffs, disconnect/reconnect,
  device swap, history/Clear Workspace and close mid-pair. Confirm failures stop
  updates and require explicit retry. Rebuild only when requested; physical
  and target-station behavior remain unqualified.

### 2026-12-01 — OSX-150 CLI firmware metadata (uncommitted against `281dbe7`)

- **Approval / scope:** implemented the approved read-only `fw` collection,
  physical-switch ownership, immutable run snapshots, nullable JSON migration,
  optional failure behavior and current/historical details. No firmware updater,
  new history table, historical import, band-capability inference or COC/analysis
  eligibility change was introduced.
- **Hardware/application:** `hardware/santec_firmware.py` exposes only the fixed
  fw query, using the shared bounded text/status transport extracted to
  `hardware/santec_cli_transport.py`. Band idle behavior/event names are retained;
  firmware handles multiline packet gaps until footer/EOF within its deadline.
  The optical adapter rejects OSX-100 before querying IP/CLI, and the manager uses
  its existing exclusive switch executor/lease. Optional TCP/protocol failure
  preserves the USB connection. `domain/switch_firmware.py` preserves version
  text (including 00.00.00), date-only build, builder, full hash, type, UTC query
  timestamp, source command and original text. Missing optional fields remain
  null; malformed/error/ambiguous responses do not become observations.
- **Identity and persistence:** new `SwitchSpec/Record.cli_firmware` and migration
  `0008_switch_cli_firmware.sql` add `SWITCHES.cli_firmware_json NVARCHAR(MAX) NULL`
  with ISJSON check. SQL/memory identity refresh preserves existing JSON on absent
  collection and leaves notes/SCPI firmware separate. The primary-run coordinator
  copies the same confirmed SwitchSpec observation into new-run hardware JSON,
  explicitly recording unavailable/not_applicable without borrowing an old switch
  value. Old run snapshots survive switch firmware changes and reassignment to
  another main board. No UNITS firmware field was added.
- **UI / async safety:** `application/switch_firmware.py` coordinates fresh reads;
  `ui/switch_firmware.py` adds Tools/Run information Switch Firmware details and
  Refresh Connected Firmware. Viewing/refresh never writes to a repository.
  Current connection/main-board ID, operator-entered physical Switch serial,
  SCPI identity firmware and loaded run snapshot are clearly separate. Reads
  refresh before acquisition and bind to connection/setup identity. Clear/load,
  reconnect, setup changes and close cancel deferred starts; repeated starts do
  not create a requery loop. Firmware failure resumes the normal test workflow.
- **Verification:** final Python 3.11 x86 `-B -m unittest discover -s tests`:
  **924 tests OK / 13 SQL integration cases skipped**, 36.137 s. Firmware tests:
  **25 passed**, 0.473 s. Contract coverage includes memory and fake SQL preservation,
  field/status parsing, multiline frames, OSX-100 exclusion, read-only UI, guarded
  startup, physical-switch moves, latest versus historical data and failed queries.
  Opt-in isolated SQL contracts now check firmware round trips and migration JSON
  constraints. Initial runs identified expected migration/menu assertions and a
  six-field SQL mock row; updated for schema 8. One targeted invocation named a
  nonexistent projection-test module; corrected targets passed (39 tests, 1.064 s).
  Final syntax compilation checked 20 Python files without writing bytecode;
  `git diff --check` passed; migrations 0001-0007 were compared with HEAD unchanged.
  Reviewed offscreen Details with synthetic in-memory data in light/dark modes.
- **Physical/deployment limits:** one approved read-only capture attempt to the
  last-known `192.168.1.148:2323` endpoint timed out during TCP connection, before
  fw could be sent. The supplied screenshot remains the parser fixture basis;
  no actual fw response or hardware behavior was qualified. No live SQL was
  accessed, migration applied, U: files touched, build generated, commit or push
  performed. Documentation/IL Instructions and owning architecture/roadmap/test
  procedures were updated. No generated artifacts were edited.
- **Next / still pending:** apply migration 0008 through the normal administrator
  workflow before using the new app; verify it on the isolated SQL database,
  capture real fw replies for each supported board/firmware, rebuild when requested,
  and manually check correct Switch serial association, both Details scopes,
  Continue Without/query failure, reconnect/startup, firmware update/old-run reload
  and packaged workstation operation. These SQL/hardware/deployment gates are
  unverified; this entry does not declare release acceptance.

### 2026-11-30 — Captured CLI band-reply parsing fix (uncommitted against `92ce107`)

- **Reported/confirmed:** the connected OSX-150 at `192.168.1.148:2323` returned
  `Error: Invalid register address\r\n` followed by `03 FB FF 04` for
  `readreg mems.dband`, and `0\r\n` followed by `03 00 00 04` for
  `readreg mems.band`. The original parser incorrectly decoded the status footer
  as ASCII and did not recognize the exact unsupported-register message. The
  screenshot and local support log agree with a direct read-only capture. The
  first empty PuTTY reply was not reproduced; no speculative retry/write was added.
- **Fix:** `hardware/santec_band.py` separates the observed four-byte status
  footer before strict text decoding, completes bounded reads when the footer
  arrives, handles fragmented packets, and recognizes the exact Invalid register
  address reply as unsupported. A footer alone, unknown binary body, truncated
  frame, nonzero read/write status, generic invalid command or invalid value is
  never accepted as a band. No blanket byte filtering, Telnet negotiation or
  alternate command prefix was introduced. Existing band-change/run guards remain.
- **Physical evidence:** at the user's invitation, one TCP connection queried
  dband once and band twice, then the corrected source client performed three
  fresh detections (each dband + band). All returned the default-only capability
  with boot default 0 / O band and current band unknown. All commands were
  readreg; no band/default/routing changes or reboot were performed. The initial
  sandbox socket attempt failed with WinError 10013; the permitted read-only
  retry outside the sandbox succeeded. This qualifies this board's read format
  and detection only, not its current band or write/boot behavior.
- **Automated evidence:** three captured-response regressions reproduced the
  original failures before the patch. After the fix, full Python 3.11 x86
  `-B -m unittest discover -s tests`: **897 tests OK / 12 SQL integration cases
  skipped**, 16.067 s. Added one further dual-register framed-reply case, then
  all **34 band tests passed**, 0.470 s. Syntax compilation of both changed
  Python files and `git diff --check` passed (Git also emitted its preexisting
  generated migration LF/CRLF advisory; no generated file was edited here).
- **Files/remaining:** changed the existing band client/test file and updated
  HARDWARE_ARCHITECTURE and TESTING_AND_RELEASE plus this record. Preserved all
  unrelated feature/build changes. No SQL/U: access, build, commit or push.
  Next: close/rebuild/reconnect the packaged app to check default-only UI and
  boot confirmation. Physical dual-register detection, actual writes/default
  application/reboot, settling, full acquisition and deployment remain pending.

### 2026-11-30 — OSX-150 operating/boot band workflow (uncommitted against `92ce107`)

- **Approval:** user approved automatic CLI capability detection, explicit manual
  fallback, changes on both board types, and a single immutable band per run;
  explicitly extended approval to editing `mems.dband` with a restart notice and
  optional immediate current-band change. No device reboot or hardware test was
  requested/performed by this implementation.
- **Implemented:** fixed allowlisted band commands in `hardware/santec_band.py`,
  optical-switch adapter methods and exclusive manager operations; domain evidence
  in `domain/switch_band.py`, transient controller in `application/switch_band.py`,
  operator dialogs/panel and main-window mixin in `ui/switch_band*.py`. Normal
  USB/SCPI connection remains available when CLI/register detection fails. Only
  explicit unsupported-register replies allow the default-only interpretation;
  timeouts, generic errors, malformed values and binary reads do not identify a
  board type. Commands follow the user's `readreg`/`writereg` examples with existing
  raw TCP/2323 + CRLF defaults; no `b0` prefix or binary register decoder was guessed.
- **Operator behavior:** assigned/readable IP needs no readiness popup. Unset
  `.99.10`, unavailable IP or CLI failure shows current IP/error and Recheck IP,
  Continue Without, Cancel. Manual selection is explicit and recorded. Old boards
  write the boot default through `mems.band`, require restart/boot confirmation,
  and recommend the newer board version. New boards expose current and default
  independently, verify readback/unchanged other register, warn when reboot would
  revert current band, and offer Change Current Band Too after a default write.
  All writes are blocked during acquisition/reference/leased tools/pending saves.
- **Run/data boundaries:** loaded operating band stays read-only and loading never
  changes hardware. New/continued/retested automatic acquisitions refresh band
  evidence; mismatch offers a new run, restoration, or cancellation. Dual-register
  runs read current band before pairs and before writes, including database retries
  retaining the same UUID. Failure clears temporary data, finishes cleanup, and
  defers resolution until thread completion. Workspace clear/load/reconnect/close
  cancel delayed start callbacks. Defaults and manual selections never claim
  electronically verified current state. The existing run hardware JSON records
  optional `switch.band` evidence and IL_RUNS.operating_band remains authoritative;
  no new tables, migrations or historical backfill. Assignment-wide replacement
  cohorts and fingerprints now include band, excluding opposite-band front/extra
  and verification measurements. Existing saved analyses may become stale and
  should be recalculated; physical mapping history and COC band checks are retained.
- **Verification:** full Python 3.11 x86 `-B -m unittest discover -s tests`:
  **891 tests OK, 12 SQL integration cases skipped**, 32.875 s. The 27 new band
  tests cover fake sockets, both register contracts, writes/readback, manual/IP
  dialogs, stale results, lease release and USB preservation, default/current
  choices, pending-start cancellation, original-run identity, worker mismatch
  cleanup, guarded database retries, JSON evidence and cross-band analysis.
  Earlier targeted regression: 234 tests OK (6.677 s); subsequent full run before
  the final retry regression: 890 OK / 12 skipped (32.480 s). Syntax compilation
  of 14 changed Python files passed using `compile()` without bytecode output;
  final targeted rerun after type-annotation cleanup: 27 tests OK (0.524 s);
  `git diff --check` passed. Reviewed offscreen light/dark panel and readiness/
  change dialogs with a font explicitly registered only in the review process.
- **Documentation:** updated HARDWARE_ARCHITECTURE, PROGRAM_DESIGN,
  DATABASE_ARCHITECTURE, DATA_ARCHITECTURE, PROJECT_LAYOUT, TESTING_AND_RELEASE and
  the root ILM_READING_GUIDE. No generated/build edits, live SQL access, U: access,
  physical hardware commands, build, commit or push performed.
- **Still unverified / next:** physical qualification on both board versions for
  exact framing, raw replies, actual boot/current behavior, optical settling and
  source/reference behavior; then packaged workstation tests of manual fallback,
  default/current changes, reboot/stop/continue mismatch, write retry, band-aware
  analysis and COC, and target display scaling. No invented band-settling delay
  was added. Real hardware/SQL/deployment behavior is pending; this record does
  not establish release acceptance or close those checks.

### 2026-11-23 — Desktop user/station session (uncommitted against `9d36144`)

- **Approved scope / implemented:** mandatory initials and positive station
  confirmation on every normal desktop launch; blank initials, uppercase
  normalization, per-user last-station preference only, and Exit before database
  initialization. Added User > Change User/Station... immediately before Help
  and a current-identity header. `--check-dependencies` remains a standalone
  utility. New model/dialog live in `domain/operator_session.py` and
  `ui/operator_session.py`; `ilm_app.py` composes the session. Constructor
  injection remains optional for existing embedded/test window callers; the
  normal entry point always supplies a confirmed identity.
- **Identity rules:** new hardware/database runs use the session; loaded setup
  fields show original tester/station read-only. Clear Workspace and history
  loads retain the session. Continue/retest mismatch offers New Run, Continue
  Original Run, or Cancel; original run identity is never rewritten by this
  choice. Redirected selected-channel retests retain their selected plan. New
  accepted attempts and analyses use the current user, and reference context,
  void actions, notes/replacement defaults and related logs use that user.
  Existing explicit operator-entry fields in notes/replacement forms remain
  editable. Run station remains the original station on explicit continuation;
  no per-attempt station history or authentication mechanism was added.
- **Busy guards:** acquisition, reference workers, leased hardware tools, pending
  measurements/writes and timing finalization prevent a user/station change;
  Cancel or a workspace becoming busy while the dialog is open preserves the
  session. Device ownership/reference state is retained. No schema migration.
- **Automated evidence:** Python 3.11 x86 `-B -m unittest discover -s tests`:
  **864 tests OK, 12 SQL integration tests skipped**, 24.622 s. New regression
  coverage exercises startup exit/accept, input validation, remembered station,
  menu/change/cancel/busy guards, history and workspace separation, selected
  retest redirection, memory-repository measurement/analysis authors and
  notes/replacement defaults. An intermediate new test expected the shortened
  label "Specific channels"; corrected it to the existing "Specific
  channels/ranges" UI label. Syntax compilation used `compile()` without writing
  bytecode. Reviewed offscreen startup and both-theme dialog/header renders;
  explicitly registering a font in the review process was needed because the
  initial offscreen renders omitted text. This did not change application fonts.
  Final targeted rerun: 28 session/database UI tests passed in 0.938 s;
  `git diff --check` passed.
- **Documentation:** updated PROGRAM_DESIGN, PROJECT_LAYOUT, DATA_ARCHITECTURE,
  DATABASE_ARCHITECTURE, TESTING_AND_RELEASE and ILM_READING_GUIDE. Existing unit
  notes work and generated/build changes were preserved. No live SQL/hardware
  tests, U: access, build, migration, commit or push performed.
- **Pending / next action:** rebuild when requested and manually verify startup,
  last-station confirmation, user changes, cross-user continuation/retest, saved
  run identity/authors, Clear Workspace reference/device retention, and layout at
  target display scaling on a controlled workstation. Real SQL/hardware and
  packaged deployment behavior remain unverified; do not treat this as release
  acceptance.

Entries identify implementation and coverage, not fresh test runs.
Unless explicitly stated, verification here was source/test inspection only;
application tests, SQL connections, builds, hardware, and printer checks were
not performed during Phase 2.

| Date / revision | Change and verification boundary |
| --- | --- |
| 2026-12-03 / uncommitted against `2da0600`, preserving prior connection/wavelength and user build work | **Implemented; physical/packaged workflow verification pending:** approved nonblocking low-loss eligibility and displaced-port inventory. `domain/effective_replacement_analysis.py` accepts finite nonnegative low IL for front readings, extras and verification retests, keeps advisory warnings separate from review issues, prioritizes real upper-limit failures, and rejects invalid newest evidence without favorable fallback. `domain/replacements.py` validates finite/nonnegative input and filters eligible spare evidence before ranking/count limiting. Projected/recorded `unused_physical_ports` retains displaced physical ports and provenance/classification (including numbers below the front-panel boundary); this inventory never changes measurement roles, designates spares, or creates eligible candidate evidence. The result dialog and summary show it separately. Matching post-recording retests remain mandatory for a verified pass/COC. Existing source JSON/fingerprints now include `analysis_rules_version=2`; hydration treats earlier/unversioned analyses as stale, and memory/SQL direct and batch routing writes reject old-rule recommendation links. Old analyses/measurements remain append-only; no SQL migration needed. **Automated verified:** focused projection/core/persistence/batch/memory-UI suite **50 tests OK**, 0.217 s; final Python 3.11 x86 `-B -m unittest discover -s tests`: **956 tests OK, 13 SQL integration skips**, 35.594 s. Synthetic 36-front/37-physical tests cover 26-to-37 advice, failing displaced 26, recording/reload, awaiting retest, low-loss verified composite/COC, stale-rule rejection before SQL inserts, negatives/nonfinite/latest evidence and advisory UI. Initial new fixture failures used a guessed profile key, unhydrated COC source identities and label capitalization; corrected to real profile/UI hydration APIs and actual label text before final passing runs. Ten changed/new Python files passed syntax compilation without bytecode; operator-guide HTML tags and diff whitespace checks passed. Updated PROGRAM_DESIGN, DATA_ARCHITECTURE, DATABASE_ARCHITECTURE, TESTING_AND_RELEASE and IL Instructions. **Read-only production comparison:** loaded unit 19209 Run 2 via the SQL read-session workflow, calculated `recommendations_available`, logical 26 / physical 26 -> 37, improvement 6.5127 dB, unused 26 classified failing, no review issues. Existing analysis IDs 18/17 remained saved and became stale under current rules; no analysis/routing save was called. The initial source diagnostic hit ODBC HY000 after Qt loading; initializing ODBC before Qt allowed the read-only retry, without application/connection-setting changes. This does not qualify target runtime behavior. No production writes, migration, hardware commands, mapped-drive access, build or commit performed. Existing generated artifacts retained. **Next:** rebuild when requested; reload 19209 Run 2 and explicitly rerun Analyze Replacements to append a current snapshot, then manually perform/record the approved external replacement and accept a logical-26 retest before COC. Real SQL write integration remains restricted to the isolated integration DB; physical acquisition, visual scaling and packaged deployment remain unverified. |
| 2026-12-02 / uncommitted against `2da0600`, preserving existing connection-refresh and build work | **Implemented; packaged/physical verification pending:** user approved removing the false wavelength-index warning. `op815_driver.py` no longer compares the DLL index with the position in the application's configured wavelength pair or assumes an upper index bound. Raw wavelength/index/count remain logged; negative indexes or nonpositive counts retain a nonblocking unavailable/invalid-metadata warning. Actual requested/reported wavelength mismatch and unsupported-wavelength blocking are unchanged, as are source selection, timing and IL calculations. `tests/test_op815_driver.py` exercises normal and diagnostic two-wavelength reads with indexes 0/1, 1/2 and observed 3/5 of 7, confirms no false warning, preserves raw metadata and covers unavailable metadata plus existing initial/final mismatch rejection. **Verified:** focused driver suite 16 tests OK (0.013 s); final Python 3.11 x86 `-B -m unittest discover -s tests`: **944 tests OK, 13 SQL integration skips**, 16.995 s. Both changed Python files compiled without writing bytecode; diff whitespace checks passed. Updated HARDWARE_ARCHITECTURE and TESTING_AND_RELEASE. No physical hardware commands, SQL operations, build, commit or generated-file edits performed for this task; pre-existing user build/dist/cache changes retained. **Next:** rebuild when requested and confirm the real ILM logs correct 1310/1550 readbacks and raw index/count without the old mapping warning. Fake tests establish the diagnostic logic only, not vendor indexing semantics or packaged hardware behavior. |
| 2026-12-02 / uncommitted against `2da0600` | **Implemented; physical swap/deployment verification pending:** approved explicit Connect verification and automatic changed-unit workspace reset. `application/hardware_connection.py` probes idle sessions through optional `ConnectionVerifiable`, retires stale sessions before rediscovery, rejects leased-hardware checks and emits confirmed identity before normal status/autofill. `hardware/optical_switch.py` reads only `*IDN?` and `CFG:SWT:END?` using the selected termination; `hardware/power_meter.py` checks current USB serial enumeration and the existing initialized-session wavelength readback. Ambiguous automatic switch candidates require manual VISA selection or removal of other devices; multiple ILMs cannot enter the old console prompt. Unknown adapter verification falls back to a fresh connection; normal workflow leases retain persistent sessions. `ilm_app.py` compares confirmed main-board model/serial with previous connected, loaded and setup identities, reuses Clear Workspace without prompting on a confirmed change, then autofills the new identity/model-specific part lookup and leaves physical switch serial blank. Same-unit verification retains loaded history and matching in-flight lookup; failed discovery retains history but blocks readiness. Connection-bound band/firmware/deferred starts and stale lookup/IP results are invalidated; Start Run/run loading are blocked in flight and active work/pending saves block Connect. User/station/settings and switch-only references are retained; confirmed meter/source loss/change invalidates references. **Automated verification:** final Python 3.11 x86 `-B -m unittest discover -s tests`: **943 tests, OK, 13 SQL integration skips**, 17.559 s; focused `tests.test_connection_refresh tests.test_hardware_connection tests.test_optical_switch tests.test_power_meter`: **71 tests OK**, 0.438 s (19 new regression cases). An intermediate full run failed imports after adding a DeviceInfo annotation without its import; corrected before the passing final runs. Seven changed/new Python files passed syntax compilation without bytecode; operator-guide HTML tags are balanced and `git diff --check` passed. Optional Black is unavailable; no dependency installed. Updated PROGRAM_DESIGN, HARDWARE_ARCHITECTURE, TESTING_AND_RELEASE and IL Instructions. **Not performed:** physical device commands/USB checks, live SQL, mapped-drive access, packaged/UI visual walkthrough, build or commit. No database schema/data changes or generated artifacts. **Next:** rebuild when requested and manually reproduce A unplugged without software disconnect, B attached, Connect Hardware, checking reset/autofill/reference behavior on OSX-100/150 and same-unit/no-device/multiple-device cases. Native enumeration while OP815 is initialized and target-workstation behavior remain unqualified. Internal switch replacement under an unchanged main-board identity is not detectable by this feature. |
| 2026-12-02 / `281dbe7` plus existing uncommitted firmware implementation | **Migration deployed; read-only SQL checks passed:** user explicitly requested applying 0008 to the configured `localhost\\SQLEXPRESS / LWBTestDB`. Windows-authenticated `python -B -m tools.migrate_database --server 'localhost\SQLEXPRESS' --database 'LWBTestDB' --trust-server-certificate --check` validated history and found only 0008 pending; the runner applied 0008 and reported schema 0008. A subsequent check returned current. Read-only catalog queries confirmed `cli_firmware_json` is nullable `NVARCHAR(MAX)` and `CK_SWITCHES_CliFirmwareJson` is enabled and trusted; all 24 switch rows have NULL CLI firmware. Initial sandbox connection failed with Windows security/SSL 08001; approved unrestricted execution succeeded without configuration/encryption changes. An initial supplementary verification command had a PowerShell/Python quoting error before SQL execution; corrected stdin-based verification passed. Only the additive migration and its tracking entry were written; no historical firmware was fabricated or run data rewritten. No integration tests, hardware, build, or commit performed. **Pending:** rebuild when requested, physical fw qualification, isolated SQL integration tests, and packaged-workstation/manual checks; migration deployment alone does not verify the full feature. |
| 2026-11-18 / uncommitted against `9d36144` | **Implemented; real SQL/manual check pending:** Fixed new database runs overwriting existing `UNITS.notes` and `SWITCHES.notes` with NULL: identity refresh in SQL and memory `get_or_create` no longer writes notes (insert of a new record still does). Added `update_unit_notes`/`update_switch_notes`, which lock the row and reject a save when stored text differs from the loaded text (`domain/unit_notes.py` conflict/not-found errors). Added Unit Notes dialog (`ui/unit_notes.py`, `application/unit_notes_workflow.py`): Run information `Unit Notes...` button for the loaded database run, and Tools > Unit Notes... serial lookup that never creates units. Saved notes are read-only; Add Note appends `[YYYY-MM-DD HH:MM] <Added by>` entries; admin mode may rewrite existing text; conflicts reload latest notes and keep the draft. Support log records only serial and changed/unchanged, never note text. **No schema change or migration.** User approved the proposal 2026-11-18 without the replacement-notes paste extra. Updated DATABASE_ARCHITECTURE, PROGRAM_DESIGN, PROJECT_LAYOUT, and IL Instructions. **Automated verified:** new `tests/test_unit_notes.py` plus additions to database UI/repository/menu tests; full Python 3.11 x86 `-B -m unittest discover -s tests`: 848 tests OK, 12 SQL integration cases skipped. First full run failed only the Tools-menu expectation, updated for the approved new entry. `git diff --check` passed. No live SQL queries/writes, hardware, build, or commit performed. **Next:** run SQL integration contract (`LWB_TEST_SQL_CONNECTION_STRING`, isolated DB) to exercise the real row-lock/notes path; manually check the dialog (add, conflict from a second station, admin edit, dark mode) in a rebuilt app; confirm a new run on a unit with notes keeps them. |
| 2026-11-17 / uncommitted against `8d0c9bc` | **Implemented; real SQL/manual qualification pending:** Fixed recommendation-linked replacement batches rejecting their own second insert as stale. SQL and memory repositories now validate all linked source snapshots before the first write, retain transaction-local validated IDs, and continue individual map/candidate/identity/unused-link checks as inserts proceed. SQL source checks hold run and measurement locks through commit; assignment routing remains locked. Stale-source failures preserve the specific underlying reason. No schema migration is required. **Automated verified:** new memory/fake DB-API regression fixture uses 36 logical channels plus four extras and four recommendation links; fresh batches commit, genuinely changed measurement/replacement/spare sources are rejected, and later candidate/insert failures roll back. Full Python 3.11 x86 `-B -m unittest discover -s tests`: 824 tests OK, 12 SQL integration cases skipped, 17.223 s. The initial regression reproduced self-staleness; one test fixture needed resume before writing a new accepted attempt. `git diff --check` passed. No live SQL queries/writes, hardware commands, U: access, build, or commit performed. **Next:** rebuild when requested; manually validate the user's saved unit 19321 / Run 1 (run_id 32, assignment_id 18) using its saved analysis and screenshot. If the original source state is unchanged, queue all four recommendation-linked replacements and save together; reload to verify history/links and then perform the normal verification run. Do not replay physical changes already completed. A real SQL concurrency/integration check and packaged workflow check remain pending. |
| 2026-11-13 / database maintenance at source `0b5730a` plus existing uncommitted work | **Applied and verified:** at the user's explicit request, renamed mislabeled unit `19314` to temporary serial `19314-D` in `localhost\SQLEXPRESS / LWBTestDB`. Stable identifiers remain unit_id=14, assignment_id=14, run_id=28 (Run 1), analysis_id=11. One guarded transaction updated UNITS.main_board_serial, IL_RUNS.measurement_hardware_json `$.switch.serial`, and REPLACEMENT_ANALYSES.result_details_json `$.source_snapshot.switch_serial`. The separate optical-switch record remains switch_id=13/serial `10047`. Preserved 39 measurements, one analysis/two recommendations, one assignment, zero replacements, and one timing session; no run purpose/status or measured values changed. Existing analysis fingerprint was retained, so analysis must be refreshed following the identity correction. A fresh read-only connection confirmed all three corrected identities, retained measurement count, and no remaining UNITS row named `19314`; that serial is now available for the actual unit. Initial sandbox SQL connection required an approved unrestricted Windows-authenticated retry. No application/hardware/U: changes or automated integration tests performed. **Next:** clear/reload any old UI context before testing actual `19314`; rename unit_id=14 from `19314-D` to its verified serial when the user supplies it. |
| 2026-11-13 / uncommitted against `0b5730a` | **Implemented; mapped-drive/manual check pending:** Tools > Lookup Unit Folder opens an asynchronous serial-entry dialog. It prefills currently connected identity only; matching serial/model searches that family, other serials search OSX-100 and OSX-150. Shared `find_unit_folders` directory enumeration supplies actual validated paths, duplicate matches require explicit selection, and File Explorer opens the unit directory rather than a guessed path or Genesis child. Existing part-number lookup still requires one unambiguous match. Cancel/edit/closed-dialog request guards suppress stale launches; dark-mode result lists are styled. Updated PROGRAM_DESIGN, DATA_ARCHITECTURE, and IL Instructions. **Automated verified:** 25 focused tests passed; final Python 3.11 x86 `-B -m unittest discover -s tests`: 814 tests OK, 12 SQL integration cases skipped, 15.502 s. First full run found the menu expectation needed the approved new entry; corrected before the passing run. Read-only guards reject file opens and filesystem mutators; searches used temporary directories and Explorer launches were mocked. `git diff --check` passed. No real U: access/file modification, hardware/SQL connection, build, commit, or push performed. **Next:** manually verify the dialog and Explorer destination on the mapped share in the requested rebuilt distribution; packaged and target-monitor checks remain pending. |
| 2026-11-11 / uncommitted against `5d49728` | **Implemented; manual UI check pending:** Copy Raw Data now prompts for 0-4 decimal places (default 2), rounds the clipboard-only TSV with decimal half-up semantics, preserves fixed trailing zeros, and leaves the clipboard unchanged on Cancel. The pure formatter retains its existing 4-place default for other callers and rejects unsupported precision. The copy still uses all accepted rows regardless of table filter. Updated IL Instructions, PROGRAM_DESIGN, and DATA_ARCHITECTURE. **Automated verified:** Python 3.11 x86 `-B -m unittest discover -s tests`: 805 tests OK, 12 SQL integration cases skipped; targeted raw-export/UI suite: 128 tests OK. No SQL schema/data, hardware, build, or packaged files changed. **Pending:** manually inspect the prompt and clipboard contents in the rebuilt app on a target workstation; build/deploy only when requested. |
| 2026-11-10 / uncommitted against `2aa4967` | **Implemented; physical/print checks pending:** Removed the 48-channel front-panel parser and COC preparation/export ceilings. The positive part-number count now drives a 49-channel database run, full-pass plan, status, and matching COC output. The 48-row model/mode template is expanded only in the output workbook: new rows copy the prior section's styles/height, extend merged return-loss specifications, preserve template drawings, and update print area/pagination. Single-channel selection now follows the part-number/configured count. Updated the operator guide and owning design/data docs. **Automated verified:** Python 3.11 x86 `-B -m unittest discover -s tests`: 801 tests OK, 12 isolated SQL cases skipped. Real-template 49-channel OSX-100 SM and 52-channel OSX-100 MM exports were reopened and checked for channels, IL data, formatting, merges, pagination metadata, and unchanged source templates/drawings. No 250-channel test was added. `git diff --check` passed. **Pending:** physically test the 49-channel OSX-100 run, inspect the generated 49-channel COC in Excel and on the target printer, and rebuild/deploy when requested; no live SQL write, hardware command, printer test, or build was performed here. |
| 2026-11-10 / `2aa4967` plus uncommitted timing implementation | **Migration deployed; read-only SQL verification passed:** user requested applying the new migration to the configured `localhost\SQLEXPRESS / LWBTestDB` using Windows Authentication. `python -B -m tools.migrate_database --server 'localhost\SQLEXPRESS' --database 'LWBTestDB' --trust-server-certificate --check` validated existing checksums and identified only 0007 pending; the same command without `--check` applied 0007 and reported schema 0007. Initial sandbox connection failed with Windows security/SSL error 08001; the approved unrestricted retry succeeded without changing configuration or weakening encryption. Runtime `check_database_preflight` then returned ready/current=7/expected=7. Read-only queries verified migration IDs 1..7, all nine session-table columns, the unique filtered open-session index, the five intended role grants, and a readable summary view. The new table contained zero sessions; all 20 existing runs correctly reported unavailable historical timing. No existing run data was rewritten, synthetic sessions inserted, hardware contacted, integration tests run, build performed, or commit created. Existing user build/dist/cache changes were preserved. **Next:** restart the updated application and manually verify start/stop/continue timing; isolated SQL integration, interruption/retry, and target-workstation verification remain pending. |
| 2026-11-10 / uncommitted against `2aa4967` | **Implemented; SQL/deployment verification pending:** approved durable active-test timing. Migration [0007](infrastructure/database/sql_migrations/0007_run_test_sessions.sql) adds IL_RUN_SESSIONS and vw_RunTimingSummary with application-role permissions. Domain records/summaries, monotonic clocks, coalesced 30-second/post-commit checkpoints, atomic normal final close/status, stale recovery at the last durable checkpoint, partial/legacy quality, frozen final retries, uncertain-start UUID recovery, pairing cleanup, Run information/session history, and numeric run/filtered-assignment report metrics are connected. Summed effort and interval union remain separate; no historical timing is fabricated. See [timing tests](tests/test_run_sessions.py), [fake SQL rollback tests](tests/test_run_session_sql.py), DATABASE_ARCHITECTURE, DATA_ARCHITECTURE, and TESTING_AND_RELEASE. **Automated Verified:** final `python -B -m unittest discover -s tests`: 798 tests, OK, 12 SQL-dependent cases skipped, 15.192 s (Python 3.11 x86). An initial suite found the two old schema-version assertions; these now expect 0007, and integration schema/view counts were updated. Sixteen changed/new Python modules passed syntax compilation with temporary caches outside the repository; HTML structure, migration discovery/batch parsing, and diff checks passed. Prior migration content and canonical checksums match HEAD; an initial raw-byte comparison encountered checkout CRLF versus Git LF, so the audit used the migration runner's normalized text/checksums. Optional Black was unavailable; no dependency was installed. **Not performed:** live SQL migration/integration, hardware or mapped-drive access, physical/target UI walkthrough, build, commit. **Next:** apply 0007 to the intended database with administrator tooling, run isolated integration checks, then manually exercise stop/continue/restart, outage/retry and controlled interruption, session history/report exports, station ownership, and light/dark layouts before deployment. |
| 2026-11-10 / uncommitted against `02ec8f8` | **Implemented; mapped-drive verification pending:** approved model-aware, strictly read-only part lookup. Shared parent configuration and exporter root resolution now cover automatic/manual lookup, opening the model directory (shared parent when unknown), and COC missing-part fallback. Loaded-run/COC identity is independent of unrelated connected hardware; unknown models require one match across both accessible directories. Duplicate, unavailable, and model-inconsistent results are rejected; background results are guarded by request, serial, and model. Legacy explicit-root calls remain supported. See [PROGRAM_DESIGN](docs/PROGRAM_DESIGN.md), [DATA_ARCHITECTURE](docs/DATA_ARCHITECTURE.md#read-only-product-log-lookup), and [lookup regression tests](tests/test_model_part_number_lookup.py). **Automated Verified:** `python -B -m unittest discover -s tests`: 769 tests, OK, 10 SQL-dependent cases skipped (Python 3.11 x86; no SQL integration configured). Targeted lookup/controller/COC/UI suite passed 150 tests before the final COC fallback test; the full suite includes that additional test. Its initial fixture referenced nonexistent `ready_for_export`; corrected to `eligible`, then the isolated test and full suite passed. Eight changed Python files passed `py_compile` with temporary caches outside the repository; guide HTML structure, lookup mutation-call audit, and `git diff --check` passed. Filesystem-mutation/file-open guards and unchanged temporary-folder contents verify the read-only lookup boundary. No U: access, hardware/SQL connections, build, or commit performed. Existing guide/handoff edits preserved. **Next:** verify OSX-100 SM/MM and OSX-150 lookups on the actual mapped share; rebuild only when requested. |
| 2026-11-04 / uncommitted against `02ec8f8` | **Implemented (documentation only):** updated [IL Instructions](ILM_READING_GUIDE.html) against current source: database health/purpose, timing and scheduled dBm averaging, persistence acknowledgement, independent extra-only and SCPI/CLI/IP workflows, assignment-scoped analysis history, replacement recording/verification, voiding/new pairings, and automatic unlimited multi-run COC/latest-whole-pair selection. Clarified the existing stricter COC boundary without changing policy or code. **Document checks passed:** balanced HTML, 14 numbered sections plus quick checklist, seven rectangular tables, 12 UI labels checked against source, obsolete procedure removal, unchanged CSS, and `git diff --check`. No application tests, hardware/SQL operations, acceptance tests, browser-rendering review, or build performed. **Manual Verification Pending:** operator walkthrough in the installed build; packaged guide refresh requires the normal requested rebuild. Only the root guide and this handoff changed. |
| 2026-11-03 / `11a0068` | **Implemented:** governance Phase 1 added AGENTS.md and updated docs/README.md. Guidance and links inspected during this review; application behavior was outside its scope. |
| 2026-11-02 / `de87dda` | **Implemented; Manual Verification Pending:** scheduled 1-3 power samples and arithmetic mean, timing configuration, raw trace evidence, and saved-profile use. Coverage exists in [timing tests](tests/test_measurement_timing.py), [OP815 tests](tests/test_op815_driver.py), and [UI tests](tests/test_ilm_app.py); not rerun here. |
| 2026-11-02 / `4c80fac` | **Implemented; Manual Verification Pending:** CLI unassigned-IP warning/recheck and OSX-150 CLI default. [Worker tests](tests/test_measurement_worker.py) and [settings tests](tests/test_limit_profile_repository.py) cover seams; actual firmware/network behavior still needs qualification. |
| 2026-10-30 / `509b811`, `983481f` | **Implemented; Manual Verification Pending:** background database health/Clear Workspace and ILM remote/local control, respectively. See [health tests](tests/test_database_health_monitor.py) and [hardware-manager tests](tests/test_hardware_connection.py); target startup and device transitions not retested here. |
| 2026-10-30 / `9d7f527` | **Implemented:** load-stage instrumentation, bounded read sessions/bulk retrieval, immutable loaded context, and query-free automatic UI publication. [Load tests](tests/test_database_primary_workflow.py) and [UI load tests](tests/test_database_primary_ui.py) exist; historical benchmark evidence is scoped below. No universal speedup or cold-start reliability claim is inferred. |
| 2026-10-29/30 / `34ed981`, `87b6b41` | **Implemented; Manual Verification Pending:** explicit SQL-password runtime authentication, then packaging exclusion/rejection of private Visual C++ runtimes. See [connection tests](tests/test_database_connection.py), [build script](build_windows.ps1), [release verifier](verify_release.ps1), and TESTING_AND_RELEASE. |
| 2026-10-28/29 / `18737d1`, `616e84c`, `e0fe5f6` | **Implemented; Manual Verification Pending:** assignment-wide iterative analysis/voiding, authoritative channel roles, and logical-only `CLOSe?` contract. Migrations 0005/0006, [analysis tests](tests/test_effective_replacement_analysis.py), and [switch tests](tests/test_optical_switch.py) support source inspection; representative hardware acceptance remains pending. |

Historical evidence retained with its limits:

- **Reported Automated Verified, historical:** `c985f34` (2026-10-06) introduced
  the old handoff's `python -m unittest discover -s tests`: **342 tests passed**
  statement. That handoff also reported `python -m compileall -q -f .` passed
  and a successful PyInstaller build. These are inherited reports, not raw
  execution logs or current-baseline results; the old header's 2026-10-13 review
  date does not make the count current.
  The old handoff also reports a real-template COC round-trip smoke check;
  target-printer review remained pending, and no execution artifact is linked.
- **Unverified historical audit report:** **748 passing tests and 10 skips**
  was supplied as previous-audit context. No supporting result or introducing
  change was found in the searched repository Markdown/text/log records or their
  Git history. Do not cite it as current verification or infer why tests skipped;
  rerun the appropriate suite when verification is requested.
- **Historical benchmark observation:** the artifacts committed in `9d7f527`,
  [baseline](build/database-run-load-baseline-99190-run1.json) and
  [Phase 2](build/database-run-load-phase2-99190-run1.json), report 20 connections/
  19 transactions versus 1/1 per load for unit 99190, run 1. Their workflow
  durations are source-tree samples, not packaged remote-station UI latency.
  Preserve these as historical evidence; use the documented benchmark and
  station logs for new comparisons.
- **Reported Manually Verified, limited historical scope:** the DLL reference
  records one OP815-described device (USB serial 00016582, firmware 202) returning
  diagnostics and closing cleanly, with the module-ID ambiguity in LWB-HW-001.
  No date/revision-bound qualification of the present feature set follows.
- **Superseded:** desktop CSV/JSON as the new-run write path, session-only database
  analysis, the eight-table/two-view schema summary, SCPI as the new-settings
  default, a configurable 64-port probe ceiling, and the unfinished-refactor
  narrative. Current source uses SQL-primary persistence, eleven tables/five views,
  persisted analyses, a CLI default, and a fixed internal 512 guard. The guard
  is not installed capacity. Legacy format details remain in DATA_ARCHITECTURE.

Phase 2 implementation record (2026-11-03, uncommitted against `11a0068`):

- **Implemented:** replaced the mixed-age handoff with these six sections,
  source-backed baseline, stable unresolved-item IDs, verification boundaries,
  compact implementation history, and the reusable template below.
- **Verification:** all 55 local Markdown links resolve, including the two
  section anchors; the six required sections and template fences were checked.
  Claims were reviewed against source/migrations/Git; `git diff --check` passed
  and Git status confirmed only this file changed. Application tests were not
  run for this documentation-only task; no runtime acceptance is claimed.
- **Remaining:** unresolved items/manual checks above. Phase 3 was not started.

## Handoff Record Template

Use this compact format for meaningful future tasks; link to owning documents
instead of repeating architecture. Update existing issue IDs when applicable.

```text
Date / task / approval basis:
Source revision / branch / application version:
Status: Implemented | Automated Verified | Manual Verification Pending |
        Manually Verified | Blocked | Superseded (combine when appropriate)
Change and affected files:
Evidence: exact commands/results, failures/skips, environment, artifact links;
          distinguish source inspection, execution, and inference.
Manual checks: performed (scope/result) / pending / not applicable, with reason.
Issues/decisions: stable IDs, observed versus expected, unresolved assumptions.
Remaining work / dependency / next authorized action:
Commit: hash if committed; otherwise uncommitted.
```
