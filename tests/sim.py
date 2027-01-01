"""A simulated room and app for testing Jarvis without a sound: speech from macOS voices
goes in through a pretend microphone, and his own voice echoes back into it.
Use: exec(open("tests/sim.py").read()) then say(), talk(), check()."""
import base64,os,pathlib,re,subprocess,sys,tempfile,threading,time
ROOT=pathlib.Path(__file__).resolve().parent.parent if "__file__" in globals() else pathlib.Path.cwd()
d=tempfile.mkdtemp(); os.environ["JARVIS_HOME"]=d; os.environ.setdefault("JARVIS_MODELS",str(ROOT/"models")); sys.path.insert(0,str(ROOT/"core"))
import numpy as np
from faster_whisper.audio import decode_audio
rng=np.random.default_rng(3); cache={}
def kokoro(v,t):
    """Voices for computers without macOS's: Daniel is the owner, anyone else is a stranger."""
    global tts
    if "tts" not in globals():
        from kokoro_onnx import Kokoro; m=os.environ["JARVIS_MODELS"]; tts=Kokoro(m+"/kokoro-v1.0.int8.onnx",m+"/voices-v1.0.bin")
    x,r=tts.create(t,voice="am_michael" if v=="Daniel" else "af_heart",lang="en-us"); n=len(x)*16000//r; return np.interp(np.arange(n)*r/16000,np.arange(len(x)),x).astype("float32")
def mac(v,t):
    if (v,t) not in cache:
        if sys.platform=="darwin" and not os.environ.get("JARVIS_TEST_KOKORO"): p=d+f"/{len(cache)}.aiff"; subprocess.run(["say","-v",v,"-o",p,t],check=True); a=decode_audio(p,sampling_rate=16000)
        else: a=kokoro(v,t)
        a=a/np.abs(a).max(); k=np.nonzero(np.abs(a)>.02)[0]; cache[v,t]=a[k[0]:k[-1]+1].astype('float32')
    return cache[v,t]
ir=(rng.normal(0,1,1600)*np.exp(-np.arange(1600)/260)).astype('float32'); ir[0]=3; ir*=0.5/np.sqrt((ir**2).sum())
import store,voiceid,link
M=store.MEM; M.name="Sam"; M.city="Boston"; M.quiet="off"
H=link.HUD; H.out=open(os.devnull,"w"); link.log=lambda x:None
class App:
    noise=.006
    enroll={}; mic=True
    def __init__(s): s.t0=time.monotonic(); s.air=np.zeros(16000*900,'float32'); s.out=np.zeros(16000*900,'float32'); s.clips=[]; s.lock=threading.RLock(); s.hold=(0,1); s.gain=1.; s.sounds=[]; s.states=[]; s.duck=0; s.cut=0
    def now(s): return int((time.monotonic()-s.t0)*16000)
    def send(s,**m):
        c=m.get("cmd")
        if c=="play":
            x=np.frombuffer(base64.b64decode(m["pcm"]),'int16')/32768; y=np.interp(np.arange(len(x)*2//3)*1.5,np.arange(len(x)),x).astype('float32')
            with s.lock: s.clips.append([m["id"],m["text"],y,0])
        elif c=="hush":
            with s.lock: s.cut+=bool(s.clips); s.clips=[]
        elif c=="hold": s.hold=(time.monotonic()+m["seconds"],m["level"]); s.duck+=m["seconds"]>0
        elif c=="state": s.states.append((time.monotonic(),m["state"]))
        elif c=="enroll": s.enroll=m
        elif c=="mic": s.mic=m["on"]
    def run(s):
        n=s.now(); part=np.zeros(0)
        while True:
            time.sleep(max(0,(n+320-s.now())/16000)); goal=s.hold[1] if time.monotonic()<s.hold[0] else 1; buf=np.zeros(320,'float32')
            with s.lock:
                i=0
                while i<320 and s.clips and not (goal==0 and s.gain<.02):
                    c=s.clips[0]
                    if c[3]==0: s.sounds.append((time.monotonic(),c[1])); ev({"event":"playing","id":c[0]})
                    k=min(320-i,len(c[2])-c[3]); buf[i:i+k]=c[2][c[3]:c[3]+k]; c[3]+=k; i+=k
                    if c[3]>=len(c[2]): s.clips.pop(0); ev({"event":"played","id":c[0]})
            s.gain+=(goal-s.gain)*.4; s.out[n+320:n+640]=buf*s.gain; n+=320
            if n//960!=(n-320)//960:
                a=n-960; e=np.convolve(s.out[max(0,a-1599):a+960],ir,'full')[min(a,1599):min(a,1599)+960]; x=e+s.air[a:a+960]+rng.normal(0,s.noise,960); q=lambda y:base64.b64encode((np.clip(y,-1,1)*32767).astype('int16').tobytes()).decode()
                m={"event":"mic","pcm":q(x)}
                if s.out[max(0,a-48000):a+2000].any(): m["ref"]=q(s.out[a+640:a+1600])
                if s.mic: ev(m)
app=App(); ev=lambda m:None; H.send=app.send
import session,tools,tasks,computer,brain
did=[]; world={}
def fake_call(name,args):
    t=tasks.current()
    if name in ("act","see_screen"): t.control=True
    st=t.step(tools.title(name,args)); did.append((name,args)); ok=False; r="it was stopped"
    try: w=world.get(name,"ok"); r=w(args) if callable(w) else w; ok=True
    except link.ToolError as e: r=str(e)
    finally: t.end_step(st,ok,r)
    return ok,r,[]
tools.call=fake_call
s=session.Session(); ev=s.event; threading.Thread(target=app.run,daemon=True).start()
def say(v,t,gain=.3): a=mac(v,t)*gain; (lambda n:app.air.__setitem__(slice(n,n+len(a)),app.air[n:n+len(a)]+a))(app.now()); time.sleep(len(a)/16000); return time.monotonic()
def until(f,limit=20):
    e=time.monotonic()+limit
    while time.monotonic()<e and not f(): time.sleep(.01)
    return f()
def quiet(limit=40): time.sleep(.9); until(lambda:not(s.tasks.active or s.speaker.busy or s.mic.segment.active),limit); time.sleep(.3)
def said(since=0): return [x for t,x in app.sounds if t>=since and x]
def check(n,ok,x=""): print("PASS" if ok else "FAIL",n,x,flush=True)
def asleep(): s.open_until=0; until(lambda:not s.awake,6); time.sleep(.3)
def talk(t,wait=True,v="Daniel"):
    """Say something; returns (seconds until Jarvis made a sound, what he said, what he did)"""
    mac(v,t); did.clear(); e=say(v,t); ok=until(lambda:said(e-.2),25); w=next((a for a,x in app.sounds if a>=e-.2 and x),e+99)-e
    if wait: quiet()
    return w,said(e-.2),list(did)
vs=[]
for l in session.PHRASES:
    a=mac("Daniel",l)*.3; (lambda n:app.air.__setitem__(slice(n,n+len(a)),app.air[n:n+len(a)]+a))(app.now()); u=None; sg=s.mic.segment
    while u is None:
        b,sc=s.mic.q.get()
        if sg.feed(b,sc): u=sg.audio(); sg.reset()
    vs.append(u)
s.voice.learn(vs); threading.Thread(target=s.run,daemon=True).start()
def bye(): s.ears.engine.stop(); s.speaker.engine.stop(); s.brain.release(); sys.stdout.flush(); os._exit(0)
