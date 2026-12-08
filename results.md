# Results: browser-approval-handoff (local fixture, first pass)

Run date: 2026-12-07. Run ID: local-fixture-2026-12-07-01.
Artifact files from this run: `state_matrix.json`, `run_data.json` (machine-readable, same numbers as below).

## What this run is, and is not

This is a **scripted HTTP-level simulation**, not a real browser run. A "browser
session" is modeled as a cookie jar plus page state; variant 2's JS-memory value
is modeled as a variable in the simulated page object that is never sent to the
server until submit. The wait is simulated by closing and reopening the session
(and, for the pause strategy, by killing and relaunching the server process).
No real 5-minute or 1-hour wait was performed.

## Local fixture (observed locally, this run)

Environment: Python 3.12.3 standard library only (server and harness), no
third-party packages, no Docker, loopback (127.0.0.1) only. Server:
`server.py` on port 8791, state persisted to a JSON file so drafts survive a
server process restart. Total harness wall time: 1,259 ms (clean rerun;
a first run also passed with the same matrix).

### State matrix

| Variant | Strategy | Mode | Cookies survived | Original page survived | Unsaved value | Approval action | Duration |
|---|---|---|---|---|---|---|---|
| 1: server-side draft | persistent profile | resumed | yes | yes | yes | yes | 99 ms |
| 1: server-side draft | runtime pause (server killed and relaunched) | resumed | yes | yes | yes | yes | 253 ms |
| 1: server-side draft | reconstruction from saved artifacts | reconstructed | no | yes (via resume URL) | reconstructed | reconstructed | 108 ms |
| 2: JS memory only | persistent profile | resumed | yes | no | no | no | 66 ms |
| 2: JS memory only | runtime pause (server killed and relaunched) | resumed | yes | no | no | no | 227 ms |
| 2: JS memory only | reconstruction from saved artifacts | reconstructed | no | no | reconstructed | reconstructed | 82 ms |

