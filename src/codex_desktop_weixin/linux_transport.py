"""Bounded WebSocket client for the existing user's Codex Unix socket.

No daemon spawning, socket cleanup, TCP listener or history editing.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import struct
import time

MAX_FRAME = 8 * 1024 * 1024


class UnixWebSocket:
    def __init__(self, path: Path, timeout: float = 12):
        path = path.expanduser()
        # The default Codex socket is a user-owned symlink into /tmp.
        if path.lstat().st_uid != os.getuid():
            raise PermissionError('socket link owner mismatch')
        resolved = path.resolve(strict=True)
        info = resolved.stat()
        if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
            raise PermissionError('socket owner/type mismatch')
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(str(resolved))
        pid, uid, gid = struct.unpack('3i', self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            self.close()
            raise PermissionError('socket peer owner mismatch')
        self.identity = f'{pid}:{uid}:{resolved}'
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        response = bytearray()
        while not response.endswith(b'\r\n\r\n'):
            response.extend(self.exact(1))
            if len(response) > 16384:
                raise ValueError('oversized handshake')
        lines = response.decode('ascii').split('\r\n')
        headers = {key.strip().lower(): value.strip() for line in lines[1:] if ':' in line for key,value in [line.split(':',1)]}
        expected = base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        if ' 101 ' not in lines[0] or headers.get('sec-websocket-accept') != expected:
            self.close()
            raise ValueError('invalid websocket handshake')

    def close(self):
        self.sock.close()

    def exact(self, count):
        data = bytearray()
        while len(data) < count:
            chunk = self.sock.recv(count-len(data))
            if not chunk:
                raise ConnectionError('connection closed')
            data.extend(chunk)
        return bytes(data)

    def frame(self, data, opcode=1):
        if len(data) > MAX_FRAME:
            raise ValueError('oversized frame')
        mask = os.urandom(4)
        size = len(data)
        header = bytes([0x80|opcode, 0x80|size]) if size < 126 else bytes([0x80|opcode, 0x80|126])+struct.pack('!H',size) if size < 65536 else bytes([0x80|opcode,0x80|127])+struct.pack('!Q',size)
        self.sock.sendall(header+mask+bytes(x^mask[i%4] for i,x in enumerate(data)))

    def write(self, value):
        self.frame(json.dumps(value, ensure_ascii=False).encode())

    def read(self):
        content = bytearray()
        started = False
        while True:
            first, second = self.exact(2)
            opcode = first & 15
            size = second & 127
            if first & 0x70 or second & 0x80:
                raise ValueError('unsupported frame flags')
            if size == 126:
                size = struct.unpack('!H',self.exact(2))[0]
            elif size == 127:
                size = struct.unpack('!Q',self.exact(8))[0]
            if size > MAX_FRAME or len(content)+size > MAX_FRAME:
                raise ValueError('oversized frame')
            data = self.exact(size)
            if opcode == 8:
                raise ConnectionError('websocket closed')
            if opcode == 9:
                self.frame(data, 10)
                continue
            if opcode == 10:
                continue
            if opcode == 1 and not started:
                started = True
            elif opcode != 0 or not started:
                raise ValueError('unexpected frame')
            content.extend(data)
            if first & 0x80:
                value = json.loads(content)
                if not isinstance(value, dict):
                    raise ValueError('invalid RPC message')
                return value


class AppServer:
    def __init__(self, path=None):
        self.path = Path(path or Path.home()/'.codex/app-server-control/app-server-control.sock')

    def __enter__(self):
        self.ws = UnixWebSocket(self.path)
        self.counter = 0
        self.call('initialize', {'clientInfo': {'name': 'codex_qq_linux', 'version': '0.1.0'}})
        self.ws.write({'method':'initialized', 'params':{}})
        return self

    def __exit__(self, *args):
        self.ws.close()

    def call(self, method, params):
        self.counter += 1
        request_id = self.counter
        self.ws.write({'id':request_id, 'method':method, 'params':params})
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            self.ws.sock.settimeout(max(.1,deadline-time.monotonic()))
            value = self.ws.read()
            if value.get('id') == request_id and 'method' not in value:
                if 'error' in value:
                    raise RuntimeError('app-server rejected request')
                return value['result']
            if 'id' in value and 'method' in value:
                # Approvals remain in Desktop; never grant unattended approval.
                self.ws.write({'id':value['id'], 'error':{'code':-32601,'message':'Answer in Codex Desktop'}})
        raise TimeoutError('app-server deadline exceeded')
