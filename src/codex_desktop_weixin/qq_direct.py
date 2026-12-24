"""Direct QQ Bot API client for rich image+caption messages.

The running gateway can send plain text (``msg_type=0``) and plain images
(``msg_type=7`` without ``content``) as *separate* messages.  To put text and
an image into the *same* QQ bubble, the official API accepts a single
``msg_type=7`` message carrying both ``content`` and ``media.file_info``.
The gateway does not expose that combination through ``/send``, so rich
notification bubbles are sent straight to ``api.sgroup.qq.com`` using the
same bot credentials as the gateway config.

Only notification bubbles use this path; ordinary text replies still go
through the gateway, which keeps its quote-routing message cache intact.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

MAX_IMAGE_BYTES = 10 * 1024 * 1024
_TOKEN_ERROR_CODES = {11244, 11245}


class QQApiError(RuntimeError):
    """Raised when the official QQ Bot API rejects or cannot complete a send."""

    def __init__(self, message: str, *, status: int | None = None, code: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code

    @property
    def token_invalid(self) -> bool:
        return self.status == 401 or self.code in _TOKEN_ERROR_CODES


class QQDirectSender:
    """Minimal sender for private (C2C) QQ text / image+caption messages."""

    PROD_API_BASE = 'https://api.sgroup.qq.com'
    SANDBOX_API_BASE = 'https://sandbox.api.sgroup.qq.com'
    TOKEN_URL = 'https://bots.qq.com/app/getAppAccessToken'

    def __init__(self, *, app_id, app_secret, openid, sandbox=False,
                 timeout=25, token_url=None):
        self.app_id = str(app_id or '').strip()
        self.app_secret = str(app_secret or '').strip()
        self.openid = str(openid or '').strip()
        if not self.app_id or not self.app_secret or not self.openid:
            raise ValueError('qq app_id, app_secret and openid are required')
        self.api_base = (self.SANDBOX_API_BASE if sandbox else self.PROD_API_BASE).rstrip('/')
        self.token_url = token_url or self.TOKEN_URL
        self.timeout = timeout
        self._token = ''
        self._token_expiry = 0.0

    @classmethod
    def from_config(cls, config, user, *, timeout=25):
        platforms = config['projects'][0]['platforms']
        opts = next(x['options'] for x in platforms if x['type'] == 'qqbot')
        return cls(app_id=opts.get('app_id'), app_secret=opts.get('app_secret'),
                   openid=user, sandbox=bool(opts.get('sandbox', False)),
                   timeout=timeout)

    # ------------------------------------------------------------------
    # HTTP plumbing
    # ------------------------------------------------------------------
    def _request_json(self, method: str, url: str, payload: dict | None,
                      *, token: str | None = None, timeout: float | None = None) -> dict:
        data = None
        headers = {'Accept': 'application/json'}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        if token:
            headers['Authorization'] = 'QQBot ' + token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            detail = ''
            code = None
            try:
                body = error.read().decode('utf-8', 'replace')
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    raw_code = parsed.get('code')
                    try:
                        code = int(raw_code) if raw_code is not None else None
                    except (TypeError, ValueError):
                        code = None
                    detail = str(parsed.get('message') or '')[:160]
            except Exception:
                pass
            message = f'qq api http {error.code}'
            if code is not None:
                message += f' code={code}'
            if detail:
                message += f': {detail}'
            raise QQApiError(message, status=error.code, code=code) from error
        except (OSError, TimeoutError, urllib.error.URLError) as error:
            raise QQApiError(type(error).__name__) from error
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode('utf-8', 'replace'))
        except ValueError as error:
            raise QQApiError('qq api returned non-json') from error
        if not isinstance(parsed, dict):
            raise QQApiError('qq api returned unexpected payload')
        raw_code = parsed.get('code')
        code = None
        try:
            code = int(raw_code) if raw_code is not None else None
        except (TypeError, ValueError):
            code = None
        if code not in (None, 0) and not any(k in parsed for k in ('id', 'msg_id', 'file_info', 'access_token')):
            raise QQApiError(f'qq api code={code}: {str(parsed.get("message") or "")[:160]}', code=code)
        return parsed

    def _access_token(self, *, refresh: bool = False) -> str:
        now = time.time()
        if refresh or not self._token or now >= self._token_expiry:
            result = self._request_json('POST', self.token_url, {
                'appId': self.app_id,
                'clientSecret': self.app_secret,
            }, timeout=min(self.timeout, 20))
            token = result.get('access_token')
            if not isinstance(token, str) or not token:
                raise QQApiError('token response missing access_token')
            try:
                expires = int(result.get('expires_in', 7200))
            except (TypeError, ValueError):
                expires = 7200
            self._token = token
            self._token_expiry = now + max(60, expires - 60)
        return self._token

    def _api(self, method: str, path: str, payload: dict) -> dict:
        url = self.api_base + path
        for attempt in (0, 1):
            token = self._access_token(refresh=attempt == 1)
            try:
                return self._request_json(method, url, payload, token=token)
            except QQApiError as error:
                if attempt == 0 and error.token_invalid:
                    self._token = ''
                    continue
                raise
        raise QQApiError('qq api token refresh failed')

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------
    def upload_image(self, data: bytes) -> str:
        if not data:
            raise QQApiError('empty image')
        if len(data) > MAX_IMAGE_BYTES:
            raise QQApiError('image_too_large')
        result = self._api('POST', f'/v2/users/{self.openid}/files', {
            'file_type': 1,
            'file_data': base64.b64encode(data).decode('ascii'),
            'srv_send_msg': False,
        })
        file_info = result.get('file_info')
        if not isinstance(file_info, str) or not file_info:
            raise QQApiError('qq upload returned no file_info')
        return file_info

    def send_text(self, text: str) -> str:
        text = (text or '').strip()
        if not text:
            return ''
        result = self._api('POST', f'/v2/users/{self.openid}/messages', {
            'msg_type': 0,
            'content': text,
        })
        message_id = result.get('id') or result.get('msg_id') or ''
        return str(message_id)

    def send_image_caption(self, image_data: bytes, caption: str = '') -> str:
        caption = (caption or '').strip()
        file_info = self.upload_image(image_data)
        payload = {'msg_type': 7, 'media': {'file_info': file_info}}
        if caption:
            payload['content'] = caption
        result = self._api('POST', f'/v2/users/{self.openid}/messages', payload)
        message_id = result.get('id') or result.get('msg_id') or ''
        return str(message_id)

    def send_image_file(self, path, caption: str = '') -> str:
        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as error:
            raise QQApiError('image_unreadable') from error
        return self.send_image_caption(data, caption=caption)