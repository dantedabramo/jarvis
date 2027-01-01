"""Places real calls through a pretend service: python tests/test_sip.py"""
import sys,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); sys.path.insert(0,str(Path(__file__).parent.parent/"core"))
import numpy as np
from fake_sip import Server
from sip import ALAW,CallError,Phone,ULAW,alaw_encode,ulaw_encode
bad=0
def check(n,ok,x=""):
    global bad; bad+=not ok; print("PASS" if ok else "FAIL",n,x,flush=True)
t=np.sin(np.arange(8000)*2*np.pi*440/8000)*.5
for n,e,T in (("mu-law",ulaw_encode,ULAW),("A-law",alaw_encode,ALAW)): d=T[np.frombuffer(e(t),np.uint8)]; snr=10*np.log10((t**2).mean()/((t-d)**2).mean()); check(n+" audio",snr>30,"%.0f dB"%snr)
srv=Server({"jarvis":"pw1","me":"pw2"}); mk=lambda u,p:Phone(u+"@127.0.0.1",p,"127.0.0.1",srv.port,tls=False)
try: mk("jarvis","wrong").register(); check("wrong password refused",False)
except CallError as x: check("wrong password refused","password" in str(x),x)
j,p=mk("jarvis","pw1"),mk("me","pw2"); j.register(); p.register()
heard=[]; got=[]; p.on_audio=heard.append; j.on_audio=got.append
def pick(c): time.sleep(.5); p.answer(c); p.cur=c
p.on_incoming=pick; c=j.dial("me"); check("picked up, encrypted",c.state=="up" and c.media.encrypted)
c.media.play(t); time.sleep(.3); p.cur.media.play(t*.5); time.sleep(1.6)
def tone(x): x=np.concatenate(x) if x else np.zeros(800); s=np.abs(np.fft.rfft(x)); return np.argmax(s)*8000/len(x),np.abs(x).max()
f,a=tone(heard); check("phone hears Jarvis",abs(f-440)<5 and .45<a<.55,"%.0f Hz, level %.2f"%(f,a)); f,a=tone(got); check("Jarvis hears the phone",abs(f-440)<5 and .2<a<.3,"%.0f Hz, level %.2f"%(f,a))
p.hang_up(p.cur); check("notices they hung up",c.ended.wait(2) and c.why=="they hung up",c.why)
p.on_incoming=pick; c=j.dial("me"); time.sleep(.2); j.hang_up(c); check("Jarvis can hang up",p.cur.ended.wait(2))
p.on_incoming=p.decline
try: j.dial("me"); check("declined",False)
except CallError as x: check("declined","declined" in str(x),x)
p.on_incoming=lambda c:None; b=time.time()
try: j.dial("me",ring_seconds=1.5); check("no answer",False)
except CallError as x: check("no answer, stops ringing","nobody" in str(x) and p.call_now is None or (time.sleep(.4) or p.call_now is None),"%s after %.1fs"%(x,time.time()-b))
try: j.dial("stranger"); check("unknown number",False)
except CallError as x: check("unknown number","no calling account" in str(x),x)
p.on_incoming=pick; c=j.dial("me"); check("works again afterwards",c.state=="up"); ev=[]
j.hang_up(c); time.sleep(.3); c=j.dial("me"); srv.conns["jarvis"].shutdown(2); check("lost connection ends the call",c.ended.wait(3),c.why)
j.on_incoming=lambda c:(j.answer(c),ev.append(c)); j.register(); c=p.dial("jarvis"); time.sleep(.3); check("you can call Jarvis",c.state=="up" and ev and ev[0].peer=="me@127.0.0.1",ev and ev[0].peer); p.hang_up(c)
# A real phone app lists other ciphers first, and sends with the key whose number was accepted.
import base64,os,re,socket,struct
from pylibsrtp import Policy,Session
from sip import Media
u=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); u.bind(("127.0.0.1",0)); k=[base64.b64encode(os.urandom(30)).decode() for _ in range(2)]
offer=f"v=0\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\nm=audio {u.getsockname()[1]} RTP/SAVP 96 0 8 101\r\na=crypto:1 AEAD_AES_128_GCM inline:{k[0]}\r\na=crypto:2 AES_CM_128_HMAC_SHA1_80 inline:{k[1]}\r\nm=video 9 RTP/SAVP 97\r\n"
m=Media("127.0.0.1",lambda a:None); m.connect(offer); a=m.offer(True,offer); tag=int(re.search(r"a=crypto:(\d+)",a)[1]); out=Session(Policy(key=base64.b64decode(k[tag-1]),ssrc_type=Policy.SSRC_ANY_OUTBOUND))
for i in range(50): u.sendto(out.protect(struct.pack("!BBHII",0x80,0,i,i*160,7)+b"\x55"*160),("127.0.0.1",m.port)); time.sleep(.002)
time.sleep(.3); check("hears a caller whose app lists other ciphers first",m.received==50,f"{m.received} of 50, {m.refused} unreadable"); check("turns down video",re.search(r"^m=video 0 ",a,re.M) is not None); m.close()
print("failures:",bad); sys.exit(bool(bad))
