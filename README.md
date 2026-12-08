# Kaarobarnama Studio

Daily research, approval and production pipeline for the Kaarobarnama channel.
Five Reels/Shorts a day from topics you approve; long-form documentaries are
planned separately in the Long-form Studio section.

**Publishing is off by default.** With `PUBLISHING_ENABLED=false` every upload is
a dry run. Nothing reaches YouTube or Instagram without all five approvals
(topic, script, voiceover, final video, upload) on the exact current files.

## Status

| Phase | What | State |
| --- | --- | --- |
| 1 | Database, approval gates, job queue, usage guard, upload preflight, fakes, tests | Done |
| 2 | YouTube API collector, quota ledger, scoring, research import, cloud task instructions | Code done; waiting on YouTube API key and GitHub |
| 3 | Topic selection and briefs | |
| 4 | Hindi Reel scripts, claims, revisions | |
| 5 | Voiceover (Piper preview, ElevenLabs final) | |
| 6 | Storyboard, visuals, render, compliance report | |
| 7 | Upload package, YouTube uploader, Instagram package | |
| 8 | Analytics and learning | |
| — | Next.js dashboard | built alongside phases 2-7 |

## Install (Windows, desktop)

Needs Python 3.12+ and Git.

```powershell
cd "D:\z fun\Daily-Shorts-reels"
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env      # then edit .env
alembic upgrade head        # creates data\studio.db
pytest                      # all tests must pass
```

Run the API (dashboard backend) and the worker in two terminals:

```powershell
uvicorn studio.api.app:create_app --factory --host 127.0.0.1 --port 8765
python -m studio.worker
```

## Daily flow

| Time IST | Where | What |
| --- | --- | --- |
| 06:00-09:45 | Cloud (Claude scheduled tasks) | Research, scoring, 10 topic briefs, 5 Reel script drafts, committed to the inbox repo |
| 10:30 | Desktop | Worker starts, pulls the inbox, imports it, resumes unfinished jobs |
| Daytime | Desktop | You approve; voice, render, upload preparation run between gates |
| before 17:30 | Desktop | Approved uploads go up as private with a scheduled publish time |
| 17:40 | Desktop | Backup (`python scripts\backup.py`) |

## Usage guard (stop at 80%)

Every automated step checks the limits it can read and stops at
`USAGE_STOP_PERCENT` (80). A limit that cannot be read is shown as
"not readable" and the step runs on fixed per-run caps instead.

To let the desktop read your Claude plan usage, set Claude Code's status line to
`scripts/claude_statusline.py` (instructions at the top of that file). It saves
`rate_limits.five_hour` and `rate_limits.seven_day` percentages to
`data/claude_usage.json`; readings older than 15 minutes count as not readable.

## Safety rules (enforced in code, covered by tests)

- `PUBLISHING_ENABLED=false` by default: uploads are dry runs.
- The real YouTube client refuses to be created during tests or while publishing is off.
- Approvals are bound to SHA-256 hashes; any change clears that approval and every later one.
- Only you can approve (`actor="system"` is refused); silence and timers never approve.
- Upload needs: all five gates, a compliance report for that exact video with no open
  high-risk issue, a future `publishAt` (private) unless immediate-public is doubly enabled,
  no duplicate on the channel, and the file on disk matching the approved hash.
- Metrics that a source did not return are stored as unavailable, never estimated.

## Layout

```
studio/            Python package
  models.py        24 tables (research, topics, production, gates, publishing, system)
  gates.py         approval state machine
  jobs.py          restart-safe job queue with leases and idempotency keys
  usage_guard.py   80% stop
  quota.py         YouTube quota ledger (pauses before going over)
  scheduling.py    publish slots 60-120 min apart inside your window
  uploader.py      preflight + dry run + upload
  inbox.py         imports the cloud tasks' daily output
  research/        YouTube collector, scoring model, research import, CLI
  api/app.py       local API for the dashboard
  integrations/    YouTube interface, fake and guarded real client
migrations/        Alembic migrations
cloud/             instructions for the scheduled cloud tasks
scripts/           status line usage capture, backup
tests/             pytest suite
```

## Backup and restore

`python scripts\backup.py` writes `backups\<stamp>\studio.db` and a media manifest,
keeping 14 days. To restore: stop the API and worker, copy the backup's `studio.db`
to `data\studio.db`, start them again.
