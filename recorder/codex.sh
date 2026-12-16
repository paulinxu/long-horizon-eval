#!/bin/sh
# Harbor owns the deadline. An independent bound prevents a detached Docker
# exec process from issuing commands after a host-side timeout.
if [ "$1" = exec ] && [ -n "${LHE_SECONDS:-}" ]; then
    exec timeout --signal=INT --kill-after=3s "${LHE_SECONDS}s" /opt/codex/bin/codex "$@"
fi
exec /opt/codex/bin/codex "$@"
