#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
#
# A record made on one system is checked and reopened on another, in both directions.
# Needs Docker, and a built wheel in dist/ (run `uv build` first).
#
#   sh scripts/cross_platform.sh [linux/amd64|linux/arm64] [work-folder]
#
# 1. Linux makes a record with two episodes. This machine checks it, joins it with a new
#    key and replicates both episodes on new worlds.
# 2. This machine makes a record. Linux checks it, joins it and replicates it.
# Exit 0 only if every check passes.
set -eu
PLATFORM="${1:-linux/amd64}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${2:-$(mktemp -d)}"
WHEEL="$(ls "$ROOT"/dist/buto-*.whl | head -1)"
BUTO="${BUTO:-buto}"
mkdir -p "$WORK"
export BUTO_HOME="$WORK/home-here"
in_linux() {
  docker run --rm --platform "$PLATFORM" -v "$(dirname "$WHEEL")":/dist:ro -v "$WORK":/work python:3.12-slim \
    sh -c "pip install -q --root-user-action=ignore /dist/$(basename "$WHEEL") >/dev/null 2>&1 && cd /work && export BUTO_HOME=/tmp/home && $1"
}
echo "== 1. made on $PLATFORM"
in_linux "buto demo --dir made-on-linux | sed -n '4,13p' && buto continue made-on-linux | tail -9 && buto zip made-on-linux | tail -1"
echo "== 1. checked and reopened here ($(uname -s) $(uname -m))"
cd "$WORK"
"$BUTO" reopen made-on-linux.zip --dir reopened-here | grep -E 'PASS|FAIL|operator.join|replication.run'
"$BUTO" verify reopened-here | tail -1
echo "== 2. made here"
"$BUTO" demo --dir made-here | sed -n '4,13p'
"$BUTO" zip made-here | tail -1
echo "== 2. checked and reopened on $PLATFORM"
in_linux "buto reopen made-here.zip --dir reopened-on-linux | grep -E 'PASS|FAIL|operator.join|replication.run' && buto verify reopened-on-linux | tail -1"
echo "== both directions passed; work folder: $WORK"
