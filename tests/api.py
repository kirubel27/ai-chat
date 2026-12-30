import http.client, json, os, threading, time, sys, pathlib, concurrent.futures as cf
P=8799; KEY=open("/tmp/aic-data/key").read().strip()
G={"Host":f"127.0.0.1:{P}","Cookie":"ai_chat_key="+KEY,"X-AI-Chat":"1"}
def req(m,p,b=None,h=G):
    c=http.client.HTTPConnection("127.0.0.1",P,timeout=20); c.putrequest(m,p,skip_host=True)
    d=json.dumps(b or {}).encode() if m=="POST" else b""
    for k,v in h.items(): c.putheader(k,v)
    if d: c.putheader("Content-Length",str(len(d)))
    c.endheaders(d); r=c.getresponse(); return r.status,r.read(),r
def post(p,**b): s,d,_=req("POST","/api/"+p,b); return s,json.loads(d)
def snap(i):
    c=http.client.HTTPConnection("127.0.0.1",P,timeout=20); c.request("GET",f"/api/chats/{i}/events",headers=G); r=c.getresponse(); l=r.readline(); c.close(); return json.loads(l[5:])["chat"]
def until(i,f,t=12):
    e=time.time()+t
    while time.time()<e:
        s=snap(i)
        if f(s): return s
        time.sleep(.2)
    raise AssertionError("timeout: "+json.dumps(snap(i))[-600:])
idle=lambda s: not s["busy"]; run=lambda s:any(c["status"]=="running" for c in s["items"][-1].get("calls",[])); wait=lambda s:any(c["status"]=="waiting" for c in s["items"][-1].get("calls",[]))
def chat(t,ask=False):
    i=post("chats")[1]["id"]
    if not ask: post(f"chats/{i}/ask",on=False)
    s,r=post(f"chats/{i}/send",text=t); assert s==200,r; return i
def calls(s): return [c for it in s["items"] for c in it.get("calls",[])]
def t_security():
    bad=lambda **k:{**G,**k}
    noc={k:v for k,v in G.items() if k!="Cookie"}; nox={k:v for k,v in G.items() if k!="X-AI-Chat"}
    assert req("GET","/",h=noc)[0]==403; assert req("GET","/",h=bad(Host="evil.com"))[0]==403
    assert req("POST","/api/chats",{},nox)[0]==403; assert req("POST","/api/chats",{},bad(Origin="http://evil.com"))[0]==403
    assert req("GET","/open?k=wrong",h=noc)[0]==403; assert req("GET","/open?k="+KEY,h=noc)[0]==303
    assert req("GET","/../server.py")[0]==404 and req("GET","/%2e%2e/server.py")[0]==404
    assert req("GET","/")[0]==200
def t_once():
    i=chat("hey"); until(i,idle); h={**G,"X-Request":"same-"+i}
    r=[req("POST",f"/api/chats/{i}/send",{"text":"only once"},h)[0] for _ in range(3)]; s=until(i,idle); assert r==[200]*3 and len(s["items"])==4,(r,len(s["items"]))
def t_text(): s=until(chat("hello ሰላም"),idle); assert s["items"][-1]["text"]=="hello ሰላም"
def t_ask():
    open("/tmp/aic-x","w").close(); i=chat("$rm /tmp/aic-x",True); until(i,wait); time.sleep(1); assert os.path.exists("/tmp/aic-x")
    c=calls(snap(i))[0]["id"]; post(f"chats/{i}/decide",call="other",ok=True); time.sleep(.6); assert os.path.exists("/tmp/aic-x")
    post(f"chats/{i}/decide",call=c,ok=False); s=until(i,idle); assert os.path.exists("/tmp/aic-x") and calls(s)[0]["status"]=="denied" and "chose not" in s["items"][-1]["text"]
def t_approve():
    i=chat("$echo hi; exit 3",True); s=until(i,wait); post(f"chats/{i}/decide",call=calls(s)[0]["id"],ok=True); s=until(i,idle); c=calls(s)[0]; assert c["exit"]==3 and c["output"]=="hi",c; assert "exit code 3" in s["items"][-1]["text"]
