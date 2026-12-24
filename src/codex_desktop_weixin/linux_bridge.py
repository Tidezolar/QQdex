"""Linux ACP adapter: existing app-server, private QQ, append-only receipts.

Intentionally does not emulate Windows visible queues, settings or approvals.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import time
import tomllib

from linux_transport import AppServer
from qq_direct import QQApiError, QQDirectSender
from qq_format import CardReply, FOOTER_NOTICE, compose_notice
from qq_gateway import DeliveryError, GatewaySender
from qq_media import (attach_markdown_reference, attach_reference, build_markdown_notices,
                      build_notice_parts, render_markdown_notice, split_markdown_text)

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get('CODEX_QQ_LINUX_STATE', str(Path.home()/'.local/state/codex-qq-linux')))
REFERENCE = re.compile(r'引用标识：([a-f0-9]{32})\s*$')
NO_REPLY = 'NO_REPLY'


class Journal:
    """Keep every receipt. No replacement, pruning, SQL DELETE or unlink."""
    def __init__(self, root=STATE):
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = root/'events.jsonl'
        self.lock = (root/'events.lock').open('a')

    def __enter__(self):
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.rows = []
        if self.path.exists():
            with self.path.open(encoding='utf-8') as stream:
                for line in stream:
                    self.rows.append(json.loads(line))
        return self

    def __exit__(self, *args):
        fcntl.flock(self.lock, fcntl.LOCK_UN)
        self.lock.close()

    def append(self, row):
        with self.path.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(self.path,0o600)
        self.rows.append(row)

    def new_card(self, scope, data):
        token = secrets.token_hex(16)
        self.append({'kind':'card','scope':scope,'token':token,'data':data})
        return token

    def card(self, scope, data, body):
        token = self.new_card(scope, data)
        return CardReply(body, token)


def quoted_card(rows, scope, quote, quoted_message_id=''):
    """Resolve a quoted message to its journal card (token footer or bubble id)."""
    match = REFERENCE.search(quote or '')
    if match:
        refs = [x for x in rows if x.get('kind') == 'card'
                and x.get('scope') == scope and x.get('token') == match[1]]
        if len(refs) == 1:
            return refs[0]
    quoted_message_id = (quoted_message_id or '').strip()
    if quoted_message_id:
        links = [x for x in rows if x.get('kind') == 'message' and x.get('scope') == scope
                 and x.get('message_id') == quoted_message_id]
        if links:
            token = links[-1].get('token')
            refs = [x for x in rows if x.get('kind') == 'card'
                    and x.get('scope') == scope and x.get('token') == token]
            if len(refs) == 1:
                return refs[0]
    return None


def config_path():
    return Path(os.environ.get('CODEX_QQ_LINUX_CONFIG', str(Path.home()/'.config/codex-qq-linux/cc-connect.toml')))


def binding():
    with config_path().open('rb') as stream:
        config = tomllib.load(stream)
    platforms = config['projects'][0]['platforms']
    opts = next(x['options'] for x in platforms if x['type']=='qqbot')
    allowed = opts.get('allow_from','')
    users = set(allowed if isinstance(allowed,list) else re.split(r'[,\s]+',allowed)) - {''}
    if not users or '*' in users:
        raise ValueError('explicit QQ identity required')
    return config, users


def private_thread(thread):
    cwd = Path(thread.get('cwd') or '/').resolve()
    if not cwd.is_relative_to(Path.home().resolve()):
        raise PermissionError('thread workspace outside user home')
    return thread


class Controller:
    def handle(self, params):
        meta = params.get('_meta', {}).get('cc_connect', {}) if isinstance(params, dict) else {}
        user = meta.get('user_id')
        try:
            reply = self._handle(params)
        except Exception as error:
            # Neither prompts, credentials nor raw API errors go to logs/QQ.
            reply = f'处理结果无法确认（{type(error).__name__}）；不会自动重试。请在 Desktop 核对后重新查询。'
        if '菜单' not in reply:
            token = getattr(reply, 'token', None)
            text = str(reply) + '\n\n发「菜单」打开主菜单'
            reply = CardReply(text, token) if token is not None else text
        return self.deliver_status(user, reply)

    def deliver_status(self, user, reply):
        """Send every interactive status reply as native QQ Markdown.

        Gateway replies are plain text, so the ACP bridge sends msg_type=2
        directly and returns NO_REPLY (the gateway's silent marker).  If the
        direct API is unavailable the reply is returned to the gateway instead
        so the user still receives it through the plain-text fallback.
        """
        sent_parts = []
        try:
            config, users = binding()
            expected = os.environ.get('CC_SESSION_KEY', '')
            if not (isinstance(user, str) and user in users and expected == 'qqbot:' + user):
                return reply
            sender = QQDirectSender.from_config(
                config, user, media_cache_dir=STATE / 'media')
            parts = split_markdown_text(reply)
            for part in parts:
                message_id = sender.send_markdown(part)
                sent_parts.append(message_id)
            self._record_status_messages(expected + '|' + user, reply, sent_parts)
            return NO_REPLY
        except Exception as error:
            # Direct native Markdown failed.  Nothing sent yet: give the whole
            # reply back to the gateway plain-text path.  Partial send: never
            # repeat sent content; leave a short hint instead.
            print('status-markdown-failed', type(error).__name__, len(sent_parts), flush=True)
            if not sent_parts:
                return reply
            return '…（部分内容发送失败，请发「菜单」重新打开）'

    @staticmethod
    def _record_status_messages(scope, reply, message_ids):
        # Normal ConversationUI replies carry a hidden CardReply.token; the
        # regex fallback only supports legacy messages that still show a token.
        token = getattr(reply, 'token', None)
        if not token:
            match = REFERENCE.search(str(reply or ''))
            if match:
                token = match.group(1)
        if not token or not any(message_ids):
            return
        try:
            with Journal() as journal:
                for message_id in message_ids:
                    if message_id:
                        journal.append({'kind': 'message', 'scope': scope,
                                        'message_id': str(message_id), 'token': token,
                                        'at': time.time()})
        except Exception as error:
            print('status-link-record-failed', type(error).__name__, flush=True)

    def _handle(self, params):
        meta = params.get('_meta',{}).get('cc_connect',{})
        expected = os.environ.get('CC_SESSION_KEY','')
        _, users = binding()
        user = meta.get('user_id')
        if (meta.get('version') != 1 or meta.get('platform') != 'qqbot'
                or not expected or meta.get('session_key') != expected
                or user not in users or expected != 'qqbot:'+user
                or meta.get('chat_type') in ('group','groupchat')):
            return '入站身份或私聊元数据未通过校验，未执行。'
        sent = float(meta.get('sent_at_ms',0))/1000
        ready = float(meta.get('connection_ready_at_ms',0))/1000
        now = time.time()
        if not all(math.isfinite(x) for x in (sent,ready)) or not 0 < ready <= sent <= now+2 or now-sent > 300:
            return '离线、过期或无法校验时间的消息已作废，请重新发送。'
        mid = meta.get('message_id')
        text, quote = meta.get('text'), meta.get('quoted_text') or ''
        quoted_mid = meta.get('quoted_message_id') or ''
        if (not isinstance(mid,str) or not 1<=len(mid)<=240 or not isinstance(text,str)
                or len(text)>4000 or not isinstance(quote,str) or len(quote)>16000
                or not isinstance(quoted_mid,str) or len(quoted_mid)>240):
            return '消息编号、正文或引用格式不正确，未执行。'
        scope = expected+'|'+user
        # Serialize read/dispatch/journal across ACP children. Persist dispatch
        # BEFORE sending any mutation; uncertain operations are never replayed.
        with Journal() as journal:
            if any(x.get('kind')=='receipt' and x.get('scope')==scope and x.get('id')==mid for x in journal.rows):
                return '此消息已处理或结果未知，不会重复执行；请查询状态。'
            journal.append({'kind':'receipt','scope':scope,'id':mid,'at':now})
            from linux_ui import ConversationUI
            quoted_thread = None
            quoted_menu = None
            if quote or quoted_mid:
                card = quoted_card(journal.rows, scope, quote, quoted_mid)
                if card is None:
                    return '引用卡片无法确认，未执行。请发“菜单”打开主菜单。'
                quoted_thread = card['data'].get('thread')
                quoted_menu = card['data'].get('menu_id', '')
            # systemd INVOCATION_ID changes on gateway restart, but remains
            # stable across the gateway's lazily created ACP children.
            epoch = os.environ.get('INVOCATION_ID') or str(ready)
            with AppServer() as api:
                return ConversationUI(api, journal, scope, epoch=epoch, now=now).handle(text, quoted_thread, quoted_menu)



def turn_images(turn):
    """Collect images generated by the model itself (``imageGeneration`` items)."""
    images = []
    items = turn.get('items', []) if isinstance(turn, dict) else []
    for item in items or []:
        if not isinstance(item, dict) or item.get('type') != 'imageGeneration':
            continue
        path = item.get('savedPath')
        if isinstance(path, str) and path.strip() and path not in images:
            images.append(path)
    return images


def deliver_rich_parts(sender, parts, on_sent=None):
    """Send ordered bubbles through ``sender``; return the list of message ids."""
    message_ids = []
    for part in parts:
        if part.get('kind') == 'image':
            message_id = sender.send_image_file(part['path'], caption=part.get('caption') or '')
        else:
            message_id = sender.send_text(part.get('text') or '')
        message_ids.append(message_id)
        if on_sent is not None:
            on_sent(part, message_id)
    return message_ids


def deliver_markdown_notices(sender, notices, on_sent=None):
    """Upload inline images and send each Markdown notice as one msg_type=2 bubble."""
    message_ids = []
    for notice in notices:
        content = render_markdown_notice(
            notice, lambda image: sender.upload_markdown_image(image['path']))
        message_id = sender.send_markdown(content)
        message_ids.append(message_id)
        if on_sent is not None:
            on_sent(notice, message_id)
    return message_ids


def monitor(gateway):
    """Read existing threads; deliver each new final turn at most once.

    Record attempts before external dispatch: unknown results are never resent.
    Rich replies (tables/images) are sent as QQ text+image bubbles through the
    official API; plain replies keep the gateway text path.
    """
    config, users = binding()
    project = config['projects'][0]['name']
    data_dir = config['data_dir']
    senders = {}
    with Journal() as j:
        starts=[x['at'] for x in j.rows if x.get('kind')=='monitor-start']
        since=starts[-1] if starts else time.time()
        j.append({'kind':'monitor-start','at':since})
    checked={}
    while True:
        try:
            with AppServer() as api:
                rows=api.call('thread/list',{'limit':50,'sourceKinds':[]})['data']
                seen=set()
                for row in rows:
                    tid=row['id']
                    if tid in seen or row.get('updatedAt',0)<since:
                        continue
                    seen.add(tid)
                    # 只有 updatedAt 变了才重新探测，避免每 8 秒空转读同一批已完成对话。
                    if checked.get(tid)==row.get('updatedAt'):
                        continue
                    try:
                        private_thread(row)
                    except PermissionError:
                        continue
                    try:
                        latest=api.call('thread/turns/list',{'threadId':tid,'limit':1,'sortDirection':'desc','itemsView':'full'})['data']
                    except (RuntimeError, OSError, TimeoutError, ValueError):
                        # Empty/unmaterialized or unavailable threads must not
                        # prevent notices for other conversations in this page.
                        continue
                    turn=latest[0] if latest else None
                    if not turn or turn.get('status') not in ('completed','failed','interrupted'):
                        if not turn:
                            checked[tid]=row.get('updatedAt')
                        continue
                    checked[tid]=row.get('updatedAt')
                    # Baseline old completed turns on first observation, unless
                    # the thread changed after daemon startup.
                    key=tid+':'+turn['id']
                    with Journal() as j:
                        if any(x.get('kind')=='notice' and x.get('key')==key for x in j.rows):
                            continue
                        j.append({'kind':'notice','key':key,'at':time.time()})
                        for user in users:
                            scope='qqbot:'+user+'|'+user
                            texts=[x['text'] for x in turn.get('items',[])
                                   if isinstance(x,dict) and x.get('type')=='agentMessage'
                                   and x.get('phase')=='final_answer' and isinstance(x.get('text'),str)]
                            answer='\n\n'.join(t for t in texts if t)
                            project_name=Path(row.get('cwd') or '').name
                            title=row.get('name') or ''
                            from linux_ui import session_state
                            state = session_state(j, scope)
                            card_data={'thread':tid, 'menu_id':state.get('menu_id', '')}
                            gateway_sender=GatewaySender(data_dir=data_dir, project=project,
                                                         session_key='qqbot:'+user)
                            notices=build_markdown_notices(status=turn['status'], project=project_name,
                                                           title=title, answer=answer,
                                                           duration_ms=turn.get('durationMs'),
                                                           error=turn.get('error'), cwd=row.get('cwd'),
                                                           extra_images=turn_images(turn),
                                                           media_dir=j.root/'media')
                            if notices is None:
                                notice=compose_notice(status=turn['status'], project=project_name,
                                                      title=title, answer=answer,
                                                      duration_ms=turn.get('durationMs'),
                                                      error=turn.get('error'))
                                body=j.card(scope, card_data, notice)
                                try:
                                    gateway_sender.send_text(body)
                                    print('notification-attempt',turn['status'],'text',flush=True)
                                except (DeliveryError, OSError) as error:
                                    print('notification-text-failed',type(error).__name__,flush=True)
                                continue
                            token=j.new_card(scope, card_data)
                            attach_markdown_reference(notices, token)
                            sender=senders.get(user)
                            if sender is None:
                                sender=QQDirectSender.from_config(
                                    config, user, media_cache_dir=j.root/'media')
                                senders[user]=sender
                            sent=[0]
                            def record(_notice, _mid):
                                sent[0]+=1
                                if _mid:
                                    j.append({'kind':'message','scope':scope,'message_id':_mid,
                                              'token':token,'at':time.time()})
                            try:
                                deliver_markdown_notices(sender, notices, record)
                                print('notification-attempt',turn['status'],f'markdown:{len(notices)}',flush=True)
                            except (QQApiError, OSError, ValueError) as error:
                                print('notification-markdown-failed',type(error).__name__,sent[0],flush=True)
                                if sent[0] == 0:
                                    fallback=compose_notice(status=turn['status'], project=project_name,
                                                            title=title, answer=answer,
                                                            duration_ms=turn.get('durationMs'),
                                                            error=turn.get('error'))
                                else:
                                    fallback=('…（后续内容发送失败，回 6 查看历史记录）\n\n'
                                              + FOOTER_NOTICE)
                                try:
                                    gateway_sender.send_text(fallback)
                                except (DeliveryError, OSError) as fallback_error:
                                    print('notification-fallback-failed',type(fallback_error).__name__,flush=True)
        except Exception as error:
            print('monitor-check',type(error).__name__,flush=True)
        time.sleep(8)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--doctor',action='store_true')
    parser.add_argument('--monitor',metavar='GATEWAY')
    args=parser.parse_args()
    if args.doctor:
        with AppServer() as api:
            count=len(api.call('thread/list',{'limit':10,'sourceKinds':[]})['data'])
            print(json.dumps({'app_server':'connected','peer':api.ws.identity,'threads_seen':count,'qq':'not tested'},ensure_ascii=False))
        return 0
    if args.monitor:
        monitor(args.monitor)
        return 0
    from qq_desktop_bridge import BridgeServer, _configure_protocol_stdio
    _configure_protocol_stdio()
    return BridgeServer(controller=Controller()).run()


if __name__=='__main__':
    raise SystemExit(main())
