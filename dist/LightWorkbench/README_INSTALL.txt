LIGHT WORKBENCH - INSTALLATION AND QUICK START
===============================================

This ZIP contains the Light Workbench desktop application. Its current
insertion-loss workflow uses an ILM/OP815 power meter and a Santec OSX-100 or
OSX-150 optical switch, with room for additional optical meters, lasers, and switch
workflows in the future.

IMPORTANT: Keep the complete LightWorkbench folder together. Do not copy or
run LightWorkbench.exe by itself. The _internal folder contains required
application files.

DATABASE BRANCH STORAGE
-----------------------

New production runs require the configured SQL Server database. Windows
Authentication is the default, and SQL Server Authentication is supported for
approved workgroup deployments. Start Run is blocked when connectivity or
schema preflight fails. Write IL saves the complete two-wavelength reading to
SQL Server before the application advances; a failed write remains pending for
retry.

Existing CSV/JSON runs can still be opened for review but are not uploaded and
cannot be continued as database runs. Support logs, diagnostic exports, and COC
workbooks remain local files. Database-backed COC export asks the operator to
choose an output folder.

DATABASE CONFIGURATION
----------------------

The database endpoint is stored in the per-user file:

  %LOCALAPPDATA%\LightWorkbench\config\database.ini

If the file does not exist, Light Workbench creates it automatically with
the local development defaults. Existing files are preserved during startup,
upgrades, and rebuilds. The file contains the SQL Server instance, database,
ODBC driver, authentication mode, optional SQL username/password, encryption
policy, certificate policy, and bounded timeouts. Windows Authentication uses
the signed-in Windows account. For SQL Server Authentication, enter the
approved login and password in the per-user file; do not copy that file into
source control or support bundles.

If the file is malformed or contains an invalid setting, database use is
blocked and the application identifies the file and the setting that must be
corrected. A credential-free example is included as
config\database.ini.example in the source repository.


1. WHAT IS REQUIRED
-------------------

The application files already include Python, PyQt5, PyVISA, openpyxl,
OP815M.dll, the COC template, and the company logo. These do not need to be
installed separately. Microsoft Excel is also not required for COC export.

The target computer needs:

  * Windows 10 or Windows 11.
  * Microsoft Visual C++ 2015-2022 Redistributable (x86). Light Workbench uses
    the supported 32-bit system runtime instead of bundling private runtime
    DLLs. This is also required when ODBC Driver 18 is used for SQL Server.
  * The ILM/OP815 USB driver.
  * A compatible 32-bit VISA runtime, such as NI-VISA with 32-bit support.
  * The ILM and supported OSX-100/OSX-150 connected by USB and powered on for hardware tests.
    Automatic switch discovery supports Santec USB vendor ID 0x2428 with OSX-100
    product ID 0xD003 or OSX-150 product ID 0xD00D.
  * Quality criteria are selected from the connected model. Normal users
    cannot edit them during a run. Administrators can use Edit > Admin Mode...
    and Edit > Admin Config... to change the per-user profiles stored under
    `%LOCALAPPDATA%\\LightWorkbench\\config\\limit_profiles.ini`.
    For OSX-150, the same administrator file stores the extra-channel routing
    method. `SCPI mapped channels` is the default; `CLI direct physical ports`
    is an experimental alternative.

The application is 32-bit. It normally runs on both 32-bit and 64-bit Windows,
but a 64-bit computer must still have the x86 Visual C++ Redistributable and
32-bit VISA support installed.

Santec Terminal may already have installed VISA, but it does not necessarily
install the ILM/OP815 driver. Check with your equipment administrator or the
instrument vendor if either driver is missing.

Approved OptoTest OP-USB driver download:

  https://santec-inst.files.svdcdn.com/production/USB-Driver-for-Santec-CA-Optotest.zip?dm=1768835182

Download the ZIP, extract it, and run the included driver installer using the
approved company process. Administrator permission may be required. Follow
the driver's own instructions if it asks for the ILM to be connected during
installation.


2. INSTALL THE APPLICATION
--------------------------

