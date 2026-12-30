# Windows engineering notes

The workspace is a tracked snapshot of the Fedora navi-next branch at 4fab9e7d7 with local Windows work merged in. The original GitHub main branch lacks the full T3 implementation. The original Linux guest and controller remain separate from Windows host tools.

## Build the tested x64 preview

Use Windows PowerShell, stable Rust with x86_64-pc-windows-gnullvm, LLVM MinGW tools on PATH, CMake, NASM, Python 3.11 and the x64 .NET Framework compiler. Extract Microsoft.Web.WebView2 1.0.3537.50 into a directory and provide that directory as $sdk. Supply absolute directories containing the verified Windows QEMU binaries and share folder, the llama.cpp Vulkan binaries, and the original Mini kernel and base.cpio. You can point the latter three paths at the matching extracted preview folders.

    $env:CC='clang'
    $env:CXX='clang++'
    $env:AR='llvm-ar'
    $env:CARGO_PROFILE_DEV_DEBUG='0'
    $env:CARGO_INCREMENTAL='0'
    cargo build --locked -p navid -p navi-vm -p anu-bot
    .\windows\package.ps1 -Sdk $sdk -Destination $dest -Qemu $qemu -Llama $llama -Mini $mini
    cargo test --locked -p navid --bin navid
    cargo test --locked -p navi-vm --lib
    $env:NAVI_TEST_PACKAGE=$dest
    python windows/host_test.py
    python -I -B windows/reconnect_test.py
    python windows/package_test.py
    python windows/browser_test.py
    node windows/extension_test.js
    python windows/connect_test.py
    python windows/lifecycle_test.py
    python -I -B windows/batch_test.py
    python windows/queue_test.py --t3
    python windows/queue_recovery_test.py
    python -I -B windows/worker_crash_test.py
    python windows/session_test.py

Three optional checks use this PC's real software. `node windows/extension_live_test.js Edge` loads the extension in a disposable Edge, Chrome or Brave profile. It registers the native host during the test and removes it afterward. It refuses to run if Navi is already registered. `python windows/provider_test.py claude --confirm` sends one short prompt with the signed-in account and uses a little of its allowance. `python windows/endurance_test.py --runs 5` repeats full-size T3 boots and needs the Acer disk. Add `--wait 60` to wait up to an hour before each run for enough free memory, or `--diagnostic` for the small guest, which needs 5376 MiB free. Each run reports guest processor time and peak memory. `python windows/routine_test.py` takes about five minutes and checks that Connect runs scheduled routines unattended in an empty profile. `python windows/benchmark.py` measures Station startup and idle cost. `python windows/inference_benchmark.py` times local AI on both GPUs, alone and beside two Mini jobs, and needs `NAVI_TEST_MODEL`. `node windows/interface_benchmark.js` measures interface readiness and frame times. `python windows/soak_test.py --minutes 60` runs a terminal, both Mini slots and status requests together. `python windows/console_test.py --pressure` uses up spare host memory for about a minute to check that T3 shrinks and grows. `python windows/console_test.py --idle` measures T3 waiting at its login prompt. `python windows/path_test.py` checks long folders. Set `NAVI_TEST_WSL=1` to include a network folder.

Use a clean non-elevated test account without custom NAVI_* overrides. The tests create a disposable host profile, launch a hidden WebView2, run reviewed calculations in Mini and PowerShell, and close the test processes. The host test retains screenshots in its temporary profile. Tests do not use personal provider logins.

Run `python -I -B windows/queue_test.py` without `--t3` for Mini and Station only. Set `NAVI_TEST_MODEL` to a trusted local GGUF file to include a real queued inference. The optional `--t3` test requires the read-only Acer installation and compatibility layer and runs a mixed T3 and Mini batch. The recovery test races both Mini slots for one assignment while its disposable Station daemon is offline, then checks receipt delivery and acknowledgement across two restarts.

The recovery test also stops a disposable Mini queue controller with an active claim. It checks that live or stale recovery is refused and only the interrupted generation can be moved to human review.

The worker crash test uses the private read-only Acer setup by default. Pass `--model FILE.gguf` to test a trusted local inference model instead. It observes live descendant processes, stops only the disposable queue controller and checks process termination and recovery to review.

