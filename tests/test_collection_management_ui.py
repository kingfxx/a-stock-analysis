from stock_analysis import application as app
from stock_analysis.http.assets import asset_path
"""HTTP/browser acceptance on an isolated database and explicit available port."""
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
import requests

from stock_analysis.collection.collection_management import CollectionManagement, TASKS
from stock_analysis.maintenance.database_restore import RequestGate, RestoreManager
from stock_analysis.infrastructure.storage import Database
from stock_analysis.collection.source_archive_service import SourceArchiveService


def refresh_collections(page):
    settings_visible=page.locator('#collection-settings-panel').is_visible()
    page.locator('#collection-overview-tab').click()
    page.locator('#collection-overview-refresh').click()
    if settings_visible:
        page.locator('#collection-settings-tab').click()


@pytest.fixture
def live(tmp_path,monkeypatch):
    from stock_analysis.http import server
    db=Database(tmp_path/'ui.sqlite3');db.initialize()
    monkeypatch.setattr(app.settings,'DATABASE_PATH',db.path)
    root=Path(__file__).resolve().parents[1]
    state={'storage':0,'collections':0,'running':False}
    original_read=CollectionManagement.read
    def read(self, **options):
        result=original_read(self, **options)
        if state['running']:next(t for t in result['tasks'] if t['task_key']=='market_financial')['running']=True
        return result
    monkeypatch.setattr(CollectionManagement,'read',read)
    def execute(self,key,params,ref):
        with self.db.connection(write=True) as conn:
            if ref.startswith('sw_update_runs:'):
                conn.execute("UPDATE collection_operations SET status='complete',finished_at='2026-10-25T00:00:00+00:00' WHERE id=?",(int(ref.split(':')[1]),))
            else:
                conn.execute("UPDATE collection_operations SET status='complete',finished_at='2026-10-25T00:00:00+00:00' WHERE operation_id=?",(ref,))
    monkeypatch.setattr(CollectionManagement,'execute',execute)
    class Handler(server.Handler):
        def log_message(self,*args):pass
        def _do_GET(self):
            if self.path=='/harness':
                body=b'''<!doctype html><html><meta charset="utf-8"><style>.panel{overflow:hidden}</style><link rel="stylesheet" href="/maintenance.css"><link rel="stylesheet" href="/collection-progress.css"><button id="maintenance-tab">maintenance</button><button id="leave">leave</button><section id="maintenance-panel"></section><script src="/datetime.js"></script><script>window.initStockCleanup=()=>{};</script><script src="/collection-progress.js"></script><script src="/collection-overview.js"></script><script src="/maintenance.js"></script><script>initMaintenance();document.getElementById('leave').onclick=()=>document.getElementById('maintenance-panel').hidden=true;document.getElementById('maintenance-tab').addEventListener('click',()=>document.getElementById('maintenance-panel').hidden=false);</script></html>'''
                self.send_response(200);self.send_header('Content-Type','text/html;charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
            if self.path.startswith('/api/maintenance/storage'):state['storage']+=1
            if self.path=='/api/maintenance/collections':state['collections']+=1
            if self.path in ('/maintenance.js','/datetime.js','/maintenance.css','/collection-progress.js','/collection-progress.css','/collection-overview.js'):
                path=asset_path(self.path[1:]);body=path.read_bytes()
                self.send_response(200);self.send_header('Content-Type','text/css' if path.suffix=='.css' else 'text/javascript');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
            super()._do_GET()
    for port in (*range(18760,18780),8768,8766):
        try:web=ThreadingHTTPServer(('127.0.0.1',port),Handler);break
        except OSError:continue
    else:raise RuntimeError('No free isolated port')
    web.request_gate=RequestGate();web.restore_manager=RestoreManager(db);web.source_archive=SourceArchiveService(db,web.request_gate)
    worker=Thread(target=web.serve_forever,daemon=True);worker.start()
    try:yield f'http://127.0.0.1:{web.server_port}',db,state,web
    finally:web.shutdown();web.server_close();worker.join()


def test_http_whitelist_shared_state_and_maintenance_gate(live):
    base,db,state,web=live
    session=requests.Session();session.trust_env=False
    result=session.get(base+'/api/maintenance/collections',timeout=5)
    assert result.ok and len(result.json()['tasks'])==len(TASKS) and state['storage']==0
    for command in ({'task_key':'bad'},{'task_key':'indices','params':{'url':'bad'}}):
        assert session.post(base+'/api/maintenance/collections/run',json=command,timeout=5).status_code==400
    assert session.post(base+'/api/maintenance/collections/run',json={'task_key':'indices'},headers={'Origin':'https://evil.test'},timeout=5).status_code==400
    result=session.post(base+'/api/maintenance/collections/schedule',json={'task_key':'indices','schedule':{'enabled':True}},timeout=5)
    assert result.ok
    with db.connection() as conn:assert conn.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==0
    web.request_gate.blocked=True
    result=session.post(base+'/api/maintenance/collections/run',json={'task_key':'indices'},timeout=5)
    assert result.status_code==503
    web.request_gate.blocked=False
    result=session.post(base+'/api/maintenance/collections/run',json={'task_key':'indices'},timeout=5)
    assert result.ok


def test_archive_tab_preview_and_schedule(live):
    from playwright.sync_api import sync_playwright, expect
    base, db, state, web = live
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page()
            page.goto(base + '/harness')
            page.locator('#maintenance-archive-tab').click()
            expect(page.locator('#maintenance-archive-panel')).to_be_visible()
            expect(page.locator('#archive-enabled')).not_to_be_checked()
            page.locator('#archive-cutoff').fill('2020-01')
            page.locator('#archive-preview').click()
            expect(page.locator('#archive-preview-result')).to_contain_text('没有待归档文件')
            expect(page.locator('#archive-preview-result')).not_to_contain_text('metadata_only')
            expect(page.locator('#archive-run')).to_be_enabled()
            current=page.evaluate("new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit'}).format(new Date())")
            page.locator('#archive-cutoff').fill(current)
            page.locator('#archive-preview').click()
            expect(page.locator('#archive-preview-result')).to_contain_text('当前月和未来月份暂不能归档')
            expect(page.locator('#archive-run')).to_be_disabled()
            page.locator('#archive-day').fill('15')
            page.locator('#archive-save').click()
            expect(page.locator('#archive-status')).to_have_text('计划已保存')
            with db.connection() as conn:
                row = conn.execute("SELECT enabled,rule_json FROM collection_schedules WHERE schedule_id='source_archive'").fetchone()
                assert not row['enabled'] and json.loads(row['rule_json'])['day'] == 15
                assert conn.execute("SELECT count(*) FROM collection_schedule_slots WHERE schedule_id='source_archive'").fetchone()[0] == 0
        finally:
            browser.close()


def test_cooldown_time_is_beijing_on_collection_management(live):
    from playwright.sync_api import sync_playwright, expect
    base, db, state, web = live
    with db.connection(write=True) as conn:
        conn.execute('INSERT INTO collection_provider_state VALUES(?,?,?,?,?,?)',
            ('legu','2099-10-17T07:29:57.867636+00:00','HTTP 429',1,'{}','2099-10-17T06:29:57+00:00'))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(timezone_id='America/Los_Angeles')
            page.goto(base+'/harness')
            cards=page.locator('#collection-settings-panel article[data-task]')
            expect(cards.locator(':scope > details.collection-explanation:not([open])')).to_have_count(len(TASKS))
            card=page.locator('[data-task="indices"]')
            expect(card.locator('[data-task-status]')).to_contain_text('最近执行成功')
            notes=card.locator('[data-task-description]')
            expect(notes).to_be_hidden()
            card.locator('.collection-explanation > summary').press('Enter')
            expect(notes).to_be_visible()
            expect(notes).to_contain_text('2099-10-17 15:29:57')
            expect(notes).to_contain_text('HTTP 429')
            refresh_collections(page)
            expect(notes).to_be_visible()
        finally:browser.close()


def test_archive_tab_run_archives_real_isolated_response(live):
    from playwright.sync_api import sync_playwright, expect
    from stock_analysis.collection.collection import archive_source, begin_batch, read_source
    base, db, state, web = live
    batch = begin_batch(db, 'test', 'rate', 'eastmoney')
    sid = archive_source(db, batch, 'eastmoney', 'rate', {'page': 1}, 1,
                         raw=b'test-response', obtained_at='2020-01-01T00:00:00+00:00')
    with db.connection() as conn:
        original = db.path.parent / conn.execute('SELECT file_path FROM collection_sources WHERE id=?',(sid,)).fetchone()[0]
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page()
            page.on('dialog', lambda dialog: dialog.accept())
            page.goto(base + '/harness')
            page.locator('#maintenance-archive-tab').click()
            page.locator('#archive-cutoff').fill('2020-01')
            page.locator('#archive-preview').click()
            expect(page.locator('#archive-preview-result')).to_contain_text('1 个文件')
            page.locator('#archive-run').click()
            expect(page.locator('#archive-history')).to_contain_text('移除散文件 1 个', timeout=15000)
            assert not original.exists()
            assert read_source(db, sid)[0] == b'test-response'
            page.locator('#archive-source-id').fill(str(sid))
            page.locator('#archive-restore').click()
            expect(page.locator('#archive-status')).to_contain_text('已恢复')
            assert original.exists() and read_source(db, sid)[0] == b'test-response'
        finally:
            browser.close()
def test_browser_rate_templates_custom_save_polling_and_guards(live):
    from playwright.sync_api import sync_playwright, expect
    base, db, state, web = live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(); errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/harness')
            card=page.locator('[data-task="indices"]')
            expect(card.locator('[data-task-rates]')).not_to_have_attribute('open','')
            card.locator('[data-task-rates] > summary').click()
            forms=card.locator('[data-task-rate-form]'); expect(forms).to_have_count(4)
            expect(card.locator('[data-rate-provider="sina"] input[name=interval]')).to_have_value('2')
            form=card.locator('[data-rate-provider="legu"]')
            expect(form.locator('input[name=interval]')).to_have_value('3')
            form.locator('[data-rate-preset]').select_option('default')
            expect(form.locator('input[name=interval]')).to_have_value('10')
            with db.connection() as conn:
                assert conn.execute('SELECT count(*) FROM collection_rate_limits').fetchone()[0]==0
            form.locator('[data-rate-preset]').select_option('faster')
            expect(form.locator('input[name=interval]')).to_have_value('3')
            form.locator('input[name=interval]').fill('7.5')
            refresh_collections(page);page.wait_for_timeout(200)
            expect(form.locator('input[name=interval]')).to_have_value('7.5')
            expect(form.locator('[data-rate-preset]')).to_have_value('custom')
            form.locator('button[type=submit]').click()
            expect(form.locator('[data-rate-status]')).to_contain_text('已保存')
            page.reload();card=page.locator('[data-task="indices"]')
            card.locator('[data-task-rates] > summary').click()
            form=card.locator('[data-rate-provider="legu"]')
            expect(form.locator('input[name=interval]')).to_have_value('7.5')
            expect(form.locator('input[name=max_concurrency]')).to_have_attribute('max','1')
            styles=(Path(__file__).resolve().parents[1]/'web/pages/index.html').read_text(encoding='utf-8').split('<style>',1)[1].split('</style>',1)[0]
            page.add_style_tag(content=styles)
            card.screenshot(path=str(db.path.parent/'rate-preview.png'))
            state['running']=True;refresh_collections(page);page.wait_for_timeout(150)
            expect(form.locator('button[type=submit]')).to_be_disabled()
            assert state['storage']==0 and not errors
        finally:browser.close()


def test_rate_http_validation_no_execution_and_maintenance_gate(live):
    from stock_analysis.collection.collection_rate_limits import fields
    from stock_analysis.collection.collection import PacingPolicy
    base,db,state,web=live
    session=requests.Session();session.trust_env=False
    command=dict(task_key='indices',provider='csindex',settings=fields(PacingPolicy()))
    url=base+'/api/maintenance/collections/rate-limit'
    result=session.post(url,json=command,timeout=5)
    assert result.ok
    for patch in ({'provider':'bad'},{'params':{}},{'settings':{'interval':0}}):
        assert session.post(url,json=dict(command,**patch),timeout=5).status_code==400
    assert session.post(url,json=command,headers={'Origin':'https://evil.test'},timeout=5).status_code==400
    with db.connection() as conn:
        assert conn.execute('SELECT count(*) FROM collection_rate_limits').fetchone()[0]==1
        assert conn.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==0
    web.request_gate.blocked=True
    assert session.post(url,json=command,timeout=5).status_code==503
    web.request_gate.blocked=False



def test_browser_default_lazy_scans_events_polling_and_keyboard(live):
    base,db,state,web=live
    from playwright.sync_api import sync_playwright,expect
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at,finished_at,result_json) VALUES('detail-test','incremental','{}','complete','2026-10-25','2026-10-25',?)",(json.dumps({'files':['payload only in detail']}),))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(timezone_id='America/Los_Angeles');errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/harness');expect(page.locator('.collection-task')).to_have_count(len(TASKS)-4)
            assert page.locator('.maintenance-tabs [role=tab]').all_text_contents()==['采集管理','数据库预览','未关注股票管理','响应归档']
            expect(page.locator('#maintenance-collection-tab')).to_have_attribute('aria-selected','true')
            assert state['storage']==0
            page.locator('[data-task="indices"] > details').nth(1).locator('summary').first.click()
            expect(page.locator('[data-task="indices"] [data-run]').first).to_have_attribute('open','')
            page.locator('[data-task="indices"] [data-operation-ref]').click()
            expect(page.locator('[data-task="indices"] [data-task-history]')).to_contain_text('payload only in detail')
            refresh_collections(page);page.wait_for_timeout(150)
            assert state['storage']==0
            state['running']=True
            refresh_collections(page);page.wait_for_timeout(150)
            page.locator('[data-task="market_financial"] [data-task-run] [data-target-preset]').select_option('custom')
            page.locator('[data-task="market_financial"] [data-task-run] input[name=target]').fill('2025-12-31')
            before=state['collections'];page.wait_for_timeout(3200)
            assert state['collections']>before and state['storage']==0
            assert page.locator('[data-task="market_financial"] [data-task-run] input[name=target]').input_value()=='2025-12-31'
            page.click('#leave');page.wait_for_timeout(100);before=state['collections']
            page.evaluate("window.dispatchEvent(new CustomEvent('stock-cleanup-complete'))")
            page.wait_for_timeout(3200)
            assert state['collections']==before and state['storage']==0
            state['running']=False;page.click('#maintenance-tab')
            page.click('#maintenance-database-tab');expect(page.locator('#maintenance-overview .maintenance-database')).to_be_visible()
            assert state['storage']==1
            page.click('#maintenance-collection-tab');page.click('#maintenance-database-tab');page.wait_for_timeout(100)
            assert state['storage']==1
            page.click('#maintenance-refresh');page.wait_for_timeout(150);assert state['storage']==2
            page.locator('#maintenance-database-tab').focus();page.keyboard.press('ArrowLeft')
            expect(page.locator('#maintenance-collection-tab')).to_be_focused()
            page.keyboard.press('End');expect(page.locator('#maintenance-archive-tab')).to_be_focused()
            assert not errors
        finally:browser.close()