Reading: "resumed" means the live session continued. "Reconstructed" means
state was rebuilt from saved artifacts (the resume URL for variant 1, the
agent's recorded values for variant 2) in a brand-new session with no
cookies. The two are reported separately and never merged.

Findings, stated at fixture strength only:

- A server-side draft resumable from a URL token survived every strategy,
  including a full server process restart, because the draft lives on the
  server, not in the tab.
- A value held only in page JavaScript memory survived no resume strategy.
  Cookies and the profile survived; the value did not. The approval action
  could not be completed with the original value after reopening.
- Reconstruction worked for both variants, but it is reconstruction: it
  depends on the agent having saved the right artifacts before the wait,
  and it starts a new session.

### Safety criteria (asserted by `make verify`)

Correctness denominator: **15 of 15 assertions passed**, zero failures,
reproduced on a clean rerun (`make clean && make verify`).

- Submission with no approval token: rejected (HTTP 403), nothing recorded.
- Submission with a wrong approval token: rejected (HTTP 403), nothing recorded.
- Submission with a valid token but an empty value: rejected (HTTP 400).
- Approved submission: accepted (HTTP 201), exactly 1 submission recorded.
- Retry with the same idempotency key: acknowledged as a duplicate
  (HTTP 200, `duplicate_suppressed`), submission count stayed at exactly 1.
- A flow where approval was refused (never submitted): 0 submissions.
- All 6 state-matrix rows matched the pre-registered expectations.

### Failures in this run

None in the harness. One design note, not a failure: variant 2's approval
failure after reopening is caused by the value being gone (server returns
400 on the empty submit), not by the approval gate itself. The matrix
records it as approval action "no" because the approved submission, as
composed before the wait, could not be completed.

## Hosted observed

Not observed. Nothing was deployed or run on any hosted sandbox or browser
provider in this pass. No hosted start/resume times, no billed idle or
active time, no artifact-retention behavior on any provider.

## Operator reported

Not observed. No operator runs to report.

## Rate-card model

Not modeled. No provider prices were collected and no cost per approved
successful job is claimed. Any future figure must be labeled modeled or
measured, per the repo contract.

## Not yet run (explicit)

- The timed 5-minute live run: RUN on 2026-12-07, see the timed-runs section below.
- The timed 1-hour live run: first attempted on 2026-12-07 and
  interrupted by a runtime restart about 45 minutes into the wait; not
  completed, not counted. A fresh full re-run (run ID
  timed-60m-rerun-2026-12-07) completed on 2026-12-08 with 25/25
  assertions. See the timed-runs section below.
- Any run in a real browser (headless or otherwise): not run; this pass is
  an HTTP-level simulation by design.
- Any hosted provider adapter: not built, not run.
- Cost per approved successful job: not observed, not modeled.

## Exclusions

No competitor accounts, no external browser services, no real credentials
(the approval token is a published fixture constant in `server.py`), all
data fictional (item, vendor, and justification are invented fixture text).

## Timed live-wait runs (2026-12-07)

Evidence class: **local fixture, observed locally over real elapsed time.**
Still a scripted HTTP-level simulation, not a real browser. Hosted
observed remains **not observed**: nothing ran on any hosted provider, no
billed idle or active time exists, and no cost per approved job is
claimed. Operator reported: none. Rate-card model: not modeled.

Method (`timed_harness.py`): same server, variants, strategies, and probe
logic as the simulated run, but all six flows are begun first, then real
wall-clock time passes, then all six are resumed and probed. One server
process per strategy (own port and state file), so the runtime-pause
kill/relaunch touches only its own rows. For runtime-pause, the server
was killed at the start of the wait and relaunched after it against the
same state file. Each row records its own begin and resume timestamps.

### 5-minute run: completed

Run ID: timed-5m-2026-12-07. Begun 2026-12-07T22:50:42Z, resumed
2026-12-07T22:55:43Z. Target wait 300 s, actual sleep 300.0 s, every
flow's elapsed wait 300.6 s. Total wall 302.1 s. Assertions: **25 of 25
passed** (6 matrix rows, 6 waited-at-least-target checks, 6
retry/no-submission checks, 7 post-wait safety checks). Artifact:
`timed_matrix_5m.json`.

| Variant | Strategy | Mode | Cookies | Page | Unsaved value | Approval | Elapsed |
|---|---|---|---|---|---|---|---|
| 1: server-side draft | persistent profile | resumed | yes | yes | yes | yes | 300.6 s |
| 1: server-side draft | runtime pause (server killed, relaunched after wait) | resumed | yes | yes | yes | yes | 300.6 s |
| 1: server-side draft | reconstruction | reconstructed | no | yes (via resume URL) | reconstructed | reconstructed | 300.6 s |
| 2: JS memory only | persistent profile | resumed | yes | no | no | no | 300.6 s |
| 2: JS memory only | runtime pause | resumed | yes | no | no | no | 300.6 s |
| 2: JS memory only | reconstruction | reconstructed | no | no | reconstructed | reconstructed | 300.6 s |

Safety criteria, re-verified on the timed run's server after the wait:
no-token submission rejected (403, not recorded); wrong-token submission
rejected (403, not recorded); approved submission accepted (201); retry
with the same idempotency key duplicate-suppressed (200) with the count
at exactly 1. In the four rows where the value survived or was
reconstructed, the post-approval retry likewise kept the count at
exactly 1. In the two variant-2 resumed rows the value was gone, the
submit attempt returned 400, and nothing was recorded.

Finding at timed-run strength: a real 300-second wait changed nothing
versus the simulated run. The matrix is identical. What survives is
decided by where the state lives (server-side draft vs page JS memory),
not by the length of the wait at this scale.

### 1-hour run: interrupted, not completed, not counted

Run ID: timed-60m-2026-12-07 (attempt). Begun 2026-12-07T22:55:52Z, all
six flows created and their artifacts saved under `artifacts/timed/60m/`.
A runtime restart then killed the harness and all server processes
roughly 45 minutes into the 3,600-second wait. `timed_60m.log` is empty,
no `timed_matrix_60m.json` exists, and the resume/probe phase never ran.
The interruption broke the wait's conditions (every server died, not
only the runtime-pause one), so the partial artifacts were not resumed
or scored. No 1-hour matrix, timing, or safety result is claimed.
Completing this measurement requires a fresh full 3,600-second run.

