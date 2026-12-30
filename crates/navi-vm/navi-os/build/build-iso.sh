#!/usr/bin/env bash
# Reproducible offline-capable Navi OS 0.1.0 installer ISO & QCOW2 builder.
# Runs strictly inside an isolated staging directory; never writes to host disks
# or the read-only Acer recovery reference.
set -euo pipefail
umask 022

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
NAVI_OS_DIR=$(cd -- "$SCRIPT_DIR/.." && pwd -P)
REPO_ROOT=$(cd -- "$NAVI_OS_DIR/../../.." && pwd -P)

PROFILE="${NAVI_OS_PROFILE:-worker}"
OUT_DIR="${1:-}"
[[ -n "$OUT_DIR" ]] || { echo "Usage: $0 <output-dir>" >&2; exit 2; }
mkdir -p "$OUT_DIR"

echo "[navi-os] Exporting verified upstream T3 OS v0.0.8..."
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/navi-os-iso.XXXXXX")
trap 'rm -rf -- "$STAGE"' EXIT

python3 -I -B "$REPO_ROOT/scripts/export-t3os.py" "$STAGE/t3os"
echo "[navi-os] Building deterministic Navi OS rootfs overlay, SBOM, and SHA256SUMS..."
python3 -I -B "$SCRIPT_DIR/build_image.py" \
  --output "$OUT_DIR" \
  --profile "$PROFILE"

echo "[navi-os] Verifying clean-machine build reproducibility..."
python3 -I -B "$SCRIPT_DIR/build_image.py" \
  --profile "$PROFILE" \
  --verify-reproducibility

if [[ -n "${BASE_ISO:-}" && -f "${BASE_ISO}" ]]; then
  echo "[navi-os] Optional BASE_ISO supplied ($BASE_ISO); preparing offline T3OS+NaviOS installer..."
  export T3OS_INSTALL_PING=0
  export DO_NOT_TRACK=1
  export T3OS_USER="${T3OS_USER:-navi}"
  export T3OS_HOSTNAME_PREFIX="navi-os"
  # Generate an isolated ephemeral SSH key if none provided so no personal key leaks.
  if [[ -z "${SSH_KEYS_FILE:-}" && -z "${GITHUB_USER:-}" ]]; then
    ssh-keygen -q -t ed25519 -N "" -C "navi-os-build" -f "$STAGE/build_ed25519"
    export SSH_KEYS_FILE="$STAGE/build_ed25519.pub"
    export T3OS_HOME="$STAGE/t3os-home"
  fi
  export OUT_ISO="$OUT_DIR/navi-os-$(cat "$NAVI_OS_DIR/VERSION")-${PROFILE}-installer.iso"
  bash "$STAGE/t3os/stick/build.sh"
fi

echo "[navi-os] Build complete in $OUT_DIR"
