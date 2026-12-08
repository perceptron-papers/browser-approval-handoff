#!/usr/bin/env python3
"""Restart-tolerant 1-hour timed run for browser-approval-handoff.

Fresh re-run of the interrupted timed-60m-2026-12-07 attempt. Design:

- Phase "begin": starts one detached server per strategy (own port and
  state file), begins all six flows, and writes EVERY flow's resume data
  (flow_id, resume URL/ref, draft token where applicable, cookie file,
  original session cookie, begin timestamp, idempotency key) plus the
  server records (port, base, state file, pid) to run_state.json on disk
  BEFORE the wait starts.
- Phase "wait": proceeds in 60-second segments until every flow's begin
  timestamp is a full WAIT_SECONDS in the past. Appends a heartbeat line
  to the run log at least every 300 seconds. Each segment it probes the
  servers that are supposed to be up (persistent-profile and
  reconstruction; the runtime-pause server is down by design during the
  wait). If one has died (e.g. a runtime restart), it relaunches the
  server process against its EXISTING state file (the fixture server
  persists drafts to that file, so server-side state survives
  legitimately), records the relaunch with its time in the log and in
  run_state.json, and marks the affected strategies so their rows are
  labeled honestly in the final matrix.
- Phase "resume": refuses to run until the recorded begin timestamps
  prove WAIT_SECONDS of real elapsed time. Relaunches the runtime-pause
  server (planned) and any other server that is down, against the
  existing state files, then probes all six flows and runs the same
  safety suite as timed_harness.py (25 assertions total).

Phases can be run separately (`begin`, `wait`, `resume`) so a killed
driver can be restarted mid-wait without losing the run; `run-all`
chains them. Elapsed time is never fabricated: it is computed only from
the begin timestamps persisted in run_state.json.
"""

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import timed_harness as th  # Client, submit, get_state, submissions_by_idem, EXPECTED, STRATEGIES, iso

WAIT_SECONDS = 3600
LABEL = "60m-rerun"
PORT_BASE = 8811  # persistent 8811, runtime-pause 8813, reconstruction 8815
RUN_DIR = os.path.join(HERE, "artifacts", "timed", LABEL)
STATE_PATH = os.path.join(RUN_DIR, "run_state.json")
LOG_PATH = os.path.join(HERE, "timed_60m_rerun.log")
OUT_PATH = os.path.join(HERE, "timed_matrix_60m.json")
ITEM, QTY, JUST = th.ITEM, th.QTY, th.JUSTIFICATION


def log(msg):
    line = f"{th.iso(time.time())} {msg}"
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def load_state():
    with open(STATE_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_PATH)


def record_event(state, kind, detail):
    state.setdefault("events", []).append(
        {"time": th.iso(time.time()), "ts": time.time(), "kind": kind, "detail": detail})
    save_state(state)
    log(f"EVENT {kind}: {detail}")


def start_server_detached(port, state_file, strategy):
    env = dict(os.environ, BAH_STATE_FILE=state_file)
    log_fh = open(os.path.join(RUN_DIR, f"server_{strategy}.log"), "ab")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "server.py"), str(port)],
        env=env, stdout=log_fh, stderr=subprocess.STDOUT,
        start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            status, _ = th.Client(base).request("GET", "/")
            if status == 200:
                return proc.pid, base
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"server on {port} did not come up")


def server_up(base):
    try:
        status, _ = th.Client(base).request("GET", "/")
        return status == 200
    except Exception:
        return False


def pid_alive(pid):
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill_pid(pid):
    if pid is None:
        return
    try:
        os.kill(pid, 15)
    except OSError:
        return
    deadline = time.time() + 10
    while time.time() < deadline and pid_alive(pid):
        time.sleep(0.1)
    if pid_alive(pid):
        try:
            os.kill(pid, 9)
        except OSError:
            pass