For an interactive local agent test, set `NAVI_TEST_PACKAGE` and `NAVI_TEST_MODEL` to the package directory and a trusted GGUF completion model. Run `python -I -B windows/local_agent_test.py`. The test expects a completion beginning with Paris for a fixed prompt. It submits both decline and approval inputs to a custom profile running on a disposable Station. Only the test harness issues the scoped MCP task update after checking the answer. An unsuitable model may fail the factual check even when execution works.

For OpenCode 2.6.7, set `NAVI_TEST_PACKAGE`, `NAVI_TEST_MODEL` and `NAVI_TEST_SERVER` to the Windows package directory, trusted GGUF file and trusted llama-server.exe respectively. Run `python -I -B windows/opencode_local_test.py` with OpenCode on PATH. The test runs llama.cpp offline on loopback with a temporary API key, denies OpenCode tools and disables the project link. It checks JSON events against the disposable OpenCode 2.6.7 session database. Later OpenCode schemas may require a test update.

The package script respects `CARGO_TARGET_DIR`. A base package includes the shared queue controllers even without the optional Linux worker. For a fresh build with only the SDK and destination arguments, run `python -I -B windows/base_package_test.py` with `NAVI_TEST_PACKAGE` pointing at the result. It checks the three assignment types and confirms that a missing guest worker prevents dispatch before a claim.

Use a new or empty packaging destination. Set `-Version` for a named build or let packaging use the Git revision. The final output includes the SHA-256 of the generated inventory. Record this digest separately. Changes to the packaged files after this step invalidate verification. Run `python -I -B windows/installer_test.py -v` with `NAVI_TEST_PACKAGE` set for a full local installation test. The test redirects the install root and uses temporary folders for shortcut checks. The real package test needs additional scratch storage for a complete copy.

## Build Navi Setup

Add `-Python` with the folder of a python.org installation to `package.ps1`. The package then carries its own copy, and users need no Python. Then build the setup program and test it. The test drives the real window off-screen in private folders. `NAVI_SETUP_PICTURES` keeps a picture of each page.

    python windows/setup/build.py $dest NaviSetup.exe
    $env:NAVI_TEST_SETUP='NaviSetup.exe'
    python -B windows/setup_test.py

`NaviSetup.exe` is the program in `windows/setup`, then the package as a ZIP, then a footer with the manifest digest. The window starts `installer.py` from the package for every change. The copy in the installation folder has no package and can only manage what is installed. The Navi OS disk is a separate file.

## Test agents in Navi OS

`machine_test.py`, `net_guard_test.py` and `job_failure_test.py` need only the package. `machine_live_test.py` starts the real machine several times and also needs `NAVI_TEST_OS` with the path of a Navi OS disk, internet and about 5 GB of free memory. The disk is only read. `provider_test.py claude codex --confirm --navi-os DISK` lets signed-in agents run one command there and uses a little of their allowance.

## Evidence and outstanding work

- The extracted package passed the WebView2 scene, status, persisted AMD and seven-vCPU selection, daemon shutdown, approval, pause and no-T3-fallback checks. The two TCG Mini slots booted the Fedora kernel separately and returned 323 for 17 times 19 in 11.1 and 10.3 seconds. This does not establish simultaneous capacity.
- 76 Station unit tests and 10 VM library tests passed. ConPTY was exercised with a real PowerShell process. The launcher uses CreateNoWindow without redirecting standard handles. Redirected handles used to cause an immediate PowerShell exit. ConPTY children no longer receive them, and windows/station_crash_test.py checks this.
- The RTX 4050 and AMD Radeon each completed a separate host GGUF prompt with the selected Vulkan backend. The controller sends prompts via a one-use local pipe. No inference traffic goes to the T3 guest. No model is packaged.
- The separate Mini WHPX boot probe completed with register warnings. QEMU device enumeration did not list virtio-mem or virtio-vsock. T3 defaults must remain gated until guest setup, authenticated transport, resource policy, immutable base, overlay recovery and isolation are qualified. Do not forward a T3 command to Mini.
- The read-only Acer base booted on Windows WHPX with CPU max and an offline browser job completed over mutually authenticated virtio-serial. The default CPU produced a guest browser illegal instruction. The installer and full-size profile remain unqualified. Do not boot or convert an original disk in place. The device also had insufficient free storage on the mounted volumes for the 64 GiB T3 preflight.
- Platform work still includes WSLg private browsing with live grants, local voice, the browser extension, Connect and provider integrations, live project progress, queue parity, installer signing, migration and rollback, sleep, failure and endurance tests. This is a partial Windows port. The entire workspace and Linux regression suite have not been qualified.

