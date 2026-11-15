(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const entryQuery=new URLSearchParams(location.search),entryProject=entryQuery.get('project'),entryDrawing=entryQuery.get('drawing'),entryReader=entryQuery.get('reader');
  function readingLink(){if(project?.id!==entryProject||!/^[a-f0-9]{32}$/.test(entryDrawing||'')||!['cad','drawing-review'].includes(entryReader))return null;
    const q=new URLSearchParams({drawing:entryDrawing,target_project:project.id,flow:'1'});if(entryReader==='cad')q.set('geometric','1');
    const result=entryQuery.get('reading_result');if(entryReader==='drawing-review'&&/^[a-f0-9]{32}$/.test(result||''))q.set('interpretation',result);
    return '/'+entryReader+'?'+q;
  }
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const names={design_speed_kmh:'设计速度',normal_conditions:'正常条件',elevation_m:'海拔',icy_snow_region:'冰雪地区',segment_context:'路段类型',approved_exception:'采用例外条件',length_unit:'输入长度单位'};
  const bases={UNKNOWN:'未知',FILE_DECLARED:'文件声明',USER_RECORDED:'使用者记录',INFERRED:'程序推断',ASSUMED:'模拟假设'};
  const outcomes={MEETS:'达到规则值',BELOW_MIN:'低于规则值',ABOVE_MAX:'高于上限',NEEDS_REVIEW:'信息不足'};
  const reasons={IMPORT_JSON:'导入JSON',IMPORT_CSV:'导入CSV',IMPORT_CAD:'导入CAD参数',IMPORT_CAD_M5:'导入所选CAD路线',IMPORT_CAD_SEMANTIC:'自动读取断面参数',UPDATE_CONDITIONS:'修改条件'};
  let project=null, schema=null, chosen=null, dirty=false, busy=false, loadSequence=0,fileSequence=0,lastResult=null,demoDraft=false,previousMode='ACTUAL',listedProjects=[],projectBatch=null;
  const notify=(text,error=false)=>{$('project-message').textContent=text;$('project-message').classList.toggle('error',error);};
  async function api(url, data, options={}){
    const response=await fetch(url,{...options,...(data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})});
    const result=await response.json();
    if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'请求未完成，请检查输入或刷新项目。');
    return result;
  }
  function missingConditions(){
    const fields=[['condition-speed','设计速度'],['condition-normal','正常采用条件']];
    if(project?.current?.normalized_measurements.some(m=>m.metric==='max_grade'))fields.push(['condition-elevation','海拔'],['condition-ice','冰雪地区'],['condition-segment','路段类型'],['condition-exception','是否采用例外条件']);
    return fields.filter(([id])=>!$(id).value||$(id).value==='UNKNOWN');
  }
  function guidance(){
    const flow=window.CadFlow;if(!flow)return;
    if(busy){flow.set({step:3,title:'正在保存或计算',detail:$('project-message').textContent||'请稍候，完成后将显示比较结果。',label:'处理中，请稍候…',disabled:true});return;}
    if(!project){flow.set({step:1,title:'先选择一个项目或上传新文件',detail:'已有项目可以从左侧打开；从头开始时，上传自己的图纸即可。',label:'从新文件开始 →',action:()=>location.assign('/start')});return;}
    if(!project.current){flow.set({step:2,title:'项目已创建，接下来导入图纸',detail:'上传一份DWG或DXF，或者导入已经整理好的参数文件。',label:'选择图纸文件 →',action:()=>$('project-cad-file').click()});return;}
    if(lastResult&&!dirty){const s=lastResult.summary,missing=missingConditions();flow.set({step:4,title:'检查完成：'+lastResult.summaryText,detail:s.INCOMPLETE?'结果已列出未确认条件或缺失信息；数值比较与采用条件分别说明。':'黄色表示低于一般值，红色表示越过极限值、最小值或上限。展开结果可查看标注、差值及规范依据。',label:s.INCOMPLETE?'查看需要补充的内容 →':'查看完整报告 →',action:()=>s.INCOMPLETE?flow.focus(missing.length?missing[0][0]:!$('common-pending').hidden?'common-pending':'shared-conditions'):location.assign(lastResult.url),secondary:{label:s.INCOMPLETE?'查看当前报告':'调整设计条件',action:()=>s.INCOMPLETE?location.assign(lastResult.url):flow.focus('conditions-section')}});return;}
    const missing=missingConditions(),simulation=$('condition-mode').value==='SIMULATION';
    flow.set({step:3,title:missing.length?'补充设计条件':simulation?'演示条件已就绪，可以开始检查':'设计条件已就绪，可以开始检查',detail:missing.length?'还需填写：'+missing.map(x=>x[1]).join('、')+'。也可选择“填入模拟条件”进行方案比较。':simulation?'本次按页面中的假设条件计算，结果会明确标为条件演示。点击下方按钮保存并查看数值比较。':'点击下方按钮，保存当前条件并检查已读取的参数。',label:missing.length?'填写设计条件 →':simulation?'按模拟条件检查 →':'开始规则检查 →',action:()=>missing.length?flow.focus(missing[0][0]):$('conditions-form').requestSubmit(),secondary:{label:missing.length?'使用模拟条件':'查看已读取参数',action:()=>missing.length?$('use-demo-conditions').click():flow.focus('measurements')}});
  }
  function controls(){
    $('create-project').disabled=busy;$('undo-project-delete').disabled=busy;projectBatch?.setBusy(busy);
    $('project-list').disabled=busy;
    $('delete-project').disabled=busy||!listedProjects.some(p=>p.id===project?.id);
    $('import-file').disabled=busy||!project||!chosen;
    $('design-file').disabled=busy||!project;
    $('project-cad-file').disabled=busy||!project;
    $('open-cad-workbench').href='/cad'+(project?'?target_project='+encodeURIComponent(project.id):'');
    $('save-conditions').disabled=busy||!project?.current;
    $('check-project').disabled=busy||dirty||!project?.current;
    for(const id of ['use-demo-conditions','use-real-conditions'])$(id).disabled=busy||!project?.current;
    for(const input of $('conditions-form').querySelectorAll('input,select'))input.disabled=busy;
    $('save-conditions').textContent=dirty?'保存条件并开始检查 →':'按当前条件开始检查 →';
    const back=readingLink();$('return-to-drawing').hidden=!back;if(back)$('return-to-drawing').href=back;
    guidance();
  }
  async function operation(fn){
    if(busy)return;
    busy=true;controls();
    try{await fn();}catch(error){notify(error.message,true);}finally{busy=false;controls();}
  }
  function format(value){return value==null?'未知':value===true?'是':value===false?'否':String(value);}
  function table(headers,rows){return '<table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table>';}
  function clearFile(){++fileSequence;chosen=null;$('design-file').value='';$('csv-panel').hidden=true;}
  async function reloadList(id){
    const result=await api('/api/projects'+(id?'?selected='+encodeURIComponent(id):''));
    listedProjects=result.projects;projectBatch?.setRows(listedProjects);
    $('project-list').innerHTML='<option value="">选择项目…</option>'+result.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.title)} · v${p.head_revision}</option>`).join('');
    if(id)$('project-list').value=id;
    return result.projects;
  }
  function renderProject(p){
    window.ProjectAI?.setReport(null);
    project=p;dirty=false;lastResult=null;demoDraft=false;
    $('import-panel').open=!p.current;
    $('project-reports').href='/reports?project='+encodeURIComponent(p.id);
    $('source-audit-section').hidden=true;
    $('project-empty').hidden=true;$('project-workspace').hidden=false;
    $('current-project-title').textContent=p.title;
    $('revision-label').textContent=p.head_revision?'数据 v'+p.head_revision:'尚未导入';
    $('data-sections').hidden=!p.current;
    if(!p.current){controls();return;}
    const data=p.current.design,c=data.conditions;
    $('measurement-count').textContent=p.current.normalized_measurements.length+'项';
    $('condition-mode').value=data.mode;$('mode-label').textContent=data.mode==='SIMULATION'?'模拟数据':'实际数据 · 依据见来源记录';
    $('condition-speed').value=c.design_speed_kmh??'';$('condition-unit').value=c.length_unit;
    $('condition-normal').value=c.normal_conditions==null?'':String(c.normal_conditions);
    $('condition-elevation').value=c.elevation_m??'';$('condition-ice').value=c.icy_snow_region==null?'':String(c.icy_snow_region);
    $('condition-segment').value=c.segment_context;$('condition-exception').value=c.approved_exception==null?'':String(c.approved_exception);
    $('condition-note').value='';$('conditions-state').textContent='已保存';
    previousMode=data.mode;
    $('condition-route-hint').textContent=data.mode==='SIMULATION'?'当前是条件演示；数值按本页所填假设进行比较。':'';
    $('condition-extra').open=p.current.normalized_measurements.some(m=>m.metric==='max_grade');
    $('provenance-table').innerHTML=table(['条件','当前值','来源','依据'],Object.entries(c).map(([k,v])=>{
      const b=data.provenance['conditions.'+k];return [esc(names[k]??k),esc(format(v)),esc(bases[b.kind]),esc(b.evidence_ref??'—')];
    }));
    $('measurements').innerHTML=table(['指标 / 对象','原始值','换算后','换算系数','来源 / 单位依据'],p.current.normalized_measurements.map(m=>[
      esc(schema.metrics[m.metric]??m.metric)+'<details class="row-trace"><summary>对象来源</summary>'+esc(m.id)+'</details>',
      '<span class="numeric">'+esc(format(m.raw_value)+' '+m.raw_unit)+'</span>',
      '<span class="numeric">'+esc(format(m.value)+' '+m.unit)+'</span>',esc(m.factor==null?'未换算':'× '+m.factor),
      esc((m.source.kind==='SPREADSHEET'?'设计表':m.source.kind)+' / '+m.source.file_name)+'<small>'+esc(m.source.entity_path.length?'对象 '+m.source.entity_path.join(' → '):m.source.row?'原文件第'+m.source.row+'行':'参数文件')+'</small>'+(m.source.role_basis.evidence_ref?'<small>'+esc(m.source.role_basis.evidence_ref)+'</small>':'')+'<span class="basis '+m.unit_basis.kind.toLowerCase()+'">'+esc(bases[m.unit_basis.kind])+'</span>'
    ]));
    $('data-issues').innerHTML=p.current.issues.length?p.current.issues.map(i=>'<li>'+esc(i.path+'：'+i.message)+'</li>').join(''):'<li>结构与单位信息完整。</li>';
    $('canonical-json').textContent=JSON.stringify(p.current,null,2);
    $('export-design').href='/api/projects/'+p.id+'/export';
    $('export-csv').href='/api/projects/'+p.id+'/export?format=csv';
    $('check-result').hidden=true;
    $('check-state').textContent=p.latest_check_state==='CURRENT'?'当前数据版本已有检查记录':p.latest_check_state==='STALE'?'输入或规则已变化。旧报告保留为历史快照，请重新检查。':'当前数据版本尚未检查';
    $('check-state').classList.toggle('stale',p.latest_check_state==='STALE');
    $('revision-history').innerHTML=p.revisions.map(r=>`<div class="history-item"><strong>v${r.number} · ${esc(reasons[r.reason]??r.reason)}</strong><br>${esc(r.created_at)}<br><a href="/api/projects/${p.id}/export?revision=${r.number}">下载此版数据</a></div>`).join('');
    $('check-history').innerHTML=p.checks.length?p.checks.map(c=>`<div class="history-item"><strong>数据 v${c.revision} · ${c.current?'当前有效':'历史快照'}</strong><br>${esc(c.created_at)}<br><a href="/api/projects/reports/${c.id}" target="_blank" rel="noopener">查看报告 ↗</a><a href="/api/projects/reports/${c.id}/data">JSON</a></div>`).join(''):'<p class="sidebar-note">暂无检查记录</p>';
    refreshSourceAudit(p);
    controls();
  }
  async function loadProject(id){
    const sequence=++loadSequence;
    if(!id){history.replaceState(null,'','/projects');try{localStorage.removeItem('cad-last-project');}catch{}project=null;$('project-workspace').hidden=true;$('project-empty').hidden=false;clearFile();controls();return;}
    const p=await api('/api/projects/'+encodeURIComponent(id));
    if(sequence!==loadSequence)return;
    clearFile();renderProject(p);
    const url=new URLSearchParams({project:p.id});if(entryQuery.get('flow')==='1')url.set('flow','1');
    if(readingLink())for(const key of ['drawing','reader','reading_result'])if(entryQuery.has(key))url.set(key,entryQuery.get(key));
    history.replaceState(null,'','/projects?'+url);try{localStorage.setItem('cad-last-project',p.id);}catch{}
    if(p.latest_check_state==='CURRENT'){
      const view=await api('/api/projects/reports/'+p.checks[0].id+'/view');
      if(sequence===loadSequence&&!dirty)renderCheck(view.report,view.assessment);
    }
  }
  async function refreshSourceAudit(p){
    try{
      const result=await api('/api/projects/'+p.id+'/source-audit');
      if(project?.id===p.id&&project.head_revision===result.revision)renderSourceAudit(result.audit);
    }catch(error){if(project?.id===p.id)notify('资料对照记录未加载：'+error.message,true);}
  }
  function renderSourceAudit(a){
    $('source-audit-section').hidden=!a;if(!a)return;
    const matches=a.checks.filter(c=>c.outcome==='MATCH').length;
    $('source-audit-status').textContent=a.current?'对应当前数据':'历史记录 · 需重新核对';
    $('source-audit-notice').textContent=a.notice;
    $('source-audit-summary').innerHTML=`<span><b>${a.summary.measurements}</b>项参数</span><span><b>${a.summary.horizontal_curves}</b>条平曲线</span><span><b>${a.summary.vertical_curves}</b>条竖曲线</span><span><b>${matches}/${a.checks.length}</b>数值一致</span>`;
    $('source-conflicts').innerHTML=a.conflicts.map(t=>'<li>'+esc(t)+'</li>').join('');
    $('source-limits').innerHTML=a.limits.map(t=>'<li>'+esc(t)+'</li>').join('');
    $('source-checks').innerHTML=table(['核对内容','表格值','对照值','差值 / 容差','结果'],a.checks.map(c=>[
      esc(c.label)+(c.detail?'<small>'+esc(c.detail)+'</small>':''),esc(Number(c.actual.toPrecision(12))),esc(Number(c.reference.toPrecision(12))),
      esc(Number(c.difference.toPrecision(5))+' / '+c.tolerance),
      '<span class="'+(c.outcome==='MATCH'?'good':'bad')+'">'+(c.outcome==='MATCH'?'数值一致':'有差异')+'</span>'
    ]));
    $('source-files').innerHTML=table(['文件','原件摘要状态','SHA256'],a.sources.map(s=>[esc(s.file_name),s.intact?'与导入时一致':'缺失或变化',esc(s.sha256)]));
  }
  function flowStep(number){document.querySelectorAll('.flow-progress li').forEach((item,index)=>{if(index===number-1)item.setAttribute('aria-current','step');else item.removeAttribute('aria-current');});}
  function filterCheckRows(){
    const only=$('only-attention').checked;
    $('check-table').querySelectorAll('tbody tr').forEach(row=>{row.hidden=only&&row.querySelector('[data-result-status="MEETS_REQUIREMENT"]')!==null;});
    $('attention-empty').hidden=!only||!!$('check-table').querySelector('tbody tr:not([hidden])');
  }
  $('only-attention').addEventListener('change',filterCheckRows);
  function sharedConditionReasons(results){
    // Only repeated project conditions are shared. Unit, object, rule and
    // applicability defects remain in each affected row even if wording repeats.
    const eligible=new Set(['设计速度','正常条件','海拔','冰雪地区情况','路段类型','例外采用情况'].map(name=>name+'的来源未填写，请补充设计说明或填写依据。'));
    eligible.add('当前使用模拟条件；实际项目请按设计说明填写条件后重新检查。');
    eligible.add('设计速度未填写，无法选择规范表格列。');
    const counts=new Map();for(const row of results)for(const reason of new Set(row.reasons))if(eligible.has(reason))counts.set(reason,(counts.get(reason)||0)+1);
    return new Map([...counts].filter(([,count])=>count>1).map(([reason,count],index)=>[reason,{number:index+1,count}]));
  }
  function renderCheck(r,assessment){
    flowStep(4);
    $('check-result').hidden=false;const summary=assessment.summary,byId=new Map(assessment.results.map(v=>[v.id,v]));
    $('check-summary').innerHTML=assessment.summary_items.map(x=>`<span class="result-badge ${esc(x.tone)}"><b>${x.count}</b>${esc(x.label)}</span>`).join('');
    $('formal-summary').textContent=assessment.notice;
    $('assessment-conditions').textContent=assessment.condition_notice;
    $('assessment-legend').innerHTML=assessment.legend.map(x=>'<li>'+esc(x)+'</li>').join('');
    const shared=sharedConditionReasons(assessment.results);
    let sharedBox=$('shared-conditions');if(!sharedBox){sharedBox=document.createElement('aside');sharedBox.id='shared-conditions';sharedBox.className='shared-conditions';$('common-pending').before(sharedBox);}
    sharedBox.hidden=!shared.size;
    sharedBox.innerHTML=shared.size?'<h3>多项共用的条件说明</h3><ol>'+[...shared].map(([reason,item])=>`<li id="shared-condition-${item.number}"><strong>说明 ${item.number} · 影响 ${item.count} 项：</strong>${esc(reason)}</li>`).join('')+'</ol><p>各参数行标明适用的说明编号。补齐这些条件后重新检查；单项问题仍列在对应参数下。</p>':'';
    const pending=[...new Set(assessment.results.flatMap(v=>v.reasons).filter(reason=>!shared.has(reason)))];$('common-pending').hidden=!pending.length;
    $('pending-reasons').innerHTML=pending.map(p=>'<li>'+esc(p)+'</li>').join('');
    $('check-table').innerHTML=table(['指标 / 对象','输入值','规范值','结果与原因','规范依据'],r.results.map(row=>{
      const a=byId.get(row.id);
      const local=a.reasons.filter(reason=>!shared.has(reason)),common=a.reasons.filter(reason=>shared.has(reason)).map(reason=>shared.get(reason).number);
      let reasons=local.length?'<p class="condition-reason">'+local.map(esc).join('；')+'</p>':'';
      if(common.length)reasons+='<p class="shared-condition-links">共用条件见说明 '+common.map(n=>`<a href="#shared-condition-${n}">${n}</a>`).join('、')+'。</p>';
      let explanation=(a.reasons.length?reasons+(a.comparison_status?'<p>按所填条件比较：'+esc(a.comparison_label)+'</p>':''):'')+'<p>'+esc(a.explanation)+'</p>';
      if(!(common.length&&!local.length&&a.status==='CONDITIONS_UNCONFIRMED'))explanation+='<p class="result-advice">'+esc(a.advice)+'</p>';
      if(a.status==='MEETS_REQUIREMENT')explanation='<details><summary>查看比较过程</summary>'+explanation+'</details>';
      return [esc(row.title)+'<small>'+esc(row.id)+'</small><details class="row-trace"><summary>定位与原始标注</summary><p>'+esc(a.location)+'</p><p>'+esc(a.annotation)+'</p><p>'+a.assumptions.map(esc).join('；')+'</p></details>',
      esc(format(row.input_value)+' '+row.input_unit),esc(a.threshold_text).replaceAll('；','<br>'),
      '<span data-result-status="'+esc(a.status)+'" class="result-badge '+esc(a.tone)+'">'+esc(a.label)+'</span>'+explanation+'<button type="button" class="ai-row-question" data-ai-item="'+esc(row.id)+'">问 AI 这一项</button>',
      (row.source?`<a href="/documents?document=${esc(row.source.document_id)}&page=${Number(row.source.pdf_page)}" target="_blank" rel="noopener">${esc(a.basis_text)}</a>`:esc(a.basis_text))+(a.source_note&&a.status!=='MEETS_REQUIREMENT'?'<details class="source-note"><summary>表注与适用说明</summary><p>'+esc(a.source_note)+'</p></details>':'')];
    }));
    $('check-table').querySelector('table')?.classList.add('assessment-table');
    filterCheckRows();
    const formal=r.formal_summary;$('formal-audit-record').textContent=formal?'规则和对象记录：完整 '+(formal.PASS+formal.FAIL)+' 项 · 信息不足 '+formal.NEEDS_REVIEW+' 项。详细来源保存在导出数据中。':'此历史记录未包含规则和对象汇总。';
    const root='/api/projects/reports/'+r.id;
    $('check-links').innerHTML=`<a href="${root}" target="_blank" rel="noopener">查看报告 / 打印PDF ↗</a><a href="${root}?download=true">导出HTML</a><a href="${root}/view?download=true">导出完整结果JSON</a>`;
    $('check-state').textContent='数据 v'+r.data_revision+' · 本次检查已完成';$('check-state').classList.remove('stale');
    lastResult={summary,summaryText:assessment.summary_text,url:root};guidance();
    window.ProjectAI?.setReport(r.id);
  }
  $('check-table').addEventListener('click',e=>{const b=e.target.closest('[data-ai-item]');if(b)window.ProjectAI?.focusItem(b.dataset.aiItem);});
  async function checkCurrent(){
    const id=project.id;notify('正在计算规则值并生成报告…');
    const r=await api('/api/projects/'+id+'/check',{expected_revision:project.head_revision});
    const view=await api('/api/projects/reports/'+r.id+'/view');
    renderProject(await api('/api/projects/'+id));renderCheck(view.report,view.assessment);$('check-section').scrollIntoView({block:'start'});notify('检查完成，可以查看或导出报告。');
  }
  const removal=window.ListActions({key:'removed-project-batch',undoButton:$('undo-project-delete'),
    batchUrl:'/api/projects/remove-batch',removeUrl:id=>'/api/projects/'+id+'/remove',restoreUrl:batch=>'/api/projects/removed/'+batch+'/restore',
    refresh:async (kind,rows=[])=>{if(kind==='remove'){projectBatch?.clear();if(rows.some(r=>r.member_ids.includes(project?.id)))await loadProject(null);}await reloadList(project?.id);controls();},notify,run:operation});
  projectBatch=window.ListBatch($('project-batch'),{onDelete:rows=>operation(()=>removal.removeMany(rows))});
  $('delete-project').addEventListener('click',()=>operation(()=>removal.remove(listedProjects.find(p=>p.id===project?.id))));
  $('create-form').addEventListener('submit',event=>{event.preventDefault();operation(async()=>{
    const p=await api('/api/projects',{title:$('project-name').value.trim()});
    await reloadList(p.id);await loadProject(p.id);$('project-name').value='';notify('项目已创建，可以导入DWG图纸或设计参数文件。');
  });});
  $('project-list').addEventListener('change',()=>operation(async()=>{await loadProject($('project-list').value);notify('');}));
  $('project-cad-file').addEventListener('change',()=>operation(async()=>{
    const file=$('project-cad-file').files[0];if(!file)return;
    if(!/\.(dwg|dxf)$/i.test(file.name)||file.size>32*1024*1024)throw new Error('请选择32MB以内的DWG或DXF图纸。');
    const target=project?.id;notify('正在将图纸上传至本机，随后打开CAD读取工作台…');
    const response=await fetch('/api/cad/drawings?filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
    const job=await response.json();if(!response.ok)throw new Error(typeof job.detail==='string'?job.detail:'图纸上传未完成。');
    location.assign('/cad?drawing='+encodeURIComponent(job.id)+(target?'&target_project='+encodeURIComponent(target):''));
  }));
  $('design-file').addEventListener('change',async()=>{
    const sequence=++fileSequence;chosen=null;$('csv-panel').hidden=true;controls();
    const file=$('design-file').files[0];if(!file)return;
    try{
      if(file.size>256*1024)throw new Error('文件超过256KB。');
      const format=file.name.toLowerCase().endsWith('.csv')?'csv':file.name.toLowerCase().endsWith('.json')?'json':null;
      if(!format)throw new Error('请选择JSON或CSV。');
      let content;
      try{content=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());}
      catch{throw new Error('请将文件另存为UTF-8编码，再导入JSON或CSV。');}
      if(sequence!==fileSequence)return;
      let preview=null;
      if(format==='csv'){
        preview=await api('/api/projects/csv/preview',undefined,{method:'POST',headers:{'Content-Type':'text/csv'},body:content});
        if(sequence!==fileSequence)return;
        $('csv-panel').hidden=false;
        $('csv-info').textContent='共'+preview.row_count+'项。确认必填字段对应后点击“导入并保存”。'+(preview.ambiguous_fields.length?'存在同义列冲突，请手动选择：'+preview.ambiguous_fields.join('、'):'');
        $('csv-mapping').innerHTML=preview.fields.map(f=>`<div><label for="mapping-${f}">${esc(f)}${preview.required_fields.includes(f)?' *':''}</label><select id="mapping-${f}" data-field="${esc(f)}"><option value="">不映射</option>${preview.headers.map(h=>`<option value="${esc(h)}"${preview.suggested_mapping[f]===h?' selected':''}>${esc(h)}</option>`).join('')}</select></div>`).join('');
        $('csv-preview').innerHTML=table(['原文件行',...preview.headers],preview.preview.map(r=>[esc(r.row),...preview.headers.map(h=>esc(r.values[h]))]));
        const modeColumn=preview.suggested_mapping.mode,mode=modeColumn?preview.preview[0].values[modeColumn]:'SIMULATION';
        $('csv-mode').value=mode==='ACTUAL'?'ACTUAL':'SIMULATION';
      }
      chosen={format,filename:file.name,content};notify('已选择 '+file.name+'，尚未写入项目。');
    }catch(error){if(sequence===fileSequence)notify(error.message,true);}finally{controls();}
  });
  $('import-file').addEventListener('click',()=>operation(async()=>{
    if(!chosen||!project)return;
    const mapping={};for(const select of $('csv-mapping').querySelectorAll('select[data-field]'))if(select.value)mapping[select.dataset.field]=select.value;
    const p=await api('/api/projects/'+project.id+'/import',{...chosen,expected_revision:project.head_revision,mapping,csv_mode:$('csv-mode').value});
    clearFile();renderProject(p);await reloadList(p.id);notify(p.save.changed?'已保存数据 v'+p.head_revision+'。旧检查保留在历史中。':'数据内容未变化，保持当前版本。');
  }));
  function conditionsChanged(){window.ProjectAI?.setReport(null);flowStep(3);dirty=true;lastResult=null;$('mode-label').textContent=$('condition-mode').value==='SIMULATION'?'条件演示 · 尚未保存':'实际资料 · 尚未保存';$('conditions-state').textContent='条件尚未保存';$('check-result').hidden=true;$('check-state').textContent='条件正在编辑。保存后再按新版本检查。';controls();}
  $('conditions-form').addEventListener('input',conditionsChanged);
  $('use-demo-conditions').addEventListener('click',()=>{
    if(busy||!project?.current)return;
    for(const [id,value] of Object.entries({'condition-mode':'SIMULATION','condition-speed':'60','condition-normal':'true','condition-elevation':'100','condition-ice':'false','condition-segment':'OPEN_ROAD','condition-exception':'false'}))$(id).value=value;
    demoDraft=true;previousMode='SIMULATION';$('condition-note').value='模拟条件：60km/h、正常条件、海拔100m、非冰雪、普通路段、无例外；不是图纸实际设计条件。';
    $('condition-route-hint').textContent='已填入演示假设：60 km/h、正常条件、海拔100 m、非冰雪、普通路段、无例外。可以修改；原图参数和单位保持不变。';
    conditionsChanged();window.CadFlow?.focus('conditions-section');
  });
  function useActual(){
    if(previousMode==='SIMULATION'){
      const fields={design_speed_kmh:['condition-speed',''],normal_conditions:['condition-normal',''],elevation_m:['condition-elevation',''],icy_snow_region:['condition-ice',''],segment_context:['condition-segment','UNKNOWN'],approved_exception:['condition-exception','']};
      for(const [key,[id,empty]] of Object.entries(fields))if(demoDraft||project.current.design.provenance['conditions.'+key]?.kind==='ASSUMED')$(id).value=empty;
      $('condition-note').value='';$('condition-route-hint').textContent='已切换为实际资料。演示假设已清空，请按任务书或设计说明填写。';
    }else $('condition-route-hint').textContent='按任务书或设计说明填写；不清楚的项目可以留空，检查结果会指出缺失项。';
    demoDraft=false;previousMode='ACTUAL';$('condition-mode').value='ACTUAL';conditionsChanged();
  }
  $('use-real-conditions').addEventListener('click',()=>{if(!busy&&project?.current){useActual();window.CadFlow?.focus('condition-speed');}});
  $('condition-mode').addEventListener('change',()=>{if($('condition-mode').value==='ACTUAL')useActual();else{previousMode='SIMULATION';$('condition-route-hint').textContent='当前按假设条件演示；请填写要比较的设计速度及其他条件。';}});
  $('conditions-form').addEventListener('submit',event=>{event.preventDefault();if(!project?.current){notify('请等待项目数据加载完成。');return;}operation(async()=>{
    if(!dirty){await checkCurrent();return;}
    const number=id=>$(id).value===''?null:Number($(id).value),bool=id=>$(id).value===''?null:$(id).value==='true';
    const p=await api('/api/projects/'+project.id+'/conditions',{expected_revision:project.head_revision,mode:$('condition-mode').value,
      conditions:{design_speed_kmh:number('condition-speed'),normal_conditions:bool('condition-normal'),length_unit:$('condition-unit').value,
        elevation_m:number('condition-elevation'),icy_snow_region:bool('condition-ice'),segment_context:$('condition-segment').value,approved_exception:bool('condition-exception')},evidence_note:$('condition-note').value});
    renderProject(p);await reloadList(p.id);await checkCurrent();
  });});
  $('check-links').addEventListener('click',e=>{if(e.target.closest('a'))flowStep(5);});
  $('check-project').addEventListener('click',()=>operation(checkCurrent));
  // Keep complete normative notes in PDF/print, then restore the screen state.
  let printNotes=null;
  window.addEventListener('beforeprint',()=>{if(printNotes)return;printNotes=[...document.querySelectorAll('details.source-note')].map(node=>[node,node.open]);for(const [node] of printNotes)node.open=true;});
  window.addEventListener('afterprint',()=>{for(const [node,opened] of printNotes||[])node.open=opened;printNotes=null;});
  controls();
  (async()=>{try{schema=await api('/api/projects/schema');const wanted=new URLSearchParams(location.search).get('project');await reloadList(wanted);
    if(wanted){$('project-list').value=wanted;await loadProject(wanted);if(project.removed_from_list)notify('此项目已从列表删除，历史链接仍可查看。');}controls();
  }catch(error){notify(error.message,true);}})();
})();
