# Navi Windows preview qualification

**Local preview only. Keep the existing installation.** Windows build 26200, 24 GiB installed, 12 logical processors. Local integration snapshot b713b4d. Windows hosts Station and the VM. T3 OS runs inside the guest. Debian WSL2 provides drive access and the separate Sandbox.

## Acer and recovery

Acer SSD SA100 240GB is connected. Windows reported Disk 1 Offline while Debian reported /dev/sde1 mounted read-only at /mnt/wsl/acer with journal replay disabled. Device numbers can change. Do not initialize, format or force the disk online. The original base.qcow2 has 15,634,137,088 bytes. Full SHA-256 matched before and after testing.

    f1edde95de34cf72ab4872e29ad47ddf65ed5eb40606e5b8d9a387453d27377c

From the repository root run python -I windows/acer.py after connecting and mounting the disk. Add --full for the complete hash. The quick check passed using both partition identifiers, mount options, image header and size. The full image was independently hashed. Default and full checks leave the mount unchanged. To reconnect use Acer SSD → Connect Acer read-only from Station. The optional --connect command requests a read-only Debian mount. Windows may ask for elevation for the WSL bare disk attachment.

The new checker verified the complete original hash. A private mount namespace test remounted the actual Acer partition and verified that the host mount ID, source and options remained unchanged. Station verified the mount and released its own Debian process. A T3 assignment completed with identity checks enabled. Windows attachment after physical removal and the elevation prompt were simulated only. Leave the drive attached during work.

## Results

| Area | Observed result | Still open |
| --- | --- | --- |
| Station | WebView2 scene, daemon status, Settings persistence, pause and resume passed. PowerShell terminal input, resize, output and shutdown passed. | Long sessions, accessibility, multiple displays and daemon crash recovery |
| T3 OS | Original base with separate compatibility and scratch layers booted under WHPX. Authenticated offline browser job returned the expected image. | Sustained jobs, sleep and drive loss |
| Temporary T3 console | Original base booted with an isolated SDL login window, 4 vCPUs and 1280 MiB. The guest login prompt matched the earlier capture. Two keys sent to the guest's keyboard device were echoed without Enter. Pause, duplicate refusal, stale stop refusal, targeted shutdown and overlay cleanup passed. Killing the disposable controller closed QEMU and released the lock. | Typing in the console window with a physical keyboard, authenticated login, desktop software and in-guest file editing remain open. |
| Saved T3 console | Two 1280 MiB WHPX boots used one disposable profile. First validated disk measured 34,603,008 bytes. The next boot copied it and produced a different validated disk. A forced controller exit during startup left a pending disk. Recovery preserved the interrupted file byte for byte and completed a new boot and save. Synthetic QCOW2 tests covered exact copies, corruption, rollback, wrong base and low space. | Guest login and user file checks, interruption during active writes, and a physical power failure remain untested. |
| Dynamic allocation | Standard WHPX T3 browser ran with 12 vCPUs and 5632 MiB. Auto selected Radeon. Guest acknowledged 5568 then 5632 MiB on request. Fixed mode ran with 3 vCPUs, 4096 MiB and RTX 4050. WebView2 saved all four settings and the CLI read them back. An 8960 MiB guest passed later. | Resizing under real host pressure passed later. QEMU on Windows does not return used pages to the host. |
| Graphics | Guest offscreen GLES pixel readback passed through VirGL and ANGLE on Radeon 32.0.22029.9039 and RTX 4050 32.0.16.2114. Auto selected Radeon. Local Windows inference ran on both. | Browser acceleration, CUDA, direct GPU assignment and sustained performance are unverified. WHPX and graphics warnings warrant further testing. |
| Sandbox | Six namespace checks, separate persistent profile, denied host access, isolated offline Firefox display and shutdown passed. | Live WSLg, network grants, account sign-in and clean installation |
| Mini | Both TCG slots returned results. Stale stop, cancellation, pause, cleanup, interrupted jobs and byte-exact large output passed. | Severe host memory pressure |
| Assignments | Mini calculation and T3 browser dispatch, duplicate rejection, project sync, inbox and budget tests passed with disposable data. | Provider limits with actual accounts and interrupted delivery |
| Windows agents | ConPTY version launches passed for Codex 0.179.0, Claude Code 2.1.358, OpenCode 2.6.7, Antigravity 1.5.20 and a custom Python 3.11.9 profile. An unregistered directory was rejected. | Pi absent. Account sign-in, live inference, approval prompts and resume remain unverified. |
| Project links | The packaged MCP process read and wrote scoped progress and tasks, rejected invalid data and refused a second project. Codex read the intended per-launch project ID. WebView2 saved profile link choices. All 77 Station Rust tests passed, including Claude and OpenCode configuration checks. | Actual model-driven calls through each provider and independently configured external servers remain untested. |
| Browser | Native host framing and rejection tests passed. Simulated browser APIs verified explicit attachment and revocation. | Real extension installation and permission dialogs |
| Speech and Connect | Synthetic speech round trip, draft insertion, loopback setup, assets, token and singleton checks passed. | Physical microphone, playback, device changes and live integrations |
| Migration | Verified the Fedora snapshot, scratch restore, Windows daemon reload and unchanged source hashes. One project, 8 aspects, 17 tasks, 48 signals and 14 daily records matched. A synthetic WAL test also passed. Edit, reopen, restore and upgrade passed on private copies. | Live cutover and provider sign-in |
| Release | Extracted preview smoke tests passed. All 474 manifest entries matched. Both ZIPs passed CRC checks. | Signing, live cutover and longer endurance testing. Clean-machine CI is covered below |

