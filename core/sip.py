"""A small SIP phone: enough to place and answer one voice call at a time.

Calls travel over the internet between two free SIP accounts, one for Jarvis and one
for the user's phone, so there is nothing to pay. Signalling uses TLS; the audio is
encrypted (SRTP) whenever the other end agrees. Standards: RFC 3261, 3550, 4568, 8760.
"""

from __future__ import annotations

import base64
import hashlib
import os
import queue
import re
import secrets
import socket
import ssl
import struct
import threading
import time

import numpy as np

RATE = 8000
FRAME = 160  # 20 ms
AGENT = "Jarvis"


class CallError(Exception):
    """The call couldn't happen; the text says why in plain words."""


# ------------------------------------------------------------------- mu-law audio


def ulaw_encode(x: np.ndarray) -> bytes:
    s = np.clip(x * 32767, -32635, 32635).astype(np.int32)
    sign = np.where(s < 0, 0x80, 0)
    m = np.abs(s) + 132
    exp = np.clip(np.floor(np.log2(m)).astype(np.int32) - 7, 0, 7)
    return (~(sign | (exp << 4) | ((m >> (exp + 3)) & 0x0F)) & 0xFF).astype(np.uint8).tobytes()


_u = ~np.arange(256, dtype=np.int32) & 0xFF
_mag = (((_u & 0x0F) << 3) + 132 << ((_u >> 4) & 7)) - 132
ULAW = (np.where(_u & 0x80, -_mag, _mag) / 32768).astype("float32")
_a = np.arange(256, dtype=np.int32) ^ 0x55
_e, _m = (_a >> 4) & 7, _a & 0x0F
_amag = np.where(_e == 0, (_m << 4) + 8, ((_m << 4) + 0x108) << np.maximum(_e - 1, 0))
ALAW = (np.where(_a & 0x80, _amag, -_amag) / 32768).astype("float32")


def alaw_encode(x: np.ndarray) -> bytes:
    order = np.argsort(ALAW)
    i = np.clip(np.searchsorted(ALAW[order], x), 1, 255)
    near = np.where(np.abs(ALAW[order[i - 1]] - x) < np.abs(ALAW[order[i]] - x), order[i - 1], order[i])
    return near.astype(np.uint8).tobytes()


CODECS = {0: (ulaw_encode, ULAW), 8: (alaw_encode, ALAW)}


# ------------------------------------------------------------------------ messages


class Message:
    def __init__(self, first: str, headers: list[tuple[str, str]], body: str = "") -> None:
        self.first, self.headers, self.body = first, headers, body

    SHORT = {"v": "via", "f": "from", "t": "to", "i": "call-id", "m": "contact", "l": "content-length", "c": "content-type"}

    @classmethod
    def parse(cls, head: str, body: str) -> Message:
        lines = re.sub(r"\r\n[ \t]+", " ", head).split("\r\n")
        pairs = [line.split(":", 1) for line in lines[1:] if ":" in line]
        return cls(lines[0], [(cls.SHORT.get(k.strip().lower(), k.strip().lower()), v.strip()) for k, v in pairs], body)

    def all(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k.lower() == name]

    def get(self, name: str, default: str = "") -> str:
        return next(iter(self.all(name)), default)

    @property
    def status(self) -> int:
        return int(self.first.split()[1]) if self.first.startswith("SIP/") else 0

    @property
    def method(self) -> str:
        return "" if self.status else self.first.split()[0]

    def encode(self) -> bytes:
        body = self.body.encode()
        lines = [self.first, *(f"{k}: {v}" for k, v in self.headers), f"Content-Length: {len(body)}"]
        return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


def uri_of(header: str) -> str:
    m = re.search(r"<([^>]+)>", header)
    return m[1] if m else header.split(";")[0].strip()


def tag_of(header: str) -> str:
    m = re.search(r";\s*tag=([^;\s>]+)", header)
    return m[1] if m else ""


def address_of(header: str) -> str:
    """user@host in lower case, for comparing who is who."""
    return re.sub(r"^sips?:", "", uri_of(header)).split(";")[0].split(":")[0].lower()


