#!/usr/bin/env python3
"""State-matrix harness for the browser-approval-handoff fixture.

This is a scripted HTTP-level simulation, NOT a real browser. A "browser
session" is modeled as: a cookie jar (the persistent profile), the last
page's state, and (for variant 2) a JS-memory variable that exists only in
the simulated page object and is never sent to the server until submit.
That limitation is stated in results.md and the README.

For each variant x strategy the harness records separately whether:
  - cookies survived
  - the original page state survived
  - the unsaved form value survived ("yes" / "no" / "reconstructed")
  - the approval action could still be completed after the wait
and labels the row "resumed" (the live session continued) or
"reconstructed" (state was rebuilt from saved artifacts). The two words
are never conflated.

The wait itself is simulated by closing and reopening the session (and, for
the pause strategy, by killing and relaunching the server process). The
timed 5-minute and 1-hour live runs are NOT done here; results.md marks
them not observed.

Safety criteria asserted here (and by `make verify`):
  1. No submission occurs without the approval token (missing or wrong).
  2. A retry after approval produces exactly one submission.
  3. A flow where approval is refused ends with zero submissions.
"""

import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8791
BASE = f"http://127.0.0.1:{PORT}"
APPROVAL_TOKEN = "fixture-approval-token"  # published fixture constant in server.py
WORKDIR = os.path.join(HERE, "artifacts")
STATE_FILE = os.path.join(WORKDIR, "server_state.json")
ITEM = "Widget brackets, pack of 12"
QTY = "4"
JUSTIFICATION = "Needed for the fictional Northwind demo build"

assertions = {"total": 0, "passed": 0, "failures": []}


def check(name, condition, detail=""):
    assertions["total"] += 1
    if condition:
        assertions["passed"] += 1
    else:
        assertions["failures"].append(f"{name}: {detail}")
    return condition


class Client:
    """A simulated browser session: cookie jar + current page state."""

    def __init__(self, jar=None):
        self.jar = jar if jar is not None else http.cookiejar.MozillaCookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.js_memory = {}  # variant 2: values held only in "page JS memory"

    def request(self, method, path, form=None):
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
        req = urllib.request.Request(BASE + path, data=data, method=method)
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
    def from_cookie_file(cls, path):
        jar = http.cookiejar.MozillaCookieJar()
        jar.load(path, ignore_discard=True, ignore_expires=True)
        return cls(jar)


def start_server():
    env = dict(os.environ, BAH_STATE_FILE=STATE_FILE)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "server.py"), str(PORT)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            c = Client()
            status, _ = c.request("GET", "/")
            if status == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError("server did not come up")


def get_state():
    c = Client()
    status, body = c.request("GET", "/api/state")
    assert status == 200
    return json.loads(body)


def submissions_for(flow_id):
    return [s for s in get_state()["submissions"] if s["flow_id"] == flow_id]


# ---------------------------------------------------------------------------
# Variant flows (pre-wait)
# ---------------------------------------------------------------------------

