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
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MAX_IMAGE_BYTES = 10 * 1024 * 1024
_TOKEN_ERROR_CODES = {11244, 11245}
MATERIAL_TTL_SAFE = 80 * 24 * 3600
MATERIAL_CACHE_LIMIT = 70


def _material_image_format(data: bytes):
    """Return (mime, extension) for an image accepted by the material API."""
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png', '.png'
    if data[:2] == b'\xff\xd8':
        return 'image/jpeg', '.jpg'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif', '.gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp', '.webp'
    return None, None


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
                 timeout=25, token_url=None, media_cache_dir=None):
        self.app_id = str(app_id or '').strip()
        self.app_secret = str(app_secret or '').strip()
        self.openid = str(openid or '').strip()
        if not self.app_id or not self.app_secret or not self.openid:
            raise ValueError('qq app_id, app_secret and openid are required')
        self.api_base = (self.SANDBOX_API_BASE if sandbox else self.PROD_API_BASE).rstrip('/')
        self.token_url = token_url or self.TOKEN_URL
        self.timeout = timeout
        self.media_cache_dir = Path(media_cache_dir) if media_cache_dir else None
        self._materials_path = (self.media_cache_dir / 'qq-materials.json'
                                if self.media_cache_dir else None)
        self._token = ''
        self._token_expiry = 0.0

    @classmethod
    def from_config(cls, config, user, *, timeout=25, media_cache_dir=None):
        platforms = config['projects'][0]['platforms']
        opts = next(x['options'] for x in platforms if x['type'] == 'qqbot')
        return cls(app_id=opts.get('app_id'), app_secret=opts.get('app_secret'),
                   openid=user, sandbox=bool(opts.get('sandbox', False)),
                   timeout=timeout, media_cache_dir=media_cache_dir)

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

    def _api(self, method: str, path: str, payload: dict | None) -> dict:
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
    # Markdown material images (qqbot-media://)
    # ------------------------------------------------------------------
    def _load_materials(self) -> dict:
        if not self._materials_path or not self._materials_path.is_file():
            return {}
        try:
            parsed = json.loads(self._materials_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _save_materials(self, cache: dict) -> None:
        if not self._materials_path:
            return
        try:
            self._materials_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temp = self._materials_path.with_name(self._materials_path.name + '.tmp')
            temp.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
            os.chmod(temp, 0o600)
            os.replace(temp, self._materials_path)
        except OSError:
            pass

    def _put_bytes(self, url: str, data: bytes, content_type: str) -> str:
        request = urllib.request.Request(url, data=data, method='PUT', headers={
            'Content-Type': content_type,
            'Content-Length': str(len(data)),
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response.read()
                return (response.headers.get('ETag') or '').strip().strip('"').lower()
        except urllib.error.HTTPError as error:
            raise QQApiError(f'qq media put http {error.code}', status=error.code) from error
        except (OSError, TimeoutError, urllib.error.URLError) as error:
            raise QQApiError(type(error).__name__) from error

    def _prune_materials(self, keep_count: int = 80) -> None:
        """Delete oldest uploaded material images to stay under the 100-image quota."""
        images = []
        cursor = ''
        try:
            for _ in range(10):
                path = '/v2/media-images'
                if cursor:
                    path += '?cursor=' + urllib.parse.quote(cursor)
                result = self._api('GET', path, None)
                images.extend(result.get('images') or [])
                cursor = str(result.get('next_cursor') or '')
                if not cursor:
                    break
        except (QQApiError, OSError, TimeoutError, ValueError):
            return
        if len(images) <= keep_count:
            return
        ordered = sorted(images, key=lambda row: row.get('created_at') or 0)
        removed_ids = set()
        for row in ordered[:len(images) - keep_count]:
            image_id = row.get('image_id')
            if not image_id:
                continue
            try:
                self._api('DELETE', f'/v2/media-images/{image_id}/delete', None)
                removed_ids.add(str(image_id))
            except QQApiError:
                pass
        if removed_ids:
            cache = self._load_materials()
            for key, value in list(cache.items()):
                if isinstance(value, dict) and str(value.get('image_id') or '') in removed_ids:
                    cache.pop(key, None)
            self._save_materials(cache)

    def _upload_material_bytes(self, data: bytes, mime: str, ext: str, sha256: str):
        md5 = hashlib.md5(data).hexdigest()
        sha1 = hashlib.sha1(data).hexdigest()
        file_name = f'img-{sha256[:12]}{ext}'
        prepare_payload = {
            'file_name': file_name,
            'file_size': len(data),
            'content_type': mime,
            'md5': md5,
            'sha1': sha1,
        }
        prepared = None
        for attempt in (0, 1):
            try:
                prepared = self._api('POST', '/v2/media-images/prepare', prepare_payload)
                break
            except QQApiError as error:
                if attempt == 0 and error.code == 40035007:
                    self._prune_materials(keep_count=80)
                    continue
                raise
        if not isinstance(prepared, dict):
            raise QQApiError('material prepare failed')
        upload_id = prepared.get('upload_id')
        presigned_url = prepared.get('presigned_url')
        if not upload_id or not presigned_url:
            raise QQApiError('material prepare missing upload_id/presigned_url')
        etag = self._put_bytes(str(presigned_url), data, mime)
        complete_md5 = etag if len(etag) == 32 and all(c in '0123456789abcdef' for c in etag) else md5
        completed = None
        for attempt in (0, 1):
            try:
                completed = self._api('POST', '/v2/media-images/complete', {
                    'upload_id': upload_id,
                    'md5': complete_md5,
                })
                break
            except QQApiError as error:
                if attempt == 0 and error.code == 40035007:
                    self._prune_materials(keep_count=80)
                    continue
                raise
        if not isinstance(completed, dict):
            raise QQApiError('material complete failed')
        url = completed.get('url')
        if not isinstance(url, str) or not url.startswith('qqbot-media://'):
            raise QQApiError('material complete returned no qqbot-media url')
        return url, str(completed.get('image_id') or ''), int(completed.get('ttl') or 0)

    def upload_markdown_image(self, path) -> str:
        """Upload an image to QQ material storage and return its qqbot-media:// URL."""
        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as error:
            raise QQApiError('image_unreadable') from error
        if not data:
            raise QQApiError('empty image')
        if len(data) > MAX_IMAGE_BYTES:
            raise QQApiError('image_too_large')
        mime, ext = _material_image_format(data)
        if not mime:
            raise QQApiError('unsupported_image')
        sha256 = hashlib.sha256(data).hexdigest()
        now = time.time()
        cache = self._load_materials()
        entry = cache.get(sha256) if isinstance(cache, dict) else None
        if (isinstance(entry, dict) and entry.get('url')
                and now - float(entry.get('last_used') or 0) < MATERIAL_TTL_SAFE):
            entry['last_used'] = now
            self._save_materials(cache)
            return str(entry['url'])
        if len(cache) >= MATERIAL_CACHE_LIMIT:
            self._prune_materials(keep_count=80)
            cache = self._load_materials()
        url, image_id, ttl = self._upload_material_bytes(data, mime, ext, sha256)
        cache[sha256] = {
            'image_id': image_id,
            'url': url,
            'mime': mime,
            'name': f'img-{sha256[:12]}{ext}',
            'last_used': now,
            'ttl': ttl,
        }
        if len(cache) > 120:
            ordered = sorted(cache.items(), key=lambda item: float(
                (item[1] or {}).get('last_used') or 0))
            for key, _ in ordered[:len(cache) - 120]:
                cache.pop(key, None)
        self._save_materials(cache)
        return url

    def delete_material(self, image_id: str) -> None:
        if not image_id:
            return
        self._api('DELETE', f'/v2/media-images/{image_id}/delete', None)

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

    def send_markdown(self, content: str) -> str:
        """Send a native QQ Markdown message (msg_type=2), supporting inline images."""
        content = (content or '').strip()
        if not content:
            return ''
        result = self._api('POST', f'/v2/users/{self.openid}/messages', {
            'msg_type': 2,
            'markdown': {'content': content},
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