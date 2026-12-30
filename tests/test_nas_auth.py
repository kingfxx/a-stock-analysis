"""NAS authorization decisions with a deterministic session clock."""
from email.message import Message

import pytest

from stock_analysis.http.nas_access import COOKIE, NasAccess
from stock_analysis.http import server
from stock_analysis.infrastructure import nas_auth
from stock_analysis.infrastructure.runtime_settings import RuntimeSettings


@pytest.fixture
def sessions(monkeypatch):
    now = [0]
    monkeypatch.setattr(nas_auth, '_credential', lambda *_: (b'salt', b'valid'))
    monkeypatch.setattr(nas_auth, '_derive', lambda password, _: password.encode())
    auth = nas_auth.NasAuth(None, None, clock=lambda: now[0])
    return auth, now


def test_sessions_rotate_expire_and_revoke_independently(sessions):
    auth, now = sessions
    first, _ = auth.login('valid')
    second, _ = auth.login('valid')
    replaced, _ = auth.login('valid', first)
    assert not auth.valid(first)
    assert auth.valid(second) and auth.valid(replaced)
    auth.revoke(second)
    assert not auth.valid(second) and auth.valid(replaced)
    now[0] = nas_auth.IDLE
    assert not auth.valid(replaced)
    active, _ = auth.login('valid')
    for _ in range(nas_auth.LIFETIME // (nas_auth.IDLE - 1)):
        now[0] += nas_auth.IDLE - 1
        assert auth.valid(active)
    now[0] = nas_auth.IDLE + nas_auth.LIFETIME
    assert not auth.valid(active)
    current, _ = auth.login('valid')
    auth.revoke_all()
    assert not auth.valid(current)


def test_login_throttles_failures_and_bounds_work(sessions):
    auth, now = sessions
    for _ in range(4):
        assert auth.login('wrong') == (None, 0)
    assert auth.login('wrong') == (None, nas_auth.RETRY)
    assert auth.login('valid')[0] is None
    now[0] += nas_auth.RETRY
    assert auth.login('valid')[0]
    with auth.password_slot:
        assert auth.login('valid') == (None, nas_auth.RETRY)


def test_proxy_origin_requires_explicit_https_hostname():
    for origin in ('http://intranet.test', 'https://intranet.test/', 'https://localhost',
                   'https://127.0.0.1', 'https://intranet.test:443', 'https://intranet.test:65536',
                   'https://user@intranet.test', 'https://intranet.test?alias=1'):
        with pytest.raises(ValueError):
            NasAccess(origin, None)
    access = NasAccess('https://intranet.test:8768', None)
    assert access.host == 'intranet.test:8768'
    headers = Message()
    headers['Host'] = headers['X-Forwarded-Host'] = access.host
    headers['X-Forwarded-Proto'] = 'https'
    headers['Origin'] = access.origin
    assert access.trusted(headers) and access.same_origin(headers)
    headers['Origin'] = access.origin
    assert not access.same_origin(headers)
    headers['Host'] = access.host
    assert not access.trusted(headers)


def test_duplicate_session_cookie_is_rejected():
    headers = Message()
    headers['Cookie'] = f'{COOKIE}=first; {COOKIE}=second'
    assert NasAccess.token(headers) is None


def test_restore_rebind_revokes_sessions_and_clears_services(sessions, monkeypatch, tmp_path):
    auth, _ = sessions
    token, _ = auth.login('valid')
    seen = []
    monkeypatch.setattr(server, 'runtime_settings', lambda: RuntimeSettings('nas', False, False, False, False))
    monkeypatch.setattr(server.app, '_clear_runtime_services', lambda: seen.append('cleared'))

    def restore(*args, clear_state, **kwargs):
        assert auth.valid(token)
        clear_state()
        assert not auth.valid(token)

    monkeypatch.setattr(server, 'run_server', restore)
    server.serve(8768, nas_check=lambda _: None, nas_access=NasAccess('https://intranet.test:8768', auth),
                 proxy_socket=tmp_path / 'upstream.sock', notes_root=tmp_path)
    assert seen == ['cleared']

def test_database_checks_post_keeps_nas_https_origin_and_session_requirements(sessions):
    from types import SimpleNamespace

    auth, _ = sessions
    cookie, _ = auth.login('valid')
    access = NasAccess('https://intranet.test', auth)
    path = '/api/maintenance/database-checks/run'
    for origin, token, expected in ((access.origin, cookie, 200), ('https://other.test', cookie, 403),
                                    (access.origin, 'invalid', 401)):
        headers = Message()
        headers['Host'] = headers['X-Forwarded-Host'] = access.host
        headers['X-Forwarded-Proto'] = 'https'
        headers['Origin'] = origin
        headers['Cookie'] = f'{COOKIE}={token}'
        headers['Content-Length'] = '14'
        headers['Content-Type'] = 'application/json'
        replies = []
        handler = SimpleNamespace(path=path, headers=headers, _ai_reply=lambda payload, status: replies.append(status))
        assert access.admit(handler, path, 'POST', False) == (expected == 200)
        assert replies == ([] if expected == 200 else [expected])


def test_xueqiu_requires_nas_session_origin_and_collection(sessions):
    from types import SimpleNamespace
    auth, _ = sessions
    cookie, _ = auth.login('valid')
    path = '/api/maintenance/collections/xueqiu-account'
    for collection, origin, token, status in (
        (True,'https://intranet.test',cookie,200), (True,'https://other.test',cookie,403),
        (True,'https://intranet.test','invalid',401), (False,'https://intranet.test',cookie,403)):
        access = NasAccess('https://intranet.test',auth,collection=collection)
        headers=Message()
        headers['Host']=headers['X-Forwarded-Host']=access.host
        headers['X-Forwarded-Proto']='https'
        headers['Origin']=origin
        headers['Cookie']=f'{COOKIE}={token}'
        headers['Content-Length']='18'
        headers['Content-Type']='application/json'
        replies=[]
        handler=SimpleNamespace(path=path,headers=headers,_ai_reply=lambda body,code:replies.append(code))
        assert access.admit(handler,path,'POST',False)==(status==200)
        assert replies==([] if status==200 else [status])