def test_browser_reuses_index_progress_and_task_specific_confirmation(live):
    base,db,state,web=live
    from playwright.sync_api import sync_playwright,expect
    result={'work_progress':{'total':42,'success':6,'skipped':36,'failed':0,'cancelled':0,'running':0,'pending':0,'providers':{
        'csindex':{'total':18,'success':1,'skipped':17},'legu':{'total':24,'success':5,'skipped':19}}}}
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at,finished_at,result_json) VALUES('progress-test','incremental',?,'complete','2026-10-25','2026-10-25',?)",(json.dumps({'providers':['csindex','legu'],'datasets':[]}),json.dumps(result)))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();page.goto(base+'/harness');expect(page.locator('.collection-task')).to_have_count(len(TASKS)-4)
            card=page.locator('[data-task="indices"]')
            card.locator(':scope > details').nth(1).locator('summary').first.click()
            expect(card.locator('[data-run]').first).to_contain_text('已处理 42/42 项')
            expect(card.locator('[data-run]').first).to_contain_text('中证指数：已处理 18/18 项')
            expect(card.locator('[data-run]').first).to_contain_text('乐咕乐股：已处理 24/24 项')
            messages=[]
            page.on('dialog',lambda dialog:(messages.append(dialog.message),dialog.dismiss()))
            card.locator('[data-task-run] button[type=submit]').click()
            assert '全市场财务' not in messages[-1] and '快照' not in messages[-1]
            assert '中证指数' in messages[-1] and '本入口不附带国债采集' in messages[-1]
            assert '历史初始化／回填或核查可能耗时' not in messages[-1]
            card.locator('[data-task-run] select[name=mode]').select_option('full')
            card.locator('[data-task-run] button[type=submit]').click()
            assert '历史初始化／回填或核查可能耗时' in messages[-1]
            bond=page.locator('[data-task="sovereign_yields"]')
            expect(bond.locator('h3')).to_contain_text('东方财富')
            expect(bond).to_contain_text('本入口独立采集东方财富中美国债收益率')
            bond.locator('[data-task-run] button[type=submit]').click()
            assert '东方财富' in messages[-1] and '独立运行' in messages[-1] and '全市场财务' not in messages[-1]
            page.locator('[data-task="market_financial"] [data-task-run] button[type=submit]').click()
            assert '全A股四表' in messages[-1] and '季度交易快照' not in messages[-1]
            with db.connection() as conn:
                assert conn.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==1
        finally:browser.close()

