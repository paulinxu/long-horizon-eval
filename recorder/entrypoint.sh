#!/bin/bash
set -eu
exec "${ISAACLAB_PATH}/isaaclab.sh" -p /opt/record/simulator.py "$@"
