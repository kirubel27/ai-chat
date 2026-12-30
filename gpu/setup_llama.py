# Runs INSIDE the molab sandbox (detached). Replaces setup_ollama.py.
#
# Why not plain Ollama: molab sandboxes are gVisor containers with a 32 GB memory
# budget, and any full read of a big model file (Ollama's checksum pass, or an
# mmap load) fills a cache that counts against that budget and gets the container
# killed. llama-server's direct-I/O load mode streams the file to the GPU without
# that cache, and curl downloads skip the checksum pass. We still install the
# Ollama bundle because it ships llama-server with CUDA libraries.
#
#   molab exec nb_XXXX --detach --script setup_llama.py ; molab logs nb_XXXX --follow
import concurrent.futures, json, os, pathlib, subprocess, sys, tarfile, threading, time, urllib.request

# ---- models: short name -> list of file URLs (sharded GGUFs: list all parts in order) ----
MODELS = {
    "hermes":   ["https://huggingface.co/unsloth/Hermes-4-70B-GGUF/resolve/main/Hermes-4-70B-UD-Q5_K_XL.gguf"],
    "devstral": ["OLLAMA:huihui_ai/devstral-2-abliterated:123b"],   # resolved to registry blob URLs below
    "qwen":     ["OLLAMA:huihui_ai/qwen3.5-abliterated:122B"],
    "qwen-heretic": ["https://huggingface.co/mradermacher/Qwen3.5-122B-A10B-heretic-v2-i1-GGUF/resolve/main/Qwen3.5-122B-A10B-heretic-v2.i1-Q5_K_M.gguf.part1of2",
                     "https://huggingface.co/mradermacher/Qwen3.5-122B-A10B-heretic-v2-i1-GGUF/resolve/main/Qwen3.5-122B-A10B-heretic-v2.i1-Q5_K_M.gguf.part2of2"],
}
SIZES = {"Qwen4-35B-A3B-BF16-00001-of-00003.gguf": 36113704416, "Qwen4-35B-A3B-BF16-00002-of-00003.gguf": 35736365888,
         "Qwen4-35B-A3B-BF16-00003-of-00003.gguf": 40960917696}
ARGS = {"qwen4": ["--reasoning", "auto", "--lazy-mode", "on"]}      # the others: REASONING below
IN_RAM = {"qwen4": 2}          # how many of its files, from the first, go to the GPU and are kept ready in memory; the others: all
STANDBY = os.environ.get("STANDBY", "")     # set for the copy of this script that gets the other model ready in the background
WANT = [m for m in os.environ.get("WANT_MODELS", "devstral,hermes").split(",") if m]
SERVE = os.environ.get("SERVE_MODEL", WANT[0] if WANT else "hermes")                      # what to start
CTX = os.environ.get("CTX", "262144")
REASONING = os.environ.get("REASONING", "off")   # on|off|auto  (off = faster, no hidden thinking)

HOME = pathlib.Path.home()
OLLAMA_DIR = HOME / "ollama"
SRV = OLLAMA_DIR / "lib" / "ollama" / "llama-server"
def _free_gb(path):
    s = os.statvfs(path); return s.f_bavail * s.f_frsize / 1e9
def _ram_gb():
    for ln in open("/proc/meminfo"):
        if ln.startswith("MemAvailable"): return int(ln.split()[1]) / 1e6
    return 0.0
STARTED = time.time()
# Loading from memory takes seconds; one reader gets only about 0.1 GB/s from this disk. Memory has room for one model, so:
# the model in use is on the GPU and needs no copy there, and the other one waits in memory, ready for a switch.
RAM, DISK = pathlib.Path("/dev/shm/models"), HOME / "models"
RAM.mkdir(parents=True, exist_ok=True); DISK.mkdir(parents=True, exist_ok=True)

STATE = HOME / "llm_state.json"
ENV = {**os.environ,
       "LD_LIBRARY_PATH": f"{OLLAMA_DIR}/lib/ollama/cuda_v13:{OLLAMA_DIR}/lib/ollama/cuda_v12:{OLLAMA_DIR}/lib/ollama",
       "GGML_BACKEND_PATH": f"{OLLAMA_DIR}/lib/ollama/cuda_v13/libggml-cuda.so"}

def log(*a): print(*a, flush=True)

log(subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True).stdout.strip() or "WARNING: no GPU visible")

