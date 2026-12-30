import json, os, sys, threading, tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LIMIT = [20000]; SEEN = []
def real(b): return int(len(json.dumps(b["messages"] + b.get("tools", []))) / 2.3)      # denser than the app's guess
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); n = real(b)
        SEEN.append((n, b))
        if n + b["max_tokens"] > LIMIT[0] + b["max_tokens"] and n > LIMIT[0]:
            self.send_response(400); self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": f"request ({n} tokens) exceeds the available context size ({LIMIT[0]} tokens), try increasing it"}}).encode()); return
        self.send_response(200); self.end_headers()
        notes = "Write notes on the conversation" in b["messages"][-1]["content"]
        for d in ({"choices": [{"delta": {"content": "NOTES-7" if notes else "answer"}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                  {"choices": [], "usage": {"prompt_tokens": n}}):
            self.wfile.write(f"data: {json.dumps(d)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(AI_CHAT_DATA=tempfile.mkdtemp(), AI_CHAT_GPU_PORT=str(srv.server_port))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")); import server as S
(S.DATA / "chats").mkdir(parents=True, exist_ok=True)
ok = True
def check(name, cond, extra=""):
    global ok; ok &= bool(cond); print("PASS" if cond else "FAIL", name, extra)
def ask(c, text):
    c.add({"role": "user", "text": text, "at": S.now()}); SEEN.clear(); S.work(c)
    return c.d["items"][-1]

c = S.new_chat(); S.window = 20000
it = ask(c, "hello"); check("short chat answers", it["text"] == "answer" and "error" not in it and len(SEEN) == 1)
for i in range(30):
    it = ask(c, f"question {i} " + "x1f9 " * 600)
    if "error" in it: break
check("30 long turns, no error", "error" not in it, it.get("error", ""))
check("older messages were summed up", c.d.get("memory", {}).get("text") == "NOTES-7", str(c.d.get("memory")))
check("sent stays under the limit", SEEN[-1][0] <= 20000, SEEN[-1][0])
check("notes reach the model", "NOTES-7" in SEEN[-1][1]["messages"][0]["content"])
check("newest question word for word", SEEN[-1][1]["messages"][-1]["content"].startswith("question 29 ") and len(SEEN[-1][1]["messages"][-1]["content"]) > 2900)
check("all messages still kept", len(c.d["items"]) == 62, len(c.d["items"]))
check("app learned the server counts higher", c.d["ratio"] > 1.2, round(c.d["ratio"], 2))

c = S.new_chat(); S.window = 262144      # app thinks big, server is small
it = ask(c, "y " * 40000); check("one huge message: trimmed and answered", it["text"] == "answer" and "error" not in it, f"{len(SEEN)} tries, {it.get('error','')}")
check("window learned from the error", S.window == 20000, S.window)

c = S.new_chat(); S.window = 20000
c.add({"role": "user", "text": "run things", "at": S.now()})
for i in range(8):
    c.add({"role": "assistant", "text": "", "calls": [{"id": f"k{i}", "command": "ls", "reason": "r", "status": "done", "output": "z9 " * 4000, "code": 0}]})
it = ask(c, "what did you find?"); check("long command output fits", it["text"] == "answer" and "error" not in it, it.get("error", ""))
ms = SEEN[-1][1]["messages"]
ids = {t["id"] for m in ms for t in m.get("tool_calls", [])}
check("every tool reply has its call", all(m["tool_call_id"] in ids for m in ms if m["role"] == "tool"))
print("ALL PASS" if ok else "SOME FAILED")