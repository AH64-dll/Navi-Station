# Navi Station for Windows | Local preview

Navi Station has three parts. Install all of them or only the ones you need.

| Part | What it does | Needs |
|---|---|---|
| **Navi Console** | The main window. Talk to Navi, run Claude, Codex and other agents, and manage projects. Includes Navi Connect | Microsoft Edge WebView2, normally already in Windows 11 |
| **Navi VM** | Runs scripts, agent jobs and local AI in virtual machines, away from your files | Windows Hypervisor Platform for Navi OS |
| **Navi OS** | A complete Linux system with developer tools | Navi VM and a Navi OS disk, about 5 GB |

This build is unsigned and intended for personal testing. It includes Mini guest files and third-party programs with their own terms, so do not redistribute it.

## Install

1. Put `NaviSetup.exe` and the Navi OS disk (`navi-os-….qcow2`) in the same folder.
2. Open `NaviSetup.exe`. Windows may warn that the publisher is unknown. Compare the file's SHA-256 with the one you were given before continuing.
3. Keep **Navi Station** selected for everything, or select **Choose parts**.
4. Setup finds the Navi OS disk by itself. It stays where it is unless you ask for a copy, so do not move or delete it afterwards.
5. The last page checks each part and each link. Anything that still needs you has a button next to it.

Setup installs for your account only, in `%LOCALAPPDATA%\Programs\Navi Station`. It needs no administrator rights, except to turn on Windows Hypervisor Platform. You do not need to install Python.

Parts link themselves: Navi Console finds Navi VM as soon as both are installed, and Navi VM remembers the Navi OS disk.

## Change, link, repair or remove

Open **Navi Setup** from the Start menu, or Windows Settings → Apps → Installed apps → Navi Station → Modify.

- **Add or link a part:** select it and choose Next. To add a part that is not on this PC, open the `NaviSetup.exe` you downloaded.
- **Check links:** shows whether the parts can reach each other.
- **Repair:** replaces every file. Open the downloaded `NaviSetup.exe` for this.
- **Uninstall:** keeps projects, settings, the Navi OS disk and your saved Navi OS changes.

Saved Navi OS changes only work with the exact disk they were made on, so Setup refuses to switch disks while there are any.

From PowerShell, `python -I -B "$env:LOCALAPPDATA\Programs\Navi Station\installer.py"` accepts `status`, `verify`, `report`, `rollback`, `link-os --image FILE` and `uninstall --confirm`. Rollback returns to the previous version. It does not restore project data, so back up your profile before upgrading.

## Navi OS

Navi OS is one Linux machine that you and your agents share. It keeps its files, programs and sign-ins. In Navi Console, open Settings → Virtual machine → **Navi OS**.

- **Start**, **Show window** and **Save and shut down** control it. It also starts by itself when an allowed agent needs it, without opening a window.
- The menu of the Navi icon near the clock has the same choices. Without Navi Console, use **Navi VM** from the Start menu.
- **Open and discard changes** starts a separate copy that is deleted when you close it.
- Changes are saved when it shuts down: with the button, with `sudo poweroff` inside it, or when you quit Navi. If the PC runs low on memory or disk space, Navi saves and shuts it down.
- Shut it down before you restart Windows. If it was cut off, choose **Open Navi OS and keep changes → Recover interrupted session**.

You are signed in automatically, and `sudo` asks for no password. To use Claude, Codex or other tools inside it, show the window and sign in to them there. [What was tested and what is missing](../docs/NAVI-OS-REVIEW.md).

## Agents in Navi OS

Agents that you start from a project in Navi Console can work in Navi OS. The first time one tries, Navi shows a notice. Choose **Allow** once for that project under Settings → Virtual machine → Navi OS → Projects.

Agents in an allowed project then work without asking:

- They can run any command, install programs, leave services running and use the internet. This includes any account you sign in to inside Navi OS.
- They cannot open files on this PC, or reach programs on it or other devices on your home network. Navi enforces this from Windows, so nothing inside Navi OS can change it.
- Allowed projects share the machine and can see each other's files in it. Each starts in its own folder under `~/Code`.
- Files do not move between Windows and Navi OS by themselves. Agents clone a repository or write the files they need.

**Recent commands** shows what ran. **Ask me first** takes the permission back and stops what that project is running. **Allow internet in Navi OS** can be switched while it runs.

