"""One-shot client for the Blender MCP addon on port 9876."""
import json
import socket
import sys
from pathlib import Path


def call(command_type, params=None, timeout=180.0):
    payload = json.dumps({"type": command_type, "params": params or {}}).encode("utf-8")
    sock = socket.create_connection(("127.0.0.1", 9876), timeout=15)
    sock.settimeout(timeout)
    try:
        sock.sendall(payload)
        chunks = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                if not chunks:
                    raise TimeoutError("no data")
                break
            if not chunk:
                break
            chunks.append(chunk)
            try:
                return json.loads(b"".join(chunks).decode("utf-8"))
            except json.JSONDecodeError:
                continue
        raise RuntimeError("closed")
    finally:
        sock.close()


kind = sys.argv[1]
if kind == "code":
    reply = call("execute_code", {"code": Path(sys.argv[2]).read_text(encoding="utf-8")})
else:
    raise SystemExit(kind)
text = json.dumps(reply, indent=2)
print(text[:16000])
