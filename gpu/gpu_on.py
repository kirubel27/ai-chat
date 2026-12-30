"""Launch the GPU machine, start the model on it and wait until it answers."""
import base64, json, os, pathlib, sys, time
import httpx
from molab_cli.auth.session import require_auth
from molab_cli.errors import MolabError
from molab_cli.kernel import KernelClient
from molab_cli.sandbox import ensure_session, load_sandbox_session

NB = os.environ.get("MOLAB_NB") or (pathlib.Path.home() / "molab/notebook").read_text().strip()
MODEL = next((a for a in sys.argv[1:] if not a.startswith("-")), "qwen")
ALSO = ""      # one model only; a second one here would be kept ready in memory
CTX = os.environ.get("CTX", "262144")
SETUP = base64.b64encode((pathlib.Path(__file__).parent / "setup_llama.py").read_bytes()).decode()

START = f'''
import base64, json, os, subprocess, sys, urllib.request
H = "/home/marimo"
def serving():
    try:
        ok = json.load(urllib.request.urlopen("http://127.0.0.1:11434/health", timeout=3)).get("status") == "ok"
        return ok and json.load(open(H + "/llm_state.json"))["serving"] == {MODEL!r}
    except Exception: return False
busy = subprocess.run(["pgrep", "-f", "setup_llama.py"], capture_output=True).stdout
if not serving() and not busy:
    open(H + "/setup_llama.py", "wb").write(base64.b64decode("{SETUP}"))
    env = dict(os.environ, WANT_MODELS={MODEL!r}, SERVE_MODEL={MODEL!r}, CTX={CTX!r}, REASONING="off", ALSO={ALSO!r})
    if os.path.exists(H + "/download.json"): os.remove(H + "/download.json")
    subprocess.Popen([sys.executable, "-u", H + "/setup_llama.py"], stdout=open(H + "/setup.log", "w"),
                     stderr=subprocess.STDOUT, start_new_session=True, cwd=H, env=env)
'''
CHECK = ('''
import glob, json, os, subprocess
H = "/home/marimo"
log = open(H + "/setup.log").read() if os.path.exists(H + "/setup.log") else ""
print(json.dumps({"tail": log[-600:], "done": "Done. Serving '%s'" in log, "gb": json.load(open(H + "/download.json"))["gb"] if os.path.exists(H + "/download.json") else 0.0,
                  "busy": bool(subprocess.run(["pgrep", "-f", "setup_llama.py"], capture_output=True).stdout)}))
''' % MODEL)


def main():
    stored = load_sandbox_session(NB)
    with httpx.Client(timeout=20) as http:
        ready = False
        if stored and stored.session_id:        # the machine is probably on already: just ask it, which saves several seconds
            sandbox, kernel = stored, KernelClient(stored.base_url, token=stored.auth_token)
            try:
                kernel.execute(http, stored.session_id, START); ready = True
            except (MolabError, httpx.HTTPError):
                pass
        if not ready:
            sandbox = ensure_session(NB, require_auth().token_manager(), inject_secrets=False, health_timeout=120)
            kernel = KernelClient(sandbox.base_url, token=sandbox.auth_token)
        print("GPU machine is on. Starting the model...", flush=True)
        def run(code):
            for attempt in range(4):
                try:
                    if attempt == 0 and sandbox.session_id: return kernel.execute(http, sandbox.session_id, code).stdout
                    sessions = kernel.list_sessions(http)
                    sid = sandbox.session_id if sandbox.session_id in sessions else next(iter(sessions))
                    return kernel.execute(http, sid, code).stdout
                except (MolabError, httpx.HTTPError, StopIteration):
                    if attempt == 3: raise
                    time.sleep(3)
        if not ready: run(START)
        if "--no-wait" in sys.argv: return
        end, shown = time.time() + 3600, None
        while time.time() < end:
            s = json.loads(run(CHECK).strip().splitlines()[-1])
            if s["done"]:
                print("Ready."); return
            if not s["busy"]:
                sys.exit("The model did not start:\n" + s["tail"])
            if s["gb"] != shown:
                print(f"  downloaded {s['gb']} GB", flush=True); shown = s["gb"]
            time.sleep(0.7)
        sys.exit("Still not ready after an hour. Run gpu-on again to keep waiting.")


try:
    main()
except MolabError as e:
    sys.exit(f"{e}\n{getattr(e, 'hint', '') or ''}")