Recommended managed installation (Windows PowerShell 5.1; no Python required):

  1. Extract LightWorkbench-Installer.zip completely to a local folder.
  2. Double-click Install or Update Light Workbench.cmd.
  3. Check the release folder shown in the window. The default is:
       V:\Austin's Work\Light Workbench\database version
     A UNC path can also be entered if V: is not mapped on this PC.
  4. Review the installed/available build and any database notice. Close every
     Light Workbench window normally, then select Install update and confirm.
  5. Select Open Light Workbench after installation finishes.

The managed installation is:
  %LOCALAPPDATA%\Programs\LightWorkbench\Application\LightWorkbench.exe

Two desktop shortcuts are created: Light Workbench and Update Light Workbench.
Use Update Light Workbench for future releases. If already current, Repair
shortcuts repairs these two shortcuts. An installation only uses these exact
shortcut names; differently named old shortcuts are left for manual cleanup.

The updater copies and verifies the server ZIP locally, checks its file
inventory, stages a complete installation, and retains one Previous folder.
It never force-stops a test or application. If installation fails during the
folder switch it attempts to restore the application and shortcut backups;
an interrupted transaction is recovered the next time the updater checks.
Recovery is attempted before accessing the share. If recovery cannot safely
identify the files, it retains them and reports the problem rather than guessing.

Station database.ini, limit/timing profiles, QSettings, local logs, exported
COCs, and old manually extracted application folders/ZIPs are not removed.
The updater does not install VISA/ODBC/Visual C++ prerequisites or run SQL
migrations. Database notices show the required schema; an administrator must
perform migrations separately. Retaining an older executable does not undo a
database migration or establish compatibility with the updated database.

The server must contain a matching LightWorkbench.zip and
LightWorkbench-release.json created by the release tools. The updater only
reads this folder. Missing/inconsistent releases are reported without replacing
the application. Updater source settings and its local log are kept under:
  %LOCALAPPDATA%\Programs\LightWorkbench\Updater\

The updater engine is installed separately from the application payload and
is not automatically replaced while it runs. An engine upgrade is a separate
deployment of the bootstrap scripts after closing the updater; preserve its
settings.json and updater.log. Ordinary application updates use the shortcut.

Manual ZIP installation remains available:

  1. Extract the ZIP to a permanent location, for example:

       C:\Light Workbench\

  2. Open the extracted LightWorkbench folder.
  3. Create a desktop shortcut to LightWorkbench.exe if desired.
  4. Do not run the program from inside the ZIP or move the EXE away from
     the _internal folder.

The ZIP also includes Check Dependencies.cmd. Run it on a new computer for a
quick diagnostic report before attempting a hardware test. The launcher first
checks that the x86 Visual C++ runtime files are installed, then starts the
application's remaining dependency checks. The checker does not change run
data or COC data, move switch channels, or turn on lasers.

Open ILM_READING_GUIDE.html in any web browser for the operator's ILM testing
instructions. It is a self-contained guide and does not require internet access.

No Python installation is needed.

Use Help > About inside the application to view the running
version and project capabilities. The current source version is Light Workbench
1.36.0; an existing executable keeps its prior version until rebuilt. The main
window opens maximized by default and can be restored with the normal Windows
title-bar control.


3. VERIFY VISA
--------------

If NI Measurement & Automation Explorer (NI MAX) is installed:

  1. Open NI MAX.
  2. Look under My System > Software for NI-VISA.
  3. With the OSX-150 powered and connected, check Devices and Interfaces.
  4. Confirm that the switch can be identified.

If VISA is missing, install the approved 32-bit VISA runtime before running a
hardware test. Do not copy random visa32.dll files into the application
folder; install VISA through the approved vendor installer.


