import json
import msvcrt
import os
import socket
import struct
import sys
import threading

msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
output = sys.stdout.buffer
sys.stdout = sys.stderr


from queue import SimpleQueue

messages = SimpleQueue()


def show_window():
    try:
        import floating
        floating.run(messages)
    except Exception:
        payload = b'{"overlayError":true}'
        output.write(struct.pack("<I", len(payload)) + payload)
        output.flush()


def watch_chrome():
    window = None
    stream = sys.stdin.buffer
    try:
        while True:
            header = stream.read(4)
            if len(header) != 4:
                break
            size, = struct.unpack("<I", header)
            if size > 1024 * 1024:
                break
            message = json.loads(stream.read(size))
            if "settings" in message:
                messages.put(message["settings"])
                continue
            rows = message if "summaries" in message else message["rows"][-4:]
            visible = message.get("summaries") is not None if "summaries" in message else bool(rows)
            if visible and (not window or not window.is_alive()):
                window = threading.Thread(target=show_window, daemon=True)
                window.start()
            messages.put(rows)
    finally:
        os._exit(0)

threading.Thread(target=watch_chrome, daemon=True).start()
import listen

listen.origin = sys.argv[1].rstrip("/")
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    payload = json.dumps({"port": sock.getsockname()[1]}).encode()
    output.write(struct.pack("<I", len(payload)) + payload)
    output.flush()
    listen.uvicorn.Server(listen.uvicorn.Config(listen.app)).run(sockets=[sock])



