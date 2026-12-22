# Hardware Architecture

## Hardware ports

Application workflows should depend on capability contracts in
`hardware/interfaces.py`:

- `PowerMeter`: connects, reads both wavelengths, reads reference values, and
  closes.
- `RemoteControllable`: optional capability for a connected meter that can
  switch between application remote control and front-panel local control
  without closing its session.
- `LaserSource`: connects, selects wavelength, enables/disables output, and
  closes.
- `OpticalSwitch`: connects, reports configured logical channels, selects a
  logical channel, and closes.
- `DirectPhysicalPortRouter`: optional engineering capability that routes a
  validated physical port without treating it as a configured logical channel.

The current `SantecPowerMeter` and `SantecOpticalSwitch` classes are adapters for these
capabilities. The application should not import `OP815`, `pyvisa`, `ctypes`,
or vendor-specific SCPI details in its domain or UI code.

`hardware/factory.py` is the composition boundary for selecting concrete
adapters. UI workflows request capabilities from the factory instead of
constructing vendor adapters independently. Its default factories import the
OP815 and Santec OSX-100/OSX-150 implementations only when a real hardware object is created,
so importing the contracts and running hardware-free tests does not require an
active vendor session.

`hardware/power_meter.py` contains the integrated Santec OP815 adapter and the
hardware-free simulated meter. The vendor DLL wrapper remains in
`op815_driver.py`. `hardware/optical_switch.py` contains the Santec switch
identity parser and capability-profile registry. The verified OSX-100 and
OSX-150 profiles currently use the same PyVISA/SCPI commands, but remain
separate so a future model-specific command change is isolated. The legacy
`SANTEC,OSX,<serial>,<firmware>` identity is accepted as OSX-100 only when all
identity fields are present and is shown as a legacy-generic warning. Explicit
unsupported or malformed identities are rejected. The root `power_meter.py`
and `osx150_driver.py` modules are compatibility facades.

The complete OP815M.dll inventory, verified exports, diagnostic candidates, and
functions prohibited in production measurements are maintained in
[`ILM_DLL_FUNCTION_REFERENCE.md`](ILM_DLL_FUNCTION_REFERENCE.md). Future DLL
changes must follow that document before adding bindings.

The Santec optical-switch adapter tries addresses in a bounded order: the optional manual
address, a separately stored last-known automatic address, then resources from
`list_resources("USB?*::INSTR")` filtered to Santec's USB VID/PID. Automatic
discovery currently accepts vendor ID `0x2428` with either the OSX-100 product
ID `0xD003` or the OSX-150 product ID `0xD00D`. VISA fields are parsed
structurally so a serial number cannot create a false product-ID match. This
avoids the backend failure seen with broad, all-interface VISA enumeration.
Automatic success updates only the last-known setting; it never overwrites the
operator's manual address.

Explicit Connect actions verify existing sessions on the hardware manager's
owner thread. The Santec switch refreshes `*IDN?` and `CFG:SWT:END?` using the
selected termination, without routing. The ILM adapter enumerates current USB
serials and calls the existing `GetWavelength` wrapper on its initialized
session; it does not acquire power or change source, wavelength, or remote mode.
A failed check closes the stale session before normal rediscovery. An adapter
without the optional `ConnectionVerifiable` capability is reconnected rather
than trusted from cached identity. Ordinary workflow lease acquisition retains
its persistent-session behavior and does not perform these additional probes.
Ambiguous automatic switch candidates require the existing manual VISA-address
setting or removal of the other devices; multiple ILMs require only the intended
ILM to remain connected, instead of opening a console selection prompt.

The manager publishes a confirmed identity before its normal connected-status
event, allowing the UI to unload a different unit before autofill. A failed
rediscovery leaves hardware unavailable and keeps historical data for review.
Verification is rejected while any hardware workflow owns a lease. Physical
unplug/swap behavior, USB enumeration on an initialized OP815 session, and
packaged workstation operation still require manual qualification; fake tests
do not establish those device/driver behaviors.

The product ID only identifies a discovery candidate. For each candidate, the
adapter opens a fresh session and probes only `*IDN?`
with LF, then CRLF if needed. A supported identity selects the session ending.
It then queries `CFG:SWT:END?` and requires a positive configured channel count
before the switch is considered ready. `CLOSe?` is not used during connection;
after `CLOSe <channel>`, it reports the active logical channel and confirms that
the requested logical route became active. It does not report or verify the
underlying physical mapping. A zero count, SCPI error, timeout, or nonnumeric response retains the
known model, serial, firmware, address, ending, command, and response in
transient diagnostics while safely closing the session and blocking routing.
These details are hardware status only and do not alter persisted run data or
measurement timing.

