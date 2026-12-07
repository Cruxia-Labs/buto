#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
#
# Time the ten-minute path on a cold machine: no uv, no Python, an empty cache.
#
#   sh scripts/ten_minutes.sh docker linux/amd64     a fresh Debian container (needs Docker)
#   sh scripts/ten_minutes.sh docker linux/arm64
#   sh scripts/ten_minutes.sh native                 this machine, with a new home folder and an empty cache
#
# Before buto is on a package index, the wheel in dist/ is used (run `uv build` first).
# A person also reads the output; this script measures only the machine's share of the time.
set -eu
MODE="${1:-native}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WHEEL="$(ls "$ROOT"/dist/buto-*.whl | head -1)"

WALK='
set -eu
T0=$(date +%s); LAST=$T0
step() { NOW=$(date +%s); printf "    [%3ss] %s\n" "$((NOW - LAST))" "$1"; LAST=$NOW; }
if ! command -v uvx >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null 2>&1
  . "$HOME/.local/bin/env"
fi
step "uv installed"
mkdir -p "$WORK" && cd "$WORK"
uvx -q --from "$WHEEL" buto demo > demo.txt 2>&1 || { cat demo.txt; exit 1; }
sed -n "5,13p" demo.txt | cut -c1-110
step "uvx buto demo"
uvx -q --offline --from "$WHEEL" buto verify | tail -1 | cut -c1-70
step "uvx --offline buto verify"
VALUE=$(grep "buto claim" demo.txt | sed "s/.*--value //")
uvx -q --offline --from "$WHEEL" buto claim --value "$VALUE" | head -1 | cut -c1-60 || true
step "uvx buto claim (a false claim)"
uvx -q --offline --from "$WHEEL" buto tamper | grep -c "buto verify  FAIL" | sed "s/^/    forgeries caught: /"
step "uvx buto tamper"
uvx -q er1-verify@1.0.1 buto-record/receipts/*.json | grep -c VERIFIED | sed "s/^/    entries accepted by er1-verify: /"
step "uvx er1-verify"
uvx -q --offline --from "$WHEEL" buto reopen specimen | grep -E "^PASS|replication.run" | cut -c1-110
step "uvx buto reopen specimen"
uvx -q --offline --from "$WHEEL" buto head | cut -c1-60
step "uvx buto head"
echo "    TOTAL machine time: $(( $(date +%s) - T0 )) s"
'

case "$MODE" in
  docker)
    PLATFORM="${2:-linux/amd64}"
    echo "== cold $PLATFORM container (debian:bookworm-slim, nothing installed)"
    docker run --rm --platform "$PLATFORM" -v "$(dirname "$WHEEL")":/dist:ro debian:bookworm-slim sh -c "
      apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq curl ca-certificates >/dev/null 2>&1
      export WHEEL=/dist/$(basename "$WHEEL") WORK=/root/walk
      $WALK"
    ;;
  native)
    COLD="$(mktemp -d)"
    echo "== this machine ($(uname -s) $(uname -m)), new home folder, empty cache"
    env -i PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$COLD" TMPDIR="${TMPDIR:-/tmp}" \
      WHEEL="$WHEEL" WORK="$COLD/walk" sh -c "$WALK"
    rm -rf "$COLD"
    ;;
  *) echo "usage: sh scripts/ten_minutes.sh docker <platform> | native" >&2; exit 2 ;;
esac
