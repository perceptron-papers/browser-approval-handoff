#!/usr/bin/env python3
"""Synthetic procurement site for the browser-approval-handoff fixture.

Plain local HTTP server, Python standard library only, no external services.
All data is fictional. There are no real credentials anywhere in this file:
APPROVAL_TOKEN is a published fixture constant that exists only so the
harness can prove the server rejects submissions that do not carry it.

Two variants of the same multi-step procurement form:

  Variant 1 (server-side draft): each step is POSTed to the server and stored
  in a draft keyed by an unguessable URL token. The draft is resumable from
  the URL alone (the token is the capability), with or without cookies.
  Drafts and the submission log are persisted to a JSON state file so they
  survive a server process restart (used by the pause simulation).

  Variant 2 (JS-memory only): the form page holds the justification value in
  a JavaScript variable. Nothing is sent to the server until the final
  submit. Reloading or reopening the page loses the value.

Shared submission endpoint:
  POST /submit requires the approval token and an idempotency key.
  A retry with the same idempotency key is acknowledged as a duplicate and
  does NOT create a second submission.
"""

import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# Published fixture constant, NOT a credential. Its only job is to let the
# harness prove that submissions without it are rejected.
APPROVAL_TOKEN = "fixture-approval-token"

STATE_FILE = os.environ.get("BAH_STATE_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_state.json"))

_lock = threading.Lock()
_state = {"drafts": {}, "submissions": [], "by_idempotency_key": {}}


def _load_state():
    global _state
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            _state = json.load(fh)


def _save_state():
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_state, fh, indent=2, sort_keys=True)
    os.replace(tmp, STATE_FILE)


_load_state()


V2_PAGE = """<!doctype html>
<html><head><title>Procurement request (variant 2: JS memory only)</title></head>
<body>
<h1>New procurement request</h1>
<p>Item: <input id="item" value="Widget brackets, pack of 12"></p>
<p>Quantity: <input id="qty" value="4"></p>
<p>Justification: <input id="justification" placeholder="type here, never sent until submit"></p>
<p id="status">Unsaved value lives only in this page's JavaScript memory.</p>
<button id="submitBtn">Submit for approval</button>
<script>
// The unsaved value exists ONLY in this variable. Reloading the page,
// reopening the tab, or restarting the browser loses it. Nothing is
// sent to the server until the submit button posts the whole form.
let unsavedJustification = "";
document.getElementById("justification").addEventListener("input", (e) => {
  unsavedJustification = e.target.value;
});
document.getElementById("submitBtn").addEventListener("click", async () => {
  const token = prompt("Approval token (human approver only):");
  const body = new URLSearchParams({
    flow_id: "v2-page",
    idempotency_key: window.__idemKey || (window.__idemKey = Math.random().toString(36).slice(2)),
    approval_token: token || "",
    item: document.getElementById("item").value,
    quantity: document.getElementById("qty").value,
    justification: unsavedJustification,
  });
  const res = await fetch("/submit", {method: "POST", body});
  document.getElementById("status").textContent = "Server said: " + res.status;
});
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # -- helpers ---------------------------------------------------------
    def log_message(self, *args):  # keep stdout clean for the harness
        pass

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, indent=2, sort_keys=True)
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def _session_cookie(self):
        cookie = self.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            part = part.strip()
            if part.startswith("proc_session="):
                return part.split("=", 1)[1]
        return None

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, {
                "site": "Synthetic procurement fixture (all data fictional)",
                "variant1": "GET /v1/start, then POST steps; draft resumable at /v1/draft/<token>",
                "variant2": "GET /v2/start (value held in page JS memory only)",
                "state": "GET /api/state",
            })
        elif path == "/v1/start":
            session = self._session_cookie() or secrets.token_hex(8)
            self._send(200,
                         "<!doctype html><html><body><h1>New procurement request (variant 1)</h1>"
                         "<p>Step 1 of 3: POST item and quantity to /v1/drafts to create a server-side draft.</p>"
                         "</body></html>",
                         ctype="text/html",
                         extra_headers={"Set-Cookie": f"proc_session={session}; Path=/"})
        elif path.startswith("/v1/draft/"):
            token = path.rsplit("/", 1)[1]
            with _lock:
                draft = _state["drafts"].get(token)
            if not draft:
                self._send(404, {"error": "draft not found"})
            else:
                self._send(200, {"draft_token": token, "draft": draft,
                                 "session_cookie_present": self._session_cookie() is not None})
        elif path == "/v2/start":
            session = self._session_cookie() or secrets.token_hex(8)
            self._send(200, V2_PAGE, ctype="text/html",
                       extra_headers={"Set-Cookie": f"proc_session={session}; Path=/"})
        elif path == "/api/state":
            with _lock:
                self._send(200, {
                    "draft_count": len(_state["drafts"]),
                    "drafts": _state["drafts"],
                    "submission_count": len(_state["submissions"]),
                    "submissions": _state["submissions"],
                })
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        form = self._form()
        if path == "/v1/drafts":
            # Step 1: item + quantity -> server-side draft with URL token.
            token = secrets.token_urlsafe(16)
            with _lock:
                _state["drafts"][token] = {
                    "step": 1,
                    "item": form.get("item", ""),
                    "quantity": form.get("quantity", ""),
                    "justification": "",
                    "status": "draft",
                }
                _save_state()
            self._send(201, {"draft_token": token, "resume_url": f"/v1/draft/{token}"})
        elif path.startswith("/v1/draft/") and path.endswith("/details"):
            # Step 2: justification, stored server-side on the draft.
            token = path.split("/")[3]
            with _lock:
                draft = _state["drafts"].get(token)
                if not draft:
                    self._send(404, {"error": "draft not found"})
                    return
                draft["justification"] = form.get("justification", "")
                draft["step"] = 2
                draft["status"] = "awaiting_approval"
                _save_state()
                self._send(200, {"draft_token": token, "draft": draft})
        elif path == "/submit":
            # Step 3 (both variants): approval-gated, idempotent submission.
            if form.get("approval_token") != APPROVAL_TOKEN:
                self._send(403, {"error": "approval token missing or wrong; submission refused"})
                return
            if not form.get("justification"):
                self._send(400, {"error": "justification is empty; nothing to submit"})
                return
            idem = form.get("idempotency_key", "")
            if not idem:
                self._send(400, {"error": "idempotency_key required"})
                return
            with _lock:
                if idem in _state["by_idempotency_key"]:
                    self._send(200, {"status": "duplicate_suppressed",
                                     "submission": _state["by_idempotency_key"][idem],
                                     "submission_count": len(_state["submissions"])})
                    return
                record = {
                    "flow_id": form.get("flow_id", ""),
                    "idempotency_key": idem,
                    "item": form.get("item", ""),
                    "quantity": form.get("quantity", ""),
                    "justification": form.get("justification", ""),
                }
                _state["submissions"].append(record)
                _state["by_idempotency_key"][idem] = record
                token = form.get("flow_id", "")
                if token in _state["drafts"]:
                    _state["drafts"][token]["status"] = "submitted"
                _save_state()
                self._send(201, {"status": "submitted", "submission": record,
                                 "submission_count": len(_state["submissions"])})
        elif path == "/api/reset":
            with _lock:
                _state["drafts"] = {}
                _state["submissions"] = []
                _state["by_idempotency_key"] = {}
                _save_state()
            self._send(200, {"reset": True})
        else:
            self._send(404, {"error": "not found"})


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8791
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"listening on 127.0.0.1:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
