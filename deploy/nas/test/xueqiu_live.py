"""One local authenticated NAS rehearsal. No production paths, credentials or schedules."""
from pathlib import Path
import argparse
import secrets
import socket
import subprocess
import tempfile
import time
import uuid
from playwright.sync_api import sync_playwright
from deploy.nas.tools.proxy_smoke import ADMIN_CLI

HERE = Path(__file__).resolve().parent
IMAGE = 'investment-local:xq-c-local'
HOST = 'investment.test'
PORT = 18772
ORIGIN = f'https://{HOST}:{PORT}'
PROJECT = 'xq-verify-' + uuid.uuid4().hex[:10]


def docker(*args, data=None):
    r = subprocess.run(['docker','--context','desktop-linux',*args],input=data,capture_output=True,timeout=1000 if args[0]=="exec" and "-i" in args else 90)
    if r.returncode:
        raise RuntimeError(f"Local Docker {args[0]} failed ({r.returncode})")
    return r.stdout.decode().strip()


def rehearse(root, rebuild=False):
    with socket.socket() as s:
        s.bind(('127.0.0.1',PORT))
    identity=str(uuid.uuid4())
    for name in ('data','notes','config','tls'):
        (root/name).mkdir()
    for name in ('data','notes'):
        (root/name/'.nas-target').write_text(name+':'+identity)
    (root/'config'/'instance-id').write_text(identity)
    tls=root/'tls'
    subprocess.run([r'C:\Program Files\Git\usr\bin\openssl.exe','req','-x509','-newkey','rsa:2048','-nodes',
        '-days','1','-subj','/CN='+HOST,'-addext','subjectAltName=DNS:'+HOST,'-keyout',str(tls/'privkey.pem'),
        '-out',str(tls/'fullchain.pem')],capture_output=True,check=True)
    vol=docker('volume','create',PROJECT)
    src=docker('volume','inspect',vol,'--format','{{.Mountpoint}}')
    docker('run','--rm','--network','none','--read-only','--cap-drop','ALL','--cap-add','CHOWN','-u','0',
        '-v',vol+':/test','--entrypoint','python',IMAGE,'-c',
        "import os;open('/test/.nas-target','x').write('secrets:"+identity+"');os.mkdir('/test/xueqiu',0o700);os.chown('/test/xueqiu',65532,65532)")
    secure=['--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--tmpfs','/tmp:rw,nosuid,nodev,size=256m,mode=1777']
    app=[*secure,'--security-opt','seccomp='+str(HERE/'xueqiu-seccomp.json'),
        '-v',str(root/'data')+':/app/data','-v',str(root/'notes')+':/notes','-v',str(root/'config')+':/config:ro',
        '--mount','type=bind,source='+src+',target=/run/secrets,readonly',
        '--mount','type=bind,source='+src+'/xueqiu,target=/var/lib/investment-xueqiu',
        '-v',PROJECT+'-auth:/var/lib/investment-auth','-v',PROJECT+'-up:/var/lib/investment-proxy',
        '-e','INVESTMENT_COLLECTION=1','-e','INVESTMENT_NAS_PROXY=1','-e','INVESTMENT_NAS_ORIGIN='+ORIGIN,
        '-e','INVESTMENT_XUEQIU=1','-e','INVESTMENT_SCHEDULES=0']
    if rebuild:
        docker("run","--rm","--network","none","--read-only","-u","0","--cap-drop","ALL",
               "-v",vol+":/test","--entrypoint","touch",IMAGE,"/test/xq-rebuild-test")
        instance = docker('volume','create',PROJECT+'-instance')
        base = docker('volume','inspect',instance,'--format','{{.Mountpoint}}')
        docker('run','--rm','--network','none','--read-only','--cap-drop','ALL','--cap-add','CHOWN','-u','0',
               '-v',instance+':/test','--entrypoint','python',IMAGE,'-c',
               "import os;from pathlib import Path;root=Path('/test');identity="+repr(identity)+"\n"
               "for role in ('data','notes','config'):\n"
               " p=root/role;p.mkdir(mode=0o700);mark=p/('instance-id' if role=='config' else '.nas-target')\n"
               " mark.write_text(identity if role=='config' else role+':'+identity);os.chown(mark,65532,65532);os.chown(p,65532,65532)")
        for role,target in [('data','/app/data'),('notes','/notes'),('config','/config:ro')]:
            index=app.index(str(root/role)+':'+target)
            app[index-1:index+1]=['--mount',f'type=bind,source={base}/{role},target='+target.replace(':ro',',readonly')]
    docker('run','--rm',*app,IMAGE,'create')
    password=secrets.token_urlsafe(24)
    docker('run','--rm','-i',*app,'--entrypoint','python',IMAGE,'-c',ADMIN_CLI,'auth-init',data=password.encode())
    docker('run','-d','--name',PROJECT,*app,IMAGE)
    docker('run','-d','--name',PROJECT+'-proxy',*secure,'--user','65532:65532',
        '-v',PROJECT+'-up:/var/lib/investment-proxy:ro','-v',str(tls)+':/tls:ro',
        '-v',str(HERE/'nginx.local.conf')+':/etc/nginx/nas.conf:ro','-p',f'127.0.0.1:{PORT}:8443',
        '--entrypoint','nginx','investment-local:nas-nginx-1.30.9','-c','/etc/nginx/nas.conf','-g','daemon off;')
    print('Local HTTPS running',PROJECT,flush=True)
    for _ in range(30):
        try:
            docker('exec',PROJECT,'python','/app/nas.py','ready')
            break
        except RuntimeError:
            time.sleep(1)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=False,args=['--host-resolver-rules=MAP investment.test 127.0.0.1','--no-proxy-server'])
        try:
            page=browser.new_page(ignore_https_errors=True,no_viewport=True)
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(ORIGIN+'/') else r.abort())
            page.goto(ORIGIN+'/nas/login')
            page.locator('#password').fill(password)
            page.locator('button[type=submit]').click()
            page.wait_for_load_state('networkidle')
            page.locator('#maintenance-tab').evaluate('el=>el.click()')
            page.wait_for_timeout(1300)
            page.locator('#maintenance-collection-tab').evaluate('el=>el.click()')
            page.wait_for_timeout(1200)
            print('Diagnostics',page.evaluate('''()=>[typeof window.renderXueqiuAccount,document.querySelector("#maintenance-panel").hidden,document.querySelector("#maintenance-collection-status").textContent.slice(0,160),document.querySelectorAll("[data-task]").length]'''),flush=True)
            section=page.locator('.xq-account')
            section.scroll_into_view_if_needed(timeout=5000)
            print('Account panel ready',flush=True)
            section.get_by_text('首次登录',exact=True).evaluate('button=>button.click()')
            for _ in range(360):
                page.wait_for_timeout(1000)
                if page.locator('.xq-window').count():
                    print('Waiting for user',flush=True)
                    page.locator('.xq-window').wait_for(state='detached',timeout=620000)
                    page.wait_for_function("""()=>!document.querySelector('.xq-account button')?.disabled ||
                        document.querySelector('.xq-account strong')?.textContent.includes('冷却')""",timeout=620000)
                    break
                if section.locator('output').inner_text() and not section.locator('output').inner_text().startswith(('正在','请在雪球窗口')):
                    break
            print('Result',section.locator('strong').inner_text(),section.locator('output').inner_text(),flush=True)
            print(docker('exec',PROJECT,'python','-c',
                  "from stock_analysis.infrastructure.storage import Database; c=Database().connection(); print(list(map(tuple,c.__enter__().execute('select dataset,http_status,parse_status from collection_sources order by id desc limit 6'))))"),flush=True)
            logged_in=section.locator('strong').inner_text()=='已登录'
            if rebuild and not logged_in:
                raise RuntimeError("Login not verified; no collection")
            page.wait_for_timeout(1500)
        finally:
            browser.close()
    if rebuild:
        old = docker("inspect",PROJECT,"--format","{{.Id}}")
        docker("stop","-t","30",PROJECT)
        docker("rm",PROJECT)
        new = docker("run","-d","--name",PROJECT,*app,IMAGE)
        assert new != old
        print("Recreated",old[:12],new[:12],flush=True)
        for _ in range(40):
            try:
                docker("exec",PROJECT,"python","/app/nas.py","ready")
                break
            except RuntimeError:
                time.sleep(1)
        else:
            raise RuntimeError("recreated container not ready")
        print(docker("exec","-i",PROJECT,"python","-",data=(HERE/"xueqiu_first_page.py").read_bytes()),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument("--rebuild-601919",action="store_true",help="Keep the two isolated test volumes and verify discussion pages 1 and 2 after recreation")
    rebuild=parser.parse_args().rebuild_601919
    with tempfile.TemporaryDirectory(prefix='xq-docker-') as folder:
        try:
            rehearse(Path(folder), rebuild)
        finally:
            for name in (PROJECT,PROJECT+'-proxy'):
                try:
                    docker('stop','-t','12',name)
                    docker('rm',name)
                except RuntimeError:
                    pass
            for name in (PROJECT+'-up',PROJECT+'-auth') + (() if rebuild else (PROJECT,)):
                try:
                    docker('volume','rm',name)
                except RuntimeError:
                    pass
