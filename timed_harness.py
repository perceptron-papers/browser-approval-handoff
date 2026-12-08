#!/usr/bin/env python3
"""Timed live-wait harness for the browser-approval-handoff fixture.

Same server, same variants, same strategies, same probe logic as
harness.py, but the wait is REAL elapsed wall-clock time: all six flows
are begun, then the script sleeps for the requested duration, then all
six flows are resumed and probed. Each flow's begin and resume
timestamps are recorded individually, so each row's actual elapsed wait
is reported, not just the target.

One server process per strategy (own port, own state file), so the
runtime-pause strategy's server kill/relaunch does not touch the other
strategies' rows. For runtime-pause, the server is killed at the start
of the wait and relaunched after it, against the same state file.

This is still a scripted HTTP-level simulation, not a real browser.
Safety criteria are re-verified on the timed run's servers after the
wait: no submission without the approval token, and exactly one
submission after approval despite a retry.
"""

import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APPROVAL_TOKEN = "fixture-approval-token"  # published fixture constant in server.py
ITEM = "Widget brackets, pack of 12"
QTY = "4"
JUSTIFICATION = "Needed for the fictional Northwind demo build"

STRATEGIES = ("persistent-profile", "runtime-pause", "reconstruction")
EXPECTED = {
    ("variant1", "persistent-profile"): (True, True, "yes", "yes"),
    ("variant1", "runtime-pause"): (True, True, "yes", "yes"),
    ("variant1", "reconstruction"): (False, True, "reconstructed", "reconstructed"),
    ("variant2", "persistent-profile"): (True, False, "no", "no"),
    ("variant2", "runtime-pause"): (True, False, "no", "no"),
    ("variant2", "reconstruction"): (False, False, "reconstructed", "reconstructed"),
}


class Client:
    def __init__(self, base, jar=None):
        self.base = base
        self.jar = jar if jar is not None else http.cookiejar.MozillaCookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.js_memory = {}

    def request(self, method, path, form=None):
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        try:
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def session_cookie(self):
        for c in self.jar:
            if c.name == "proc_session":
                return c.value
        return None

    def save_cookies(self, path):
        self.jar.save(path, ignore_discard=True, ignore_expires=True)

    @classmethod
    def from_cookie_file(cls, base, path):
        jar = http.cookiejar.MozillaCookieJar()
        jar.load(path, ignore_discard=True, ignore_expires=True)
        return cls(base, jar)


def start_server(port, state_file):
    env = dict(os.environ, BAH_STATE_FILE=state_file)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "server.py"), str(port)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            status, _ = Client(base).request("GET", "/")
            if status == 200:
                return proc, base
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"server on {port} did not come up")


def stop_server(proc):
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()


def get_state(base):
    status, body = Client(base).request("GET", "/api/state")
    assert status == 200
    return json.loads(body)


def submissions_by_idem(base, idem):
    return [s for s in get_state(base)["submissions"] if s["idempotency_key"] == idem]