def t_cwd():
    i=chat("$cd /usr/share && false&&&pwd"); s=until(i,idle); assert s["cwd"]=="/usr/share" and calls(s)[1]["output"]=="/usr/share",calls(s); assert calls(s)[0]["exit"]==1
def t_tidy():
    i=chat(r"$printf '\033[31mred\033[0m\n10%%\r99%%\nሰላም\n'"); s=until(i,idle); assert calls(s)[0]["output"]=="red\n99%\nሰላም",calls(s)
def t_big(): s=until(chat("$seq 1 200000"),idle); o=calls(s)[0]["output"]; assert len(o)<61000 and o.startswith("1\n") and o.endswith("200000"); assert len(s["items"][-1]["text"])<13000
def t_secret():
    i=chat("$read -s -p 'Password: ' x </dev/tty; echo; echo got ${#x}"); s=until(i,lambda s:run(s) and calls(s)[0].get("secret")); post(f"chats/{i}/input",text="hunter22"); s=until(i,idle); assert "got 8" in calls(s)[0]["output"] and "hunter22" not in json.dumps(s)
def t_input(): i=chat("$read x; echo you said $x"); until(i,run); post(f"chats/{i}/input",text="yes"); s=until(i,idle); assert "you said yes" in calls(s)[0]["output"]
def t_stop():
    i=chat("$trap '' INT; sleep 987 & sleep 986"); until(i,run); time.sleep(.5); post(f"chats/{i}/stop"); s=until(i,idle,8); assert calls(s)[0]["status"]=="stopped"; time.sleep(.3); assert os.system("pgrep -x sleep -a | grep -qE '98[67]$'")!=0
def t_background(): t=time.time(); s=until(chat("$sleep 55 & echo started"),idle,6); assert calls(s)[0]["output"].endswith("started")
def t_detached(): s=until(chat("$nohup sleep 44 >/dev/null 2>&1 &"),idle,6); time.sleep(.5); assert os.system("pgrep -f '^sleep 44$' >/dev/null")==0; os.system("pkill -f '^sleep 44$'")
def t_stopgen():
    i=chat("slow"); until(i,lambda s:len(s["items"][-1].get("text",""))>20); assert post(f"chats/{i}/send",text="x")[0]==409; post(f"chats/{i}/stop"); s=until(i,idle,3); assert s["items"][-1]["stopped"]; time.sleep(.5); assert os.path.exists("/tmp/aic-cancel")
def t_cut(): s=until(chat("cut"),idle); assert not calls(s) and "maximum length" in s["items"][-1]["note"]
def t_drop(): s=until(chat("drop"),idle); assert "cut before" in s["items"][-1]["error"]; 
def t_off(): i=chat("off"); s=until(i,idle); assert "GPU is off" in s["items"][-1]["error"]; post(f"chats/{i}/retry"); s=until(i,idle); assert len(s["items"])==2
def t_long():
    i=chat("start"); until(i,idle)
    for n in range(9): post(f"chats/{i}/send",text=f"m{n} "+"word "*8000); until(i,idle)
    s=snap(i); assert len(s["items"])==20 and not s["items"][-1].get("error")
def t_delete(): i=chat("bye"); until(i,idle); post(f"chats/{i}/delete"); assert not os.path.exists(f"/tmp/aic-data/chats/{i}.json") and req("GET",f"/api/chats/{i}/events")[0]==404
def t_sudo():
    i=chat("$sudo -k; sudo true"); s=until(i,lambda s:not s["busy"] or any(c.get("secret") for c in calls(s)),12); 
    if s["busy"]: post(f"chats/{i}/stop"); until(i,idle,8)
    else: raise AssertionError("sudo did not ask: "+calls(s)[0]["output"])
T=[f for n,f in list(globals().items()) if n.startswith("t_")]; bad=0
def one(f):
    try: f(); return f.__name__,"ok"
    except Exception as e: return f.__name__,f"FAIL {type(e).__name__} {str(e)[:500]}"
with cf.ThreadPoolExecutor(5) as ex:
    for n,r in ex.map(one,T): print(n,r)
