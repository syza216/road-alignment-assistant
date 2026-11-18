const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const view=location.pathname==='/reports'?'reports':'experiments';
const methods={ABLATION_BASELINE:'调整前：不补充关联依据',BM25_RAW:'关键词检索',CANDIDATE_POLICY:'调整后：按反馈补充依据',HYBRID_EXPANDED:'现有完整混合检索',LIGHTRAG_EXPANDED:'LightRAG 关系检索'};
let state={},reports=[],busy=false,refreshing=false,shownExperiment='';
$(view+'-view').hidden=false;$('title').textContent=view==='reports'?'已有检查结果':'改进实验';
$('description').textContent=view==='reports'?'每份设计展示最新一次结果。打开后，选一条参数说明输入、比较值与规范依据。':'看懂“发现漏项 → 调整策略 → 换题验证”，再查看实际效果。';document.title=$('title').textContent+' · 道路线形核对';
function message(text,error=false){$('message').textContent=text;$('message').className=error?'error':'';}
async function api(url,data){const r=await fetch(url,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const j=await r.json();if(!r.ok)throw Error(typeof j.detail==='string'?j.detail:'本次操作未完成，请稍后重试。');return j;}
function activeTask(){return (state.tasks||[]).find(t=>t.kind==='EXPERIMENT'&&['QUEUED','RUNNING'].includes(t.status));}
function controls(){$('refresh').disabled=busy;$('run-experiment').disabled=busy||!state.dataset||!!activeTask();$('experiment-select').disabled=busy||!(state.experiments||[]).length;}
async function action(fn){if(busy)return;busy=true;controls();try{message('正在处理…');await fn();}catch(e){message(e.message,true);}finally{busy=false;controls();}}
function reportRows(){
 const q=$('report-filter').value.trim().toLowerCase(),projectId=new URLSearchParams(location.search).get('project'),seen=new Set();$('clear-project-filter').hidden=!projectId;
 const visible=reports.filter(r=>{if(projectId&&!r.project_ids.includes(projectId))return false;const ids=projectId?[projectId]:r.project_ids;if(ids.every(id=>seen.has(id)))return false;ids.forEach(id=>seen.add(id));return r.title.toLowerCase().includes(q);});
 $('report-count').textContent='共 '+visible.length+' 份 · 每份设计只展示最新结果';
 $('reports-body').innerHTML=visible.map(r=>`<tr><td><a href="/projects?project=${r.project_id}">${esc(r.title)}</a><small>${esc(r.created_at)}</small></td><td>${esc(r.assessment_summary_text||'打开结果查看各项比较')}${r.current?'':'<small>设计参数已更新，可返回设计检查重新计算。</small>'}</td><td><a href="/api/projects/reports/${r.id}" target="_blank" rel="noopener">查看结果与依据 ↗</a></td></tr>`).join('')||'<tr><td colspan="3">暂无结果。<a href="/start">从一份文件开始</a>，读取参数后运行检查。</td></tr>';
}
function metricCells(evaluation){
 const rows=evaluation.details.filter(r=>r.split!=='development'),inside=rows.filter(r=>r.required_ids.length),outside=rows.filter(r=>!r.required_ids.length);
 const rate=key=>inside.length?(inside.reduce((sum,r)=>sum+(r[key]??0),0)/inside.length*100).toFixed(1)+'%':'—';
 return [rate('recall_at_5'),rate('evidence_recall'),inside.filter(r=>r.complete).length+'/'+inside.length,outside.length?outside.filter(r=>r.status==='OUT_OF_SCOPE'&&r.status_ok).length+'/'+outside.length:'未设置此类问题'].map(v=>'<td>'+v+'</td>').join('');
}
async function showExperiment(id){
 if(!id){shownExperiment='';$('experiment-detail').innerHTML='<p>还没有对照结果。准备好评价资料后，点击下方“运行本地对照实验”。</p>';return;}
 const a=await api('/api/workflows/artifacts/'+id),r=a.body,before=r.evaluations.ABLATION_BASELINE,after=r.evaluations.CANDIDATE_POLICY;
 const missed=before?.details.find(row=>row.split!=='development'&&row.missing_ids?.length),corrected=after?.details.find(row=>row.id===missed?.id);
 let example='';if(missed&&corrected)example=`<div class="lesson-example"><h3>看一个具体问题</h3><p>${esc(missed.question)}</p><p>调整前缺 ${missed.missing_ids.length} 项必要依据；调整后缺 ${corrected.missing_ids.length} 项。这是该次实验保存的实际结果。</p></div>`;
 const checks={new_group_improvement:'换一组问题后仍有改善',no_regression:'原先完整的结果保持完整',heldout_90pct:'验证组证据完整率达到设定门槛',heldout_scope_rejection:'范围外问题得到识别'};
 $('experiment-detail').innerHTML=`<p><span class="badge ${r.gate_passed?'ok':'warn'}">${r.gate_passed?'达到本次实验门槛':'尚未达到本次实验门槛'}</span> · ${r.final_set_usage==='REPLAY'?'重复使用同一评价集':'该次为策略确定后的首次最终评价'}</p><p>下表只统计验证组和最终组，不把用于调整策略的开发问题算进来。</p><div class="table-scroll"><table><thead><tr><th>方法</th><th>前五条找全了多少依据</th><th>补充后找到多少依据</th><th>证据齐全的问题数</th><th>范围外问题识别数</th></tr></thead><tbody>${Object.entries(r.evaluations).map(([key,value])=>'<tr><td>'+esc(methods[key]||key)+'</td>'+metricCells(value)+'</tr>').join('')}</tbody></table></div><p>前两列是所需依据的平均找回比例；后两列是“成功题数 / 该类总题数”。数值计算回归：${r.numeric_regression.passed} / ${r.numeric_regression.count} 个案例通过。</p>${example}<p>实验从关闭关联补充的基线开始，验证重新补充的效果；“现有完整混合检索”一行是对照，不表示本次策略超过它。</p><details><summary>查看这次是否达到各项门槛</summary><ul>${Object.entries(r.checks).map(([key,value])=>'<li>'+esc(checks[key]||key)+'：'+(value?'达到':'未达到')+'</li>').join('')}</ul></details>`;
 shownExperiment=id;
}
async function renderExperiment(){
 const dataset=state.dataset_info;
 const author=dataset?.authorship==='ASSISTANT_CURATED_NOT_INDEPENDENT_HUMAN_GROUND_TRUTH'?'教学评价集由程序辅助整理，尚未独立人工复核。':dataset?.authorship?'资料来源标记：'+dataset.authorship+'。':'';
 $('dataset-status').textContent=dataset?`${dataset.questions} 道问题：${dataset.splits.development} 道用于调整、${dataset.splits.validation} 道用于验证、${dataset.splits.final} 道用于最终评价；${dataset.numeric_cases} 个数值案例。${author}`:(state.dataset_error||'尚未导入评价集。展开下方设置，导入组内已有的评价资料。');$('dataset-setup').open=!state.dataset;
 const selected=$('experiment-select').value,experiments=state.experiments||[];
 $('experiment-select').innerHTML=experiments.map(e=>`<option value="${e.id}">${esc(e.created)} · ${e.gate_passed?'达到门槛':'未达到门槛'}</option>`).join('')||'<option value="">暂无实验</option>';
 if(experiments.some(e=>e.id===selected))$('experiment-select').value=selected;
 const task=activeTask(),last=(state.tasks||[]).find(t=>t.kind==='EXPERIMENT');
 $('experiment-progress').textContent=task?`实验${task.status==='QUEUED'?'排队中':'运行中'}，已处理 ${task.done} / ${task.total||'待统计'}，完成后自动显示。`:last&&['ERROR','INTERRUPTED','CANCELLED'].includes(last.status)?'上次实验未完成：'+(last.error||'执行中断，请准备好本地服务后重新运行。'):'';
 controls();const id=$('experiment-select').value;if(id!==shownExperiment||!id)await showExperiment(id);
}
async function refresh(){if(refreshing)return;refreshing=true;try{if(view==='reports'){const id=new URLSearchParams(location.search).get('project');reports=(await api('/api/report-center'+(id?'?project='+encodeURIComponent(id):''))).reports;reportRows();}else{const wasRunning=!!activeTask();state=await api('/api/workflows/status');if(wasRunning&&!activeTask())$('experiment-select').value='';await renderExperiment();}}finally{refreshing=false;}}
$('refresh').onclick=()=>action(async()=>{await refresh();message('结果已刷新。');});$('report-filter').oninput=reportRows;
$('experiment-select').onchange=()=>action(async()=>{await showExperiment($('experiment-select').value);message('');});
$('dataset-form').onsubmit=e=>{e.preventDefault();action(async()=>{const file=$('dataset-file').files[0];if(!file)throw Error('请选择评价集 JSON 文件。');if(file.size>768*1024)throw Error('评价集最大 768 KB。');await api('/api/workflows/dataset',{filename:file.name,content:await file.text()});$('dataset-form').reset();await refresh();message('评价资料已导入，可以运行本地对照实验。');});};
$('run-experiment').onclick=()=>action(async()=>{await api('/api/workflows/experiments',{include_lightrag:$('include-lightrag').checked});await refresh();message('实验已开始，进度会在下方更新。');});
action(async()=>{await refresh();message('');});
setInterval(()=>{if(view==='experiments'&&!busy&&!document.hidden&&activeTask())refresh().catch(e=>message(e.message,true));},4000);