Normal switch VISA failures are classified at the hardware boundary before
they reach the workflow UI. Connection-lost, resource-not-found, timeout,
invalid-session, busy/locked, invalid-resource, system-level, low-level I/O,
and unknown conditions retain their VISA status name and numeric code. The
operator message identifies the failed operation and gives recovery guidance;
generic system errors state that disconnection is possible rather than
claiming it as fact. The original exception and classification are also sent
to the support trace. A communication failure marks the managed switch as
errored and requires an explicit reconnect; it never automatically resumes a
route or measurement.

The switch profiles also expose the optional LAN address query
`:SYSTem:COMMunicate:LAN:ADDRess?`. `Tools > Get IP...` uses the already-connected
persistent switch session and the same selected LF/CRLF termination. The adapter
strips normal SCPI quoting, validates IPv4 or IPv6 syntax with the standard
library, and rejects empty, malformed, or unspecified addresses. The query does
not route a channel, change a mapping, connect automatically, or write run data.
Transport failures use the existing VISA classification; a firmware-level SCPI
rejection or invalid address is reported as an unsupported/invalid IP response
without claiming that the switch was physically disconnected.

## Logical routing and direct physical-port routing

Normal channels `1..N`, where `N` is parsed from the unit part number, continue
to use USB/VISA `CLOSe <logical channel>`, the existing 250 ms switch-settling
delay, and `CLOSe?` logical-channel confirmation. The adapter returns a typed
result containing requested and reported logical channels; a mismatch blocks
measurement. The documented physical port comes from the assignment's
effective channel map, not from switch readback. A larger `CFG:SWT:END?` result
does not expand the normal pass beyond `N`.

The administrator-selected extra-channel method is fixed for a run. The OSX-150
default is `cli_direct`; an administrator may explicitly select `scpi_mapped`
when extras are registered in the module map. SCPI mode treats
`CFG:SWT:END?` as the known configured logical endpoint `M`. If `M > N`, it offers exactly `N + 1..M`, routes each
candidate through the same verified `set_channel()` SCPI path, and completes
automatically at `M`. The requested configured extra channel is retained as the
physical candidate identity, while `CLOSe?` confirms only the same logical
target. `M = N` means no SCPI extras are configured; `M < N`
is a blocking configuration mismatch. Operators must temporarily configure
the extra mappings outside Light Workbench; the application does not edit the
module map.

The Hardware test setup `Channel mode` also provides `Extra channels only`.
This mode is independent of a completed front-panel pass, uses the part-number
count as its boundary, and begins at `N + 1`. It supports a new database run or
continuation of a stopped/incomplete extra-only run. New runs use the current
Admin Config routing method; continuations use the saved method in run metadata.
The mode is available only for OSX-150 and is stored as the stable metadata
value `extra_channels_only`.

The administrator-only `cli_direct` method uses the separate
`set_physical_port()` capability. The adapter first obtains the
already-connected switch's configured IP through the existing LAN query, then
`hardware/santec_cli.py` opens only that address
on named TCP port 2323 and sends exactly:

```text
b0 writereg mems.ch <physical port>\r\n
```

It does not scan the network, accept arbitrary commands, edit permanent
mapping, or call `CLOSe?` as a direct-port readback. The route is sent only
after the connection's CLI board layout confirms a single board (see
"OSX-150 CLI board layout and multi-board units"). The raw-TCP default uses
CRLF, a 2.0 s connection timeout, a 1.0 s initial response timeout, a 100 ms
post-byte idle timeout, and a 4096 byte response limit. The initial timeout
means no response arrived. Once any bytes arrive, the idle timeout completes
the bounded frame and is not itself a failure. Recognized success is
`acknowledged`; configured readback can produce `verified`, but no readback
command is enabled by default. Unknown text and binary responses are
`unverified` and require explicit operator confirmation. Binary responses are
retained as uppercase hexadecimal (for example `03 00 00 04`) for the
operator and support log. CLI errors, refused connections, socket errors, and
initial response timeouts are `failed` and cannot produce an accepted
measurement for that attempt.

These transport defaults and acknowledgement patterns have automated socket-
seam coverage but still require validation against each supported OSX firmware.
The profile has an isolated optional readback-command setting for future use;
no command has been guessed. USB/VISA and TCP routes share the connection
manager's single hardware executor and the adapter's routing lock, so they
cannot overlap.

Before CLI extra-channel testing begins, the worker performs a readiness query
through that same connected switch lease. The exact vendor sentinel
`192.168.99.10` means that the operator must assign the switch IP and choose
`Recheck IP`; a LAN-query failure uses the same retry/stop prompt. A valid
different IP continues without an additional network probe. The readiness
check never caches an address, and `set_physical_port()` still queries the
current IP immediately before every actual CLI route.

