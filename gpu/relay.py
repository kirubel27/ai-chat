#!/usr/bin/env python3
"""Local relay: exposes the GPU model to programs on this computer (127.0.0.1 only).

    python3 relay.py                # listens on http://localhost:11435

Every HTTP request (Ollama, OpenAI or Anthropic style) is forwarded to Ollama on
the sandbox via molab's kernel channel, run as a detached job there so long
generations are not cut off, and streamed back as it is produced.
"""
import base64, json, os, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VENV = os.path.expanduser("~/.local/share/uv/tools/molab-cli/lib")
for d in os.listdir(VENV) if os.path.isdir(VENV) else []:
    sys.path.append(os.path.join(VENV, d, "site-packages"))
import httpx  # noqa: E402
from molab_cli.errors import TransientError  # noqa: E402
from molab_cli.kernel import KernelClient  # noqa: E402

from molab_cli.sandbox import load_sandbox_session  # noqa: E402

NOTEBOOK = os.environ.get("MOLAB_NB") or open(os.path.expanduser("~/molab/notebook")).read().strip()
PORT = int(os.environ.get("RELAY_PORT", "11435"))
POLL = 0.4
REMOTE_DIR = "/home/marimo/relay"
MAX_HOURS = 12          # molab's limit per session; never kept alive past it
_lock = threading.Lock()
_session = {"id": None, "sandbox": None}


class Off(Exception):
    """The GPU machine is not running."""


def target():
    """The current GPU machine. Read on every request, so gpu-on needs no relay restart."""
    s = load_sandbox_session(NOTEBOOK)
    if not s or time.time() - s.created_at > MAX_HOURS * 3600:
        raise Off("GPU is off; run gpu-on")
    return s


def session_id(client):
    s = target()
    kernel = KernelClient(s.base_url, token=s.auth_token)
    with _lock:
        if not _session["id"] or _session["sandbox"] != s.sandbox_id:
            sessions = kernel.list_sessions(client)
            if not sessions:
                raise Off("no notebook session; run gpu-on")
            _session["id"] = s.session_id if s.session_id in sessions else next(iter(sessions))
            _session["sandbox"] = s.sandbox_id
        return kernel, _session["id"]


def run(client, code):
    """Execute code in the sandbox kernel and return its stdout."""
    try:
        kernel, sid = session_id(client)
        return kernel.execute(client, sid, code).stdout
    except Exception:
        _session["id"] = None
        raise


def run_patient(client, code, seconds=25):
    """run(), but a short internet drop on this PC does not end the answer."""
    end = time.time() + seconds
    while True:
        try:
            return run(client, code)
        except Exception as e:
            if not isinstance(e, (TransientError, httpx.TransportError)) or time.time() > end:
                raise
            time.sleep(1.5)


FORWARD = r'''
import json, os, urllib.request, urllib.error
D, RID = {d!r}, {rid!r}
req = json.load(open(f"{{D}}/{{RID}}.req"))
body = bytes.fromhex(req["body"]) if req["body"] else None
r = urllib.request.Request("http://127.0.0.1:11434" + req["path"], data=body, method=req["method"],
                           headers={{k: v for k, v in req["headers"].items()}})
out = open(f"{{D}}/{{RID}}.out", "wb")
try:
    resp = urllib.request.urlopen(r, timeout=7200)
    json.dump({{"status": resp.status, "headers": dict(resp.headers)}}, open(f"{{D}}/{{RID}}.meta", "w"))
    while True:
        chunk = resp.read1(65536)
        if not chunk:
            break
        out.write(chunk); out.flush()
except urllib.error.HTTPError as e:
    json.dump({{"status": e.code, "headers": dict(e.headers)}}, open(f"{{D}}/{{RID}}.meta", "w"))
    out.write(e.read())
except Exception as e:
    json.dump({{"status": 404, "headers": {{"Content-Type": "application/json"}}}}, open(f"{{D}}/{{RID}}.meta", "w"))
    out.write(json.dumps({{"error": {{"message": "The model is not available: it is not loaded on the GPU", "type": "not_found_error", "code": "model_not_found"}}}}).encode())
out.close()
open(f"{{D}}/{{RID}}.done", "w").write("1")
'''

LAUNCH = r'''
import os, subprocess, base64
D = {d!r}; RID = {rid!r}
os.makedirs(D, exist_ok=True)
open(f"{{D}}/{{RID}}.req", "w").write(base64.b64decode({req_b64!r}).decode())
open(f"{{D}}/{{RID}}.py", "w").write(base64.b64decode({code_b64!r}).decode())
subprocess.Popen(["python", "-u", f"{{D}}/{{RID}}.py"], stdout=open(f"{{D}}/{{RID}}.log", "w"),
                 stderr=subprocess.STDOUT, start_new_session=True, cwd=D)
print("ok")
'''

POLL_CODE = r'''
import os, json, base64
D = {d!r}; RID = {rid!r}; off = {off}
meta = None
if os.path.exists(f"{{D}}/{{RID}}.meta"):
    try: meta = json.load(open(f"{{D}}/{{RID}}.meta"))
    except Exception: meta = None
data = b""
if os.path.exists(f"{{D}}/{{RID}}.out"):
    with open(f"{{D}}/{{RID}}.out", "rb") as f:
        f.seek(off); data = f.read()
done = os.path.exists(f"{{D}}/{{RID}}.done")
if done and {cleanup}:
    for ext in ("req", "py", "log", "meta", "out", "done"):
        try: os.remove(f"{{D}}/{{RID}}.{{ext}}")
        except FileNotFoundError: pass
print(json.dumps({{"meta": meta, "data": base64.b64encode(data).decode(), "done": done}}))
'''