4. FIRST HARDWARE TEST
----------------------

  1. Close Santec Terminal completely before starting the tester. It must not
     be holding the OSX-150 VISA connection. Check Task Manager if necessary.
  2. Connect and power on the ILM/OP815 and OSX-150. The compact
     Connected hardware panel in the top header shows each device's connection
     state, model, and serial number. Unknown or unverified switch models are rejected instead
     of being treated as OSX-150 compatible.
  3. Start LightWorkbench.exe, then click Connect Hardware... to connect the
     measurement hardware and switch. Use the arrow menu when only one device
     should be connected. Successful connections remain available between runs.
  4. Select SM (1310/1550) or MM (850/1300), then select Single channel and
     choose one channel for the first test. SM/MM is manually selected rather
     than inferred from hardware identity; OSX-100 SM and MM results use their
     matching COC templates, while OSX-150 MM is not eligible for COC generation.
  5. Enter the serial numbers. References start at 0.00 dBm. After measurement
     hardware is connected, click Calculate Reference, which reads both wavelengths from the ILM/OP815 and
     applies the measured offsets automatically; the values remain manually
     editable.
  6. Enter the numbered Run number for this test. Use 1 for the first test on
    the unit, 2 for the next test, and so on. Complete the required setup fields
    and calculate the reference before clicking Start Run. The application
    validates these items before it moves the switch or reads the ILM. Admin
    Mode can explicitly continue without descriptive metadata, but it cannot
    bypass hardware readiness or an invalid reference.

OPTIONAL RED-LIGHT PRE-TEST

Before a measurement pass, use Tools > Red Light Test... to open the VFL
channel-check window. Opening the menu does not connect to the switch. Click
Start Red Light Test when the VFL and switch are ready. It borrows an existing
switch connection or connects only the switch, then select channels
with the number box, Up/Down keys, or Previous/Next buttons. This check does
not record IL readings or create run/COC data.
  7. Follow the prompt to move the cable, then click Read IL.
  8. Review the 1310 nm and 1550 nm readings. Click Read IL again if another
     sample is needed, or click Write IL to accept the reading.

Accepted results are saved automatically under:

Documents\ILM-Reads\Unit-[main board serial]\Run-[run number]-[switch serial]\

If the main board serial is unavailable, the part number is used for the unit
folder. The switch serial is stored with the individual run because a failed
switch can be replaced while the unit remains the same. Each numbered run
contains same-named CSV and JSON files. The unit folder also contains
unit.json, which stores completed port replacements and designated spare ports
shared by all runs for that unit.
Older timestamped runs containing output.csv and run.json remain supported.

When continuing a loaded run, the part number, Main Board serial, and Switch
serial are restored into Hardware test setup. If they are corrected, the
program asks whether to update the saved metadata and whether to rename the run
folder, CSV/JSON files, and existing COC workbook. The original run timestamp
is preserved and existing files are never overwritten.

When using Load Run to switch between numbered runs, the program reuses the
currently loaded unit folder when its saved main-board identity matches the
setup fields. This also supports nested or descriptive sample-unit folders.
Part number is used only when both records lack a main-board serial, and switch
serial is not used as the unit identity. If no validated loaded folder exists,
the canonical unit folder is searched and a not-found message identifies that
folder and its available runs.

The front-panel channel count is derived automatically from the three-digit
channel field in the part number. It is displayed read-only; COC preparation
and replacement analysis do not accept a manually entered count.

After a completed OSX-150 front-panel pass, extra-channel behavior follows the
method selected in Admin Config. The default SCPI method offers only logical
channels above the front-panel count that are already present in the switch's
temporary module configuration, routes them with `CLOSe`, verifies them with
logical `CLOSe?` confirmation, and stops at the configured endpoint. The query
does not report a physical mapping; the requested configured extra channel is
the candidate port identity. Light Workbench does not add or
remove those mappings. The experimental CLI method instead probes direct
physical ports sequentially and keeps the operator-controlled `No More Physical
Ports` action because capacity is unknown. The application never falls back
from one method to the other automatically.

Real switch runs also record start time, stop time, continuation times, session
count, and accumulated switch-test duration in the CSV metadata. Live IL and
Red Light Test are not included in this timing.

OPTIONAL POWER MEASUREMENT DIAGNOSTICS

Use Tools > Power Measurement Diagnostics... when you need to investigate the
raw ILM/OP815 power values without creating or changing a run. Its meter and
switch controls borrow existing connections or connect each device independently.
Route a logical channel if needed, then click
Read Measured Power. The window shows the measured dBm values, the selected
references, and the exact calculation `reference - measured = insertion loss`.
Calculate Reference and Apply to the active session are available when a new baseline
is needed. The diagnostic history remains in memory only and is never written
to CSV, JSON, COC, or another output file.

