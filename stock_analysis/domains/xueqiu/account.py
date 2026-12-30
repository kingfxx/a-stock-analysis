"""One NAS account interaction per instance, using a disposable child process."""
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time

from . import profile_guard as guard
from .browser import CHROMIUM_MODE


def status(conn):
    if not guard.nas():
        return None
    result = dict(enabled=guard.enabled(), status="new", storage="未启用", key="未检查")
    if not guard.enabled():
        return result
    try:
        guard.check_mount()
        result["storage"] = "NAS 专用持久化目录正常"
        result["ready"] = True
        data = guard.state()
        result["checked"] = data.get("checked")
        initialized = (guard.ROOT/"profile"/"Default").is_dir()
        current = data.get("status", "pending") if initialized else "new"
        if current == "valid" and data.get("boot") != guard.boot_id():
            current = "pending"
        result["status"] = "blocked" if guard.cooldown(conn) else current
        if result["status"] == "blocked":
            row = conn.execute("SELECT cooldown_until, reason FROM collection_provider_state WHERE source_system='xueqiu'").fetchone()
            result["until"] = row[0]
            result["reason"] = row[1] if row[1] in {"网页登录 HTTP 403","网页登录 HTTP 429","网页登录 HTTP 567",
                                                    "网页登录 Retry-After","网页访问验证"} else "访问受限"
        try:
            result["key"] = "已校验" if guard.key_status(conn, guard.ROOT) else "尚未生成"
        except ValueError as exc:
            result["key"] = str(exc)
    except (OSError, ValueError) as exc:
        result.update(ready=False, storage=str(exc) if type(exc) is ValueError else "挂载或状态文件异常")
    return result


class Account:
    def __init__(self):
        self.lock = threading.Lock()
        self.child = None

    def active(self):
        return self.child is not None

    def revoke(self, owner):
        with self.lock:
            if self.child and self.owner == owner:
                self._close()

    def stop(self):
        with self.lock:
            self._close()

    def _close(self):
        child = self.child
        if child is None:
            return
        try:
            child.stdin.close()
        except BrokenPipeError:
            pass
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        child.stdout.close()
        self.child = self.owner = self.ticket = None

    def _watch(self, child):
        while True:
            time.sleep(1)
            with self.lock:
                if self.child is not child:
                    return
                if time.monotonic() >= min(self.until, self.idle, self.heartbeat):
                    self._close()
                    return

    def _start(self, db, owner, action):
        if self.child:
            raise ValueError("已有雪球账户操作")
        with guard.exclusive() as fd:
            with db.connection(write=True) as conn:
                if conn.execute("SELECT 1 FROM collection_operations WHERE task_key='xueqiu_heat' AND status='running'").fetchone():
                    raise ValueError("请先停止雪球采集")
                if action != "logout" and guard.cooldown(conn):
                    raise ValueError("来源冷却中，请稍后再试")
            env = {k: os.environ[k] for k in ("HOME","PATH","LANG","TZ","TMPDIR","INVESTMENT_MODE",
                   "INVESTMENT_COLLECTION","INVESTMENT_XUEQIU",CHROMIUM_MODE,"PYTHONDONTWRITEBYTECODE") if k in os.environ}
            self.child = subprocess.Popen([sys.executable, "-m", "stock_analysis.domains.xueqiu.login_worker",
                                           str(db.path), action], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, pass_fds=(fd,), start_new_session=True, env=env)
        self.owner, self.ticket, self.seq = owner, secrets.token_urlsafe(24), 0
        self.verifying = False
        now = time.monotonic()
        self.until, self.idle, self.heartbeat = now+600, now+180, now+30
        threading.Thread(target=self._watch, args=(self.child,), daemon=True).start()

    def command(self, db, owner, command):
        if not guard.enabled() or not owner or not isinstance(command, dict):
            raise ValueError("雪球账户管理未启用")
        action = command.get("action")
        with self.lock:
            if action in ("start", "check", "logout") and len(command) == 1:
                self._start(db, owner, action)
            elif (not self.child or owner != self.owner or command.get("ticket") != self.ticket
                  or command.get("seq") != self.seq or action not in ("frame", "input", "finish", "cancel", "progress")):
                raise ValueError("登录窗口已失效")
            if time.monotonic() >= min(self.until, self.idle, self.heartbeat):
                self._close()
                raise ValueError("登录窗口已超时")
            if action == "input" and (not isinstance(command.get("events"),list) or not 1 <= len(command["events"]) <= 32):
                raise ValueError("输入无效")
            if action == "cancel":
                self._close()
                return {}
            if self.verifying != (action == "progress"):
                raise ValueError("账户会话阶段无效")
            import select
            try:
                if not self.verifying:
                    payload = dict(action=action, events=command.get("events", []))
                    self.child.stdin.write(json.dumps(payload, ensure_ascii=True).encode()+b"\n")
                    self.child.stdin.flush()
                timeout = min(1 if self.verifying else 65, self.until-time.monotonic(), self.idle-time.monotonic())
                if select.select([self.child.stdout], [], [], max(timeout,0))[0]:
                    result = json.loads(self.child.stdout.readline(2000000))
                elif self.verifying:
                    result = {"verifying":True}
                else:
                    raise TimeoutError
                if result.get("verifying"):
                    self.verifying = True
                    self.idle = self.until
                if result.get("done"):
                    self._close()
                else:
                    self.seq += 1
                    self.heartbeat = time.monotonic()+30
                    if action == "input":
                        self.idle = time.monotonic()+180
                    result.update(ticket=self.ticket, seq=self.seq)
                return result
            except (OSError, ValueError):
                self._close()
                raise ValueError("登录进程已停止或超时，请重新检查状态") from None
