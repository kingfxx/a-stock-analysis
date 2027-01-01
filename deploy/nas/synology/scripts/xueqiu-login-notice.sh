#!/bin/sh
set -eu

exec python3 - "${1:-/volume1/docker/investment/instance/secrets/xueqiu}" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
account = root / 'account.json'
notice = root / '.login-notice-sent'

try:
    if account.is_symlink():
        raise ValueError('账户状态路径异常')
    state = json.loads(account.read_text(encoding='utf-8'))
    if not isinstance(state, dict):
        raise ValueError('账户状态格式无效')

    status = state.get('status')
    if status == 'valid' and state.get('manual_required') is False:
        notice.unlink(missing_ok=True)
    elif status == 'expired' and state.get('manual_required') is True:
        try:
            notice.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        else:
            print('雪球登录已失效，后续定时采集会跳过。请在「后台维护 → 采集管理 → 雪球热度」重新登录并验证。')
            sys.exit(1)
except (OSError, ValueError):
    print('暂时无法核对或记录雪球登录提醒，请查看 DSM 的任务执行结果。')
PY
