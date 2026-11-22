/* One report-bound component shared by the project workspace and report page. */
(() => {
 'use strict';
 const host=document.getElementById('project-ai');if(!host)return;
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 let reportId=null,state=null,sequence=0,busy=false,pendingFocus=null,sourceButton=null;
 const heading=el('h2','AI 总评与提问');
 const intro=el('p','结合本报告解释问题与规范依据。点击后使用 DeepSeek Flash；每次只发送问题、报告条件、最多 6 项参数和对应规范短片段。','ai-intro');
 const controls=el('div',undefined,'ai-controls'),bar=el('div',undefined,'ai-toolbar');
 const overview=el('button','生成 AI 总评','ai-primary');overview.id='ai-overview';overview.type='button';
 const usage=el('small');usage.id='ai-usage';bar.append(overview,usage);
 const back=el('button','返回这条结果');back.type='button';back.hidden=true;bar.append(back);
 function clearSource(){sourceButton=null;back.hidden=true;}
 back.onclick=()=>{if(sourceButton?.isConnected){sourceButton.scrollIntoView({block:'center'});sourceButton.focus({preventScroll:true});}};
 const scope=el('p',undefined,'ai-scope');scope.id='ai-report-scope';
 const selectLabel=el('label','提问范围'),select=el('select');select.id='ai-item';selectLabel.htmlFor=select.id;
 const label=el('label','想了解什么'),question=el('textarea');question.id='ai-question';question.maxLength=300;question.rows=3;question.placeholder='例如：这几处竖曲线为什么低于一般值？下一步该检查什么？';label.htmlFor=question.id;
 const ask=el('button','提问','ai-primary');ask.id='ai-ask';ask.type='button';
 const status=el('p',undefined,'ai-status');status.id='ai-status';status.setAttribute('role','status');status.setAttribute('aria-live','polite');
 const answers=el('div');answers.id='ai-answers';
 controls.append(bar,scope,selectLabel,select,label,question,ask);
 host.replaceChildren(heading,intro,controls,status,answers);
 function message(text,error=false){status.textContent=text;status.dataset.error=String(error);}
 function enabled(){overview.disabled=ask.disabled=busy||!state;select.disabled=busy||!state;}
 function budget(info){const e=info.economy||info;usage.textContent=`今日 ${e.daily_requests_used??'—'}/${e.daily_limit} 次 · 输出最多 ${e.max_output_tokens} token · 同一问题优先复用缓存`;}
 async function api(id,data){const r=await fetch('/api/projects/reports/'+id+'/assistant',data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{});const v=await r.json();if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:'请求未完成，请刷新后重试。');return v;}
 function render(list){
  answers.replaceChildren();
  for(const a of list){
   const article=el('article',undefined,'project-ai-answer');article.dataset.answerId=a.id;
   const isAI=['AI_ANSWER','AI_CACHED'].includes(a.status);
   article.append(el('h3',(isAI?'':'本地摘要 · ')+(a.kind==='OVERVIEW'?'AI 总评':(a.display_question??a.question))),el('p',a.display_text??a.text,'project-ai-text'));
   const tokens=a.usage_this_request?.total_tokens;
   article.append(el('small',`${a.created_at} · ${a.status==='AI_CACHED'?'缓存 · 本次 0 token':isAI?`${a.model} · ${tokens??'用量未返回'}${tokens==null?'':' token'}`:a.notice}`));
   if(!isAI&&a.cloud_request_attempted)article.append(el('small',tokens==null?'本次已发出请求，接口未返回 token 用量。':`本次请求消耗 ${tokens} token。`));
   article.append(el('p',`报告共 ${a.total} 项，本次选取 ${a.included} 项重点解释。`,'ai-status'));
   const refs=el('div',undefined,'ai-citations');
   for(const e of a.sources){
    const d=el('details'),s=el('summary');s.textContent=`[${e.id}] ${e.title}`;
    const link=el('a','打开规范原页 ↗');link.href=e.url;link.target='_blank';link.rel='noopener';
    d.append(s,el('p',e.values.join('；')),el('p',e.note||'采用条件见检查表。'),link);refs.append(d);
   }
   article.append(refs);answers.append(article);
  }
 }
 async function setReport(id){
  const token=++sequence;reportId=id;state=null;pendingFocus=null;clearSource();answers.replaceChildren();question.value='';host.hidden=!id;enabled();if(!id)return;
  message('正在读取报告与用量…');
  try{const data=await api(id);if(token!==sequence)return;state=data;budget(data.provider);
   scope.textContent=`对应数据 v${data.data_revision} · ${data.current?'当前检查报告':'历史报告，回答按当时条件说明'}。`;
   select.replaceChildren(new Option('整份报告',''),...data.items.map(r=>new Option((r.object_label??r.id)+' · '+r.title,r.id)));
   render(data.answers);message(data.provider.key_available?'按需生成，打开页面不产生模型费用。':'本机尚未配置 DeepSeek，点击后显示本地摘要。');
   if(pendingFocus)focusItem(pendingFocus);
  }catch(e){if(token===sequence)message(e.message,true);}finally{if(token===sequence)enabled();}
 }
 async function send(kind){
  if(busy||!state)return;
  const q=question.value.trim();if(kind==='QUESTION'&&!q){question.focus();message('先输入问题。');return;}
  const token=sequence,id=reportId,hash=state.report_sha256;busy=true;enabled();message('正在生成说明，请稍候…');
  const option=select.selectedOptions[0];
  const itemId=option?.dataset.item||select.value||null;
  try{const a=await api(id,{kind,question:kind==='OVERVIEW'?'':q,item_id:kind==='OVERVIEW'?null:itemId,module_id:kind==='OVERVIEW'?null:option?.dataset.module||null,expected_report_sha256:hash});
   if(token!==sequence)return;
   state.answers=[a,...state.answers.filter(old=>!(old.kind===a.kind&&old.question===a.question&&old.item_id===a.item_id&&old.module_id===a.module_id))].slice(0,20);
   render(state.answers);budget(a.economy);message(a.notice);answers.scrollIntoView({block:'nearest'});
  }catch(e){if(token===sequence)message(e.message,true);}finally{busy=false;enabled();}
 }
 overview.onclick=()=>send('OVERVIEW');ask.onclick=()=>send('QUESTION');
 question.addEventListener('keydown',e=>{if(e.ctrlKey&&e.key==='Enter'){e.preventDefault();send('QUESTION');}});
 select.addEventListener('change',clearSource);
 function focusItem(button){
  const {aiItem:id,aiModule:moduleId,aiTitle:title}=button.dataset;
  if(!state){if(reportId)pendingFocus=button;return;}
  pendingFocus=null;
  const item=state.items.find(r=>r.id===id);if(!item)return;
  select.querySelector('option[data-module]')?.remove();
  if(moduleId){
   const option=new Option((item.object_label??id)+' · '+title);
   option.dataset.item=id;option.dataset.module=moduleId;select.add(option);option.selected=true;
  }else{select.value=id;}
  sourceButton=button;back.hidden=false;
  question.value=moduleId?'这条细则比较了什么？请用图纸上的数值和规范要求解释结果。':'请解释这一项的结果、差值、采用条件和规范依据。';
  host.scrollIntoView({block:'start'});question.focus({preventScroll:true});question.select();
 }
 document.addEventListener('click',e=>{
  const b=e.target.closest('[data-ai-item]');if(b)focusItem(b);
 });
 window.ProjectAI={setReport};
 if(host.dataset.report)setReport(host.dataset.report);else{host.hidden=true;enabled();}
})();