# ---- 1. llama-server (from the Ollama bundle) ----
if not SRV.exists():
    log("Installing llama-server (Ollama bundle)...")
    tgz = HOME / "ollama.tar.zst"; OLLAMA_DIR.mkdir(exist_ok=True)
    subprocess.run(["curl", "-fsSL", "-o", str(tgz), "https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst"], check=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "zstandard"], check=True)
    import zstandard
    with open(tgz, "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as z, tarfile.open(fileobj=z, mode="r|") as t:
        t.extractall(OLLAMA_DIR)
    tgz.unlink()
    if not (OLLAMA_DIR / "lib/ollama/cuda_v13").exists():
        ENV["GGML_BACKEND_PATH"] = f"{OLLAMA_DIR}/lib/ollama/cuda_v12/libggml-cuda.so"
log("llama-server ready:", SRV)

# ---- 2. resolve + download model files (curl; no checksum pass) ----
def ollama_blob_urls(ref):
    name, tag = ref.split(":", 1)
    if "/" not in name: name = "library/" + name
    req = urllib.request.Request(f"https://registry.ollama.ai/v2/{name}/manifests/{tag}",
                                 headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    man = json.load(urllib.request.urlopen(req, timeout=60))
    layers = [l for l in man["layers"] if l["mediaType"].endswith("image.model")]
    return [f"https://registry.ollama.ai/v2/{name}/blobs/{l['digest']}" for l in layers], layers

def files_for(short):
    """[(url, name, size)]. Asked from the registry once, then remembered on this machine."""
    memo = HOME / f"files-{short}.json"
    if memo.exists(): return [tuple(x) for x in json.loads(memo.read_text())]
    urls = MODELS[short]
    if urls[0].startswith("OLLAMA:"):
        blobs, layers = ollama_blob_urls(urls[0][7:]); n = len(blobs)
        out = [(u, short + ("" if n == 1 else f"-{i+1:05d}-of-{n:05d}") + ".gguf", l["size"]) for i, (u, l) in enumerate(zip(blobs, layers))]
    else:
        out = [(u, u.rsplit("/", 1)[-1], SIZES.get(u.rsplit("/", 1)[-1])) for u in urls]
    memo.write_text(json.dumps(out))
    return out

PROGRESS = HOME / ("standby.json" if STANDBY else "download.json")      # read by gpu_on.py
LINES, PIECE = 32, 512 << 20           # 32 connections of 512 MB reach ~740 MB/s to the RAM disk here

def fast_download(url, path, size):
    """Fetch a file in pieces over several connections. Carries on after a cut, or from an older one-connection .partial."""
    part, notes = path.with_name(path.name + ".partial"), path.with_name(path.name + ".pieces")
    if path.exists() and not part.exists(): path.rename(part)
    if notes.exists():
        done = set(json.loads(notes.read_text()))
    else:
        have = part.stat().st_size if part.exists() else 0
        done = set(range(have // PIECE)) if have <= size else set()
    save = lambda: (notes.with_suffix(".tmp").write_text(json.dumps(sorted(done))), notes.with_suffix(".tmp").replace(notes))
    save(); part.touch()
    length = lambda i: min(PIECE, size - i * PIECE)
    todo = [i for i in range((size + PIECE - 1) // PIECE) if i not in done]
    lock, bad = threading.Lock(), []

    def piece(i):
        start, end, tries = i * PIECE, i * PIECE + length(i), 0
        with open(part, "r+b", buffering=0) as f:
            f.seek(start)
            while f.tell() < end:
                if bad: return
                at = f.tell()
                r = subprocess.run(["curl", "-fL", "-sS", "-r", f"{at}-{end - 1}", "--connect-timeout", "20", "--speed-limit", "100000", "--speed-time", "20",
                                    "-w", "%{stderr}%{http_code}", url], stdout=f, stderr=subprocess.PIPE, text=True)
                if f.tell() > end or r.stderr[-3:] == "200":      # not the piece we asked for
                    bad.append("the server does not send pieces"); return
                if f.tell() == at:
                    tries += 1
                    if tries >= 8: bad.append(f"curl {r.returncode} {r.stderr[-100:]}"); return
                    time.sleep(min(2 * tries, 10))
        with lock:
            done.add(i); save()
            PROGRESS.write_text(json.dumps({"gb": round(BEFORE[0] + sum(map(length, done)) / 1e9, 1)}))

    with concurrent.futures.ThreadPoolExecutor(LINES) as pool:
        list(pool.map(piece, todo))
    if bad: raise RuntimeError("download stopped: " + bad[0])
    if part.stat().st_size != size: raise RuntimeError("the file has the wrong size")
    part.rename(path); notes.unlink()

BEFORE = [0.0]      # GB of this model's earlier files

def whole(path, size):
    return path.exists() and (size is None or path.stat().st_size == size)

def ram_files(short):
    f = files_for(short); return f[:IN_RAM.get(short, len(f))]

def room_for(short):
    return _ram_gb() - sum((n or 0) for _, _, n in ram_files(short)) / 1e9 > 20

def drop(short):
    """Take a model out of memory, only when the disk has all of it."""
    if not all(whole(DISK / name, n) for _, name, n in files_for(short)): return False
    for _, name, _ in files_for(short):
        p = RAM / name
        if p.is_file() and not p.is_symlink():      # never through a link: that is the copy on disk
            os.truncate(p, 0)       # a running server can hold the file open, and then deleting alone frees nothing
        p.unlink(missing_ok=True)
    return True

def link(short):
    """The parts of a model must sit side by side: the ones that stay on disk are linked from memory."""
    for _, name, _ in files_for(short)[len(ram_files(short)):]:
        if not (RAM / name).exists():
            (RAM / name).unlink(missing_ok=True); (RAM / name).symlink_to(DISK / name)

def copy(src, dst, size, workers=16, piece=512 << 20):
    tmp = dst.with_name(dst.name + ".copy"); t = time.time()
    with open(tmp, "wb") as f: f.truncate(size)
    flags = "skip_bytes,direct" if DISK in src.parents else "skip_bytes"
    def part(at):
        subprocess.run(["dd", f"if={src}", f"of={tmp}", "bs=16M", f"iflag={flags}", "oflag=seek_bytes", "conv=notrunc", f"skip={at}", f"seek={at}", f"count={piece >> 24}"],
                       check=True, stderr=subprocess.DEVNULL)
    with concurrent.futures.ThreadPoolExecutor(workers) as pool: list(pool.map(part, range(0, size, piece)))
    if tmp.stat().st_size != size: raise RuntimeError(f"copying {src.name} failed")
    tmp.rename(dst); log(f"  copied {dst.name} to {'memory' if RAM in dst.parents else 'disk'}: {size/1e9:.0f} GB in {time.time()-t:.0f}s")

def to_ram(short):
    for _, name, size in ram_files(short):
        if not whole(RAM / name, size): copy(DISK / name, RAM / name, size)
    link(short)

def fetch(url, path, size):
    if whole(path, size):
        BEFORE[0] += (size or path.stat().st_size) / 1e9; return
    log(f"  downloading {path.name} ...")
    if size: fast_download(url, path, size)
    else:
        part = path.with_name(path.name + ".partial")
        subprocess.run(["curl", "-fL", "-sS", "-C", "-", "--retry", "8", "--retry-all-errors", "-o", str(part), url], check=True); part.rename(path)
    BEFORE[0] += path.stat().st_size / 1e9

def running():
    """Is a model server still alive? One that has ended can stay in the list as a zombie; that one holds nothing."""
    states = subprocess.run(["ps", "-C", "llama-server", "-o", "stat="], capture_output=True, text=True).stdout.split()
    return any(not st.startswith("Z") for st in states)

def stop_server():
    """End the old model. Its GPU memory is free only when it is really gone."""
    for sig in ("-TERM", "-KILL"):
        subprocess.run(["pkill", sig, "-x", "llama-server"])
        for _ in range(75):
            if not running(): return
            time.sleep(0.2)

def get_ready(short):
    """Have the model's files somewhere the server can load them, quickest way first. Returns the first file."""
    first = files_for(short)[0][1]
    if all(whole(RAM / name, n) for _, name, n in ram_files(short)) and all(whole(DISK / name, n) for _, name, n in files_for(short)[len(ram_files(short)):]):
        link(short); return RAM / first
    for other in {"qwen", "qwen4"} & set(MODELS) - {short}:
        if any((RAM / name).exists() for _, name, _ in files_for(other)) and drop(other):
            for _ in range(30):
                if room_for(short): break
                time.sleep(0.5)
    if all(whole(DISK / name, n) for _, name, n in files_for(short)):
        if not room_for(short):
            stop_server()       # it may still hold its files in memory
            for _ in range(30):
                if room_for(short): break
                time.sleep(0.5)
            else: return DISK / first
        to_ram(short); return RAM / first
    fast = room_for(short) and not any((DISK / (name + ".partial")).exists() or (DISK / name).exists() for _, name, _ in ram_files(short))
    keep = {name for _, name, _ in ram_files(short)} if fast else set()
    for url, name, size in files_for(short): fetch(url, (RAM if name in keep else DISK) / name, size)
    if fast: link(short); return RAM / first
    return get_ready(short)

def standby(using, other):
    """In the background: put the model in use on disk and take it out of memory, then get the other one into memory."""
    for _, name, size in ram_files(using):
        if not whole(DISK / name, size) and whole(RAM / name, size): copy(RAM / name, DISK / name, size)
    drop(using)
    for url, name, size in files_for(other): fetch(url, DISK / name, size) if not whole(RAM / name, size) else None
    for _ in range(60):         # memory just given back takes a moment to show as free
        if room_for(other): break
        time.sleep(1)
    if room_for(other): to_ram(other); log("standby ready:", other)
    else: log("no room in memory for", other)

if STANDBY:
    standby(SERVE, STANDBY); sys.exit(0)

# A background job for the other model may be running: this one goes first. Downloads carry on from where they were.
subprocess.run(["pkill", "-f", "get_standby.py"]); time.sleep(0.3)
subprocess.run(["pkill", "-x", "dd"]); subprocess.run(["pkill", "-x", "curl"])
for d in (RAM, DISK):
    for p in d.glob("*.copy"): p.unlink()

def only(short):
    """One model on this machine: clear away files of any other one, so there is room in memory."""
    keep = {name for _, name, _ in files_for(short)}
    old = [p for d in (RAM, DISK) for p in d.iterdir() if ".gguf" in p.name and p.name.split(".gguf")[0] + ".gguf" not in keep]
    if not old: return
    stop_server()       # it may be using them
    for p in old:
        if not p.is_symlink(): os.truncate(p, 0)
        p.unlink(missing_ok=True)
    log(f"  cleared {len(old)} files of other models")

log(f"=== model {SERVE} ===")
if not os.environ.get("ALSO"): only(SERVE)
try: mp = get_ready(SERVE)
except Exception as e: sys.exit(f"not starting, the model is incomplete: {e}")
log(f"  files ready after {time.time()-STARTED:.0f}s")

def start_server(path, load_mode, wait=900):
    log(f"Starting llama-server: {SERVE} -> {path.name}  (ctx {CTX}, load {load_mode})")
    stop_server()
    srv = subprocess.Popen([str(SRV), "--model", str(path), "--alias", SERVE, "--load-mode", load_mode, "-ngl", "999", "-c", CTX,
                      *ARGS.get(SERVE, ["--reasoning", REASONING]), "-fa", "on", "-b", "4096", "-ub", "2048", "--host", "127.0.0.1", "--port", "11434"],
                     env=ENV, stdout=open(HOME / "llama_server.log", "wb"), stderr=subprocess.STDOUT, start_new_session=True)
    t = time.time()
    while time.time() - t < wait and srv.poll() is None:
        try:
            if json.load(urllib.request.urlopen("http://127.0.0.1:11434/health", timeout=3)).get("status") == "ok":
                log(f"  up after {time.time()-t:.0f}s"); return True
        except Exception: pass
        time.sleep(0.5)
    return False

if not any(start_server(mp, mode) for mode in ("dio", "mmap")):
    sys.exit("the model server did not start: " + (HOME / "llama_server.log").read_text(errors="replace")[-400:])
log("Warming up")         # the first question after a load takes about a minute; do it now, not on the person's time
try:
    body = json.dumps({"model": SERVE, "max_tokens": 16, "messages": [{"role": "user", "content": "The shelf holds paper, tea and lamps. " * 80 + "Say: ready"}]}).encode()
    urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:11434/v1/chat/completions", body, {"Content-Type": "application/json"}), timeout=180).read()
except Exception as e:
    log(f"Warm-up skipped: {type(e).__name__}")
json.dump({"serving": SERVE, "path": str(mp), "ctx": CTX, "reasoning": REASONING}, open(STATE, "w"))
log(f"Done. Serving '{SERVE}' on 127.0.0.1:11434 after {time.time()-STARTED:.0f}s. GPU:",
    subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader"], capture_output=True, text=True).stdout.strip())

def free_copy():
    """The model is on the GPU now. Give back the memory its file takes, unless the server still reads from it."""
    for p in subprocess.run(["pgrep", "-x", "llama-server"], capture_output=True, text=True).stdout.split():
        if ".gguf" in open(f"/proc/{p}/maps").read(): return
        for f in pathlib.Path(f"/proc/{p}/fd").iterdir():
            try:
                if ".gguf" in os.readlink(f): return
            except OSError: pass
    for p in RAM.glob("*.gguf"):
        if p.is_file() and not p.is_symlink(): os.truncate(p, 0); p.unlink()
    log("  gave back the memory of the model file")

if not os.environ.get("ALSO"):
    try: free_copy()
    except Exception as e: log(f"  memory not given back: {type(e).__name__}")

# ---- 4. get the other model ready in memory, so that a switch is only a load ----
OTHER = os.environ.get("ALSO", "")
if OTHER and OTHER != SERVE:
    job = HOME / "get_standby.py"; job.write_bytes(pathlib.Path(__file__).read_bytes())
    subprocess.Popen([sys.executable, "-u", str(job)], env={**os.environ, "STANDBY": OTHER, "SERVE_MODEL": SERVE}, stdout=open(HOME / "standby.log", "w"),
                     stderr=subprocess.STDOUT, start_new_session=True)
