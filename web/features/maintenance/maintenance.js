/* Inventory is global to the daily database and refreshes only on this tab. */
(() => {
  'use strict';
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const size=value=>value===null||value===undefined?'—':value<1024?`${value} B`:value<1048576?`${(value/1024).toFixed(1)} KiB`:`${(value/1048576).toFixed(2)} MiB`;
  const number=value=>Number(value).toLocaleString('zh-CN');
  const date=value=>window.DashboardTime.format(value,'未记录');
  window.initMaintenance=()=>{
    const panel=document.getElementById('maintenance-panel');
    panel.innerHTML=`<div class="maintenance-head"><div><h2>后台维护</h2><p>本地数据与股票维护</p></div><button id="maintenance-refresh" type="button" hidden>刷新本地统计</button></div>
      <div class="maintenance-tabs" role="tablist" aria-label="后台维护分类"><button id="maintenance-collection-tab" type="button" role="tab" aria-selected="true" aria-controls="maintenance-collection-panel">采集管理</button><button id="maintenance-database-tab" type="button" role="tab" aria-selected="false" aria-controls="maintenance-database-panel" tabindex="-1">数据库预览</button><button id="maintenance-stocks-tab" type="button" role="tab" aria-selected="false" aria-controls="maintenance-stocks-panel" tabindex="-1">未关注股票管理</button><button id="maintenance-archive-tab" type="button" role="tab" aria-selected="false" aria-controls="maintenance-archive-panel" tabindex="-1">响应归档</button></div>
      <section id="maintenance-archive-panel" role="tabpanel" aria-labelledby="maintenance-archive-tab" hidden><div class="panel"><h3>公共响应按月归档</h3><p>合并已结束月份的来源响应文件，保留原文和校验信息。SQLite 备份不包含归档包，请同时备份来源目录。</p><label>截止月份 <input id="archive-cutoff" type="month"></label> <button id="archive-preview" type="button">预览</button> <button id="archive-run" type="button" disabled>执行归档</button><pre id="archive-preview-result"></pre><h3>计划归档</h3><p>按北京时间每月运行；当月日期不足时在月末执行。停机漏跑在启动后合并处理一次。</p><label><input id="archive-enabled" type="checkbox"> 启用计划</label> <label>每月日期 <input id="archive-day" type="number" min="1" max="31" value="1"></label> <label>时间 <input id="archive-time" type="time" value="02:00"></label> <button id="archive-save" type="button">保存计划</button><h3>恢复单个来源文件</h3><p>填写来源记录 ID，将文件恢复到原路径并校验哈希；下次归档仍可能重新收纳。</p><label>来源 ID <input id="archive-source-id" type="number" min="1" step="1"></label> <button id="archive-restore" type="button">恢复文件</button><p id="archive-status" role="status" aria-live="polite"></p><h3>最近执行</h3><pre id="archive-history"></pre><h3>归档包</h3><pre id="archive-packages"></pre></div></section>
      <section id="maintenance-collection-panel" role="tabpanel" aria-labelledby="maintenance-collection-tab"><p id="maintenance-collection-status" role="status" aria-live="polite">切换到此页后读取本地采集状态。</p><div class="collection-view-tabs" role="tablist" aria-label="采集管理视图"><button id="collection-settings-tab" type="button" role="tab" aria-selected="true" aria-controls="collection-settings-panel">个体设定 / 运行</button><button id="collection-overview-tab" type="button" role="tab" aria-selected="false" aria-controls="collection-overview-panel" tabindex="-1">计划概览</button></div><div id="collection-settings-panel" role="tabpanel" aria-labelledby="collection-settings-tab"><div id="maintenance-collection-list"></div></div><div id="collection-overview-panel" role="tabpanel" aria-labelledby="collection-overview-tab" hidden></div></section>
      <section id="maintenance-stocks-panel" role="tabpanel" aria-labelledby="maintenance-stocks-tab" hidden>
      <section class="panel maintenance-unfollowed"><div class="maintenance-controls"><h3>已取消关注 <span id="maintenance-unfollowed-count"></span></h3><button id="maintenance-unfollowed-refresh" type="button">刷新列表</button></div>
        <p>取消关注后保留财务数据、财报原件与研究历史，停止个股自动更新。恢复关注会重新加入“全部股票”和仍然存在的原分组；已删除的分组不会重建。</p>
        <div class="maintenance-unfollowed-actions"><input id="maintenance-unfollowed-search" type="search" placeholder="搜索代码或名称" aria-label="搜索已取消关注的股票"><button id="maintenance-unfollowed-select" type="button">选择结果</button><button id="maintenance-unfollowed-restore" type="button" disabled>恢复关注</button><span id="maintenance-unfollowed-selected">0 只已选</span></div>
        <p id="maintenance-unfollowed-status" role="status" aria-live="polite">切换到此页后读取列表。</p><div id="maintenance-unfollowed-list"></div>
      </section>
      <div id="maintenance-stock-cleanup"></div>
      <section class="panel maintenance-restore"><h3>整理数据库空间</h3><p>清理记录后执行空间整理，将库内空闲空间归还磁盘。整理期间暂停其他请求，有运行任务时不能执行；数据库目录及临时目录需预留当前数据库大小两倍的空闲空间。整理不创建备份。</p><button id="maintenance-compact-open" type="button">整理数据库空间…</button><p id="maintenance-compact-status" role="status" aria-live="polite">整理完成后显示实际文件大小变化。</p></section>
      <dialog id="maintenance-compact-dialog"><form method="dialog"><h3>确认整理数据库空间</h3><p>将整理当前日常数据库，不删除业务记录。期间暂停访问，可能需要数分钟，请等待完成。</p><div class="maintenance-dialog-actions"><button value="cancel">取消</button><button id="maintenance-compact-confirm" type="button">执行整理</button></div></form></dialog>
      </section>
      <section id="maintenance-database-panel" role="tabpanel" aria-labelledby="maintenance-database-tab" hidden>
      <p id="maintenance-status" role="status" aria-live="polite">切换到此页后读取统计。</p>
      <div id="maintenance-overview"></div>


      <section class="panel maintenance-restore maintenance-checks" aria-labelledby="maintenance-checks-title">
        <div class="maintenance-controls"><h3 id="maintenance-checks-title">数据库校验</h3><button type="button" data-check-item="all" disabled>执行全部</button></div>
        <p>手动只读检查当前库。结果对应检查时的快照，覆盖数据库结构和指定的存储格式。</p>
        <p id="maintenance-check-status" role="status" aria-live="polite">尚未读取校验状态。</p>
        <div class="maintenance-check-items">${[
          ['integrity','SQLite 完整性','检查数据库文件结构和索引。'],
          ['foreign_keys','外键','检查引用的记录是否存在。'],
          ['financing','融资保留字段','核对保留字段与其来源记录是否一致。'],
          ['financial_json','财务 JSON','解码压缩财务记录，核对内容和哈希。'],
          ['index_prices','指数行情存储','核对紧凑行情存储格式。']
        ].map(([key,label,description])=>`<div class="maintenance-check-row"><div><strong>${label}</strong><small>${description}</small><small data-check-result="${key}">未执行</small></div><button type="button" data-check-item="${key}" aria-label="校验${label}" disabled>校验</button></div>`).join('')}</div>
      </section>
      <section class="panel maintenance-restore"><h3>数据库恢复</h3><p>选择备份并校验，确认后恢复。当前数据库会先自动备份；PDF 和原始响应文件需单独保留。</p>
        <div class="maintenance-restore-source"><label>已有备份<select id="maintenance-backup"><option value="">请选择备份文件</option></select></label><span>或</span><label class="maintenance-file-label">选择本地文件<input id="maintenance-backup-file" type="file" accept=".sqlite3,.sqlite,.db"></label><button id="maintenance-restore-preview" type="button" disabled>校验备份</button></div>
        <p id="maintenance-restore-status" role="status" aria-live="polite">只校验不会替换当前数据。</p><div id="maintenance-restore-detail"></div><button id="maintenance-restore-open" type="button" hidden>恢复此备份…</button>
      </section>
      <dialog id="maintenance-restore-dialog"><form method="dialog"><h3>确认恢复数据库</h3><p id="maintenance-restore-confirm-summary"></p><p>备份之后新增或修改的数据将被替换。系统会先保存当前数据库，恢复期间暂时停止访问，随后重新加载后台。</p><label>输入“恢复”以确认<input id="maintenance-restore-word" autocomplete="off"></label><div class="maintenance-dialog-actions"><button value="cancel">取消</button><button id="maintenance-restore-confirm" type="button" disabled>确认恢复</button></div></form></dialog>
      <section class="panel maintenance-inventory"><div class="maintenance-controls"><h3>数据表清单 <span id="maintenance-count"></span></h3><div><label>筛选<input id="maintenance-search" type="search" placeholder="表名或用途" aria-label="搜索表名或用途"></label><label>分类<select id="maintenance-category"><option value="">全部分类</option></select></label></div></div>
      <div class="maintenance-table-scroll"><table><thead><tr>${[['name','表名 / 分类'],['description','存储内容'],['rows','数据条数'],['table_bytes','表大小'],['index_bytes','索引大小'],['total_bytes','合计占用'],['updated_at','数据更新时间']].map(([key,label])=>`<th scope="col" data-column="${key}"><button type="button" data-maintenance-sort="${key}">${label}<span></span></button></th>`).join('')}</tr></thead><tbody id="maintenance-rows"><tr><td colspan="7">尚未读取统计</td></tr></tbody></table></div>
      <div id="maintenance-notes" class="maintenance-notes"></div></section></section>`;
    const el=id=>document.getElementById(id);
    window.initStockCleanup(panel);
    let storageDirty=false;
    let snapshot=null,loading=false,compactBusy=false,sort='total_bytes',direction=-1;
    let session='',preview=null,restoreBusy=false,backupLoading=null;
    let unfollowed=[],unfollowedLoaded=false,unfollowedBusy=false,unfollowedSelected=new Set();
    const unfollowedResults=()=>{
      const query=el('maintenance-unfollowed-search').value.trim().toLowerCase();
      return unfollowed.filter(stock=>`${stock.code} ${stock.name||''}`.toLowerCase().includes(query));
    };
    function unfollowedControls(){
      el('maintenance-unfollowed-selected').textContent=`${unfollowedSelected.size} 只已选`;
      el('maintenance-unfollowed-restore').disabled=unfollowedBusy||!unfollowedSelected.size;
      el('maintenance-unfollowed-refresh').disabled=unfollowedBusy;
      el('maintenance-unfollowed-select').disabled=unfollowedBusy||!unfollowedResults().length;
    }
    function renderUnfollowed(){
      const rows=unfollowedResults();
      el('maintenance-unfollowed-count').textContent=`${rows.length} / ${unfollowed.length} 只`;
      el('maintenance-unfollowed-list').innerHTML=rows.length?rows.map(stock=>`<label class="maintenance-unfollowed-row"><input type="checkbox" data-unfollowed-code="${esc(stock.code)}" ${unfollowedSelected.has(stock.code)?'checked':''} ${unfollowedBusy?'disabled':''}><span><strong>${esc(stock.name||'名称暂缺')} · ${esc(stock.code)}</strong><small>原分组：${esc(stock.groups.map(group=>group.name).join(' / ')||'无可恢复分组')}</small></span><time datetime="${esc(stock.unfollowed_at)}">${esc(date(stock.unfollowed_at))}</time></label>`).join(''):`<p class="maintenance-unfollowed-empty">${unfollowed.length?'没有匹配的股票':'暂无已取消关注的股票'}</p>`;
      unfollowedControls();
    }
    async function loadUnfollowed(){
      if(unfollowedBusy)return;
      unfollowedBusy=true;unfollowedControls();el('maintenance-unfollowed-status').textContent='正在读取本地列表…';
      try{
        const response=await fetch('/api/maintenance/unfollowed',{cache:'no-store'}),data=await response.json();
        if(!response.ok)throw new Error(data.error||'读取失败');
        unfollowed=data.stocks;unfollowedLoaded=true;
        unfollowedSelected=new Set([...unfollowedSelected].filter(code=>unfollowed.some(stock=>stock.code===code)));
        el('maintenance-unfollowed-status').textContent='仅查看本地记录；恢复关注不会立即采集数据或调用模型。';
      }catch(error){el('maintenance-unfollowed-status').textContent='列表未更新：'+error.message;}
      finally{unfollowedBusy=false;renderUnfollowed();}
    }
    el('maintenance-unfollowed-refresh').addEventListener('click',loadUnfollowed);
    el('maintenance-unfollowed-search').addEventListener('input',renderUnfollowed);
    el('maintenance-unfollowed-select').addEventListener('click',()=>{unfollowedResults().forEach(stock=>unfollowedSelected.add(stock.code));renderUnfollowed();});
    el('maintenance-unfollowed-list').addEventListener('change',event=>{
      const input=event.target.closest('[data-unfollowed-code]');if(!input)return;
      if(input.checked)unfollowedSelected.add(input.dataset.unfollowedCode);else unfollowedSelected.delete(input.dataset.unfollowedCode);
      unfollowedControls();
    });
    el('maintenance-unfollowed-restore').addEventListener('click',async()=>{
      if(unfollowedBusy||!unfollowedSelected.size)return;
      const codes=[...unfollowedSelected];unfollowedBusy=true;renderUnfollowed();
      try{
        const response=await fetch('/api/maintenance/unfollowed',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'restore',codes})}),data=await response.json();
        if(!response.ok)throw new Error(data.error||'恢复失败');
        unfollowed=data.stocks;unfollowedSelected.clear();
        window.dispatchEvent(new CustomEvent('stock-library-updated',{detail:{library:data.library,restoredCodes:codes}}));
        el('maintenance-unfollowed-status').textContent=`已恢复关注 ${codes.length} 只股票。可从“我的股票”打开，已有资料可继续使用。`;
      }catch(error){el('maintenance-unfollowed-status').textContent='恢复未完成：'+error.message;}
      finally{unfollowedBusy=false;renderUnfollowed();}
    });
    window.addEventListener('stock-library-updated',()=>{unfollowedLoaded=false;if(!panel.hidden&&!el('maintenance-stocks-panel').hidden&&!unfollowedBusy)loadUnfollowed();});
    const checkButtons=[...panel.querySelectorAll('[data-check-item]')];
    const checkStatus=el('maintenance-check-status');
    const checksVisible=()=>!panel.hidden&&!el('maintenance-database-panel').hidden&&!document.hidden;
    const checkLabels={pending:'等待执行',running:'校验中',passed:'通过',failed:'失败',interrupted:'未完成',skipped:'未执行'};
    let checkTimer,checkRequest,checkSession='',checkRunning=false,checkSubmitting=false,checksWereVisible=false;
    function checkControls(){
      checkButtons.forEach(button=>button.disabled=!checkSession||checkRunning||checkSubmitting);
    }
    function renderChecks(task){
      checkRunning=task?.status==='running';
      const completed=Object.values(task?.items||{}).filter(row=>['passed','failed'].includes(row.status)).length;
      const total=Object.keys(task?.items||{}).length;
      const summary=checkRunning?`校验中（${completed}/${total}）`:
        task?.status==='passed'&&task.selection==='all'?'本次全部通过':checkLabels[task?.status];
      checkStatus.textContent=task?[summary,task.finished_at?date(task.finished_at):'',task.error,task.report_error].filter(Boolean).join(' · '):'尚无校验结果。';
      for(const result of panel.querySelectorAll('[data-check-result]')){
        const row=task?.items?.[result.dataset.checkResult];
        result.textContent=row?[checkLabels[row.status],row.started_at?date(row.started_at):'',row.elapsed_ms===undefined?'':`${(row.elapsed_ms/1000).toFixed(2)} 秒`,row.error].filter(Boolean).join(' · '):'未执行';
      }
      checkControls();
    }
    async function loadChecks(){
      if(!checksVisible()||checkRequest)return;
      clearTimeout(checkTimer);
      const controller=new AbortController();
      checkRequest=controller;
      try{
        const response=await fetch('/api/maintenance/database-checks',{cache:'no-store',signal:controller.signal});
        const data=await response.json();
        if(!response.ok)throw new Error(data.error||'状态读取失败');
        checkSession=data.session_token;
        renderChecks(data.task);
      }catch(error){
        if(error.name!=='AbortError')checkStatus.textContent='读取校验状态失败：'+error.message;
      }finally{
        if(checkRequest===controller){
          checkRequest=null;
          if(checkRunning&&checksVisible())checkTimer=setTimeout(loadChecks,1500);
        }
      }
    }
    function checkVisibility(){
      const visible=checksVisible();
      if(visible===checksWereVisible)return;
      checksWereVisible=visible;
      if(visible)loadChecks();
      else{
        clearTimeout(checkTimer);
        checkRequest?.abort();
        checkRequest=null;
      }
    }
    new MutationObserver(checkVisibility).observe(panel,{attributes:true,attributeFilter:['hidden'],subtree:true});
    document.addEventListener('visibilitychange',checkVisibility);
    checkButtons.forEach(button=>button.onclick=async()=>{
      if(checkRunning||checkSubmitting)return;
      checkSubmitting=true;
      checkControls();
      try{
        const response=await fetch('/api/maintenance/database-checks/run',{
          method:'POST',headers:{'Content-Type':'application/json','X-Local-Session':checkSession},
          body:JSON.stringify({item:button.dataset.checkItem})
        });
        const data=await response.json();
        if(!response.ok)throw new Error(data.error||'未能提交校验');
        checkRunning=true;
        checkStatus.textContent='校验已提交。';
        await loadChecks();
      }catch(error){
        checkStatus.textContent=error.message;
      }finally{
        checkSubmitting=false;
        checkControls();
      }
    });
    const restoreStatus=message=>{el('maintenance-restore-status').textContent=message;};
    function invalidatePreview(){preview=null;el('maintenance-restore-open').hidden=true;el('maintenance-restore-detail').innerHTML='';}
    function sourceSelected(){return Boolean(el('maintenance-backup-file').files.length||el('maintenance-backup').value);}
    async function backups(){
      if(backupLoading)return backupLoading;
      backupLoading=(async()=>{
        const response=await fetch('/api/maintenance/backups',{cache:'no-store'}),data=await response.json();
        if(!response.ok)throw new Error(data.error||'无法读取备份列表');session=data.session_token;
        const selected=el('maintenance-backup').value;
        el('maintenance-backup').innerHTML='<option value="">请选择备份文件</option>'+data.backups.map(r=>`<option value="${esc(r.name)}">${esc(r.name)} · ${size(r.bytes)} · ${esc(date(r.file_time))}</option>`).join('');
        el('maintenance-backup').value=selected;el('maintenance-restore-preview').disabled=restoreBusy||!sourceSelected();
        if(data.restore_status.phase==='uncertain'&&!restoreBusy)restoreStatus(data.restore_status.message);
        if(data.restore_status.phase==='complete'&&!restoreBusy&&!preview)restoreStatus(`上次恢复已完成：${date(data.restore_status.finished_at)}。恢复前备份：${data.restore_status.rollback_backup}。`);
      })();
      try{return await backupLoading;}finally{backupLoading=null;}
    }
    async function restoreApi(path,command){
      if(!session)await backups();
      const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Local-Session':session},body:JSON.stringify(command)}),data=await response.json();
      if(!response.ok)throw new Error(data.error||'恢复操作失败');return data;
    }
    el('maintenance-compact-open').addEventListener('click',()=>{
      if(loading||compactBusy||restoreBusy)return;
      el('maintenance-compact-dialog').showModal();
    });
    el('maintenance-compact-confirm').addEventListener('click',async()=>{
      if(compactBusy||restoreBusy)return;
      el('maintenance-compact-dialog').close();compactBusy=true;el('maintenance-compact-open').disabled=true;el('maintenance-refresh').disabled=true;restoreControls(true);
      el('maintenance-compact-status').textContent='正在检查任务、磁盘空间并整理数据库，请等待完成，勿重复提交…';
      try{
        const result=await restoreApi('/api/maintenance/compact',{confirm:'整理'});
        el('maintenance-compact-status').textContent=`整理完成：${size(result.before_bytes)} → ${size(result.after_bytes)}，释放 ${size(result.released_bytes)}。`;
        storageDirty=true;if(!panel.hidden&&!el('maintenance-database-panel').hidden)await load(true);
      }catch(error){el('maintenance-compact-status').textContent='整理未完成或结果待核对：'+error.message;}
      finally{compactBusy=false;restoreControls(false);el('maintenance-compact-open').disabled=loading;el('maintenance-refresh').disabled=loading;}
    });
    function restoreControls(busy){
      restoreBusy=busy;el('maintenance-backup').disabled=busy;el('maintenance-backup-file').disabled=busy;
      el('maintenance-restore-preview').disabled=busy||!sourceSelected();el('maintenance-restore-open').disabled=busy;
    }
    async function prepareRestore(){
      invalidatePreview();restoreControls(true);restoreStatus('正在检查备份完整性、结构及兼容性；大文件可能需要稍候…');
      try{
        let command={backup:el('maintenance-backup').value};
        const file=el('maintenance-backup-file').files[0];
        if(file){
          if(file.size>4*1024**3)throw new Error('备份文件最大 4 GiB');
          if(!session)await backups();
          const response=await fetch('/api/maintenance/restore/upload',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Local-Session':session,'X-Backup-Name':encodeURIComponent(file.name)},body:file});
          const data=await response.json();if(!response.ok)throw new Error(data.error||'上传失败');command={upload:data.upload};
        }
        preview=await restoreApi('/api/maintenance/restore/preview',command);
        const added=preview.added_tables||[];
        el('maintenance-restore-detail').innerHTML=`<dl><dt>恢复文件</dt><dd>${esc(preview.name)}</dd><dt>文件时间 / 大小</dt><dd>${esc(date(preview.file_time))} · ${size(preview.bytes)}</dd><dt>结构版本</dt><dd>v${preview.source_version}${preview.upgraded?` → v${preview.target_version}（临时副本已升级）`:' · 与当前程序兼容'}</dd><dt>原备份数据范围</dt><dd>${preview.source_table_count} 张表 · ${number(preview.instruments)} 个已记录标的</dd><dt>升级副本结构</dt><dd>${preview.table_count} 张表${added.length?` · 补建 ${added.length} 张表`:''}</dd>${added.length?`<dt>补建表及记录数</dt><dd>${added.map(r=>`${esc(r.name)}：${number(r.rows)} 条`).join('<br>')}</dd>`:''}</dl>${preview.upgraded?'<p>旧备份经迁移后可兼容当前程序；补建结构不代表补齐历史数据，也不会合并当前数据库的数据。恢复后保留的是备份数据及迁移结果。</p>':''}`;
        el('maintenance-restore-open').hidden=false;restoreStatus('完整性与结构兼容性校验通过，不代表数据与当前库一样齐全。当前数据库尚未改变，校验结果 15 分钟内有效。');
      }catch(error){restoreStatus('校验未通过：'+error.message);}finally{restoreControls(false);}
    }
    async function waitForRestore(id){
      for(let attempt=0;attempt<300;attempt++){
        await new Promise(resolve=>setTimeout(resolve,2000));
        try{
          const response=await fetch('/api/maintenance/restore/status',{cache:'no-store',signal:AbortSignal.timeout(5000)});
          if(response.status===401){location.assign('/nas/login');return;}
          if(!response.ok)continue;
          const data=await response.json();if(id&&data.id!==id)continue;
          if(!id&&data.phase==='idle'){restoreStatus('恢复请求未提交，当前数据未替换；可重新校验备份。');restoreControls(false);return;}
          if(data.phase==='complete'){restoreStatus(`恢复完成，后台已重新加载。恢复前备份：${data.rollback_backup}。即将刷新页面…`);invalidatePreview();await new Promise(resolve=>setTimeout(resolve,1500));location.reload();return;}
          if(data.phase==='failed'){restoreStatus('恢复未完成：'+data.message+(data.rolled_back?'；已回退至恢复前数据库。':'；当前数据未替换。'));restoreControls(false);return;}
          if(data.phase==='uncertain'){restoreStatus(data.message);return;}
        }catch{} // The listener deliberately pauses while replacing the database.
      }
      restoreStatus('后台尚未返回结果，请检查后台日志或稍后刷新；不要重复提交恢复。');
    }
    el('maintenance-backup').addEventListener('change',()=>{el('maintenance-backup-file').value='';invalidatePreview();el('maintenance-restore-preview').disabled=!sourceSelected();restoreStatus('只校验不会替换当前数据。');});
    el('maintenance-backup-file').addEventListener('change',()=>{el('maintenance-backup').value='';invalidatePreview();el('maintenance-restore-preview').disabled=!sourceSelected();restoreStatus('只校验不会替换当前数据。');});
    el('maintenance-restore-preview').addEventListener('click',prepareRestore);
    el('maintenance-restore-open').addEventListener('click',()=>{if(!preview)return;el('maintenance-restore-confirm-summary').textContent=`将使用 ${preview.name}（v${preview.source_version}${preview.upgraded?` 升级至 v${preview.target_version}`:''}）替换当前数据库。${preview.added_tables?.length?'旧备份缺少的表已在副本中补建，当前库中的对应数据不会合并保留。':''}`;el('maintenance-restore-word').value='';el('maintenance-restore-confirm').disabled=true;el('maintenance-restore-dialog').returnValue='';el('maintenance-restore-dialog').showModal();});
    el('maintenance-restore-dialog').addEventListener('close',async()=>{if(el('maintenance-restore-dialog').returnValue==='confirm')return;try{await restoreApi('/api/maintenance/restore/cancel',{});invalidatePreview();restoreStatus('已取消，当前数据库未改变。');}catch(error){restoreStatus('取消未完成：'+error.message);}});
    el('maintenance-restore-word').addEventListener('input',()=>{el('maintenance-restore-confirm').disabled=el('maintenance-restore-word').value!=='恢复';});
    el('maintenance-restore-confirm').addEventListener('click',async()=>{
      if(!preview||el('maintenance-restore-word').value!=='恢复'||restoreBusy)return;
      el('maintenance-restore-dialog').close('confirm');restoreControls(true);restoreStatus('已确认，正在备份当前数据库并恢复。后台会暂时不可访问，请勿重复操作…');
      try{const data=await restoreApi('/api/maintenance/restore/confirm',{token:preview.token,confirm:'恢复'});await waitForRestore(data.id);}
      catch(error){restoreStatus('请求结果待确认：'+error.message+'；正在检查后台状态，请勿重复提交。');await waitForRestore(null);}
    });
    function renderRows(){
      if(!snapshot)return;
      const search=el('maintenance-search').value.trim().toLowerCase(),category=el('maintenance-category').value;
      const rows=snapshot.tables.filter(r=>(!category||r.category===category)&&`${r.name} ${r.description}`.toLowerCase().includes(search));
      rows.sort((a,b)=>{
        const x=a[sort],y=b[sort];if(x===null||x===undefined)return y===null||y===undefined?0:1;if(y===null||y===undefined)return -1;
        return direction*(typeof x==='number'?x-y:String(x).localeCompare(String(y),'zh-CN'))||a.name.localeCompare(b.name);
      });
      el('maintenance-count').textContent=`${rows.length} / ${snapshot.tables.length} 张`;
      panel.querySelectorAll('[data-column]').forEach(th=>{const active=th.dataset.column===sort;th.setAttribute('aria-sort',active?(direction===1?'ascending':'descending'):'none');th.querySelector('span').textContent=active?(direction===1?' ↑':' ↓'):'';});
      el('maintenance-rows').innerHTML=rows.length?rows.map(r=>`<tr><td><code>${esc(r.name)}</code><small>${esc(r.category)} · ${r.column_count} 列</small></td><td class="maintenance-description">${esc(r.description)}</td><td class="maintenance-numeric">${number(r.rows)}</td><td class="maintenance-numeric">${size(r.table_bytes)}</td><td class="maintenance-numeric">${size(r.index_bytes)}<small>${r.index_count} 个索引</small></td><td class="maintenance-numeric maintenance-total">${size(r.total_bytes)}</td><td class="maintenance-time">${r.rows===0?'暂无数据':esc(date(r.updated_at))}<small>${esc(r.time_basis)}</small></td></tr>`).join(''):'<tr><td colspan="7">没有符合条件的数据表</td></tr>';
    }
    function render(){
      const s=snapshot.summary;
      const parts=[['表数据',s.table_bytes,'tables'],['索引',s.index_bytes,'indexes'],['空闲页',s.free_bytes,'free'],['系统页',s.system_bytes,'system']];
      const latest=s.backups.latest;
      el('maintenance-overview').innerHTML=`<section class="panel maintenance-database"><div class="maintenance-summary"><div><span>数据库文件</span><strong>${size(s.database_bytes)}</strong></div><div><span>空闲页空间</span><strong>${size(s.free_bytes)}</strong></div><div><span>数据表</span><strong>${s.table_count}<small> 张</small></strong></div><div><span>结构版本</span><strong>v${s.schema_version}</strong></div></div>
        <div class="maintenance-space" aria-label="数据库空间分布">${parts.filter(p=>p[1]>0).map(([label,bytes,key])=>`<span class="maintenance-space-${key}" style="width:${bytes/s.database_bytes*100}%" title="${label} ${size(bytes)}"></span>`).join('')}</div>
        <div class="maintenance-space-legend">${parts.map(([label,bytes,key])=>`<span><i class="maintenance-space-${key}"></i>${label} ${size(bytes)}</span>`).join('')}</div>
        <dl class="maintenance-details"><dt>当前数据库</dt><dd><code>${esc(s.database_path)}</code></dd><dt>运行信息</dt><dd>SQLite ${esc(s.sqlite_version)} · ${esc(s.journal_mode)} · 页大小 ${size(s.page_size)}</dd><dt>最近备份</dt><dd>${latest?`${esc(latest.name)} · ${size(latest.bytes)}<small>${esc(date(latest.created_at))} · 备份目录共 ${s.backups.count} 份 / ${size(s.backups.total_bytes)}</small>`:'暂无数据库备份'}</dd></dl></section>`;
      const categories=[...new Set(snapshot.tables.map(r=>r.category))];
      const previous=el('maintenance-category').value;
      el('maintenance-category').innerHTML='<option value="">全部分类</option>'+categories.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('');el('maintenance-category').value=previous;
      el('maintenance-notes').innerHTML=snapshot.notes.map(n=>`<p>${esc(n)}</p>`).join('')+(s.size_method==='unavailable'?'<p>当前 WAL 模式缺少 dbstat 扩展，逐表物理大小暂不可用。</p>':'');
      renderRows();
    }
    async function load(refresh=false){
      if(loading)return;loading=true;el('maintenance-refresh').disabled=true;el('maintenance-compact-open').disabled=true;
      el('maintenance-status').textContent='正在统计本地记录和 SQLite 占用页…';
      try{
        const response=await fetch('/api/maintenance/storage'+(refresh?'?refresh=1':''),{cache:'no-store'}),data=await response.json();
        if(!response.ok)throw new Error(data.error||'读取统计失败');
        snapshot=data;storageDirty=false;render();el('maintenance-status').textContent=`统计时间：${date(data.generated_at)} · 使用“刷新本地统计”更新`;await backups();
      }catch(error){el('maintenance-status').textContent='统计未更新：'+error.message;}
      finally{loading=false;el('maintenance-refresh').disabled=compactBusy;el('maintenance-compact-open').disabled=compactBusy||restoreBusy;}
    }
    el('maintenance-refresh').addEventListener('click',()=>{if(!el('maintenance-collection-panel').hidden)loadCollections();else if(!el('maintenance-database-panel').hidden){loadChecks();load(true);}});
    window.addEventListener('stock-cleanup-complete',()=>{storageDirty=true;unfollowedLoaded=false;if(!panel.hidden)loadActiveTab();});
    el('maintenance-search').addEventListener('input',renderRows);el('maintenance-category').addEventListener('change',renderRows);
    panel.querySelector('thead').addEventListener('click',event=>{const button=event.target.closest('[data-maintenance-sort]');if(!button)return;const key=button.dataset.maintenanceSort;direction=key===sort?-direction:(['rows','table_bytes','index_bytes','total_bytes','updated_at'].includes(key)?-1:1);sort=key;renderRows();});
    let accountRunning=false,collectionBusy=false,collectionTimer=null,collectionTasks=[];
    const operationDetails=new Map();
    const overview=window.initCollectionOverview({root:el('collection-overview-panel'),post:collectionPost,reload:loadCollections,makeEditor(task,rule){
      const source=el('maintenance-collection-list').querySelector(`[data-task="${task.task_key}"] [data-task-schedule]`).closest('details');
      const card=document.createElement('div');card.dataset.task=task.task_key;card.className='collection-task';
      const details=source.cloneNode(true);details.open=true;card.append(details);
      for(const node of card.querySelectorAll('[id]')){const previous=node.id;node.id='overview-'+previous;for(const label of card.querySelectorAll('[aria-controls]'))if(label.getAttribute('aria-controls')===previous)label.setAttribute('aria-controls',node.id);}
      if(task.task_key==='stocks')editStockRule(card,rule.schedule_id);else editPublicRule(card,rule.schedule_id);
      return card;
    }});
    const collectionTabs=[el('collection-settings-tab'),el('collection-overview-tab')];
    collectionTabs.forEach((tab,index)=>{
      tab.addEventListener('click',()=>{collectionTabs.forEach(item=>{const active=item===tab;item.setAttribute('aria-selected',String(active));item.tabIndex=active?0:-1;el(item.getAttribute('aria-controls')).hidden=!active;});});
      tab.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?1:1-index;collectionTabs[next].focus();collectionTabs[next].click();});
    });

    const collectionVisible=()=>!panel.hidden&&!el('maintenance-collection-panel').hidden&&!document.hidden;
    const heatOptions=(field,options,selected=[])=>options.map(([value,label])=>
      `<label><input type="checkbox" name="${field}" value="${esc(String(value))}" ${selected.includes(value)?'checked':''}>${esc(label)}</label>`
    ).join('')||'暂无可选项';
    function heatFields(task, scheduled=false) {
      const saved=task.schedule.params;
      const budget=task.sentiment?.default_budget??1000;
      const batchSize=task.sentiment?.default_batch_size??16;
      const maxBatchSize=task.sentiment?.max_batch_size??64;
      function menu(title,field,options,selected=[]) {
        return `<details class="collection-provider-menu heat-picker" data-provider-menu>
          <summary><span>${title}（可多选）</span><strong data-provider-selection>请选择</strong></summary>
          <div class="collection-provider-options" data-heat-options="${field}">${heatOptions(field,options,selected)}</div></details>`;
      }
      const stocks=task.candidates.map(s=>[s.code,s.code+' '+(s.name||'')]);
      const groups=task.groups.map(g=>[g.id,g.name]);
      return menu('关注股','heatCode',stocks,saved.codes)
        + menu('分组','heatGroup',groups,saved.groups)
        + `<div class="heat-ai-settings" data-heat-ai-settings>
          <label class="heat-ai-toggle"><input type="checkbox" name="heatSentiment" ${scheduled&&saved.sentiment?'checked':''}>启用 AI 逐帖分类</label>
          <label data-heat-ai-budget hidden>AI 每日预算（帖）<input type="number" name="heatSentimentBudget"
            min="1" max="${task.sentiment?.max_budget??10000}" value="${scheduled?saved.sentiment_budget??budget:budget}" required disabled>
          </label><label data-heat-ai-batch hidden>每批最多（帖）<input type="number" name="heatSentimentBatchSize"
            min="1" max="${maxBatchSize}" value="${scheduled?saved.sentiment_batch_size??batchSize:batchSize}" required disabled>
          </label>
          <div class="heat-ai-scope" data-heat-ai-scope hidden>${menu('AI 关注股','heatSentimentCode',[])}
            ${menu('AI 分组','heatSentimentGroup',[])}<div data-heat-ai-retained hidden></div></div></div>`
        + (scheduled?'':`<div class="heat-ai-scope" data-heat-backfill-dates hidden>
            <label>起始归属日<input type="date" name="heatBackfillStart" disabled></label>
            <label>截止归属日<input type="date" name="heatBackfillEnd" disabled></label>
            <label class="heat-ai-toggle"><input type="checkbox" name="heatBackfillLinks" disabled>仅补已分析旧帖的链接和作者</label>
            <p>留空时补最近 14 个闭合窗口。</p></div>`)
        + '<div data-heat-preview><output></output><details hidden><summary>查看名单</summary><div></div></details><output data-heat-ai-preview hidden></output><button type="button" data-heat-ai-clear hidden>清除超出采集范围的 AI 选择</button></div>';
    }
    function heatPreview(form,task,persisted) {
      const selection=new FormData(form),codes=new Set(selection.getAll('heatCode'));
      const groups=selection.getAll('heatGroup');
      for(const group of task.groups)if(groups.includes(String(group.id)))group.codes.forEach(code=>codes.add(code));
      const ai=form.querySelector('[data-heat-ai-settings]'), mode=form.elements.mode?.value;
      const backfill=mode==='sentiment_backfill';
      const toggle=form.elements.heatSentiment;
      if(backfill&&ai.dataset.previousToggle===undefined){
        ai.dataset.previousToggle=String(toggle.checked);
        toggle.checked=true;
      }else if(!backfill&&ai.dataset.previousToggle!==undefined){
        toggle.checked=ai.dataset.previousToggle==='true';
        delete ai.dataset.previousToggle;
      }
      ai.hidden=mode==='check'||Boolean(backfill&&form.elements.heatBackfillLinks?.checked);
      toggle.disabled=ai.hidden||backfill;
      const dateFields=form.querySelector('[data-heat-backfill-dates]');
      if(dateFields){
        dateFields.hidden=!backfill;
        for(const input of dateFields.querySelectorAll('input'))input.disabled=!backfill;
      }
      const configured=!ai.hidden&&toggle.checked;
      ai.querySelector('[data-heat-ai-budget]').hidden=!configured;
      ai.querySelector('[data-heat-ai-batch]').hidden=!configured;
      ai.querySelector('[data-heat-ai-scope]').hidden=!configured;
      form.elements.heatSentimentBudget.disabled=!configured;
      form.elements.heatSentimentBatchSize.disabled=!configured;
      const retained=ai.querySelector('[data-heat-ai-retained]');
      const selected=(field,stored)=>persisted?persisted[stored]||[]:
        [...ai.querySelectorAll(`[name=${field}]:checked,[data-heat-ai-retained] [name=${field}]`)]
          .map(input=>stored==='sentiment_groups'?Number(input.value):input.value);
      const selectedCodes=selected('heatSentimentCode','sentiment_codes');
      const selectedGroups=selected('heatSentimentGroup','sentiment_groups');
      const candidateNames=new Map(task.candidates.map(stock=>[stock.code,stock.name]));
      const stockChoices=[...codes].sort().map(code=>[code,code+' '+(candidateNames.get(code)||'')]);
      const groupChoices=task.groups.filter(group=>groups.includes(String(group.id))).map(group=>[group.id,group.name]);
      const outside=[];
      for(const [field,choices,checked] of [['heatSentimentCode',stockChoices,selectedCodes],['heatSentimentGroup',groupChoices,selectedGroups]]){
        const box=ai.querySelector(`[data-heat-options=${field}]`),signature=JSON.stringify(choices);
        if(persisted||box.dataset.choices!==signature){
          box.innerHTML=heatOptions(field,choices,checked);
          box.dataset.choices=signature;
        }
        const available=new Set(choices.map(([value])=>value));
        for(const value of checked)if(!available.has(value))outside.push([field,value]);
      }
      // Keep explicit filters when their source is removed, since an empty filter means all.
      retained.innerHTML=outside.map(([field,value])=>`<input type="hidden" name="${field}" value="${esc(String(value))}">`).join('');
      for(const input of ai.querySelectorAll('[data-heat-ai-scope] input'))input.disabled=!configured;
      for(const menu of form.querySelectorAll('.heat-picker')){
        const n=menu.querySelectorAll('input:checked').length;
        menu.querySelector('[data-provider-selection]').textContent=n?'已选 '+n+' 项':'请选择';
      }
      const stocks=task.candidates.filter(s=>codes.has(s.code)), preview=form.querySelector('[data-heat-preview]');
      preview.querySelector('output').textContent=codes.size?`关注 ${codes.size} 只，首次建档 ${stocks.filter(s=>s.new).length} 只`:'未选关注股，仅采集热榜前三';
      const details=preview.querySelector('details');
      details.hidden=!codes.size;
      details.querySelector('div').textContent=stocks.map(s=>[s.name,s.code].filter(Boolean).join(' ')).join('、');
      const aiPreview=preview.querySelector('[data-heat-ai-preview]');
      aiPreview.hidden=!configured;
      const aiCodes=new Set(selectedCodes);
      const restricted=aiCodes.size>0||selectedGroups.length>0;
      for(const group of task.groups)if(selectedGroups.includes(group.id))group.codes.forEach(code=>aiCodes.add(code));
      const effective=restricted?stocks.filter(stock=>aiCodes.has(stock.code)):stocks;
      aiPreview.textContent=restricted
        ? 'AI 分类 '+effective.length+' 只'+(effective.length?' · '+effective.map(stock=>stock.name||stock.code).join('、'):' · 与采集名单无交集')
        : 'AI 分类范围 · 全部采集关注股（'+effective.length+' 只）';
      preview.querySelector('[data-heat-ai-clear]').hidden=!configured||!outside.length;
    }
    const providerNames={xueqiu:'雪球',sina:'新浪财经',tencent:'腾讯行情',baidu:'百度股市通',cninfo:'巨潮资讯',hkexnews:'港交所披露易',stockanalysis:'Stock Analysis',csindex:'中证指数',legu:'乐咕乐股',sws:'申万宏源',eastmoney:'东方财富',sse:'上海航运交易所 / 航运研究所',sse_fund:'上海证券交易所',szse_fund:'深圳证券交易所',mot:'交通运输部'};
    const progressMarkup='<div class="index-progress-details" role="status" aria-live="polite"><p data-progress-summary></p><ul data-progress-sources></ul></div>';
    const modeNames={check:'仅检查登录和榜单',window:'仅采集所选股的最近闭合窗口',sentiment_backfill:'补历史倾向',run_day:'仅运行日（不补历史）',missing:'补缺（仅缺失公司）',resume:'继续失败部分',incremental:'增量更新／原范围续跑',review:'修订核对',full:'历史初始化／恢复全量',audit:'覆盖核查',backfill:'指定范围回填'};
    function providerMenu(task,selected,title){
      return `<details class="collection-provider-menu" data-provider-menu><summary><span>${title}</span><strong data-provider-selection>已选 ${selected.length} / ${task.providers.length} 项</strong></summary><div class="collection-provider-options">${task.providers.map(provider=>`<label><input type="checkbox" name="provider" value="${provider}" ${selected.includes(provider)?'checked':''}>${esc(providerNames[provider]||provider)} <small>${esc(provider)}</small></label>`).join('')}</div></details>`;
    }
    function recentTargets(task){
      const local=Object.fromEntries(new Intl.DateTimeFormat('en',{timeZone:'Asia/Shanghai',year:'numeric',month:'numeric'}).formatToParts(new Date()).map(part=>[part.type,part.value]));
      const latest=Number(local.year)*4+Math.floor((Number(local.month)-1)/3)-1;
      return Array.from({length:4},(_,offset)=>{const n=latest-offset,year=Math.floor(n/4),q=n%4+1;return task.action==='financial_period'?`${year}-${['03-31','06-30','09-30','12-31'][q-1]}`:`${year}Q${q}`;});
    }
    function targetPicker(task,value,kind){
      const choices=recentTargets(task),custom=!choices.includes(value),id=`${task.task_key}-${kind}-target`;
      return `<label>${task.action==='financial_period'?'报告期':'季度'}<select data-target-preset aria-controls="${id}">${choices.map(target=>`<option value="${target}" ${target===value?'selected':''}>${target}</option>`).join('')}<option value="custom" ${custom?'selected':''}>手动输入…</option></select></label><label class="collection-target-custom" ${custom?'':'hidden'}>手填${task.action==='financial_period'?'报告期 YYYY-MM-DD':'季度 YYYYQn'}<input id="${id}" name="target" value="${esc(value)}" required></label>`;
    }
    const rateFields={interval:'完成后间隔（秒）',jitter:'随机追加等待上限（秒）',window_requests:'60秒最多请求数',rest_every:'每完成多少次休息',rest_min:'休息最短（秒）',rest_max:'休息最长（秒）',max_concurrency:'同源最大并发'};
    const rateBounds={interval:[1,3600],jitter:[0,600],window_requests:[1,60],rest_every:[1,1000],rest_min:[0,3600],rest_max:[0,3600],max_concurrency:[1,2]};
    function rateSettings(task){
      if(task.fixed_pacing)return '';
      if(task.manual_only)return '<details data-task-rates><summary>限速设置</summary><p>本地资料导入不产生网络请求，无需设置限速。</p></details>';
      if(!task.rate_limits)return '<details data-task-rates><summary>限速设置</summary><p>新功能需在后台重启后使用。</p></details>';
      return `<details data-task-rates><summary>限速设置</summary><p>按任务和提供方保存，手动与自动采集共用。保存不会启动采集或清空已有预算，下一次任务生效；有任务运行时请待结束后保存。同一来源仍跨任务、进程和重启共享锁、预算及冷却。并发为上限，串行分页不会因此并行。</p>${task.rate_limits.map(rate=>`<form data-task-rate-form data-rate-provider="${esc(rate.provider)}"><h4>${esc(providerNames[rate.provider]||rate.provider)}</h4><p data-rate-saved></p><div class="collection-fields"><label>配置模板<select data-rate-preset aria-label="${esc(providerNames[rate.provider]||rate.provider)}限速模板"><option value="current">当前参数</option><option value="default">默认</option>${rate.faster?'<option value="faster">较快</option>':''}<option value="custom">手动调整</option></select></label>${Object.entries(rateFields).map(([name,label])=>`<label>${label}<input type="number" name="${name}" min="${rateBounds[name][0]}" max="${name==='max_concurrency'?rate.max_concurrency:rateBounds[name][1]}" step="${['interval','jitter','rest_min','rest_max'].includes(name)?'any':'1'}" value="${rate.current[name]}" required></label>`).join('')}<button type="submit">保存限速设置</button></div><p>滚动窗口固定60秒；拒绝后立即停止，${rate.provider==='xueqiu'?'冷却5分钟，重复拒绝不翻倍，遵守更长的 Retry-After。每次请求只尝试1次，不自动重试。':`冷却至少1小时并遵守更长 Retry-After；最多${rate.max_attempts}次尝试，重试仍等待60／120秒。`}支持同源并发上限：${rate.max_concurrency}。</p><p data-rate-status role="status" aria-live="polite"></p></form>`).join('')}</details>`;
    }
    function updateRateForms(card,task){
      for(const rate of task.rate_limits||[]){
        const form=card.querySelector(`[data-rate-provider="${rate.provider}"]`);if(!form)continue;
        form.querySelector('[data-rate-saved]').textContent=rate.updated_at?`当前已保存参数 · 更新时间 ${date(rate.updated_at)}`:'当前使用采集器原有参数（尚未自定义）';
        if(!form.dataset.dirty){for(const name of Object.keys(rateFields))form.elements[name].value=rate.current[name];form.querySelector('[data-rate-preset]').value='current';}
        form.querySelector('button[type=submit]').disabled=collectionTasks.some(other=>other.running);
      }
    }
    function taskConflict(left,right) {
      if (!right) return false;
      if (left.task_key==='stocks'||right.task_key==='stocks') return left.task_key===right.task_key;
      return Boolean(left.action)===Boolean(right.action);
    }
    function stockFields(task, scheduled=false) {
      return `<label>股票分组<select name="group_id" ${scheduled?'data-stock-schedule-group':''}><option value="">${scheduled?'请选择分组':'指定股票代码'}</option>${task.groups.map(group=>`<option value="${group.id}">${esc(group.name)}（${group.member_count??0}只）</option>`).join('')}</select></label>${scheduled?'<label><input type="checkbox" name="include_hk">纳入分组内港股</label>':'<label>指定股票（逗号或空格分隔）<input name="codes" placeholder="601919 01919"></label>'}
        <fieldset><legend>刷新数据（公告核验、估值需要已有财务报告期）</legend>${Object.entries(task.datasets).map(([value,label])=>`<label><input type="checkbox" name="dataset" value="${value}" checked>${esc(label)}</label>`).join('')}</fieldset>`;
    }
    function etfFields(task, params={}) {
      return `<div class="collection-fields" data-etf-fields><label>指定 ETF 代码（逗号或空格分隔）<input name="codes" value="${esc((params.codes||[]).join(' '))}" placeholder="510300 159938"></label>
        <fieldset><legend>采集数据</legend>${Object.entries(task.datasets).map(([value,label])=>`<label><input type="checkbox" name="dataset" value="${value}" ${!params.datasets||params.datasets.includes(value)?'checked':''}>${esc(label)}</label>`).join('')}</fieldset></div>`;
    }
    const frequencyNames={daily:'每日',weekly:'每周',monthly:'每月',financial_season:'财报季'};
    function seasonFields(rule={}) {
      return `<label data-season-field ${rule.frequency==='financial_season'?'':'hidden'}>截止日前天数<input name="days_before" type="number" min="0" max="90" required value="${rule.days_before??30}"></label><label data-season-field ${rule.frequency==='financial_season'?'':'hidden'}>截止日后天数<input name="days_after" type="number" min="0" max="90" required value="${rule.days_after??7}"></label><span data-season-field ${rule.frequency==='financial_season'?'':'hidden'}>每年4月30日、8月31日、10月31日前后，窗口内每日检查。</span>`;
    }
    function seasonLabel(rule) {
      return `财报季（提前${rule.days_before??30}天／延后${rule.days_after??7}天）`;
    }
    const weekNames=['一','二','三','四','五','六','日'];
    function scheduleChoices(rule={},key) {
      const selected=rule.weekdays||[rule.weekday??0];
      return `<label data-daily-mode>每日范围<select name="daily_mode"><option value="calendar" ${(!rule.daily_mode||rule.daily_mode==='calendar')?'selected':''}>日历日每天</option>${['trading_calendar','xueqiu_heat'].includes(key)?'':`<option value="weekdays" ${rule.daily_mode==='weekdays'?'selected':''}>工作日（周一至周五）</option><option value="trading" ${rule.daily_mode==='trading'?'selected':''}>沪深交易日</option>`}</select></label><fieldset data-weekdays><legend>星期</legend>${weekNames.map((name,i)=>`<label><input type="checkbox" name="weekdays" value="${i}" ${selected.includes(i)?'checked':''}>周${name}</label>`).join('')}</fieldset>`;
    }
    function fillScheduleChoices(form,rule={}) {
      form.elements.daily_mode.value=rule.daily_mode||'calendar';
      const selected=rule.weekdays||[rule.weekday??0];
      for(const input of form.querySelectorAll('[name=weekdays]'))input.checked=selected.includes(Number(input.value));
    }
    function frequencyLabel(rule) {
      if(rule.frequency==='weekly')return '每周'+(rule.weekdays||[rule.weekday??0]).map(i=>weekNames[i]).join('、');
      if(rule.frequency==='daily')return rule.daily_mode==='trading'?'沪深交易日':rule.daily_mode==='weekdays'?'工作日（周一至周五）':'日历日每天';
      return rule.frequency==='financial_season'?seasonLabel(rule):frequencyNames[rule.frequency];
    }
    function updateScheduleFrequency(form) {
      const frequency=form.elements.frequency.value;
      for(const field of form.querySelectorAll('[data-season-field]'))field.hidden=frequency!=='financial_season';
      form.querySelector('[data-daily-mode]').hidden=frequency!=='daily';
      form.elements.daily_mode.disabled=frequency!=='daily';
      const weekdays=form.querySelector('[data-weekdays]');weekdays.hidden=frequency!=='weekly';
      for(const input of weekdays.querySelectorAll('input'))input.disabled=frequency!=='weekly';
      for(const name of ['day','window_start','window_end']) {
        const input=form.elements[name];
        if(input) {
          const hidden=frequency!=='monthly'||(form.closest('[data-task]')?.dataset.task==='etfs'&&name.startsWith('window_'));
          input.closest('label').hidden=hidden;input.disabled=hidden;
        }
      }
      for(const name of ['days_before','days_after'])form.elements[name].disabled=frequency!=='financial_season';
    }
    function stockRuleLabel(task,rule) {
      return `${rule.group_name} · ${rule.params.datasets.map(key=>task.datasets[key]).join('、')} · ${frequencyLabel(rule.rule)} ${rule.local_time}`;
    }
    function stockScheduleForm(task) {
      return `<details data-stock-schedules><summary>分组自动检查</summary><form data-task-schedule>
        <div class="collection-fields"><label>日程规则<select name="schedule_key" data-stock-rule-select><option value="">新增规则</option>${task.rules.map(rule=>`<option value="${esc(rule.task_key)}">${esc(stockRuleLabel(task,rule))}</option>`).join('')}</select></label>${stockFields(task,true)}</div>
        <p>同一分组可添加多条规则，分别选择数据和刷新时间，例如财务每月、其他数据每天。保存不立即采集；关闭或删除只停止后续调度，已运行任务和历史保留。</p>
        <div class="collection-fields"><label><input name="enabled" type="checkbox">启用自动检查</label><label>北京时间<input name="local_time" type="time" value="18:00" required></label>
        <label>频率<select name="frequency" data-stock-frequency data-schedule-frequency>${Object.entries(frequencyNames).map(([value,label])=>`<option value="${value}">${label}</option>`).join('')}</select></label>
        ${scheduleChoices()}
        <label data-stock-monthday hidden>月检查日（短月按月末）<input name="day" type="number" min="1" max="31" value="1"></label>
        ${seasonFields()}
        <button type="submit">保存规则</button></div><p data-stock-rule-edit-status>正在新增规则。</p>
      </form></details>`;
    }
    function editStockRule(card,key) {
      const task=collectionTasks.find(task=>task.task_key==='stocks'),form=card.querySelector('[data-task-schedule]');
      const saved=task.rules.find(rule=>rule.task_key===key);
      form.elements.schedule_key.value=saved?.task_key||'';
      if(saved)form.elements.group_id.value=String(saved.params.group_id);
      form.elements.include_hk.checked=Boolean(saved?.params.include_hk);
      form.elements.enabled.checked=Boolean(saved?.enabled);
      form.elements.local_time.value=saved?.local_time||'18:00';
      form.elements.frequency.value=saved?.rule.frequency||'daily';
      fillScheduleChoices(form,saved?.rule);
      form.elements.day.value=saved?.rule.day||1;
      form.elements.days_before.value=saved?.rule.days_before??30;
      form.elements.days_after.value=saved?.rule.days_after??7;
      for(const input of form.querySelectorAll('[name=dataset]'))input.checked=!saved||saved.params.datasets.includes(input.value);
      form.querySelector('[data-stock-rule-edit-status]').textContent=saved?'正在编辑已保存规则。':'正在新增规则；不会覆盖已保存的其他规则。';
      updateScheduleFrequency(form);card.querySelector('[data-stock-schedules]').open=true;
    }
    const taskNotes={
      shipping_monthly:'同一次采集自动处理 HTML 表格和图片，校验后发布月度指数及已披露的吞吐量。不确定的图片保留缺口，可在下方人工核验补正。',
      market_financial:'补缺用于该期已普通采集之后：只请求本地已知A股范围的接口缺行，不重抓已有公司、不补字段空值；普通采集和修订核对保持原行为。补缺仅手动运行。',
      sovereign_yields:'本入口独立采集东方财富中美国债收益率。旧联合运行历史见指数采集，以下仅列国债独立运行。',
      indices:'本入口只采集所选指数来源；国债使用独立入口。所有批量采集统一在此管理。',
      trading_calendar:'按日历日独立检查。距末个交易日 45 天内或缺少日历时查询新浪，手动复核可强制联网。',
      etf_pcf:'首批 18 只主动 ETF，沪市历史仅可复用已有归档。建议交易日早间采集。',
      etf_shares:'全市场份额默认上个交易日，深市精确列表仅最新。',
      daily_snapshot:'按交易日采集全市场收盘快照，16 点前默认上个交易日。'
    };
    function renderTaskIntro(card,task,latest){
      const execution=task.task_key==='xueqiu_heat'&&latest?window.CollectionProgress.statusLabel(latest)
        : task.running?'运行中':window.CollectionProgress.statusLabel(latest);
      card.querySelector('[data-task-status]').innerHTML=
        `<strong>${esc(execution)}</strong> · 最近检查 ${esc(date(task.last_check))} · 最近执行成功 ${esc(date(task.last_success))}`;
      const coverage=({unknown:'未知',partial:'部分',complete:'完整（仅分段）',empty:'来源为空'})[task.coverage]||task.coverage;
      const notes=[
        `<p>最近分段覆盖：${esc(coverage)}。${esc(task.coverage_note||'仅最近运行的分段诊断；全历史及逐字段覆盖未知')}。${task.batches.length?`最近运行有 ${task.batches.length} 个分段。`:''}</p>`,
        `<p>自动检查${task.schedule.enabled?'已开启':'已关闭'} · 下次检查 ${esc(date(task.schedule.next_check))}</p>`
      ];
      for(const row of task.cooldowns)if(row.cooldown_until)notes.push(`<p>来源 ${esc(row.source_system)} 冷却截止 ${esc(date(row.cooldown_until))} · ${esc(row.reason)}</p>`);
      if(latest?.error)notes.push(`<p class="collection-error">${esc(latest.error)}</p>`);
      if(['xueqiu_heat','etfs','etf_pcf','etf_shares','daily_snapshot','trading_calendar'].includes(task.task_key)&&latest?.result.message&&latest.result.message!=='complete'){
        notes.push(`<p>${esc(latest.result.message)}</p>`);
      }
      for(const channel of latest?.result?.channels||[])if(channel.missing_routes?.length){
        notes.push(`<p>${esc(channel.index)}：来源本期未提供 ${channel.missing_routes.length} 条分航线（${esc(channel.missing_routes.join('、'))}）；已公布数据正常记录。</p>`);
      }
      if(task.task_key==='xueqiu_heat'){
        const session=task.account?'':task.session_present?'专用配置已找到，登录状态需手动检查。':'专用配置尚未找到。';
        const snapshot=task.snapshot?` 最近${task.snapshot.official?'正式榜单':'非正式快照'} ${date(task.snapshot.obtained_at)}`:'';
        notes.push(`<p>北京时间每日 07:00 截止，首次关注回溯可见历史。定时设置可单独保存名单。${esc(session+snapshot)}</p>`);
        notes.push('<p>AI 关注股和分组都留空时，分类范围为本轮全部采集关注股。指定时只分类与采集名单重叠的股票。增量更新补齐最近三个闭合窗口，修订核对处理最近一个窗口，已有分类会复用。AI 每日预算按所有提交量合计，重试计入，北京时间 07:00 重置。每批默认 16 条，最高 64 条，正文和引用合计最多 128 KB。</p>');
      }
      const note=taskNotes[task.task_key];
      if(note)notes.push(`<p>${esc(note)}</p>`);
      if(task.task_key.startsWith('shipping_'))notes.push('<p>各类数据独立保留运行记录与定时设置。</p>');
      if(task.manual_only)notes.push('<p>仅手动运行。</p>');
      if(!task.supports_cancel)notes.push('<p>暂不提供用户停止；失败后可按原范围续跑。</p>');
      if(task.fixed_pacing)notes.push('<p>腾讯按公共保守限速串行采集。</p>');
      card.querySelector('[data-task-description]').innerHTML=notes.join('');
    }
    function taskForm(task){
      const key=task.task_key,schedule=(task.rules||[]).find(saved=>saved.schedule_id===task.schedule.schedule_id)||task.schedule,rule=schedule.rule;
      const target=task.action?recentTargets(task)[0]:null;
      const shipping=key.startsWith('shipping_');
      return `<article class="${shipping?'collection-dataset':'panel collection-task'}" data-task="${key}"><h3>${key==='shipping_image_review'?'人工核验补正':esc(task.name)} <small>${esc(task.group)} · ${esc(task.providers.map(provider=>providerNames[provider]||provider).join(' / '))}</small></h3>
        <p data-task-status></p>
        <form data-task-run><h4>手动采集</h4><div class="collection-fields"><label>模式<select name="mode">${task.modes.map(mode=>`<option value="${mode}">${esc(key==='etfs'?{incremental:'增量更新',full:'全量复核',resume:'按原范围续跑'}[mode]:modeNames[mode])}</option>`).join('')}</select></label>
        ${key==='etfs'?`${etfFields(task)}<label data-etf-resume hidden>原运行引用（可选）<input name="operation_ref" placeholder="留空续跑最近有待处理分段的运行"></label><label data-etf-announcement hidden>正式分红公告 PDF（单只 ETF，仅选历史分红）<input type="url" name="announcement_url" placeholder="交易所或巨潮公告链接" disabled></label>`:''}
        ${key==='xueqiu_heat'?heatFields(task):''}
        ${key==='stocks'?stockFields(task):''}${task.action?targetPicker(task,target,'manual'):''}${task.manual_only&&!task.no_file?'<label>本地文件路径<input name="file" required placeholder="Excel原件或已核验JSON"></label>':''}
        ${key==='etf_shares'?'<label>仅回填深市历史份额（可选）<input name="sz_codes" placeholder="填深市 ETF 代码及起止日，留空全市场"></label>':''}
        ${['indices','shipping_monthly','etf_pcf','etf_shares','daily_snapshot'].includes(key)?`${key==='indices'?providerMenu(task,task.providers,'提供方'):''}<label>起始日（可选）<input type="date" name="start"></label><label>结束日（可选）<input type="date" name="end"></label>`:''}
        ${key==='stocks'?'<div class="stock-run-actions">':''}<button type="submit">运行所选范围…</button>${task.supports_cancel?'<button type="button" data-task-cancel>请求停止</button>':''}${key==='stocks'?'</div>':''}</div></form>
        ${key==='stocks'?stockScheduleForm(task):task.manual_only?'':`<details><summary>${key==='stocks'?'分组自动检查（选择分组编辑）':`自动检查：${schedule.enabled?'已开启':'已关闭'} · 北京时间 ${esc(schedule.local_time)}`}</summary><form data-task-schedule>
        <label>日程规则<select name="schedule_key" data-public-rule-select><option value="">新增规则</option>${(task.rules||[]).map(saved=>`<option value="${esc(saved.schedule_id)}" ${saved.schedule_id===schedule.schedule_id?'selected':''}>${esc(publicRuleLabel(task,saved))}</option>`).join('')}</select></label><button type="button" data-public-rule-delete>删除所选规则</button>
        <p>检查频率不等于数据频率。后台服务运行时自动检查，关闭网页不影响。服务晚启动时补做最近一次到期检查，多次漏跑合并为一次；例如18:00到期，次日09:00启动会补查前一次。首次保存启用从下一个计划时间开始，不立即采集。关闭仅阻止新调度，已运行任务继续。仅运行日按计划时点选择目标交易日，休市向前取，已有数据跳过。财务目标按所填范围检查。</p><div class="collection-fields">
        ${key==='xueqiu_heat'?heatFields(task,true):''}
        <label><input name="enabled" type="checkbox" ${key!=='stocks'&&schedule.enabled?'checked':''}>启用自动检查</label><label>北京时间<input name="local_time" type="time" value="${esc(schedule.local_time)}" ${key==='xueqiu_heat'?'readonly':''} required></label>
        <label>频率<select name="frequency" data-schedule-frequency>${Object.entries(frequencyNames).filter(([value])=>['trading_calendar','xueqiu_heat'].includes(key)?value==='daily':!['etfs','etf_pcf','etf_shares','daily_snapshot'].includes(key)||value!=='financial_season').map(([value,label])=>`<option value="${value}" ${rule.frequency===value?'selected':''}>${label}</option>`).join('')}</select></label>
        ${scheduleChoices(rule,key)}
        <label>月检查日（短月按月末）<input name="day" type="number" min="1" max="31" value="${rule.day||1}"></label>
        <label>月发布窗口起日（可选）<input name="window_start" type="number" min="1" max="31" value="${rule.window?.[0]||''}"></label><label>止日<input name="window_end" type="number" min="1" max="31" value="${rule.window?.[1]||''}"></label>
        ${seasonFields(rule)}
        ${task.modes.includes('run_day')?`<label>采集模式<select name="mode"><option value="incremental">增量更新</option><option value="run_day" ${schedule.params.mode==='run_day'?'selected':''}>仅运行日（不补历史）</option></select></label>`:''}
        ${task.action?targetPicker(task,schedule.params.target||target,'schedule'):''}
        ${key==='indices'?`${providerMenu(task,schedule.params.providers||task.providers,'自动检查来源')}`:''}
        ${key==='etfs'?etfFields(task,schedule.params):''}
        <button type="submit">保存定时设置</button></div></form></details>`}${key==='stocks'?'<div data-stock-rules></div>':''}<details><summary>进度、最近20次运行及来源证据</summary><div data-task-history></div></details>${rateSettings(task)}
        <details class="collection-explanation"><summary>说明</summary><div data-task-description></div></details></article>`;
    }
    function shippingModule(list){
      let module=list.querySelector('[data-shipping-module]');if(module)return module;
      const selected=collectionTasks.find(task=>task.task_key.startsWith('shipping_')&&task.running)?.task_key||'shipping_monthly';
      const view=['shipping_monthly','shipping_weekly','shipping_research_import','shipping_route_backfill'].includes(selected)?selected:'shipping_monthly';
      list.insertAdjacentHTML('beforeend',`<article class="panel collection-task" data-shipping-module><h3>航运采集</h3><p data-shipping-status></p><div class="collection-fields"><label>采集数据<select data-shipping-select aria-label="航运采集数据">${[['shipping_monthly','官方月度指数与吞吐量（含图片）'],['shipping_weekly','CCFI / SCFI 周度'],['shipping_research_import','既有研究资料导入'],['shipping_route_backfill','既有财报航线明细回填']].map(([key,label])=>`<option value="${key}" ${view===key?'selected':''}>${label}</option>`).join('')}</select></label></div><div data-shipping-view="shipping_monthly" ${view==='shipping_monthly'?'':'hidden'}><div data-shipping-slot="shipping_monthly"></div><details data-shipping-correction><summary>图片识别待核验时：人工核验补正及历史记录</summary><p>常规图片随月度数据自动解析。仅自动校验未通过时，使用与原图片配对的已核验 JSON 补正。</p><div data-shipping-slot="shipping_image_review"></div></details></div><div data-shipping-view="shipping_weekly" ${view==='shipping_weekly'?'':'hidden'} data-shipping-slot="shipping_weekly"></div><div data-shipping-view="shipping_research_import" ${view==='shipping_research_import'?'':'hidden'} data-shipping-slot="shipping_research_import"></div><div data-shipping-view="shipping_route_backfill" ${view==='shipping_route_backfill'?'':'hidden'} data-shipping-slot="shipping_route_backfill"></div></article>`);
      return list.querySelector('[data-shipping-module]');
    }
    function publicRuleLabel(task,rule){
      const frequency=rule.rule.frequency,when=frequency==='monthly'?`每月${rule.rule.day}日`:frequencyLabel(rule.rule);
      const topic=task.task_key==='etfs'?`${(rule.params.codes||[]).join('、')} · ${(rule.params.datasets||[]).map(name=>task.datasets[name]).join('、')}`:
        rule.params.target||(rule.params.providers||[]).map(provider=>providerNames[provider]||provider).join('、')||task.name;
      const ai=task.task_key==='xueqiu_heat'?(rule.params.sentiment?' · AI 已启用':' · AI 已关闭'):'';
      return `${topic} · ${when} ${rule.local_time}${task.modes.includes('run_day')?' · '+(rule.params.mode==='run_day'?'仅运行日':'增量更新'):''} · ${rule.enabled?'已启用':'已关闭'}${ai}`;
    }
    const scheduleSnapshot=saved=>JSON.stringify(saved?[saved.schedule_id,saved.enabled,saved.local_time,saved.rule,saved.params]:null);
    function editPublicRule(card,identity,persisted=null){
      const task=collectionTasks.find(task=>task.task_key===card.dataset.task),form=card.querySelector('[data-task-schedule]');
      const saved=persisted||(task.rules||[]).find(rule=>rule.schedule_id===identity),rule=saved?.rule||{frequency:'daily'};
      if(saved&&![...form.elements.schedule_key.options].some(option=>option.value===saved.schedule_id)){
        form.elements.schedule_key.add(new Option(publicRuleLabel(task,saved),saved.schedule_id));
      }
      form.elements.schedule_key.value=saved?.schedule_id||'';
      if(form.elements.mode) form.elements.mode.value=saved?.params.mode||'incremental';
      form.querySelector('[data-public-rule-delete]').disabled=!saved;
      form.elements.enabled.checked=Boolean(saved?.enabled);form.elements.local_time.value=saved?.local_time||(task.task_key==='xueqiu_heat'?'07:00':'18:00');
      if(task.task_key==='xueqiu_heat'){
        for(const [field,param,numeric] of [['heatCode','codes',false],['heatGroup','groups',true]]){
          for(const input of form.querySelectorAll(`[name=${field}]`)){
            input.checked=!!saved?.params[param]?.includes(numeric?Number(input.value):input.value);
          }
        }
        form.elements.heatSentiment.checked=Boolean(saved?.params.sentiment);
        form.elements.heatSentimentBudget.value=saved?.params.sentiment_budget??task.sentiment?.default_budget??1000;
        form.elements.heatSentimentBatchSize.value=saved?.params.sentiment_batch_size??task.sentiment?.default_batch_size??16;
        form.dataset.ruleSnapshot=scheduleSnapshot(saved);
        delete form.dataset.ruleDirty;
        heatPreview(form,task,saved?.params||{});
      }
      form.elements.frequency.value=rule.frequency;fillScheduleChoices(form,rule);form.elements.day.value=rule.day||1;
      form.elements.days_before.value=rule.days_before??30;form.elements.days_after.value=rule.days_after??7;
      form.elements.window_start.value=rule.window?.[0]||'';form.elements.window_end.value=rule.window?.[1]||'';
      if(form.elements.target){form.elements.target.value=saved?.params.target||'';const preset=form.querySelector('[data-target-preset]');preset.value=[...preset.options].some(o=>o.value===form.elements.target.value)?form.elements.target.value:'custom';form.elements.target.closest('label').hidden=preset.value!=='custom';}
      for(const input of form.querySelectorAll('input[name=provider]'))input.checked=(saved?.params.providers||task.providers).includes(input.value);
      if(task.task_key==='etfs'){
        form.elements.codes.value=(saved?.params.codes||[]).join(' ');
        for(const input of form.querySelectorAll('input[name=dataset]'))input.checked=!saved||saved.params.datasets.includes(input.value);
      }
      updateScheduleFrequency(form);
    }
    function renderCollections(accountSession,accountBusy){
      const list=el('maintenance-collection-list');
      const shipping=collectionTasks.filter(task=>task.task_key.startsWith('shipping_'));
      if(shipping.length){
        const status=shippingModule(list).querySelector('[data-shipping-status]');
        const running=shipping.filter(task=>task.running);
        status.hidden=!running.length;
        status.textContent=running.length?`运行中：${running.map(task=>task.name).join('、')}。切换数据类型可查看进度或请求停止。`:'';
      }
      for(const task of collectionTasks){
        let card=list.querySelector(`[data-task="${task.task_key}"]`);
        if(!card){const container=task.task_key.startsWith('shipping_')?list.querySelector(`[data-shipping-slot="${task.task_key}"]`):list;container.insertAdjacentHTML('beforeend',taskForm(task));card=container.lastElementChild;
          if(task.task_key==='shipping_monthly'){
            card.querySelector(':scope > .collection-explanation').append(container.parentElement.querySelector('[data-shipping-correction]'));
          }
          const scheduleForm=card.querySelector('[data-task-schedule]');
          if(scheduleForm)updateScheduleFrequency(scheduleForm);
        }
        if(task.account)window.renderXueqiuAccount(card,task,accountSession,accountBusy,loadCollections);
        updateRateForms(card,task);
        if(task.task_key!=='stocks'&&!task.manual_only){
          const select=card.querySelector('[data-public-rule-select]'),value=select.value;
          select.innerHTML='<option value="">新增规则</option>'+(task.rules||[]).map(rule=>`<option value="${esc(rule.schedule_id)}">${esc(publicRuleLabel(task,rule))}</option>`).join('');
          select.value=[...select.options].some(option=>option.value===value)?value:'';
          card.querySelector('[data-public-rule-delete]').disabled=!select.value;
          if(task.task_key==='xueqiu_heat'){
            const form=select.form,saved=task.rules.find(rule=>rule.schedule_id===select.value);
            if(!form.dataset.ruleDirty&&form.dataset.ruleSnapshot!==scheduleSnapshot(saved))editPublicRule(card,select.value);
          }
        }

        if(task.task_key==='xueqiu_heat') for(const preview of card.querySelectorAll('[data-heat-preview]')) {
          const form=preview.closest('form');
          heatPreview(form,task);
        }
        if(task.task_key==='stocks') for(const select of card.querySelectorAll('select[name=group_id]')) {
          const signature=JSON.stringify(task.groups);
          if(select.dataset.groups!==signature) {
            const selected=select.value;
            select.innerHTML=`<option value="">${select.hasAttribute('data-stock-schedule-group')?'请选择分组':'指定股票代码'}</option>${task.groups.map(group=>`<option value="${group.id}">${esc(group.name)}（${group.member_count??0}只）</option>`).join('')}`;
            select.value=[...select.options].some(option=>option.value===selected)?selected:'';
            select.dataset.groups=signature;
          }
        }
        if(task.task_key==='stocks') {
          const selector=card.querySelector('[data-stock-rule-select]'),selected=selector.value;
          const signature=JSON.stringify(task.rules.map(rule=>[rule.task_key,stockRuleLabel(task,rule)]));
          if(selector.dataset.rules!==signature) {
            selector.innerHTML='<option value="">新增规则</option>'+task.rules.map(rule=>`<option value="${esc(rule.task_key)}">${esc(stockRuleLabel(task,rule))}</option>`).join('');
            selector.value=task.rules.some(rule=>rule.task_key===selected)?selected:'';selector.dataset.rules=signature;
          }
          card.querySelector('[data-stock-rules]').innerHTML='<h4>已保存分组日程</h4>'+(task.rules.map(rule=>`<div class="stock-schedule-row"><div><strong>${esc(rule.group_name)}</strong> · ${rule.enabled?'已启用':'已关闭'} · ${esc(frequencyLabel(rule.rule))}${rule.rule.frequency==='monthly'?' '+rule.rule.day+'日':''} ${esc(rule.local_time)} · 下次 ${esc(date(rule.next_check))}<small>${esc(rule.params.datasets.map(key=>task.datasets[key]).join('、'))}</small></div><div class="stock-rule-actions"><button type="button" data-stock-edit-rule="${esc(rule.task_key)}">编辑</button><button type="button" data-stock-delete-rule="${esc(rule.task_key)}">删除</button></div></div>`).join('')||'<p>尚未保存；可为同一分组添加不同数据主题的规则。</p>');
        }
        const history=card.querySelector(':scope > details > [data-task-history]');
        const previousRuns=new Set([...history.querySelectorAll('[data-run]')].map(node=>node.dataset.run));
        const opened=new Set([...history.querySelectorAll('[data-run][open]')].map(node=>node.dataset.run));
        const batchesOpen=Boolean(history.querySelector('[data-task-batches]')?.open);
        if(task.history[0]&&!previousRuns.has(task.history[0].operation_ref))opened.add(task.history[0].operation_ref);
        const latest=task.history[0],blocked=collectionTasks.some(other=>other.running&&taskConflict(other,task));
        renderTaskIntro(card,task,latest);
        card.querySelector('[data-task-run] button[type=submit]').disabled=blocked;
        const stop=card.querySelector('[data-task-cancel]');if(stop)stop.disabled=!task.running;
        history.innerHTML=`${task.task_key==='xueqiu_heat'&&task.sentiment?.queue?.failed?'<button type="button" data-heat-ai-resume>续跑最近失败的分类</button>':''}<p>任务数、HTTP请求数与事实行数分别见原采集器结果；未记录的计数不推算。</p>${task.history.map(run=>`<details data-run="${esc(run.operation_ref)}" ${opened.has(run.operation_ref)?'open':''}><summary>${esc(date(run.started_at))} · ${esc(run.target||run.mode)}${run.mode==='missing'?' · 补缺':''} · ${esc(task.task_key==='xueqiu_heat'?window.CollectionProgress.statusLabel(run):run.status)}</summary><p>运行引用 <code>${esc(run.operation_ref)}</code></p>${progressMarkup}${operationDetails.has(run.operation_ref)?`<pre>${esc(operationDetails.get(run.operation_ref))}</pre>`:`<button type="button" data-operation-ref="${esc(run.operation_ref)}">读取完整运行结果</button>`}</details>`).join('')||'<p>尚无历史。</p>'}<details data-task-batches ${batchesOpen?'open':''}><summary>最近运行的公共分段（${task.batches.length}）</summary>${task.batches.map(batch=>`<p><code>batch:${batch.id}</code> · ${esc(batch.dataset)} · ${esc(batch.scope_start)}—${esc(batch.scope_end)} · 执行 ${esc(batch.status)} / 覆盖 ${esc(batch.coverage_status)}${batch.error?' · '+esc(batch.error):''} · <a href="/api/maintenance/collections/evidence?batch_id=${batch.id}" target="_blank" rel="noopener">来源元数据</a></p>`).join('')||'<p>尚无公共分段。</p>'}</details><h4>定时采集槽位</h4>${task.slots.map(slot=>`<p>${esc(slot.slot_key)} · ${esc(({running:'运行中',complete:'执行完成',failed:'失败',pending:'待恢复'})[slot.status]||slot.status)} · 尝试 ${slot.attempts} 次${slot.error?' · '+esc(slot.error):''}</p>`).join('')||'<p>尚无定时运行。</p>'}`;
        const resume=history.querySelector('[data-heat-ai-resume]');
        if(resume)resume.onclick=async()=>{
          resume.disabled=true;
          try{await collectionPost('run',{task_key:'xueqiu_heat',params:{mode:'sentiment_resume'}});await loadCollections();}
          catch(error){el('maintenance-collection-status').textContent=error.message;}
          finally{resume.disabled=false;}
        };
        for(const run of task.history){const progress=[...history.querySelectorAll('[data-run]')].find(node=>node.dataset.run===run.operation_ref);window.CollectionProgress.render({summary:progress.querySelector('[data-progress-summary]'),list:progress.querySelector('[data-progress-sources]')},run,run.result);}
      }
    }
    async function loadCollections(refreshAfterSave=false){
      clearTimeout(collectionTimer);if(!collectionVisible())return;
      if(collectionBusy&&refreshAfterSave===true)await collectionBusy;
      if(collectionBusy)return collectionBusy;
      collectionBusy=refreshCollections();
      return collectionBusy;
    }
    async function refreshCollections(){
      try{
        const response=await fetch('/api/maintenance/collections',{cache:'no-store',headers:{'X-Collection-Compact':'1'}}),data=await response.json();
        if(!response.ok)throw Error(data.error||'读取失败');
        for(const task of data.tasks)for(const rate of task.rate_limits||[]){
          for(const name of ['default','faster'])if(Number.isInteger(rate[name]))rate[name]=data.rate_presets[rate[name]];
        }
        accountRunning=Boolean(data.account_busy);collectionTasks=data.tasks;renderCollections(data.account_session,data.account_busy);overview.update(collectionTasks);el('maintenance-collection-status').textContent='';
      }catch(error){el('maintenance-collection-status').textContent='采集状态未更新：'+error.message;}
      finally{collectionBusy=false;if(collectionVisible()&&(collectionTasks.some(task=>task.running||task.history?.some(window.CollectionProgress.active))||accountRunning))collectionTimer=setTimeout(loadCollections,3000);}
    }
    async function collectionPost(action,command){
      const response=await fetch('/api/maintenance/collections/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(command)}),data=await response.json();
      if(!response.ok)throw Error(data.error||'操作失败');return data;
    }
    el('maintenance-collection-panel').addEventListener('change',event=>{
      if(event.target.name==='mode' && event.target.closest('[data-task-run]') && event.target.querySelector('[value="run_day"]')){
        for(const input of event.target.form.querySelectorAll('[name=start],[name=end],[name=sz_codes]')){
          input.disabled=event.target.value==='run_day';
          input.closest('label').hidden=input.disabled;
        }
      }
      if(event.target.name==='mode'&&event.target.closest('[data-task="etfs"]')){
        const resume=event.target.value==='resume';
        event.target.form.querySelector('[data-etf-fields]').hidden=resume;
        event.target.form.querySelector('[data-etf-resume]').hidden=!resume;
        const announcement=event.target.form.querySelector('[data-etf-announcement]');
        announcement.hidden=event.target.value!=='full';
        announcement.querySelector('input').disabled=announcement.hidden;
      }
      if(event.target.matches('[data-public-rule-select]')){editPublicRule(event.target.closest('[data-task]'),event.target.value);return;}
      const heatForm=event.target.form;
      if(heatForm?.closest('[data-task="xueqiu_heat"]')&&heatForm.querySelector('[data-heat-preview]')){
        heatPreview(heatForm,collectionTasks.find(task=>task.task_key==='xueqiu_heat'));
      }

      if(event.target.matches('[data-shipping-select]')){const module=event.target.closest('[data-shipping-module]');module.querySelectorAll('[data-shipping-view]').forEach(view=>{view.hidden=view.dataset.shippingView!==event.target.value;});return;}
      if(event.target.matches('[data-stock-rule-select]')) {editStockRule(event.target.closest('[data-task]'),event.target.value);return;}
      if(event.target.matches('[data-schedule-frequency]')) {updateScheduleFrequency(event.target.form);return;}
      if(event.target.matches('[data-stock-schedule-group]')) {
        const form=event.target.form,task=collectionTasks.find(task=>task.task_key==='stocks');
        const saved=task.rules.find(rule=>rule.task_key===form.elements.schedule_key.value);
        if(saved&&saved.params.group_id!==Number(event.target.value)) {
          form.elements.schedule_key.value='';form.elements.enabled.checked=false;
          form.querySelector('[data-stock-rule-edit-status]').textContent='分组已改变，保存将新增规则，原规则保留。';
        }
        return;
      }
      const rateForm=event.target.closest('[data-task-rate-form]');
      if(rateForm){
        rateForm.dataset.dirty='true';
        if(event.target.matches('[data-rate-preset]')&&event.target.value!=='custom'){
          const task=collectionTasks.find(task=>task.task_key===rateForm.closest('[data-task]').dataset.task),rate=task.rate_limits.find(rate=>rate.provider===rateForm.dataset.rateProvider);
          for(const name of Object.keys(rateFields))rateForm.elements[name].value=rate[event.target.value][name];
        }else if(!event.target.matches('[data-rate-preset]'))rateForm.querySelector('[data-rate-preset]').value='custom';
        rateForm.querySelector('[data-rate-status]').textContent='参数未保存';return;
      }
      const preset=event.target.closest('[data-target-preset]');
      if(preset){const form=preset.closest('form'),input=form.querySelector('input[name=target]'),custom=preset.value==='custom';input.closest('label').hidden=!custom;if(custom)input.focus();else input.value=preset.value;return;}
      const menu=event.target.closest('[data-provider-menu]');if(!menu)return;
      menu.querySelector('[data-provider-selection]').textContent=`已选 ${menu.querySelectorAll('input:checked').length} / ${menu.querySelectorAll('input').length} 项`;
    });
    el('maintenance-collection-panel').addEventListener('input',event=>{const form=event.target.closest('[data-task-rate-form]');if(form&&event.target.matches('input')){form.dataset.dirty='true';form.querySelector('[data-rate-preset]').value='custom';form.querySelector('[data-rate-status]').textContent='参数未保存';}});
    panel.addEventListener('toggle',event=>{
      const menu=event.target;if(!menu.matches?.('[data-provider-menu]')||!menu.open)return;
      const options=menu.querySelector('.collection-provider-options'),box=menu.getBoundingClientRect(),below=innerHeight-box.bottom-12,above=box.top-12;
      const upward=below<options.scrollHeight&&above>below;menu.classList.toggle('collection-provider-align-right',box.left+options.offsetWidth>innerWidth-12);menu.classList.toggle('collection-provider-above',upward);options.style.maxHeight=Math.min(260,Math.max(100,upward?above:below))+'px';
    },true);
    panel.addEventListener('keydown',event=>{const menu=event.target.closest('[data-provider-menu]');if(menu&&event.key==='Escape'){event.preventDefault();menu.open=false;menu.querySelector('summary').focus();}});
    document.addEventListener('click',event=>{panel.querySelectorAll('[data-provider-menu][open]').forEach(menu=>{if(!menu.contains(event.target))menu.open=false;});});
    el('maintenance-collection-panel').addEventListener('input',event=>{
      const form=event.target.closest('[data-task="xueqiu_heat"] [data-task-schedule]');
      if(form&&!event.target.matches('[data-public-rule-select]'))form.dataset.ruleDirty='true';
    });
    el('maintenance-collection-panel').addEventListener('submit',async event=>{
      event.preventDefault();const form=event.target,card=form.closest('[data-task]'),key=card.dataset.task,values=new FormData(form),isSchedule=form.hasAttribute('data-task-schedule');
      if(form.hasAttribute('data-task-rate-form')){
        const settings=Object.fromEntries(Object.keys(rateFields).map(name=>[name,Number(values.get(name))])),button=form.querySelector('button[type=submit]'),status=form.querySelector('[data-rate-status]');
        button.disabled=true;
        try{await collectionPost('rate-limit',{task_key:key,provider:form.dataset.rateProvider,settings});delete form.dataset.dirty;await loadCollections();status.textContent='已保存，下一次采集任务生效。';}
        catch(error){status.textContent=error.message;}
        finally{button.disabled=collectionTasks.some(task=>task.running);}return;
      }
      const params={mode:values.get('mode')||'incremental'};
      if(key==='xueqiu_heat') {
        params.codes=values.getAll('heatCode');
        params.groups=values.getAll('heatGroup').map(Number);
        if(params.mode==='sentiment_backfill'){
          if(values.get('heatBackfillStart'))params.start=values.get('heatBackfillStart');
          if(values.get('heatBackfillEnd'))params.end=values.get('heatBackfillEnd');
          if(values.has('heatBackfillLinks'))params.link_only=true;
        }
        if(!params.link_only&&(params.mode==='sentiment_backfill'||(values.has('heatSentiment')&&params.mode!=='check'))){
          params.sentiment=true;
          params.sentiment_budget=Number(values.get('heatSentimentBudget'));
          params.sentiment_batch_size=Number(values.get('heatSentimentBatchSize'));
          params.sentiment_codes=values.getAll('heatSentimentCode');
          params.sentiment_groups=values.getAll('heatSentimentGroup').map(Number);
        }
      }
      if(key==='stocks') {
        params.datasets=values.getAll('dataset');
        if(values.get('group_id')) params.group_id=Number(values.get('group_id'));
        else if(!isSchedule) params.codes=values.get('codes').split(/[,，\s]+/).filter(Boolean);
        if(isSchedule && values.has('include_hk')) params.include_hk=true;
      }
      if(key==='etfs'){
        if(params.mode==='resume'){
          const ref=values.get('operation_ref')?.trim();
          if(ref)params.operation_ref=ref;
        }else{
          params.codes=values.get('codes').split(/[,，\s]+/).filter(Boolean);
          params.datasets=values.getAll('dataset');
          if(!params.codes.length||!params.datasets.length){el('maintenance-collection-status').textContent='请填写 ETF 代码并选择采集数据';return;}
          if(values.get('announcement_url')?.trim())params.announcement_url=values.get('announcement_url').trim();
        }
      }
      if(values.has('target'))params.target=values.get('target').trim();if(values.has('file'))params.file=values.get('file').trim();
      if(['indices','shipping_monthly','etf_pcf','etf_shares','daily_snapshot'].includes(key)){if(key==='indices')params.providers=values.getAll('provider');for(const field of ['start','end'])if(values.get(field))params[field]=values.get(field);}
      if(key==='etf_shares'&&values.get('sz_codes')?.trim())params.sz_codes=values.get('sz_codes').trim().split(/[,，\s]+/);
      const scopes={xueqiu_heat:params.mode==='check'?'仅检查账户和榜单':key==='xueqiu_heat'?form.querySelector('[data-heat-preview] output').textContent+' '+form.querySelector('[data-heat-preview] details div').textContent+'；优先使用正式榜单，缺失时采用当日首次手动榜单。讨论固定统计至北京时间 07:00。':'',trading_calendar:'仅检查沪深交易日历，不采集指数行情。',etf_pcf:'首批18只主动 ETF。沪市仅最新或本地归档，深市按清单日期。',etf_shares:params.sz_codes?`深市历史份额 ${params.sz_codes.join('、')}`:'沪深全市场 ETF 份额，默认上一交易日。',daily_snapshot:'沪深北全市场未复权收盘快照，16 点前默认上一交易日。',shipping_route_backfill:'仅复用本地正式财报与解析，按报告校验并补充航线明细，不联网。',stocks:`${params.group_id?'分组 '+collectionTasks.find(task=>task.task_key==='stocks').groups.find(group=>group.id===params.group_id)?.name:'股票 '+(params.codes||[]).join('、')}；数据：${(params.datasets||[]).map(key=>collectionTasks.find(task=>task.task_key==='stocks').datasets[key]).join('、')}。全量沿用各数据集建档历史范围，不下载正式财报。`,shipping_research_import:`按哈希复用已有研究Excel、14份正式报告及解析，文件：${params.file}。`,shipping_image_review:`发布明确核验的图片转录，保留图片及核验文件证据，文件：${params.file}。`,shipping_weekly:'官方可见CCFI全部航线及SCFI综合；只补当期和上期，不承诺历史完整。',shipping_monthly:`交通运输部月度指数及市场分析：${params.start||'2022-12'} 至 ${params.end||'最新'}。HTML表格与图片一起解析；校验未通过的图片保留缺口。`,market_financial:params.mode==='missing'?`财务补缺：报告期 ${params.target}，只补本地已知A股范围的接口缺行；已有行及字段空值不重抓。需该期已普通采集过；来源仍未披露的公司保留缺口。`:`全市场财务：全A股四表，报告期 ${params.target}。`,trade_snapshot:`季度交易快照：${params.target} 的季末交易日，完整分页校验后保存。`,indices:`指数估值与行情：${(params.providers||[]).map(provider=>providerNames[provider]||provider).join('、')}；${params.start||'按本地水位及所选模式'} 至 ${params.end||'最近已完成交易日'}。本入口不附带国债采集。`,market_congestion:'大盘拥挤度：乐咕来源。首次历史初始化包含API与HTML；后续更新只检查HTML。',sovereign_yields:'中美国债收益率：东方财富，独立运行；按本地水位补采，首次从2002年至今。'};
      const historyWarning=['full','backfill','audit'].includes(params.mode)?'历史初始化／回填或核查可能耗时较长。':'';
      const etfScope=key==='etfs'?(params.mode==='resume'?`按原范围续跑${params.operation_ref?' '+params.operation_ref:''}`:`ETF ${params.codes.join('、')} · ${params.datasets.map(name=>collectionTasks.find(task=>task.task_key==='etfs').datasets[name]).join('、')}`):null;
      const scope=params.mode==='sentiment_backfill'?(
        (params.start||params.end?`历史归属日 ${params.start||'截止日前 13 天'} 至 ${params.end||'最近闭合日'}。`:'补最近 14 个闭合窗口。')
        +(params.link_only?' 仅补已分析旧帖的链接和作者。':' 复用已有分类。')
      ):key==='portfolio_historical_closes'?'招商证券已清仓的 27 只沪深 A 股，从腾讯补采固定历史窗口的未复权收盘价。优先验证三个样本窗口，已验证完整的分段可复用。':etfScope||scopes[key];
      const aiNote=params.sentiment?`\n${form.querySelector('[data-heat-ai-preview]').textContent}。每日最多 ${params.sentiment_budget} 条，每批最多 ${params.sentiment_batch_size} 条。`:'';
      if(!isSchedule&&!confirm(`确认运行${collectionTasks.find(task=>task.task_key===key).name}？\n模式：${modeNames[params.mode]}\n${scope}${aiNote}\n${historyWarning}已提交分段保留，缺失不补造。`))return;
      let command={task_key:key,params};
      if(isSchedule){const frequency=values.get('frequency'),rule={frequency};if(frequency==='financial_season'){rule.days_before=Number(values.get('days_before'));rule.days_after=Number(values.get('days_after'));}if(frequency==='daily'&&['weekdays','trading'].includes(values.get('daily_mode')))rule.daily_mode=values.get('daily_mode');if(frequency==='weekly'){rule.weekdays=values.getAll('weekdays').map(Number);if(!rule.weekdays.length){el('maintenance-collection-status').textContent='请至少选择一个星期';return;}}if(frequency==='monthly'){rule.day=Number(values.get('day'));if(values.get('window_start')||values.get('window_end'))rule.window=[Number(values.get('window_start')),Number(values.get('window_end'))];}command={task_key:key,schedule:{enabled:values.has('enabled'),local_time:values.get('local_time'),rule,params}};}
      if(isSchedule)command.schedule.schedule_key=values.get('schedule_key')||null;
      const button=form.querySelector('button[type=submit]');button.disabled=true;
      try{
        const saved=await collectionPost(isSchedule?'schedule':'run',command);
        if(isSchedule&&key!=='stocks')form.closest('details').querySelector(':scope>summary').textContent=`自动检查：${saved.enabled?'已开启':'已关闭'} · 北京时间 ${saved.local_time}`;
        await loadCollections(isSchedule);
        if(isSchedule&&key==='stocks')editStockRule(card,saved.schedule_key);
        else if(isSchedule)editPublicRule(card,saved.schedule_key,{...saved,schedule_id:saved.schedule_key});
      }
      catch(error){el('maintenance-collection-status').textContent=error.message;}
      finally{button.disabled=!isSchedule&&collectionTasks.some(other=>other.running&&taskConflict(other,collectionTasks.find(task=>task.task_key===key)));}
    });
    el('maintenance-collection-panel').addEventListener('click',async event=>{
      const clearAi=event.target.closest('[data-heat-ai-clear]');
      if(clearAi){
        const form=clearAi.form;
        form.querySelector('[data-heat-ai-retained]').replaceChildren();
        if(form.matches('[data-task-schedule]'))form.dataset.ruleDirty='true';
        heatPreview(form,collectionTasks.find(task=>task.task_key==='xueqiu_heat'));
        return;
      }
      const publicRemove=event.target.closest('[data-public-rule-delete]');
      if(publicRemove){const card=publicRemove.closest('[data-task]'),key=card.dataset.task,identity=card.querySelector('[data-public-rule-select]').value;if(!identity)return;if(!confirm('删除这条日程规则？已运行任务和历史保留。'))return;try{await collectionPost('schedule',{task_key:key,schedule:{action:'delete',schedule_key:identity}});await loadCollections();editPublicRule(card,'');}catch(error){el('maintenance-collection-status').textContent=error.message;}return;}

      const edit=event.target.closest('[data-stock-edit-rule]');
      if(edit){editStockRule(edit.closest('[data-task]'),edit.dataset.stockEditRule);return;}
      const remove=event.target.closest('[data-stock-delete-rule]');
      if(remove){
        if(!confirm('删除这条定时规则？后续不再调度，已运行任务和历史记录保留。'))return;
        const card=remove.closest('[data-task]'),key=remove.dataset.stockDeleteRule;
        try{await collectionPost('schedule',{task_key:'stocks',schedule:{action:'delete',schedule_key:key}});await loadCollections();if(card.querySelector('[data-stock-rule-select]').value===key||!card.querySelector('[data-stock-rule-select]').value)editStockRule(card,'');}
        catch(error){el('maintenance-collection-status').textContent=error.message;}return;
      }
      const detail=event.target.closest('[data-operation-ref]');
      if(detail){
        detail.disabled=true;
        try{const response=await fetch('/api/maintenance/collections/operation?'+new URLSearchParams({task_key:detail.closest('[data-task]').dataset.task,operation_ref:detail.dataset.operationRef}),{cache:'no-store'}),data=await response.json();if(!response.ok)throw Error(data.error||'读取失败');operationDetails.set(detail.dataset.operationRef,JSON.stringify(data,null,2));renderCollections();}
        catch(error){el('maintenance-collection-status').textContent=error.message;detail.disabled=false;}
        return;
      }
      const button=event.target.closest('[data-task-cancel]');if(!button)return;
      try{await collectionPost('cancel',{task_key:button.closest('[data-task]').dataset.task});await loadCollections();}catch(error){el('maintenance-collection-status').textContent=error.message;}
    });
    const collectionVisibility=()=>{clearTimeout(collectionTimer);if(collectionVisible())loadCollections();};
    const collectionObserver=new MutationObserver(collectionVisibility);
    for(const section of [panel,el('maintenance-collection-panel')]){
      collectionObserver.observe(section,{attributes:true,attributeFilter:['hidden']});
    }
    document.addEventListener('visibilitychange',collectionVisibility);
    let archiveToken='',archivePreview='',archivePreviewToken='',archiveTimer,archiveScheduleLoaded=false;
    async function archiveLoad(showPreview=false){
      try{
        const cutoff=el('archive-cutoff').value;
        const response=await fetch('/api/maintenance/source-archive'+(showPreview?'?'+new URLSearchParams({cutoff}):''),{cache:'no-store'}),data=await response.json();
        if(!response.ok)throw Error(data.error||'读取失败');
        archiveToken=data.session_token;
        if(!cutoff&&!el('archive-cutoff').value)el('archive-cutoff').value=data.default_cutoff;
        if(!archiveScheduleLoaded){el('archive-enabled').checked=data.schedule.enabled;el('archive-day').value=data.schedule.rule.day;el('archive-time').value=data.schedule.local_time;archiveScheduleLoaded=true;}
        el('archive-history').textContent=data.runs.length?data.runs.map(r=>{let detail=r.error||'';try{const x=JSON.parse(detail);detail=`截止 ${x.cutoff}，归档包 ${x.archives} 个，移除散文件 ${x.removed} 个，异常 ${x.errors} 个；报告 ${x.report}`;}catch{}return `${r.slot_key.startsWith('manual:')?'手动':'计划 '+r.slot_key} · ${{running:'运行中',complete:'完成',failed:'失败',pending:'待恢复'}[r.status]||r.status} · ${date(r.started_at)}${detail?'\n'+detail:''}`;}).join('\n'):'暂无执行记录';
        el('archive-packages').textContent=data.packages.length?data.packages.map(p=>`${p.archive_path} · ${p.files} 个文件`).join('\n'):'暂无归档包';
        if(data.progress)el('archive-status').textContent=`${data.progress.phase}：${data.progress.done} / ${data.progress.total}`;
        if(showPreview){archivePreview=cutoff;archivePreviewToken=data.preview.token;el('archive-run').disabled=false;const p=data.preview,lines=[...p.groups.map(g=>`${g.provider} / ${g.dataset} / ${g.month}：${g.files} 个文件，${size(g.bytes)}，预计 ${g.packages} 个包`),...p.errors.map(e=>`${e.path}：${e.error}`)];el('archive-preview-result').textContent=lines.length?lines.join('\n'):'此范围没有待归档文件。';}
        if(data.runs.some(r=>r.status==='running')&&!el('maintenance-archive-panel').hidden)archiveTimer=setTimeout(()=>archiveLoad(),3000);
      }catch(error){if(showPreview){archivePreview='';archivePreviewToken='';el('archive-run').disabled=true;el('archive-preview-result').textContent=error.message==='截止月份必须是已结束的月份，格式 YYYY-MM'?'只能归档已结束的月份，当前月和未来月份暂不能归档。':error.message;}else el('archive-status').textContent=error.message;}
    }
    async function archivePost(action,body){
      const response=await fetch('/api/maintenance/source-archive/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Local-Session':archiveToken},body:JSON.stringify(body)}),data=await response.json();
      if(!response.ok)throw Error(data.error||'操作失败');return data;
    }
    el('archive-cutoff').oninput=()=>{archivePreview='';archivePreviewToken='';el('archive-run').disabled=true;el('archive-preview-result').textContent='';};
    el('archive-preview').onclick=()=>archiveLoad(true);
    el('archive-run').onclick=async()=>{if(!archivePreview||archivePreview!==el('archive-cutoff').value||!confirm('执行预览范围内的响应归档？'))return;el('archive-run').disabled=true;try{await archivePost('run',{cutoff:archivePreview,token:archivePreviewToken});archivePreview='';el('archive-status').textContent='归档已启动';await archiveLoad();}catch(error){el('archive-status').textContent=error.message;}};
    el('archive-save').onclick=async()=>{try{const data=await archivePost('schedule',{enabled:el('archive-enabled').checked,day:Number(el('archive-day').value),local_time:el('archive-time').value});el('archive-status').textContent=data.scheduling_available===false?'计划已保存。NAS 尚未启用定时执行。':'计划已保存';await archiveLoad();}catch(error){el('archive-status').textContent=error.message;}};
    el('archive-restore').onclick=async()=>{try{const result=await archivePost('restore',{source_id:Number(el('archive-source-id').value)});el('archive-status').textContent=(result.restored?'已恢复：':'原文件已存在：')+result.path;}catch(error){el('archive-status').textContent=error.message;}};
    const tabs=[el('maintenance-collection-tab'),el('maintenance-database-tab'),el('maintenance-stocks-tab'),el('maintenance-archive-tab')];
    function loadActiveTab(){
      if(panel.hidden)return;
      if(!el('maintenance-collection-panel').hidden)loadCollections();
      else if(!el('maintenance-database-panel').hidden){if(!snapshot||storageDirty)load(storageDirty);}
      else if(!el('maintenance-stocks-panel').hidden&&!unfollowedLoaded)loadUnfollowed();
      else if(!el('maintenance-archive-panel').hidden)archiveLoad();
    }
    tabs.forEach((tab,index)=>{
      tab.addEventListener('click',()=>{
        tabs.forEach(item=>{const active=item===tab;item.setAttribute('aria-selected',String(active));item.tabIndex=active?0:-1;el(item.getAttribute('aria-controls')).hidden=!active;});
        clearTimeout(archiveTimer);if(index===3)archiveScheduleLoaded=false;el('maintenance-refresh').hidden=index!==1;loadActiveTab();
      });
      tab.addEventListener('keydown',event=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
        event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:tabs.length-1))%tabs.length;tabs[next].focus();tabs[next].click();
      });
    });
    document.getElementById('maintenance-tab').addEventListener('click',loadActiveTab);
    if(!panel.hidden)loadActiveTab();
  };
})();
