# Navi OS Upstream Patch Series

Navi OS follows a **non-invasive overrides-first** strategy:

1. `crates/navi-vm/t3os/` remains an exact, cryptographically verified mirror of upstream `pingdotgg/t3os` (`v0.0.8`, tree `87d7134f41cdeb4455163f96a7bb384e512c36e9`).
2. Wherever systemd drop-ins (`95-navi-os.conf`), higher-priority config files, masked units, or separate `navi-*` services suffice, changes live in `../overrides/` and `../rootfs/` rather than mutating upstream files.
3. Any surgical diff that cannot be expressed as a drop-in or override is stored here as an ordered unified diff listed in `series.json` and automatically reapplied and conflict-checked by `../updates/upstream_sync.py`.

Currently `series.json` has `0` required text patches against `v0.0.8` because all Navi VM adaptations are cleanly isolated in `overrides/`, `rootfs/`, and `../guest/`.
