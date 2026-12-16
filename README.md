# Aria Scribe load test

Load tests for the Aria Scribe API on the development server (`dev-ai-gpu.ginja.ai`), built with
[Locust](https://locust.io). They measure how speed, failures and transcript accuracy change as more people use Aria at
the same time.

Results from 15 December 2026: [Aria Scribe load test report](https://claude.ai/artifact/XgyJP9BAq1MGpKiSnJJ7D9)
(ask the owner for access).

| Test case | What each simulated user does | Run on 15 December with |
|---|---|---|
| TC-LOAD-02: speech | uploads a recording and waits for the transcript | `./run_speech.sh once`, `trial`, `big` |
| TC-CDSS-07: notes and CDSS | sends a text transcript, then waits for the note and the CDSS draft | `./run_notes.sh once`, `full` |
| Smoke test | one job through every stage | `./run_smoke.sh` |

TC-INTG-03 (the whole pipeline under load) has not been run and is not included.

## Set up

You need macOS or Linux, Python 3.10 or newer, and an Aria API key or access token. Locust is installed into `.venv`
on the first run.

Recordings and scripts are not in this repository. Add your own:

| Folder | What to put in it | Used by |
|---|---|---|
| `audio/` | recordings (wav, mp3, m4a, webm, ogg, flac) | speech test |
| `references/` | the correct wording of each recording, as a `.txt` with the same name (`case1.m4a` → `case1.txt`) | accuracy score |
| `transcripts/` | consultations as `.txt` | notes and CDSS test |

Write one turn per line, starting with `Doctor:` or `Patient:`. Use made-up consultations only, never real patients.

## Run

Tell the Aria team before each run, because it slows the server for everyone. Start with the smoke test.

```bash
./run_smoke.sh          # 1 job, all stages, with the made-up recording in smoke_audio/

./run_speech.sh once    # each recording once, 1 user: the baseline for accuracy
./run_speech.sh trial   # 1, 2, 3 users for 10 minutes each
./run_speech.sh big     # 5, 10, 20 users for 20 minutes each

./run_notes.sh once     # each transcript once, 1 user
./run_notes.sh full     # 1, 3, 5, 10, 20 users for 5 minutes each
```

- **Key or token:** the script asks for it and checks it before sending anything. It can save it in `~/.aria_token`,
  outside this folder; delete that file to forget it. You can also set `ARIA_API_KEY` or `ARIA_BEARER`.
- **Cost:** each notes job makes about 6 paid language model calls. The full run on 15 December made about 510.
- **Upload speed:** speech tests send large files. On a slow connection the uploads, not Aria, become the limit.
- **Stopping:** Ctrl-C ends the run. Users first finish the job they are on, so it can take a while.

## Read the results

Each run prints its tables and saves everything in `results/`, which is never committed:

- `jobs_<mode>_<time>.csv`: one row per job, with the time of each stage, the result and any error
- `outputs/<time>/`: every transcript, note and CDSS draft Aria returned
- `<run>.log`: Locust's own output

**Speed** (`summarize.py`), one line per number of users:

- `p50` is the typical time and `p95` the time 95% of jobs stayed under. Failed jobs count as the slowest.
- `upload` is your connection. `after_upload` is the server: waiting in line plus transcription.
- `load_changed` counts jobs that ran while the number of users was changing. If it is high, use longer steps.

**Accuracy** (`accuracy.py`), speech tests only:

- `word_error_rate`: wrong, missing or extra words compared with the reference; 0% is perfect. Numbers and short forms
  written differently count as the same ("one six four" = "164").
- `exact_word_error`: the same, but differences in how words and numbers are written also count.
- `changed_vs_1_user`: the difference from the latest `once` run, which shows the effect of load alone.

**Notes and drafts** (`notes_check.py`), notes test only:

- `reused_answers` should be 0. Otherwise Aria answered from saved results and the times look too good.
- The rest shows the size of the notes, the time of each step inside Aria and the diagnosis codes at each level.
- It does not judge whether a note is right. A clinician must do that.

To print the tables again: `.venv/bin/python summarize.py results/jobs_<mode>_<time>.csv`

## Settings

Set these before the command, for example `ARIA_STEPS=1,2,4 ARIA_STEP_MINUTES=15 ./run_speech.sh trial`.

| Variable | Default | Meaning |
|---|---|---|
| `ARIA_STEPS` | depends on the run | number of users at each step |
| `ARIA_STEP_MINUTES` | depends on the run | minutes per step; make it several times longer than one job |
| `ARIA_HOST` | `https://dev-ai-gpu.ginja.ai` | server to test |
| `ARIA_MODEL` | `paza-aria-clinical-v4` | speech model |
| `ARIA_LANGUAGE` | `auto` | language sent with each recording |
| `ARIA_POLL_SECONDS` | 2 | how often to check whether a job is done |
| `ARIA_JOB_TIMEOUT_SECONDS` | 600 | a stage that takes longer counts as failed |
| `ARIA_DRAIN_SECONDS` | 1800 for speech, 1860 for notes | how long the last jobs may take to finish after the run ends |

## Files

| File | Purpose |
|---|---|
| `locustfile.py` | the simulated user and the API calls |
| `run_smoke.sh`, `run_speech.sh`, `run_notes.sh` | one command per test |
| `common.sh` | shared by the three: key or token, Locust install, starting a run |
| `summarize.py`, `accuracy.py`, `notes_check.py` | the result tables |
