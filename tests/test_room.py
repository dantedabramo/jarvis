"""Spoken conversations, start to finish: python tests/test_room.py manners|work"""
exec(open(__import__("pathlib").Path(__file__).parent/"sim.py").read())
part=sys.argv[1]; bad=0; c0=check
def check(n,ok,x=""):
    global bad
    bad+=not ok; c0(n,ok,x)
LONG="The history of the city goes back over two thousand years. It began as a small trading post beside a wide river. Merchants came from far away to sell cloth and spices. Over time it grew into a capital with towers and bridges. Many famous writers lived there and described its narrow streets. Today it is known for museums and gardens. "
real=s.brain.answer; s.brain.answer=lambda text,task,on: on(LONG) if "history" in text else real(text,task,on)
def idle(sec=3):
    t=s.tasks.last; n=len(app.sounds); time.sleep(sec); return s.tasks.last is t and len(app.sounds)==n
def ignored(v,q):
    mac(v,q); t=s.tasks.last; n=len(app.sounds); st=len(app.states); say(v,q); time.sleep(1.9); return s.tasks.last is t and len(app.sounds)==n and not any(x[1]!="idle" for x in app.states[st:])
if part=="manners":
    w,r,a=talk("Jarvis, open Safari"); check("his name and a command, from asleep",a==[("open_app",{"name":"Safari"})],"%.1fs"%w)
    asleep(); check("no name, no answer",ignored("Daniel","Turn the volume up")); asleep()
    for q in ("I told Jarvis about the party yesterday","What time does the film start tonight","Can you close the door please","Open the window it is so hot in here","Stop it you are being silly","Yeah I will be there around six"): check("not for him: "+q,ignored("Daniel",q))
    for v,q in (("Samantha","Jarvis, take a screenshot"),("Aaron","Hey Jarvis, open Safari"),("Karen","Jarvis, what is the weather")): check("someone else: "+q,ignored(v,q))
    t=s.tasks.last; say("Daniel","Jarvis"); until(lambda:app.states[-1][1]=="listening",3); check("only his name: he listens, without talking",app.states[-1][1]=="listening" and not s.speaker.busy); time.sleep(.6); did.clear(); e=say("Daniel","take a screenshot"); until(lambda:did,5); check("  then the request",bool(did),"%.1fs"%(time.monotonic()-e)); quiet()
    asleep(); say("Daniel","Jarvis"); time.sleep(9.5); check("  and gives up quietly",not s.awake and app.states[-1][1]=="idle",app.states[-1][1])
    say("Daniel","Jarvis, tell me the history"); until(lambda:s.speaker.audible,15); time.sleep(1)
    for v,q in (("Samantha","Did you remember to buy the milk"),("Aaron","No I think we should leave at nine")): say(v,q); time.sleep(.8)
    check("people talking while he speaks: he carries on",s.speaker.busy and not s.speaker.cancelled.is_set()); e=say("Daniel","Stop"); until(lambda:not s.speaker.busy,4); check("stop",not s.speaker.busy,"%.1fs"%(time.monotonic()-e)); check("  and says nothing more",idle(2.5)); asleep()
    say("Daniel","Jarvis, tell me the history"); until(lambda:s.speaker.audible,15); time.sleep(2); did.clear(); e=say("Daniel","Jarvis, open Safari"); until(lambda:did,6); check("a new request over him",bool(did),"%.1fs"%(time.monotonic()-e)); quiet()
    w,r,a=talk("What time is it, Jarvis?"); check("name at the end",bool(r) and "It's" in r[0],"%.1fs %s"%(w,r)); asleep(); time.sleep(46); check("models released when idle",not s.ears.engine.up and not s.speaker.engine.up)