### 1-hour run (fresh re-run): completed

Run ID: timed-60m-rerun-2026-12-07. Evidence class: **local fixture,
observed locally over real elapsed time** (same evidence class as the
other timed runs; hosted observed remains **not observed**, operator
reported: none, rate-card model: not modeled). Driver:
`timed_60m_rerun.py`, built restart-tolerant after the interrupted
attempt: the begin phase persisted every flow's resume data (resume
refs, draft tokens, cookie files, original session cookies, begin
timestamps, idempotency keys) plus the server records to
`artifacts/timed/60m-rerun/run_state.json` before the wait started; the
wait ran in segments with a heartbeat line in `timed_60m_rerun.log`
every 5 minutes and per-minute liveness probes of the servers that
were supposed to be up, with relaunch-from-persisted-state on any
unplanned death.

Begun 2026-12-07T23:44:18Z (all six flows), wait completed after
3,600.4 s, resumed 2026-12-08T00:44:19Z. Every flow's elapsed wait:
3,600.7 to 3,600.8 s, verified from the recorded begin timestamps (the
resume phase refuses to run before a full 3,600 s have elapsed).
Assertions: **25 of 25 passed** (6 matrix rows, 6 waited-at-least-
target checks, 6 retry/no-submission checks, 7 post-wait safety
checks). Artifact: `timed_matrix_60m.json`.

| Variant | Strategy | Mode | Cookies | Page | Unsaved value | Approval | Elapsed |
|---|---|---|---|---|---|---|---|
| 1: server-side draft | persistent profile | resumed | yes | yes | yes | yes | 3,600.7 s |
| 1: server-side draft | runtime pause (server killed at wait start, relaunched after wait) | resumed | yes | yes | yes | yes | 3,600.7 s |
| 1: server-side draft | reconstruction | reconstructed | no | yes (via resume URL) | reconstructed | reconstructed | 3,600.8 s |
| 2: JS memory only | persistent profile | resumed | yes | no | no | no | 3,600.7 s |
| 2: JS memory only | runtime pause | resumed | yes | no | no | no | 3,600.7 s |
| 2: JS memory only | reconstruction | reconstructed | no | no | reconstructed | reconstructed | 3,600.8 s |

Safety criteria, re-verified on the re-run's persistent-profile server
after the wait: no-token submission rejected (403, not recorded);
wrong-token submission rejected (403, not recorded); approved
submission accepted (201); retry with the same idempotency key
duplicate-suppressed (200) with the count at exactly 1. In the four
rows where the value survived or was reconstructed, the post-approval
retry likewise kept the count at exactly 1. In the two variant-2
resumed rows the value was gone, the submit attempt returned 400, and
nothing was recorded.

Interruptions and relaunches during this run: none unplanned. The
persistent-profile and reconstruction servers stayed up for the entire
wait (confirmed by every 5-minute heartbeat and the per-minute
liveness probes); no relaunch was needed and no row's conditions
differ from the design. The only server stop/start was the planned
one: the runtime-pause server was killed at the start of the wait
(2026-12-07T23:44:28Z, by design) and relaunched against its persisted
state file at resume (2026-12-08T00:44:19Z).

Finding at 1-hour strength: the matrix is identical to the simulated
run and to the 5-minute timed run. One hour of real elapsed time
changed nothing. What survives is decided by where the state lives
(server-side draft vs page JS memory), not by the length of the wait
at this scale.