def digest(challenge: str, method: str, uri: str, user: str, password: str) -> str:
    c = {k.lower(): a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', challenge)}
    algorithm = c.get("algorithm", "MD5")
    h = lambda s: (hashlib.sha256 if "256" in algorithm else hashlib.md5)(s.encode()).hexdigest()  # noqa: E731
    a1, a2, cnonce = h(f"{user}:{c['realm']}:{password}"), h(f"{method}:{uri}"), secrets.token_hex(8)
    qop = "auth" if "auth" in c.get("qop", "").split(",") else ""
    response = h(f"{a1}:{c['nonce']}:00000001:{cnonce}:auth:{a2}") if qop else h(f"{a1}:{c['nonce']}:{a2}")
    out = f'Digest username="{user}", realm="{c["realm"]}", nonce="{c["nonce"]}", uri="{uri}", response="{response}", algorithm={algorithm}'
    out += f', qop=auth, nc=00000001, cnonce="{cnonce}"' if qop else ""
    return out + (f', opaque="{c["opaque"]}"' if "opaque" in c else "")


# --------------------------------------------------------------------------- audio


class Media:
    """Two-way audio for one call."""

    def __init__(self, local_ip: str, on_audio) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.settimeout(0.2)
        self.ip, self.port = local_ip, self.sock.getsockname()[1]
        self.key = base64.b64encode(os.urandom(30)).decode()
        self.on_audio = on_audio
        self.remote: tuple[str, int] | None = None
        self.codec = 0
        self.encrypted = False
        self.tag = "1"  # which of the offered ciphers is in use
        self.refused = 0  # packets that couldn't be decrypted
        self.lock = threading.Lock()
        self.pending = np.zeros(0, "float32")
        self.stop = threading.Event()
        self.started = False
        self.received = 0
        self.last_packet = 0.0
        self._in = self._out = None

    def offer(self, secure: bool, to: str = "") -> str:
        """Describe this end. Answering someone's offer (to) means using their cipher's
        number and profile, and turning down anything else they offered, like video."""
        theirs = re.findall(r"^m=(\w+) \d+ (\S+) (.+?)\s*$", to, re.M)
        profile = next((p for kind, p, _ in theirs if kind == "audio"), "RTP/SAVP" if secure else "RTP/AVP")
        n = secrets.randbelow(1 << 30)
        lines = ["v=0", f"o=jarvis {n} {n} IN IP4 {self.ip}", "s=Jarvis", f"c=IN IP4 {self.ip}", "t=0 0",
                 f"m=audio {self.port} {profile} 0 8 101",
                 "a=rtpmap:0 PCMU/8000", "a=rtpmap:8 PCMA/8000", "a=rtpmap:101 telephone-event/8000", "a=fmtp:101 0-15", "a=ptime:20", "a=sendrecv"]  # fmt: skip
        if secure:
            lines.append(f"a=crypto:{self.tag if to else 1} AES_CM_128_HMAC_SHA1_80 inline:{self.key}")
        if theirs:
            head = lines.index(next(x for x in lines if x.startswith("m=audio")))
            audio, lines, used = lines[head:], lines[:head], False
            for kind, p, formats in theirs:  # one answer for each, in their order
                lines += audio if kind == "audio" and not used else [f"m={kind} 0 {p} {formats}"]
                used = used or kind == "audio"
        return "\r\n".join(lines) + "\r\n"

    def connect(self, sdp: str) -> None:
        """Take the other side's description and start sending."""
        m = re.search(r"^m=audio (\d+) (\S+) ([\d ]+)", sdp, re.M)
        part = re.split(r"^m=(?!audio)", sdp[m.start() :], maxsplit=1, flags=re.M)[0] if m else ""
        c = re.search(r"^c=IN IP4 (\S+)", part, re.M) or re.search(r"^c=IN IP4 (\S+)", sdp, re.M)
        if not m or not c or m[1] == "0":
            raise CallError("the phone didn't accept a voice call")
        codec = next((int(x) for x in m[3].split() if int(x) in CODECS), None)
        if codec is None:
            raise CallError("the phone and I have no audio format in common")
        self.codec = codec
        keys = re.search(r"a=crypto:(\d+) AES_CM_128_HMAC_SHA1_80 inline:([A-Za-z0-9+/=]+)", part)
        if "SAVP" in m[2]:
            if not keys:
                raise CallError("the phone asked for encryption I don't support")
            from pylibsrtp import Policy, Session

            pad = lambda k: base64.b64decode(k + "=" * (-len(k) % 4))  # noqa: E731
            self._out = Session(Policy(key=pad(self.key), ssrc_type=Policy.SSRC_ANY_OUTBOUND))
            self._in = Session(Policy(key=pad(keys[2]), ssrc_type=Policy.SSRC_ANY_INBOUND))
            self.encrypted, self.tag = True, keys[1]
        self.remote = (c[1], int(m[1]))
        if not self.started:
            self.started = True
            self.last_packet = time.monotonic()
            threading.Thread(target=self._send, daemon=True).start()
            threading.Thread(target=self._receive, daemon=True).start()

    def play(self, audio: np.ndarray) -> None:
        """Queue sound (8 kHz, -1..1)."""
        with self.lock:
            self.pending = np.concatenate([self.pending, audio.astype("float32")])

    def hush(self) -> None:
        with self.lock:
            self.pending = self.pending[:0]

    @property
    def playing(self) -> float:
        """Seconds still to be heard."""
        return len(self.pending) / RATE

    def _send(self) -> None:
        seq, stamp, ssrc = secrets.randbelow(1 << 15), secrets.randbelow(1 << 31), secrets.randbelow(1 << 32)
        due, first = time.monotonic(), True
        while not self.stop.is_set():
            with self.lock:
                part, self.pending = self.pending[:FRAME], self.pending[FRAME:]
            if len(part) < FRAME:
                part = np.pad(part, (0, FRAME - len(part)))
            packet = struct.pack("!BBHII", 0x80, self.codec | (0x80 if first else 0), seq, stamp, ssrc) + CODECS[self.codec][0](part)
            try:
                self.sock.sendto(self._out.protect(packet) if self._out else packet, self.remote)
            except OSError:
                pass  # a network change; the far end notices silence, not an error
            seq, stamp, first = (seq + 1) & 0xFFFF, (stamp + FRAME) & 0xFFFFFFFF, False
            due += 0.02
            wait = due - time.monotonic()
            if wait < -0.5:
                due = time.monotonic()  # the Mac stalled: don't send a burst
            elif wait > 0:
                time.sleep(wait)

    def _receive(self) -> None:
        held: dict[int, np.ndarray] = {}
        expect = None
        while not self.stop.is_set():
            try:
                data, _ = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                data = self._in.unprotect(data) if self._in else data
            except Exception:
                self.refused += 1
                continue  # not ours, or damaged
            if len(data) < 12 or data[0] >> 6 != 2:
                continue
            kind, seq = data[1] & 0x7F, struct.unpack("!H", data[2:4])[0]
            self.last_packet = time.monotonic()
            if kind not in CODECS:
                continue
            start = 12 + 4 * (data[0] & 0x0F)
            if data[0] & 0x10:
                start += 4 + 4 * struct.unpack("!H", data[start + 2 : start + 4])[0]
            self.received += 1
            held[seq] = CODECS[kind][1][np.frombuffer(data[start:], np.uint8)]
            expect = seq if expect is None or (seq - expect) & 0xFFFF > 3000 else expect
            # Put late packets back in order, waiting for at most three.
            while held:
                if expect in held:
                    self.on_audio(held.pop(expect))
                elif len(held) > 3:
                    self.on_audio(np.zeros(FRAME, "float32"))
                else:
                    break
                expect = (expect + 1) & 0xFFFF
            if len(held) > 50:
                held.clear()
                expect = None

    def close(self) -> None:
        self.stop.set()
        self.sock.close()


# --------------------------------------------------------------------------- phone


class Call:
    def __init__(self, peer: str, media: Media) -> None:
        self.peer, self.media = peer, media
        self.id = secrets.token_hex(12)
        self.local_tag, self.remote_tag = secrets.token_hex(6), ""
        self.local, self.remote, self.target = "", "", ""
        self.routes: list[str] = []
        self.cseq = 1
        self.invite: Message | None = None  # as received, for incoming calls
        self.secure = True
        self.state = "new"  # new, ringing, up, over
        self.why = ""
        self.ended = threading.Event()


class Phone:
    """One SIP account and its connection."""

    def __init__(self, address: str, password: str, server: str = "", port: int = 5061, tls: bool = True) -> None:
        self.address = re.sub(r"^sips?:", "", address.strip().lower())
        if "@" not in self.address:
            self.address += "@sip.linphone.org"
        self.user, self.domain = self.address.split("@")
        self.password = password
        self.server, self.port, self.tls = server or self.domain, port, tls
        self.sock = None
        self.lock = threading.RLock()
        self.replies: dict[str, queue.Queue[Message]] = {}
        self.call_now: Call | None = None
        self.on_incoming = None  # function(Call) -> None, when calls may come in
        self.registered = False
        self.alive = threading.Event()
        self.on_audio = lambda audio: None

    # -- connection

    def connect(self) -> None:
        with self.lock:
            if self.sock:
                return
            try:
                s = socket.create_connection((self.server, self.port), timeout=8)
                if self.tls:
                    try:
                        import certifi

                        context = ssl.create_default_context(cafile=certifi.where())
                    except ImportError:
                        context = ssl.create_default_context()
                    s = context.wrap_socket(s, server_hostname=self.server)
            except OSError as exc:
                raise CallError(f"I can't reach the calling service ({type(exc).__name__})")
            s.settimeout(None)
            self.sock, self.ip = s, s.getsockname()[0]
            self.local_port = s.getsockname()[1]
            self.alive.set()
            threading.Thread(target=self._read, args=(s,), daemon=True).start()
            threading.Thread(target=self._keep_alive, args=(s,), daemon=True).start()

    def close(self) -> None:
        with self.lock:
            s, self.sock = self.sock, None
            self.registered = False
            self.alive.clear()
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def _keep_alive(self, s) -> None:
        while self.sock is s:
            time.sleep(25)
            try:
                with self.lock:
                    if self.sock is s:
                        s.sendall(b"\r\n\r\n")
            except OSError:
                return self._lost(s)

    def _lost(self, s) -> None:
        if self.sock is s:
            self.close()
            for q in list(self.replies.values()):
                q.put(Message("SIP/2.0 503 Connection lost", []))
            if self.call_now:
                self._over(self.call_now, "the connection dropped")

    def _read(self, s) -> None:
        data = b""
        while self.sock is s:
            try:
                more = s.recv(65536)
            except OSError:
                more = b""
            if not more:
                return self._lost(s)
            data += more
            while True:
                data = data.lstrip(b"\r\n")
                end = data.find(b"\r\n\r\n")
                if end < 0:
                    break
                head = data[:end].decode(errors="replace")
                m = re.search(r"^(?:content-length|l)\s*:\s*(\d+)", head, re.I | re.M)
                size = int(m[1]) if m else 0
                if len(data) < end + 4 + size:
                    break
                body = data[end + 4 : end + 4 + size].decode(errors="replace")
                data = data[end + 4 + size :]
                try:
                    self._handle(Message.parse(head, body))
                except Exception as exc:
                    print(f"phone: {type(exc).__name__}: {exc}", flush=True)

    def _send(self, m: Message) -> None:
        with self.lock:
            s = self.sock
            if not s:
                raise CallError("the calling service isn't connected")
            try:
                return s.sendall(m.encode())
            except OSError:
                pass
        self._lost(s)  # so that the call ends and the next one connects afresh
        raise CallError("the connection to the calling service dropped")

    # -- requests

    def _contact(self) -> str:
        return f"<sip:{self.user}@{self.ip}:{self.local_port};transport={'tls' if self.tls else 'tcp'}>"

    def _request(self, method: str, uri: str, to: str, from_: str, call_id: str, cseq: int, extra=(), body="", routes=(), branch="") -> Message:
        branch = branch or "z9hG4bK" + secrets.token_hex(10)
        headers = [("Via", f"SIP/2.0/{'TLS' if self.tls else 'TCP'} {self.ip}:{self.local_port};branch={branch};rport;alias"),
                   ("Max-Forwards", "70"), ("From", from_), ("To", to), ("Call-ID", call_id), ("CSeq", f"{cseq} {method}"),
                   ("Contact", self._contact()), ("User-Agent", AGENT), *(("Route", r) for r in routes), *extra]  # fmt: skip
        if body:
            headers.append(("Content-Type", "application/sdp"))
        return Message(f"{method} {uri} SIP/2.0", headers, body)

    def _ask(self, build, final_timeout: float, on_progress=None, stop=None) -> tuple[Message, Message]:
        """Send a request, answering a password challenge. build(cseq, extra) makes it.
        Returns the request that got through and its final response."""
        extra, tries = [], 0
        while True:
            request = build(extra)
            branch = re.search(r"branch=([^;]+)", request.get("Via") or request.get("via") or dict(request.headers)["Via"])[1]
            q = self.replies[branch] = queue.Queue()
            self._send(request)
            end = time.monotonic() + final_timeout
            try:
                while True:
                    try:
                        r = q.get(timeout=0.1)
                    except queue.Empty:
                        if stop and stop():
                            return request, Message("SIP/2.0 487 Stopped", [])
                        if time.monotonic() > end:
                            return request, Message("SIP/2.0 408 No answer", [])
                        continue
                    if r.status < 200:
                        if on_progress:
                            on_progress(r)
                        continue
                    break
            finally:
                self.replies.pop(branch, None)
            if r.status not in (401, 407) or tries:
                return request, r
            tries += 1
            kind = "www-authenticate" if r.status == 401 else "proxy-authenticate"
            offers = sorted(r.all(kind), key=lambda c: "256" not in c)
            if not offers:
                return request, r
            if request.method == "INVITE":
                self._ack(request, r)
            answer = digest(offers[0], request.method, request.first.split()[1], self.user, self.password)
            extra = [("Authorization" if r.status == 401 else "Proxy-Authorization", answer)]

    def _ack(self, invite: Message, r: Message) -> None:
        """Acknowledge a refusal; part of the same transaction."""
        h = dict(invite.headers)
        number = h["CSeq"].split()[0]
        self._send(Message(f"ACK {invite.first.split()[1]} SIP/2.0", [
            ("Via", h["Via"]), ("Max-Forwards", "70"), ("From", h["From"]), ("To", r.get("to")), ("Call-ID", h["Call-ID"]), ("CSeq", f"{number} ACK"),
            *((k, v) for k, v in invite.headers if k == "Route")]))  # fmt: skip

    def register(self, seconds: int = 600) -> None:
        """Sign in, so the account is known to work and calls can come in."""
        self.connect()
        me, call_id, tag, n = f"<sip:{self.address}>", secrets.token_hex(12), secrets.token_hex(6), iter(range(1, 9))
        _, r = self._ask(lambda extra: self._request(
            "REGISTER", f"sip:{self.domain}", me, f"{me};tag={tag}", call_id, next(n), [("Expires", str(seconds)), *extra]), 10)  # fmt: skip
        if r.status in (401, 403, 407, 404):
            raise CallError(f"the calling account {self.user} or its password wasn't accepted")
        if r.status != 200:
            raise CallError(f"the calling service refused to sign in ({r.status})")
        self.registered = seconds > 0

    # -- calls

    def dial(self, to: str, ring_seconds: float = 40, stop=None, secure: bool = True) -> Call:
        """Ring someone and return once they pick up."""
        self.connect()
        peer = re.sub(r"^sips?:", "", to.strip().lower())
        peer += "" if "@" in peer else f"@{self.domain}"
        call = self.call_now = Call(peer, Media(self.ip, lambda a: self.on_audio(a)))
        call.secure, call.state = secure, "ringing"
        call.local, call.remote, call.target = f'"Jarvis" <sip:{self.address}>;tag={call.local_tag}', f"<sip:{peer}>", f"sip:{peer}"
        sdp, rang = call.media.offer(secure), []

        def build(extra):
            call.cseq += 1
            return self._request("INVITE", call.target, call.remote, call.local, call.id, call.cseq,
                                 [("Allow", "INVITE, ACK, CANCEL, BYE, OPTIONS, UPDATE, INFO"), *extra], sdp)  # fmt: skip

        try:
            invite, r = self._ask(build, ring_seconds, lambda p: rang.append(p.status), stop)
        except CallError as exc:
            self._over(call, str(exc))
            raise
        if r.status == 200:
            call.remote, call.remote_tag = r.get("to"), tag_of(r.get("to"))
            call.target = uri_of(r.get("contact")) or call.target
            call.routes = list(reversed(r.all("record-route")))
            call.accepted = r
            self._confirm(call)
            try:
                call.media.connect(r.body)
            except CallError as exc:
                self.hang_up(call)
                call.why = str(exc)
                raise
            call.state = "up"
            return call
        if r.status in (408, 487) and not r.headers:  # our own time limit: withdraw it
            h = dict(invite.headers)
            try:
                self._send(Message(f"CANCEL {invite.first.split()[1]} SIP/2.0", [
                    ("Via", h["Via"]), ("Max-Forwards", "70"), ("From", h["From"]), ("To", h["To"]), ("Call-ID", h["Call-ID"]),
                    ("CSeq", f"{h['CSeq'].split()[0]} CANCEL")]))  # fmt: skip
            except CallError:
                pass
        else:
            self._ack(invite, r)
        self._over(call, "")
        if r.status in (415, 488) and secure:
            return self.dial(to, ring_seconds, stop, secure=False)
        raise CallError({
            404: f"there's no calling account named {peer}", 480: "the phone isn't reachable right now", 486: "the line was busy", 600: "the line was busy",
            603: "the call was declined", 408: "nobody picked up", 487: "the call was stopped", 401: "the calling password wasn't accepted",
            403: "the calling service refused the call", 407: "the calling password wasn't accepted", 503: "the connection dropped"}.get(
            r.status, f"the call didn't go through ({r.status})"))  # fmt: skip

    def _confirm(self, call: Call) -> None:
        self._send(self._request("ACK", call.target, call.remote, call.local, call.id, call.cseq, routes=call.routes))

    def answer(self, call: Call) -> None:
        m = call.invite
        call.media.connect(m.body)
        call.state = "up"
        self._reply(m, 200, "OK", call, call.media.offer(call.media.encrypted, m.body))

    def decline(self, call: Call) -> None:
        self._reply(call.invite, 603, "Decline", call)
        self._over(call, "declined")

    def hang_up(self, call: Call) -> None:
        if call.state != "over" and call.remote_tag:
            call.cseq += 1
            try:
                self._send(self._request("BYE", call.target, call.remote, call.local, call.id, call.cseq, routes=call.routes))
            except CallError:
                pass
        self._over(call, "I hung up")

    def _over(self, call: Call, why: str) -> None:
        if call.state != "over":
            call.state, call.why = "over", why
            call.media.close()
            call.ended.set()
        if self.call_now is call:
            self.call_now = None

    def _reply(self, m: Message, status: int, reason: str, call: Call | None = None, body: str = "") -> None:
        to = m.get("to")
        if call and not tag_of(to):
            to += f";tag={call.local_tag}"
        headers = [*(("Via", v) for v in m.all("via")), *(("Record-Route", v) for v in m.all("record-route")),
                   ("From", m.get("from")), ("To", to), ("Call-ID", m.get("call-id")), ("CSeq", m.get("cseq")), ("Contact", self._contact()), ("User-Agent", AGENT)]  # fmt: skip
        if body:
            headers.append(("Content-Type", "application/sdp"))
        self._send(Message(f"SIP/2.0 {status} {reason}", headers, body))

    def _handle(self, m: Message) -> None:
        if m.status:
            branch = re.search(r"branch=([^;]+)", m.get("via"))
            q = self.replies.get(branch[1]) if branch and "CANCEL" not in m.get("cseq") else None
            if q:
                q.put(m)
            elif m.status == 200 and "INVITE" in m.get("cseq") and self.call_now and m.get("call-id") == self.call_now.id:
                if tag_of(m.get("to")) == self.call_now.remote_tag:
                    self._confirm(self.call_now)  # our first acknowledgement was lost
            return
        call = self.call_now if self.call_now and self.call_now.id == m.get("call-id") else None
        if m.method == "INVITE" and call and call.state == "up":  # changes mid-call, such as a new network
            if m.body:
                call.media.connect(m.body)
            self._reply(m, 200, "OK", call, call.media.offer(call.media.encrypted, m.body))
        elif m.method == "INVITE":
            if self.call_now or not self.on_incoming:
                return self._reply(m, 486, "Busy Here")
            call = self.call_now = Call(address_of(m.get("from")), Media(self.ip, lambda a: self.on_audio(a)))
            call.id, call.invite, call.state = m.get("call-id"), m, "ringing"
            call.remote, call.remote_tag = m.get("from"), tag_of(m.get("from"))
            call.local = f"{m.get('to')};tag={call.local_tag}"
            call.target, call.routes = uri_of(m.get("contact")), m.all("record-route")
            self._reply(m, 180, "Ringing", call)
            threading.Thread(target=self.on_incoming, args=(call,), daemon=True).start()
        elif m.method in ("BYE", "CANCEL"):
            self._reply(m, 200, "OK")
            if call:
                if m.method == "CANCEL":
                    self._reply(call.invite, 487, "Request Terminated", call)
                self._over(call, "they hung up")
        elif m.method == "UPDATE" and call and m.body:
            call.media.connect(m.body)
            self._reply(m, 200, "OK", call, call.media.offer(call.media.encrypted, m.body))
        elif m.method != "ACK":
            self._reply(m, 200 if m.method in ("OPTIONS", "INFO", "UPDATE", "NOTIFY", "MESSAGE") else 501, "OK" if m.method != "REFER" else "Not Implemented")
