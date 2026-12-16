"""Aria Scribe load test. Each simulated user sends one job, waits for it to finish, pauses, and starts again.

ARIA_MODE   asr   recording -> transcript                        (TC-LOAD-02)
            cdss  text transcript -> note -> CDSS draft          (TC-CDSS-07)
            full  recording -> transcript -> note -> CDSS draft  (the single-user smoke test)

Start it with run_smoke.sh, run_speech.sh or run_notes.sh. The README lists the settings.
The key or token is read from the environment (ARIA_API_KEY or ARIA_BEARER) and is never written to a file.
"""
import csv
import itertools
import json
import os
import random
import time
import uuid
from pathlib import Path

import gevent
from locust import HttpUser, LoadTestShape, between, events, task
from locust.exception import StopUser

API = "/api/v1/transcription"
FINISHED = {"completed", "ready", "failed", "stale", "error", "cancelled"}
OK = {"completed", "ready"}
NEEDED = {  # the stages that must succeed for a job to count as ok
    "asr": ["asr_status"],
    "cdss": ["asr_status", "note_status", "cdss_status"],
    "full": ["asr_status", "note_status", "cdss_status"],
}

# ---------- settings
MODE = os.getenv("ARIA_MODE", "asr").lower()
if MODE not in NEEDED:
    raise SystemExit(f"ARIA_MODE must be one of: {', '.join(NEEDED)}")
MODEL = os.getenv("ARIA_MODEL", "paza-aria-clinical-v4")
LANGUAGE = os.getenv("ARIA_LANGUAGE", "auto")
STEPS = [int(n) for n in os.getenv("ARIA_STEPS", "").split(",") if n.strip()]  # users at each step
STEP_SECONDS = float(os.getenv("ARIA_STEP_MINUTES", "5")) * 60
ONCE = os.getenv("ARIA_ONCE", "0") == "1"  # send each input once, then stop
POLL_SECONDS = float(os.getenv("ARIA_POLL_SECONDS", "2"))
JOB_TIMEOUT = float(os.getenv("ARIA_JOB_TIMEOUT_SECONDS", "600"))  # for each stage of a job
# How long users may finish the job they are on after the run ends, so slow jobs are still recorded.
DRAIN_SECONDS = float(os.getenv("ARIA_DRAIN_SECONDS", str(len(NEEDED[MODE]) * JOB_TIMEOUT + 60)))
AUDIO_DIR = Path(os.getenv("ARIA_AUDIO_DIR", "audio"))
TRANSCRIPT_DIR = Path("transcripts")
RESULTS = Path("results")

# ---------- what to send
if MODE == "cdss":
    INPUT_DIR, TYPES = TRANSCRIPT_DIR, {".txt"}
else:
    INPUT_DIR, TYPES = AUDIO_DIR, {".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac"}
INPUTS = sorted(p for p in INPUT_DIR.glob("*") if p.suffix.lower() in TYPES and not p.name.startswith("."))
# Inputs are used in turn, not at random, so each one is sent about equally often at every load level.
next_input = iter(INPUTS) if ONCE else itertools.cycle(random.sample(INPUTS, len(INPUTS)))

# ---------- results file: one row per job
RUN_ID = time.strftime("%Y%m%d-%H%M%S")
JOBS_CSV = RESULTS / f"jobs_{MODE}_{RUN_ID}.csv"
OUTPUTS = RESULTS / "outputs" / RUN_ID
COLUMNS = ["run_id", "mode", "users_now", "users_level", "load_changed", "job_started", "input_file", "model",
           "transcript_id", "asr_status", "asr_s", "upload_s", "audio_duration_s", "note_status", "note_s",
           "cdss_status", "cdss_s", "total_s", "result", "error", "server_timing"]
OUTPUTS.mkdir(parents=True, exist_ok=True)
with open(JOBS_CSV, "w", newline="", encoding="utf-8") as f:
    csv.DictWriter(f, COLUMNS).writeheader()


def write_row(row):
    with open(JOBS_CSV, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, COLUMNS).writerow(row)


def save_output(kind, transcript_id, body):
    """Keep what Aria returned, so accuracy.py and notes_check.py can read it later."""
    path = OUTPUTS / f"{transcript_id}_{kind}.json"
    path.write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")


def seconds_since(start):
    return round(time.time() - start, 1)


# ---------- load over time, so each job is counted at the level it mostly ran at
load_samples = []  # (time, users asked for, users running)