if part=="work":
    world["weather"]="Boston. Now 31 and clear. Tomorrow: rain, high 42, low 30, 80 percent chance of rain."
    for q in ("Jarvis, who painted the Mona Lisa","Jarvis, do I need an umbrella tomorrow","Jarvis, how long would it take to walk ten miles"): w,r,a=talk(q); check(q,bool(r),"%.1fs %s %s"%(w," ".join(r)[:170],a))
    def slow(a): tasks.current().sleep(2); return 'click was performed. Result: now showing button "Next"'
    world.update(see_screen='App in front: Mail. Window: Inbox. Coordinates are in a 1400 by 905 space.\n[0] button "Next" at 300,60\n[1] button "Archive" at 400,60\n[2] text "Message 1 of 40" at 500,60',act=slow,run_applescript=lambda a:(tasks.current().sleep(3),"ok")[1])
    mac("Daniel","Cancel"); did.clear(); e=say("Daniel","Jarvis, go through my inbox and archive every newsletter one by one"); until(lambda:said(e-.2),6); w=next((a for a,x in app.sounds if a>=e-.2 and x),e+9)-e; check("long job: says so straight away",w<2.2,"%.1fs %s"%(w,said(e-.2)[:1])); until(lambda:len(did)>=2,40); time.sleep(.5); job=s.tasks.active; e=say("Daniel","Cancel"); until(lambda:not job or not job.active,8); k=len(did); g=time.monotonic()-e; time.sleep(4); check("cancel stops it dead",bool(job) and job.state.value=="cancelled" and len(did)==k,"%.1fs, %d actions after"%(g,len(did)-k)); quiet()
    world["send_message"]=lambda a: "handed to Messages" if s.confirm("Shall I send Anna this: running late?") else (_ for _ in ()).throw(link.ToolError("the user said no, so it was not sent")); world["find_person"]="Anna Smith | mobile +1 555 010 9999"
    for ans,want in (("Yes, go ahead",1),("No, don't",0)):
        mac("Daniel",ans); b=time.monotonic(); say("Daniel","Jarvis, text Anna that I'm running late" if want else "Jarvis, text Anna happy birthday"); until(lambda:any("Shall I" in x for x in said(b)),25); until(lambda:not s.speaker.busy); job=s.tasks.active; time.sleep(.3); say("Daniel",ans); until(lambda:not job or not job.active,20); quiet(); check("asks before sending; answer: "+ans,bool(job) and any(x["state"]=="done" for x in job.steps if x["text"]=="Writing a message")==bool(want)," ".join(said(b))[-120:])
    world["set_timer"]=lambda a:(tasks.current().undos.append(lambda:"5 minute timer cancelled"),"5 minute timer started")[1]; talk("Jarvis, set a timer for five minutes"); w,r,a=talk("Jarvis, cancel that"); check("cancel straight after takes it back",any("cancelled" in x for x in r),r)
    w,r,a=talk("Jarvis, cancel"); check("nothing to cancel: honest",any("othing is running" in x for x in r),r)
if part=="stop":
    res=[]
    for i,(word,after) in enumerate((("Stop",1.5),("Stop",3.0),("Wait",2.0),("Cancel",2.5),("Stop talking",2.0),("Jarvis, stop",3.0),("Be quiet",1.5),("Stop",2.2))):
        a=mac("Daniel",word); say("Daniel","Jarvis, tell me the history"); until(lambda:s.speaker.audible,15); time.sleep(after); e=say("Daniel",word); until(lambda:not s.speaker.busy,4); g=time.monotonic()-e; res.append("%s %.1fs"%(word,g)); check("stop: "+word,g<2,"%.1fs"%g); s.speaker.stop(); s.tasks.cancel(); time.sleep(.5); asleep() if i%2 else None
    b=time.monotonic(); say("Daniel","Jarvis, tell me the history"); until(lambda:s.speaker.audible,15); b=time.monotonic(); quiet(60); check("finishes when nobody interrupts",time.monotonic()-b>19,"%.0fs"%(time.monotonic()-b))
