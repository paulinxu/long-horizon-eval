#!/bin/sh
set -eu
exec python3 /tests/verify.py --task desktop_pc --version 3.0.0 --seed 0 \
    --image long-horizon-benchmark@sha256:a2b6e5b2aefa9af7eb55387ad60ee01e3b17176ce9d7bf186bdb741ac1690916 \
    --revision 2026-12-15
