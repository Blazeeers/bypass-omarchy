"""Local-only VLESS test origin. No forwarding, DNS, or external sockets."""
import socketserver
import sys
import uuid

port, tag, user = sys.argv[1:]


class Origin(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        read = self.rfile.read
        if read(17) != b'\0' + uuid.UUID(user).bytes:
            return
        read(int.from_bytes(read(1), "big"))
        if read(1) != b'\x01':  # TCP
            return
        dest = int.from_bytes(read(2), "big")
        family = read(1)
        if family == b'\1':
            read(4)
        elif family == b'\2':
            read(int.from_bytes(read(1), "big"))
        elif family == b'\3':
            read(16)
        else:
            return
        req = self.rfile.readline(4096)
        if dest not in (19200, 19203) or not req.startswith((b"HEAD /probe ", b"GET /probe ")):
            return
        while self.rfile.readline(4096) not in (b'\r\n', b''):
            pass
        body = tag.encode() + b'\n'
        reply = b'\0\0HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n' % len(body)
        self.wfile.write(reply if req.startswith(b'HEAD') else reply + body)


with socketserver.ThreadingTCPServer(('127.0.0.1', int(port)), Origin) as server:
    server.serve_forever()