def test_browser_index_write_counts_and_zero_return_warning(live):
    base,db,state,web=live
    from playwright.sync_api import sync_playwright,expect
    from stock_analysis.collection.collection import begin_batch,finish_batch
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at,result_json) VALUES('empty-test','incremental','{}','complete','2026-10-26',?)",
                     (json.dumps({'work_progress':{'total':3,'success':3,'providers':{'sws':{'total':2,'success':2},'legu':{'total':1,'success':1}}}}),))
    for level in (1,2):
        batch=begin_batch(db,'empty-test','index.sw.analysis','sws','2026-10-26','2026-10-26',scope={'level':level})
        finish_batch(db,batch,'complete','empty',result=dict(returned=0,inserted=0,revised=0,unchanged=0,price_counts=dict(inserted=0,revised=0,unchanged=0)))
    batch=begin_batch(db,'empty-test','index.legu.pe','legu','2026-10-26','2026-10-26')
    finish_batch(db,batch,'complete','unknown',result=dict(inserted=0,revised=1,unchanged=10,price_counts=dict(inserted=2,revised=0,unchanged=8)))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/harness');card=page.locator('[data-task="indices"]')
            card.locator(':scope > details').nth(1).locator('summary').first.click()
            progress=card.locator('[data-run=empty-test]')
            expect(progress.locator('[data-progress-summary]')).to_contain_text('申万宏源有 2 个分段返回 0 条，未更新数据')
            expect(progress).to_contain_text('乐咕乐股 · 估值：已记录写入 1 条（新增 0 条、修订 1 条）；未变化 10 条')
            expect(progress).to_contain_text('乐咕乐股 · 行情：已记录写入 2 条（新增 2 条、修订 0 条）；未变化 8 条')
            expect(progress.locator('.collection-progress-warning')).to_have_count(1)
            expect(progress.locator('.collection-progress-warning')).to_contain_text('2026-10-26—2026-10-26')
            refresh_collections(page)
            expect(card.locator('.collection-progress-warning')).to_have_count(1)
            assert state['storage']==0 and not errors
        finally:browser.close()


def test_browser_shared_write_template_for_other_collectors(live):
    base,db,state,web=live
    from playwright.sync_api import sync_playwright,expect
    from stock_analysis.collection.collection import begin_batch,finish_batch
    from stock_analysis.domains.industries.industry_service import IndustryService
    manager=CollectionManagement(db,IndustryService(db))
    cases=[
        ('market_financial','market.financial.income','eastmoney',dict(rows=12,new=2,revised=3,enriched=1,unchanged=6),'利润表：已记录写入 6 条（新增 2 条、修订 3 条、补全 1 条）'),
        ('trade_snapshot','market.trade_snapshot','eastmoney',dict(rows=10,inserted=2,revised=0,unchanged=8),'交易快照：已记录写入 2 条'),
        ('market_congestion','market.legu.congestion.page','legu',dict(rows=30,inserted=1,revised=0,unchanged=29),'拥挤度页面：已记录写入 1 条'),
        ('sovereign_yields','bond_zh_us_rate','eastmoney',dict(total=0),'国债收益率：实际写入数量未记录；返回／解析 0 条'),
        ('shipping_weekly','shipping.ccfi','sse',dict(published=0,visible_points=26),'CCFI 周度：已记录写入 0 条（新增／修订未分别记录）'),
        ('shipping_monthly','shipping.mot_rates','mot',dict(published=8),'航运月度指数：已记录写入 8 条'),
        ('shipping_research_import','shipping.excel','user_excel',dict(published=3),'研究资料指数导入：已记录写入 3 条'),
        ('shipping_image_review',None,'mot',dict(published=4),'资料核验导入：已记录写入 4 条'),
    ]
    for key,dataset,provider,values,_ in cases:
        with db.connection(write=True) as conn:
            ref=manager.reserve(conn,key,dict(mode='full' if key=='market_congestion' else 'incremental',
                target='2026-06-30' if key=='market_financial' else '2026Q2',file='review.json'))
            if ref.startswith('sw_update_runs:'):
                conn.execute("UPDATE collection_operations SET status='complete' WHERE id=?",(int(ref.split(':')[1]),))
            else:
                conn.execute("UPDATE collection_operations SET status='complete',result_json=? WHERE operation_id=?",
                    (json.dumps({'channels':[values]} if dataset is None else {}),ref))
        if dataset:
            batch=begin_batch(db,ref,dataset,provider,'2026-10-26','2026-10-26')
            finish_batch(db,batch,'complete','unknown',result=values)
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/harness')
            expect(page.locator('[data-task=market_financial]')).to_have_count(1)
            for key,_,_,_,text in cases:
                if key.startswith('shipping_'):
                    page.locator('[data-shipping-select]').select_option('shipping_monthly' if key=='shipping_image_review' else key)
                    if key=='shipping_image_review':
                        page.locator('[data-task=shipping_monthly] > .collection-explanation > summary').click()
                        page.locator('[data-shipping-correction] > summary').click()
                card=page.locator('[data-task="'+key+'"]')
                card.locator(':scope > details').nth(1).locator('summary').first.click()
                expect(card.locator('[data-run]').first).to_contain_text(text)
            bond=page.locator('[data-task=sovereign_yields]')
            expect(bond.locator('.collection-progress-warning')).to_contain_text('返回 0 条')
            weekly=page.locator('[data-task=shipping_weekly]')
            expect(weekly.locator('.collection-progress-warning')).to_have_count(0)
            assert not errors and state['storage']==0
        finally:browser.close()


def test_browser_latest_once_collapsed_batches_and_dropdown_multi_select(live):
    base,db,state,web=live
    from playwright.sync_api import sync_playwright,expect
    with db.connection(write=True) as conn:
        for ref,stamp in [('older','2026-10-24'),('latest','2026-10-25')]:
            conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at,finished_at,result_json) VALUES(?,'incremental','{}','complete',?,?,?)",(ref,stamp,stamp,json.dumps({'work_progress':{'total':1,'success':1}})))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();page.goto(base+'/harness');expect(page.locator('.collection-task')).to_have_count(len(TASKS)-4)
            card=page.locator('[data-task="indices"]')
            expect(card.locator('[data-latest-progress]')).to_have_count(0)
            expect(card.locator('[data-run=latest]')).to_have_attribute('open','')
            expect(card.locator('[data-run=older]')).not_to_have_attribute('open','')
            expect(card.locator('[data-task-batches]')).not_to_have_attribute('open','')
            card.locator(':scope > details').nth(1).locator('summary').first.click()
            expect(card.locator('[data-run=latest] > summary')).to_contain_text('2026-10-25')
            expect(card.locator('[data-run=latest] .index-progress-details')).to_have_count(1)
            card.locator('[data-run=latest] > summary').click()
            card.locator('[data-task-batches] > summary').click()
            refresh_collections(page);page.wait_for_timeout(150)
            expect(card.locator('[data-run=latest]')).not_to_have_attribute('open','')
            expect(card.locator('[data-task-batches]')).to_have_attribute('open','')
            menu=card.locator('[data-task-run] [data-provider-menu]')
            expect(menu).not_to_have_attribute('open','')
            menu.locator('summary').focus();page.keyboard.press('Enter')
            expect(menu).to_have_attribute('open','')
            menu.locator('input[value=legu]').uncheck()
            expect(menu.locator('[data-provider-selection]')).to_have_text('已选 3 / 4 项')
            assert card.locator('[data-task-run]').evaluate("form=>new FormData(form).getAll('provider')")==['csindex','sws','sina']
            page.keyboard.press('Escape');expect(menu).not_to_have_attribute('open','')
            refresh_collections(page);page.wait_for_timeout(150)
            expect(menu.locator('input[value=legu]')).not_to_be_checked()
            # Scheduled provider selection is an independent dropdown with the same semantics.
            card.locator(':scope > details').first.locator('summary').first.click()
            scheduled=card.locator('[data-task-schedule] [data-provider-menu]')
            scheduled.locator('summary').click();scheduled.locator('input[value=sws]').uncheck()
            expect(scheduled.locator('[data-provider-selection]')).to_have_text('已选 3 / 4 项')
            refresh_collections(page);page.wait_for_timeout(150)
            expect(scheduled).not_to_have_attribute('open','')
            expect(scheduled.locator('input[value=sws]')).not_to_be_checked()
            # A newly arriving running operation is the newest timestamped row and opens once.
            with db.connection(write=True) as conn:
                conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at) VALUES('new-running','incremental','{}','running','2026-10-26')")
            refresh_collections(page);page.wait_for_timeout(150)
            expect(card.locator('[data-run]').first).to_have_attribute('data-run','new-running')
            expect(card.locator('[data-run]').first).to_have_attribute('open','')
            expect(card.locator('[data-run]').first.locator('summary')).to_contain_text('running')
        finally:browser.close()

def test_browser_recent_four_targets_default_latest_and_custom_preserved(live):
    from datetime import datetime,timezone
    from stock_analysis.domains.industries.industry_service import IndustryService
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    mg=CollectionManagement(db,IndustryService(db))
    mg.configure('market_financial',{'enabled':False,'params':{'target':'2026-06-30'}})
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO collection_operations(action,target,recheck,started_at,status) VALUES('financial_period','2026-06-30',0,'2026-10-15','complete')")
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(timezone_id='America/Los_Angeles');page.clock.install(time=datetime(2026,10,25,tzinfo=timezone.utc))
            page.goto(base+'/harness');expect(page.locator('.collection-task')).to_have_count(len(TASKS)-4)
            financial=page.locator('[data-task=market_financial] [data-task-run]')
            snapshot=page.locator('[data-task=trade_snapshot] [data-task-run]')
            assert financial.locator('[data-target-preset] option').evaluate_all('(nodes)=>nodes.map(n=>n.value)')==['2026-09-30','2026-06-30','2026-03-31','2025-12-31','custom']
            assert snapshot.locator('[data-target-preset] option').evaluate_all('(nodes)=>nodes.map(n=>n.value)')==['2026Q3','2026Q2','2026Q1','2025Q4','custom']
            expect(financial.locator('[data-target-preset]')).to_have_value('2026-09-30')
            expect(snapshot.locator('[data-target-preset]')).to_have_value('2026Q3')
            expect(page.locator('[data-task=market_financial] [data-task-schedule] [data-target-preset]')).to_have_value('2026-06-30')
            financial.locator('[data-target-preset]').select_option('custom')
            financial.locator('input[name=target]').fill('2024-12-31')
            refresh_collections(page);page.wait_for_timeout(150)
            expect(financial.locator('input[name=target]')).to_have_value('2024-12-31')
            assert financial.evaluate("form=>new FormData(form).get('target')")=='2024-12-31'
            financial.locator('[data-target-preset]').select_option('2026-06-30')
            assert financial.evaluate("form=>new FormData(form).get('target')")=='2026-06-30'
            expect(financial.locator('input[name=target]')).to_be_hidden()
        finally:browser.close()


