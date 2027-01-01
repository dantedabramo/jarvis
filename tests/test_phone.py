"""A whole phone call with Jarvis through a pretend calling service: python tests/test_phone.py"""
exec(open(__import__("pathlib").Path(__file__).parent/"sim.py").read())
sys.path.insert(0,str(ROOT/"tests"))
from fake_sip import Server
from sip import Phone
from phonecall import resample
srv=Server({"jarvis":"pw1","me":"pw2"}); M.phone={"jarvis":"jarvis@127.0.0.1","me":"me","answer":True,"server":"127.0.0.1","port":srv.port,"tls":False}
me=Phone("me@127.0.0.1","pw2","127.0.0.1",srv.port,tls=False); me.register(); ear=[]; T=[]
def got(a): ear.append(a); T.append(time.monotonic())
me.on_audio=got; rang=[]; now_=[None]
def ring(c): rang.append(time.monotonic()); time.sleep(.6); me.answer(c); now_[0]=c
me.on_incoming=ring; from speech import Ears; you=Ears()
def hear(since):
    a=np.concatenate([x for x,t in zip(ear,T) if t>=since] or [np.zeros(800)]); return you.transcribe(resample(a,2,1)) if np.abs(a).max()>.02 else ""
def loud(since): return [t for x,t in zip(ear,T) if t>=since and np.abs(x).max()>.03]
def tell(t): a=mac("Samantha",t)*.5; now_[0].media.play(resample(np.concatenate([a,np.zeros(1600)]),1,2)); time.sleep(len(a)/16000); return time.monotonic()
def settle(n=1.6,limit=25):
    b=time.monotonic()
    while time.monotonic()-b<limit:
        time.sleep(.1); l=loud(b-.1)
        if l and time.monotonic()-l[-1]>n: return
keep=dict(M.phone); s.phone_settings({"event":"phone","password":"pw1"}); check("a restart keeps the accounts",M.phone==keep); check("signs in",s.line.test()=="ok"); b=time.monotonic()
s.line.plan("Good morning, sir. It is seven o'clock, and you have the dentist at nine."); until(lambda:now_[0],15); check("the phone rings",bool(rang),"%.1fs after asking"%(rang[0]-b if rang else 99)); settle(); h=hear(b); check("opens with the message","dentist" in h.lower(),h); check("encrypted",now_[0].media.encrypted)
world["weather"]="Boston. Now 31 and clear. Today: clear, high 38, low 24."
for q,want in (("What's the weather like today?","3"),("And what is twelve times twelve?","144")): e=tell(q); settle(); l=loud(e); h=hear(e); check("on the phone: "+q,want in h,"%.1fs %s"%((l[0]-e) if l else 99,h))
real=s.brain.answer; s.brain.answer=lambda text,task,on: on("The history of the city goes back over two thousand years. It began as a small trading post beside a wide river. Merchants came from far away to sell cloth and spices. ") if "history" in text else real(text,task,on)
e=tell("Tell me the history of the city."); time.sleep(3.5); x=tell("Actually, what is the capital of France?"); time.sleep(.4); settle(); h=hear(x); check("can be interrupted on the phone","paris" in h.lower(),h)
world["send_message"]=lambda a: "handed to Messages" if s.confirm("Shall I send Anna this: running late?") else (_ for _ in ()).throw(link.ToolError("the user said no, so it was not sent")); world["find_person"]="Anna Smith | mobile +1 555 010 9999"
e=tell("Text Anna that I'm running late."); until(lambda:s.asking is not None,25); time.sleep(3.2); did.clear(); tell("Yes, go ahead."); settle(); h=hear(e); check("asks before sending, on the phone","shall i send" in h.lower() and s.asking is None,h[-150:])
check("the Mac's microphone is off during a call",not app.mic); check("the Mac's screen stays dark during a call",not [x for x in app.states if x[1]!="idle"],app.states[-3:]); c=now_[0]; e=tell("That's all, goodbye."); check("hangs up politely",c.ended.wait(8),hear(e)); time.sleep(1); check("back to normal, microphone on again",s.tasks.active is None and app.mic)
me.on_incoming=None; now_[0]=None; c=me.dial("jarvis"); now_[0]=c; e=time.monotonic(); settle(); check("you ring him: he answers","sir" in hear(e).lower(),hear(e)); me.hang_up(c); time.sleep(1); check("and notices you hang up",s.tasks.active is None)
s.line.plan("x","03:00"); check("planned calls are kept",len(json_:=__import__("json").load(open(os.path.join(d,"calls.json"))))==1); you.engine.stop(); bye()
