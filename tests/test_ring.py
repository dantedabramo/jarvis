"""Jarvis rings when he needs an answer: python tests/test_ring.py"""
t_=open(__import__("pathlib").Path(__file__).parent/"test_phone.py").read(); exec(t_[t_.index("exec("):t_.index("keep=dict(")])
import mac as themac; s.line.configure("pw1"); away=[0]; themac.away_for=lambda:away[0]
def job(f,title="Sort out the holiday photos"):
    t=tasks.Task(title,lambda t:None); t.background=True; out=[]
    def run():
        with tasks.working_for(t):
            try: out.append(f())
            except link.ToolError as e: out.append("no answer" if "didn't answer" in str(e) else str(e))
        t.finish(tasks.State.COMPLETED)
    threading.Thread(target=run,daemon=True).start(); return t,out
def picked(): now_[0]=None; n=len(rang); until(lambda:now_[0],25); return len(rang)>n
def phone_answer(words,wait=4.5): picked(); b=time.monotonic(); time.sleep(wait); c=now_[0]; tell(words); ok=c.ended.wait(15); return hear(b),ok
t,o=job(lambda:tools.ask_user("Should the photos be sorted by year, or by place?")); h,ok=phone_answer("By year please.",8); t.done.wait(10); check("a job rings with its question","year" in h.lower() and "holiday" in h.lower(),h); check("  takes the answer back, and hangs up",ok and "by year" in o[0].lower(),o)
for w,want in (("Yes, go ahead.",True),("No, leave it.",False)): t,o=job(lambda:s.confirm("Shall I move 30 photos to the Trash?")); h,ok=phone_answer(w,6); t.done.wait(10); check("a job asks before deleting; "+w,o==[want],o)
t,o=job(lambda:s.confirm("Shall I move 30 photos to the Trash?")); picked(); time.sleep(1); tell("Hello?"); time.sleep(4.5); tell("Yes."); t.done.wait(20); check("copes with 'Hello?' first",o==[True],o)
M.phone["ring"]=False; n=len(rang); t,o=job(lambda:s.confirm("Shall I?")); t.done.wait(5); check("switched off: never rings",o==["no answer"] and len(rang)==n); M.phone["ring"]=True
me.on_incoming=me.decline; t,o=job(lambda:s.confirm("Shall I?")); t.done.wait(10); check("declined: reported as no answer",o==["no answer"],o); me.on_incoming=ring
away[0]=600; world["quit_app"]=lambda a:"Mail has quit" if s.confirm("Shall I quit Mail?") else "left open"; res=[]; threading.Thread(target=lambda:res.append(phone_answer("Yes please.",3.5)),daemon=True).start(); say("Daniel","Jarvis, quit Safari"); until(lambda:res,40); check("nobody at the Mac: rings instead",bool(res) and "quit mail" in res[0][0].lower(),res); until(lambda:not s.tasks.active,10)
away[0]=5; n=len(rang); say("Daniel","Jarvis, quit Safari"); until(lambda:s.collector,10); time.sleep(3); say("Daniel","Yes, go ahead"); quiet(); check("at the Mac: asks there, no call",len(rang)==n); you.engine.stop(); bye()
