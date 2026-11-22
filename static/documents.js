'use strict';
const $=id=>document.getElementById(id);
const view=new URLSearchParams(location.search).get('tab')||'register';
let checkIndex=[];
let current=null,pageNumber=1,pageData=null,activeJob=null,pollTimer=null,pageToken=0,documentToken=0;
const labels={UNPARSED:'未解析',SUCCESS:'已解析',NEEDS_REVIEW:'信息不足',FAILED:'失败',QUEUED:'等待中',RUNNING:'解析中',COMPLETED:'任务完成',PARTIAL:'部分页面失败',INTERRUPTED:'任务中断'};
const kinds={TEXT:'正文',TABLE:'表格',NOTE:'附注',CAPTION:'表／图题',CLAUSE_OR_HEADING:'条款／标题',IMAGE:'图像',EQUATION:'公式',HEADER:'页眉',FOOTER:'页脚',PAGE_NUMBER:'印刷页码'};
const actorLabels={ASSISTANT_VISUAL:'原页校对记录',USER_RECORDED:'使用者记录'};
function el(tag,text,className){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(className)e.className=className;return e;}
function message(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);}
async function api(url,options={}){const r=await fetch(url,options);if(!r.ok){let msg='操作失败';try{msg=(await r.json()).detail||msg;}catch{}throw new Error(typeof msg==='string'?msg:JSON.stringify(msg));}return r.json();}
const post=(url,data)=>api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
function base(){return '/api/documents/'+current.id;}
function syncDocumentUrl(id,page,push=false,entry=null){const q=new URLSearchParams(location.search);
if(q.get('document')!==id||Number(q.get('page'))!==page)q.delete('entry');
if(entry)q.set('entry',entry);
q.set('document',id);q.set('page',page);window.ToolNav.record('/documents?'+q,push);window.ToolShell?.refresh();}
async function action(fn){try{await fn();}catch(e){message(e.message,true);}}
function indexTitle(row){
  if(row.topics.some(t=>t.entry_id==='table-8.6.1'))return '竖曲线半径与长度';
  return row.topics[0].title;
}
function renderIndex(){
  const box=$('check-index');box.replaceChildren();
  if(!checkIndex.length){
    box.append(el('p','这份规范可按页浏览。','index-note'));
    $('page-browser').open=true;
    return;
  }
  for(const group of new Set(checkIndex.map(row=>row.group))){
    const detail=el('details',undefined,'index-group');
    detail.append(el('summary',group));
    for(const row of checkIndex.filter(row=>row.group===group)){
      const q=new URLSearchParams({document:current.id,page:row.pdf_page});
      const link=el('a',undefined,'index-link');
      link.href='/documents?'+q;
      link.dataset.page=row.pdf_page;
      link.append(el('span',indexTitle(row)),el('small','印刷 '+row.printed_page));
      link.title=row.topics.map(t=>t.reference+' '+t.title).join(' / ');
      link.addEventListener('click',event=>{
        if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
        event.preventDefault();
        action(()=>loadPage(row.pdf_page));
      });
      detail.append(link);
    }
    box.append(detail);
  }
}
function selectIndexPage(page){
  for(const link of $('check-index').querySelectorAll('.index-link')){
    if(Number(link.dataset.page)===page){link.setAttribute('aria-current','page');link.closest('details').open=true;}
    else link.removeAttribute('aria-current');
  }
}
function pageTopics(number){
  const topics=checkIndex.filter(row=>row.pdf_page===number).flatMap(row=>row.topics);
  const box=$('page-topics');box.replaceChildren();
  if(!topics.length){
    box.append(el('p','本页可对照规范原文。','index-note'));
    return [];
  }
  for(const topic of topics){
    const row=el('div',undefined,'page-topic');
    row.dataset.entry=topic.entry_id;
    row.append(el('span',topic.reference,'topic-reference'),el('strong',topic.title));
    if(topic.scope)row.append(el('p',topic.scope));
    if(topic.page_box||DocumentScope.location(topic.entry_id,number)){
      const button=el('button','定位原页','topic-locate');button.type='button';
      button.addEventListener('click',()=>highlightEntry(topic.entry_id,number,true));
      row.append(button);
    }
    box.append(row);
  }
  return [...new Set(topics.map(topic=>topic.entry_id).filter(Boolean))];
}
async function library(selected){const data=await api('/api/documents');$('document-list').replaceChildren();if(!data.documents.length){ $('document-management').open=true;document.querySelector('.upload-details').open=true;message('');$('document-list').append(el('option','尚未登记文件'));return;}for(const doc of data.documents){const o=el('option',doc.title+' · '+doc.page_count+'页');o.value=doc.id;$('document-list').append(o);}const id=selected||new URLSearchParams(location.search).get('document')||data.documents[0].id;$('document-list').value=id;if(!$('document-list').value)$('document-list').selectedIndex=0;await loadDocument($('document-list').value);message('');}
async function loadDocument(id,keepPage=false,push=false){const token=++documentToken;++pageToken;const loaded=await api('/api/documents/'+id);if(token!==documentToken)return;current=loaded;$('empty').hidden=true;for(const e of ['workspace','parse-panel','registration'])$(e).hidden=false;$('document-title').textContent=current.title;$('document-code').textContent=current.standard_code||'';$('document-code').hidden=!current.standard_code;$('integrity').textContent=current.source_intact?'原件摘要一致':'原件摘要异常';$('integrity').className='status-badge'+(current.source_intact?'':' error');$('metadata').replaceChildren();for(const [name,val]of [['文件名',current.original_filename],['文件大小',(current.bytes/1024/1024).toFixed(2)+' MB'],['页数',current.page_count],['登记时间',current.registered_at.slice(0,19).replace('T',' ')],['版本',current.edition||'待补充']]){$('metadata').append(el('dt',name),el('dd',val));}$('original-link').href=base()+'/original';renderCoverage();$('page-total').textContent='/ '+current.page_count;$('page-number').max=current.page_count;activeJob=current.runs.find(r=>['QUEUED','RUNNING'].includes(r.status))||null;renderJob(activeJob||current.runs[0]);const [index]=await Promise.all([
  api(base()+'/check-index'),DocumentScope.load(id,openCuratedSource),
  view==='chunks'?DocumentChunks.load(id,openCuratedSource):Promise.resolve()
]);if(token!==documentToken)return;
checkIndex=index.entries;
renderIndex();
if(!keepPage){const q=new URLSearchParams(location.search),requested=q.get('document')===id?Number(q.get('page')):0;pageNumber=Number.isInteger(requested)&&requested>0?requested:(checkIndex.find(row=>row.topics.some(t=>t.entry_id==='table-7.3.2'))?.pdf_page||checkIndex[0]?.pdf_page||DocumentScope.pages()[0]||1);}
pageNumber=Math.max(1,Math.min(pageNumber,current.page_count));if(!keepPage)$('parse-pages').value=DocumentScope.pages().join(',')||String(pageNumber);syncDocumentUrl(id,pageNumber,push);renderPages();await loadPage(pageNumber);if(activeJob)schedulePoll();}
function renderPages(){const filter=$('page-filter').value;$('page-list').replaceChildren();for(const page of current.pages){if(filter==='SCOPE'?!DocumentScope.hasPage(page.pdf_page):(filter!=='ALL'&&page.parse_state!==filter))continue;const b=el('button',page.pdf_page,'page-chip '+page.parse_state);b.title='PDF '+page.pdf_page+' · '+labels[page.parse_state]+(page.printed_page?' · 印刷 '+page.printed_page:'');b.setAttribute('aria-current',String(page.pdf_page===pageNumber));b.addEventListener('click',()=>action(()=>loadPage(page.pdf_page)));$('page-list').append(b);}}
function renderJob(job){$('start-parse').disabled=Boolean(activeJob);$('job-progress').hidden=!job;if(!job){$('job-status').textContent='尚无解析任务。';$('retry-job').hidden=true;return;}$('job-status').textContent=`${labels[job.status]||job.status} · ${job.done}/${job.total} 页；失败 ${job.failed}，待核 ${job.needs_review}。`+(job.error?' '+job.error:'');$('job-progress').max=job.total;$('job-progress').value=job.done;$('retry-job').hidden=!['PARTIAL','FAILED','INTERRUPTED'].includes(job.status);$('retry-job').onclick=()=>action(()=>startParse(job.id,job.settings.engine));}
function renderCoverage(){ $('coverage').replaceChildren();for(const [key,name]of [['SUCCESS','已解析'],['NEEDS_REVIEW','已解析 · 待核'],['FAILED','解析失败'],['UNPARSED','尚未解析']]){const box=el('div',undefined,key==='NEEDS_REVIEW'?'amber':'');box.append(el('b',current.coverage[key]),el('span',name));$('coverage').append(box);} }
async function refreshProgress(){const id=current.id;const latest=await api('/api/documents/'+id);if(current.id!==id)return;current.pages=latest.pages;current.runs=latest.runs;current.coverage=latest.coverage;renderCoverage();renderPages();}
function schedulePoll(){clearTimeout(pollTimer);pollTimer=setTimeout(()=>action(async()=>{if(!activeJob)return;const job=await api('/api/documents/jobs/'+activeJob.id);activeJob=['QUEUED','RUNNING'].includes(job.status)?job:null;renderJob(job);await refreshProgress();if(activeJob)schedulePoll();else message('所选页面处理结束，原页与解析记录已保存。重新打开所选页可查看新结果。');}),2500);}
async function startParse(retryOf=null,engine=null){const job=await post(base()+'/parse',{pages:$('parse-pages').value,engine:engine||$('parse-engine').value,retry_of:retryOf});activeJob=job;renderJob(job);message('正在本机逐页解析，关闭页面后任务仍会继续。');schedulePoll();}
async function loadPage(number,runId=undefined,entry=null){
  const token=++pageToken,docId=current.id;
  const chosen=runId===undefined?DocumentScope.preferredRun(number):runId;
  const data=await api(base()+'/pages/'+number+(chosen?'?run_id='+encodeURIComponent(chosen):''));
  if(token!==pageToken||docId!==current.id)return;
  pageNumber=number;pageData=data;
  $('page-number').value=number;
  const indexed=checkIndex.find(row=>row.pdf_page===number);
  $('printed-label').textContent='印刷页码 '+(indexed?.printed_page||data.mapping.printed_page||'未登记');
  $('image-error').hidden=true;
  $('page-image').style.setProperty('--page-aspect',data.mapping.width_pt/data.mapping.height_pt);
  $('original-image').src=base()+'/pages/'+number+'/image';
  $('image-link').href=$('original-image').src;
  $('original-image').alt='规范 PDF 第 '+number+' 页原图';
  $('block-overlay').setAttribute('viewBox','0 0 '+data.mapping.width_pt+' '+data.mapping.height_pt);
  for(const id of ['block-overlay','blocks','page-issues'])$(id).replaceChildren();
  const parsed=data.parse;
  $('page-state').textContent=parsed?labels[parsed.state]:'未解析';
  $('page-state').className='status-badge'+(parsed&&parsed.state==='NEEDS_REVIEW'?' warn':'');
  $('parser-info').textContent=parsed?parsed.parser.engine+' · '+parsed.blocks.length+' 个版面块':'';
  if(parsed){
    for(const issue of parsed.issues)$('page-issues').append(el('p',issue.message+(issue.count?'（'+issue.count+'）':''),'issue-row'));
    for(const [index,block]of parsed.blocks.entries())renderBlock(block,index);
  }else $('blocks').append(el('p','本页还没有解析结果。','parser-info'));
  const entries=pageTopics(number);
  DocumentScope.renderPage(data,indexed?entries:null);
  selectIndexPage(number);
  const q=new URLSearchParams(location.search);
  const requested=entry||(Number(q.get('page'))===number?q.get('entry'):null);
  if(!requested||!highlightEntry(requested,number)){
    if(entries[0])highlightEntry(entries[0],number);
  }
  $('show-latest-parse').hidden=!parsed||!data.latest_attempt||data.latest_attempt.run_id===parsed.parse_run_id;
  renderPages();
  syncDocumentUrl(current.id,number,true,entry);
  $('previous-page').disabled=number<=1;
  $('next-page').disabled=number>=current.page_count;
  fitPreview();
}
function fitPreview(){
  const viewport=$('source-viewport');
  const frame=viewport.getBoundingClientRect();
  if(!frame.width)return;
  const available=window.innerHeight-(frame.top+window.scrollY)-18;
  viewport.style.setProperty('--preview-fit-height',Math.max(180,Math.floor(available))+'px');
}
function frameBox(bbox){
  const r=document.createElementNS('http://www.w3.org/2000/svg','rect');
  const [x,y,x1,y1]=bbox;
  for(const [k,v] of Object.entries({x,y,width:x1-x,height:y1-y}))r.setAttribute(k,v);
  $('block-overlay').replaceChildren(r);
}
function selectBlock(block,node){
  for(const e of document.querySelectorAll('.parsed-block'))e.classList.remove('selected');
  node.classList.add('selected');
  frameBox(block.bbox);
}
function renderTable(block){
  const wrap=el('div',undefined,'block-table-wrap'),table=el('table',undefined,'block-table'),tbody=el('tbody');
  const cells=new Map((block.table_cells||[]).map(c=>[c.row+','+c.column,c])),covered=new Set();
  for(const [r,row] of block.table_grid.entries()){
    const tr=el('tr');
    for(const [c,value] of row.entries()){
      if(covered.has(r+','+c))continue;
      const cell=cells.get(r+','+c),td=el('td',cell?(cell.text??cell.raw_text):value??'');
      if(/^[\d\s.+\-—%‰]+$/.test(td.textContent))td.className='numeric';
      const rs=Number(cell?.row_span)||1,cs=Number(cell?.column_span)||1;
      if(rs>1)td.rowSpan=rs;if(cs>1)td.colSpan=cs;
      for(let y=r;y<r+rs;y++)for(let x=c;x<c+cs;x++)if(y!==r||x!==c)covered.add(y+','+x);
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.append(tbody);wrap.append(table);return wrap;
}
function renderBlock(block,index){
  const item=el('article',undefined,'parsed-block');item.tabIndex=0;item.setAttribute('aria-label',`第${index+1}块 ${kinds[block.type]||block.type}`);
  item.append(el('div',String(index+1).padStart(2,'0')+' / '+(kinds[block.type]||block.type),'block-label'));
  const correction=pageData.annotations.slice().reverse().find(a=>a.block_id===block.block_id&&a.run_id===pageData.parse.parse_run_id&&a.payload.type==='CORRECTION'&&(a.payload.corrected_text||a.payload.corrected_table_grid));
  const body=b=>b.table_grid?renderTable(b):el('div',b.text,'block-text');
  if(correction){
    const payload=correction.payload;
    item.append(el('p',(actorLabels[payload.actor]||payload.actor)+'修订 · 待独立复核','correction-badge'));
    item.append(body({...block,text:payload.corrected_text??block.text,table_grid:payload.corrected_table_grid??block.table_grid,table_cells:payload.corrected_table_cells??block.table_cells}));
    const original=el('details',undefined,'raw-block');original.append(el('summary','查看原始解析'),body(block));item.append(original);
  }else item.append(body(block));
  item.append(el('div',block.block_id+' · '+(correction?'修订与原始内容分别保存':'原始解析待核'),'block-detail'));
  item.addEventListener('click',()=>selectBlock(block,item));item.addEventListener('keydown',e=>{if(e.target===item&&(e.key==='Enter'||e.key===' ')){e.preventDefault();selectBlock(block,item);}});
  $('blocks').append(item);
}
$('document-list').addEventListener('change',()=>action(()=>loadDocument($('document-list').value,false,true)));
$('upload-form').addEventListener('submit',e=>{e.preventDefault();action(async()=>{
  const file=$('pdf-file').files[0];
  if(!file||!file.name.toLowerCase().endsWith('.pdf'))throw new Error('请选择 PDF 文件。');
  if(file.size>32*1024*1024)throw new Error('文件超过32MB。');
  const query=new URLSearchParams({filename:file.name,title:$('registration-title').value,standard_code:$('standard-code').value,edition:$('edition').value,source_description:$('source-description').value||'用户本机提供，来源待核实。'});
  $('upload-button').disabled=true;
  try{const data=await api('/api/documents/register?'+query,{method:'POST',headers:{'Content-Type':'application/pdf'},body:file});await library(data.document.id);message(data.reused?'相同文件已登记，已复用。':'PDF 已登记。');}finally{$('upload-button').disabled=false;}
});});
$('start-parse').addEventListener('click',()=>action(()=>startParse()));
$('page-form').addEventListener('submit',event=>{
  event.preventDefault();
  action(async()=>{
    const n=Number($('page-number').value);
    if(!current||!Number.isInteger(n)||n<1||n>current.page_count)throw new Error('页序超出范围。');
    await loadPage(n);
    message('');
  });
});
$('original-image').addEventListener('error',()=>{$('image-error').hidden=false;});
$('original-image').addEventListener('load',()=>{$('image-error').hidden=true;});
$('previous-page').addEventListener('click',()=>action(()=>loadPage(pageNumber-1)));
$('next-page').addEventListener('click',()=>action(()=>loadPage(pageNumber+1)));
$('page-filter').addEventListener('change',renderPages);
setupPreviewResize();
const previewLayoutObserver=new ResizeObserver(fitPreview);
for(const node of document.querySelectorAll('.tool-header,.reference-toolbar,.workspace-tabs,#message')){
  previewLayoutObserver.observe(node);
}
window.addEventListener('resize',fitPreview);
action(()=>library());

function setupPreviewResize(){
  const layout=$('evidence-layout'),panel=$('source-panel'),viewport=$('source-viewport');
  const configurations=[
    {
      element:$('preview-resize-width'),target:panel,position:event=>event.clientX,
      read:()=>panel.offsetWidth,limits:()=>[Math.min(325,layout.clientWidth*.44),layout.clientWidth-242],
      keys:['ArrowLeft','ArrowRight'],
      set:size=>layout.style.setProperty('--preview-width',size/layout.clientWidth*100+'%')
    },
    {
      element:$('preview-resize-height'),target:viewport,position:event=>event.clientY,
      read:()=>viewport.clientHeight,limits:()=>[330,1200],
      keys:['ArrowUp','ArrowDown'],
      set:size=>layout.style.setProperty('--preview-height',size+'px')
    }
  ];
  for(const {element,target,position,read,limits,keys,set} of configurations){
    let drag=null;
    const update=()=>{
      if(!layout.clientWidth)return;
      const [min,max]=limits();
      element.setAttribute('aria-valuemin',Math.ceil(min));
      element.setAttribute('aria-valuemax',max);
      element.setAttribute('aria-valuenow',read());
      element.setAttribute('aria-valuetext',read()+' 像素');
    };
    const resize=size=>{
      const [min,max]=limits();
      set(Math.max(min,Math.min(size,max)));
      update();
    };
    element.addEventListener('pointerdown',event=>{
      if(event.button!==0||drag)return;
      event.preventDefault();
      element.focus({preventScroll:true});
      drag={id:event.pointerId,start:position(event),initial:read()};
      element.setPointerCapture(event.pointerId);
      element.classList.add('dragging');
    });
    element.addEventListener('pointermove',event=>{
      if(drag?.id===event.pointerId)resize(drag.initial+position(event)-drag.start);
    });
    element.addEventListener('lostpointercapture',()=>{
      drag=null;
      element.classList.remove('dragging');
    });
    element.addEventListener('keydown',event=>{
      if(![...keys,'Home','End'].includes(event.key))return;
      event.preventDefault();
      const [min,max]=limits();
      resize(event.key==='Home'?min:event.key==='End'?max:read()+(event.key===keys[0]?-24:24));
    });
    const observer=new ResizeObserver(update);
    observer.observe(target);
    observer.observe(layout);
  }
}

function highlightEntry(id,number,remember=false,loc=null){
  const topic=checkIndex.filter(row=>row.pdf_page===number).flatMap(row=>row.topics).find(t=>t.entry_id===id);
  const mapped=pageData.mapping;
  const box=topic?.page_box?.map((coordinate,i)=>coordinate*(i%2?mapped.height_pt:mapped.width_pt))
    ||(loc||DocumentScope.location(id,number))?.bbox;
  if(!box)return false;
  for(const row of $('page-topics').children)row.classList.toggle('selected',row.dataset.entry===id);
  DocumentScope.focus(id,false);
  frameBox(box);
  if(remember){
    const q=new URLSearchParams(location.search);q.set('entry',id);
    window.ToolNav.record('/documents?'+q,true);
  }
  return true;
}
async function openCuratedSource(src,id){
  if(view==='chunks'){
    const q=new URLSearchParams(location.search);
    q.set('tab','register');q.set('page',src.pdf_page);q.set('entry',id);
    window.ToolNav.openTab('/documents?'+q);
    return;
  }
  return action(async()=>{
    await loadPage(src.pdf_page,src.parse_run_id,id);
    if(pageNumber===src.pdf_page)highlightEntry(id,src.pdf_page,false,src);
  });
}
window.addEventListener('popstate',()=>action(async()=>{
  const q=new URLSearchParams(location.search),id=q.get('document');
  if(!current||current.id!==id){await library(id);return;}
  await loadPage(Number(q.get('page'))||1);
}));
$("show-latest-parse").addEventListener("click",()=>action(async()=>{await loadPage(pageNumber,null);$("raw-page-details").open=true;$("raw-page-details").scrollIntoView({block:"nearest"});}));