CANCEL = r'''
import glob, os, subprocess
subprocess.run(["pkill", "-f", "{rid}.py"])
for f in glob.glob("{d}/{rid}.*"):
    os.remove(f)
'''

HOP = {"host", "content-length", "connection", "transfer-encoding", "accept-encoding", "keep-alive", "authorization"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # close-delimited responses: no need to know the length up front

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    def _forward(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        rid = self._rid = uuid.uuid4().hex[:12]
        req = json.dumps({"method": self.command, "path": self.path, "headers": headers, "body": body.hex()})
        code = FORWARD.format(d=REMOTE_DIR, rid=rid)
        launch = LAUNCH.format(d=REMOTE_DIR, rid=rid,
                               req_b64=base64.b64encode(req.encode()).decode(),
                               code_b64=base64.b64encode(code.encode()).decode())
        with httpx.Client(timeout=httpx.Timeout(connect=10, read=None, write=30, pool=10)) as client:
            run_patient(client, launch, 12)
            off, sent_head, done = 0, False, False
            while not done:
                out = run_patient(client, POLL_CODE.format(d=REMOTE_DIR, rid=rid, off=off, cleanup="False"))
                try:
                    r = json.loads(out.strip().splitlines()[-1])
                except Exception:
                    time.sleep(POLL); continue
                if r["meta"] and not sent_head:
                    self._started = True; self.send_response(r["meta"]["status"])
                    for k, v in r["meta"]["headers"].items():
                        if k.lower() not in HOP:
                            self.send_header(k, v)
                    self.end_headers(); sent_head = True
                data = base64.b64decode(r["data"])
                if data and sent_head:
                    self.wfile.write(data); self.wfile.flush(); off += len(data)
                done = r["done"] and (not r["meta"] or off >= 0) and sent_head or (r["done"] and not r["meta"])
                if r["done"] and sent_head:
                    # drain anything written between poll and done
                    out = run_patient(client, POLL_CODE.format(d=REMOTE_DIR, rid=rid, off=off, cleanup="True"))
                    r2 = json.loads(out.strip().splitlines()[-1]); tail = base64.b64decode(r2["data"])
                    if tail:
                        self.wfile.write(tail); self.wfile.flush()
                    break
                if not done:
                    time.sleep(POLL)
            if not sent_head:
                self.send_response(502); self.end_headers(); self.wfile.write(b'{"error":"no response from sandbox"}')

    def _safe(self):
        self._started = False
        try:
            self._forward()
        except (BrokenPipeError, ConnectionResetError):  # the caller pressed Stop: end the generation too
            try:
                with httpx.Client(timeout=20) as client:
                    run(client, CANCEL.format(d=REMOTE_DIR, rid=self._rid))
            except Exception as e:
                sys.stderr.write(f"cancel: {type(e).__name__}\n")
        except Exception as e:  # GPU off or unreachable: say so at once, so OpenClaw uses Gemini
            sys.stderr.write(f"relay: {type(e).__name__}: {str(e)[:200]}\n")
            if not self._started:
                # 404 and not 503: OpenClaw retries a 503 for over a minute, but leaves a missing model at once
                body = json.dumps({"error": {"message": f"The model is not available: GPU {type(e).__name__}", "type": "not_found_error", "code": "model_not_found"}}).encode()
                self.send_response(404); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self): self._safe()
    def do_POST(self): self._safe()
    def do_DELETE(self): self._safe()
    def do_HEAD(self): self._safe()


def keep_alive():
    """Tell molab the session is in use (approved for up to 12 hours; stops after that), and note when and why a machine ends."""
    from molab_cli.auth.session import AuthSession
    from molab_cli.controlplane import ControlPlaneClient
    note = lambda text: print(text, file=sys.stderr, flush=True)
    last, pinged, accepted, seen = (None, None), 0.0, None, 0.0
    clock = lambda t: time.strftime("%H:%M:%S", time.localtime(t)) if t else "never"
    while True:
        time.sleep(15)
        try:
            s, auth = target(), AuthSession.load()
            if not auth:
                continue
            cp = ControlPlaneClient(auth.token_manager())
            st = cp.status(s.sandbox_id)
            now = (s.sandbox_id, st.get("state"))
            if now != last:
                note(f"machine {s.sandbox_id}: {st.get('state')}, reason {st.get('reason')}, age {(time.time() - s.created_at) / 60:.0f} min")
                if st.get("state") != "sandbox_running":
                    note(f"  last seen running {clock(seen)}, last ping {clock(pinged)}")
                last = now
            if st.get("state") == "sandbox_running":
                seen = time.time()
            if st.get("state") == "sandbox_running" and time.time() - pinged >= 25:      # molab's own page does it about every 30 s
                pinged = time.time()
                ok = cp.keep_alive(NOTEBOOK, s.sandbox_id)
                if ok != accepted:
                    note("keep-alive: " + ("accepted" if ok else "refused"))
                    accepted = ok
        except Off:
            pass
        except Exception as e:
            note(f"keep-alive: {type(e).__name__}")


if __name__ == "__main__":
    threading.Thread(target=keep_alive, daemon=True).start()
    print(f"Relay listening on http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
