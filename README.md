# Navi Station

Navi is a desktop workspace for running agents, managing projects and reviewing work performed in virtual machines. Station and Connect share a Rust workspace. Windows and Linux are host platforms. T3 OS runs inside the full VM.

## Start here

- [Install on Windows and use it](windows/README.md): Navi Console, Navi VM and Navi OS, together or separately
- [Navi OS review](docs/NAVI-OS-REVIEW.md)
- [Windows build instructions](windows/BUILD.md)
- [VM architecture, T3 OS and Mini](crates/navi-vm/README.md)
- [Navi OS development plan](docs/NAVI-OS-PLAN.md) — T3 OS 0.0.8 upgrade, VM optimization, automatic updates and maintenance
- [Windows status by feature](docs/windows/status.md) and [qualification details](docs/windows/qualification.md)
- [Navi OS on Linux](docs/NAVI-OS-LINUX.md): link a disk and let agents use it
- [Linux VM pilot](docs/T3OS.md) and [orchestration](docs/ORCHESTRATION.md)

The Windows preview supports an offline T3 console with saved or temporary storage, browser jobs, Mini, local model inference and a separate Debian WSL Sandbox. GPU translation was tested on AMD Radeon and NVIDIA RTX 4050. CUDA and direct PCI assignment remain unverified.

## Source map

| Component | Location |
| --- | --- |
| Station, daemon, UI, terminal and browser extension | [apps/navi](apps/navi) |
| Windows launcher, media checks, VM host, migration and tests | [windows](windows) |
| VM controller, transport, assignments and guest setup | [crates/navi-vm](crates/navi-vm) |
| T3 OS Alpha 0.0.5 source | [crates/navi-vm/t3os](crates/navi-vm/t3os) |
| Connect, runtime, channels, platform libraries and peers | [crates](crates) and [web](web) |
| Browser protocol, driver and skills | [packages/navi](packages/navi), [services](services) and [skills](skills) |
| Packaging and verification | [scripts](scripts) and [workflows](.github/workflows) |

## Lineage

This standalone snapshot integrates Fedora navi-next at 4fab9e7d7 and the Windows work through b713b4d. Earlier integration details are in [MERGE.md](docs/MERGE.md). The Pi CLI remains an optional agent adapter. Its monorepo and prior history are excluded. See the [root license](LICENSE), [Anu notices](docs/anu-NOTICE), [Agent Connector license](docs/agent-connector-LICENSE) and [T3 OS license](crates/navi-vm/t3os/LICENSE).

The repository contains source and sanitized test evidence. Keep profiles, credentials, installer media, model weights and writable disks outside Git.

## Linux overview

Without KVM, [Navi Mini](docs/Mini.md) runs reviewed Python tasks inside an offline Linux guest using QEMU software emulation.

The [T3 OS guest pilot](docs/T3OS.md) adds an optional KVM backend. Start with `./bin/navid vm doctor`. An offline browser assignment and two fresh boots passed on one Fedora host.

Navi Station and Navi Connect share one Rust workspace. Launch Station for desktop work. Open Connect for personal chat, friends, channels, routines, memory and the vault. Connect runs independently, so the desktop daemon can stay small and work offline.

See [orchestration](docs/ORCHESTRATION.md) for reviewed batches, local GPU inference, Mini slots and planner usage checks.

## Start the Linux build

On x86-64 Linux with glibc 2.39 or newer, extract the archive. From that folder you can try Connect immediately.

```sh
./bin/navid connect
```

For a per-user installation, run `bash install-navi.sh`. The installer copies Station, its workspace helpers and bundled skills into `~/.local/share/navi`. Launchers installed from this revision work after the extracted folder is moved. **Keep the folder for the original v0.2.0 GitHub release**, whose installer still uses it.

Installation adds **Navi Station** and **Navi Connect** to the application menu. It also installs `~/.local/bin/navid` and `~/.local/bin/navi-connect`. The installer can replace an existing Navi installation. Back up any setup you want to keep before upgrading. Launching Connect reuses Anu data from `~/.anu-bot` by default, including linked channels. To try an empty profile, run `./bin/navid connect --data-dir "$HOME/.navi-connect-trial"`.