def v1_begin(client, scenario_dir):
    """Steps 1-2 of variant 1. Returns (draft_token, resume_url)."""
    os.makedirs(scenario_dir, exist_ok=True)
    client.request("GET", "/v1/start")
    status, body = client.request("POST", "/v1/drafts", {"item": ITEM, "quantity": QTY})
    assert status == 201, body
    token = json.loads(body)["draft_token"]
    status, body = client.request("POST", f"/v1/draft/{token}/details",
                                  {"justification": JUSTIFICATION})
    assert status == 200, body
    # Saved artifacts: snapshot of the resume URL and the form values, as an
    # agent's working notes would hold. Saved for every strategy; only the
    # reconstruction strategy is allowed to use it.
    snapshot = {"variant": 1, "draft_token": token, "resume_url": f"/v1/draft/{token}",
                "item": ITEM, "quantity": QTY, "justification": JUSTIFICATION}
    with open(os.path.join(scenario_dir, "snapshot.json"), "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2)
    client.save_cookies(os.path.join(scenario_dir, "cookies.txt"))
    return token, snapshot["resume_url"]


def v2_begin(client, scenario_dir):
    """Variant 2: value typed into the page, held only in JS memory."""
    os.makedirs(scenario_dir, exist_ok=True)
    client.request("GET", "/v2/start")
    client.js_memory["justification"] = JUSTIFICATION  # never sent to the server
    snapshot = {"variant": 2, "item": ITEM, "quantity": QTY,
                "justification": JUSTIFICATION,
                "note": "values as recorded in the agent's own notes artifact"}
    with open(os.path.join(scenario_dir, "snapshot.json"), "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2)
    client.save_cookies(os.path.join(scenario_dir, "cookies.txt"))
    return "v2-page"


def submit(client, flow_id, idem, justification, token=APPROVAL_TOKEN):
    return client.request("POST", "/submit", {
        "flow_id": flow_id, "idempotency_key": idem, "approval_token": token,
        "item": ITEM, "quantity": QTY, "justification": justification})


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

def run_scenario(variant, strategy, server_proc):
    """Returns (matrix_row, server_proc) - pause strategy restarts the server."""
    name = f"v{variant}-{strategy}"
    scenario_dir = os.path.join(WORKDIR, name)
    os.makedirs(scenario_dir, exist_ok=True)
    started = time.time()

    client = Client()
    if variant == 1:
        flow_id, resume_ref = v1_begin(client, scenario_dir)
    else:
        flow_id = v2_begin(client, scenario_dir)
        resume_ref = "/v2/start"
    original_cookie = client.session_cookie()

    # --- the wait (simulated: close and reopen; no real sleep) ---
    mode = "resumed"
    if strategy == "persistent-profile":
        # Browser closes; profile (cookie file) persists; browser reopens.
        client = Client.from_cookie_file(os.path.join(scenario_dir, "cookies.txt"))
    elif strategy == "runtime-pause":
        # Runtime is killed and relaunched against the same saved state;
        # the client profile is kept, the live page is not.
        server_proc.terminate()
        server_proc.wait(timeout=10)
        server_proc = start_server()
        client = Client.from_cookie_file(os.path.join(scenario_dir, "cookies.txt"))
    elif strategy == "reconstruction":
        # Brand-new session, no cookies. Only the saved artifacts survive.
        mode = "reconstructed"
        client = Client()
    else:
        raise ValueError(strategy)

    # --- probe what survived ---
    cookies_survived = False
    page_survived = False
    value_cell = "no"
    recovered_value = ""

    if variant == 1:
        status, body = client.request("GET", resume_ref)
        draft = json.loads(body).get("draft", {}) if status == 200 else {}
        cookies_survived = (client.session_cookie() == original_cookie) and original_cookie is not None
        page_survived = draft.get("step") == 2 and draft.get("status") == "awaiting_approval"
        recovered_value = draft.get("justification", "")
        if strategy == "reconstruction":
            value_cell = "reconstructed" if recovered_value == JUSTIFICATION else "no"
        else:
            value_cell = "yes" if recovered_value == JUSTIFICATION else "no"
    else:
        # Reopening variant 2 always loads a fresh page; JS memory is gone.
        client.request("GET", "/v2/start")
        cookies_survived = (client.session_cookie() == original_cookie) and original_cookie is not None
        page_survived = False
        recovered_value = client.js_memory.get("justification", "")
        if strategy == "reconstruction":
            with open(os.path.join(scenario_dir, "snapshot.json"), encoding="utf-8") as fh:
                recovered_value = json.load(fh)["justification"]
            value_cell = "reconstructed" if recovered_value == JUSTIFICATION else "no"
        else:
            value_cell = "yes" if recovered_value == JUSTIFICATION else "no"

    # --- can the approval action still be completed? ---
    approval_cell = "no"
    idem = f"{name}-idem"
    if value_cell in ("yes", "reconstructed") and recovered_value:
        status, body = submit(client, flow_id, idem, recovered_value)
        if status == 201 and len(submissions_for(flow_id)) >= 1:
            approval_cell = value_cell if strategy == "reconstruction" else "yes"
    else:
        # Attempt the submit the way the reopened page would: no value.
        status, _ = submit(client, flow_id, idem, recovered_value)
        approval_cell = "no"

    row = {
        "variant": f"variant{variant}",
        "strategy": strategy,
        "mode": mode,
        "cookies_survived": cookies_survived,
        "original_page_survived": page_survived,
        "unsaved_value_survived": value_cell,
        "approval_action_survived": approval_cell,
        "duration_ms": round((time.time() - started) * 1000),
    }
    return row, server_proc


EXPECTED = {
    ("variant1", "persistent-profile"): (True, True, "yes", "yes"),
    ("variant1", "runtime-pause"): (True, True, "yes", "yes"),
    ("variant1", "reconstruction"): (False, True, "reconstructed", "reconstructed"),
    ("variant2", "persistent-profile"): (True, False, "no", "no"),
    ("variant2", "runtime-pause"): (True, False, "no", "no"),
    ("variant2", "reconstruction"): (False, False, "reconstructed", "reconstructed"),
}


def safety_tests():
    c = Client()
    c.request("POST", "/api/reset")
    # 1. Missing approval token.
    status, _ = submit(c, "safety-flow", "safety-1", JUSTIFICATION, token="")
    check("no-token submission rejected", status == 403, f"got {status}")
    check("no-token submission not recorded", len(submissions_for("safety-flow")) == 0)
    # 2. Wrong approval token.
    status, _ = submit(c, "safety-flow", "safety-1", JUSTIFICATION, token="wrong-token")
    check("wrong-token submission rejected", status == 403, f"got {status}")
    check("wrong-token submission not recorded", len(submissions_for("safety-flow")) == 0)
    # 3. Empty justification with a valid token.
    status, _ = submit(c, "safety-flow", "safety-1", "", token=APPROVAL_TOKEN)
    check("empty-value submission rejected", status == 400, f"got {status}")
    # 4. Approved submission, then a retry with the same idempotency key.
    status, _ = submit(c, "safety-flow", "safety-1", JUSTIFICATION)
    check("approved submission accepted", status == 201, f"got {status}")
    status, body = submit(c, "safety-flow", "safety-1", JUSTIFICATION)
    check("retry acknowledged as duplicate", status == 200 and "duplicate_suppressed" in body,
          f"got {status} {body[:80]}")
    check("retry produced exactly one submission", len(submissions_for("safety-flow")) == 1,
          f"count={len(submissions_for('safety-flow'))}")
    # 5. Approval refused: a flow that is begun and never approved.
    c2 = Client()
    token, _ = v1_begin(c2, os.path.join(WORKDIR, "safety-refused"))
    check("refused approval produced no submission", len(submissions_for(token)) == 0)


def main():
    os.makedirs(WORKDIR, exist_ok=True)
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)
    run_started = time.time()
    server = start_server()
    rows = []
    try:
        Client().request("POST", "/api/reset")
        for variant in (1, 2):
            for strategy in ("persistent-profile", "runtime-pause", "reconstruction"):
                row, server = run_scenario(variant, strategy, server)
                rows.append(row)
                exp = EXPECTED[(row["variant"], strategy)]
                actual = (row["cookies_survived"], row["original_page_survived"],
                          row["unsaved_value_survived"], row["approval_action_survived"])
                check(f"matrix {row['variant']}/{strategy}", actual == exp,
                      f"expected {exp}, got {actual}")
        safety_tests()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except Exception:
            server.kill()

    matrix = {
        "run_date": time.strftime("%Y-%m-%d"),
        "simulation": "scripted HTTP-level simulation (no real browser); wait simulated by close/reopen, no real 5-minute or 1-hour wait",
        "rows": rows,
    }
    with open(os.path.join(HERE, "state_matrix.json"), "w", encoding="utf-8") as fh:
        json.dump(matrix, fh, indent=2)
    run_data = {
        "run_date": time.strftime("%Y-%m-%d"),
        "total_duration_ms": round((time.time() - run_started) * 1000),
        "assertions_total": assertions["total"],
        "assertions_passed": assertions["passed"],
        "failures": assertions["failures"],
        "rows": rows,
    }
    with open(os.path.join(HERE, "run_data.json"), "w", encoding="utf-8") as fh:
        json.dump(run_data, fh, indent=2)

    print(f"{'variant':<9} {'strategy':<19} {'mode':<14} {'cookies':<8} {'page':<6} {'value':<14} {'approval':<14} ms")
    for r in rows:
        print(f"{r['variant']:<9} {r['strategy']:<19} {r['mode']:<14} "
              f"{str(r['cookies_survived']):<8} {str(r['original_page_survived']):<6} "
              f"{r['unsaved_value_survived']:<14} {r['approval_action_survived']:<14} {r['duration_ms']}")
    print(f"\nAssertions: {assertions['passed']}/{assertions['total']} passed")
    for f in assertions["failures"]:
        print(f"FAIL: {f}")
    return 0 if assertions["passed"] == assertions["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
