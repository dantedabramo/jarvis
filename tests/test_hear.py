"""The listening, start to finish, on any computer and without Claude: python tests/test_hear.py
He hears his name and a command, and ignores other voices and talk that isn't for him."""
exec(open(__import__("pathlib").Path(__file__).parent/"sim.py",encoding="utf-8").read())
bad=0; c0=check
def check(n,ok,x=""):
    global bad
    bad+=not ok; c0(n,ok,x)
def ignored(v,q): mac(v,q); asleep(); t=s.tasks.last; n=len(app.sounds); say(v,q); time.sleep(3); return s.tasks.last is t and len(app.sounds)==n
s.ears.transcribe(np.zeros(16000,"float32")); s.speaker.synth("Ready.").result(60)
w,r,a=talk("What time is it, Jarvis?"); check("his name and a question",bool(r) and "It's" in r[0],"%.1fs %s"%(w,r))
w,r,a=talk("Jarvis, take a screenshot"); check("his name and a command",a==[("take_screenshot",{})],"%.1fs %s"%(w,a))
for q in ("I told Jarvis about the party yesterday","Can you close the door please"): check("not for him: "+q,ignored("Daniel",q))
check("someone else calling him",ignored("Samantha","Jarvis, take a screenshot"))
print("failures:",bad,flush=True)
if bad: os._exit(1)
bye()
