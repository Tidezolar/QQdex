"""Send proactive QQ text/image messages through the running gateway's /send API.

The gateway exposes the same local Unix-socket endpoint used by the
``cc-connect send`` CLI.  Calling it directly avoids spawning the 16 MB Go
binary for every text/image part of a rich reply, and returns the gateway's
HTTP error body for reliable fallbacks.
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
from pathlib import Path

MAX_IMAGE_BYTES = 10 * 1024 * 1024
_MIME_BY_SUFFIX = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.bmp': 'image/bmp',
}


class DeliveryError(RuntimeError):
    """Raised when the gateway rejects or cannot complete a send request."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=45):
        super().__init__('localhost', timeout=timeout)
        self._socket_path = str(path)

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._socket_path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


class GatewaySender:
    """Minimal client for the gateway's ``POST /send`` endpoint."""

    def __init__(self, *, data_dir, project, session_key, timeout=45):
        self.socket_path = Path(data_dir) / 'run' / 'api.sock'
        self.project = project
        self.session_key = session_key
        self.timeout = timeout

    def _post(self, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        conn = _UnixHTTPConnection(self.socket_path, timeout=self.timeout)
        try:
            conn.request('POST', '/send', body=body,
                         headers={'Content-Type': 'application/json',
                                  'Content-Length': str(len(body))})
            response = conn.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException) as error:
            raise DeliveryError(type(error).__name__) from error
        finally:
            conn.close()
        if response.status != 200:
            detail = data.decode('utf-8', 'replace').strip()[:200]
            raise DeliveryError(f'gateway returned {response.status}: {detail}')

    def send_text(self, text: str) -> None:
        text = (text or '').strip()
        if not text:
            return
        self._post({'project': self.project, 'session_key': self.session_key,
                    'message': text})

    def send_image(self, path, *, mime: str | None = None, name: str | None = None) -> None:
        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as error:
            raise DeliveryError('image_unreadable') from error
        if len(data) > MAX_IMAGE_BYTES:
            raise DeliveryError('image_too_large')
        mime = mime or _MIME_BY_SUFFIX.get(source.suffix.lower(), 'image/png')
        self._post({
            'project': self.project,
            'session_key': self.session_key,
            'images': [{
                'MimeType': mime,
                'Data': base64.b64encode(data).decode('ascii'),
                'FileName': name or source.name,
            }],
        })