Replacement recording is not a routing operation. The SQL-backed replacement
editor reads the current effective assignment map from the database and records
operator-supplied documentation only after explicit physical-completion
confirmation. It does not call `CLOSe`, `CLOSe?`, the CLI tunnel, VISA, or any
other switch command, and it does not claim that the external mapping was
verified.

Unknown physical capacity applies only to CLI mode and is handled
by operator-confirmed sequential discovery. The worker begins at `N + 1`; a
command or provisional reading alone
does not prove that a port exists. Write IL and Continue confirms and stores a
candidate. Retry reroutes the same candidate without saving. No More Physical
Ports records the operator-reported endpoint; Stop Extra Testing ends without
inferring capacity. Both discard the current provisional candidate. An internal
hard stop at physical port 512 prevents unbounded register writes. It is not
operator- or administrator-configurable and is never treated as installed
capacity; reaching it requires engineering review.

There is no automatic fallback between SCPI and CLI extra-port routing. Both
methods share the measurement, validation, persistence, and replacement-analysis
pipeline. Extra-port CLI routing and the independent OSX-150 band workflow below
use TCP port 2323; choosing manual band selection does not change extra routing.

## OSX-150 current and boot-default band

The bounded text/status transport shared by band and firmware queries is
`hardware/santec_cli_transport.py`. Fixed commands remain in their adapters;
physical-port routing keeps its separate existing implementation.

The approved board contract distinguishes a default-only board (`mems.band`
changes the band used after boot) and a dual-register board (`mems.band` is
current, `mems.dband` is the boot default). Zero means O band; one means C band.
`hardware/santec_band.py` permits only `readreg mems.band`, `readreg mems.dband`
and corresponding `writereg <register> <0|1>` commands. It uses the existing raw
TCP/2323, CRLF and bounded timeout/size settings. It does not guess a `b0` prefix
or use physical-port acknowledgement bytes as register values. Strict text
read parsing accepts a lone 0/1, optionally an echoed command or an explicit
`<register> = <value>`/`<register>: <value>` line. Physical read-only checks on
2026-11-30 captured an additional four-byte footer: `03 00 00 04` after a valid
`0\r\n`, and `03 FB FF 04` after `Error: Invalid register address\r\n`.
The band client separates this `03 <two status bytes> 04` footer before ASCII
decoding and completes a read when the footer arrives, including fragmented
packets. Nonzero status cannot qualify a band or a successful write. The exact
Invalid register address reply identifies an unsupported register; generic
invalid values/commands do not. Unknown binary payloads and truncated frames
remain errors; bytes are not discarded wholesale and a footer alone is never
interpreted as a band value. Other formats still require qualification.

Detection first reads `mems.dband`. Only an explicit unsupported/unrecognized
register response permits trying the default-only interpretation of `mems.band`.
A timeout, generic command error, binary read response, or invalid value does
not identify an older board. Dual-register detection requires both valid reads.
Each standalone operation obtains the current IP through the connected USB/VISA session;
combined band/firmware metadata collection shares one fresh IP for that single
operation, without caching an endpoint for later saves or routes. Operations
hold the manager's exclusive switch lease and adapter routing lock, and execute
away from the GUI thread. TCP/register failures preserve an otherwise usable
USB connection; actual USB/VISA transport failures retain existing handling.

After OSX-150 connection, automatic detection runs independently of extra-port
routing mode. An assigned, readable endpoint produces no readiness popup. An
IPv4 address ending `.99.10`, an unavailable IP, or failed CLI detection shows
the actual IP (or Unavailable) and specific error with Recheck IP, Continue
Without, and Cancel. Recheck performs fresh queries. Continue Without explicitly
selects manual O/C entry; Cancel leaves the USB connection available and does
not start testing. OSX-100 retains manual band selection.

Band writes are operator-initiated and blocked during acquisition, reference
work, leased hardware tools and pending persistence. Current-band writes require
dual-register capability and readback; the default must remain unchanged.
Boot-default writes use `mems.dband` on dual boards and `mems.band` on older
boards, verify the new default and require the current register to stay unchanged.
Dual-board default changes offer Change Current Band Too as a separate explicit
write. Older-board writes explain Restart required and recommend the newer board
version. The application never reboots the device or claims a default-only
register is current-band readback; the operator confirms boot state before a run.

