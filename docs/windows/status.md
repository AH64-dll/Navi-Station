# Windows migration status

Checked December 30, 2026 on Windows 11 Home build 26200 with 24 GiB RAM, 12 logical processors, Radeon graphics and an RTX 4050. **Pass** means the named check ran on this PC unless it says otherwise. **Blocked** names what is missing. Details and limits are in [the qualification notes](qualification.md).

This is a preview. Keep the original Fedora environment.

| Area | Status | Evidence | Not covered |
|---|---|---|---|
| Station daemon and interface | Pass | 80 Rust tests, WebView2 scene, settings, UI reconnect, clean restart | Accessibility, IME and multiple displays |
| Terminals | Pass | Resize, network and long folders, Unicode, interrupt, 512 KiB replay, child cleanup, redirected daemon output | Input methods for other languages |
| Daemon crash | Pass | Twelve acknowledged edits kept, dead terminal reported, new terminal opened | Power loss |
| Sandbox | Pass | No host drives, desktop, WSL interop or network. Two profiles stayed separate. Stopping Station closed the private browser | Live websites and sign-in |
| T3 OS browser jobs | Pass | Original image checksum, authenticated offline job, cancellation, crash recovery, mixed queue with Mini | Sleep and drive removal |
| T3 OS resources | Pass | Fixed 4096 MiB, dynamic up to 8960 MiB with acknowledged changes, resizing under real memory pressure, repeated full-size graphics runs | Runs lasting many hours. Shrinking limits growth but cannot return used memory |
| T3 OS graphics | Pass | Pixel readback on Radeon and RTX 4050 | CUDA, direct GPU assignment, browser acceleration |
| T3 OS console | Partial | Login prompt, guest keyboard device, saved disk across two full-size boots, forced exit and recovery | Typing in the window with a physical keyboard, signing in to the guest |
| Mini | Pass | Both slots, byte-exact large output, pause, stale scratch cleanup, first launch from a packaged app | Severe host memory pressure |
| Queue | Pass | Ordered batches, single claim, offline delivery, interruption to review | Nothing known. As on Linux, every batch is a list the owner reviewed; there is no unattended VM queue |
| Local inference | Pass | Queued GPU completion, worker termination, approval and refusal | Larger models |
| Claude Code, Codex, OpenCode | Pass | Live prompt with the signed-in account. Each recorded a task in the selected project | Interactive approval prompts |
| Antigravity | Blocked | Version launch passed. Its settings require a GEMINI_API_KEY that is not set | Live prompt |
| Pi | Blocked | Not installed | Everything |
| Browser extension | Pass | Live in Edge, Chrome and Brave: native host, popup attachment, click and revocation | The site permission dialog, Firefox |
| Voice | Partial | Synthetic round trip | Microphone, playback and device changes need a person |
| Connect | Partial | Loopback interface, setup, token, single instance, and scheduled routines that ran on time, once each, and caught up once after a restart | Telegram, WhatsApp and mail accounts |
| Migration | Pass on copies | Edit, reopen, exact restore, upgrade and rollback with the real project database | Switching daily use to Windows |
| Navi Setup | Pass in private folders | The real window installed the bundle, linked all three parts, removed and added parts, repaired a damaged file and uninstalled | A real install on a user's account, other PCs, turning on Windows Hypervisor Platform |
| Navi OS | Pass | Bash jobs, automatic sign-in, internet when allowed, graphics on Radeon and RTX 4050, two saved sessions. See [the review](../NAVI-OS-REVIEW.md) | Intel graphics, long daily use |
| Agents using virtual machines | Pass | Allowed projects run commands freely in the saved Navi OS: permission, revocation, parallel commands, restart, saving, recovery and the network filter. Other projects ask for each offline job | A live provider choosing to use the tool by itself |
| Clean-machine build | Pass | Windows and Linux workflows on hosted runners | T3 OS, which needs the Acer image |
| Signed release | Blocked | Checksums only | Needs a code-signing certificate |

## Fixed while testing

