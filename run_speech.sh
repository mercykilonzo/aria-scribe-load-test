#!/bin/bash
# Speech under load (TC-LOAD-02): sends the recordings in audio/ and scores the transcripts.
#   ./run_speech.sh once    each recording once, 1 user: the baseline later runs are compared with
#   ./run_speech.sh trial   1, 2, 3 users for 10 minutes each
#   ./run_speech.sh big     5, 10, 20 users for 20 minutes each
# Other levels: ARIA_STEPS=1,2,4 ARIA_STEP_MINUTES=15 ./run_speech.sh trial
cd "$(dirname "$0")" || exit 1
# Large recordings take minutes to upload: give the last jobs up to 30 minutes to finish.
export ARIA_MODE=asr ARIA_DRAIN_SECONDS="${ARIA_DRAIN_SECONDS:-1800}"
. ./common.sh
case "$1" in
  once)  one_user ;;
  trial) steps 1,2,3 10 ;;
  big)   steps 5,10,20 20 ;;
  *) sed -n '2,6p' "$0"; exit 1 ;;
esac
need_files audio
get_access
run_locust "speech_$1" "${USERS[@]}"
BASELINE=results/baseline_speech.txt
echo; echo "SPEED ($JOBS)"
.venv/bin/python summarize.py "$JOBS"
echo; echo "ACCURACY"
if [ "$1" != once ] && [ -s "$BASELINE" ]; then
  .venv/bin/python accuracy.py "$JOBS" --baseline "$(cat "$BASELINE")"
else
  .venv/bin/python accuracy.py "$JOBS"
fi
if [ "$1" = once ]; then echo "$JOBS" > "$BASELINE"; fi
