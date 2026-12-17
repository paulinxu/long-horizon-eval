#!/bin/sh
set -eu
exec python3 /tests/verify.py --task desktop_pc --version 3.0.0 --seed 0 \
    --image long-horizon-benchmark@sha256:f6fcbec3ca5ddd06284d878828c01d0a1036e64614919780d1370d3949d2a36c \
    --revision 2026-12-15
