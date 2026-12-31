/* Display conversions keep saved amounts and their original units intact. */
window.checklistAmountYi = function(value,unit) {
  const scale={'元':1,'千元':1000,'万元':10000,'亿元':100000000}[unit];
  if(value===null || scale===undefined)return '未披露';
  return new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}).format(value*scale/100000000)+'亿元';
};
/* Convert the existing product-summary format without changing saved reports. */
window.checklistProductBlocks = function(text, evidence=[], corrections=[]) {
  const markers=[...text.matchAll(/(?:[\[【［]|^[ \t]*|\n[ \t]*)(20\d{2}年\s*(?:上半年|下半年|半年度|度|\d{1,2}\s*[-–—]\s*\d{1,2}月)?)(?:[\]】］]|\s*[｜|：:]\s*)/g)];
  if (!markers.length) return [{type:'text',text}];
  const blocks=[];
  const correctedPeriods=new Set();
  const paragraph=value=>{const cleaned=value.replace(/^[；;\s]+|[；;\s]+$/g,'');if(cleaned && !/^[。.]$/.test(cleaned))blocks.push({type:'text',text:cleaned});};
  paragraph(text.slice(0,markers[0].index));
  for(let i=0;i<markers.length;i++) {
    const marker=markers[i], section=text.slice(marker.index+marker[0].length,markers[i+1]?.index ?? text.length);
    const period=marker[1].slice(0,4)+(/上半年|半年度|1\s*[-–—]\s*6月/.test(marker[1]) ? '-06-30' : '-12-31');
    const correction=corrections.find(c=>c.period===period);
    if(correction) {
      if(!correctedPeriods.has(period)) {
        correctedPeriods.add(period);
        paragraph(correction.notice || '该期原数值解析有误，以下按保存的财报原文重新核算；原生成描述及证据保留供核对。');
        for(const key of ['revenue_mix','profit_mix']) {
          if(!correction.metrics[key])continue;
          blocks.push({type:'table',caption:marker[1],headers:['产品 / 业务',key==='revenue_mix' ? '收入' : '毛利','占比'],rows:[],correction:correction.metrics[key],evidenceId:correction.evidence_id});
        }
        if(!Object.keys(correction.metrics).length)paragraph('该期表格无法可靠核算，金额及占比待核对。');
      }
      continue;
    }
    const rows=[...section.matchAll(/(?:^|[；;\n])\s*([^；;\n—]+?)\s*—\s*(?:(?:营业收入|收入|毛利|分部净利润|净利润|净利|税前利润|利润)\s*)?(-?[0-9][0-9,.]*)\s*(亿元|万元|千元|元)\s*(?:[—，,]\s*([^；;\n]+)|[（(]\s*(?:毛利贡献(?:占比)?|收入占比|贡献占比|占比)?\s*([-+]?\d+(?:\.\d+)?%)\s*[）)])/g)];
    if(!rows.length){paragraph(marker[0]+section);continue;}
    const rowPrefix=rows[0][1].includes('：') ? rows[0][1].slice(0,rows[0][1].lastIndexOf('：')) : '';
    const preamble=section.slice(0,rows[0].index).trim().replace(/[；;]$/,'') || rowPrefix;
    const rowIncome=rows.some(row=>/收入占|营收占|营业收入/.test(row[4] || ''));
    const basis=/毛利/.test(preamble) ? '毛利' : /(?:收入|营收)/.test(preamble) ? '收入' : /税前/.test(preamble) ? '税前利润' : /分部净利/.test(preamble) ? '分部净利润' : /净利/.test(preamble) ? '净利润' : rowIncome ? '收入' : '金额';
    blocks.push({type:'table',caption:marker[1]+(preamble ? ' · '+preamble : ''),
      headers:['产品 / 业务',basis==='金额' ? '金额' : basis+'金额',basis==='收入' ? '收入占比 / 说明' : basis==='毛利' ? '毛利贡献占比 / 说明' : '占比 / 说明'],
      rows:rows.map(row=>[row[1].slice(row[1].lastIndexOf('：')+1).trim(),window.checklistAmountYi(Number(row[2].replace(/,/g,'')),row[3]),(row[4] || row[5]).trim().replace(/[。.]$/,'').replace(/^(?:毛利贡献|收入占比|占比)\s*([-+]?\d+(?:\.\d+)?%)$/,'$1').replace(/([-+]?\d+(?:\.\d+)?)%/g,(_,value)=>Number(value).toFixed(2)+'%')])});
    let cursor=0;
    for(const row of rows){if(row.index>cursor && cursor>0)paragraph(section.slice(cursor,row.index));cursor=row.index+row[0].length;}
    paragraph(section.slice(cursor));
  }
  // For new snapshots, display verified numbers independently of model wording.
  const amount=window.checklistAmountYi;
  for(const block of blocks) {
    if(block.type!=='table')continue;
    if(block.headers[1].startsWith('金额'))continue;
    const year=block.caption.match(/^20\d{2}/)?.[0];
    const period=year+(/上半年|1\s*[-–—]\s*6月/.test(block.caption.split(' · ')[0]) ? '-06-30' : '-12-31');
    const key=block.headers[1].includes('收入') ? 'revenue_mix' : 'profit_mix';
    let selected;
    for(const entry of evidence) {
      if(entry.metric!=='report_excerpt' || !Array.isArray(entry.value))continue;
      for(const page of entry.value) {
        const metric=page.business_metrics?.[key];
        if(metric?.period!==period || !Array.isArray(metric.rows) || !['元','千元','万元','亿元'].includes(metric.unit))continue;
        if(key==='profit_mix' && /毛利/.test(block.headers[1])!==/毛利/.test(metric.basis))continue;
        if(key==='profit_mix' && !/毛利/.test(metric.basis) && /净利/.test(block.headers[1])!==/净利/.test(metric.basis))continue;
        if(!selected || metric.classification==='产品')selected={metric,id:entry.id};
      }
    }
    if(block.correction)selected={metric:block.correction,id:block.evidenceId};
    if(!selected)continue;
    const m=selected.metric, measure=key==='revenue_mix' ? 'revenue' : 'profit';
    const label=key==='revenue_mix' ? '收入' : m.basis.includes('毛利') ? '毛利' : m.basis.includes('分部净利润') ? '分部净利润' : m.basis.includes('净利润') ? '净利润' : m.basis.includes('税前') ? '税前利润' : '利润';
    block.caption=block.caption.split(' · ')[0]+' · '+m.basis+' · 合计'+amount(m.denominator,m.unit);
    block.headers=['产品 / 业务',label+'金额',label==='收入' ? '收入占比' : '贡献占比'];
    block.rows=m.rows.map(row=>[row.name,row[measure]===null ? '资料缺失' : amount(row[measure],m.unit),row.share_pct===null ? '资料缺失' : row.share_pct.toFixed(2)+'%']);
    block.evidenceId=selected.id;
    block.note=m.note;
  }
  // Combine matching product classifications for the same period in one table.
  const combined=[];
  for(const block of blocks) {
    if(block.type!=='table'){combined.push(block);continue;}
    const period=block.caption.split(' · ')[0];
    const basis=block.headers[1];
    const periodKey=period.slice(0,4)+(/上半年|半年度|1\s*[-–—]\s*6月/.test(period) ? '-06-30' : '-12-31');
    const measure=label=>/收入/.test(label) ? '收入' : /毛利/.test(label) ? '毛利' : /净利/.test(label) ? '净利' : /税前/.test(label) ? '税前利润' : /利润/.test(label) ? '利润' : '金额';
    const match=combined.find(b=>b.type==='table' && b.periodKey===periodKey &&
      measure(basis)!=='金额' && !b.headers.some((header,index)=>index%2===1 && measure(header)===measure(basis)) &&
      b.rows.length===block.rows.length && b.rows.every(row=>block.rows.some(other=>other[0]===row[0])));
    const note=block.caption.split(' · ').slice(1).join(' · ');
    block.caption=period;
    block.periodKey=periodKey;
    block.note=[note,block.note].filter(Boolean).join('；');
    if(match) {
      match.headers.push(...block.headers.slice(1));
      for(const row of match.rows)row.push(...block.rows.find(other=>other[0]===row[0]).slice(1));
      match.note=[match.note,block.note].filter(Boolean).join('；');
      match.evidenceIds=[...new Set([...(match.evidenceIds || []),block.evidenceId].filter(Boolean))];
    } else {
      block.evidenceIds=block.evidenceId ? [block.evidenceId] : [];
      combined.push(block);
    }
  }
  for(const block of combined) {
    if(block.type!=='table' || block.headers.length<5)continue;
    const priority=header=>/收入/.test(header) ? 0 : /毛利/.test(header) ? 1 : /净利/.test(header) ? 2 : 3;
    const columns=[];
    for(let index=1;index<block.headers.length;index+=2)columns.push(index);
    columns.sort((a,b)=>priority(block.headers[a])-priority(block.headers[b]));
    block.rows=block.rows.map(row=>[row[0],...columns.flatMap(index=>row.slice(index,index+2))]);
    block.headers=[block.headers[0],...columns.flatMap(index=>block.headers.slice(index,index+2))];
  }
  return combined;
};