A project that is not allowed can still ask to run one script at a time, offline, in a copy that is deleted afterwards. These wait under Settings → Virtual machine → **Jobs** until you read them and choose **Run**. **Pause new jobs** stops both kinds.

## Start and exit

Open **Navi Console** from the Start menu. The launch prompt offers Sandbox, This PC or Cancel. This PC runs tools with the permissions of your Windows account, so only open projects you trust. Closing the window keeps sessions running. To stop them and exit, right-click the Navi icon near the clock and choose Quit and stop sessions.

Navi keeps its data in `%LOCALAPPDATA%\Navi\Windows`, VM settings, job results and saved Navi OS changes in `%LOCALAPPDATA%\Navi\t3`, and Mini scratch files in `%LOCALAPPDATA%\Navi\mini`.

The commands below run in the installed `build-…` folder or an extracted package.

## Stage a Fedora project database

The optional migration tool requires Python 3.11 or later and a stopped, trusted Fedora Station database. It creates a new directory. Choose a private local location outside cloud sync. Keep the whole directory private. The complete backup includes messages, old settings and any sensitive data in the original database. Allow enough room for several copies. From the extracted program folder in PowerShell, adapt the example username and use

    $stage = Join-Path $env:LOCALAPPDATA ('Navi\Migration-' + [guid]::NewGuid().ToString('N'))
    python -I .\migrate.py 'E:\home\example\.local\share\navi\station.sqlite3' $stage /home/example 'E:\home\example'

The tool combines a stable copy of the database and transaction log into fedora-backup.sqlite3 and verifies a scratch restore. It imports project records, aspects, tasks, plans, signals, checkpoints, daily progress and compatible function key shortcuts into a fresh Windows profile. Linux sessions, commands, provider settings and chat history stay in the private backup. Sign in to providers separately. The Windows paths point at existing folders. Project files stay in place. Work performed there can change the original files. For independent file copies, prepare a separate tree and supply its root as the final argument. Missing paths, links inside the mapping, unsupported names and existing destinations stop the import.

Use a profile only after verified.json appears. To try it, quit Station, then run the following in the same PowerShell window. Choose This PC. Normal launches retain the original profile.

    if (!(Test-Path -LiteralPath "$stage\verified.json")) { throw 'Unverified profile' }
    $oldHome = $env:NAVI_WINDOWS_HOME
    try {
        $env:NAVI_WINDOWS_HOME = "$stage\Windows"
        Start-Process .\Navi.exe
    } finally { $env:NAVI_WINDOWS_HOME = $oldHome }

Quit through the tray before returning to the regular launcher. VM settings and Sandbox are separate from this Station profile. A failed import can leave a private partial directory. Use a fresh destination for each attempt.

## Sandbox

Choose Sandbox at launch. This starts the private Linux Station under Bubblewrap in Debian WSL2. It verifies six namespaces before reporting readiness. The private launcher has no personal terminal, desktop controls or host folder picker. Test private Firefox opens a fixed offline page and verifies a Settings click. Stop sandbox and keep profile leaves the database and cookies under /var/lib/navi-windows/.navi-workspaces/default. Closing the window alone leaves the station running as long as WSL stays active.

Open private browser requires WSLg. Enter exact public hostnames and approve the list. The original browser helper permits HTTPS to their resolved public IP addresses for up to 30 minutes. Several sites can share an address. Closing Firefox or stopping the sandbox revokes access. The nested browser was tested on a separate offline display with public connections disabled. Live websites and sign-in remain unverified. Private runtime files were provisioned on this PC separately from the ZIP. No Debian package was globally installed.

## Speech and Connect

In This PC, click Mic and approve one local Windows dictation session of up to 20 seconds. Review the draft before sending it. Click Mic again to cancel or Transcribe now to finish. Sound enables reply reading for this window. Hiding Station cancels active speech. Local recognition needs a Windows speech language and a default input device. An in-memory speech round trip passed using a fixed grammar. Actual microphone input, free dictation accuracy, physical playback and device switching are unverified.

Choose **Open Navi Connect** from the personal tray menu, or run .\navid.exe connect in PowerShell. Connect uses its own local profile under %LOCALAPPDATA%\anu-bot by default. Existing linked accounts and scheduled routines may resume at launch. Press Ctrl+C in Connect's console to stop it. Closing Station does not stop Connect. The loopback interface, assets, initial setup state and single-instance lock were tested with an empty profile. No account was linked and no messages were sent.

