#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST=${1:-${TMPDIR:-/project/tmp}/ppo-fixture-repos/stage3-probes}
rm -rf "$DEST"
mkdir -p "$(dirname "$DEST")"
git clone -q "$ROOT/stage3-probes.bundle" "$DEST"
