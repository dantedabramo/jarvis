"""Gives Claude Jarvis's tools, and only those. Started by the claude program; it
relays each call to the running Jarvis over a private socket."""

import json
import socket
import sys

if sys.argv[1].isdigit():  # Windows: a port on this computer
    sock = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
else:
    sock = socket.socket(socket.AF_UNIX)
    sock.connect(sys.argv[1])
link = sock.makefile("rw")


def ask(**message):
    link.write(json.dumps(message) + "\n")
    link.flush()
    return json.loads(link.readline() or "null")


ask(op="hello", key=sys.argv[2])
for line in sys.stdin:
    m = json.loads(line)
    method, result = m.get("method"), {}
    if "id" not in m:
        continue
    if method == "initialize":
        result = {
            "protocolVersion": m["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "jarvis", "version": "1"},
        }
    elif method == "tools/list":
        result = {"tools": ask(op="list")}
    elif method == "tools/call":
        p = m["params"]
        result = ask(op="call", name=p["name"], args=p.get("arguments") or {})
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)
