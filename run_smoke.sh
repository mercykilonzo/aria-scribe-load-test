#!/bin/bash
# Smoke test: one user, one job through every stage, with the made-up recording in smoke_audio/.
#   ./run_smoke.sh
cd "$(dirname "$0")" || exit 1
export ARIA_MODE=full ARIA_ONCE=1 ARIA_STEPS= ARIA_AUDIO_DIR=smoke_audio
NEED_MINUTES=10
. ./common.sh
get_access
run_locust smoke -u 1 -r 1
.venv/bin/python summarize.py "$JOBS"
echo
if [ "$(grep -c ',ok,' "$JOBS")" = 1 ]; then echo "SMOKE TEST PASSED"
else echo "SMOKE TEST FAILED - details in results/smoke.log"; exit 1; fi