Every new acquisition/continuation/retest refreshes automatic band evidence.
The run band remains fixed. A mismatch offers Start New Run, Change Back to Run
Band, or Cancel. During automatic-readback runs, band verification occurs once
after locking the operator-selected pair and immediately before requesting its
save, including each database retry using the same pending UUID. Live updates,
repeated measurements, channel changes and operator waits perform no band
queries. This verifies the band at acceptance time, not throughout acquisition;
a change that reverses between checks is not detected.
A failed save-time check discards the provisional sample and stops with normal
cleanup, including during SCPI/CLI extra-port testing. After worker cleanup, a
confirmed opposite band offers mismatch resolution. An unreadable band instead
shows Could not verify operating band, explains that the reading was not saved,
and includes the communication error; it does not offer a hardware band write
or require a new run. Accepted data remains saved and continuation requires
fresh verification. Manual and confirmed-boot runs
cannot electronically detect external changes; their evidence is labeled as
such. Band changes clear temporary readings, preserve accepted data and session
references, and never change wavelength mode, channel maps or criteria.

Read-only detection of the connected default-only board succeeded three times
after the footer/parser fix (boot default 0 / O band). This does not establish
its currently active band, write behavior, or support on every firmware.
Dual-register physical responses, band writes, optical settling after changes,
boot behavior and deployed continuation still require qualification. No new
settling delay or reference dependency is assumed.

## OSX-150 CLI firmware information

`hardware/santec_firmware.py` sends only `fw` to an already-connected OSX-150's
freshly queried IP. The adapter rejects OSX-100 before any IP/CLI query. The
manager serializes firmware collection with band/routing operations under the
same exclusive switch lease. Unsupported CLI/TCP failures preserve an otherwise
usable USB session. No updater, default change or routing command is involved.
This query is independent of mems.band/dband capability and extra-port method.

The reply parser recognizes Version, Built on, Built by, Hash and FW type. It
preserves zero versions, full hashes, date-only build dates and original text
(excluding the binary status footer); it invents no build timezone. Missing
optional fields are null; missing/ambiguous version, error replies, nonzero
status, binary payloads or truncated frames are unavailable observations.
Multiline firmware reads wait through short packet gaps for a footer or peer
EOF within the existing absolute response deadline. They do not finish at the
first newline. Band idle-completion behavior remains unchanged.

Connection-time observations are reusable for the verified connection and
confirmed setup. Starts/continuations/retests reuse the successful observation
or failed attempt rather than sending fw again. The original queried_at_utc
stays unchanged. An initially blank physical serial can bind to its first
operator confirmation; changing an already-confirmed serial requires another
observation. A user edit away and back invalidates the confirmed observation.
Reconnect/explicit connection verification and Refresh Connected Firmware
invalidate reuse; query failures remain nonblocking and do not substitute an
older known observation. An assigned IP after an unset/unavailable address
permits one recovery attempt. Clear/load/close cancel deferred starts and
run-publication binding; an unchanged connection observation can remain visible.
Main-board ID and IP never identify the physical switch automatically.

The optional get_connection_metadata adapter capability reads one fresh IP,
then independently attempts band detection and fw under the routing lock. The
manager holds one switch lease and releases it before publishing either result.
A fw failure cannot discard valid band evidence, and a band CLI failure need
not discard valid fw. Actual USB/VISA transport failures retain connection-error
handling. Explicit standalone refreshes, save-time verification and later
physical-port routes still query fresh IPs. Duplicate automatic connection
notifications coalesce; there is no periodic firmware polling or global IP cache.
Start Run completes local validation/confirmation before requesting CLI work,
then revalidates before persistence/acquisition. Deferred starts are bound to
setup/reference/configuration state and cancel if that state changes.
Database ownership/snapshots are described in DATABASE_ARCHITECTURE. Version or
FW type does not infer band capability or change COC/analysis eligibility.

The supplied fw screenshot is the parser fixture basis. A read-only capture
attempt at the last-known endpoint on 2026-12-01 timed out; real multiline fw
framing, supported firmware variants and packaged operation remain unverified.

## OSX-150 CLI board layout and multi-board units

Some OSX-150 units contain several CLI boards: for example a mechanical OPTx
main selector at `b0` feeding several MEMSx switches. Unit 19259 (288 channels)
is one such unit. `hardware/santec_boards.py` sends only the read-only `boards`
command over the same bounded text/status transport. `domain/switch_boards.py`
strictly parses the captured reply shape, one JSON object mapping each board
to `"<board serial>, <board type>"`, for example
`{"b0":"12345, OPTx","b1":"10063, MEMSx"}`. Any other shape, a duplicate
board, or a nonzero status is rejected. Unknown board types are kept, and no
capability is inferred from them. Board serials identify the electronics only;
they are never physical switch serials.

The adapter reads the layout at most once per verified connection. Connect,
connection verification and close discard it, and a failed read is not cached.
Its use is limited to safety gates:

- **Multi-board layout:** the unprefixed CLI band reads and writes, `fw` and
  the `b0 writereg mems.ch` direct-port route are not sent. Connection
  metadata reports band and firmware unavailable with the reason, so the
  operator selects the band manually. Before this change, the unprefixed `fw`
  on unit 19259 answered from different boards on different runs: 6 runs
  recorded `motor_xcs` and run 8 recorded `mems_rsc_base`. Its recorded firmware
  and band evidence therefore cannot be attributed to a board.