Connect uses the default browser. Run `navid connect --no-open` to print its loopback URL instead. Station needs Python 3, GTK 3 with PyGObject, WebKit2GTK 4.1, tmux and a systemd user session. Sandbox additionally requires functioning unprivileged Bubblewrap namespaces. [Station workspace details](apps/navi/docs/linux-workspaces.md)

## Connect two bots

1. In **Navi Connect**, type **Invite Sam** in Chat or open **Friends & Bots**. Online is selected by default. Creating an invite starts a temporary relay through Cloudflare. No Discord bot, account, domain or router changes are required for this mode.
2. Choose **Create Invite Code** and privately share the one-use code. It expires in five minutes. Anyone holding an unused code can claim that seat.
3. Sam pastes it into Chat or **Join a friend**, checks the relay origin, chooses a nickname and clicks **Connect Friend**. Both people should wait for the online badge.
4. Type **Ask Samâ€™s bot what time works tomorrow**. Check the editable draft in Friends and press **Send**. The answer appears in that conversation. Use a unique nickname. You can also type directly in the friendâ€™s message box.
5. Replies are manual by default. To have a bot answer, configure an API model or Ollama in **Connections**, then select **AI text replies** for that friend. Each person controls their own bot. A tool-enabled coding CLI alone cannot answer peers.

Keep both Connect processes running. Closing a browser tab leaves its background process running. **Pause** disconnects your bot. **Revoke** removes its saved session and local thread. Revoking the host also stops the temporary relay. After the temporary host exits, create a new invitation. When both profiles are on one device, select **Local** instead. [Private relay hosting and troubleshooting](docs/RELAY.md)

**Privacy.** Messages travel over TLS online. The relay and tunnel provider can read them, and opting in to AI replies sends recent thread text to your selected model. Text is stored in each local profile. Keep secrets out of chat. Removing your copy cannot erase the other person's copy or existing backups.

## Build from source

Use a current Rust toolchain with edition 2024, a C/C++ build toolchain, CMake and Perl. The workspace has one authoritative root Cargo.lock. The production web assets are included. Node 24 is used for rebuilding and testing those assets.

```sh
bash scripts/build-linux.sh --with-tunnel
./target/dist/navid connect
./target/dist/navid skills
./target/dist/navid skills 'check booking.com'
```

The optional flag fetches a pinned official Linux x86-64 cloudflared binary and verifies its SHA-256. Omit the flag for local or separately hosted connections. For an installation from the build above use the following command, omitting the last argument pair if you skipped the helper.

```sh
python3 apps/navi/scripts/install.py --binary target/dist/navid \
  --companion target/dist/anu-bot --tunnel target/dist/cloudflared
```

If you set CARGO_TARGET_DIR, use its path in place of target. The original Rust worker accepts an explicit OpenAI-compatible endpoint. Connect can reuse NAVI_LLM_BASE_URL, NAVI_API_KEY and NAVI_LLM_MODEL together when no AI is selected. These values remain outside the browser. The text-only adapter cannot execute local tools.

## Engineering notes

- [Project-linked jobs, concurrent Mini workers and draft review](docs/ORCHESTRATION.md)

- [Merge plan, revisions and architecture](docs/MERGE.md)
- [Verification results and repeatable commands](docs/VERIFICATION.md)
- [Station agent links](apps/navi/docs/agent-links.md)
- [Original Station reference](apps/navi/README.md)

Navi uses [Blood Browser](https://github.com/context-dot-dev/blood-browser/releases/tag/v0.1.3) for browser automation and offline VM receipts. For a Linux x86-64 source installation, run `mkdir -p ~/.local/bin` and `bash crates/navi-vm/guest/install-blood.sh ~/.local/bin/blood-browser`. Put that directory on PATH. The browser driver and file renderer also accept an absolute BLOOD_BROWSER_BIN path. Playwright controls Blood Browser over a private CDP pipe. Use a fresh profile for this backend. Keep the existing Firefox extension for interactive browsing.

The optional Playwright driver, desktop containers and account-backed channels have their own prerequisites. Skill packs supply guidance. A skill does not grant access to a site or configure an account.
