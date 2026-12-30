/* In-memory NAS login window. Never store frames, keystrokes or session IDs. */
(() => {
  'use strict';
  const labels = {new:'尚未初始化',pending:'待验证',valid:'已登录',expired:'登录已失效',
    busy:'登录操作进行中',unknown:'暂时无法验证',blocked:'来源拒绝或冷却中',logout:'已退出'};
  let working=false, message='';
  async function operate(action, session, refresh, area) {
    if(working || (action==='logout' && !confirm('清除 NAS 专用浏览器的本地登录状态？远端会话不会被注销，匿名化密钥保留。')))return;
    working=true;
    message=action==='logout'?'正在清除本地登录状态…':'正在启动雪球专用浏览器…';
    area.querySelectorAll('button').forEach(button=>button.disabled=true);
    area.querySelector('output').textContent=message;
    let ticket,seq,dialog,closing,events=[];
    async function send(action, extra={}) {
      const response=await fetch('/api/maintenance/collections/xueqiu-account',{
        method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Local-Session':session},
        body:JSON.stringify({action,ticket,seq,...extra})});
      const data=await response.json();
      if(!response.ok)throw Error(data.error||'账户操作失败');
      ticket=data.ticket;seq=data.seq;
      return data;
    }
    function leave(){closing='cancel';dialog?.close();}
    window.addEventListener('pagehide',leave);
    try{
      let result=await send(action);
      if(result.frame){
        message='请在雪球窗口完成登录';
        dialog=document.createElement('dialog');
        dialog.className='xq-window panel';
        dialog.innerHTML='<h3>雪球官方页面</h3><p>请用雪球 App 扫码，成功后点击完成并验证。空闲 3 分钟后关闭。</p><img alt="雪球登录窗口" draggable="false" tabindex="0"><output role="status"></output><footer><button type="button">取消</button> <button type="button">完成并验证</button></footer>';
        document.body.append(dialog);
        const img=dialog.querySelector('img');
        dialog.oncancel=leave;
        dialog.querySelector('button').onclick=leave;
        dialog.querySelector('button:last-child').onclick=()=>{closing='finish';dialog.close();};
        for(const kind of ['down','move','up']){
          img.addEventListener('pointer'+kind,e=>{
            if(!img.naturalWidth || (kind==='move' && !e.buttons))return;
            e.preventDefault();img.focus();
            if(kind==='down')img.setPointerCapture(e.pointerId);
            const r=img.getBoundingClientRect();
            const point={kind,x:Math.max(0,Math.min(img.naturalWidth-1,Math.floor(img.naturalWidth*(e.clientX-r.left)/r.width))),
              y:Math.max(0,Math.min(img.naturalHeight-1,Math.floor(img.naturalHeight*(e.clientY-r.top)/r.height)))};
            if(kind==='move' && events.at(-1)?.kind==='move')events.pop();
            events.push(point);
          });
        }
        img.onkeydown=e=>{
          if(e.ctrlKey||e.altKey||e.metaKey||e.key==='Escape')return;
          if(e.key.length===1||['Enter','Backspace','Delete','Tab','ArrowLeft','ArrowRight'].includes(e.key)){
            e.preventDefault();events.push({kind:'key',key:e.key});
          }
        };
        if(!closing)dialog.showModal();
        img.focus();
        while(result.frame){
          dialog.querySelector('output').textContent=result.notice||'';
          dialog.classList.toggle('xq-card-only',Boolean(result.card));
          img.src=(result.card?'data:image/png;base64,':'data:image/jpeg;base64,')+result.frame;
          await new Promise(resolve=>setTimeout(resolve,350));
          if(closing==='cancel'||!events.length)result=await send(closing||'frame');
          else result=await send('input',{events:events.splice(0,32)});
        }
      }
      if(result.verifying){
        dialog?.close();
        const started=performance.now();
        while(result.verifying){
          const seconds=Math.floor((performance.now()-started)/1000);
          message='正在用已保存的浏览器配置验证登录（遵守来源限速）。已等待 '+seconds+' 秒，请保持页面打开。';
          area.querySelector('output').textContent=message;
          await new Promise(resolve=>setTimeout(resolve,800));
          result=await send('progress');
        }
      }
      message=result.message||'已取消';
    }catch(error){
      message=error.message;
      if(ticket)await send('cancel').catch(()=>{});
    }finally{
      window.removeEventListener('pagehide',leave);
      dialog?.remove();events=[];working=false;
      await refresh();
    }
  }
  window.renderXueqiuAccount=(card,task,session,busy,refresh)=>{
    const a=task.account;
    if(!session||!a)return;
    let area=card.querySelector('.xq-account');
    if(!area){
      area=document.createElement('section');area.className='xq-account';
      card.querySelector('h3').after(area);
    }
    area.innerHTML='<h4>雪球账户管理</h4><strong></strong><p></p><p></p><div></div><output role="status"></output>';
    area.querySelector('strong').textContent=labels[busy||working?'busy':a.status]||labels.pending;
    if(a.until)area.querySelector('strong').textContent+=' · '+a.reason+'，冷却至 '+window.DashboardTime.format(a.until);
    area.querySelector('p').textContent='最近验证　'+window.DashboardTime.format(a.checked,'未记录');
    area.querySelectorAll('p')[1].textContent='专用 Chromium　'+a.storage+'　·　匿名化密钥　'+a.key;
    if(a.ready)for(const [action,title] of [['check','检查登录状态'],['start',a.status==='new'?'首次登录':'重新登录'],['logout','退出登录']]){
      const button=document.createElement('button');
      button.type='button';button.textContent=title;
      button.disabled=working||busy||task.running||(a.status==='blocked'&&action!=='logout');
      button.onclick=()=>operate(action,session,refresh,area);
      area.querySelector('div').append(button);
    }
    area.querySelector('output').textContent=message;
  };
})();
