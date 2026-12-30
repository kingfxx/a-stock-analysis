"""Offline only. Run via stdin against a disposable Linux instance, never real credentials."""
import base64
import errno
import hashlib
import os
from pathlib import Path
import sys
from unittest.mock import patch

from stock_analysis.domains.xueqiu import profile_guard as guard, account, login_worker as worker
from stock_analysis.infrastructure.storage import Database
from stock_analysis.domains.xueqiu.worker import secret_key
from playwright.sync_api import sync_playwright, CDPSession
from stock_analysis.domains.xueqiu.browser import Browser

assert os.listdir("/sys/class/net") == ["lo"]
assert (guard.PARENT / "xq-offline-test").is_file()
guard.check_mount()
root = guard.ROOT
db = Database("/tmp/xq.sqlite3")
db.initialize()
try:
    (guard.PARENT/"xueqiu"/"probe").touch()
except OSError as error:
    assert error.errno == errno.EROFS
else:
    raise AssertionError("parent writable")
(root/"probe").touch()
assert (guard.PARENT/"xueqiu"/"probe").exists()
with guard.exclusive():
    try:
        with guard.exclusive():
            raise AssertionError("second lock")
    except ValueError:
        pass
    with db.connection() as conn:
        try:
            guard.admit(conn)
            raise AssertionError("collection admitted")
        except ValueError:
            pass
key = secret_key(root,db)
fingerprint = hashlib.sha256(key).hexdigest()[:16]
with db.connection(write=True) as conn:
    conn.execute("INSERT INTO xueqiu_author_keys(version,updated_at) VALUES(?,?)",(fingerprint,"2026-12-30"))
    for bad in (None, "wrong"):
        try:
            guard.validate_version(conn,bad)
            raise AssertionError("bad key")
        except ValueError:
            pass
print("bind, lock and key checks passed")
profile = root/"profile"
profile.mkdir(mode=0o700,exist_ok=True)
phase = sys.argv[1]
if phase=="start":
    from playwright.sync_api import Page
    from types import SimpleNamespace
    original = CDPSession.send
    goto = Page.goto
    def navigate(page, *args, **kwargs):
        response = goto(page, *args, **kwargs)
        # CDP-fulfilled synthetic documents can lack a Playwright Response.
        assert page.title() == "Test"
        assert "HeadlessChrome" not in page.evaluate("navigator.userAgent")
        return response or SimpleNamespace(status=200)
    def intercept(self, method, params=None):
        if method=="Fetch.continueRequest":
            body = b"""<html><title>Test</title><body style="margin:0">
              <button style="width:200px;height:100px" onclick="document.cookie='u=fixture;max-age=600;secure';document.cookie='xq_a_token=fixture;max-age=600;secure'">Login</button></body></html>"""
            return original(self,"Fetch.fulfillRequest",dict(requestId=params["requestId"],responseCode=200,
                responseHeaders=[dict(name="Content-Type",value="text/html")],body=base64.b64encode(body).decode()))
        return original(self,method,params)
    with sync_playwright() as pw:
        ctx=pw.chromium.launch_persistent_context(str(profile),executable_path="/usr/bin/chromium",chromium_sandbox=True)
        try:
            page=ctx.pages[0]
            page.goto("chrome://sandbox")
            assert "You are adequately sandboxed" in page.locator("body").inner_text()
            with patch.object(Page,"goto",navigate),patch.object(CDPSession,"send",intercept),patch("builtins.print") as output,patch.object(
                    worker.select,"select",return_value=([1],[],[])),patch.object(sys,"stdin") as stream:
                stream.readline.side_effect=['{"action":"input","events":[{"kind":"down","x":50,"y":40},{"kind":"up","x":50,"y":40}]}','{"action":"finish"}']
                assert worker.interact(ctx,db)
                assert output.call_count == 2
            assert {"xq_a_token","u"} <= {c["name"] for c in ctx.cookies()}
        finally:
            ctx.close()
    (root/"test-key-id").write_text(fingerprint)
    print("persistent sandbox, synthetic frames and pointer input passed")
else:
    assert (root/"test-key-id").read_text() == fingerprint
    with Browser(db,profile,lambda:False) as browser:
        browser.call(browser.page.evaluate("window.SNB={user:{id:123}}"))
        browser.call(worker.Source(browser,None).require_login())
        assert browser.verified
    print("recreated headless browser verified simulated account")
    service=account.Account()
    result=service.command(db,"test",dict(action="logout"))
    assert guard.state()["status"]=="logout", result
    assert not service.active() and key == (root/"author-v1.key").read_bytes()
    result=service.command(db,"test",dict(action="check"))
    while result.get("verifying"):
        result=service.command(db,"test",dict(action="progress",ticket=result["ticket"],seq=result["seq"]))
    assert guard.state()["status"]=="expired", result
    print("logout, key preservation, loss of login and worker cleanup passed")
