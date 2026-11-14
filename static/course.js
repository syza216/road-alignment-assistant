(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const label = {MEETS:'达到规则值',BELOW_MIN:'低于规则值',ABOVE_MAX:'高于上限',NEEDS_REVIEW:'待核'};
  const sampleNames = {'sample-normal-60':'方案A','sample-conflicts-80':'方案B','sample-missing':'条件缺失示例','sample-millimeters':'毫米单位示例','sample-real-radii-assumed-80':'CAD半径示例'};
  const displayTitle = title => title.startsWith('仿真A') ? '方案A' : title.startsWith('仿真B') ? '方案B' : title.startsWith('仿真C') ? '条件缺失示例' : title.startsWith('仿真D') ? '毫米单位示例' : title.startsWith('仿真E') ? 'CAD半径示例' : title;
  function syncSpeed(data){
    const speed=data.conditions?.design_speed_kmh,select=$('lab-speed');
    for(const option of select.querySelectorAll('[data-custom]'))option.remove();
    if(speed!=null&&![...select.options].some(option=>option.value===String(speed))){const option=document.createElement('option');option.value=String(speed);option.textContent=String(speed)+'（未收录）';option.dataset.custom='true';select.append(option);}
    select.value=speed==null?'':String(speed);
  }
  let state = null;
  let sampleSequence = 0;
  const message = (id, text, error=false) => {$(id).textContent=text;$(id).classList.toggle('error',error);};
  async function api(url, data) {
    const response = await fetch(url,data===undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail==='string' ? result.detail : '请求未完成，请检查数据或刷新页面。');
    return result;
  }
  function reportLinks(id) {
    const root='/api/course/reports/'+encodeURIComponent(id);
    return `<a href="${root}" target="_blank" rel="noopener">查看报告 ↗</a><a href="${root}/html">导出HTML</a><a href="${root}/data">导出JSON</a>`;
  }
  function showStrategy() {
    const s=state.strategy, active=s.policy.include_related_conditions;
    $('active-strategy').textContent='当前策略：'+(active ? '关联适用条件' : '基础检索');
    $('rollback-strategy').disabled=!active;
    $('strategy-history').innerHTML=s.history.length ? '<table><thead><tr><th>时间</th><th>动作</th><th>策略</th></tr></thead><tbody>'+s.history.slice(-12).map(e=>`<tr><td>${esc(e.created_at.replace('T',' ').slice(0,19))}</td><td>${e.action==='PROMOTE'?'启用':'恢复'}</td><td>${e.policy.include_related_conditions?'关联适用条件':'基础检索'}</td></tr>`).join('')+'</tbody></table>' : '<p>暂无记录</p>';
  }
  async function refreshStatus() {
    state=await api('/api/course/status');
    $('chunk-count').textContent=state.chunk_count;
    showStrategy();
    return state;
  }
  async function selectSample() {
    const sequence=++sampleSequence;
    $('run-design').disabled=true;
    $('design-result').hidden=true;$('design-empty').hidden=false;
    $('design-report-links').innerHTML='';
    const sid=$('lab-sample').value;
    const sample=state.samples.find(s=>s.id===sid);
    $('sample-description').textContent=sid==='sample-real-radii-assumed-80' ? '原图半径参数 · 其余条件为模拟设定' : '';
    $('download-sample').href='/api/course/samples/'+encodeURIComponent(sid);
    try {
      const data=await api('/api/course/samples/'+encodeURIComponent(sid));
      if(sequence!==sampleSequence)return;
      $('lab-json').value=JSON.stringify(data,null,2);
      syncSpeed(data);
      $('run-design').disabled=false;message('design-message','数据已载入');
    } catch(error) {if(sequence===sampleSequence)message('design-message',error.message,true);}
  }
  function showDesign(report) {
    $('design-empty').hidden=true;$('design-result').hidden=false;
    const speed=report.input.conditions.design_speed_kmh;
    $('design-title').textContent=displayTitle(report.title)+' · '+(speed==null?'速度未提供':speed+' km/h');
    const s=report.summary;
    $('design-summary').innerHTML=`<span><b>${s.meets}</b> 达到</span><span><b>${s.outside}</b> 超出</span><span><b>${s.needs_review}</b> 待核</span>`;
    $('design-rows').innerHTML=report.results.map(r=>{
      const c=r.calculation,source=r.source;
      const style=r.outcome==='MEETS'?'good':r.outcome==='NEEDS_REVIEW'?'pending':'bad';
      const evidence=source ? `<a href="/api/course/evidence/${Number(source.pdf_page)}" target="_blank" rel="noopener">表 ${esc(source.table)} ↗<br>PDF ${source.pdf_page} / 印刷 ${esc(source.printed_page)}</a>`:'当前无规则';
      return `<tr><td>${esc(r.title)}${r.id!==r.metric?`<small>${esc(r.id)}</small>`:''}</td><td class="number">${esc(r.input_value??'缺失')} ${esc(r.input_unit)}</td><td class="number">${c?esc(c.comparator+' '+c.threshold+' '+c.unit):'—'}</td><td><span class="outcome ${style}">${label[r.outcome]}</span>${r.pending.length?`<p class="pending-detail">${r.pending.map(esc).join('；')}</p>`:''}</td><td>${evidence}</td></tr>`;
    }).join('');
    $('design-report-links').innerHTML=reportLinks(report.id);
  }
  function showExperiment(report) {
    $('experiment-result').hidden=false;
    const numeric=report.numeric,before=report.holdout.before,after=report.holdout.after;
    $('experiment-metrics').innerHTML=`<div><strong>${numeric.matched_cases}/${numeric.case_count}</strong><span>固定案例数值一致</span></div><div><strong>${report.feedback.length}</strong><span>反馈记录</span></div><div><strong>${report.regression.complete_evidence_count}/${report.regression.count}</strong><span>回归检查</span></div>`;
    const bar=(title,result,improved)=>`<div class="progress-row"><span>${title}</span><div class="progress-track"><div class="progress-bar ${improved?'improved':''}" style="width:${Math.max(0,Math.min(100,result.complete_evidence_rate*100))}%"></div></div><b>${result.complete_evidence_count}/${result.count}</b></div>`;
    $('evidence-progress').innerHTML='<h3>留出集证据完整性</h3>'+bar('调整前',before,false)+bar('调整后',after,true);
    $('experiment-report-links').innerHTML=reportLinks(report.id);
    $('experiment-detail').innerHTML='<table><thead><tr><th>条款</th><th>评价项</th><th>调整前 / 后</th></tr></thead><tbody>'+after.details.map((d,i)=>`<tr><td>${esc(d.clause)}</td><td>${esc(d.question)}</td><td>${before.details[i].correct?'完整':'缺证据'} / ${d.correct?'完整':'缺证据'}</td></tr>`).join('')+'</tbody></table>';
  }
  $('lab-sample').addEventListener('change',selectSample);
  $('lab-json').addEventListener('input',()=>{ $('design-result').hidden=true;$('design-empty').hidden=false;try{syncSpeed(JSON.parse($('lab-json').value));}catch{}message('design-message','数据已更新，待检查'); });
  $('lab-speed').addEventListener('change',()=>{
    try{const data=JSON.parse($('lab-json').value);data.conditions.design_speed_kmh=$('lab-speed').value?Number($('lab-speed').value):null;$('lab-json').value=JSON.stringify(data,null,2);$('design-result').hidden=true;$('design-empty').hidden=false;message('design-message','速度已更新，待检查');}
    catch{message('design-message','设计数据格式无效',true);}
  });
  $('open-evaluation').addEventListener('click',()=>{$('evaluation-panel').open=true;});
  if(location.hash==='#evaluation-panel')$('evaluation-panel').open=true;
  $('lab-file').addEventListener('change',async()=>{
    const file=$('lab-file').files[0];if(!file)return;
    ++sampleSequence;
    $('run-design').disabled=true;
    try {
      if(file.size>256*1024)throw new Error('文件超过256KB。');
      const data=JSON.parse(await file.text());
      $('lab-json').value=JSON.stringify(data,null,2);$('design-result').hidden=true;$('design-empty').hidden=false;
      syncSpeed(data);
      $('run-design').disabled=false;message('design-message','已载入 '+file.name);
    } catch(error){message('design-message','文件未载入：'+error.message,true);}
  });
  $('run-design').addEventListener('click',async()=>{
    $('run-design').disabled=true;message('design-message','正在检查…');
    try {const data=JSON.parse($('lab-json').value);const r=await api('/api/course/check',data);showDesign(r);message('design-message','检查完成 · 报告已保存');}
    catch(error){$('design-result').hidden=true;message('design-message',error.message,true);}
    finally{$('run-design').disabled=false;}
  });
  $('lab-ask').addEventListener('click',async()=>{
    $('lab-ask').disabled=true;$('lab-sources').innerHTML='';message('search-message','正在本机检索…');
    try {
      const r=await api('/api/course/ask',{question:$('lab-question').value});
      message('search-message',r.status==='OUT_OF_SCOPE'?'未检索到相关依据':`找到${r.matches.length}条依据 · ${r.method==='LOCAL_BGE_M3_VECTOR'?'本地向量检索':'关键词检索'}`);
      $('lab-sources').innerHTML=r.matches.map(c=>`<article class="lab-source"><h3>${esc(c.title)}</h3><p>${esc(c.text)}</p><small>${c.kind==='CONDITIONS'?'适用条件':'表值'} · 待复核</small><a href="/api/course/evidence/${Number(c.source.pdf_page)}" target="_blank" rel="noopener">查看原页 ↗ PDF ${c.source.pdf_page} / 印刷 ${esc(c.source.printed_page)}</a></article>`).join('');
    } catch(error){message('search-message',error.message,true);}
    finally{$('lab-ask').disabled=false;}
  });
  $('run-experiment').addEventListener('click',async()=>{
    $('run-experiment').disabled=true;$('rollback-strategy').disabled=true;
    message('experiment-message','正在评估…');
    try {const r=await api('/api/course/experiment',{});showExperiment(r);await refreshStatus();message('experiment-message',r.gates_passed?'评估通过 · 策略已保存':'评估未通过 · 保留原策略');}
    catch(error){message('experiment-message',error.message,true);}
    finally{$('run-experiment').disabled=false;}
  });
  $('rollback-strategy').addEventListener('click',async()=>{
    $('rollback-strategy').disabled=true;
    try {await api('/api/course/rollback',{expected_policy_id:state.strategy.policy.id});await refreshStatus();message('experiment-message','已恢复上一策略');}
    catch(error){message('experiment-message',error.message,true);}
  });
  (async()=>{
    try {
      await refreshStatus();
      $('lab-sample').innerHTML=state.samples.map(s=>`<option value="${esc(s.id)}">${esc(sampleNames[s.id]??s.title)}</option>`).join('');
      await selectSample();
      if(state.latest_experiment_id)showExperiment(await api('/api/course/reports/'+state.latest_experiment_id+'/data'));
      if(!state.source_integrity)message('experiment-message','规范原件缺失或变化，请先检查来源；实验暂不能运行。',true);
    } catch(error){message('design-message',error.message,true);message('experiment-message',error.message,true);}
  })();
})();
