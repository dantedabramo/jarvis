"""A pretend SIP service with a media relay, for testing calls without an account."""
import hashlib,re,secrets,socket,sys,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent.parent/"core"))
from sip import Message,address_of
class Server:
    """Routes between two signed-in users; checks passwords; adds Record-Route like a real proxy."""
    def __init__(s,users):
        s.users=users; s.conns={}; s.nonce=secrets.token_hex(8); s.l=socket.create_server(("127.0.0.1",0)); s.port=s.l.getsockname()[1]; s.log=[]; s.by={}
        threading.Thread(target=s.accept,daemon=True).start()
    def accept(s):
        while True:
            c,_=s.l.accept(); threading.Thread(target=s.read,args=(c,),daemon=True).start()
    def ok(s,m,user):
        h=m.get("authorization") or m.get("proxy-authorization")
        if not h: return False
        g=dict((k,a or b) for k,a,b in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))',h)); H=lambda x:hashlib.sha256(x.encode()).hexdigest()
        return g["response"]==H(f"{H(user+':test:'+s.users.get(user,'?'))}:{s.nonce}:{g['nc']}:{g['cnonce']}:auth:{H(m.method+':'+g['uri'])}")
    def read(s,c):
        d=b""
        while True:
            try: x=c.recv(65536)
            except OSError: return
            if not x: return
            d+=x
            while True:
                d=d.lstrip(b"\r\n"); e=d.find(b"\r\n\r\n")
                if e<0: break
                head=d[:e].decode(); n=int(re.search(r"(?im)^content-length: (\d+)",head)[1])
                if len(d)<e+4+n: break
                s.route(c,Message.parse(head,d[e+4:e+4+n].decode())); d=d[e+4+n:]
    def send(s,c,m): m.headers=[(k,v) for k,v in m.headers if k!="content-length"]; c.sendall(m.encode())
    def simple(s,c,m,code,why,extra=()): s.send(c,Message(f"SIP/2.0 {code} {why}",[*(("Via",v) for v in m.all("via")),("From",m.get("from")),("To",m.get("to")+(";tag=srv" if "tag=" not in m.get("to") else "")),("Call-ID",m.get("call-id")),("CSeq",m.get("cseq")),*extra]))
    def route(s,c,m):
        s.log.append(m.first); user=address_of(m.get("from")).split("@")[0]
        if m.status:
            m.headers.pop(next(i for i,(k,v) in enumerate(m.headers) if k=="via")); t=s.by.get(m.get("call-id"))
            return t and s.send(t[0] if c is t[1] else t[1],m)
        chal=lambda:[("WWW-Authenticate" if m.method=="REGISTER" else "Proxy-Authenticate",f'Digest realm="test", nonce="{s.nonce}", algorithm={a}, qop="auth"') for a in ("MD5","SHA-256")]
        if m.method=="REGISTER":
            if not s.ok(m,user): return s.simple(c,m,403 if m.get("authorization") else 401,"Unauthorized",[] if m.get("authorization") else chal())
            s.conns[user]=c; return s.simple(c,m,200,"OK")
        t=s.by.get(m.get("call-id"))
        if t: peer=t[0] if c is t[1] else t[1]
        else:
            if m.method!="INVITE": return
            if not s.ok(m,user): return s.simple(c,m,407,"Auth",chal())
            peer=s.conns.get(address_of(m.get("to")).split("@")[0])
            if not peer: return s.simple(c,m,404,"Not Found")
            s.by[m.get("call-id")]=(c,peer); s.simple(c,m,100,"Trying")
        m.headers=[("Via","SIP/2.0/TCP 127.0.0.1;branch=z9hG4bKsrv"+secrets.token_hex(4))]+[(k,v) for k,v in m.headers if k not in("proxy-authorization","route")]+([("Record-Route","<sip:127.0.0.1;lr>")] if m.method=="INVITE" else [])
        s.send(peer,m)