- The VM settings check stopped working once its script passed the 32 KB command-line limit of Windows. This was found before release.
- **Mini results could lose characters and still be accepted.** Repeat any earlier Windows Mini job whose exact output matters.
- T3 OS was stopped when Navi resized it, usually when memory was already low.
- Mini guests sometimes panicked while booting on a busy PC.
- Terminals no longer exit when the daemon's output is redirected.
- Starting Station again after a clean exit took about 2 seconds longer than needed. The median is now 50 ms instead of 2058 ms.
- OpenCode 2 lost Navi's project tools because it used a shared server. Linked launches now use a private one.
- Brave never found Navi because it reads Chrome's registry entry. Registration now uses that entry.
- The first Mini job failed when Navi was started from a packaged app such as Codex.
- Imported source had Windows line endings and had lost executable permissions, which broke Linux builds and installs.
- Interrupted Mini jobs left 36 MB of scratch behind. Files older than an hour are now removed.

## Measurements

The table shows one run of `windows/benchmark.py` using an unoptimized build. Compare only with later runs on the same PC.

| Measurement | Median | 95th percentile |
|---|---|---|
| Start with a new profile | 59 ms | 908 ms |
| Start with an existing profile | 50 ms | 64 ms |
| Status request including client start | 23 ms | 35 ms |
| Terminal command including two client starts | 45 ms | 93 ms |

`windows/interface_benchmark.js` opened the packaged interface five times on this PC's screen. It was ready 1.1 s after launch at the median and 2.5 s the first time. Across 2,880 frames the median gap was 6.9 ms, the 99th percentile 7.5 ms and the longest 20.6 ms. The test window is transparent, so this measures drawing without other activity in the window.

Windows speech generated a two second phrase in 30 ms and recognized it in 18 ms at the median of 12 rounds. The first round took 370 and 228 ms. No sound was played or recorded, so microphone and speaker delay are not included. Battery use was not measured.

`windows/inference_benchmark.py` timed a short local AI request with SmolLM 135M, 12 times per case. Each time covers process start, model load, up to 128 tokens and exit. A Mini job took about 13 s at the median while the GPU was in use, and every Mini answer was correct. Larger models were not measured.

| GPU | Alone, median | Alone, slowest | With both Mini slots busy, median | Busy, slowest |
|---|---:|---:|---:|---:|
| Radeon | 2.1 s | 8.8 s | 3.0 s | 5.2 s |
| RTX 4050 | 2.8 s | 5.0 s | 2.3 s | 3.2 s |

Other programs were open, so the two GPUs should not be ranked from these numbers.

Full-size T3 starts, including the browser check and shutdown, took 43 to 44 s with little else open (five in a row). Five more in a row on the current build took 63 s at the median and 79 s at the slowest while other programs were busy. With 1280 MiB, idle T3 used 21% of one core at the login prompt, and ten starts in a row passed with a median of 37 s. Full-size processor use was not measured. Two attempts were refused because the PC had too little free memory.

### Compared with Linux

No new Linux run was made. These Linux figures come from earlier reports in this repository.

| Measurement | Linux | Windows | Same conditions? |
|---|---|---|---|
| Worker, first text, median and 95th percentile | 4.4 and 8.0 ms | 20 and 22 to 24 ms | Same script. Linux used an optimized build and its hardware was not recorded. |
| Worker, full reply including a 60 ms pause | 65 and 68 ms | 84 and 89 to 100 ms | As above |
| Full T3 start, browser check and shutdown | 31 to 46 s | 43 to 79 s | Partly. Both take the same browser screenshot, with identical results. Linux waits a fixed time for startup instead of detecting it. |

The Windows worker figures come from three rounds of 30 starts with `scripts/qa-navi/worker-timing.py`. Interface, voice and idle figures have no Linux counterpart.

Idle Station used 0.23% of one core and 2.1 MiB of private memory over 60 seconds, excluding the interface.

## Roll back

1. Choose Quit and stop sessions from the tray menu.
2. Open Navi Setup to uninstall, or use the `rollback` command in [the Windows guide](../../windows/README.md) to return to the previous version.
3. Profiles and projects stay in place. To undo project edits as well, restore the profile backup made before upgrading.