window.checklistMarketBlocks = function(text) {
  const periods=[...text.matchAll(/(20\d{2}年(?:上半年|下半年|半年度|度|\d{1,2}\s*[-–—]\s*\d{1,2}月)?)\s*[：:]/g)];
  if(!periods.length)return [{type:'text',text}];
  const blocks=[],notes=[];
  const table={type:'table',caption:'地区收入及占比',headers:['报告期','地区','收入','占比'],rows:[]};
  const paragraph=value=>{const cleaned=value.replace(/^[、，,；;。\s]+|[、，,；;\s]+$/g,'');if(cleaned && !/^[。.]$/.test(cleaned))blocks.push({type:'text',text:cleaned});};
  paragraph(text.slice(0,periods[0].index));
  for(let i=0;i<periods.length;i++) {
    const period=periods[i];
    const section=text.slice(period.index+period[0].length,periods[i+1]?.index ?? text.length);
    const regions=[...section.matchAll(/(国内|境内|海外|国外|境外|中国大陆|其他国家(?:或|和)地区)(?:销售)?(?:收入)?\s*(?:([\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)(?:\s*[（(]\s*(?:(?:占营业收入|占比)?\s*([\d.]+)%|占比未披露)\s*[）)])?|未披露(?:金额(?:及|和|与)占比|金额|占比)?)/g)];
    if(!regions.length){paragraph(period[0]+section);continue;}
    if(!table.rows.length)blocks.push(table);
    const scales={'元':1,'千元':1000,'万元':10000,'亿元':100000000};
    const amounts=regions.map(region=>region[2]===undefined ? null : Number(region[2].replace(/,/g,''))*scales[region[3]]);
    const total=amounts.reduce((sum,value)=>sum+(value ?? 0),0);
    const domestic=region=>/国内|境内|中国大陆/.test(region[1]);
    const calculate=regions.length===2 && domestic(regions[0])!==domestic(regions[1]) &&
      amounts.every(value=>value!==null && Number.isFinite(value) && value>=0) && total>0 && regions.every(region=>!region[4]);
    let cursor=0,remainder='';
    regions.forEach((region,index)=>{
      const share=region[4] ? Number(region[4]).toFixed(2)+'%' : calculate ? (amounts[index]/total*100).toFixed(2)+'%（计算）' : '未披露';
      table.rows.push([period[1],region[1],region[2]===undefined ? '未披露' : window.checklistAmountYi(Number(region[2].replace(/,/g,'')),region[3]),share]);
      remainder+=section.slice(cursor,region.index);
      cursor=region.index+region[0].length;
    });
    remainder+=section.slice(cursor);
    if(calculate) {
      const denominator=window.checklistAmountYi(total,'元');
      notes.push(period[1]+'：占比按所列两项地区收入合计计算，分母'+denominator);
      remainder=remainder.replace(/[，,；;]?\s*报告未披露占比/g,'');
    }
    paragraph(remainder);
  }
  if(!table.rows.length)return [{type:'text',text}];
  table.note=notes.join('\n');
  return blocks;
};

/* Local reads never trigger inference. Model operations have explicit buttons. */
window.checklistStructuredBlocks = function(item) {
  const blocks=[{type:'text',text:item.conclusion}],groups=new Map();
  const domestic=name=>/^(国内|境内|中国大陆|中国境内)$/.test(name);
  const foreign=name=>/^(海外|国外|境外|中国大陆以外|其他国家(?:或|和)地区)$/.test(name);
  const priority={income:0,gross_profit:1,net_profit:2,pre_tax_profit:3,profit:4};
  const periodLabel=period=>period.endsWith('-12-31') ? period.slice(0,4)+'年度' : period.endsWith('-06-30') ? period.slice(0,4)+'年上半年' : period;
  for(const table of item.tables) {
    const region=item.id==='market';
    const explicit=table.denominator!==null && table.denominator>0;
    let denominator=explicit ? table.denominator : null;
    const amounts=table.rows.map(row=>row.amount);
    if(region && denominator===null && table.rows.length===2 &&
      table.rows.every(row=>row.share_pct===null && row.amount!==null && row.amount>=0) &&
      ((domestic(table.rows[0].name) && foreign(table.rows[1].name)) || (foreign(table.rows[0].name) && domestic(table.rows[1].name)))) {
      const sum=amounts.reduce((a,b)=>a+b,0);
      if(sum>0)denominator=sum;
    }
    if(region && explicit && amounts.every(value=>value!==null) && amounts.reduce((a,b)=>a+b,0)>denominator+Math.max(1,table.rows.length))denominator=null;
    const values=table.rows.map(row=>({name:row.name,amount:row.amount===null ? '未披露' : window.checklistAmountYi(row.amount,table.unit)+(row.amount_method ? '（'+row.amount_method+'）' : ''),
      share:row.share_pct!==null ? row.share_pct.toFixed(2)+'%' : row.amount!==null && denominator!==null ? (row.amount/denominator*100).toFixed(2)+'%（计算）' : '未披露'}));
    const note=table.basis+(denominator!==null ? '；分母'+window.checklistAmountYi(denominator,table.unit)+(explicit ? '' : '（所列两项收入合计）') : '');
    if(region) {
      blocks.push({type:'table',caption:periodLabel(table.period)+' · '+table.classification,headers:['报告期','地区','收入','占比'],
        rows:values.map(row=>[periodLabel(table.period),row.name,row.amount,row.share]),note,evidenceIds:table.evidence_ids});
      continue;
    }
    const key=table.period+'|'+table.classification;
    if(!groups.has(key))groups.set(key,{period:table.period,classification:table.classification,columns:[],names:[],notes:[],ids:[]});
    const group=groups.get(key);
    for(const row of values)if(!group.names.includes(row.name))group.names.push(row.name);
    const label=table.measure==='income' ? '收入' : table.measure==='gross_profit' ? '毛利' : table.measure==='net_profit' ? (/分部/.test(table.basis) ? '分部净利润' : '净利润') : table.measure==='pre_tax_profit' ? '税前利润' : '利润';
    group.columns.push({measure:table.measure,label,values});group.notes.push(note);group.ids.push(...table.evidence_ids);
  }
  for(const group of groups.values()) {
    group.columns.sort((a,b)=>priority[a.measure]-priority[b.measure]);
    blocks.push({type:'table',caption:periodLabel(group.period)+' · '+group.classification,
      headers:['产品 / 业务',...group.columns.flatMap(column=>[column.label+'金额',column.label==='收入' ? '收入占比' : column.label+'贡献占比'])],
      rows:group.names.map(name=>[name,...group.columns.flatMap(column=>{const row=column.values.find(value=>value.name===name);return row ? [row.amount,row.share] : ['未披露','未披露'];})]),
      note:group.notes.join('；'),evidenceIds:[...new Set(group.ids)]});
  }
  return blocks;
};

window.initAIChecklist = function(state) {
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const button = (text, action) => {
    const node = el('button', text, 'ai-button'); node.type = 'button';
    node.addEventListener('click', () => Promise.resolve().then(action).catch(showError)); return node;
  };
  const date = value => window.DashboardTime.format(value);
  let overview = {}, status = {}, currentReport = null, timer = null, loginTimer = null, epoch = 0;
  let updating = false, openedBy = null, historyCursor = null, pollingDelay = 800, view = 'report';
  const selectedHistory = new Set();
  let historyDeleteButton = null, historyCount = null, deletingHistory = false;
  const actions = el('span', undefined, 'ai-context-actions');
  const announcementWrap = el('span', undefined, 'announcement-entry');
  const announcementList = el('div', undefined, 'announcement-list'); announcementList.hidden = true;
  const announcementTypes = [['annual','年报'],['interim','半年报'],['q1','一季报'],['q3','三季报'],
    ['forecast','业绩预告/快报'],['dividend','权益分派/分红']];
  let announcementData = [];
  const announcementFilters = el('div', undefined, 'announcement-filters');
  const timeFilter = el('label', '时间范围 ', 'announcement-time-filter');
  const timeSelect = el('select');
  for (const [value, label] of [['all','全部'],['5','最近5年'],['3','最近3年']]) {
    const option = el('option', label); option.value = value; if (value === '3') option.selected = true; timeSelect.append(option);
  }
  timeFilter.append(timeSelect);
  const typeFieldset = el('fieldset', undefined, 'announcement-type-filter');
  const typeLegend = el('legend', '公告类型（可多选）');
  const selectAllTypes = el('button', '全选', 'announcement-filter-action'); selectAllTypes.type = 'button';
  const clearTypes = el('button', '清空', 'announcement-filter-action'); clearTypes.type = 'button';
  typeLegend.append(selectAllTypes, clearTypes); typeFieldset.append(typeLegend);
  const typeInputs = new Map();
  for (const [value, label] of announcementTypes) {
    const item = el('label', undefined, 'announcement-type-option'), input = el('input');
    input.type = 'checkbox'; input.value = value; input.checked = true; typeInputs.set(value, input);
    item.append(input, el('span', label)); typeFieldset.append(item);
  }
  announcementFilters.append(timeFilter, typeFieldset);
  const announcementResults = el('div', undefined, 'announcement-results');
  announcementList.append(announcementFilters, announcementResults);
  const renderAnnouncements = () => {
    const years = timeSelect.value === 'all' ? 0 : Number(timeSelect.value);
    let cutoff = '';
    if (years) {
      const now = new Date(), start = new Date(now); start.setFullYear(start.getFullYear() - years);
      cutoff = [start.getFullYear(), String(start.getMonth()+1).padStart(2,'0'), String(start.getDate()).padStart(2,'0')].join('-');
    }
    const selectedTypes = new Set([...typeInputs].filter(([,input]) => input.checked).map(([value]) => value));
    const filtered = announcementData.filter(item => (!cutoff || !item.published_on || item.published_on >= cutoff) && selectedTypes.has(item.category));
    announcementResults.replaceChildren();
    if (!filtered.length) announcementResults.append(el('span', '没有符合筛选条件的公告', 'announcement-empty'));
    for (const item of filtered) {
      const row = el('div', undefined, 'announcement-row');
      if (item.url) { const link = el('a', item.title || '未命名公告'); link.href = item.url; link.target = '_blank'; link.rel = 'noopener noreferrer'; row.append(link); }
      else row.append(el('span', item.title || '未命名公告'));
      row.append(el('span', item.published_on || '日期未记录', 'announcement-date')); announcementResults.append(row);
    }
  };
  timeSelect.addEventListener('change', renderAnnouncements);
  for (const input of typeInputs.values()) input.addEventListener('change', renderAnnouncements);
  selectAllTypes.addEventListener('click', () => { for (const input of typeInputs.values()) input.checked = true; renderAnnouncements(); });
  clearTypes.addEventListener('click', () => { for (const input of typeInputs.values()) input.checked = false; renderAnnouncements(); });
  const fitAnnouncementList = () => {
    if (announcementList.hidden) return;
    announcementList.style.maxWidth = Math.max(200, window.innerWidth - 32) + 'px';
    announcementList.style.left = '0px';
    const anchor = announcementWrap.getBoundingClientRect(), panel = announcementList.getBoundingClientRect();
    let offset = Math.min(0, window.innerWidth - 12 - panel.right);
    if (anchor.left + offset < 12) offset = 12 - anchor.left;
    announcementList.style.left = offset + 'px';
  };
  const announcementEntry = button('公告', async () => {
    const expanded = announcementEntry.getAttribute('aria-expanded') === 'true';
    if (expanded) { announcementEntry.setAttribute('aria-expanded', 'false'); announcementList.hidden = true; return; }
    announcementEntry.disabled = true;
    try {
      const response = await fetch('/api/stock-announcements?code=' + encodeURIComponent(state.code), {cache:'no-store'});
      const data = await response.json(); if (!response.ok) throw new Error(data.error || '公告读取失败');
      announcementData = data.announcements || []; renderAnnouncements();
      announcementEntry.setAttribute('aria-expanded', 'true'); announcementList.hidden = false; fitAnnouncementList();
    } finally { announcementEntry.disabled = false; }
  });
  announcementEntry.setAttribute('aria-expanded', 'false'); announcementEntry.setAttribute('aria-controls', 'stock-announcement-list');
  announcementList.id = 'stock-announcement-list'; announcementWrap.append(announcementEntry, announcementList);
  document.addEventListener('click', event => {
    if (announcementEntry.getAttribute('aria-expanded') === 'true' && !announcementWrap.contains(event.target)) {
      announcementEntry.setAttribute('aria-expanded', 'false'); announcementList.hidden = true;
    }
  });
  window.addEventListener('resize', fitAnnouncementList);
  const entry = button('Checklist', openReport);
  const researchEntry = button('AI 研报', openResearch);
  const settingsEntry = button('AI 设置', openSettings);
  actions.append(announcementWrap, entry, researchEntry, settingsEntry); document.querySelector('.context').append(actions);
  window.initBusinessJudgment?.(state, actions, openSettings);
  const dialog = el('dialog', undefined, 'ai-dialog checklist-dialog'); dialog.setAttribute('aria-label','投资 checklist');
  const settings = el('dialog', undefined, 'ai-dialog'); settings.setAttribute('aria-label','AI 设置');
  const research = el('dialog', undefined, 'ai-dialog'); research.setAttribute('aria-label','AI 研报');
  document.body.append(dialog, settings, research);
  for (const node of [dialog, settings, research]) {
    node.addEventListener('close', () => { if (node === settings) clearTimeout(loginTimer); openedBy?.focus(); });
  }
  function showError(error) {
    const message = error?.message || '操作未完成，请重试';
    const target = settings.open ? settings : research.open ? research : dialog.open ? dialog : document.querySelector('.context');
    target.querySelector('.ai-operation-error')?.remove();
    const node = el('p', message, 'ai-message ai-operation-error'); node.setAttribute('role','alert'); target.append(node);
  }
  async function api(path, command) {
    if (command !== undefined && !status.session_token && !status.nas_authorization) status = await api('/api/ai/status');
    const response = await fetch(path, command === undefined ? {cache:'no-store'} : {
      method:'POST', headers:{'Content-Type':'application/json', ...(status.session_token ? {'X-Local-Session':status.session_token} : {})}, body:JSON.stringify(command)});
    let data;
    try {
      data = await response.json();
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      if (response.status === 504 && path === '/api/analysis/prepare') {
        throw new Error('等待财报准备结果超时（HTTP 504）。后台可能仍在处理，请稍后重新打开 Checklist 查看财报状态。');
      }
      throw new Error(`服务返回了无法读取的响应（HTTP ${response.status}）。`);
    }
    if (!response.ok) throw new Error(data.error || '请求未完成');
    return data;
  }
  function badge(verdict) { const node = el('span', verdict, 'ai-badge'); node.dataset.verdict = verdict; return node; }
  function dataDates(report) {
    const dates=report.quality?.dates || {};
    const chips=[dates.shareholders,dates.financing].filter(Boolean).sort().at(-1);
    return '财报截至 ' + (dates.financial || '缺失') + ' / 估值截至 ' + (dates.valuation || '缺失') + ' / 筹码截至 ' + (chips || '缺失');
  }
  function renderSummary() {
    entry.textContent = overview.active ? '分析中…' : 'Checklist';
  }
  async function openResearch() {
    open(research); research.replaceChildren();
    const code = state.code;
    header(research, 'AI 研报 · '+(state.name || '')+' '+code);
    const loading = el('p', '正在读取历史研报…', 'ai-meta'); research.append(loading);
    const data = await api('/api/research-reports?code='+encodeURIComponent(code));
    if (!research.open || code !== state.code || !loading.isConnected) return;
    loading.remove();
    if (!data.reports.length) {
      research.append(el('p', '当前股票暂无 AI 研报。', 'ai-message'));
      return;
    }
    research.append(el('p', '共 '+data.reports.length+' 份研报，点击在新窗口打开 HTML 版本。', 'ai-meta'));
    for (const report of data.reports) {
      const row = el('section', undefined, 'ai-research-item');
      const link = el('a', report.title, 'ai-button ai-history-item');
      link.href = report.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
      row.append(link, el('p', report.date+' · '+report.version, 'ai-meta'));
      research.append(row);
    }
  }
  async function refresh() {
    const sequence = ++epoch, code = state.code;
    const data = await api('/api/analysis?code=' + encodeURIComponent(code));
    if (sequence !== epoch || code !== state.code) return;
    if (/^[a-f0-9]{12}$/.test(data.display_version || '') && window.checklistDisplayVersion!==data.display_version) {
      await import('/ai-checklist.js?v='+data.display_version);
      window.checklistDisplayVersion=data.display_version;
      if (sequence !== epoch || code !== state.code) return;
    }
    overview = data; renderSummary();
    if (dialog.open && view === 'report') {
      if (!currentReport || currentReport.id === overview.report?.id || currentReport.status !== 'succeeded') currentReport = overview.report;
      renderReport();
    }
    if (overview.active) poll(overview.active.id, code); else clearTimeout(timer);
  }
  function header(node, title) {
    const head = el('header'); head.append(el('h2', title), button('×', () => node.close()));
    head.lastChild.setAttribute('aria-label','关闭'); node.append(head);
  }
  function open(node, trigger) {
    openedBy = trigger || document.activeElement;
    if (!node.open) node.showModal();
  }
  async function openReport() {
    view='report'; open(dialog); currentReport = overview.report; renderReport();
    await refresh();

  }
  function generationTime(run) {
    if (run.status!=='succeeded' || !run.started_at || !run.completed_at) return '';
    const seconds=(Date.parse(run.completed_at)-Date.parse(run.started_at))/1000;
    if (!Number.isFinite(seconds) || seconds<0) return '';
    const rounded=Math.round(seconds*10)/10;
    const text=rounded<60 ? rounded.toFixed(1)+' 秒' : Math.floor(rounded/60)+' 分 '+(rounded%60).toFixed(1)+' 秒';
    return ' · 生成耗时 '+text;
  }
  function taskText(run) {
    const labels = {queued:'正在整理数据 / 等待分析', running:'正在分析', validating:'正在核对结论与数据依据',
      succeeded:'分析完成', failed:'分析失败', cancelled:'分析已取消', interrupted:'分析已中断'};
    const elapsed = run.started_at && ['running','validating'].includes(run.status) ? ' · 已用 ' + Math.max(0,Math.floor((Date.now()-Date.parse(run.started_at))/1000)) + ' 秒' : '';
    return (labels[run.status] || run.status) + elapsed + generationTime(run);
  }
  function dataRange(node) {
    const details = el('details'); details.append(el('summary','本次分析的数据范围'));
    details.append(el('p','将当前股票的经营、估值、筹码摘要发送给 OpenAI，不包含分组、最近查看、个人笔记或整个数据库。'));
    if (overview.data_range) {
      details.append(el('p', '证据 ' + overview.data_range.evidence_count + ' 条 · 18 项定性检查'));
      details.append(el('pre', JSON.stringify(overview.data_range.input, null, 2)));
    }
    node.append(details);
  }
  function evidenceLinks(node, ids, report) {
    for (const id of new Set(ids || [])) {
      const evidence = report.input.evidence.find(item => item.id === id);
      if (!evidence) continue;
      const details = el('details', undefined, 'ai-evidence');
      details.dataset.evidenceId = id;
      const labels={holders_price:'股东人数与股价',financing_price:'融资余额与股价',financial_period:'财务指标',revenue:'营业收入',profit:'归母净利润',revenue_growth:'营收同比',profit_growth:'利润同比',gross_margin:'毛利率',net_margin:'净利率',roe:'ROE',roic:'ROIC',operating_cash_flow:'经营现金流',capex:'资本开支',free_cash_flow:'简化自由现金流',cash_dividend:'已实施分红',dividend_payout_ratio:'已实施分红率',monetary_funds:'货币资金',interest_bearing_debt:'简化有息负债',net_cash:'净现金',pe:'PE',pb:'PB',ps:'PS',dividend_yield:'股息率',pe_raw:'原始PE',holders:'股东人数',close:'收盘价',report_excerpt:'财报披露',company:'公司资料',data_quality:'资料完整性',market_cap:'市值',yoy:'同比变化',financing:'融资摘要',price_trend:'前复权价格趋势'};
      const period={quarter:'单季',ttm:'TTM',year:'年度'};
      details.append(el('summary',(evidence.label || labels[evidence.metric] || '财务指标') + (evidence.period_type ? ' · ' + (period[evidence.period_type] || evidence.period_type) : '') + (evidence.years ? ' · '+evidence.years+'年历史' : '') + (evidence.comparison ? ' · '+({level:'时点值',qoq:'环比',yoy:'同比',coverage:'覆盖倍数'}[evidence.comparison] || evidence.comparison) : '') + (evidence.window_label ? ' · '+evidence.window_label : '') + (evidence.observed_on ? ' · '+evidence.observed_on : '')));
      details.append(el('p','实际观察日期：'+(evidence.observed_on || '缺失')+' · 来源：'+(evidence.source || '未知'),'ai-meta'));
      const number=value => value===null ? '资料缺失' : new Intl.NumberFormat('zh-CN',{maximumFractionDigits:4}).format(value);
      if (evidence.metric==='report_excerpt') {
        for (const excerpt of evidence.value) details.append(el('p','PDF 第 '+excerpt.pdf_page+' 页：'+excerpt.text));
        const link=el('a','查看来源公告');link.href=evidence.source;link.target='_blank';link.rel='noopener noreferrer';if (/^https:\/\//.test(evidence.source)) details.append(link);
      } else if (evidence.metric==='calculated_fact') {
        details.append(el('p','程序计算：'+number(evidence.value)+' '+evidence.unit+' · '+({positive:'正值',negative:'负值',zero:'零',up:'上升',down:'下降',flat:'不变'}[evidence.direction] || evidence.direction)));
        if (evidence.baseline_on) details.append(el('p','比较基期：'+evidence.baseline_on+' · 基期值：'+number(evidence.baseline_value)+' · 当期值：'+number(evidence.current_value),'ai-meta'));
      } else if (['holders_price','financing_price'].includes(evidence.metric)) {
        const facts=evidence.value;
        if (!facts.usable) details.append(el('p','无法检验：'+facts.unavailable_reason,'ai-message'));
        details.append(el('p','实际区间：'+(facts.start_on || '缺失')+' 至 '+(facts.end_on || '缺失'),'ai-meta'));
        details.append(el('p','起点 '+number(facts.start_value)+' → 终点 '+number(facts.end_value)+' '+evidence.unit));
        details.append(el('p','区间变化：'+number(facts.change_pct)+(facts.change_pct===null ? '' : '%')));
        details.append(el('p','同期前复权股价变化：'+number(facts.price_change_pct)+(facts.price_change_pct===null ? '' : '%')));
        details.append(el('p','股价日期：'+(facts.price_start_on || '缺失')+' 至 '+(facts.price_end_on || '缺失'),'ai-meta'));
        if (facts.scope) details.append(el('p','股东口径：'+({total:'总股东人数',a_share:'A股股东人数',unknown:'未知'}[facts.scope] || facts.scope)+' · 最新公告日期：'+(facts.end_announced_on || '缺失'),'ai-meta'));
        details.append(el('p','个人分析框架：主力出货与踩踏属于待验证假设，以上为区间事实。','ai-meta'));
      } else if (evidence.metric==='financial_period') {
        const table=el('table',undefined,'ai-fact-table');
        for (const [key,value] of Object.entries(evidence.value)) {
          const row=el('tr'); const ratio=['debt_ratio','revenue_growth','profit_growth','gross_margin','net_margin','roe','roic','dividend_payout_ratio'].includes(key);
          const text=key==='dividend_payout_ratio' && evidence.period_type!=='year' ? '仅年度提供' : number(value)+(value===null ? '' : ratio ? '%' : ' 元');
          row.append(el('th',labels[key] || ({profit_cut:'扣非归母净利润',cash_flow:'经营现金流',cash:'货币资金',debt_ratio:'资产负债率'}[key] || key)),el('td',text)); table.append(row);
        }
        details.append(table);
      } else if (typeof evidence.value==='number' || evidence.value===null) {
        details.append(el('p','当时数值：'+number(evidence.value)+(evidence.value===null ? '' : ' '+evidence.unit)));
        if (evidence.percentile!==undefined) details.append(el('p','历史分位：'+number(evidence.percentile)+'% · 样本数：'+evidence.sample_count+' · 取样频率：'+({trading_day:'交易日',week:'周',month:'月'}[evidence.sample_frequency] || evidence.sample_frequency)));
        if (evidence.sparse_hint) details.append(el('p',evidence.sparse_hint,'ai-meta'));
      }
      if (evidence.methodology) details.append(el('p',evidence.methodology,'ai-meta'));
      const raw=el('details'); raw.append(el('summary','查看完整证据记录'),el('pre',JSON.stringify(evidence,null,2))); details.append(raw);
      node.append(details);
    }
  }
  let preparing = false;
  async function prepareReports(force) {
    if (preparing) return;
    const code=state.code; preparing=true; renderReport();
    try {
      await api('/api/analysis/prepare',{code,refresh:force});
      if (state.code===code) await refresh();
    } finally {preparing=false; if (state.code===code && view==='report') renderReport();}
  }
  function renderReport() {
    dialog.replaceChildren(); header(dialog,'投资 checklist · '+(state.name || '')+' '+state.code);
    const toolbar=el('div',undefined,'ai-toolbar');
    toolbar.append(button('历史记录',openHistory));
    const canPrepare=overview.can_prepare_reports ?? (!overview.read_only && !overview.nas_authorization);
    if (overview.read_only) {
      toolbar.append(el('span','NAS 仅供查看本地历史，暂未启用联网准备和生成。','ai-meta'));
    } else {
      const prepare=button(preparing ? '财报准备中…' : '准备财报资料',()=>prepareReports(false));
      const update=button('刷新财报版本',()=>prepareReports(true));
      prepare.disabled=update.disabled=preparing || Boolean(overview.active);
      const generateButton=button(overview.report ? '重新生成' : '生成 checklist',()=>generate(Boolean(overview.report)));
      generateButton.disabled=preparing || Boolean(overview.active || updating || overview.quality?.updating || overview.data_error);
      if (canPrepare) toolbar.append(prepare,update);
      toolbar.append(generateButton,el('span','生成时使用 ChatGPT 额度','ai-meta'));
    }
    dialog.append(toolbar);
    const cached=el('div',undefined,'checklist-report-cache');
    cached.append(el('strong','本地财报资料'));
    for (const doc of overview.company_reports || []) {
      const type=doc.report_type==='annual' ? '年报' : '中报';
      const states={ready:'已解析，可复用',unparsed:'已下载，待解析',missing_file:'原件缺失',missing:'尚未下载'};
      const row=el('p',type+'：'+(doc.report_period || '尚未下载')+(doc.version ? ' · '+doc.version : '')+' · '+states[doc.state],'ai-meta');
      if (doc.outdated) row.append(el('span','；早于本地财务期 '+doc.expected_period+(canPrepare ? '，请准备或刷新财报' : ''),'ai-message'));
      if (doc.report_period && /^https:\/\//.test(doc.source_url || '')) {const link=el('a',' 来源公告');link.href=doc.source_url;link.target='_blank';link.rel='noopener noreferrer';row.append(link);}
      cached.append(row);
    }
    dialog.append(cached);
    if (overview.active) dialog.append(el('p',taskText(overview.active),'ai-meta'),button('取消生成',async()=>{await api('/api/analysis/runs/'+overview.active.id+'/cancel',{});await refresh();}));
    if (overview.data_error) dialog.append(el('p',overview.data_error,'ai-message'));
    if (overview.latest_attempt?.error) dialog.append(el('p',overview.latest_attempt.error,'ai-message'));
    const report=currentReport;
    if (!report?.result?.items) {
      if (overview.read_only) dialog.append(el('p','暂无保存的 checklist。'));
      else {
        const ready=overview.company_reports?.every(doc=>doc.state==='ready' && !doc.outdated);
        const guidance=canPrepare ? '先准备年报和中报资料，再点击生成。已有解析结果会直接复用。' : '此 NAS 未启用财报准备。生成时使用 NAS 已有资料。';
        dialog.append(el('p',ready ? '财报资料已准备好，可点击生成 checklist。' : guidance));
        dataRange(dialog);
      }
      return;
    }
    if (!overview.read_only && report.snapshot_hash!==overview.current_snapshot_hash) dialog.append(el('p','资料已变化，本版本保留生成时的依据，可重新生成。','ai-message'));
    dialog.append(el('p','生成于 '+date(report.completed_at)+generationTime(report)+' · '+dataDates(report),'ai-meta'));
    const table=el('table',undefined,'checklist-table');
    const titles=Object.fromEntries(report.input.checklist_items.map(i=>[i.id,i.title]));
    const labels={ready:'资料完整',limited:'资料有限',missing:'待补资料',not_applicable:'不适用'};
    for (const item of report.result.items) {
      const row=el('tr'),title=el('th',titles[item.id]),cell=el('td');
      const meta=el('div',undefined,'checklist-item-meta');
      const evidence=el('div',undefined,'checklist-item-evidence');
      evidence.id='checklist-evidence-'+report.id+'-'+item.id; evidence.hidden=true;
      const toggle=button('展开核实资料',()=>{
        evidence.hidden=!evidence.hidden;
        toggle.textContent=evidence.hidden ? '展开核实资料' : '收起核实资料';
        toggle.setAttribute('aria-expanded',String(!evidence.hidden));
      });
      toggle.classList.add('checklist-evidence-toggle');
      toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',evidence.id);
      meta.append(el('span',labels[item.status],'ai-meta'),toggle);
      const conclusion=item.id==='cycle' ? item.conclusion.replace(/判断\s*[\/／]\s*推断/g,'判断') : item.conclusion;
      const blocks=Array.isArray(item.tables) ? window.checklistStructuredBlocks(item) : item.id==='products' ? window.checklistProductBlocks(conclusion,report.input.evidence,report.product_display_corrections) : item.id==='market' ? window.checklistMarketBlocks(conclusion) : [{type:'text',text:conclusion}];
      for (const block of blocks) {
        if (block.type==='text') {cell.append(el('p',block.text));continue;}
        const wrap=el('div',undefined,'checklist-product-wrap');
        const productTable=el('table',undefined,'checklist-product-table');
        productTable.append(el('caption',block.caption));
        const head=el('thead'),headRow=el('tr');
        for(const label of block.headers){const th=el('th',label);th.scope='col';headRow.append(th);}
        head.append(headRow);productTable.append(head);
        const body=el('tbody');
        for(const values of block.rows){const tr=el('tr');values.forEach((value,index)=>{const entry=el(index===0 ? 'th' : 'td',value);if(index===0)entry.scope='row';tr.append(entry);});body.append(tr);}
        productTable.append(body);wrap.append(productTable);cell.append(wrap);
        if(block.note)cell.append(el('p',block.note,'ai-meta'));
      }
      if (item.table_warnings?.length) {
        const review=el('details');
        review.append(el('summary','查看待核对原因和模型原文'));
        const reasons=el('ul');
        for(const reason of item.table_warnings)reasons.append(el('li',reason));
        review.append(reasons,el('p',item.unverified_conclusion));
        cell.append(review);
      }
      cell.append(meta,evidence);
      if(item.id==='products' && report.product_display_corrections?.length) {
        const original=el('details');
        original.append(el('summary','查看原生成描述（保留模型原文）'),el('p',conclusion));
        evidence.append(original);
      }
      evidenceLinks(evidence,[...new Set([...item.evidence_ids,...blocks.flatMap(b=>b.evidenceIds || [b.evidenceId]).filter(Boolean)])],report);row.append(title,cell);table.append(row);
    }
    dialog.append(table);
    const facts=el('details');facts.append(el('summary','生成时的数据与来源'),el('pre',JSON.stringify(report.input,null,2)));dialog.append(facts);
    dialog.append(el('p','模型 '+(report.resolved_model || report.model)+' · '+report.prompt_version,'ai-meta'));
  }
  async function generate(force) {
    if (overview.active) {poll(overview.active.id,state.code); return;}
    if (updating || overview.quality?.updating) throw new Error('数据更新中，请稍候');
    if (overview.data_error) throw new Error(overview.data_error);
    status = await api('/api/ai/status');
    if (!status.connected || !status.plan_authorized || !status.model) { await openSettings(); return; }
    const code = state.code;
    const run = await api('/api/analysis',{code,model:status.model,request_key:crypto.randomUUID(),force});
    if (state.code !== code) return;
    if (run.status === 'succeeded') currentReport = run;
    await refresh();
  }
  function poll(id, code) {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const run = await api('/api/analysis/runs/' + id);
        if (code !== state.code || run.code !== code || overview.active?.id !== id) return;
        if (['queued','running','validating'].includes(run.status)) {
          overview.active = run; renderSummary();
          if (dialog.open && view === 'report') {const scroll = dialog.scrollTop; renderReport(); dialog.scrollTop = scroll;}
          pollingDelay = Math.min(3000,pollingDelay + 400); poll(id,code);
        } else { pollingDelay=800; currentReport=run.status==='succeeded' ? run : overview.report; await refresh(); }
      } catch (error) {showError(error);}
    }, pollingDelay);
  }
  async function openHistory() {
    view='history'; open(dialog); historyCursor=null; selectedHistory.clear(); dialog.replaceChildren(); header(dialog,'checklist历史 · ' + state.code);
    const toolbar=el('div',undefined,'ai-toolbar');
    toolbar.append(button('本次报告',() => {view='report'; currentReport=overview.report; renderReport();}));
    dialog.append(toolbar);
    historyCount=el('span','已选 0 条','ai-meta');
    historyDeleteButton=button('删除所选',deleteHistory);
    toolbar.append(button('全选已加载',() => {
        for (const checkbox of dialog.querySelectorAll('.ai-history-select:not(:disabled)')) {
          checkbox.checked=true; selectedHistory.add(checkbox.value);
        }
        updateHistorySelection();
      }),button('清空选择',() => {
        selectedHistory.clear();
        for (const checkbox of dialog.querySelectorAll('.ai-history-select')) checkbox.checked=false;
        updateHistorySelection();
      }),historyDeleteButton,historyCount);
    dialog.append(el('p','删除会移除本地数据库中的报告、任务记录及不再被其他报告引用的数据快照。正在分析的任务须先取消。','ai-meta'));
    updateHistorySelection();
    await moreHistory();
  }
  function updateHistorySelection() {
    historyCount.textContent='已选 '+selectedHistory.size+' 条';
    historyDeleteButton.disabled=deletingHistory || !selectedHistory.size;
  }
  async function deleteHistory() {
    if (deletingHistory || !selectedHistory.size) return;
    const code=state.code, ids=[...selectedHistory];
    if (!window.confirm('删除 '+code+' 的 '+ids.length+' 条checklist记录？\n将从本地数据库中删除，无法在页面撤销。')) return;
    deletingHistory=true; updateHistorySelection();
    try {
      await api('/api/analysis/history/delete',{code,run_ids:ids});
      if (state.code!==code) return;
      await refresh(); currentReport=overview.report;
      if (dialog.open && view==='history') await openHistory();
      else if (dialog.open && view==='report') renderReport();
    } finally { deletingHistory=false; if (view==='history') updateHistorySelection(); }
  }
  async function moreHistory() {
    const code = state.code;
    const data = await api('/api/analysis/history?code=' + encodeURIComponent(code) + (historyCursor ? '&cursor=' + historyCursor : ''));
    if (code !== state.code || !dialog.open || view!=='history') return;
    dialog.querySelector('[data-more-history]')?.remove();
    if (!data.items.length && !historyCursor) dialog.append(el('p','暂无checklist记录'));
    for (const item of data.items) {
      const row=el('div',undefined,'ai-history-row');
      if (!data.read_only) {
        const checkbox=el('input',undefined,'ai-history-select'); checkbox.type='checkbox'; checkbox.value=item.id;
        checkbox.setAttribute('aria-label','选择记录 '+date(item.created_at)+' '+item.id);
        checkbox.disabled=['queued','running','validating'].includes(item.status);
        checkbox.addEventListener('change',() => {
          if (checkbox.checked) selectedHistory.add(item.id); else selectedHistory.delete(item.id);
          updateHistorySelection();
        });
        row.append(checkbox);
      }
      const node = button(date(item.created_at) + ' · ' + taskText(item) + ' · ' + item.model + '\n' + (item.summary || ''), async () => {
        const report = await api('/api/analysis/runs/' + item.id);
        if (report.code !== state.code) return;
        view='report'; currentReport=report; renderReport();
        if (report.error) dialog.append(el('p',report.error,'ai-message'));
      }); node.classList.add('ai-history-item'); row.append(node); dialog.append(row);
    }
    historyCursor=data.next_cursor;
    if (historyCursor) {const more=button('更多历史',moreHistory); more.dataset.moreHistory='true'; dialog.append(more);}
  }
  async function openSettings() {
    open(settings); settings.replaceChildren(); header(settings,'AI 设置');
    status = await api('/api/ai/status');
    if (status.read_only) {settings.append(el('p','NAS 仅供查看本地历史，暂未启用模型连接和生成。','ai-message'));return;}
    settings.append(el('p',status.connected ? '账号：' + status.account : '尚未连接 ChatGPT'));
    settings.append(el('p',status.plan_authorized ? '已授权使用 ChatGPT 额度' : '尚未授权使用 ChatGPT 额度','ai-meta'));
    if (status.error) settings.append(el('p',status.error,'ai-message'));
    settings.append(el('p',status.nas_authorization
      ? '在 Windows 运行 NAS 授权工具，完成 ChatGPT 授权并导入后，回到此处选择模型。'
      : '连接会请求使用你的 ChatGPT 计划额度。分析时仅发送当前股票摘要。登录和选择模型不会自动开始分析。'));
    if (!status.nas_authorization) {
      const connect = button('Continue with ChatGPT',async () => {
        const popup=window.open('about:blank','stock-chatgpt-auth');
        try {
          const result=await api('/api/ai/connect',{});
          if (popup) popup.location.href=result.authorization_url;
          else window.location.href=result.authorization_url;
          waitLogin();
        } catch(error) {popup?.close(); throw error;}
      }); settings.append(connect);
    }
    if (status.connected) {
      if (!status.nas_authorization) settings.append(button('断开连接',async () => {await api('/api/ai/disconnect',{}); await openSettings(); await refresh();}));
      if (status.plan_authorized) {
        settings.append(el('h3','默认模型'));
        const models=await api('/api/ai/models'); const select=el('select'); select.setAttribute('aria-label','选择默认模型');
        select.append(el('option','请选择模型')); select.firstChild.value='';
        for (const model of models.models) {const option=el('option',model.display_name); option.value=model.slug; select.append(option);}
        select.value=status.model || ''; settings.append(select,button('保存模型',async () => {
          await api('/api/ai/preferences',{model:select.value}); status=await api('/api/ai/status'); settings.append(el('p','模型已保存；点击生成或重新分析才使用额度。','ai-meta'));
        }));
      }
    }
    const link=el('a','ChatGPT 额度与授权管理'); link.href='https://chatgpt.com/#settings/Usage'; link.target='_blank'; link.rel='noopener noreferrer';
    settings.append(el('p','Checklist 与经营判断共用当前账号、额度授权及模型。经营判断生成需要联网搜索权限。'));
    settings.append(link); dataRange(settings);
  }
  function waitLogin() {
    clearTimeout(loginTimer); const deadline=Date.now()+600000;
    async function check() {
      if (!settings.open || Date.now()>deadline) return;
      try {const next=await api('/api/ai/status'); if (!next.connecting) {await openSettings(); return;}}
      catch(error) {showError(error); return;}
      loginTimer=setTimeout(check,2000);
    }
    loginTimer=setTimeout(check,2000);
  }
  window.addEventListener('dashboard-data-state',event => {
    if (event.detail.code !== state.code) return;
    updating=event.detail.updating; renderSummary();
    if (dialog.open && view === 'report') renderReport();
    if (!updating) refresh().catch(showError);
  });
  window.addEventListener('pagehide',() => {clearTimeout(timer); clearTimeout(loginTimer); ++epoch;});
  renderSummary(); refresh().catch(showError);
  return {refresh};
};