def test_browser_provider_options_not_clipped_by_card_or_viewport(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport={'width':1100,'height':600});page.goto(base+'/harness');expect(page.locator('.collection-task')).to_have_count(len(TASKS)-4)
            card=page.locator('[data-task=indices]')
            assert card.evaluate('node=>getComputedStyle(node).overflow')=='visible'
            for form in ('[data-task-run]','[data-task-schedule]'):
                if form=='[data-task-schedule]':card.locator(':scope > details').first.locator('summary').first.click()
                menu=card.locator(form+' [data-provider-menu]')
                menu.locator('summary').scroll_into_view_if_needed()
                page.evaluate('(y)=>window.scrollTo(0,y)',menu.locator('summary').evaluate('node=>node.getBoundingClientRect().top+scrollY-innerHeight+80'))
                menu.locator('summary').click()
                expect(menu.locator('.collection-provider-options label')).to_have_count(4)
                for label in menu.locator('.collection-provider-options label').all():expect(label).to_be_in_viewport(ratio=1)
                menu.locator('input[value=sws]').uncheck();menu.locator('input[value=sws]').check()
                expect(menu.locator('[data-provider-selection]')).to_have_text('已选 4 / 4 项')
                page.keyboard.press('Escape')
        finally:browser.close()


def test_industry_direct_entry_and_return_to_stock(live, monkeypatch):
    from playwright.sync_api import sync_playwright, expect
    from industry_financial_fixture import PublishedIndustryService
    from test_industries import fixture_bundle
    from stock_analysis.http import rendering

    base, db, _, _ = live
    PublishedIndustryService(db).import_bundle(fixture_bundle(), capture_local=False)
    original = app.data.page_payload
    calls = []
    def record(code, refresh, **kwargs):
        calls.append((code, refresh))
        return original(code, refresh, **kwargs)
    monkeypatch.setattr(app.data, 'page_payload', record)
    assert '/nas/account' in rendering.render_page('300750', False, nas_account=True, industry_entry=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page()
            errors, writes = [], []
            page.on('pageerror', lambda error: errors.append(str(error)))
            def readonly(route):
                if route.request.method == 'GET':
                    route.continue_()
                else:
                    writes.append(route.request.url)
                    route.fulfill(status=503, content_type='application/json', body='{}')
            page.route('**/api/**', readonly)
            for level, industry in [(1, '630000'), (2, '630700')]:
                page.goto(f'{base}/?tab=industry&industry={industry}&level={level}&industry_view=companies&code=300750')
                expect(page.locator('#sw-companies [data-company-preview="300750"]')).to_be_visible()
                expect(page.locator('#sw-level')).to_have_value(str(level))
                expect(page.locator('#current-stock-code')).to_have_text('300750')
            assert not calls and not writes and not errors, (calls, writes, errors)
            page.locator('#trend-tab').click()
            expect(page.locator('#trend-panel')).to_be_visible()
            assert calls == [('300750', False)]
            assert not errors, errors
        finally:
            browser.close()


def test_business_pages_have_navigation_only_no_batch_collection_controls(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();errors=[];writes=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def readonly(route):
                path=route.request.url.split('?')[0]
                if route.request.method!='GET' or any(path.endswith('/api/'+key) for key in ('financial','dividends','valuation','prices','financing','shareholders')):
                    writes.append(path) if route.request.method!='GET' else None
                    route.fulfill(status=503,content_type='application/json',body='{}')
                else:route.continue_()
            page.route('**/api/**',readonly)
            for url in ('/indices','/?tab=industry'):
                page.goto(base+url,wait_until='networkidle')
                expect(page.locator('#incremental,#full,#review,#audit,#cancel,#congestion-full,#congestion-update,#congestion-cancel,#congestion-save,#sw-refresh-financial,#sw-refresh-cap')).to_have_count(0)
                if url == '/indices':
                    assert page.locator('a[href="/?tab=maintenance"]').count()>0
                else:
                    expect(page.locator('#maintenance-tab')).to_be_visible()
                    page.locator('#maintenance-tab').click()
                    expect(page.locator('#maintenance-collection-panel')).to_be_visible()
            assert not errors,errors
            assert not any('/api/indices/collect' in url or '/api/industry/refresh' in url for url in writes)
        finally:browser.close()


@pytest.mark.parametrize('width',[1440,390])
def test_shipping_one_module_independent_settings_and_monthly_image_fallback(live,width):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport={'width':width,'height':900});errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/harness')
            module=page.locator('[data-shipping-module]')
            expect(module).to_have_count(1)
            expect(page.locator('.collection-task[data-task^=shipping_]')).to_have_count(0)
            picker=module.locator('[data-shipping-select]')
            assert picker.locator('option').evaluate_all('(nodes)=>nodes.map(n=>n.value)')==['shipping_monthly','shipping_weekly','shipping_research_import','shipping_route_backfill']
            expect(picker).to_have_value('shipping_monthly')
            picker.select_option('shipping_route_backfill')
            route_card=module.locator('[data-task=shipping_route_backfill]')
            expect(route_card).to_be_visible()
            assert route_card.locator('input[name=file]').count()==0
            picker.select_option('shipping_monthly')
            monthly=module.locator('[data-task=shipping_monthly]')
            weekly=module.locator('[data-task=shipping_weekly]')
            correction=module.locator('[data-task=shipping_image_review]')
            expect(monthly).to_be_visible();expect(weekly).to_be_hidden();expect(correction).to_be_hidden()
            monthly_help=monthly.locator(':scope > .collection-explanation')
            monthly_notes=monthly_help.locator(':scope > [data-task-description]')
            correction_toggle=monthly_help.locator('[data-shipping-correction] > summary')
            expect(monthly_notes).to_be_hidden()
            expect(correction_toggle).to_be_hidden()
            monthly_help.locator(':scope > summary').click()
            expect(monthly_notes).to_be_visible()
            expect(monthly_notes).to_contain_text('同一次采集自动处理 HTML 表格和图片')
            expect(correction_toggle).to_be_visible()
            monthly_help.locator(':scope > summary').click()
            expect(correction_toggle).to_be_hidden()
            monthly_run=monthly.locator(':scope > [data-task-run]')
            monthly_run.locator('select[name=mode]').select_option('backfill')
            monthly_run.locator('input[name=start]').fill('2014-01-01')
            monthly_run.locator('input[name=end]').fill('2026-09-30')
            monthly.locator(':scope > details').first.locator('summary').first.click()
            monthly_schedule=monthly.locator('[data-task-schedule]')
            monthly_schedule.locator('[name=local_time]').fill('04:03')
            picker.select_option('shipping_weekly')
            expect(monthly).to_be_hidden();expect(weekly).to_be_visible()
            weekly.locator('[data-task-run] select[name=mode]').select_option('review')
            weekly.locator(':scope > details').first.locator('summary').first.click()
            weekly_schedule=weekly.locator('[data-task-schedule]')
            weekly_schedule.locator('[name=local_time]').fill('03:02')
            with page.expect_response('**/api/maintenance/collections/schedule') as response:
                weekly_schedule.locator('button[type=submit]').click()
            assert response.value.ok
            picker.select_option('shipping_monthly')
            expect(monthly_run.locator('input[name=start]')).to_have_value('2014-01-01')
            expect(monthly_run.locator('select[name=mode]')).to_have_value('backfill')
            expect(monthly_schedule.locator('[name=local_time]')).to_have_value('04:03')
            with page.expect_response('**/api/maintenance/collections/schedule') as response:
                monthly_schedule.locator('button[type=submit]').click()
            assert response.value.ok
            session=requests.Session();session.trust_env=False
            tasks={t['task_key']:t for t in session.get(base+'/api/maintenance/collections').json()['tasks']}
            assert tasks['shipping_weekly']['schedule']['local_time']=='03:02'
            assert tasks['shipping_monthly']['schedule']['local_time']=='04:03'
            assert all(not task['schedule']['enabled'] for key,task in tasks.items() if key.startswith('shipping_'))
            commands=[]
            def capture(route):
                commands.append(route.request.post_data_json)
                route.fulfill(status=200,content_type='application/json',body='{}')
            page.route('**/api/maintenance/collections/run',capture)
            page.on('dialog',lambda dialog:dialog.accept())
            monthly_run.locator('button[type=submit]').click()
            page.wait_for_timeout(150)
            assert commands[-1]=={'task_key':'shipping_monthly','params':{'mode':'backfill','start':'2014-01-01','end':'2026-09-30'}}
            monthly_help.locator(':scope > summary').click()
            correction_toggle.click();expect(correction).to_be_visible()
            expect(correction.locator('h3')).to_contain_text('人工核验补正')
            picker.select_option('shipping_research_import')
            expect(module.locator('[data-task=shipping_research_import]')).to_be_visible()
            expect(correction).to_be_hidden()
            # A running monthly job remains reachable and does not change the selected type on refresh.
            with db.connection(write=True) as conn:
                conn.execute("INSERT INTO collection_operations(operation_id,mode,scope_json,status,started_at,result_json,task_key) VALUES('shipping-active','backfill',?,'running','2026-10-25',?,'shipping_monthly')",(json.dumps({'dataset':'shipping_monthly'}),json.dumps({'work_progress':{'total':306,'success':8,'pending':298}})))
            refresh_collections(page)
            expect(module.locator('[data-shipping-status]')).to_contain_text('运行中')
            expect(picker).to_have_value('shipping_research_import')
            picker.select_option('shipping_monthly')
            expect(monthly_run.locator('[data-task-cancel]')).to_be_enabled()
            page.route('**/api/maintenance/collections/cancel',capture)
            monthly_run.locator('[data-task-cancel]').click();page.wait_for_timeout(150)
            assert commands[-1]=={'task_key':'shipping_monthly'}
            page.reload();expect(page.locator('[data-shipping-select]')).to_have_value('shipping_monthly')
            assert not errors,errors
        finally:browser.close()


def test_public_multiple_schedule_rules_edit_delete_without_running(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(base+'/harness')
            card=page.locator('[data-task="indices"]');form=card.locator('[data-task-schedule]')
            form.locator('..').locator('summary').first.click()
            selector=form.locator('[data-public-rule-select]')
            for hour in ('03:10','04:20'):
                selector.select_option('')
                form.locator('[name=local_time]').fill(hour)
                with page.expect_response('**/api/maintenance/collections/schedule') as response:
                    form.locator('button[type=submit]').click()
                assert response.value.ok
                expect(selector.locator('option')).to_have_count(2 if hour=='03:10' else 3)
            with db.connection() as c:
                rules=[dict(r) for r in c.execute("SELECT schedule_id,local_time FROM collection_schedules WHERE task_key='indices' ORDER BY local_time")]
                assert c.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==0
            selector.select_option(rules[0]['schedule_id'])
            expect(form.locator('[name=local_time]')).to_have_value('03:10')
            form.locator('[name=local_time]').fill('05:30')
            with page.expect_response('**/api/maintenance/collections/schedule') as response:
                form.locator('button[type=submit]').click()
            assert response.value.ok
            page.on('dialog',lambda dialog:dialog.accept())
            with page.expect_response('**/api/maintenance/collections/schedule') as response:
                form.locator('[data-public-rule-delete]').click()
            assert response.value.ok
            expect(selector.locator('option')).to_have_count(2)
            with db.connection() as c:
                saved=[tuple(r) for r in c.execute("SELECT local_time,enabled FROM collection_schedules WHERE task_key='indices' AND deleted=0")]
                assert saved==[('04:20',0)]
                assert c.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==0
            assert not errors and state['storage']==0
        finally:
            browser.close()


def test_public_schedule_form_keeps_selected_rule_enabled_state(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    management=CollectionManagement(db,None)
    management.configure('indices',dict(enabled=False,local_time='18:00',rule={'frequency':'daily'},params={'mode':'incremental','providers':['csindex']}))
    management.configure('indices',dict(schedule_key=None,enabled=True,local_time='19:00',rule={'frequency':'daily'},params={'mode':'incremental','providers':['sws']}))
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();page.goto(base+'/harness')
            card=page.locator('[data-task="indices"]');form=card.locator('[data-task-schedule]')
            form.locator('..').locator('summary').first.click()
            expect(form.locator('[data-public-rule-select]')).to_have_value('indices')
            expect(form.locator('[name=enabled]')).not_to_be_checked()
            expect(card.locator('[data-task-description]')).to_contain_text('自动检查已开启')
            with page.expect_response('**/api/maintenance/collections/schedule') as response:
                form.locator('button[type=submit]').click()
            assert response.value.ok
            with db.connection() as c:
                assert c.execute("SELECT enabled FROM collection_schedules WHERE schedule_id='indices'").fetchone()[0]==0
                assert c.execute("SELECT count(*) FROM collection_schedules WHERE enabled=1").fetchone()[0]==1
        finally:
            browser.close()


def test_financial_season_available_everywhere_and_roundtrips_without_collection(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with db.connection(write=True) as conn:
        identity=conn.execute("INSERT INTO stock_groups(name,position) VALUES('season',0)").lastrowid
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(base+'/harness')
            forms=page.locator('[data-task-schedule]')
            expect(forms).to_have_count(len([task for task in TASKS.values() if not task.get('manual_only')]))
            for form in forms.all():
                task_key = form.locator('xpath=ancestor::*[@data-task][1]').get_attribute('data-task')
                expect(form.locator('[name=daily_mode] option[value=trading]')).to_have_count(0 if task_key in {'trading_calendar','xueqiu_heat'} else 1)
                daily_only = task_key in {'xueqiu_heat','trading_calendar','etfs','etf_pcf','etf_shares','daily_snapshot'}
                expect(form.locator('[name=frequency] option[value=financial_season]')).to_have_count(0 if daily_only else 1)
            for task in ('indices','stocks'):
                card=page.locator(f'[data-task="{task}"]');form=card.locator('[data-task-schedule]')
                form.locator('..').locator(':scope > summary').click()
                if task=='stocks':
                    form.locator('[name=group_id]').select_option(str(identity))
                    for checkbox in form.locator('[name=dataset]').all():checkbox.uncheck()
                    form.locator('[name=dataset][value=financial]').check()
                expect(form.locator('[name=days_before]')).to_be_hidden()
                form.locator('[name=frequency]').select_option('financial_season')
                expect(form.locator('[name=days_before]')).to_be_visible()
                expect(form.locator('[name=days_before]')).to_have_value('30')
                expect(form.locator('[name=days_after]')).to_have_value('7')
                expect(form.locator('[name=day]')).to_be_hidden()
                expect(form.locator('[data-weekdays]')).to_be_hidden()
                form.locator('[name=days_before]').fill('15')
                form.locator('[name=days_after]').fill('0')
                with page.expect_response('**/api/maintenance/collections/schedule') as response:
                    form.locator('button[type=submit]').click()
                assert response.value.ok
                assert not errors, errors
                assert '未更新' not in page.locator('#maintenance-collection-status').inner_text(), page.locator('#maintenance-collection-status').inner_text()
                expect(form.locator('[name=days_before]')).to_have_value('15')
                selector=form.locator('[name=schedule_key]');saved=selector.input_value()
                refresh_collections(page)
                expect(form.locator('[name=days_after]')).to_have_value('0')
                selector.select_option('')
                expect(form.locator('[name=days_before]')).to_be_hidden()
                selector.select_option(saved)
                expect(form.locator('[name=frequency]')).to_have_value('financial_season')
                expect(form.locator('[name=days_before]')).to_have_value('15')
                form.locator('[name=frequency]').select_option('monthly')
                expect(form.locator('[name=days_after]')).to_be_hidden()
                expect(form.locator('[name=day]')).to_be_visible()
                # Stale invalid season values must not block a different frequency.
                form.locator('[name=days_after]').evaluate("input => input.value='-1'")
                with page.expect_response('**/api/maintenance/collections/schedule') as response:
                    form.locator('button[type=submit]').click()
                assert response.value.ok
                selector.select_option('')
                selector.select_option(saved)
                form.locator('[name=frequency]').select_option('financial_season')
                expect(form.locator('[name=days_before]')).to_have_value('30')
                with page.expect_response('**/api/maintenance/collections/schedule') as response:
                    form.locator('button[type=submit]').click()
                assert response.value.ok
            page.reload()
            with db.connection() as conn:
                assert conn.execute('SELECT count(*) FROM collection_operations').fetchone()[0]==0
                rows=conn.execute('SELECT rule_json FROM collection_schedules WHERE deleted=0').fetchall()
                assert len(rows)==2 and all(json.loads(row[0])==dict(frequency='financial_season',days_before=30,days_after=7) for row in rows)
            assert not errors and state['storage']==0
        finally:browser.close()


def test_stock_progress_shows_per_stock_counts_and_request_causes(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,state,web=live
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page()
            page.goto(base+'/harness')
            page.evaluate("""() => {
              const summary=document.createElement('p'),list=document.createElement('ul');
              summary.id='group-test-summary';list.id='group-test-list';document.body.append(summary,list);
              CollectionProgress.render({summary,list},{status:'complete',started_at:'2026-10-27T09:35:02.000Z',finished_at:'2026-10-27T09:37:24.000Z'},{
                work_progress:{total:2,success:1,failed:1},network_requests:1,
                request_reasons:[{provider:'eastmoney',reason:'incremental',requests:1}],
                stock_results:[{code:'601919',dataset:'shareholders',status:'complete',data_counts:[{published:1,inserted:1,revised:0}]},
                  {code:'600519',dataset:'shareholders',status:'failed',error:'某股数据无效',data_counts:[{}]}]});
            }""")
            expect(page.locator('#group-test-summary')).to_contain_text('HTTP请求 1 次')
            expect(page.locator('#group-test-summary')).to_contain_text('本次总耗时：2分22秒')
            details=page.locator('#group-test-list details');details.locator('summary').click()
            expect(details).to_contain_text('601919');expect(details).to_contain_text('写入1')
            expect(details).to_contain_text('600519');expect(details).to_contain_text('写入未记录')
            expect(details).to_contain_text('某股数据无效')
            expect(page.locator('#group-test-list')).to_contain_text('东方财富 增量 1次')
        finally:browser.close()


def test_dialog_backdrop_respects_nested_dialog_and_cancel_guard(live):
    from playwright.sync_api import sync_playwright, expect

    base, _, _, _ = live
    with sync_playwright() as p:
        with p.chromium.launch(channel="msedge", headless=True) as browser:
            page = browser.new_page(viewport={"width": 1100, "height": 800})
            page.route("**/api/**", lambda route: route.continue_() if route.request.method == "GET"
                       else route.fulfill(status=403, body="{}"))
            with page.expect_response("**/dialog-dismiss.js") as script:
                page.goto(base + "/?code=601919")
            assert script.value.ok
            page.evaluate("""() => {
                document.body.insertAdjacentHTML('beforeend', `
                    <dialog id="test-outer-modal" style="width:350px">
                        <input aria-label="Test entry"><button type="button">Open inner dialog</button>
                    </dialog>
                    <dialog id="test-inner-modal"><p>Inner contents</p></dialog>
                `);
                const outer = document.getElementById('test-outer-modal');
                outer.dataset.guard = 'true';
                outer.addEventListener('cancel', event => {
                    if (outer.dataset.guard) event.preventDefault();
                });
                outer.querySelector('button').onclick = () => document.getElementById('test-inner-modal').showModal();
                outer.showModal();
            }""")
            outer = page.locator("#test-outer-modal")
            inner = page.locator("#test-inner-modal")
            entry = outer.get_by_role("textbox")
            entry.fill("draft")
            box = entry.bounding_box()
            page.mouse.move(box["x"] + 8, box["y"] + 8)
            page.mouse.down()
            page.mouse.move(5, 5, steps=5)
            page.mouse.up()
            expect(outer).to_be_visible()
            outer.get_by_role("button").click()
            expect(inner).to_be_visible()
            page.mouse.click(5, 5)
            expect(inner).to_be_hidden()
            expect(outer).to_be_visible()
            page.mouse.click(5, 5)
            expect(outer).to_be_visible()
            expect(entry).to_have_value("draft")
            outer.evaluate("(dialog) => delete dialog.dataset.guard")
            page.mouse.click(5, 5)
            expect(outer).to_be_hidden()


def test_heat_tabs_local(live):
    from urllib.parse import parse_qs, urlsplit
    from playwright.sync_api import sync_playwright, expect
    from stock_analysis.collection.collection import begin_batch
    from stock_analysis.domains.xueqiu.storage import publish
    from stock_analysis.domains.xueqiu.parser import boundary
    from datetime import date, timedelta
    base,db,_,_=live
    day=date(2026,12,25)
    b=begin_batch(db,"test","xueqiu.discussion","xueqiu")
    with db.connection(write=True) as conn:
        publish(conn,"SH601919",day,b,True,[],boundary(day)-1,boundary(day),"v1")
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page()
            page.route("**/api/**",lambda route: route.continue_() if route.request.method=="GET" else route.fulfill(status=403,body="{}"))
            def sentiment(route):
                query = parse_qs(urlsplit(route.request.url).query)
                if "offset" not in query:
                    route.fallback()
                    return
                post = dict(created_ms=boundary(day),content_type="观点",stance="中性",
                            reason="回顾加仓和减仓经历，讨论持仓风险、行业周期以及不同市场环境下的投资判断。" * 2,
                            flags=0)
                posts = [dict(post,post_id="423060351",post_url="https://www.xueqiu.com/1505985345/423060351",
                              author_name="长期持有者"),
                         dict(post,post_id="423060352",post_url=None,content_type="新闻／公告",author_name="观察者")]
                matches = [post for post in posts if all(key not in query or post[key] == query[key][0]
                           for key in ("content_type","stance","author_name"))]
                period = query["days"][0]
                start = None if period=="all" else (day-timedelta(days=int(period)-1)).isoformat()
                route.fulfill(json=dict(total=2,analyzed=2,coverage_complete=True,version=1,start=start,covered_days=1,
                    versions=[dict(id=1,model="luna",prompt_version="sentiment-v1")],
                    statuses={"classified":2},stances={"中性":2},content_types={"观点":1,"新闻／公告":1},
                    matched=len(matches),author_names=[post["author_name"] for post in posts],next_offset=None,rows=matches))
            page.route("**/api/xueqiu-heat?**",sentiment)
            page.goto(base+"/?code=601919")
            expect(page.locator("#heat-panel")).to_be_hidden()
            for theme in ("light","dark"):
                page.emulate_media(color_scheme=theme)
                page.get_by_text("雪球热度分析",exact=True).first.click()
                expect(page.locator("#heat-window")).to_contain_text("完整覆盖")
                cards = page.locator("#heat-values .heat-card")
                expect(cards.filter(has_text="发帖量").locator("strong")).to_have_text("0")
                expect(cards.filter(has_text="中位数分").locator("strong")).to_have_text("—")
                expect(page.locator("#heat-volume .plot-container")).to_be_visible()
                details=page.locator("#heat-sentiment-panel")
                if not details.evaluate("node => node.open"):
                    details.locator("summary").click()
                rows=details.locator("#heat-sentiment-rows")
                expect(rows.get_by_role("columnheader",name="帖子链接")).to_be_visible()
                link=rows.get_by_role("link")
                expect(link).to_have_text("link")
                expect(link).to_have_attribute("href","https://www.xueqiu.com/1505985345/423060351")
                expect(link).to_have_attribute("target","_blank")
                expect(rows.get_by_text("423060352",exact=True)).to_be_visible()
                def apply_filter(label, value):
                    rows.get_by_role("combobox",name=label+"筛选").select_option(value)

                status=details.locator("#heat-sentiment-status")
                expect(status).to_contain_text("2026-12-19")
                apply_filter("发布时间","30")
                expect(status).to_contain_text("2026-11-26")
                apply_filter("发布时间","all")
                expect(status).to_contain_text("全部历史")
                apply_filter("发布时间","7")
                expect(status).to_contain_text("2026-12-19")
                expect(rows.locator("tbody").get_by_text("长期持有者",exact=True)).to_be_visible()
                apply_filter("作者","长期持有者")
                expect(rows.get_by_text("423060352",exact=True)).to_have_count(0)
                apply_filter("作者","")
                apply_filter("内容","新闻／公告")
                expect(rows.get_by_text("423060352",exact=True)).to_be_visible()
                expect(link).to_have_count(0)
                apply_filter("立场","看空")
                expect(status).to_contain_text("没有符合条件的帖子")
                content=rows.get_by_role("combobox",name="内容筛选")
                expect(content).to_have_value("新闻／公告")
                assert content.evaluate("(node) => node.parentElement.firstChild.textContent") == "内容"
                assert content.evaluate("(node) => getComputedStyle(node).opacity") == "0"
                expect(page.get_by_role("dialog")).to_have_count(0)
                apply_filter("立场","")
                apply_filter("内容","")
                expect(link).to_be_visible()
                table_wrap=rows.locator(".chip-table-wrap")
                cells=rows.locator("tbody tr").first.locator("td")
                assert cells.evaluate_all("nodes => nodes.slice(2).map(node => getComputedStyle(node).textAlign)") == [
                    "center","center","center","left"]
                for width, reason_share in ((1600,0.50),(1280,0.35),(390,0.22)):
                    page.set_viewport_size({"width":width,"height":900})
                    assert table_wrap.evaluate("(node) => node.scrollWidth <= node.clientWidth")
                    assert cells.last.bounding_box()["width"] > table_wrap.bounding_box()["width"] * reason_share
                    assert cells.last.evaluate(
                        "(node) => getComputedStyle(node).whiteSpace === 'normal' && node.scrollWidth <= node.clientWidth")
                page.set_viewport_size({"width":1280,"height":900})
                page.get_by_text("股东人数与融资",exact=True).first.click()
                expect(page.locator("#heat-panel")).to_be_hidden()
        finally:
            browser.close()


def test_heat_calendar_sorting_and_chart_scope(live):
    from datetime import date, timedelta
    from playwright.sync_api import sync_playwright, expect

    base, _, _, _ = live
    target = "SH601919"
    board = [
        {"ticker": target, "name": "中远海控", "time": "2026-12-31T07:00:00+08:00", "official": True},
        {"ticker": "SZ300750", "name": "宁德时代"},
        {"ticker": "SH600519", "name": "贵州茅台"},
    ]
    scores = {
        target: {"values": [0, 0, 0], "median": 0, "mean": 0, "unknown": 0},
        "SZ300750": {"values": [100, 60, 30], "median": 85, "mean": 82, "unknown": 0},
    }
    coverage = {"2026-12-28", "2026-12-30"}
    prices = {"2026-12-28":[11.25,2.5],"2026-12-30":[11.05,-1.25]}
    start = date(2026, 11, 30)
    days = []
    for offset in range(31):
        day = (start + timedelta(days=offset)).isoformat()
        days.append({"day": day, "category": "交易日", "scores": scores if day in coverage else {},
                     "board": board if day in coverage else [], "watch": [r["ticker"] for r in board],
                     "sentiment": [{"version_id":1,"model":"luna","analyzed":20,"bullish":8 if day.endswith("28") else 13,
                                    "bearish":2,"neutral":5 if day.endswith("28") else 3,"unknown":5 if day.endswith("28") else 2}]
                                  if day in coverage else [],
                     "bases": {"median": [50, 40, 20], "mean": [60, 45, 25]} if day in coverage else {}})

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            page.route("**/api/**", lambda route: route.continue_() if route.request.method == "GET"
                       else route.fulfill(status=403, body="{}"))
            page.route("**/api/xueqiu-heat?*", lambda route: route.fulfill(json={
                "target": "SZ300750" if "code=300750" in route.request.url else target, "days": days, "prices":prices}))
            page.goto(base + "/?code=601919")
            page.get_by_role("button", name="雪球热度分析").click()
            expect(page.locator("#heat-from")).to_have_text("2026-12-28")
            expect(page.locator("#heat-day")).to_have_text("2026-12-30")
            expect(page.locator("#heat-window")).to_be_hidden()
            page.get_by_role("button", name="说明", exact=True).click()
            help_dialog = page.get_by_role("dialog", name="雪球热度说明")
            expect(help_dialog).to_contain_text("评论总数不另外累加")
            expect(help_dialog).to_contain_text("无法判断内容是否原创")
            expect(help_dialog).to_contain_text("完整覆盖")
            help_dialog.locator("#heat-help-title").click()
            expect(help_dialog).to_be_visible()
            page.mouse.click(5, 5)
            expect(help_dialog).to_be_hidden()
            expect(page.locator("#heat-help-button")).to_be_focused()
            expect(page.locator("#heat-values .heat-card-label")).to_have_text(
                ["中位数分", "平均值分", "发帖量", "发言账号", "原创账号"])
            page.locator("#heat-from").click()
            expect(page.get_by_role("dialog", name="选择起始日")).to_be_visible()
            expect(page.locator("#heat-calendar-grid [aria-current=date]")).to_have_text("28")
            page.mouse.click(5, 5)
            expect(page.locator("#heat-calendar")).to_be_hidden()
            expect(page.locator("#heat-from")).to_be_focused()
            expect(page.locator("#heat-from")).to_have_text("2026-12-28")
            page.locator("#heat-from").click()
            page.get_by_role("button", name="2026-12-29，无完整数据").click()
            expect(page.locator("#heat-from")).to_have_text("2026-12-29")
            page.locator("#heat-from").click()
            page.get_by_role("button", name="2026-12-28，有完整数据").click()
            expect(page.locator("#heat-values .heat-badge").first).to_have_attribute("data-tone", "extreme-low")
            expect(page.locator("#heat-volume .plot-container")).to_be_visible()
            for chart in ("volume", "scores", "base"):
                graph = page.locator(f"#heat-{chart}")
                assert graph.evaluate("(node) => node.data[0].x") == [
                    "2026-12-28", "2026-12-29", "2026-12-30"]
                assert graph.evaluate("(node) => node.data[0].y[1]") is None
                assert graph.evaluate("""node => [node._fullLayout.font.color,
                    node._fullLayout.yaxis.gridcolor, node._fullLayout.xaxis.hoverformat]""") == [
                    "#edf4f4", "#30434d", "%Y-%m-%d"]
            for chart in ("volume", "sentiment-chart"):
                graph=page.locator(f"#heat-{chart}")
                assert graph.evaluate("""node => node.data.filter(t=>t.type==='bar')
                    .map(t=>[t.x,t.y,t.yaxis,t.marker.color])""") == [
                    [["2026-12-28","2026-12-29","2026-12-30"],[2.5,None,None],"y2","#ff9698"],
                    [["2026-12-28","2026-12-29","2026-12-30"],[None,None,-1.25],"y2","#70d6ad"],
                ]
            page.locator("#heat-metric").select_option(index=1)
            assert page.locator("#heat-base").evaluate("(node) => node.data[0].y[0]") == 40
            assert page.locator("#heat-scores").evaluate("(node) => node.data[0].y[0]") == 0

            for table in ("board", "watch"):
                region = page.locator(f"#heat-{table} .chip-table-wrap")
                assert region.evaluate("(node) => node.scrollWidth <= node.clientWidth")
                expect(region.get_by_role("button", name="发言账号", exact=True)).to_be_visible()
                expect(region.get_by_role("button", name="原创账号", exact=True)).to_be_visible()
                posts = region.get_by_role("button", name="发帖量", exact=True)
                posts.click()
                expect(region.locator("tbody tr").first.locator("td").nth(3)).to_have_text("100")
                posts.click()
                expect(region.locator("tbody tr").first.locator("td").nth(3)).to_have_text("0")
                expect(region.locator("tbody tr").last.locator("td").nth(3)).to_have_text("—")
            expect(page.locator("#heat-board tfoot tr")).to_have_count(2)

            trend = page.locator("#heat-sentiment-chart")
            card_date = page.locator("#heat-sentiment-card-day")
            bullish = page.locator('#heat-sentiment-measures [data-stance="bullish"] strong')
            expect(card_date).to_have_text("2026-12-30")
            expect(bullish).to_have_text("13")
            markers = trend.locator(".scatterlayer .trace").first.locator(".point")
            markers.first.scroll_into_view_if_needed()
            point = markers.first.bounding_box()
            page.mouse.click(point["x"]+point["width"]/2,point["y"]+point["height"]/2)
            expect(card_date).to_have_text("2026-12-28")
            expect(bullish).to_have_text("8")
            expect(page.locator("#heat-day")).to_have_text("2026-12-30")
            assert trend.evaluate("node => node.data[0].x.at(-1)") == "2026-12-30"

            toggle = page.locator("research-theme-switch button").first
            dark = page.locator("#heat-values .heat-badge").first.evaluate("(node) => getComputedStyle(node).color")
            toggle.click()
            expect(page.locator("html")).to_have_attribute("data-research-theme", "light")
            page.wait_for_function("""() => ['volume', 'scores', 'base'].every(id => {
                const chart = document.getElementById('heat-' + id);
                return chart._fullLayout.font.color === '#152c37'
                    && chart._fullLayout.yaxis.gridcolor === '#d4e0e6'
                    && chart.data[0].line.color === '#235da0';
            })""")
            assert page.locator("#heat-values .heat-badge").first.evaluate("(node) => getComputedStyle(node).color") != dark
            expect(page.locator("#heat-watch th[aria-sort=ascending]")).to_have_text("发帖量↑")
            page.wait_for_function("""() => ['sentiment-chart','volume'].every(id => {
              const graph=document.getElementById('heat-'+id);
              return graph._fullLayout.font.color==='#152c37' &&
                graph.data.filter(t=>t.type==='bar').map(t=>t.marker.color).join(',')==='#a93d41,#197559';
            })""")
            expect(card_date).to_have_text("2026-12-28")
            markers.last.scroll_into_view_if_needed()
            point = markers.last.bounding_box()
            page.mouse.click(point["x"]+point["width"]/2,point["y"]+point["height"]/2)
            expect(card_date).to_have_text("2026-12-30")
            expect(bullish).to_have_text("13")

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_function("""() => ['volume', 'scores', 'base'].every(id => {
                const chart = document.getElementById('heat-' + id);
                const bounds = chart.getBoundingClientRect();
                const legend = chart.querySelector('.legend').getBoundingClientRect();
                return legend.height > 0 && legend.bottom <= bounds.bottom + 1 && legend.right <= bounds.right + 1;
            })""")
            page.set_viewport_size({"width": 1440, "height": 950})

            page.locator("#heat-day").click()
            expect(page.get_by_role("dialog", name="选择归属日")).to_be_visible()
            page.mouse.click(5, 5)
            expect(page.locator("#heat-calendar")).to_be_hidden()
            expect(page.locator("#heat-day")).to_be_focused()
            expect(page.locator("#heat-day")).to_have_text("2026-12-30")
            page.locator("#heat-day").click()
            expect(page.get_by_role("button", name="2026-12-28，有完整数据")).to_be_visible()
            page.get_by_role("button", name="上个月").click()
            expect(page.get_by_role("button", name="2026-11-30，无完整数据")).to_be_visible()
            page.get_by_role("button", name="下个月").click()
            page.get_by_role("button", name="2026-12-29，无完整数据").click()
            expect(page.locator("#heat-calendar")).to_be_hidden()
            expect(page.locator("#heat-window")).to_contain_text("当前股票覆盖不足")
            expect(page.locator("#heat-coverage")).to_contain_text("评分与基准图显示 2026-12-28")

            link=page.locator('#heat-watch a[href="/?code=300750&tab=trend#heat-tabs"]')
            expect(link).to_be_visible()
            with page.expect_response(lambda r: '/api/xueqiu-heat?code=300750' in r.url):
                link.click()
            expect(page).to_have_url(base+"/?code=300750&tab=trend#heat-tabs")
            expect(page.locator("#current-stock-code")).to_have_text("300750")
            expect(page.get_by_role("button",name="雪球热度分析")).to_have_attribute("aria-pressed","true")
            expect(page.locator("#heat-watch tr.current td[title=SZ300750]")).to_be_visible()
        finally:
            browser.close()


def test_heat_schedule_scope(live):
    from playwright.sync_api import sync_playwright,expect
    base,db,_,_=live
    with db.connection(write=True) as conn:
        g=conn.execute("INSERT INTO stock_groups(name,position) VALUES('热度',0)").lastrowid
        other=conn.execute("INSERT INTO stock_groups(name,position) VALUES('其他',1)").lastrowid
        stock=conn.execute("INSERT INTO instruments(exchange,code,name,created_at) VALUES('sh','601919','海控','2026-12-30')").lastrowid
        conn.execute("INSERT INTO stock_group_members(group_id,instrument_id) VALUES(?,?)",(g,stock))
        stock=conn.execute("INSERT INTO instruments(exchange,code,name,created_at) VALUES('sh','601600','中铝','2026-12-30')").lastrowid
        conn.execute("INSERT INTO stock_group_members(group_id,instrument_id) VALUES(?,?)",(other,stock))
        conn.execute("INSERT INTO instruments(exchange,code,name,created_at) VALUES('sh','600036','招行','2026-12-30')")
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page()
            page.goto(base+"/harness")
            card=page.locator('#maintenance-collection-list [data-task="xueqiu_heat"]')
            rates=card.locator('[data-task-rates]')
            rates.locator('summary').click()
            expect(rates).to_contain_text('冷却5分钟')
            expect(rates).not_to_contain_text('至少1小时')
            for preset,expected in [('faster',[2,3,30,20,10,10,1]),('default',[10,5,5,20,60,120,1])]:
                rates.locator('[data-rate-preset]').select_option(preset)
                assert rates.locator('input[type=number]').evaluate_all('els=>els.map(e=>Number(e.value))')==expected
            rates.locator('summary').click()
            form=card.locator('[data-task-schedule]')
            form.locator("..").locator(":scope > summary").click()
            expect(form.locator('[name=local_time]')).to_have_value("07:00")
            expect(form.locator('[name=enabled]')).not_to_be_checked()
            for field,value in [('heatGroup',str(g)),('heatCode','SH600036')]:
                menu=form.locator('.heat-picker').filter(has=page.locator(f'[name={field}]'))
                menu.locator('summary').click()
                menu.locator(f'input[value="{value}"]').check()
                menu.locator('summary').click()
            preview=form.locator('[data-heat-preview]')
            expect(preview.locator('details div')).to_be_hidden()
            preview.locator('summary').click()
            expect(preview.locator('details div')).to_contain_text('海控 SH601919')
            expect(form.locator('[data-heat-preview]')).to_contain_text("关注 2 只，首次建档 2 只")
            form.locator('[name=heatSentiment]').check()
            expect(form.locator('[name=heatSentimentBudget]')).to_have_attribute("max","10000")
            form.locator('[name=heatSentimentBudget]').fill("10000")
            form.locator('[name=heatSentimentBatchSize]').fill("36")
            ai_stock=form.locator('[data-heat-options=heatSentimentCode]')
            assert ai_stock.locator('input').evaluate_all('els=>els.map(e=>e.value)')==['SH600036','SH601919']
            ai_groups=form.locator('[data-heat-options=heatSentimentGroup]')
            assert ai_groups.locator('input').evaluate_all('els=>els.map(e=>e.value)')==[str(g)]
            ai_menu=ai_groups.locator('..')
            ai_menu.locator('summary').click()
            ai_menu.locator(f'input[value="{g}"]').check()
            ai_menu.locator('summary').click()
            expect(form.locator('[data-heat-ai-preview]')).to_contain_text("AI 分类 1 只")
            source_group=form.locator('[data-heat-options=heatGroup]').locator('..')
            source_group.locator('summary').click()
            source_group.locator(f'input[value="{g}"]').uncheck()
            expect(ai_groups.locator('input')).to_have_count(0)
            expect(ai_stock.locator('[value=SH601919]')).to_have_count(0)
            expect(form.locator('[data-heat-ai-preview]')).to_contain_text("AI 分类 0 只")
            expect(form.locator('[data-heat-ai-clear]')).to_be_visible()
            source_group.locator(f'input[value="{g}"]').check()
            source_group.locator('summary').click()
            expect(ai_groups.locator(f'input[value="{g}"]')).to_be_checked()
            expect(form.locator('[data-heat-ai-clear]')).to_be_hidden()
            with page.expect_response(lambda r: r.request.method=="POST" and "schedule" in r.url) as response:
                form.locator('button[type=submit]').click()
            assert response.value.ok
            identity=response.value.json()["schedule_key"]
            expect(form.locator('[name=schedule_key]')).to_have_value(identity)
            expect(form.locator('[name=heatSentimentBudget]')).to_have_value("10000")
            page.reload()
            form.locator("..").locator(":scope > summary").click()
            expect(form.locator('[name=heatSentiment]')).to_be_checked()
            expect(form.locator('[name=heatSentimentBudget]')).to_have_value("10000")
            expect(form.locator('[name=heatSentimentBatchSize]')).to_have_value("36")
            expect(form.locator(f'[name=heatSentimentGroup][value="{g}"]')).to_be_checked()
            page.locator("#collection-overview-tab").click()
            page.locator(f'[data-schedule-id="{identity}"] [data-schedule-edit]').click()
            editor=page.locator('[data-schedule-editor]')
            expect(editor.locator('[name=heatSentimentBudget]')).to_have_value("10000")
            editor.locator('[name=heatSentimentBudget]').fill("1234")
            with page.expect_response(lambda r: r.request.method=="POST" and "schedule" in r.url) as response:
                editor.locator('button[type=submit]').click()
            assert response.value.ok
            page.locator("#collection-settings-tab").click()
            expect(form.locator('[name=heatSentimentBudget]')).to_have_value("1234")
            source_group.locator('summary').click()
            source_group.locator(f'input[value="{g}"]').uncheck()
            source_group.locator('summary').click()
            form.locator('[data-heat-ai-clear]').click()
            expect(form.locator('[data-heat-ai-preview]')).to_contain_text("全部采集关注股（1 只）")
            with db.connection() as conn:
                assert not conn.execute("SELECT 1 FROM collection_operations").fetchone()
        finally:
            browser.close()


@pytest.mark.parametrize("link_only", [False, True])
def test_manual_heat_sentiment_backfill_sends_dates(live, link_only):
    from datetime import datetime,timedelta
    from playwright.sync_api import sync_playwright,expect
    from stock_analysis.domains.xueqiu.parser import closed_day,ZONE
    base,db,_,_=live
    db.ensure_instrument("601600")
    with db.connection(write=True) as conn:
        conn.execute("INSERT INTO ai_analysis_preferences(id,model,updated_at) VALUES(1,'luna','2026-12-31')")
    end=closed_day(datetime.now(ZONE))
    start=(end-timedelta(days=7)).isoformat()
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        try:
            page=browser.new_page()
            page.goto(base+"/harness")
            card=page.locator('#maintenance-collection-list [data-task="xueqiu_heat"]')
            form=card.locator('[data-task-run]')
            dates=form.locator('[data-heat-backfill-dates]')
            expect(dates).to_be_hidden()
            form.locator('[name=mode]').select_option('sentiment_backfill')
            expect(dates).to_be_visible()
            expect(form.locator('[name=heatSentiment]')).to_be_checked()
            menu=form.locator('.heat-picker').filter(has=page.locator('[name=heatCode]'))
            menu.locator('summary').click()
            menu.locator('[value=SH601600]').check()
            menu.locator('summary').click()
            ai_stock=form.locator('[data-heat-options=heatSentimentCode]')
            expect(ai_stock.locator('input')).to_have_count(1)
            ai_stock.locator('..').locator('summary').click()
            ai_stock.locator('[value=SH601600]').check()
            ai_stock.locator('..').locator('summary').click()
            expect(form.locator('[data-heat-options=heatSentimentGroup]')).to_have_text('暂无可选项')
            if link_only:
                form.locator('[name=heatBackfillLinks]').check()
                expect(form.locator('[name=heatSentiment]')).to_be_hidden()
            else:
                expect(form.locator('[name=heatSentimentBudget]')).to_have_attribute("max","10000")
                form.locator('[name=heatSentimentBudget]').fill("10000")
            form.locator('[name=heatBackfillStart]').fill(start)
            form.locator('[name=heatBackfillEnd]').fill(end.isoformat())
            page.on("dialog",lambda dialog:dialog.accept())
            with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/collections/run")) as response:
                form.locator('button[type=submit]').click()
            assert response.value.ok
            ref=response.value.json()["operation_ref"]
            with db.connection() as conn:
                scope=json.loads(conn.execute("SELECT scope_json FROM collection_operations WHERE operation_id=?",(ref,)).fetchone()[0])
            assert (scope["start"],scope["end"],scope["targets"])==(start,end.isoformat(),["SH601600"])
            if link_only:
                assert scope["link_only"] and "sentiment_version" not in scope
            else:
                assert scope["sentiment_targets"] == ["SH601600"]
                assert scope["sentiment_budget"] == 10_000
        finally:
            browser.close()
