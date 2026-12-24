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
import subprocess
import sys
import time
import tomllib

from linux_transport import AppServer
from qq_format import compose_notice

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get('CODEX_QQ_LINUX_STATE', str(Path.home()/'.local/state/codex-qq-linux')))
REFERENCE = re.compile(r'引用标识：([a-f0-9]{32})\s*$')
THREAD = re.compile(r'[a-zA-Z0-9_-]{20,100}')
HELP = '发“菜单”打开主菜单；选项目和对话后可直接聊天。'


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

    def card(self, scope, data, body):
        token = secrets.token_hex(16)
        self.append({'kind':'card','scope':scope,'token':token,'data':data})
        return body+'\n引用标识：'+token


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
        try:
            reply = self._handle(params)
            return reply if '菜单' in reply else reply+'\n发“菜单”打开主菜单'
        except Exception as error:
            # Neither prompts, credentials nor raw API errors go to logs/QQ.
            return f'处理结果无法确认（{type(error).__name__}）；不会自动重试。请在 Desktop 核对后重新查询。\n发“菜单”打开主菜单'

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
        if not isinstance(mid,str) or not 1<=len(mid)<=240 or not isinstance(text,str) or len(text)>4000 or not isinstance(quote,str) or len(quote)>16000:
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
            if quote:
                match = REFERENCE.search(quote)
                refs = [x for x in journal.rows if x.get('kind') == 'card'
                        and x.get('scope') == scope and match and x.get('token') == match[1]]
                if len(refs) != 1:
                    return '引用卡片无法确认，未执行。请发“菜单”打开主菜单。'
                quoted_thread = refs[0]['data'].get('thread')
                quoted_menu = refs[0]['data'].get('menu_id', '')
            # systemd INVOCATION_ID changes on gateway restart, but remains
            # stable across the gateway's lazily created ACP children.
            epoch = os.environ.get('INVOCATION_ID') or str(ready)
            with AppServer() as api:
                return ConversationUI(api, journal, scope, epoch=epoch, now=now).handle(text, quoted_thread, quoted_menu)



def monitor(gateway):
    """Read existing threads; deliver each new final turn at most once.

    Record attempts before external dispatch: unknown results are never resent.
    """
    config, users = binding()
    project = config['projects'][0]['name']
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
                            texts=[x['text'] for x in turn.get('items',[]) if x.get('type')=='agentMessage' and x.get('phase')=='final_answer']
                            notice=compose_notice(status=turn['status'],
                                                  project=Path(row.get('cwd') or '').name,
                                                  title=row.get('name') or '',
                                                  answer='\n\n'.join(t for t in texts if t),
                                                  duration_ms=turn.get('durationMs'),
                                                  error=turn.get('error'))
                            from linux_ui import session_state
                            state = session_state(j, scope)
                            body=j.card(scope,{'thread':tid, 'menu_id':state.get('menu_id', '')},notice)
                            result=subprocess.run([gateway,'send','--data-dir',config['data_dir'],'--project',project,'--session','qqbot:'+user,'--message',body],capture_output=True,timeout=35)
                            print('notification-attempt',turn['status'],result.returncode,flush=True)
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
