#!/bin/bash
# Notes and CDSS under load (TC-CDSS-07): sends the text in transcripts/, waits for the note, then the CDSS draft.
#   ./run_notes.sh once    each transcript once, 1 user
#   ./run_notes.sh full    1, 3, 5, 10, 20 users for 5 minutes each
# Every job makes about 6 paid language model calls. Other levels: ARIA_STEPS=1,3 ARIA_STEP_MINUTES=10 ./run_notes.sh full
cd "$(dirname "$0")" || exit 1
export ARIA_MODE=cdss
. ./common.sh
case "$1" in
  once) one_user ;;
  full) steps 1,3,5,10,20 5 ;;
  *) sed -n '2,5p' "$0"; exit 1 ;;
esac
need_files transcripts
get_access
run_locust "notes_$1" "${USERS[@]}"
echo; echo "SPEED ($JOBS)"
.venv/bin/python summarize.py "$JOBS"
echo; echo "NOTES AND DRAFTS"
.venv/bin/python notes_check.py "$JOBS"