def sample_load(runner):
    if runner.state in ("ready", "spawning", "running") and runner.target_user_count:
        level = runner.target_user_count
    else:  # stopping: the last level still applies while its jobs finish
        level = load_samples[-1][1] if load_samples else runner.user_count
    load_samples.append((time.time(), level, runner.user_count))


def load_during(start, end):
    """Return the level a job mostly ran at, and whether the real load differed from it for a noticeable time."""
    points = [s for s in list(load_samples) if start <= s[0] <= end]
    if not points:
        return "", False
    spans = [(b[0] - a[0], a[1], a[2]) for a, b in zip(points, points[1:])] or [(0, points[0][1], points[0][2])]
    time_at = {}
    for seconds, level, _ in spans:
        time_at[level] = time_at.get(level, 0) + seconds
    main_level = max(time_at, key=time_at.get)
    off_level = sum(seconds for seconds, _, running in spans if running != main_level)
    return main_level, off_level > max(2, 0.05 * (end - start))


@events.init.add_listener
def set_drain_time(environment, **_):
    environment.stop_timeout = max(environment.stop_timeout or 0, DRAIN_SECONDS)


@events.test_start.add_listener
def watch_load(environment, **_):
    def loop():
        while environment.runner.state not in ("stopped", "cleanup"):
            sample_load(environment.runner)
            gevent.sleep(1)
    load_samples.clear()
    gevent.spawn_later(0.1, loop)


@events.test_stop.add_listener
def show_results_file(**_):
    print(f"\nPer-job results: {JOBS_CSV}")


def auth_header():
    if os.getenv("ARIA_BEARER"):
        return {"Authorization": f"Bearer {os.environ['ARIA_BEARER']}"}
    if os.getenv("ARIA_API_KEY"):
        return {"X-API-Key": os.environ["ARIA_API_KEY"]}
    raise SystemExit("Set ARIA_API_KEY or ARIA_BEARER first.")


