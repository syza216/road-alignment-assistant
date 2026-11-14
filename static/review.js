'use strict';
let reviewState=null,reviewLoading=false,reviewBusy=false;
const reviewNode=id=>document.getElementById(id);
const reviewLabels={rule:'① 规范一般值',drawing:'② 米制与中心线',conditions:'③ 真实设计条件'};
function reviewMessage(text){reviewNode('review-message').textContent=text;}
function humanButtons(){
  const enabled=reviewState&&!reviewBusy&&reviewNode('reviewer-name').value.trim()&&reviewNode('review-human-attestation').checked;
  for(const target of ['rule','drawing','conditions']){
    reviewNode('confirm-'+target).disabled=!enabled;
    reviewNode('recheck-'+target).disabled=!enabled||!reviewState?.targets[target].valid;
  }
}
function showReviewState(state){
  reviewState=state;reviewNode('review-cards').replaceChildren();
  for(const target of ['rule','drawing','conditions']){
    const data=state.targets[target],card=document.createElement('div'),label=document.createElement('span'),status=document.createElement('strong'),note=document.createElement('small');
    label.textContent=reviewLabels[target];status.textContent=data.valid?(target==='conditions'&&(!state.actual_design_speed_kmh||!state.normal_conditions_confirmed)?'已记录部分条件':'已有确认记录'):data.state==='STALE'?'来源变化，需重核':data.state==='RECHECK'?'已标记重新复核':'尚未确认';
    note.textContent=data.event?'复核人：'+data.event.reviewer+' · '+data.event.created_at:'等待实际核对人填写';
    card.className=data.valid?'review-card confirmed':'review-card pending';card.append(label,status,note);reviewNode('review-cards').append(card);
  }
  reviewNode('review-ready-badge').textContent=state.ready?'本项核对条件已齐全':'仍需补齐 '+state.pending_items.length+' 项';
  reviewNode('review-ready-badge').className='badge'+(state.ready?'':' amber');
  reviewNode('review-source-integrity').textContent=state.source_integrity?'来源文件校验一致':'来源文件校验异常';
  reviewNode('review-pending').replaceChildren();
  for(const text of state.pending_items.length?state.pending_items:['本项所需记录已齐全，可按真实条件核对。']){const li=document.createElement('li');li.textContent=text;reviewNode('review-pending').append(li);}
  reviewNode('review-history-list').replaceChildren();
  for(const event of state.history){const p=document.createElement('p');p.textContent=event.sequence+'. '+event.created_at+' · '+reviewLabels[event.target]+' · '+(event.action==='CONFIRM'?'确认记录':'要求重核')+' · '+event.reviewer+(event.details.note?' · '+event.details.note:'');reviewNode('review-history-list').append(p);}
  if(!state.history.length){const p=document.createElement('p');p.textContent='暂无复核记录';reviewNode('review-history-list').append(p);}
  humanButtons();
}
function restoreReviewDraft(fields){
  const mapping={'reviewer':'reviewer-name','rule_note':'review-rule-note','drawing_note':'review-drawing-note','condition_note':'review-condition-note','actual_speed_kmh':'review-actual-speed','condition_basis':'review-condition-basis','source_kind':'review-source-kind','source_reference':'review-source-reference'};
  for(const [key,id]of Object.entries(mapping))if(fields[key]!=null)reviewNode(id).value=String(fields[key]);
  humanButtons();
}
async function loadReview(restore=true){
  if(reviewLoading)return;
  reviewLoading=true;
  try{const response=await fetch('/api/review/status'),data=await response.json();if(!response.ok)throw new Error(data.detail||'无法读取复核记录。');showReviewState(data.review);if(restore)restoreReviewDraft(data.review.draft.fields);}
  catch(error){reviewMessage(error.message||'复核状态读取失败。');}
  finally{reviewLoading=false;}
}
function draftFields(){return {reviewer:reviewNode('reviewer-name').value.trim(),rule_note:reviewNode('review-rule-note').value,drawing_note:reviewNode('review-drawing-note').value,condition_note:reviewNode('review-condition-note').value,actual_speed_kmh:reviewNode('review-actual-speed').value?Number(reviewNode('review-actual-speed').value):null,condition_basis:reviewNode('review-condition-basis').value,source_kind:reviewNode('review-source-kind').value,source_reference:reviewNode('review-source-reference').value};}
async function reviewPost(path,payload){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}),data=await response.json();
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'填写信息不完整，请检查后重试。');return data;
}
async function submitHumanReview(target,action){
  if(reviewBusy||!reviewState)return;
  reviewBusy=true;humanButtons();
  const fields=draftFields();const payload={target,action,reviewer:fields.reviewer,human_attestation:reviewNode('review-human-attestation').checked,expected_revision:reviewState.revision,expected_bindings:reviewState.bindings,checklist:{},note:target==='rule'?fields.rule_note:target==='drawing'?fields.drawing_note:fields.condition_note};
  if(target==='rule')payload.checklist={values:reviewNode('review-rule-values').checked,units:reviewNode('review-rule-units').checked,applicability:reviewNode('review-rule-scope').checked,pages:reviewNode('review-rule-pages').checked};
  if(target==='drawing')payload.checklist={meters:reviewNode('review-drawing-meters').checked,centerline:reviewNode('review-drawing-centerline').checked};
  if(target==='conditions')Object.assign(payload,{actual_speed_kmh:fields.actual_speed_kmh,condition_basis:fields.condition_basis,source_kind:fields.source_kind,source_reference:fields.source_reference,checklist:{source_checked:reviewNode('review-condition-source').checked,actual_not_assumed:reviewNode('review-condition-actual').checked,basis_checked:reviewNode('review-condition-checked').checked}});
  try{const data=await reviewPost('/api/review/events',payload);showReviewState(data.review);reviewNode('review-human-attestation').checked=false;reviewNode('actual-check-result').hidden=true;reviewNode('review-report-links').hidden=true;reviewMessage('复核记录已保存');}
  catch(error){reviewMessage(error.message);}
  finally{reviewBusy=false;humanButtons();}
}
for(const target of ['rule','drawing','conditions']){reviewNode('confirm-'+target).addEventListener('click',()=>submitHumanReview(target,'CONFIRM'));reviewNode('recheck-'+target).addEventListener('click',()=>submitHumanReview(target,'MARK_RECHECK'));}
reviewNode('reviewer-name').addEventListener('input',humanButtons);reviewNode('review-human-attestation').addEventListener('change',humanButtons);
reviewNode('save-review-draft').addEventListener('click',async()=>{try{await reviewPost('/api/review/draft',draftFields());reviewMessage('草稿已保存');}catch(error){reviewMessage(error.message);}});
reviewNode('run-actual-check').addEventListener('click',async()=>{
  try{const result=await reviewPost('/api/review/check',{}),box=reviewNode('actual-check-result');box.replaceChildren();box.hidden=false;
    box.className='actual-check-result '+result.result;
    const title=document.createElement('strong');title.textContent='实际条件单项核对：'+result.result+' · 真实速度 '+(result.actual_design_speed_kmh??'未知')+' km/h';box.append(title);
    const note=document.createElement('p');note.textContent=result.scope;box.append(note);
    for(const pending of result.pending_items){const p=document.createElement('p');p.textContent='待补：'+pending;box.append(p);}
    if(!result.pending_items.length)for(const row of result.results){const p=document.createElement('p');p.textContent=row.curve_id+' / #'+row.handle+'：'+row.result;box.append(p);}
    reviewMessage('正式条件核对完成');
  }catch(error){reviewMessage(error.message);}
});
reviewNode('make-review-report').addEventListener('click',async()=>{
  const button=reviewNode('make-review-report');button.disabled=true;
  try{const data=await reviewPost('/api/review/reports',{});reviewNode('review-report-links').hidden=false;reviewNode('review-report-view').href=data.view_url;reviewNode('review-report-download').href=data.download_url;reviewNode('review-report-data').href=data.data_url;reviewMessage('核对报告已生成');}
  catch(error){reviewMessage(error.message);}
  finally{button.disabled=false;}
});
window.addEventListener('main-case-ready',()=>loadReview());
if(typeof mainCase!=='undefined'&&mainCase)loadReview();