- **Unreadable layout:** band and firmware reads keep their existing
  single-switch behavior. Band writes and direct-port routes are refused until
  a single-board layout is confirmed, so a write never reaches an unknown board.
- **Confirmed single-board layout:** existing behavior is unchanged, and the
  commands remain unprefixed. Which board a single-board unit should name is
  still to be captured.

The measurement worker checks the layout after CLI IP readiness and before
offering the CLI-direct extra-port phase. On a multi-board or unreadable
layout, a full pass emits `NOT_OFFERED` with reason `multi_board_unit` or
`board_layout_unavailable`, and an `Extra channels only` run fails with the
explanation before any route. The adapter's route refusal remains as a second
safety layer. Board-addressed per-switch band and extra-port support is not
implemented.

**Switch Setup board scan (Stage 2b).** `scan_switch_boards()` re-reads `boards`
(replacing the cached layout) and then sends `b<N> fw` only to MEMSx boards named
by that scan, matching the captured `b1 fw` / `b4 fw` replies; their reply
format is the existing fw parser's. No OPTx `fw` reply has been captured, so the
main selector's firmware is not read. A per-board fw failure is reported for
that board and does not fail the scan. The scan is non-raising (except
USB/VISA failures while reading the IP) and runs on the hardware executor via
`HardwareConnectionManager.request_switch_board_scan`, which emits
`switch_board_scan_finished`. It sends no band, write or route command.

**Per-switch band reads (Stage 2c).** `SantecBandClient.read/detect` take an
optional board number and then send `b<N> readreg mems.dband|mems.band`, the
captured form (`b1 readreg mems.band` -> `0`, `b0`/`b1 readreg mems.dband` ->
`Error: Invalid register address`). The adapter's `get_board_band_states`
reads only MEMSx boards named by the latest `boards` scan (b0/OPTx and
unscanned boards get a per-board error and no command) and never raises per
board; `read_board_current_band(N)` is the save-time readback. Neither is in
the manager's `_mark_failed` path. Board-prefixed band *writes* are not
offered: no `mems.band` write reply has been captured. Regular multi-switch
runs route customer channels with global SCPI `CLOSe <channel>` and logical
`CLOSe?` confirmation (the same `set_channel` path as single-switch units);
they never use CLI routing. CLI routing behind the main selector
(`b0 writereg mot.gotoch <output>`, then `bN writereg mems.ch <local>`, user
decision D8) is for multi-board extra-port tests only. `set_physical_port`
still refuses multi-board units; the Stage 3a primitive is
`SantecOpticalSwitch.route_board_port(selector_output, board, local_port,
ceiling)` -> `SantecCliRouter.route_board`, which sends both writes on one
connection, only to a MEMSx board in the latest scan, board >= 1, local port
within the 512 hard stop (the caller refuses customer-range local ports). The
user reports (2026-12-21) that **neither write returns any output**: silence is
"sent, unverified", a recognised error reply fails the route, and the result is
never verified. User decisions (2026-12-21): **D13** no fixed motor wait, only
the existing 0.25 s settle; readings stay provisional until the operator
accepts them. **D14** a later SCPI `CLOSe <channel>` restores both the selector
and the board, so regular runs need no restore step. **D15** multi-board extras
are CLI only (the SCPI-mapped method is refused on these units). **D16** a
replacement on a multi-board unit is remapped outside Light Workbench, as on
single-board units; the app only records it. Readback of either position is
not known to exist.

**Multi-board extras test (Stage 3a).** Only in Extra channels only mode (D3):
the operator picks channel-serving switches; their bands are read and
confirmed as for any multi-switch start. The worker
(`switch_extra_targets`) probes each switch in board order from its first
local port above the customer count, skipping local ports already measured in
the run, routing every candidate with `route_board_port`. Each route is
unverified, so the operator confirms it, then writes the provisional reading
or chooses No More Physical Ports (next switch) or Stop. The save-time band
check uses the switch under test. Regular multi-switch runs never offer
extras. After the run is finished, each fully probed switch's count is
offered as an in-place, reasoned correction of its Extra channels value
(D7, D9).

The `boards` reply format and the `Invalid register address` replies come from
one read-only capture on 2026-12-21. Packet framing of `boards` across
firmware versions, its reply on single-switch units, and the packaged workflow
remain unverified on hardware.

After a supported switch reaches the Connected state, the main window may use
the serial already present in `DeviceInfo` as the setup's Main board serial and
request a background part-number lookup. This is a presentation/application
convenience: it sends no additional SCPI command, does not alter the separate
operator-entered Switch serial, does not affect hardware readiness when lookup
fails, and cannot overwrite loaded or active run metadata.