[Dynamic receipt](T3-Dynamic-Receipt.json) and [fixed receipt](T3-Fixed-Receipt.json) document standard browser runs. The standard console and browser minimum is now 4 GiB plus 4 GiB Windows reserve and 512 MiB overhead. The console offers temporary and saved offline text sessions. During testing the virtual power button timed out. Saved-mode stop sends the guest restart shortcut and intercepts the restart. Use the tray shutdown action and wait for save confirmation. It boots without a worker layer, agent channel or network adapter. The login test used a private test desktop and a temporary screen observer. The initial fixed attempt was refused during low memory. A subsequent run timed out across an interruption. A fresh run completed. QEMU emitted a MADV_WILLNEED warning during balloon deflation. Guest memory targets alone cannot establish host RAM savings.

The earlier AMD, NVIDIA and Auto receipts record individual diagnostic runs. Their durations do not establish comparative performance. The private machine-local compatibility layers, original disk and Sandbox runtime are external dependencies. The Windows package alone cannot reproduce this environment on another PC.


## Windows queue follow-up

The local GNU LLVM debug build of navid and navi-vm passed the reviewed batch tests on disposable profiles. Real Mini jobs returned 63 and 42 in the requested order. A failing program moved to review and the next job stayed queued. A separate queued SmolLM 135M inference returned a nonempty completion. The two-slot race produced one successful claim while Station was offline. Pending delivery succeeded after restart and the acknowledgement survived another restart.

The mixed batch passed on the original read-only Acer installation with the private bridge layer. A diagnostic WHPX T3 fixture produced an authenticated browser receipt with the expected job ID and generation, Station acknowledged it, and Mini completed the next assignment. Queued local inference also passed on Vulkan after adding child process cleanup.

The interruption test killed a disposable Python queue controller while a Mini assignment was claimed. Recovery refused the live controller, missing confirmation, stale generation, repeated recovery and replay. The exact interrupted generation moved to review and Station acknowledged it. Four isolated tests cover pause, mixed option routing, local inference failure and lock refusal for each runtime.

Forced controller shutdown during a diagnostic T3 assignment terminated both the QEMU and send-port processes. Recovery removed the generation's boot ISO and two private keys and retained the scratch disk. A separate interruption during a live Vulkan completion terminated the inference process. Both claims moved to review. The normal mixed T3 and Mini batch passed again afterward. Remote scheduling and the release installer remain unqualified. The earlier preview ZIP does not include this work.

## Windows terminal follow-up

The local GNU LLVM build passed 77 Station tests. The packaged daemon test exercised resize, interactive PowerShell input containing accented and Japanese characters, cancellation of a sleeping command, reuse of the shell, incremental output and replay after more than 512 KiB of output. A child shell wrote its PID using a relative path in the selected Unicode project folder and exited when the session was killed. The test covers independent RPC clients. Extended-length paths, UNC shares and long-duration sessions still require testing.

## Local agent follow-up

A custom Python profile launched through Station in a temporary project. A scripted decline created no queue or Station tasks. Approval ran a real SmolLM 135M GGUF completion on the local GPU. The test harness verified that the answer began with Paris and sent a scoped MCP task update. The review receipt and completed task appeared only in the selected project. Closing the already exited agent twice returned an exited state without reporting a kill. The interactive terminal, agent discovery and 77 Station Rust tests passed after the fix.

This tests one factual completion and a harness-controlled MCP call. It does not establish model-selected tool use, general answer accuracy or remote provider authentication.

## OpenCode follow-up

OpenCode 2.6.7 completed two local inference turns through Station using a temporary loopback llama.cpp server and SmolLM 135M. Before the fix, ConPTY received only terminal control sequences and a resume flag placed before the run subcommand failed to add a turn. With redirected JSON output and corrected argument order, Station received text events matching the local session database. The second launch used Station's explicit resume ID and both turns succeeded in the same session. All 78 Station Rust tests and the interactive PowerShell regression passed.

