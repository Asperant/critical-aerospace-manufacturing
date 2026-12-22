#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 <world-id> <simulation-run-id> <branch-id>" >&2
  exit 2
fi

world_id=$1
simulation_run_id=$2
branch_id=$3

twin-rebuild --mode full \
  --world-id "$world_id" \
  --simulation-run-id "$simulation_run_id" \
  --branch-id "$branch_id"

twin-rebuild --mode partial \
  --world-id "$world_id" \
  --simulation-run-id "$simulation_run_id" \
  --branch-id "$branch_id"