## Agent profiles and progress

On Windows, an OpenCode profile using `run --format json` with a supplied message receives structured events through redirected output. This mode closes stdin at launch. Use the normal interactive profile for keyboard input. Station records the native ID from matching OpenCode events so the original session can resume after a daemon restart. Resuming a known ID in another project directory is refused. If the Station row has no verified ID, supply the intended OpenCode ID explicitly. The local acceptance test covers OpenCode 2.6.7.

In This PC, open Settings → General → Harness profiles. Review each executable and its arguments. Use **Add harness** to add an installed command or the full path to a trusted executable. Save changes before opening a new pane. The launch checks on this PC covered Codex, Claude Code, OpenCode, Antigravity and a custom Python executable. Pi was absent. These checks used local version commands and did not exercise provider accounts.

The built-in Codex, Claude Code and OpenCode profiles have individual progress checkboxes. Codex starts with its link off. Claude Code and OpenCode default to enabled. A checked profile can read progress, report evidence and update tasks through the selected project's managed MCP connection. Launch from a registered project. Changing this setting affects new launches. Close an existing session to end its connection. A separately configured MCP server or an agent's own local file permissions are independent of this setting. This PC programs run with your Windows permissions.

## Resource settings

Go to Settings → General → Virtual machine → Memory, processor and graphics. The rest of this section describes the older T3 disk. Navi OS starts from 1.5 GiB, keeps an eighth of this PC's memory for Windows (2 to 4 GiB) and uses two thirds of the processors by default. Dynamic balancing is on by default. The Windows T3 console and offline T3 browser use all available logical processors up to the saved limit. A zero CPU limit selects automatic sizing. The memory estimate refreshes when you open Settings or save changes. It depends on available physical memory and Windows commit capacity. It does not check the drive or GPU.

With balancing enabled, zero RAM means automatic sizing. A value from 4 to 264 GiB caps the allocation. The launcher reserves 4 GiB for Windows and another 512 MiB for overhead, rounds down to 256 MiB increments and requires at least 4 GiB for this workload. Live balloon requests reduce guest RAM by 512 MiB under pressure and grow it by 256 MiB when headroom returns, up to the startup allocation. T3 only occupies the memory it has used. On Windows, shrinking stops it from using more but cannot return memory it already used until it exits. With balancing disabled, the RAM field specifies the fixed size, with zero selecting 8 GiB. An unsafe fixed request is refused. Changes apply at next boot. The separate Small T3 OS diagnostic uses 1280 MiB and up to four processors. Mini retains its own software-emulation profile. Graphics preference applies to host inference and to the T3 graphics test.

## Older T3 disk on the Acer SSD

This section and the T3 sections below apply only to the original pilot drive. These menu items are hidden once a Navi OS disk is linked.

The current Acer integration targets the original SA100 pilot. Store its private identifiers outside the checkout in %USERPROFILE%\.navi\acer.json. The pilot PC is already configured. For a restore use the original values from your local backup. The fields are part (GPT partition UUID), uuid (ext4 filesystem UUID) and directory (the navi-pilot folder name). A different image requires separate validation and compatible guest layers. The repository contains no personal disk or account information.

Plug in the original Acer SA100. In This PC, open the tray menu and choose **Acer SSD → Connect Acer read-only**. If Windows needs to attach the physical drive to WSL, it may ask for administrator approval for wsl.exe. The drive can appear Offline in Windows while Debian uses it. Avoid disconnecting or swapping drives during attachment. Never initialize or format the disk. Station keeps a Debian session open until it exits. Quitting Station does not forcibly detach a shared drive.

**Acer SSD → Check T3 OS disk** verifies the current mount, partition and filesystem identifiers, read-only options, image metadata and QCOW2 header. The launcher repeats these checks before each T3 boot. Use the following from the extracted folder for a complete SHA-256 comparison. It reads about 15.6 GB and may take several minutes.

    python -I -B .\t3\acer.py --full

The connector is specific to this PC and the original drive. If Debian sees the partition mounted elsewhere or the target is already occupied, it refuses to replace the existing mount. Stop all guest sessions and wait for disk activity to finish before removing the drive. Reconnect through the tray after a Windows restart or WSL shutdown.

## Keep T3 OS changes between boots