Use Analyze Repeatability for manually triggered readings taken after
disconnecting and reconnecting the cable. Use Analyze Stability for readings
collected by Start Monitoring while the cable remains connected. The two
analyses are kept separate and show average, minimum, maximum, range, sample
standard deviation, and first-to-last change for 1310 nm and 1550 nm. Results
remain in memory only.

If the diagnostic history needs to be retained, click Export History... and
choose CSV or JSON. The export then offers Include Hardware Trace. If selected,
CSV also creates a companion `<history-stem>-hardware-trace.csv`; JSON adds a
`hardware_trace` object containing the in-memory OP815 command trace. This is
an explicit diagnostic export and does not modify the active switch-test run
or its CSV/JSON files.

Diagnostic export names default to the local date and time, for example
`diagnostic-history-20260930-110405.csv`. Automatically suggested names use a
`-01`, `-02`, and later suffix when needed to avoid overwriting an export from
the same second. Before each diagnostic power read, the application verifies
the final instrument wavelength again after source settling; an actual
wavelength mismatch or unsupported wavelength prevents that sample from being
recorded. Index/count convention differences are retained as diagnostic
warnings when the actual wavelength is correct.

Variation Analysis appears to the right of the history table. Use Hide
Variation Analysis or Show Variation Analysis to collapse or restore it; the
splitter between the table and panel can be resized.
When an analysis is displayed, Copy Analysis copies its formatted summary to
the clipboard for use in notes or another document.


5. SAVED RUNS AND COC EXPORT
----------------------------

Open Existing CSV starts in Documents\ILM-Reads. Select a run's same-named CSV to
review its written readings, warning-limit analysis, and replacement analysis.
For the new unit layout, enter the unit identity and run number in Hardware test
setup and click Load Run to load a numbered run directly.
File > Data Output Folder opens the same Documents\ILM-Reads folder containing
all saved run folders.
The table's Compare with selector can add read-only 1310 nm and 1550 nm columns
from another numbered run for the same unit. Choose No comparison to hide those
columns again. Comparison data is display-only and does not change analysis or
saved run files.

For database data, Write COC... reads all unit runs fresh, even if an older run
is displayed. The latest eligible run in the current hardware assignment
provides report identity and part number; the historical table stays unchanged.
The front-panel count comes from that part number. All compatible persisted
run history is evaluated. It requires every front-panel channel and applies the
report context's saved fail limit (defaults: OSX-100 0.8000 dB; OSX-150
2.5000 dB). Different historical limits do not exclude saved readings. The
latest eligible database context supplies one criteria snapshot for the whole
report; its limit appears in the preview and on every exported page.
Retest readings replace complete wavelength pairs according to
persisted recency, and changed physical ports must match the
unit's recorded replacements. A passing result above 2.2500 dB produces an
optimization warning only when a measured replacement candidate is available.

Prepare COC defaults to Both wavelengths. OSX-150 SM also offers 1310 nm only
and 1550 nm only; these validate/print the requested wavelength from each
channel's newest saved pair. They do not change acquisition or the table status.
Confirm the identity, scope, source runs, and validation summary before writing.
In Admin Mode, Prepare COC also offers Override COC failure limit (admin).
Enable it and enter a positive dB limit for this export only. It resets for
the next export; saved run/profile criteria remain unchanged. The preview,
validation and printed headers agree, and the hidden provenance records the
original/custom limits, operator and UTC time. Normal users do not see it.
If source data changes during confirmation or folder selection, review again
through Write COC...; a database read failure cannot use old cached data.

The model/mode selects the template family: OSX-100 has SM and MM templates,
while OSX-150 has SM templates only. Reports use up to 45 channels per page
with repeated headers and logos; 288 channels require seven pages. Both uses
the matching 45/48 base template; single reports use their own 45-channel base.
Unused rows are removed from the exported workbook. Excel does not need to be installed. COC files use
the name format
COC <OSX-100 or OSX-150> <Main Board serial>_YYMMDD-HHMMSS.xlsx.
Single reports add _1310only or _1550only after the serial. For automatic part-number
lookup, the computer must have access to:

  U:\Product Log\Units-COCs-Param Files\OSX-150

