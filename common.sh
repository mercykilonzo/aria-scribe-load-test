# Shared by run_smoke.sh, run_speech.sh and run_notes.sh. Not meant to be run on its own.
HOST="${ARIA_HOST:-https://dev-ai-gpu.ginja.ai}"
TOKEN_FILE="$HOME/.aria_token"  # outside this folder, so it cannot be committed
NEED_MINUTES="${NEED_MINUTES:-15}"  # how long the access token must still last
USERS=()
export PYTHONDONTWRITEBYTECODE=1
mkdir -p results

one_user() {  # send every input once, with a single user
  export ARIA_ONCE=1 ARIA_STEPS=
  USERS=(-u 1 -r 1)
}

steps() {  # steps <users at each step> <minutes per step>; ARIA_STEPS and ARIA_STEP_MINUTES override them
  export ARIA_ONCE=0 ARIA_STEPS="${ARIA_STEPS:-$1}" ARIA_STEP_MINUTES="${ARIA_STEP_MINUTES:-$2}"
  local total
  total=$(python3 -I -c 'import sys; print(int(sum(int(n) > 0 for n in sys.argv[1].split(",")) * float(sys.argv[2])))' \
    "$ARIA_STEPS" "$ARIA_STEP_MINUTES" 2>/dev/null) ||
    { echo "ARIA_STEPS should look like 1,3,5 and ARIA_STEP_MINUTES like 10."; exit 1; }
  NEED_MINUTES=$((total + 25))
  echo "Users: $ARIA_STEPS, $ARIA_STEP_MINUTES minutes each."
}

need_files() {
  [ -n "$(find "$1" -maxdepth 1 -type f ! -name '.*' 2>/dev/null)" ] || { echo "Put files in $1/ first."; exit 1; }
}

minutes_left() {  # whole minutes until an access token expires; nothing if it is an API key
  printf %s "$1" | python3 -I -c '
import base64, json, sys, time
try:
    part = sys.stdin.read().split(".")[1]
    print(int((json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"] - time.time()) // 60))
except Exception: pass'
}

# Uses ARIA_BEARER or ARIA_API_KEY if set, then the saved key or token, then asks. Checks it before anything is sent.
get_access() {
  local secret="" left="" answer="" saved=""
  if [ -z "$ARIA_API_KEY" ] && [ -z "$ARIA_BEARER" ]; then
    if [ -s "$TOKEN_FILE" ]; then
      secret="$(cat "$TOKEN_FILE")"; left="$(minutes_left "$secret")"; saved=1
      if [ -n "$left" ] && [ "$left" -lt "$NEED_MINUTES" ]; then
        echo "The saved token has $left minutes left; this run can need $NEED_MINUTES."
        secret=""; saved=""
      else echo "Using the saved key or token."; fi
    fi
    if [ -z "$secret" ]; then
      # -n reads character by character: a normal terminal line is cut at 1024 characters, shorter than a token.
      read -r -s -n 16384 -p "Aria API key or access token (hidden, then Enter): " secret; echo
      secret="${secret//$'\e[200~'/}"; secret="${secret//$'\e[201~'/}"  # marks some terminals put round pasted text
      secret="${secret//[[:space:]]/}"; secret="${secret#Bearer}"
      [ -n "$secret" ] || { echo "Nothing entered, nothing was sent."; exit 1; }
      left="$(minutes_left "$secret")"
      if [ -n "$left" ] && [ "$left" -lt "$NEED_MINUTES" ]; then
        read -r -p "It has $left minutes left; this run can need $NEED_MINUTES. Run anyway? (y/N) " answer
        case "$answer" in y|Y|yes) ;; *) echo "Nothing was sent."; exit 1 ;; esac
      fi
      read -r -p "Save it on this computer so you are not asked next time? (y/N) " answer
      case "$answer" in
        y|Y|yes) rm -f "$TOKEN_FILE"; (umask 077; printf %s "$secret" > "$TOKEN_FILE"); saved=1 ;;
      esac
    fi
    case "$secret" in
      eyJ*.*.*) export ARIA_BEARER="$secret" ;;
      *)        export ARIA_API_KEY="$secret" ;;
    esac
  fi
  # Asks for a transcript that does not exist: 401 or 403 means the key or token is refused. The header goes to curl
  # through a pipe, so it never shows in the list of running programs.
  answer=$(
    if [ -n "$ARIA_BEARER" ]; then printf 'header = "Authorization: Bearer %s"\n' "$ARIA_BEARER"
    else printf 'header = "X-API-Key: %s"\n' "$ARIA_API_KEY"; fi |
      curl -s -o /dev/null -m 30 -w '%{http_code}' -K - \
        "$HOST/api/v1/transcription/transcripts/00000000-0000-4000-8000-000000000000"
  )
  case "$answer" in
    401|403) echo "Aria refused this key or token, so nothing was sent. Get a new one and try again."
             if [ -n "$saved" ]; then rm -f "$TOKEN_FILE"; fi
             exit 1 ;;
    000) echo "Could not reach $HOST. Nothing was sent."; exit 1 ;;
  esac
}

run_locust() {  # run_locust <log name> [locust options]; sets JOBS to the new results file
  local log="results/$1.log"; shift
  if ! .venv/bin/python -c 'import locust' 2>/dev/null; then
    echo "First run: installing Locust into .venv ..."
    python3 -m venv .venv && .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt || exit 1
  fi
  # Keep a Mac awake until this script ends (closing the lid still makes it sleep).
  if command -v caffeinate >/dev/null; then caffeinate -i -w $$ & fi
  echo "Running against $HOST. Progress: $log. Ctrl-C stops it."
  local before; before=$(ls results/jobs_*.csv 2>/dev/null)
  .venv/bin/python -m locust -f locustfile.py --headless --only-summary -H "$HOST" "$@" > "$log" 2>&1
  JOBS=$(ls -t results/jobs_*.csv 2>/dev/null | head -1)
  if [ -z "$JOBS" ] || printf '%s\n' "$before" | grep -qxF "$JOBS"; then
    echo "The run did not start. Last log lines:"; tail -20 "$log"; exit 1
  fi
}