Mount the original Acer partition read-only at /mnt/wsl/acer in Debian and keep it connected until Station confirms shutdown. From the This PC tray menu choose **Saved T3 OS console → Open or create**. This opens a separate offline console. Its local disk contains only changes to the original Acer base. Automated browser jobs and the temporary console remain separate. Guest credentials are required to sign in. In PowerShell the equivalent command is

    .\navid.exe vm console --persistent --confirm

Save open files in the guest. Use the guest's power off command or **Shut down T3 OS console** from the tray. The tray sends Ctrl+Alt+Delete to the guest and QEMU intercepts the restart. Wait for confirmation before disconnecting the SSD. Closing the window directly, an unsolicited restart or a host failure can leave an unfinished disk. Only an expected guest shutdown followed by a successful QCOW2 check replaces the saved disk. This preserves disk changes across boots. Open programs and RAM are not saved.

The folder %LOCALAPPDATA%\Navi\t3\console holds saved.qcow2 and, while running, pending.qcow2. Treat these as private. Keep a backup of the entire folder when stopped. Restoring the disk requires the same unchanged Acer base. Allow space for an extra copy of the saved disk plus 1920 MiB for growth, overhead and Windows. The controller limits additional overlay growth to 768 MiB per run and stops under critical pressure. Add --diagnostic for a smaller 1280 MiB boot with up to four processors. The persistent disk budget is unchanged.

If shutdown was interrupted, regular launch refuses to overwrite the unfinished disk. Choose **Recover interrupted session** to try a copy of that disk. A QCOW2 check cannot guarantee guest filesystem consistency. **Return to last saved disk** starts with the previous successful save, if one exists. Both choices preserve the interrupted file under a unique name. Those archives consume space. The matching commands are

    .\navid.exe vm console --persistent --recover --confirm
    .\navid.exe vm console --persistent --rollback --confirm

## Open a temporary T3 OS console

Mount the original Acer partition read-only at /mnt/wsl/acer in Debian. Keep it connected for the entire session. From the This PC tray menu choose **Open temporary T3 OS console**. Alternatively launch it in the foreground from the extracted Windows package.

    .\navid.exe vm console --confirm

This boots the original T3 OS base with a temporary writable overlay and an SDL window. It uses the saved RAM and processor settings. It provides the guest's own text login prompt. Use your existing T3 credentials. Windows credentials are independent. This session has an emulated VGA display, no network adapter, no shared clipboard or folders, and no worker credentials or seed ISO. GPU selection applies to the separate graphics test and host inference. The console does not need the two private browser compatibility layers.

All guest writes are temporary. Close the QEMU window or shut down from inside the guest to end the session. Wait for Station to report completion before disconnecting the drive. Low host memory, low disk space, or overlay growth past 768 MiB can end the session. For an explicitly smaller console use the following command. This uses at most four processors, 1280 MiB of RAM and a 128 MiB overlay limit.

    .\navid.exe vm console --confirm --diagnostic

The controller launches QEMU paused and assigns it to a Windows job before starting the guest. A forced controller exit can leave a private temporary overlay on disk. Keep any remnants private. Only one console or automated T3 test can run at a time. Use the monitoring commands below to stop a specific session. Pause blocks new work and leaves current sessions running.

## Test the Acer T3 OS image

With the original Acer partition mounted read-only at /mnt/wsl/acer in WSL Debian, right-click Navi Station in the notification area and choose **Test T3 OS browser offline**. Keep it connected until the test finishes. Windows may show the physical drive as Offline during the mount. Do not initialize or format it. The test requires the machine-local acer-bridge-v1.qcow2 compatibility layer, Git for Windows OpenSSL, Python 3.11, WHPX and at least 8704 MiB available RAM and commit for automatic sizing plus 2 GiB scratch space. This private layer is stored separately from the ZIP in the local Navi\t3 profile created by Codex.

The standard tray commands run a fixed offline page inside T3 OS using the saved resource settings. The small diagnostic needs 5376 MiB of available RAM. Windows QEMU reads the original through WSL and writes changes to a temporary overlay. Per-boot credentials authenticate a dedicated virtio-serial channel. The runner saves a screenshot and receipt under the VM profile's browser-results folder, then removes temporary files on normal exit. It checks the base file metadata and layer hash. It does not independently authenticate the entire base at each boot. Only use the original trusted drive.