The follow-up run captured the session ID from OpenCode's structured stdout. After restarting the Station daemon, the test rejected a resume request for another registered folder. Resuming by the original Station row ID produced a second reply in the same OpenCode conversation. The test matched both reported IDs, user messages and reply text against OpenCode's temporary database. All 79 Station tests, the terminal test and the agent discovery test passed.

The model produced unreliable answers during exploratory runs. The two-turn test validates transport and session continuity. It uses disabled tools and no provider account. Interactive OpenCode approval prompts, ID discovery in interactive terminal mode and sessions created outside Station remain unverified.

## Base package and WebView2 reconnect

A local build without the optional guest, QEMU, Mini images or inference runtime passed queue, dashboard and cancellation checks for all three job types. T3 dispatch reported the missing guest worker before claiming the job. The WebView2 settings test, browser framing, Connect loopback, migration fixtures, resource policy tests, simulated Acer checks and PowerShell terminal regression passed on this machine.

Two separate hidden WebView2 launches attached to the same Station-owned PowerShell. The first rendered a computed marker. The second rendered a different result using the variable preserved in PowerShell while the UI was closed. This covers UI process replacement while the daemon remains live. Daemon crash recovery is covered below. Clean-machine installation and a signed release remain open.

## Per-user installer preview

An unsigned local base package installed under a disposable Windows profile, verified its inventory, ran the installed VM doctor and uninstalled. Small test packages exercised upgrade, matching-source repair, rollback, corrupted inputs, lock contention, low space, interrupted copies and activation, junction refusal and retention of changed files and user data. Optional Start menu and sign-in shortcuts were created and removed in test folders only. The real-package run preceded the shortcut and post-activation interruption changes. Those later changes passed the isolated tests.

Still open are a signed release, a clean-machine run, actual Windows sign-in launch and hardware-dependent guest installation. The earlier preview ZIP lacks the installer.

## Migrated data, upgrades and daemon crashes

A private copy of the staged Fedora profile was edited through the Windows daemon, reopened and restored. The edit changed one task and added one. Invalid edits were refused. The restored file matched the pre-edit copy in all seven project tables. Opening a project records that day's progress percentage, so one progress row for the current day may appear after a restore. The staged database and Fedora backup kept their hashes. The copy pointed at empty folders, so project files on the Fedora drive were not involved.

The installer upgraded from the earlier preview build of Station to a current build using another copy of that profile. All 17 tasks and each edit survived upgrade, rollback, a second upgrade and uninstall. Upgrade and rollback were refused while Station was running. Both builds shared the current installer and support files. The test covers these two builds and does not qualify future database changes.

Killing the daemon directly after 12 acknowledged edits lost none of them. The live PowerShell closed, its session was reported as exited after restart, and a new terminal opened. This was a process kill. Power loss was not tested.

The crash test reproduced a limitation previously noted in windows/BUILD.md. When navid started with standard input, output or error redirected, for example to a log file, new terminals inherited those handles and exited at once. The desktop launcher does not redirect them. ConPTY children now receive no daemon handles. All 79 Station tests, the terminal, WebView2 and reconnect tests passed with the fix. The earlier preview ZIP still has this bug.

Run the terminal tests from a normal PowerShell window. A parent that ignores Ctrl+C, such as some Git Bash sessions, passes that setting to the terminal and makes the interrupt check fail.

## Live agents, browsers and T3 follow-up

Claude Code 2.1.358, Codex 0.179.0 and OpenCode 2.6.7 each answered one short prompt through a disposable Station using the account already signed in. Each called navi_track_task and the completed task appeared in the selected project. OpenCode used a free hosted model. It failed at first because OpenCode 2 attaches to a shared background server that never receives the launch configuration. Antigravity 1.5.20 stopped because its own settings require an API key that is not set.

The packaged extension ran in disposable headless profiles of Edge 159, Chrome 158 and Brave 159. It reached Station through the registered native host. Navi's popup attached one local page and only that tab was shared. The page script refused a stale click and performed a current one. Reloading the page ended access. The test presets the site grant because the permission dialog needs a person. Clicks were delivered from the extension worker because Station sends them only through its assistant.

The original T3 image matched its full checksum again. The lifecycle, worker crash, mixed queue, Radeon, RTX 4050 and console tests passed on the current build. A standard dynamic run used 12 vCPUs and 4352 MiB. The guest acknowledged 4288 and 4352 MiB. T3 needs 8704 MiB available because 4 GiB stays reserved for Windows.

