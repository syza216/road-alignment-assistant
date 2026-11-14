'use strict';
let evidenceAnswer=null,qaBusy=false,qaSequence=0;
const qaNode=id=>document.getElementById(id);
function resetEvidenceAnswer(){
  qaSequence++;evidenceAnswer=null;qaNode('qa-answer').hidden=true;qaNode('export-answer-button').disabled=true;
  const curve=mainCase?.curves.find(c=>c.handle===activeCurve),speed=scenarioReport?.assumed_conditions.design_speed_kmh;
  qaNode('qa-context').textContent=curve?'所选 '+curve.curve_id+' / #'+curve.handle+' · 半径推定 '+curve.radius_raw+' m · '+(speed?'本次假设 '+speed+' km/h':'尚未运行假设条件'):'先载入主案例。';
  qaNode('qa-message').textContent='';
}
async function refreshProviderStatus(){
  try{
    const response=await fetch('/api/assistant/status'),status=await response.json();if(!response.ok)throw new Error();
    const enabled=status.configured&&status.key_available&&status.evidence_transmission_authorized;
    qaNode('use-deepseek').disabled=!enabled;
    qaNode('qa-provider-status').textContent=enabled?'Flash · 今日 '+status.economy.daily_requests_used+'/'+status.economy.daily_limit:status.key_available?'云端未启用':'本地模式';
  }catch(error){qaNode('qa-provider-status').textContent='本地摘要可用；暂时无法读取模型状态。';}
}
function renderEvidenceAnswer(answer){
  qaNode('qa-answer').hidden=false;qaNode('qa-local-summary').textContent=answer.local_summary;
  qaNode('qa-answer-status').textContent=answer.status==='AI_SAVED_EXAMPLE'?'保存示例 · 本次 0 调用':answer.status==='AI_CACHED'?'复用缓存 · 本次 0 调用':answer.status==='AI_CHECKED'?'AI 说明已检查':answer.status==='INSUFFICIENT_EVIDENCE'?'证据不足':'本地证据摘要';
  qaNode('qa-ai-block').hidden=!answer.ai_explanation;
  qaNode('qa-ai-text').textContent=answer.ai_explanation?.text||'';
  qaNode('qa-ai-citations').textContent=answer.ai_explanation?'引用：'+answer.ai_explanation.citation_ids.join('、'):'';
  qaNode('qa-answer-notice').textContent=answer.status==='INSUFFICIENT_EVIDENCE'?'依据不足':'范围：当前对象与已选条件';
  const methods={LOCAL_BGE_M3_VECTOR:'本地 BGE-M3 向量检索',LOCAL_KEYWORD_FALLBACK:'关键词检索（备用）',LOCAL_CAD_EVIDENCE:'本图几何证据',SCOPE_GUARD:'范围检查',UNAVAILABLE:'检索暂不可用'};
  qaNode('qa-retrieval-method').textContent=methods[answer.retrieval.method]||answer.retrieval.method;
  qaNode('qa-sources').replaceChildren();
  for(const source of answer.retrieval.matches){
    const article=document.createElement('article'),heading=document.createElement('h4'),p=document.createElement('p'),meta=document.createElement('small'),link=document.createElement('a');
    heading.textContent=source.title;p.textContent=source.text;
    meta.textContent=(source.source_kind==='STANDARD_PDF'?'助手转述 · 待人工复核 · '+source.clause+' · PDF '+source.pdf_page+' / 印刷 '+source.printed_page:'CAD 证据推断 · 尚未人工确认')+(source.score!=null?' · 相似度 '+source.score.toFixed(3):'');
    link.textContent=source.source_kind==='STANDARD_PDF'?'查看原页 ↗':'回到路线证据 ↑';link.href=source.evidence_url;
    if(source.source_kind==='STANDARD_PDF'){link.target='_blank';link.rel='noopener';}
    article.append(heading,p,meta,link);qaNode('qa-sources').append(article);
  }
  if(!answer.retrieval.matches.length){const p=document.createElement('p');p.className='case-subtle';p.textContent='没有找到足以支持回答的片段。';qaNode('qa-sources').append(p);}
  qaNode('export-answer-button').disabled=false;
}
async function askEvidence(){
  if(qaBusy||!mainCase||!activeCurve)return;
  const question=qaNode('evidence-question').value.trim();if(question.length<2){qaNode('qa-message').textContent='先输入问题，或点击上方示例。';return;}
  const sequence=++qaSequence;
  qaBusy=true;qaNode('ask-evidence-button').disabled=true;qaNode('export-answer-button').disabled=true;
  qaNode('qa-message').textContent=qaNode('use-deepseek').checked?'正在检索并生成说明…':'正在检索…';
  try{
    const response=await fetch('/api/assistant/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,curve_handle:activeCurve,report_id:scenarioReport?.report_id||null,use_deepseek:qaNode('use-deepseek').checked})});
    const answer=await response.json();if(!response.ok)throw new Error(typeof answer.detail==='string'?answer.detail:'提问未完成，请重试。');
    if(sequence!==qaSequence)return;
    evidenceAnswer=answer;renderEvidenceAnswer(answer);qaNode('qa-message').textContent=answer.status==='AI_CACHED'?'已载入缓存说明':answer.cloud_request_attempted?'说明已生成':'检索完成';refreshProviderStatus();
  }catch(error){if(sequence===qaSequence)qaNode('qa-message').textContent=error.message||'检索服务暂不可用。';}
  finally{qaBusy=false;qaNode('ask-evidence-button').disabled=false;}
}
qaNode('ask-evidence-button').addEventListener('click',askEvidence);
for(const button of document.querySelectorAll('[data-question]'))button.addEventListener('click',()=>{qaNode('evidence-question').value=button.dataset.question;askEvidence();});
qaNode('export-answer-button').addEventListener('click',()=>{if(evidenceAnswer)window.location.href='/api/answers/'+evidenceAnswer.answer_id+'/export';});
qaNode('load-saved-example').addEventListener('click',async()=>{
  if(qaBusy||checkPending||!mainCase)return;
  const button=qaNode('load-saved-example');button.disabled=true;
  try{
    const response=await fetch('/api/assistant/example'),saved=await response.json();if(!response.ok)throw new Error(saved.detail||'没有保存示例。');
    caseNode('scenario-speed').value=String(saved.immutable_calculation.assumed_speed_kmh);resetScenario();await runScenario();
    if(scenarioReport?.assumed_conditions.design_speed_kmh!==saved.immutable_calculation.assumed_speed_kmh)throw new Error('示例条件核对未完成，请重试。');
    selectedCaseCurve(saved.immutable_calculation.handle);resetEvidenceAnswer();
    evidenceAnswer={...saved,status:'AI_SAVED_EXAMPLE',notice:'读取已验证的历史问答，本次0次云端请求。示例时间：'+saved.created_at+'。导出的是当时的原记录。'};
    qaNode('evidence-question').value=saved.question;renderEvidenceAnswer(evidenceAnswer);
    qaNode('qa-message').textContent='已载入 JD4 · 假设80km/h 的已有说明';
  }catch(error){qaNode('qa-message').textContent=error.message||'示例暂时不可用。';}
  finally{button.disabled=false;}
});
refreshProviderStatus();