class AriaUser(HttpUser):
    wait_time = between(1, 5)

    def on_start(self):
        self.client.headers.update(auth_header())
        if not INPUTS:
            raise SystemExit(f"Nothing to send: put files ({', '.join(sorted(TYPES))}) in {INPUT_DIR}/ first.")

    @task
    def job(self):
        source = next(next_input, None)
        if source is None:  # ARIA_ONCE: everything has been sent
            gevent.spawn(self.environment.runner.quit)
            raise StopUser()
        row = {"run_id": RUN_ID, "mode": MODE, "users_now": self.environment.runner.user_count,
               "job_started": time.strftime("%H:%M:%S"), "input_file": source.name}
        start = time.time()
        sample_load(self.environment.runner)
        try:
            transcript_id = self.paste_text(source, row) if MODE == "cdss" else self.transcribe(source, row)
            if MODE != "asr" and row["asr_status"] in OK:
                note_id = self.make_note(transcript_id, row)
                if row["note_status"] in OK:
                    self.make_draft(note_id, transcript_id, row)
        except Exception as e:  # record the job as failed and keep the user going
            row["error"] = f"{type(e).__name__}: {e}"[:300]
        except gevent.GreenletExit:  # still running when the drain time ran out
            if time.time() - start < 1:  # it began as the run was stopping: not a real job
                raise
            row["error"] = "cut off: run stopped before the job finished"
            self.finish(row, start)
            raise
        self.finish(row, start)

    # ---------- the stages of a job
    def transcribe(self, recording, row):
        start = time.time()
        row.update(model=MODEL, asr_status="unfinished")  # "unfinished" stays if the job is cut off in this stage
        with open(recording, "rb") as f:
            transcript_id = self.send("asr_status", row, 202, "transcript_id", f"{API}/transcripts",
                                      name="POST transcripts (upload)",
                                      headers={"Idempotency-Key": str(uuid.uuid4())},
                                      files={"file": (recording.name, f)},
                                      data={"model": MODEL, "language": LANGUAGE, "prompt": ""})
        if not transcript_id:
            return None
        row.update(transcript_id=transcript_id, upload_s=seconds_since(start))
        body = self.wait_for("asr", row, start, f"{API}/transcripts/{transcript_id}", "transcript_status",
                             "error_message", "GET transcript (poll)", "speech: upload -> transcript")
        row["audio_duration_s"] = body.get("audio_duration_s", "")
        row["server_timing"] = json.dumps(body["timing"])[:500] if body.get("timing") else ""
        save_output("transcript", transcript_id, body)
        return transcript_id

    def paste_text(self, transcript, row):
        start = time.time()
        row.update(model="pasted", asr_status="unfinished")
        # Aria can reuse a saved answer for text it has seen, which would look faster than it is. A random first
        # line makes every transcript new.
        text = (f"Doctor: Good morning. Your queue number is {random.randrange(10000, 99999)}.\n"
                + transcript.read_text(encoding="utf-8"))
        transcript_id = self.send("asr_status", row, 201, "transcript_id", f"{API}/pasted-transcripts",
                                  name="POST pasted-transcripts", json={"transcript_text": text})
        if transcript_id:
            row.update(transcript_id=transcript_id, asr_status="completed", asr_s=seconds_since(start))
        return transcript_id

    def make_note(self, transcript_id, row):
        start = time.time()
        row["note_status"] = "unfinished"
        note_id = self.send("note_status", row, 202, "consultation_note_version_id",
                            f"{API}/transcripts/{transcript_id}/consultation-note-versions", name="POST note")
        if note_id:
            body = self.wait_for("note", row, start, f"{API}/consultation-note-versions/{note_id}", "note_status",
                                 "status_text", "GET note (poll)", "note: transcript -> note")
            save_output("note", transcript_id, body)
        return note_id

    def make_draft(self, note_id, transcript_id, row):
        start = time.time()
        row["cdss_status"] = "unfinished"
        draft_id = self.send("cdss_status", row, 202, "decision_support_request_id",
                             f"{API}/consultation-note-versions/{note_id}/decision-support-requests",
                             name="POST CDSS draft")
        if draft_id:
            body = self.wait_for("cdss", row, start, f"{API}/decision-support-requests/{draft_id}", "draft_status",
                                 "status_text", "GET CDSS draft (poll)", "cdss: note -> draft")
            save_output("cdss", transcript_id, body)

    # ---------- helpers
    def send(self, status_column, row, expected, id_field, url, **request):
        """Start one stage. Returns the id Aria gives it, or None if Aria refused."""
        with self.client.post(url, catch_response=True, **request) as r:
            if r.status_code == expected:
                return r.json()[id_field]
            r.failure(f"HTTP {r.status_code}: {r.text[:200]}")
            row[status_column] = f"http_{r.status_code}"
            return None

    def wait_for(self, stage, row, start, url, status_field, error_field, request_name, stage_name):
        """Ask for the status until the stage finishes or times out. Records the result and returns the last answer."""
        status, body, waiting_since = "timeout", {}, time.time()
        while time.time() - waiting_since < JOB_TIMEOUT:
            with self.client.get(url, name=request_name, catch_response=True) as r:
                if r.status_code == 200:
                    answer = r.json()
                    if str(answer.get(status_field, "")).lower() in FINISHED:
                        status, body = answer[status_field].lower(), answer
                        break
                else:
                    r.failure(f"HTTP {r.status_code}: {r.text[:200]}")
            time.sleep(POLL_SECONDS)
        row.update({f"{stage}_status": status, f"{stage}_s": seconds_since(start)})
        if status == "failed":
            row["error"] = (body.get(error_field) or "")[:300]
        self.report(stage_name, start, None if status in OK else f"{stage_name}: {status}")
        return body

    def finish(self, row, start):
        sample_load(self.environment.runner)
        row["users_level"], changed = load_during(start, time.time())
        row["load_changed"] = "yes" if changed else ""
        row["total_s"] = seconds_since(start)
        ok = all(row.get(column) in OK for column in NEEDED[MODE]) and not row.get("error")
        row["result"] = "ok" if ok else "failed"
        self.report(f"{MODE}: whole job", start, None if ok else row.get("error") or "job failed")
        write_row(row)

    def report(self, name, start, error):
        """Add a whole stage or job to Locust's own table, as a request of type JOB."""
        self.environment.events.request.fire(
            request_type="JOB", name=name, response_time=(time.time() - start) * 1000, response_length=0,
            exception=Exception(error) if error else None, context={})


if STEPS:
    class StepLoad(LoadTestShape):
        """Hold each number of users in ARIA_STEPS for ARIA_STEP_MINUTES."""

        def tick(self):
            step = int(self.get_run_time() // STEP_SECONDS)
            return (STEPS[step], STEPS[step]) if step < len(STEPS) else None
