"""Each case in its own process: python3 test.py NAME"""
import json, os, sys, threading, tempfile, time, pathlib, subprocess, socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
if len(sys.argv) == 1:
    names = "net_drop gpu_dead cut_mid net_while_loading boom_once boom_always limit stop_wait turned_off send_while_loading resume no_resume_command signin unreachable relay_down two_chats".split()
    ps = {n: subprocess.Popen([sys.executable, __file__, n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for n in names}
    bad = 0
    for n, p in ps.items():
        out = p.communicate(timeout=50)[0]; bad += p.returncode != 0
        print("PASS" if p.returncode == 0 else "FAIL", n, "" if p.returncode == 0 else out[-700:])
    sys.exit(bad)
T = pathlib.Path(tempfile.mkdtemp()); (T / "molab").mkdir(); M = {"mode": "on", "n": 0, "posts": 0, "loads": 0}
cred = T / "Library/Application Support/molab/profiles/default/credentials.json"; cred.parent.mkdir(parents=True); cred.write_text("{}")
# the stand-in gpu-on reads a list of outcomes, one per start
(T / "molab/gpu-on").write_text(f'''#!/bin/bash
cd {T}; echo x >> starts; n=$(wc -l < starts | tr -d ' '); r=$(sed -n "${{n}}p" plan); echo "GPU machine is on. Starting the model..."; sleep 0.5
case "$r" in net) echo "httpx.ConnectError: [Errno 8] nodename nor servname provided, or not known"; exit 1;; boom) echo "The model did not start: boom"; exit 1;; login) echo "run molab login"; exit 3;; esac
echo on > mode; echo Ready.
'''); (T / "molab/gpu-on").chmod(0o755); (T / "molab/gpu-off").write_text("#!/bin/bash\ntrue\n"); (T / "molab/gpu-off").chmod(0o755)
plan = lambda *a: (T / "plan").write_text("\n".join(a) + "\n")
plan()
mode = lambda m=None: (T / "mode").write_text(m) if m else (T / "mode").read_text().strip()
mode("on"); starts = lambda: len((T / "starts").read_text().split()) if (T / "starts").exists() else 0
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def nope(self):
        m = mode()
        if m in ("net", "dead", "off"):
            w = {"net": "GPU TransientError", "dead": "GPU SandboxTerminatedError", "off": "GPU Off"}[m]
            b = json.dumps({"error": {"message": "The model is not available: " + w, "code": "model_not_found"}}).encode()
            self.send_response(404); self.end_headers(); self.wfile.write(b); return True
    def do_GET(self):
        if self.nope(): return
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"data":[{"id":"qwen"}]}')
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); M["posts"] += 1
        if self.nope(): return
        self.send_response(200); self.end_headers()
        def out(d, fin=None): self.wfile.write(("data: " + json.dumps({"choices": [{"delta": d, "finish_reason": fin}]}) + "\n\n").encode()); self.wfile.flush()
        out({"content": "half "})
        if M.get("cut"): mode(M.pop("cut")); return
        out({"content": "answer"}); out({}, "stop"); self.wfile.write(b"data: [DONE]\n\n")
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
netsrv = socket.create_server(("127.0.0.1", 0)); netport = netsrv.getsockname()[1]
D = T / "data"
os.environ.update(HOME=str(T), AI_CHAT_DATA=str(D), AI_CHAT_GPU_PORT=str(srv.server_port), AI_CHAT_PAUSE="0.1", AI_CHAT_NET=f"127.0.0.1:{netport}")
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "app")); import server as S
(D / "chats").mkdir(parents=True)
up = [True]; S.internet = lambda: up[0]
def net(on): up[0] = on; mode("on" if on else "net")
def send(t="hi", c=None):
    c = c or S.new_chat(); c.add({"role": "user", "text": t, "at": S.now()}); S.start(c); return c
def until(f, t=15):
    e = time.time() + t
    while time.time() < e:
        if f(): return
        time.sleep(.03)
    raise AssertionError("timeout " + str(c_.d["items"][-1] if (c_ := next(iter(S.chats.values()), None)) else "") + str({k: v for k, v in S.gpu.items() if k != "proc"}))
last = lambda c: c.d["items"][-1]
def good(c): until(lambda: not c.busy); i = last(c); assert i["text"] == "half answer" and not i.get("error") and not i.get("note") and not i.get("wait"), i; assert len(c.d["items"]) == 2, c.d["items"]
def net_drop():
    S.gpu_check(); net(False); c = send(); until(lambda: "No internet" in last(c).get("note", "")); assert c.busy and last(c)["wait"]; net(True); good(c); assert starts() == 0