For virtual 3D, select **Test T3 OS graphics and browser**. The local acer-render-v2.qcow2 layer grants the guest worker membership in the render group for this test. It runs an OpenGL ES framebuffer check and the offline browser job independently. It verifies the guest renderer name and reads back a green pixel. This does not establish that Blood Browser itself uses GPU acceleration. VirGL and ANGLE provide graphics translation. CUDA and PCI passthrough have not been verified.

Auto leaves Windows graphics selection alone. On this laptop NVIDIA requests high performance and AMD requests power saving. The test uses a temporary per-user preference for the bundled QEMU executable and checks the actual guest renderer. A conflicting existing preference stops the test. Normal exit restores the setting. After a forced termination check Windows Settings → System → Display → Graphics for an unexpected QEMU preference.

PowerShell equivalents in the extracted directory

    python.exe -I -B .\t3\t3_browser.py --confirm --diagnostic
    python.exe -I -B .\t3\t3_browser.py --confirm --diagnostic --probe-balloon
    python.exe -I -B .\t3\t3_browser.py --confirm --diagnostic --graphics

Omit --diagnostic for the same fixed test with the saved resource policy. Standard dynamic runs passed from 4352 to 8960 MiB with 12 vCPUs. A balloon request may be delayed or partially fulfilled. This test has no network or arbitrary command input. The standard browser test uses an emulated display. WHPX reported register warnings and VirGL logged display control errors during successful tests. The graphics check only qualifies offscreen rendering.

## Monitor and stop T3

Use the following PowerShell commands in the extracted folder. The fixture command runs in the foreground. Use a second window in the same folder for live status. A stop request must identify the running generation. A stale request cannot stop another boot.

    .\navid.exe vm fixture --confirm --diagnostic --graphics
    .\navid.exe vm telemetry
    .\navid.exe vm list
    $live = .\navid.exe vm status | ConvertFrom-Json
    if ($live.state -eq 'running') { .\navid.exe vm stop --confirm --generation $live.generation }

The list shows the last 25 completed browser receipts. A completed browser result and a successful graphics result are separate checks. Inspect graphics_verified for the latter.

## Assignments and project review

In Settings → General → Virtual machine, expand Jobs to see the current VM, recent assignments and inbox counts. Refresh updates the list. Pause and Resume control admission. The dashboard also works from PowerShell.

    .\navid.exe vm dashboard
    $job = .\navid.exe vm enqueue --kind fixture | ConvertFrom-Json
    .\navid.exe vm queue --task $job.id
    .\navid.exe vm dispatch --task $job.id --confirm --diagnostic
    .\navid.exe vm inbox
    .\navid.exe vm usage

For a reviewed Python assignment, pipe UTF-8 code to enqueue --kind python and dispatch it. Navi picks a free slot unless you add --slot 1 or --slot 2. Use --kind shell for a Bash script in Navi OS, and `vm result --task ID` to read the output. Inspect the exact code with queue --task before confirming. The goal stays in the private SQLite database while queued. Do not include credentials. A T3 fixture cannot target Mini. A failed claimed assignment requires review. The controller never retries it automatically.

Add --project-id with the exact ID of a running personal Station project when enqueuing to receive a review task on completion. The acknowledgement contains metadata only. Use vm sync-pending to retry delivery after Station returns. To cancel an unclaimed task, run vm cancel --task with its ID and --confirm. Remote text providers and autonomous paid planning are unavailable in this preview.

### Reviewed batches on Windows

Use a trusted local GGUF file for text tasks. The prompt limit is 1,536 UTF-8 bytes. Text completions stay in the private VM profile under `local-jobs`. Review every task before confirming.

    $a = 'print(6 * 7)' | .\navid.exe vm enqueue --kind python | ConvertFrom-Json
    $b = 'Write a greeting' | .\navid.exe vm enqueue --kind text | ConvertFrom-Json
    .\navid.exe vm queue --task $a.id
    .\navid.exe vm queue --task $b.id
    .\navid.exe vm batch --task $a.id --task $b.id --model $model --confirm

Select 1–32 distinct queued IDs in execution order. Python uses Mini slot 1 by default or the selected --slot. Fixture tasks use T3 and accept --diagnostic or --graphics. Only text jobs use --model. A single text job also supports vm dispatch --task ID --model FILE --confirm.

The controller validates the entire list before starting. Each runtime claims one assignment at a time. A pause between jobs, a failure or a review result stops the batch. Inspect the queue before confirming any remaining jobs. New arrivals are never appended and previously claimed work is never retried automatically.