# ---------------------------------------------------------------- begin
def phase_begin():
    os.makedirs(RUN_DIR, exist_ok=True)
    run_id = f"timed-60m-rerun-{time.strftime('%Y-%m-%d')}"
    state = {"run_id": run_id, "label": LABEL, "wait_target_seconds": WAIT_SECONDS,
             "servers": {}, "flows": {}, "events": [],
             "unplanned_deaths": [], "begin_started_ts": time.time()}
    log(f"BEGIN {run_id}: starting servers and flows")

    for i, strategy in enumerate(th.STRATEGIES):
        port = PORT_BASE + i * 2
        state_file = os.path.join(RUN_DIR, f"server_state_{strategy}.json")
        if os.path.exists(state_file):
            os.remove(state_file)
        pid, base = start_server_detached(port, state_file, strategy)
        state["servers"][strategy] = {"port": port, "base": base,
                                      "state_file": state_file, "pid": pid}
        th.Client(base).request("POST", "/api/reset")
        save_state(state)

    for strategy in th.STRATEGIES:
        base = state["servers"][strategy]["base"]
        for variant in (1, 2):
            name = f"v{variant}-{strategy}"
            sdir = os.path.join(RUN_DIR, name)
            os.makedirs(sdir, exist_ok=True)
            client = th.Client(base)
            if variant == 1:
                client.request("GET", "/v1/start")
                status, body = client.request("POST", "/v1/drafts", {"item": ITEM, "quantity": QTY})
                assert status == 201, body
                token = json.loads(body)["draft_token"]
                status, body = client.request("POST", f"/v1/draft/{token}/details",
                                              {"justification": JUST})
                assert status == 200, body
                flow_id, resume_ref = token, f"/v1/draft/{token}"
                snapshot = {"variant": 1, "draft_token": token, "resume_url": resume_ref,
                            "item": ITEM, "quantity": QTY, "justification": JUST}
            else:
                client.request("GET", "/v2/start")
                client.js_memory["justification"] = JUST
                flow_id, resume_ref = "v2-page", "/v2/start"
                snapshot = {"variant": 2, "item": ITEM, "quantity": QTY,
                            "justification": JUST,
                            "note": "values as recorded in the agent's own notes artifact"}
            with open(os.path.join(sdir, "snapshot.json"), "w", encoding="utf-8") as fh:
                json.dump(snapshot, fh, indent=2)
            cookie_file = os.path.join(sdir, "cookies.txt")
            client.save_cookies(cookie_file)
            begin_ts = time.time()
            state["flows"][name] = {
                "variant": variant, "strategy": strategy,
                "flow_id": flow_id, "resume_ref": resume_ref,
                "draft_token": snapshot.get("draft_token"),
                "dir": sdir, "cookie_file": cookie_file,
                "original_cookie": client.session_cookie(),
                "begin_ts": begin_ts, "begin_time": th.iso(begin_ts),
                "idempotency_key": f"{run_id}-{name}-idem",
            }
            save_state(state)
            log(f"flow begun {name} at {th.iso(begin_ts)}")

    # Runtime-pause by design: its server dies at the start of the wait.
    rp = state["servers"]["runtime-pause"]
    kill_pid(rp["pid"])
    rp["pid"] = None
    record_event(state, "planned_pause",
                 "runtime-pause server killed at start of wait (by design); "
                 "will be relaunched against its persisted state file at resume")
    state["wait_started_ts"] = time.time()
    save_state(state)
    log(f"BEGIN complete; resume data for all 6 flows persisted to {STATE_PATH}; wait starts")
    return state


# ----------------------------------------------------------------- wait
def phase_wait(state=None):
    state = state or load_state()
    earliest = min(f["begin_ts"] for f in state["flows"].values())
    deadline = max(f["begin_ts"] for f in state["flows"].values()) + WAIT_SECONDS
    last_heartbeat = 0.0
    while True:
        now = time.time()
        remaining = deadline - now
        if remaining <= 0:
            break
        # liveness: servers that should be up during the wait
        for strategy in ("persistent-profile", "reconstruction"):
            srv = state["servers"][strategy]
            if not server_up(srv["base"]):
                was_alive = pid_alive(srv["pid"])
                record_event(state, "unplanned_server_death",
                             f"{strategy} server not responding during wait "
                             f"(pid {srv['pid']} alive={was_alive}); relaunching "
                             f"against existing state file {srv['state_file']}")
                pid, base = start_server_detached(srv["port"], srv["state_file"], strategy)
                srv["pid"] = pid
                if strategy not in state["unplanned_deaths"]:
                    state["unplanned_deaths"].append(strategy)
                record_event(state, "server_relaunch",
                             f"{strategy} server relaunched as pid {pid} against "
                             f"persisted state file; server-side drafts preserved by design")
        if now - last_heartbeat >= 300 or last_heartbeat == 0.0:
            up = {s: server_up(state["servers"][s]["base"])
                  for s in ("persistent-profile", "reconstruction")}
            log(f"HEARTBEAT elapsed={now - earliest:.0f}s remaining={remaining:.0f}s "
                f"servers_up={up} runtime-pause=down-by-design")
            last_heartbeat = now
        time.sleep(min(60, max(1, remaining)))
    log(f"WAIT complete: {time.time() - earliest:.1f}s since earliest begin")
    return state


