(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const entryQuery=new URLSearchParams(location.search),entryProject=entryQuery.get('project'),entryDrawing=entryQuery.get('drawing'),entryReader=entryQuery.get('reader');
  function readingLink(){
    if(!project)return null;
    const saved=project.detail_source?.reading,fromReader=project.id===entryProject&&['cad','drawing-review'].includes(entryReader);
    const drawing=saved?.drawing_id||(fromReader&&entryDrawing);
    if(!/^[a-f0-9]{32}$/.test(drawing||''))return null;
    const analysis=saved?.analysis_id||(fromReader&&entryQuery.get('analysis'));
    const result=saved?.interpretation_id||(fromReader&&entryQuery.get('reading_result'));
    const mode=(saved?saved.interpretation_id:entryReader==='drawing-review')?'annotations':'geometry';
    const q=new URLSearchParams({drawing,target_project:project.id,mode,flow:'1'});
    if(mode==='geometry'){
      q.set('geometric','1');if(/^[a-f0-9]{32}$/.test(analysis||''))q.set('analysis',analysis);
    }else if(/^[a-f0-9]{32}$/.test(result||''))q.set('interpretation',result);
    return '/cad?'+q+(q.has('analysis')?'#analysis-panel':'');
  }
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const bases={UNKNOWN:'未知',FILE_DECLARED:'文件声明',USER_RECORDED:'使用者记录',INFERRED:'程序推断',ASSUMED:'模拟假设'};
  const outcomes={MEETS:'达到规则值',BELOW_MIN:'低于规则值',ABOVE_MAX:'高于上限',NEEDS_REVIEW:'信息不足'};
  let project=null, schema=null, chosen=null, dirty=false, busy=false, loadSequence=0,fileSequence=0,lastResult=null,demoDraft=false,previousMode='ACTUAL' ;
  const notify=(text,error=false)=>{$('project-message').textContent=text;$('project-message').classList.toggle('error',error);};
  async function api(url, data, options={}){
    const response=await fetch(url,{...options,...(data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})});
    const result=await response.json();
    if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'请求未完成，请检查输入或刷新项目。');
    return result;
  }
  function missingConditions(){
    const fields=[['condition-speed','设计速度'],['condition-normal','正常采用条件']];
    if(project?.current?.normalized_measurements.some(m=>m.source.kind==='CAD'&&(m.value==null||m.unit_basis.kind==='UNKNOWN'))&&$('condition-unit').value==='UNKNOWN')fields.push(['condition-unit','CAD 原始长度单位']);
    if(project?.current?.normalized_measurements.some(m=>m.metric==='max_grade'))fields.push(['condition-elevation','海拔'],['condition-ice','冰雪地区'],['condition-segment','路段类型'],['condition-exception','是否采用例外条件']);
    return fields.filter(([id])=>!$(id).value||$(id).value==='UNKNOWN');
  }
  function guidance(){
    const flow=window.CadFlow;if(!flow)return;
    if(busy){flow.set({step:3,title:'正在保存或计算',detail:$('project-message').textContent||'请稍候，完成后将显示比较结果。',label:'处理中，请稍候…',disabled:true});return;}
    if(!project){flow.set({step:1,title:'先选择一个项目或上传新文件',detail:'已有项目可以从左侧打开；从头开始时，上传自己的图纸即可。',label:'从新文件开始 →',action:()=>location.assign('/start')});return;}
    if(!project.current){flow.set({step:2,title:'项目已创建，接下来导入图纸',detail:'上传一份DWG或DXF，或者导入已经整理好的参数文件。',label:'选择图纸文件 →',action:()=>$('project-cad-file').click()});return;}
    if(lastResult&&!dirty){const actions=lastResult.actions||[];flow.set({step:4,title:actions.length?'检查结果已生成，还有 '+actions.length+' 处信息需要补充':'检查完成：'+lastResult.summaryText,detail:actions.length?actions.map(a=>a.reason).join('；'):'数值比较已完成。点击查看结果，再选一项打开规范原文。',label:actions.length?'查看缺项并补填 →':'查看检查结果 →',action:()=>flow.focus(actions.length?'common-pending':'check-section'),secondary:{label:'查看完整报告',action:()=>window.ToolNav.openTab(lastResult.url)}});return;}
    const missing=missingConditions(),simulation=$('condition-mode').value==='SIMULATION';
    flow.set({step:3,title:missing.length?'补充设计条件':simulation?'演示条件已就绪，可以开始检查':'设计条件已就绪，可以开始检查',detail:missing.length?'还需填写：'+missing.map(x=>x[1]).join('、')+'。也可选择“使用课程演示条件”进行方案比较。':simulation?'本次按页面中的假设条件计算，结果会明确标为条件演示。点击下方按钮保存并查看数值比较。':'点击下方按钮，保存当前条件并检查已读取的参数。',label:missing.length?'填写设计条件 →':simulation?'按模拟条件检查 →':'开始规则检查 →',action:()=>missing.length?flow.focus(missing[0][0]):$('conditions-form').requestSubmit(),secondary:{label:missing.length?'使用模拟条件':'查看已读取参数',action:()=>missing.length?$('use-demo-conditions').click():flow.focus('measurements')}});
  }
  function controls(){
    $('project-list').disabled=busy;
    $('import-file').disabled=busy||!project||!chosen;
    $('design-file').disabled=busy||!project;
    $('project-cad-file').disabled=busy||!project;
    $('open-cad-workbench').href=project?'/cad?target_project='+encodeURIComponent(project.id):'/start';
    $('detail-enable-all').disabled=busy||!project?.current;
    $('save-conditions').disabled=busy||!project?.current;
    $('check-project').disabled=busy||dirty||!project?.current;
    for(const id of ['use-demo-conditions','use-real-conditions'])$(id).disabled=busy||!project?.current;
    for(const input of $('conditions-form').querySelectorAll('input,select'))input.disabled=busy;
    $('save-conditions').textContent=dirty?'开始检查 →':'按当前条件开始检查 →';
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
  function clearFile(){++fileSequence;chosen=null;$('design-file').value='';$('project-cad-file').value='';$('csv-panel').hidden=true;}
  async function reloadList(id){
    const result=await api('/api/projects'+(id?'?selected='+encodeURIComponent(id):''));
    $('project-list').innerHTML='<option value="">选择项目…</option>'+result.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.title)} · v${p.head_revision}</option>`).join('');
    if(id)$('project-list').value=id;
    return result.projects;
  }
  function renderProject(p){
    window.DrawingLocator?.setReport(null);
    window.ProjectAI?.setReport(null);
    project=p;dirty=false;lastResult=null;demoDraft=false;
    $('import-panel').open=!p.current;$('import-panel').hidden=!!p.current;
    $('project-reports').href='/reports?project='+encodeURIComponent(p.id);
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
    window.DetailModules.render(data,schema.detail_modules,p.detail_source);
    previousMode=data.mode;
    $('condition-route-hint').textContent=data.mode==='SIMULATION'?'当前是条件演示；数值按本页所填假设进行比较。':'';
    const hasGrade=p.current.normalized_measurements.some(m=>m.metric==='max_grade');
    $('condition-extra').hidden=!hasGrade;$('condition-extra').open=hasGrade;
    $('measurements').innerHTML=table(['指标 / 对象','原始值','换算后','换算系数','来源 / 单位依据'],p.current.normalized_measurements.map(m=>[
      esc(schema.metrics[m.metric]??m.metric)+'<details class="row-trace"><summary>对象来源</summary>'+esc(m.id)+'</details>',
      '<span class="numeric">'+esc(format(m.raw_value)+' '+m.raw_unit)+'</span>',
      '<span class="numeric">'+esc(format(m.value)+' '+m.unit)+'</span>',esc(m.factor==null?'未换算':'× '+m.factor),
      esc((m.source.kind==='SPREADSHEET'?'设计表':m.source.kind)+' / '+m.source.file_name)+'<small>'+esc(m.source.entity_path.length?'对象 '+m.source.entity_path.join(' → '):m.source.row?'原文件第'+m.source.row+'行':'参数文件')+'</small>'+(m.source.role_basis.evidence_ref?'<small>'+esc(m.source.role_basis.evidence_ref)+'</small>':'')+'<span class="basis '+m.unit_basis.kind.toLowerCase()+'">'+esc(bases[m.unit_basis.kind])+'</span>'
    ]));
    $('data-issues').innerHTML=p.current.issues.length?p.current.issues.map(i=>'<li>'+esc(i.path+'：'+i.message)+'</li>').join(''):'<li>结构与单位信息完整。</li>';
    $('check-result').hidden=true;
    $('check-state').textContent=p.latest_check_state==='CURRENT'?'当前数据版本已有检查记录':p.latest_check_state==='STALE'?'输入或规则已变化。旧报告保留为历史快照，请重新检查。':'当前数据版本尚未检查';
    $('check-state').classList.toggle('stale',p.latest_check_state==='STALE');
    controls();
  }
  async function loadProject(id){
    const sequence=++loadSequence, target=location.hash.slice(1);
    if(!id){history.replaceState(null,'','/projects');try{localStorage.removeItem('cad-last-project');}catch{}project=null;$('project-workspace').hidden=true;$('project-empty').hidden=false;clearFile();controls();return;}
    const p=await api('/api/projects/'+encodeURIComponent(id));
    if(sequence!==loadSequence)return;
    clearFile();renderProject(p);
    const url=new URLSearchParams({project:p.id});if(entryQuery.get('flow')==='1')url.set('flow','1');
    if(readingLink())for(const key of ['drawing','reader','reading_result','analysis'])if(entryQuery.has(key))url.set(key,entryQuery.get(key));
    if(p.id===entryProject&&entryQuery.has('detail_item'))url.set('detail_item',entryQuery.get('detail_item'));history.replaceState(null,'','/projects?'+url+(p.id===entryProject?location.hash:''));try{localStorage.setItem('cad-last-project',p.id);}catch{}
    if(p.latest_check_state==='CURRENT'){
      const view=await api('/api/projects/reports/'+p.checks[0].id+'/view');
      if(sequence===loadSequence&&!dirty)renderCheck(view.report,view.assessment,view.detail_html);
    }
    if(sequence===loadSequence&&target){
      if(entryQuery.get('detail_item'))window.DetailModules.focusItem(entryQuery.get('detail_item'));
      if($(target))window.CadFlow?.focus(entryQuery.get('detail_item')&&target==='detail-settings'?'detail-editor':target);
    }
  }
  function flowStep(number){document.querySelectorAll('.flow-progress li').forEach((item,index)=>{if(index===number-1)item.setAttribute('aria-current','step');else item.removeAttribute('aria-current');});}
  function filterCheckRows(){
    const only=$('only-attention').checked;
    $('check-table').querySelectorAll('tbody tr').forEach(row=>{row.hidden=only&&row.querySelector('[data-result-status="MEETS_REQUIREMENT"]')!==null;});
    $('attention-empty').hidden=!only||!!$('check-table').querySelector('tbody tr:not([hidden])');
  }
  $('only-attention').addEventListener('change',filterCheckRows);
  function renderCheck(r,assessment,detailHtml=""){
    window.DrawingLocator?.setReport(r.id);
    $("detail-check-results").innerHTML=detailHtml;
    $('detail-results-panel').hidden=!detailHtml;$('detail-results-panel').open=!!detailHtml;
    flowStep(4);
    $('check-result').hidden=false;const summary=assessment.summary,byId=new Map(assessment.results.map(v=>[v.id,v]));
    $('check-summary').innerHTML=assessment.summary_items.map(x=>`<span class="result-badge ${esc(x.tone)}"><b>${x.count}</b>${esc(x.label)}</span>`).join('');
    $('formal-summary').textContent=assessment.notice;
    $('assessment-conditions').textContent=assessment.condition_notice;
    $('assessment-legend').innerHTML=assessment.legend.map(x=>'<li>'+esc(x)+'</li>').join('');
    const objectName=id=>assessment.object_labels?.[id]??id;
    const actions=assessment.required_actions||[];
    const shared=new Map(actions.map((a,i)=>[a.reason,{number:i+1,count:a.count}]));
    $('common-pending').hidden=!actions.length;
    $('pending-reasons').innerHTML=actions.map((a,i)=>`<li id="shared-condition-${i+1}"><div><strong>${esc(a.reason)}</strong><small>影响 ${a.count} 项${a.item_id?' · '+esc(objectName(a.item_id)):''}</small></div><button type="button" class="button secondary" data-missing-target="${esc(a.target)}" data-missing-item="${esc(a.item_id||'')}">${esc(a.label)} →</button></li>`).join('');
    $('check-table').innerHTML=table(['指标 / 对象','输入值','规范值','结果与原因','规范依据'],r.results.map(row=>{
      const a=byId.get(row.id);
      const resultSource=a.source||row.source;
      const local=a.reasons.filter(reason=>!shared.has(reason)),common=a.reasons.filter(reason=>shared.has(reason)).map(reason=>shared.get(reason).number);
      let reasons=local.length?'<p class="condition-reason">'+local.map(esc).join('；')+'</p>':'';
      if(common.length)reasons+='<p class="shared-condition-links"><a href="#common-pending">查看上方缺项并补填 ↑</a></p>';
      let explanation=(a.reasons.length?reasons+(a.comparison_status?'<p>按所填条件比较：'+esc(a.comparison_label)+'</p>':''):'')+'<p>'+esc(a.explanation)+'</p>';
      if(!(common.length&&!local.length&&a.status==='CONDITIONS_UNCONFIRMED'))explanation+='<p class="result-advice">'+esc(a.advice)+'</p>';
      if(a.status==='MEETS_REQUIREMENT')explanation='<details><summary>查看比较过程</summary>'+explanation+'</details>';
      const locator=row.design_source?.kind==='CAD'?'<button type="button" class="drawing-locate" data-locate-item="'+esc(row.id)+'">在原图中查看</button>':'';
      return ['<strong>'+esc(objectName(row.id))+'</strong><br>'+esc(a.display_title||row.title)+locator+'<details class="row-trace"><summary>定位与原始标注</summary><p>'+esc(a.location)+'</p><p>'+esc(a.annotation)+'</p><p>'+a.assumptions.map(esc).join('；')+'</p></details>',
      esc(a.design_value_text||(format(row.input_value)+' '+row.input_unit)).replaceAll('\n','<br>'),esc(a.threshold_text).replaceAll('；','<br>'),
      '<span data-result-status="'+esc(a.status)+'" class="result-badge '+esc(a.tone)+'">'+esc(a.label)+'</span>'+explanation+'<button type="button" class="ai-row-question" data-ai-item="'+esc(row.id)+'">问 AI 这一项</button>',
      (resultSource?`<a href="/documents?document=${esc(resultSource.document_id)}&page=${Number(resultSource.pdf_page)}" target="_blank" rel="noopener">${esc(a.basis_text)}</a>`:esc(a.basis_text))+(a.source_note&&a.status!=='MEETS_REQUIREMENT'?'<details class="source-note"><summary>表注与适用说明</summary><p>'+esc(a.source_note)+'</p></details>':'')];
    }));
    $('check-table').querySelector('table')?.classList.add('assessment-table');
    filterCheckRows();
    const root='/api/projects/reports/'+r.id;
    $('check-links').innerHTML=`<a href="${root}" target="_blank" rel="noopener">查看本次完整结果 ↗</a>`;
    $('check-state').textContent='数据 v'+r.data_revision+' · 本次检查已完成';$('check-state').classList.remove('stale');
    lastResult={summary,summaryText:assessment.summary_text,url:root,actions};guidance();
    window.ProjectAI?.setReport(r.id);
  }
  $('pending-reasons').addEventListener('click',e=>{
    const button=e.target.closest('[data-missing-target]');if(!button)return;
    if(button.dataset.missingItem)window.DetailModules.focusItem(button.dataset.missingItem);
    window.CadFlow?.focus(button.dataset.missingItem?'detail-editor':button.dataset.missingTarget);
  });
  async function checkCurrent(){
    const id=project.id;notify('正在计算规则值并生成报告…');
    const r=await api('/api/projects/'+id+'/check',{expected_revision:project.head_revision});
    const view=await api('/api/projects/reports/'+r.id+'/view');
    renderProject(await api('/api/projects/'+id));renderCheck(view.report,view.assessment,view.detail_html);$('check-section').scrollIntoView({block:'start'});notify('检查完成。先看一项输入值、规范值和比较原因，再打开原文依据。');
  }
  $('project-list').addEventListener('change',()=>{const id=$('project-list').value,url=id?'/projects?project='+encodeURIComponent(id):'/projects';if(project){$('project-list').value=project.id;window.ToolNav.openTab(url);}else if(id)location.assign(url);});
  $('project-cad-file').addEventListener('change',()=>operation(async()=>{
    if(!project)throw new Error('请先选择要补充材料的项目，或从“导入文件”新建项目。');
    const file=$('project-cad-file').files[0];if(!file)return;
    if(!/\.(dwg|dxf)$/i.test(file.name)||file.size>32*1024*1024)throw new Error('请选择32MB以内的DWG或DXF图纸。');
    const target=project.id;notify('正在为当前项目上传图纸，随后打开CAD读取工作台…');
    const response=await fetch('/api/cad/drawings?filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
    const job=await response.json();if(!response.ok)throw new Error(typeof job.detail==='string'?job.detail:'图纸上传未完成。');
    location.assign('/cad?drawing='+encodeURIComponent(job.id)+'&target_project='+encodeURIComponent(target));
  }));
  $('design-file').addEventListener('change',async()=>{
    const sequence=++fileSequence;chosen=null;$('csv-panel').hidden=true;controls();
    if(!project){$('design-file').value='';notify('请先选择要更新材料的项目。',true);return;}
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
        $('csv-info').textContent='共'+preview.row_count+'项。确认必填字段对应后点击“保存当前项目数据”。'+(preview.ambiguous_fields.length?'存在同义列冲突，请手动选择：'+preview.ambiguous_fields.join('、'):'');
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
    window.DetailModules.refresh();conditionsChanged();window.CadFlow?.focus('conditions-section');
  });
  function useActual(){
    if(previousMode==='SIMULATION'){
      const fields={design_speed_kmh:['condition-speed',''],normal_conditions:['condition-normal',''],elevation_m:['condition-elevation',''],icy_snow_region:['condition-ice',''],segment_context:['condition-segment','UNKNOWN'],approved_exception:['condition-exception','']};
      for(const [key,[id,empty]] of Object.entries(fields))if(demoDraft||project.current.design.provenance['conditions.'+key]?.kind==='ASSUMED')$(id).value=empty;
      $('condition-note').value='';$('condition-route-hint').textContent='已切换为实际资料。演示假设已清空，请按任务书或设计说明填写。';
    }else $('condition-route-hint').textContent='按任务书或设计说明填写；不清楚的项目可以留空，检查结果会指出缺失项。';
    demoDraft=false;previousMode='ACTUAL';$('condition-mode').value='ACTUAL';window.DetailModules.refresh();conditionsChanged();
  }
  $('use-real-conditions').addEventListener('click',()=>{if(!busy&&project?.current){useActual();window.CadFlow?.focus('condition-speed');}});
  $('condition-mode').addEventListener('change',()=>{if($('condition-mode').value==='ACTUAL')useActual();else{previousMode='SIMULATION';$('condition-route-hint').textContent='当前按假设条件演示；请填写要比较的设计速度及其他条件。';}});
  $('conditions-form').addEventListener('submit',event=>{event.preventDefault();if(!project?.current){notify('请等待项目数据加载完成。');return;}operation(async()=>{
    const number=id=>$(id).value===''?null:Number($(id).value),bool=id=>$(id).value===''?null:$(id).value==='true';
    const p=await api('/api/projects/'+project.id+'/conditions',{expected_revision:project.head_revision,mode:$('condition-mode').value,
      conditions:{design_speed_kmh:number('condition-speed'),normal_conditions:bool('condition-normal'),length_unit:$('condition-unit').value,
        elevation_m:number('condition-elevation'),icy_snow_region:bool('condition-ice'),segment_context:$('condition-segment').value,approved_exception:bool('condition-exception')},evidence_note:$('condition-note').value,detail_settings:window.DetailModules.collect()});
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