`domain/models.py` owns the vendor-neutral `DeviceInfo`, `DeviceCategory`, and
`ConnectionState` models. `hardware/device_identity.py` provides a fallback
for older adapters and test doubles. The normal run worker reports Connecting,
Connected, Disconnected, and Error transitions through the run controller;
`ui/hardware_status.py` displays them with model and serial information. These
are transient status values and are not added to the existing run file formats.

`hardware/simulated.py` provides contract-compatible laser and switch
implementations for hardware-free workflow tests. They are not used by the
production hardware path unless explicitly selected in a factory.

`application/hardware_connection.py` owns persistent device instances and
serializes all native calls on a single long-lived executor thread. Workflow
workers receive capability proxies rather than raw devices. Their existing
`hardware/session.py` lifecycle acquires and releases exclusive leases through
those proxies; closing a workflow releases access but leaves the real device
connected. Explicit header disconnect actions and application shutdown close
the manager-owned devices.

Normal runs require available measurement hardware and a switch. Main-window
reference calculation requires measurement hardware only. Live IL, Red Light,
and Power Diagnostics may connect only their required capability and update the
same global status. Partial connection success is retained, and a lease conflict
is rejected in the application layer rather than relying on disabled buttons.

### Automatic idle preview

After measurement hardware connects and is remote-ready, Current readings
automatically displays complete SM/MM pairs while `Live preview` is checked
(on by default each launch). No optical switch or database connection is
required. It shows raw power in dBm until a matching valid session reference
is available, then IL in dB. Loading historical reference values does not
authorize live IL. The preview never routes a switch or records a run.

Each pair acquires the measurement capability with an `Idle live preview`
lease on the existing hardware executor. It uses the active timing profile,
including scheduled averaging and the pause after each completed pair.
The OP815's existing acquisition cleanup restores wavelength and turns sources
off before lease release. There is no persistent source-on preview mode.
Native acquisition is not interrupted mid-call: pause, foreground actions and
close wait asynchronously for that cleanup; obsolete pairs are discarded.

Start Run, Calculate Reference, meter dialogs, Connect/Disconnect, local-mode
requests and timing edits yield the preview before taking control. Foreground
readiness treats the preview owner as yieldable, while actual lease acquisition
remains exclusive. Modal meter tools keep preview paused until they close.
Returning to remote mode or finishing foreground work resumes it when ready.
Errors stop automatic retries and show an actionable message; reconnecting or
toggling Live preview is an explicit retry. Device/configuration/reference/
timing changes invalidate outstanding display results. Physical source cleanup
and packaged handoff behavior still require manual hardware qualification.

`PowerMeasurementDiagnosticsDialog` is also an independent, non-recording
workflow. `application/power_diagnostics_controller.py` owns the OP815/meter
worker and uses a meter-only session, while the dialog can optionally create a
separate `RedLightTestController` for switch routing. Neither connection is
opened when the dialog is launched. The operator explicitly connects each
device, and the switch is only changed after a logical channel is selected and
Set Channel is pressed. This keeps raw-power investigation useful with a
switch, without coupling the meter read to switch ownership or normal run
state.

The dialog records each complete sample in memory with its acquisition method:
manual readings support cable-reseat repeatability analysis, while monitoring
readings support undisturbed-connection stability analysis. Both analyses use
the same complete two-wavelength measurement result and do not change hardware
timing or create persistence files.

The diagnostics dialog also supports an optional in-memory OP815 hardware trace.
When enabled for export, the trace records vendor command outcomes, status
codes, wavelength/source state, raw power, references, timing, errors, and the
logical/physical channel context. Each complete two-wavelength history sample
and its trace events share a measurement ID. The trace is exported only when
the operator selects `Include Hardware Trace`: CSV creates a companion file
beside the history export, while JSON adds a `hardware_trace` collection.
The trace session also includes detected meter and switch manufacturer, model,
serial, raw identification string, and VISA resource address when available.
Trace callback failures are swallowed by the adapter so optional diagnostics
cannot change measurement behavior.

The OP815 adapter supports independent trace subscribers. The always-on
support logger receives production and tool hardware events while Power
Diagnostics can simultaneously attach its in-memory recorder; removing the
tool callback cannot remove the global subscriber. The switch adapter emits
the corresponding discovery, LF/CRLF identity, channel-count, route, response,
timing, failure, and cleanup events. Subscribers are failure-isolated and no
trace path may add hardware calls or change settling delays.

## ILM remote/local control

The OP815 exposes the approved `RemoteMode` DLL function. Light Workbench
enters remote mode automatically when the ILM connects, preserving the
existing measurement workflow. The main window's `ILM Remote Mode` checkbox
can call `RemoteMode(0)` to return control to the ILM front panel or
`RemoteMode(1)` to return control to Light Workbench without closing the USB
or DLL session.