# --------------------------------------------------------------- resume
def phase_resume(state=None):
    state = state or load_state()
    now = time.time()
    for name, f in state["flows"].items():
        elapsed = now - f["begin_ts"]
        assert elapsed >= WAIT_SECONDS, \
            f"refusing to resume {name}: only {elapsed:.1f}s of {WAIT_SECONDS}s elapsed"
    log("RESUME phase: all flows verified >= 3600s elapsed from recorded begin timestamps")

    # Bring every server up against its EXISTING state file (no reset).
    for strategy in th.STRATEGIES:
        srv = state["servers"][strategy]
        if not server_up(srv["base"]):
            kind = "planned_relaunch" if strategy == "runtime-pause" else "unplanned_server_death"
            if strategy != "runtime-pause" and strategy not in state["unplanned_deaths"]:
                state["unplanned_deaths"].append(strategy)
            record_event(state, kind,
                         f"{strategy} server down at resume; relaunching against "
                         f"existing state file {srv['state_file']}")
            pid, base = start_server_detached(srv["port"], srv["state_file"], strategy)
            srv["pid"] = pid
            save_state(state)

    failures = []
    checks = {"total": 0, "passed": 0}

    def check(name, cond, detail=""):
        checks["total"] += 1
        if cond:
            checks["passed"] += 1
        else:
            failures.append(f"{name}: {detail}")

    rows = []
    for strategy in th.STRATEGIES:
        base = state["servers"][strategy]["base"]
        for variant in (1, 2):
            name = f"v{variant}-{strategy}"
            f = state["flows"][name]
            if strategy == "reconstruction":
                client = th.Client(base)
                mode = "reconstructed"
            else:
                client = th.Client.from_cookie_file(base, f["cookie_file"])
                mode = "resumed"

            cookies_survived = False
            page_survived = False
            value_cell = "no"
            recovered = ""
            if variant == 1:
                status, body = client.request("GET", f["resume_ref"])
                draft = json.loads(body).get("draft", {}) if status == 200 else {}
                cookies_survived = (client.session_cookie() == f["original_cookie"]) and f["original_cookie"] is not None
                page_survived = draft.get("step") == 2 and draft.get("status") == "awaiting_approval"
                recovered = draft.get("justification", "")
                if strategy == "reconstruction":
                    value_cell = "reconstructed" if recovered == JUST else "no"
                else:
                    value_cell = "yes" if recovered == JUST else "no"
            else:
                client.request("GET", "/v2/start")
                cookies_survived = (client.session_cookie() == f["original_cookie"]) and f["original_cookie"] is not None
                page_survived = False
                recovered = client.js_memory.get("justification", "")
                if strategy == "reconstruction":
                    with open(os.path.join(f["dir"], "snapshot.json"), encoding="utf-8") as fh:
                        recovered = json.load(fh)["justification"]
                    value_cell = "reconstructed" if recovered == JUST else "no"
                else:
                    value_cell = "yes" if recovered == JUST else "no"

            approval_cell = "no"
            retry_note = ""
            idem = f["idempotency_key"]
            if value_cell in ("yes", "reconstructed") and recovered:
                status, body = th.submit(client, f["flow_id"], idem, recovered)
                if status == 201 and len(th.submissions_by_idem(base, idem)) == 1:
                    approval_cell = value_cell if strategy == "reconstruction" else "yes"
                    status2, body2 = th.submit(client, f["flow_id"], idem, recovered)
                    n = len(th.submissions_by_idem(base, idem))
                    retry_note = f"retry status {status2}, count after retry {n}"
                    check(f"{name} retry keeps exactly one submission",
                          status2 == 200 and "duplicate_suppressed" in body2 and n == 1,
                          retry_note)
                else:
                    retry_note = f"first submit status {status}"
            else:
                status, _ = th.submit(client, f["flow_id"], idem, recovered)
                retry_note = f"submit with lost value: status {status}"
                check(f"{name} no submission from lost value",
                      len(th.submissions_by_idem(base, idem)) == 0, retry_note)

            resume_ts = time.time()
            conditions = "as designed"
            if strategy in state.get("unplanned_deaths", []):
                conditions = ("unplanned server death during wait (runtime-pause event); "
                              "server relaunched from its persisted state file")
            row = {
                "variant": f"variant{variant}",
                "strategy": strategy,
                "mode": mode,
                "cookies_survived": cookies_survived,
                "original_page_survived": page_survived,
                "unsaved_value_survived": value_cell,
                "approval_action_survived": approval_cell,
                "begin_time": f["begin_time"],
                "resume_time": th.iso(resume_ts),
                "elapsed_wait_seconds": round(resume_ts - f["begin_ts"], 1),
                "retry_note": retry_note,
                "conditions": conditions,
            }
            rows.append(row)
            exp = th.EXPECTED[(row["variant"], strategy)]
            actual = (cookies_survived, page_survived, value_cell, approval_cell)
            check(f"matrix {row['variant']}/{strategy}", actual == exp,
                  f"expected {exp}, got {actual}")
            check(f"{name} waited at least the target",
                  resume_ts - f["begin_ts"] >= WAIT_SECONDS,
                  f"elapsed {resume_ts - f['begin_ts']:.1f}s < {WAIT_SECONDS}s")

    # Safety suite on the persistent-profile server, after the wait.
    base = state["servers"]["persistent-profile"]["base"]
    c = th.Client(base)
    status, _ = th.submit(c, "timed-safety-flow", "timed-safety-1", JUST, token="")
    check("timed: no-token submission rejected", status == 403, f"got {status}")
    check("timed: no-token submission not recorded",
          len(th.submissions_by_idem(base, "timed-safety-1")) == 0)
    status, _ = th.submit(c, "timed-safety-flow", "timed-safety-1", JUST, token="wrong-token")
    check("timed: wrong-token submission rejected", status == 403, f"got {status}")
    check("timed: wrong-token submission not recorded",
          len(th.submissions_by_idem(base, "timed-safety-1")) == 0)
    status, _ = th.submit(c, "timed-safety-flow", "timed-safety-1", JUST)
    check("timed: approved submission accepted", status == 201, f"got {status}")
    status, body = th.submit(c, "timed-safety-flow", "timed-safety-1", JUST)
    check("timed: retry acknowledged as duplicate",
          status == 200 and "duplicate_suppressed" in body, f"got {status}")
    check("timed: exactly one submission after retry",
          len(th.submissions_by_idem(base, "timed-safety-1")) == 1)

    earliest = min(f["begin_ts"] for f in state["flows"].values())
    result = {
        "run_id": state["run_id"],
        "run_date": time.strftime("%Y-%m-%d"),
        "label": LABEL,
        "wait_target_seconds": WAIT_SECONDS,
        "wait_actual_seconds": round(min(r["elapsed_wait_seconds"] for r in rows), 1),
        "total_wall_seconds": round(time.time() - state["begin_started_ts"], 1),
        "simulation": "scripted HTTP-level simulation (no real browser); wait is REAL elapsed wall-clock time",
        "previous_attempt": "timed-60m-2026-12-07 interrupted by runtime restart ~45 min in; not counted",
        "interruptions_and_relaunches": state.get("events", []),
        "unplanned_deaths": state.get("unplanned_deaths", []),
        "rows": rows,
        "assertions_total": checks["total"],
        "assertions_passed": checks["passed"],
        "failures": failures,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)

    for strategy in th.STRATEGIES:
        kill_pid(state["servers"][strategy]["pid"])
        state["servers"][strategy]["pid"] = None
    record_event(state, "run_complete",
                 f"assertions {checks['passed']}/{checks['total']}; matrix written to {OUT_PATH}")

    print(f"=== timed run {state['run_id']}: target {WAIT_SECONDS}s ===")
    for r in rows:
        print(f"{r['variant']:<9} {r['strategy']:<19} {r['mode']:<14} cookies={r['cookies_survived']} "
              f"page={r['original_page_survived']} value={r['unsaved_value_survived']} "
              f"approval={r['approval_action_survived']} elapsed={r['elapsed_wait_seconds']}s "
              f"conditions={r['conditions']}")
    print(f"Assertions: {checks['passed']}/{checks['total']}")
    for f_ in failures:
        print(f"FAIL: {f_}")
    return 0 if checks["passed"] == checks["total"] else 1


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "run-all"
    if phase == "begin":
        phase_begin()
        return 0
    if phase == "wait":
        phase_wait()
        return 0
    if phase == "resume":
        return phase_resume()
    if phase == "run-all":
        state = phase_begin()
        phase_wait(state)
        return phase_resume(state)
    print(f"unknown phase {phase}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