With more memory free, a fixed run used 3 vCPUs and 4096 MiB. A dynamic run used 8960 MiB and acknowledged 8896 and 8960 MiB. See the [large receipt](T3-Large-Receipt.json). Five consecutive graphics runs of 7424 to 7936 MiB each took 43 to 44 seconds. Free host memory was not lower afterward. See the [endurance receipt](T3-Endurance-Receipt.json). That is under four minutes of work and does not replace a long test. A saved full-size console completed two clean boots. In another run Navi stopped the guest when a browser launch took host memory below its limit.

**Correction:** earlier versions of this report said keys typed into the console window reached the guest. That check could not fail. It treated the near-black background as typed text. The corrected check requires blank cells to become lit. It passes when keys go to the guest's keyboard device. Windows does not give focus to a window on the hidden test desktop, so typing in the real window needs a manual check. The corrected test also accepts the second console font that T3 sometimes loads at full size.

## Problems found under load

**Mini results could be silently wrong.** In a stress run, 27 of 70 results of about 19 KB had lost characters and were still accepted. Small results were rarely affected, so earlier tests passed. While a job ran, Navi checked the size of QEMU's output with a call that also rewrites the shared file position on Windows. QEMU's next write could then land on top of earlier output. Linux does not have this race. After the fix, 164 further results matched byte for byte. The package test now compares large output from both slots and fails on the old build. Repeat any earlier Windows Mini job whose exact output matters.

**Mini guests sometimes failed to start.** A busy host could miss the kernel's one-time boot timer check, which panicked the guest. The check is now disabled, as is usual for emulated machines. No failure occurred in the next 84 boots.

**T3 was stopped when memory ran low.** QEMU on Windows warns about every guest page during a resize. That filled its log past a limit which stopped the guest, within about half a minute of shrinking. The log is now capped and no longer stops the guest. With host memory used up on purpose, the guest shrank from 7936 to 7328 MiB, kept running and grew back. Shrinking prevents further growth only. In a separate measurement QEMU kept all the memory it had used. A guest given 6 to 7 GiB used 2 to 3 GiB after boot.

**Long folder paths** now give a clear message. Windows cannot start programs in a folder path longer than 258 characters. A 240 character path and a WSL network folder passed.

**One-hour soak.** One terminal, both Mini slots and status requests ran together for 60 minutes. All 427 Mini jobs returned the expected value and 16,989 terminal lines arrived in order. The daemon used 2.5 MiB at the start and 4.6 MiB at the end, with a constant 111 handles. A series of full-size T3 runs was attempted alongside it. One passed, then the next was refused because less than 8704 MiB was free.

**Repeated T3 starts on the current build.** Five consecutive full-size graphics runs passed in 63.5, 78.8, 52.3, 47.7 and 63.1 s while other programs were busy. Each used 12 vCPUs and 4096 to 4608 MiB. The sixth was refused after waiting 90 minutes for 8704 MiB of free memory. The test can now also record the guest's processor time and peak memory. That sampler was checked against a real Mini guest, but not yet against T3.

## Clean-machine CI

The Windows workflow passed on a hosted windows-2022 runner. It built Station, the VM controller and Connect with MSVC, ran the unit tests, packaged a base build and passed 12 Python test scripts and the extension test. The Linux workflow passed on hosted Ubuntu. It rebuilt the web assets without differences, built the workspace and ran the Rust, VM, installer, station and relay checks. Hosted runners have no Acer image, WHPX guest or physical GPU, so those results come only from the PC above.

These were the first runs in this repository. They exposed CRLF line endings and missing executable permissions from the original import. Both would have broken a Linux checkout and are fixed.

Low memory and disk loss are linked on this PC. Windows grew its page file to 11.5 GB during testing and drive C lost several gigabytes. Tests that stop for low disk space can recover after closing memory-heavy programs.

The Acer mount disappears when Debian goes idle and shuts down. Station holds a Debian session to prevent this. When running tests from a terminal, keep a Debian session open.

## Python lookup and Ctrl+C

On December 29 the `python` command on this PC began opening the Microsoft Store shortcut, because Python was no longer on the user PATH. VM commands, Mini, local inference and the T3 menu then failed with "Python was not found". Navi now skips that shortcut and looks in PATH, then the standard install folders. With the same PATH the previous package failed a Mini job and the new one returned the right answer. A unit test covers the search order.

Windows programs inherit a setting that disables Ctrl+C. When the program that started Navi had it set, Ctrl+C could not stop a command in a Navi terminal. The daemon now turns Ctrl+C back on at startup. `windows/session_test.py` always starts the daemon with Ctrl+C disabled, fails on the previous build and passed three times on the new one.

## Local state

Use [the Windows guide](../../windows/README.md) for installation and rollback. Machine credentials, the private Acer profile and user databases are excluded. The tests describe the engineering machine and do not establish clean-machine compatibility.