### Interrupted assignments

When a controller exits unexpectedly, inspect the assignment with `vm queue --task ID`. If its state is still `claimed`, check any saved results and side effects before moving it to human review. Use the exact task and generation shown in the report.

    .\navid.exe vm queue --task $id --recover-generation $generation --confirm

Recovery requires the relevant controllers to be idle, including both slots for Mini. It clears the stored goal, preserves artifacts and sends a review receipt to the linked project. It never executes the job again. Use `vm sync-pending` when Station comes back online. A review status does not tell you whether an interrupted job already changed external state.

## Optional desktop browser connection

The preview includes a browser host and extensions. Registration is opt-in. Start This PC, keep the extracted folder in a trusted location and run the appropriate command from that folder. Replace Chrome with Brave, Edge or Firefox for another browser. Status makes no changes. Register writes the current user's native messaging host entry. Remove clears this folder's entry. Remove it before moving the folder. Brave reads Chrome's entry, so Chrome and Brave share one registration and removing either clears both. Earlier previews wrote a separate Brave entry that Brave ignored.

    .\browser-host.ps1 -Browser Chrome -Action Status
    .\browser-host.ps1 -Browser Chrome -Action Register
    .\browser-host.ps1 -Browser Chrome -Action Remove

For Chromium browsers, open the browser's extension manager, turn on Developer mode and use Load unpacked to select the app\chromium folder. For Firefox, use app\browser\manifest.json as a temporary add-on. Choose a regular web page and click Attach in the Navi popup to share it. Detach, navigation or a disconnected native port ends page control. Only use trusted pages. Loading, native messaging, popup attachment, page clicks and revocation passed in disposable Edge, Chrome and Brave profiles. The site permission dialog itself and Firefox remain unverified. No browser profile is modified by extraction.

## Verified CLI examples

Run PowerShell in the extracted folder. These examples use local tools. Feed Mini only programs you have reviewed. The Windows QEMU process does not have the Linux seccomp sandbox. Do not treat Mini as a safe environment for hostile code.

    .\navid.exe --version
    .\navid.exe runtime status
    .\navid.exe vm doctor
    .\navid.exe vm settings
    .\navid.exe vm devices
    'print(17 * 19)' | .\navid.exe vm mini --confirm --slot 1
    'print(17 * 19)' | .\navid.exe vm mini --confirm --slot 2
    .\navid.exe vm pause
    .\navid.exe vm resume

Mini writes a JSON receipt with an artifact path. Read the file to see the guest kernel, output and exit code. To stop a running Mini job use .\navid.exe vm stop-mini --slot 1 or 2. Pause blocks new Mini and local jobs. It does not stop work in progress.

For host inference, select your trusted local model file. The package contains no GGUF model weights. This accepts a short UTF-8 text prompt and returns raw completions. Example with a path you supply in $model.

    'First five prime numbers are' | .\navid.exe vm local --confirm --model $model

## Qualification limits

- WebView2 loaded the original scene and live daemon status. The settings round trip, native PowerShell launch, resize, input, output, stop and daemon shutdown passed in a disposable profile.
- Both Mini slots returned correct receipts in separate tests. WHPX booted the Mini kernel in an experimental probe with register warnings. The shipped Mini path uses TCG. Tests do not establish long-term reliability or Windows isolation equivalence.
- The controller selected the RTX 4050 and Radeon individually and ran a local GGUF completion on each. No direct guest GPU assignment was tested.
- See the [status by feature](https://github.com/AH64-dll/Navi-Station/blob/main/docs/windows/status.md) for passed checks and remaining work. Some Linux controls remain visible without a working Windows integration.
- No T3 job is rerouted to Mini or the personal workspace. Do not use this preview as a replacement for the original Fedora environment.

## Runtime origins

Microsoft WebView2 SDK 1.0.3537.50. QEMU x64 11.2.0 from the WinGet installer dated 2026-12-18, SHA-256 43314f79211c787b33cbee2647fd7dadeb95d805643c34613279663177a1e64a. llama.cpp b11540 Windows Vulkan archive SHA-256 ba7ca97704999d24f2f7e7f30870d336462a6693abb4ad78a404671a6c92be83. Mini uses the user's Fedora vmlinuz and base.cpio. See included licenses.