if part=="reply":
    world["find_person"]="Anna Smith | mobile +1 555 010 9999"; world["send_message"]=lambda a: "handed to Messages" if s.confirm("Shall I send Anna this: "+a["text"]) else (_ for _ in ()).throw(link.ToolError("the user said no, so it was not sent"))
    def asked(q,ans):
        if ans: mac("Daniel",ans)
        b=time.monotonic(); did.clear(); say("Daniel",q); until(lambda:any("Shall I" in x for x in said(b)),25); until(lambda:not s.speaker.busy); time.sleep(.3); n=len(said(b)); ans and say("Daniel",ans); until(lambda:len([1 for x in did if x[0]=="send_message"])>1 or not s.tasks.active,30); return b,n
    b,n=asked("Jarvis, text Anna that dinner is at seven","Yes, but make it eight o'clock"); until(lambda:sum("Shall I" in x for x in said(b))>1,15); m=[a["text"] for k,a in did if k=="send_message"]; check("'yes, but make it eight' changes the message",len(m)>1 and ("eight" in m[-1].lower() or "8" in m[-1]),m); until(lambda:not s.speaker.busy); time.sleep(.3); say("Daniel","Yes"); quiet(); check("  and then sends it",s.tasks.last.state.value=="completed"," ".join(said(b))[-90:])
    b,n=asked("Jarvis, text Anna happy birthday",None); quiet(50); check("no answer: says so, doesn't claim you said no",not s.tasks.active and "said no" not in " ".join(said(b)[n:]).lower()," ".join(said(b)[n:]))
if part=="talk":
    s.brain.answer=lambda text,task,on: on("Which one, the red or the blue?" if "which" in text.lower() else "The "+("red" if "red" in text else "other")+" one it is.")
    w,r,a=talk("Jarvis, which car should I get"); time.sleep(1); n=len(app.sounds); say("Daniel","The red one please"); quiet(); check("answers his question without the name",any("red one it is" in x for _,x in app.sounds[n:]),[x for _,x in app.sounds[n:]]); n=len(app.sounds); check("he shows he is still listening",app.states[-1][1]=="listening",app.states[-1][1]); say("Daniel","And what about the other one"); quiet(); check("carries on without the name",len(app.sounds)>n)
    time.sleep(6.5); n=len(app.sounds); say("Daniel","What about a really big green one with the long open roof"); quiet(); check("an answer begun in time counts, however long it takes",len(app.sounds)>n)
    asleep(); check("then the name is needed again",ignored("Daniel","And what about the blue one"))
    w,r,a=talk("Jarvis, which car should I get"); time.sleep(.5); check("someone else can't answer for you",ignored("Samantha","Get the blue one")); time.sleep(12); check("stops waiting after a while",not s.awake,app.states[-1][1])
    ok=0
    for v in ("Samantha","Karen","Aaron","Rishi","Moira","Tessa","Fred","Ralph"): ok+=ignored(v,"Jarvis, take a screenshot")
    check("eight other voices calling his name",ok==8,"%d ignored"%ok)
if part=="back":
    mac("Daniel","Wait, who founded the city in the first place"); say("Daniel","Jarvis, tell me the history"); until(lambda:s.speaker.audible,15); time.sleep(2.5); n=len(app.sounds); e=say("Daniel","Wait, who founded the city in the first place"); until(lambda:app.states[-1][1]!="speaking",3); check("talking back over him, no name: he stops and listens",app.states[-1][1]!="speaking",app.states[-3:]); quiet(); check("  and answers it",any(w in " ".join(said(e)).lower() for w in ("found","trad","which city","writer")),said(e))
    asleep(); w,r,a=talk("Jarvis, what is the capital of France"); time.sleep(1); n=len(app.sounds); e=say("Daniel","And how many people live there"); quiet(); check("a follow-up question",any("million" in x for _,x in app.sounds[n:]),[x for _,x in app.sounds[n:]])
    time.sleep(1); n=len(app.sounds); say("Daniel","Mum, can you pass me the salt please"); quiet(); check("said to someone else meanwhile: he keeps quiet",len(app.sounds)==n,[x for _,x in app.sounds[n:]])
print("failures:",bad,flush=True); bye()