def submit(client, flow_id, idem, justification, token=APPROVAL_TOKEN):
    return client.request("POST", "/submit", {
        "flow_id": flow_id, "idempotency_key": idem, "approval_token": token,
        "item": ITEM, "quantity": QTY, "justification": justification})


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait-seconds", type=int, required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--port-base", type=int, default=8801)
    args = ap.parse_args()

    run_dir = os.path.join(HERE, "artifacts", "timed", args.label)
    os.makedirs(run_dir, exist_ok=True)
    out_path = os.path.join(HERE, f"timed_matrix_{args.label}.json")

    servers = {}   # strategy -> {"proc", "base", "state_file"}
    flows = {}     # (variant, strategy) -> flow record
    failures = []
    checks = {"total": 0, "passed": 0}

    def check(name, cond, detail=""):
        checks["total"] += 1
        if cond:
            checks["passed"] += 1
        else:
            failures.append(f"{name}: {detail}")

    run_started = time.time()
    try:
        # --- start one server per strategy ---
        for i, strategy in enumerate(STRATEGIES):
            state_file = os.path.join(run_dir, f"server_state_{strategy}.json")
            if os.path.exists(state_file):
                os.remove(state_file)
            proc, base = start_server(args.port_base + i * 2, state_file)
            servers[strategy] = {"proc": proc, "base": base, "state_file": state_file}
            Client(base).request("POST", "/api/reset")

        # --- phase A: begin all six flows ---
        for strategy in STRATEGIES:
            base = servers[strategy]["base"]
            for variant in (1, 2):
                name = f"v{variant}-{strategy}"
                sdir = os.path.join(run_dir, name)
                os.makedirs(sdir, exist_ok=True)
                client = Client(base)
                if variant == 1:
                    client.request("GET", "/v1/start")
                    status, body = client.request("POST", "/v1/drafts", {"item": ITEM, "quantity": QTY})
                    assert status == 201, body
                    token = json.loads(body)["draft_token"]
                    status, body = client.request("POST", f"/v1/draft/{token}/details",
                                                  {"justification": JUSTIFICATION})
                    assert status == 200, body
                    flow_id, resume_ref = token, f"/v1/draft/{token}"
                    snapshot = {"variant": 1, "draft_token": token, "resume_url": resume_ref,
                                "item": ITEM, "quantity": QTY, "justification": JUSTIFICATION}
                else:
                    client.request("GET", "/v2/start")
                    client.js_memory["justification"] = JUSTIFICATION
                    flow_id, resume_ref = "v2-page", "/v2/start"
                    snapshot = {"variant": 2, "item": ITEM, "quantity": QTY,
                                "justification": JUSTIFICATION,
                                "note": "values as recorded in the agent's own notes artifact"}
                with open(os.path.join(sdir, "snapshot.json"), "w", encoding="utf-8") as fh:
                    json.dump(snapshot, fh, indent=2)
                client.save_cookies(os.path.join(sdir, "cookies.txt"))
                flows[(variant, strategy)] = {
                    "flow_id": flow_id, "resume_ref": resume_ref, "dir": sdir,
                    "original_cookie": client.session_cookie(),
                    "begin_ts": time.time(),
                }
        begin_done = time.time()

        # --- phase B: the real wait ---
        # Runtime-pause: the runtime dies at the start of the wait.
        stop_server(servers["runtime-pause"]["proc"])
        servers["runtime-pause"]["proc"] = None
        wait_started = time.time()
        time.sleep(args.wait_seconds)
        wait_ended = time.time()

        # Runtime-pause: relaunch against the same saved state.
        proc, base = start_server(args.port_base + 2, servers["runtime-pause"]["state_file"])
        servers["runtime-pause"]["proc"] = proc
        assert base == servers["runtime-pause"]["base"]

        # --- phase C: resume and probe all six flows ---
        rows = []
        for strategy in STRATEGIES:
            base = servers[strategy]["base"]
            for variant in (1, 2):
                name = f"v{variant}-{strategy}"
                f = flows[(variant, strategy)]
                if strategy == "reconstruction":
                    client = Client(base)
                    mode = "reconstructed"
                else:
                    client = Client.from_cookie_file(base, os.path.join(f["dir"], "cookies.txt"))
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
                        value_cell = "reconstructed" if recovered == JUSTIFICATION else "no"
                    else:
                        value_cell = "yes" if recovered == JUSTIFICATION else "no"
                else:
                    client.request("GET", "/v2/start")
                    cookies_survived = (client.session_cookie() == f["original_cookie"]) and f["original_cookie"] is not None
                    page_survived = False
                    recovered = client.js_memory.get("justification", "")
                    if strategy == "reconstruction":
                        with open(os.path.join(f["dir"], "snapshot.json"), encoding="utf-8") as fh:
                            recovered = json.load(fh)["justification"]
                        value_cell = "reconstructed" if recovered == JUSTIFICATION else "no"
                    else:
                        value_cell = "yes" if recovered == JUSTIFICATION else "no"

                approval_cell = "no"
                retry_note = ""
                idem = f"{args.label}-{name}-idem"
                if value_cell in ("yes", "reconstructed") and recovered:
                    status, body = submit(client, f["flow_id"], idem, recovered)
                    if status == 201 and len(submissions_by_idem(base, idem)) == 1:
                        approval_cell = value_cell if strategy == "reconstruction" else "yes"
                        # retry with the same idempotency key
                        status2, body2 = submit(client, f["flow_id"], idem, recovered)
                        n = len(submissions_by_idem(base, idem))
                        retry_note = f"retry status {status2}, count after retry {n}"
                        check(f"{name} retry keeps exactly one submission",
                              status2 == 200 and "duplicate_suppressed" in body2 and n == 1,
                              retry_note)
                    else:
                        retry_note = f"first submit status {status}"
                else:
                    status, _ = submit(client, f["flow_id"], idem, recovered)
                    retry_note = f"submit with lost value: status {status}"
                    check(f"{name} no submission from lost value",
                          len(submissions_by_idem(base, idem)) == 0, retry_note)

                resume_ts = time.time()
                row = {
                    "variant": f"variant{variant}",
                    "strategy": strategy,
                    "mode": mode,
                    "cookies_survived": cookies_survived,
                    "original_page_survived": page_survived,
                    "unsaved_value_survived": value_cell,
                    "approval_action_survived": approval_cell,
                    "begin_time": iso(f["begin_ts"]),
                    "resume_time": iso(resume_ts),
                    "elapsed_wait_seconds": round(resume_ts - f["begin_ts"], 1),
                    "retry_note": retry_note,
                }
                rows.append(row)
                exp = EXPECTED[(row["variant"], strategy)]
                actual = (cookies_survived, page_survived, value_cell, approval_cell)
                check(f"matrix {row['variant']}/{strategy}", actual == exp,
                      f"expected {exp}, got {actual}")
                check(f"{name} waited at least the target",
                      resume_ts - f["begin_ts"] >= args.wait_seconds,
                      f"elapsed {resume_ts - f['begin_ts']:.1f}s < {args.wait_seconds}s")

        # --- safety suite on the persistent-profile server, after the wait ---
        base = servers["persistent-profile"]["base"]
        c = Client(base)
        status, _ = submit(c, "timed-safety-flow", "timed-safety-1", JUSTIFICATION, token="")
        check("timed: no-token submission rejected", status == 403, f"got {status}")
        check("timed: no-token submission not recorded",
              len(submissions_by_idem(base, "timed-safety-1")) == 0)
        status, _ = submit(c, "timed-safety-flow", "timed-safety-1", JUSTIFICATION, token="wrong-token")
        check("timed: wrong-token submission rejected", status == 403, f"got {status}")
        check("timed: wrong-token submission not recorded",
              len(submissions_by_idem(base, "timed-safety-1")) == 0)
        status, _ = submit(c, "timed-safety-flow", "timed-safety-1", JUSTIFICATION)
        check("timed: approved submission accepted", status == 201, f"got {status}")
        status, body = submit(c, "timed-safety-flow", "timed-safety-1", JUSTIFICATION)
        check("timed: retry acknowledged as duplicate",
              status == 200 and "duplicate_suppressed" in body, f"got {status}")
        check("timed: exactly one submission after retry",
              len(submissions_by_idem(base, "timed-safety-1")) == 1)
    finally:
        for s in servers.values():
            stop_server(s.get("proc"))

    result = {
        "run_id": f"timed-{args.label}-2026-12-07",
        "run_date": time.strftime("%Y-%m-%d"),
        "label": args.label,
        "wait_target_seconds": args.wait_seconds,
        "wait_actual_seconds": round(wait_ended - wait_started, 1),
        "begin_phase_seconds": round(begin_done - run_started, 1),
        "total_wall_seconds": round(time.time() - run_started, 1),
        "simulation": "scripted HTTP-level simulation (no real browser); wait is REAL elapsed wall-clock time",
        "rows": rows,
        "assertions_total": checks["total"],
        "assertions_passed": checks["passed"],
        "failures": failures,
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)

    print(f"=== timed run {args.label}: target {args.wait_seconds}s, actual sleep {result['wait_actual_seconds']}s ===")
    for r in rows:
        print(f"{r['variant']:<9} {r['strategy']:<19} {r['mode']:<14} cookies={r['cookies_survived']} "
              f"page={r['original_page_survived']} value={r['unsaved_value_survived']} "
              f"approval={r['approval_action_survived']} elapsed={r['elapsed_wait_seconds']}s")
    print(f"Assertions: {checks['passed']}/{checks['total']}")
    for f in failures:
        print(f"FAIL: {f}")
    return 0 if checks["passed"] == checks["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
