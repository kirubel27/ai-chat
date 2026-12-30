"""A stand-in model: replies depend on the last message."""
import json, sys, time
from http.server import *
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); m=open("/tmp/aic-model").read() if __import__("os").path.exists("/tmp/aic-model") else "qwen"
        self.wfile.write(json.dumps({"data":[{"id":m}]}).encode() if "models" in self.path else b'{"status":"ok"}')
    def do_POST(self):
        b=json.loads(self.rfile.read(int(self.headers["Content-Length"]))); ms=b["messages"]; last=ms[-1]
        json.dump(b,open("/tmp/aic-last.json","w"))
        user=[m for m in ms if m["role"]=="user"][-1]["content"]
        def out(d,fin=None): self.wfile.write(("data: "+json.dumps({"choices":[{"delta":d,"finish_reason":fin}]})+"\n\n").encode()); self.wfile.flush()
        if user=="off":
            self.send_response(404); self.end_headers(); self.wfile.write(b'{"error":{"message":"x","code":"model_not_found"}}'); return
        self.send_response(200); self.end_headers()
        try:
            if last["role"]=="tool": out({"content":"RESULT<<"+last["content"]+">>"}); out({}, "stop")
            elif user.startswith("$"):
                for n,c in enumerate(user[1:].split("&&&")):
                    a=json.dumps({"reason":"Test step","command":c})
                    out({"tool_calls":[{"index":n,"id":"x","function":{"name":"run_command","arguments":a[:9]}}]}); out({"tool_calls":[{"index":n,"function":{"arguments":a[9:]}}]})
                out({}, "tool_calls")
            elif user=="think":
                for w in ("I ","wonder"): out({"reasoning_content":w})
                out({"content":"thought it"}); out({}, "stop")
            elif user.startswith("mem "):
                a=json.dumps({"action":user.split()[1],"text":" ".join(user.split()[2:])}); out({"tool_calls":[{"index":0,"id":"x","function":{"name":"memory","arguments":a[:7]}}]}); out({"tool_calls":[{"index":0,"function":{"arguments":a[7:]}}]}); out({}, "tool_calls")
            elif user=="cut":
                out({"tool_calls":[{"index":0,"function":{"name":"run_command","arguments":"{\"reason\":\"x\",\"command\":\"rm -rf"}}]}); out({}, "length")
            elif user=="drop": out({"content":"half"}); return
            elif user=="slow":
                for i in range(200): out({"content":f"w{i} "}); time.sleep(.05)
                out({}, "stop")
            else: out({"content":user}); out({}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError: open("/tmp/aic-cancel","w").write("1")
ThreadingHTTPServer(("127.0.0.1",8798),H).serve_forever()
#"mem"