If that network path is unavailable, enter the part number manually. When a
supported OSX connects and no run is loaded or active, its reported serial
fills Main board serial and the lookup starts automatically in the background.
Lookup failure does not disconnect the hardware or change the separately
entered Switch serial.
Template graphics are preserved in exported files when present.
The three-digit field in an OSX-100/OSX-150 part number defines the front-panel
count. Missing or invalid part numbers block COC preparation; the application
does not guess from the switch capacity or number of readings. OSX-150 MM
remains unavailable for COC export because no approved OSX-150 MM templates
exist.
For database-backed runs, replacement analyses are stored as append-only
snapshots with their criteria, source measurement high-watermark, and
normalized recommendations. The latest analysis is restored with the run and
is marked stale after a newer accepted measurement. Completed replacements and
designated spare ports remain authoritative routing documentation; a replacement
may retain the ID of the recommendation that informed it. File-backed legacy
runs keep their existing session-local analysis behavior.
After a successful full configured pass with every planned channel written, the
operator is offered the same advisory replacement analysis. This offer does
not appear for partial, selected, stopped, failed, retest-only, loaded-only,
or unsupported MM runs.
Hardware test setup also provides an editable standard-part-number list and an
O band/C band operating-band selector.

Engineering support logs are written automatically under:

  %LOCALAPPDATA%\LightWorkbench\logs

Use Help > Support Logs to open the folder, check logging status, copy the
folder path, or export a dated support bundle for engineering. Logs are retained
indefinitely. Inactive logs older than seven days are gzip-compressed, and a
warning appears when the managed logs exceed 500 MB so they can be archived or
deleted. Support logging does not change run files or hardware behavior. A
degraded logging warning does not block testing. Support bundles stay local
until the operator sends or moves them through an approved process; no
automatic upload occurs.


6. COMMON PROBLEMS
------------------

"No OP815/ILM was detected over USB"
  Confirm the ILM is powered on, connected, and its Windows USB driver is
  installed. The approved OptoTest OP-USB driver is available at the download
  link in section 1. Close other software using the ILM.

"No supported Santec OSX switch was detected over USB VISA"
  Confirm the switch is powered on and connected. Close Santec Terminal and
  verify that the compatible 32-bit VISA runtime is installed.

"Resource busy" or "device not found"
  Another program is using the switch. Fully close Santec Terminal and any
  other VISA instrument software, then restart the tester.

If the switch is identified but reports 0 configured channels, the USB/VISA
connection itself succeeded. Restore or load the correct switch configuration;
Light Workbench intentionally blocks channel routing until the switch reports
a positive configured channel count.

The program will not start
  Confirm LightWorkbench.exe and the _internal folder are still together and
  that the ZIP was fully extracted. If Windows shows a security warning, use
  the approved company process to allow this trusted application. Install or
  repair the Microsoft Visual C++ 2015-2022 Redistributable (x86); do not copy
  VCRUNTIME140.dll or MSVCP140*.dll into the application folder.

"Light Workbench could not communicate with the database" with ODBC HY000
  Run Check Dependencies.cmd and confirm ODBC Driver 18 and the Microsoft
  Visual C++ 2015-2022 Redistributable (x86) are installed. Do not restore or
  add private VCRUNTIME140.dll or MSVCP140*.dll files under _internal; older
  bundled copies can override the runtime required by ODBC Driver 18.


7. SAFE DEPLOYMENT CHECKLIST
----------------------------

  [ ] The complete LightWorkbench folder was extracted.
  [ ] Microsoft Visual C++ 2015-2022 Redistributable (x86) is installed.
  [ ] ILM/OP815 USB driver is installed.
  [ ] 32-bit VISA runtime is installed.
  [ ] Santec Terminal is closed before testing.
  [ ] ILM and supported OSX-100/OSX-150 are powered and connected.
  [ ] Documents\ILM-Reads is writable.
  [ ] The U: lookup path is available if automatic part lookup is needed.