def gpu_dead(): S.gpu_check(); mode("dead"); c = send(); until(lambda: "is starting" in last(c).get("note", "")); good(c); assert starts() == 1
def cut_mid(): S.gpu_check(); M["cut"] = "dead"; c = send(); good(c); assert starts() == 1 and M["posts"] == 2, M
def net_while_loading():
    plan("net", "net"); mode("off"); c = send(); good(c); assert starts() == 3; assert not S.gpu["error"]
def boom_once(): plan("boom"); mode("off"); c = send(); good(c); assert starts() == 2
def boom_always():
    plan(*["boom"] * 9); mode("off"); c = send(); until(lambda: not c.busy); assert "boom" in last(c)["error"] and starts() == 3, (last(c), starts()); assert not last(c).get("note"); time.sleep(.6); assert starts() == 3
def limit():
    real = S.gpu_check; mode("dead"); c = S.new_chat(); c.add({"role": "user", "text": "hi", "at": 0})
    H.do_POST = lambda self: (self.rfile.read(int(self.headers["Content-Length"])), mode("dead"), self.nope()); S.start(c)
    until(lambda: not c.busy, 25); assert "several times" in last(c)["error"] and starts() == 3, (last(c), starts())
    S.start(c); until(lambda: not c.busy, 25); assert starts() == 4, starts()       # pressing Try again gives one more
def stop_wait(): net(False); c = send(); until(lambda: last(c).get("wait")); c.stop.set(); until(lambda: not c.busy, 2); assert last(c)["stopped"] and not last(c).get("note") and starts() == 0
def turned_off():
    plan("boom", "boom", "boom"); mode("off"); c = send(); until(lambda: S.gpu["proc"]); S.gpu_stop(); until(lambda: not c.busy); assert "You turned the GPU off" in last(c)["error"], last(c); n = starts(); time.sleep(.8); assert starts() == n and S.gpu["state"] == "off"
def send_while_loading(): mode("off"); S.gpu_check(); S.gpu_start(); c = send(); good(c); assert starts() == 1 and M["posts"] == 1, M
def resume():
    f = lambda **k: json.dumps({"id": "a" * 32, "title": "t", "created": 1, "updated": time.time(), "cwd": "/", "ask": True, "working": True, "items": [{"role": "user", "text": "hi", "at": 1}, {"role": "assistant", "text": "ha", "at": 1, "calls": [], "wait": True, **k.pop("it", {})}], **k})
    p = D / "chats" / ("a" * 32 + ".json"); p.write_text(f()); S.load_chats(); assert S.chats["a" * 32].resume
    p.write_text(f(resumed=True)); S.load_chats(); assert not S.chats["a" * 32].resume          # not again and again
    p.write_text(f(updated=5)); S.load_chats(); assert not S.chats["a" * 32].resume
    p.write_text(f()); os.environ["X"] = "1"; S.PORT = 0; threading.Thread(target=S.main, daemon=True).start(); until(lambda: S.chats["a" * 32].d["items"][-1]["text"] == "half answer"); good(S.chats["a" * 32]); assert "resumed" not in json.loads(p.read_text())
def no_resume_command():
    p = D / "chats" / ("b" * 32 + ".json"); p.write_text(json.dumps({"id": "b" * 32, "title": "t", "created": 1, "updated": time.time(), "cwd": "/", "ask": False, "working": True, "items": [{"role": "user", "text": "hi", "at": 1}, {"role": "assistant", "text": "", "at": 1, "calls": [{"id": "1", "command": "x", "status": "running", "output": ""}]}]})); S.load_chats(); assert not S.chats["b" * 32].resume
def signin(): plan("login"); mode("off"); c = send(); until(lambda: not c.busy); assert "Sign in" in last(c)["error"] and starts() == 1 and not S.gpu_state()["login"], last(c)
def unreachable(): S.PAUSE = 5; S.gpu_check(); mode("net"); c = send(); c.stop.wait = (lambda w: lambda t=None: w(.05))(c.stop.wait); S.time = type("t", (), {**{k: staticmethod(getattr(time, k)) for k in ("time", "strftime", "localtime")}, "sleep": staticmethod(lambda s: time.sleep(.05))}); good(c); assert starts() == 1
def relay_down(): S.gpu_check(); old = S.GPU_PORT; S.GPU_PORT = 1; c = send(); until(lambda: last(c).get("wait")); S.GPU_PORT = old; good(c); assert starts() == 0
def two_chats(): mode("off"); a, b = send(), send(); good(a); good(b); assert starts() == 1
globals()[sys.argv[1]]()