## Optional T3 diagnostic build

Build navi-vm on Linux using cargo build --locked -p navi-vm and copy the binary to a staging directory as navi-vm-linux. Install pycdlib==1.14.0 into its iso-lib subdirectory using pip --target. Pass the absolute staging path to package.ps1 as -T3. Test the packaged host with python windows/transport_test.py and the commands in README.md. The Acer-specific layer contains private filesystem blocks. Keep it local. It adds the tracked 91-navi-worker.rules file under /etc/udev/rules.d on a disposable derivative of the original guest. No changes are required in the original guest disk.

## Private workspace and GPU acceptance

The private workspace uses the same navid source compiled on Linux and the original Linux workspace scripts. On a fresh Debian 13 WSL2 system with the GTK3, X11 and Firefox runtime dependencies, run bash windows/install-sandbox.sh /absolute/path/to/linux/navid as Debian root. It refuses to overwrite the profile or an existing account. This PC was provisioned manually using the equivalent extracted Debian tools. The install script itself has only been syntax checked. The Windows helper drops groups and changes to UID and GID 61041 before running packaged Python. Profile and browser data stay on ext4. To retain them during rollback, leave /var/lib/navi-windows in place.

Use the Linux test scripts windows/sandbox_test.py and windows/display_test.py with the same setpriv and clean environment as PrivateStation.cs. The first checks separation between two real profiles and rejects a terminal action. The second directs Xephyr to an isolated Xvfb display with empty peer lists. It verifies a mapped private window and revocation on station stop. The display test needs Xvfb. The private Station launcher smoke test uses NAVI_HOST_TEST=1, NAVI_PRIVATE_TEST=1 and a temporary NAVI_WINDOWS_HOME.

Run python -B windows/agent_test.py with NAVI_TEST_PACKAGE pointing to the extracted package and a trusted PATH. It creates two disposable projects, verifies the scoped progress protocol and launches locally detected executables with version arguments. It checks Codex configuration with a local mcp get command if available. No model invocation is required. The WebView2 host test verifies project link controls against the saved profiles.

Run python -B windows/acer_test.py for simulated attachment and mount checks. Add --live to check the real attached partition without changing its mount. For the hidden Station media test, set NAVI_HOST_TEST=1, NAVI_ACER_TEST=1 and a disposable NAVI_WINDOWS_HOME. It verifies the current mount and starts and stops a Debian session without requesting elevation. Run python -B windows/acer_mount_test.py with a verified existing Acer mount to test the original mount code in a private Debian mount namespace. It releases only the private clone and checks the host mount ID, source and options before and after. Windows elevation and attachment from a physically detached drive require a separate hardware test.

Run python -B windows/console_disk_test.py with NAVI_TEST_PACKAGE set to test copy, rollback, recovery, corruption and space admission on a disposable synthetic base. Run python -B windows/console_test.py --persistent with the real mounted Acer disk to test two guest boots and shutdown events against one private disposable saved profile. Combine --persistent --crash to interrupt the test controller at window creation, recover from the pending overlay and compare the archived file to its original hash.

For the machine-local T3 login console use python -B windows/console_test.py with NAVI_TEST_PACKAGE set and the Acer mounted. Set NAVI_SMALL_CONSOLE=1 for diagnostic sizing. The default test starts the packaged CLI on a private test desktop and verifies the actual SDL window, admission and cleanup. With --keyboard it runs the same Python controller with a temporary monitor observer, checks the login prompt and verifies that characters sent to the guest keyboard device appear without sending Enter. It does not cover typing in the SDL window, because a hidden desktop never gives that window focus. With --crash it terminates only the disposable test controller and checks that its QEMU window disappears and its lock is released. The test desktop is never switched into view.

Run python -B windows/graphics_test.py NVIDIA or AMD with NAVI_TEST_PACKAGE set. Each test uses an ephemeral profile, requests three vCPUs, checks the guest renderer and pixel, and verifies registry restoration and cleanup. The private secondary overlay adds guest/virtual-render.conf under /etc/systemd/system/navi-worker.service.d in addition to the serial port rule. The two private layers are pinned to the local disk and excluded from both archives.