Connection state and measurement readiness are separate. A connected ILM in
local mode remains visible as connected, but it is not measurement-ready:
automated reads, reference calculation, runs, and other ILM commands remain
disabled until remote mode is confirmed. Mode changes are serialized through
the connection manager and are rejected while a workflow owns the measurement
hardware. Sources are turned off before local control is granted.

Remote mode is transient session state. It is not stored in run data or the
database. A successful local/remote transition does not invalidate or replace
the active session reference. A confirmed ILM disconnect still clears the
session references and requires recalculation after reconnection. If the
operator changes the optical path or source behavior while the ILM is local,
the reference should be recalculated before production testing.

The DLL has no dependable remote-mode query, so the application displays the
last command-confirmed state. A rejected or uncertain transition is shown as
`Unknown`, blocks measurement, and leaves the session open so the operator can
retry or explicitly disconnect. Unsupported future meter adapters may omit
this optional capability and retain their normal readiness behavior.

For each diagnostic wavelength, the OP815 sequence remains SetWavelength,
wavelength settling, source enable, source settling, and ReadPower. The
diagnostic path now inserts a final GetWavelength immediately after source
settling and immediately before ReadPower. That verification records a
`verified_before_read` trace event with the requested/reported OPM wavelength,
source state, and result. An OPM mismatch or unsupported OPM wavelength
blocks ReadPower and therefore creates no diagnostic history row. The DLL's
index is not compared with the position in the application's wavelength pair:
reported indexes 3/7 for 1310 nm and 5/7 for 1550 nm do not generate warnings.
The raw index/count remain in the trace. Only a negative index or nonpositive
count produces an unavailable/invalid-metadata warning; neither zero-based nor
one-based indexing, nor an upper index bound, is assumed without vendor evidence.
Normal production runs use the same OPM-setting safety check but do not
fail solely on an index/count convention difference. The production
wavelength order and settling constants are unchanged.

Administrator timing profiles may also schedule one to three absolute power
sample offsets after source settling (for example, `0`, `200`, and `350` ms).
Each wavelength is read at those offsets and the arithmetic mean is used as the
measurement value. The trace keeps the individual raw samples, requested and
actual offsets, sample count, minimum, maximum, and spread so averaging does
not hide repeatability problems. The schedule is used consistently by normal
runs, retests, Live IL, repeatability reads, diagnostics, and reference
calculation; fixed source-off safety timing is not changed. New runs snapshot
the complete profile, and continuations/retests reuse that snapshot.

The legacy trace field `actual_wavelength_nm` is retained for compatibility;
it means the wavelength reported by the OPM readback, not a measurement of the
physical source's emitted wavelength. New trace context also records
`requested_opm_wavelength_nm` and `nominal_source_wavelength_nm` explicitly.

## SM/MM wavelength profiles

`domain/wavelengths.py` is the source of truth for the operator-selected mode.
SM selects OPM/source 1310/1550 nm and MM selects OPM/source 850/1300 nm.
Light Workbench does not infer the mode from ILM identity, firmware, serial
number, product option, power readings, or cached history.

The selected mode is stored with each reference and reading. New MM readings
use the independent MM limit profile and normal analysis. COC export supports
approved OSX-100 SM and MM templates and OSX-150 SM templates; OSX-150 MM
remains blocked because no approved template/profile exists. Historical
compatibility records remain loadable for review.

Device identity and any adapter capability metadata are recorded for support,
but they do not select or override the operator's mode. The main window does
not infer laser capability from `GetWavelength`, serial number, firmware, or
product option. A future adapter can describe native MM hardware at the same
boundary without changing the manual selection workflow.

The application records both wavelength sets and the classification in
references, accepted database readings, diagnostic exports, traces, legacy
CSV/JSON run data, and accepted-attempt history. Mode changes are blocked during
active hardware operations and select the matching session reference without deleting the
other mode's reference. The laser/source order,
settling constants, and `reference - measured power` calculation are unchanged.
All profile-aware validation and diagnostic calls receive the active OPM pair
explicitly. The operator selects this mode from the compact header control
beside the Connected hardware panel; there is no compatibility warning
indicator for new records.

Live IL and Red Light now use the same session boundary for their individual
meter-only and switch-only lifecycles. Their dialogs receive injected factory
callables, defaulting to `HardwareFactory` without binding vendor classes in
the UI constructor. A failed connection is registered for cleanup before the
connect call completes, covering vendor sessions that open partially before
reporting an error.

## Integrated ILM versus separate OPM and laser

The current ILM combines a source and meter from the application's point of
view. A future setup may use:

```text
LaserSource → optical path/switch → PowerMeter
```

That setup should be represented by composition rather than a new copy of the
entire run workflow. A measurement service can receive a power meter, an
optional laser source, and an optional optical switch.

An integrated ILM adapter may implement the power-meter contract while hiding
its internal source control. A separate-laser setup can expose those controls
explicitly without changing the insertion-loss calculation or saved result
model.

## Hardware ownership

- The persistent connection manager owns every real instrument it opens.
- Workflow workers own leases, not native sessions.
- Connect and close must be paired even when a measurement fails.
- Partial startup must also be cleaned up: if USB opens but driver or remote
  initialization fails, release the vendor session before reporting the error.
- Native calls are serialized on the manager's hardware executor thread.
- Live IL, Red Light, Power Diagnostics, reference calculation, and switch-test
  workflows reuse available connections only through exclusive managed leases.
- Device discovery should be separate from an active measurement session.
- The Live IL and Red Light dialogs must communicate with their hardware
  through application controllers; dialogs should not call vendor hardware
  methods directly.

## Shutdown and close behavior

Hardware-using dialogs must release their leases before closing. The main
window must complete persistent instrument cleanup
before releasing worker references or accepting a close event. Controllers
disconnect queued UI commands after the worker thread has stopped and do not
schedule worker deletion from the main thread after the worker event loop has
closed. If a hardware shutdown times out, the owning window remains open and
reports that cleanup is still in progress so an active vendor session cannot
be abandoned silently. Informational dialogs without hardware resources may
continue to use normal Qt `accept()`/`reject()` behavior.

Automatic Live IL, idle preview and Live Write Mode use the applicable timing
profile's live-update pause (250 ms by default) after each complete
two-wavelength measurement. This delay is separate
from wavelength, source, and source-off settling times; it controls when the
next measurement request begins and does not change instrument timing.

Reference and insertion-loss safety checks are performed after both wavelength
measurements complete. A calculated reference below -40.0 dBm is treated as a
dark or disconnected setup and cannot authorize production testing. A negative
insertion-loss value after four-decimal rounding remains visible for
troubleshooting but cannot be written. These checks do not change laser order,
settling delays, wavelength order, reference math, or native hardware commands.

Before a production Start Run is allowed, the application runs a pure
preflight over the selected channel mode, Hardware test setup values, managed
connection readiness, and the authorized reference snapshot. This occurs before
run persistence, switch routing, laser activation, or measurement. Normal
operators must resolve every issue. Admin Mode can explicitly continue without
descriptive metadata, but it cannot bypass disconnected hardware or a missing,
invalidated, stale, or hardware-mismatched reference. Diagnostic tools and
saved-run review retain their independent readiness requirements.

The production reference controls are displayed in the Reference panel beside
Hardware Controls below Current readings. The reference belongs to the
connected measurement session rather than to the unit or run being viewed.
The application keeps a separate session-only reference for each matching
SM/MM configuration. Loading a saved run or CSV changes only the historical
view; it does not replace the active reference. A confirmed ILM/power-meter
disconnect clears all cached session references and requires a new
two-wavelength reference after reconnection.
Optical-switch-only disconnects do not clear the measurement reference.
Transient communication errors remain distinct from confirmed disconnects.

## Measurement pipeline

The current measurement pipeline is:

```text
select channel
    ↓
configure laser/source if needed
    ↓
wait for instrument settling
    ↓
read absolute power
    ↓
apply reference correction
    ↓
calculate insertion loss
    ↓
return a typed MeasurementResult
```

The pipeline should be testable with simulated meter, laser, and switch
objects. Tests should never require the vendor DLL or VISA installation.

For database-backed runs, the live-reading path uses a token-bound two-phase
write handshake. The worker publishes one immutable provisional measurement
containing both loss values and the operation/measurement identity. The UI
sends that exact payload back to the worker when Write IL is pressed. The
worker keeps a small bounded set of samples presented for the current routed
channel because a newer live acquisition may begin before an operator can
click. It accepts the exact selected payload, pauses live remeasurement, and
emits a persistence request. The UI commits the accepted payload to SQL Server
and returns an acknowledgement containing the same identity and the allocated
attempt number. The worker advances only after that acknowledgement matches.
Unknown payloads and payloads from another run or routed channel are rejected
without a database write, and a failed database commit leaves the same payload
retryable. This prevents a fast live-update cycle or repeated button clicks
from saving one reading while advancing a different one.

## Adding a new instrument

1. Identify the capability it provides.
2. Implement or extend the appropriate interface.
3. Keep vendor protocol code in a dedicated adapter module.
4. Add a simulated/fake implementation for tests.
5. Add adapter contract tests.
6. Register the adapter through configuration or a factory rather than adding
   vendor conditionals throughout the UI.
