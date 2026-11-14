'use strict';
const $=id=>document.getElementById(id);
let current=null,pageNumber=42,pageData=null,activeJob=null,pollTimer=null,pageToken=0;
const labels={UNPARSED:'未解析',SUCCESS:'已解析',NEEDS_REVIEW:'信息不足',FAILED:'失败',QUEUED:'等待中',RUNNING:'解析中',COMPLETED:'任务完成',PARTIAL:'部分页面失败',INTERRUPTED:'任务中断'};
const kinds={TEXT:'正文',TABLE:'表格',NOTE:'附注',CAPTION:'表／图题',CLAUSE_OR_HEADING:'条款／标题',IMAGE:'图像',EQUATION:'公式',HEADER:'页眉',FOOTER:'页脚',PAGE_NUMBER:'印刷页码'};
const actorLabels={ASSISTANT_VISUAL:'原页校对记录',USER_RECORDED:'使用者记录'};
function el(tag,text,className){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(className)e.className=className;return e;}
function message(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);}
async function api(url,options={}){const r=await fetch(url,options);if(!r.ok){let msg='操作失败';try{msg=(await r.json()).detail||msg;}catch{}throw new Error(typeof msg==='string'?msg:JSON.stringify(msg));}return r.json();}
const post=(url,data)=>api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
function base(){return '/api/documents/'+current.id;}
async function action(fn){try{await fn();}catch(e){message(e.message,true);}}
async function library(selected){const data=await api('/api/documents');$('document-list').replaceChildren();if(!data.documents.length){$('document-list').append(el('option','尚未登记文件'));return;}for(const doc of data.documents){const o=el('option',doc.title+' · '+doc.page_count+'页');o.value=doc.id;$('document-list').append(o);}const id=selected||new URLSearchParams(location.search).get('document')||data.documents[0].id;$('document-list').value=id;if(!$('document-list').value)$('document-list').selectedIndex=0;await loadDocument($('document-list').value);}
async function loadDocument(id,keepPage=false){current=await api('/api/documents/'+id);$('empty').hidden=true;for(const e of ['workspace','parse-panel','registration'])$(e).hidden=false;$('document-title').textContent=(current.standard_code?current.standard_code+' · ':'')+current.title;$('integrity').textContent=current.source_intact?'原件摘要一致':'原件摘要异常';$('integrity').className='status-badge'+(current.source_intact?'':' error');$('source-hash').textContent=current.sha256;$('source-detail').textContent=current.source_description+' 来源、勘误、适用性：待核查。';$('metadata').replaceChildren();for(const [name,val]of [['文件名',current.original_filename],['文件大小',(current.bytes/1024/1024).toFixed(2)+' MB'],['页数',current.page_count],['登记时间',current.registered_at.slice(0,19).replace('T',' ')],['版本',current.edition||'待补充']]){$('metadata').append(el('dt',name),el('dd',val));}$('original-link').href=base()+'/original';$('export-link').href=base()+'/export';$('coverage').replaceChildren();for(const [key,name]of [['SUCCESS','已解析'],['NEEDS_REVIEW','已解析 · 待核'],['FAILED','解析失败'],['UNPARSED','尚未解析']]){const box=el('div',undefined,key==='NEEDS_REVIEW'?'amber':'');box.append(el('b',current.coverage[key]),el('span',name));$('coverage').append(box);}$('page-total').textContent='/ '+current.page_count;$('page-number').max=current.page_count;$('run-history').replaceChildren();for(const run of current.runs){const row=el('div',`${run.created.slice(0,19).replace('T',' ')} · ${run.settings.engine} · ${labels[run.status]||run.status} · ${run.done}/${run.total} 页`,'run-row');if(['PARTIAL','FAILED','INTERRUPTED'].includes(run.status)){const retry=el('button','重试未完成页');retry.className='button secondary';retry.addEventListener('click',()=>action(()=>startParse(run.id,run.settings.engine)));row.append(retry);}$('run-history').append(row);}activeJob=current.runs.find(r=>['QUEUED','RUNNING'].includes(r.status))||null;renderJob(activeJob||current.runs[0]);if(!keepPage){const query=Number(new URLSearchParams(location.search).get('page'));pageNumber=query||Math.min(42,current.page_count);}pageNumber=Math.max(1,Math.min(pageNumber,current.page_count));history.replaceState(null,'','/documents?document='+encodeURIComponent(id)+'&page='+pageNumber);await DocumentScope.load(current.id,openCuratedSource);await DocumentChunks.load(current.id,openCuratedSource);renderPages();await loadPage(pageNumber);if(activeJob)schedulePoll();}
function renderPages(){const filter=$('page-filter').value;$('page-list').replaceChildren();for(const page of current.pages){if(filter==='SCOPE'?!DocumentScope.hasPage(page.pdf_page):(filter!=='ALL'&&page.parse_state!==filter))continue;const b=el('button',page.pdf_page,'page-chip '+page.parse_state);b.title='PDF '+page.pdf_page+' · '+labels[page.parse_state]+(page.printed_page?' · 印刷 '+page.printed_page:'');b.setAttribute('aria-current',String(page.pdf_page===pageNumber));b.addEventListener('click',()=>action(()=>loadPage(page.pdf_page)));$('page-list').append(b);}}
function renderJob(job){$('start-parse').disabled=Boolean(activeJob);$('register-known').disabled=Boolean(activeJob);$('job-progress').hidden=!job;if(!job){$('job-status').textContent='尚无解析任务。';$('retry-job').hidden=true;return;}$('job-status').textContent=`${labels[job.status]||job.status} · ${job.done}/${job.total} 页；失败 ${job.failed}，待核 ${job.needs_review}。`+(job.error?' '+job.error:'');$('job-progress').max=job.total;$('job-progress').value=job.done;$('retry-job').hidden=!['PARTIAL','FAILED','INTERRUPTED'].includes(job.status);$('retry-job').onclick=()=>action(()=>startParse(job.id,job.settings.engine));}
function renderCoverage(){ $('coverage').replaceChildren();for(const [key,name]of [['SUCCESS','已解析'],['NEEDS_REVIEW','已解析 · 待核'],['FAILED','解析失败'],['UNPARSED','尚未解析']]){const box=el('div',undefined,key==='NEEDS_REVIEW'?'amber':'');box.append(el('b',current.coverage[key]),el('span',name));$('coverage').append(box);} }
async function refreshProgress(){const id=current.id;const latest=await api('/api/documents/'+id);if(current.id!==id)return;current.pages=latest.pages;current.runs=latest.runs;current.coverage=latest.coverage;renderCoverage();renderPages();}
function schedulePoll(){clearTimeout(pollTimer);pollTimer=setTimeout(()=>action(async()=>{if(!activeJob)return;const job=await api('/api/documents/jobs/'+activeJob.id);activeJob=['QUEUED','RUNNING'].includes(job.status)?job:null;renderJob(job);await refreshProgress();if(activeJob)schedulePoll();else message('所选页面处理结束，原页与解析记录已保存。重新打开所选页可查看新结果。');}),2500);}
async function startParse(retryOf=null,engine=null){const job=await post(base()+'/parse',{pages:$('parse-pages').value,engine:engine||$('parse-engine').value,retry_of:retryOf});activeJob=job;renderJob(job);message('正在本机逐页解析，关闭页面后任务仍会继续。');schedulePoll();}
async function loadPage(number,runId=undefined){const token=++pageToken;const docId=current.id;const chosen=runId===undefined?DocumentScope.preferredRun(number):runId;const data=await api(base()+'/pages/'+number+(chosen?'?run_id='+encodeURIComponent(chosen):''));if(token!==pageToken||docId!==current.id)return;pageNumber=number;pageData=data;$('page-number').value=number;$('printed-label').textContent='印刷页码：'+(data.mapping.printed_page||'未登记');$('printed-page').value=data.mapping.printed_page||'';$('content-kind').value=data.mapping.content_kind;$('mapping-basis').value='';$('mapping-state').textContent=actorLabels[data.mapping.mapping_state]||'未确认';if(!data.mapping.printed_page&&data.mapping.candidate_printed_page)$('mapping-state').textContent+=' · 识别候选 '+data.mapping.candidate_printed_page;$('original-image').src=base()+'/pages/'+number+'/image';$('image-link').href=$('original-image').src;$('original-image').alt='规范 PDF 第 '+number+' 页原图';$('block-overlay').setAttribute('viewBox',`0 0 ${data.mapping.width_pt} ${data.mapping.height_pt}`);$('block-overlay').replaceChildren();$('blocks').replaceChildren();$('page-issues').replaceChildren();$('annotation-block').replaceChildren(el('option','整个页面'));$('annotation-block').firstChild.value='';$('raw-link').hidden=!data.parse;$('save-annotation').disabled=!data.parse;const parsed=data.parse;$('page-state').textContent=parsed?labels[parsed.state]:'未解析';$('page-state').className='status-badge'+(parsed&&parsed.state==='NEEDS_REVIEW'?' warn':'');$('parser-info').textContent=parsed?`${parsed.parser.engine} ${parsed.parser.version||''} · ${parsed.blocks.length} 个版面块 · ${parsed.elapsed_seconds}s`:'可以先查看原页，选择页序后开始解析。';if(parsed){$('raw-link').href=base()+'/pages/'+number+'/raw?run_id='+parsed.parse_run_id;for(const issue of parsed.issues)$('page-issues').append(el('p',issue.message+(issue.count?'（'+issue.count+'）':''),'issue-row'));for(const [index,block]of parsed.blocks.entries())renderBlock(block,index);}else $('blocks').append(el('p','本页还没有解析结果。','parser-info'));renderAnnotations(data.annotations);DocumentScope.renderPage(data);$('show-latest-parse').hidden=!parsed||!data.latest_attempt||data.latest_attempt.run_id===parsed.parse_run_id;renderPages();history.replaceState(null,'','/documents?document='+encodeURIComponent(current.id)+'&page='+number);$('previous-page').disabled=number<=1;$('next-page').disabled=number>=current.page_count;}
function selectBlock(block,node){for(const e of document.querySelectorAll('.parsed-block'))e.classList.remove('selected');node.classList.add('selected');$('block-overlay').replaceChildren();const r=document.createElementNS('http://www.w3.org/2000/svg','rect');const [x,y,x1,y1]=block.bbox;for(const [k,v]of Object.entries({x,y,width:x1-x,height:y1-y}))r.setAttribute(k,v);$('block-overlay').append(r);$('annotation-block').value=block.block_id;}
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
  $('blocks').append(item);const option=el('option',String(index+1).padStart(2,'0')+' · '+(kinds[block.type]||block.type)+' · '+block.text.slice(0,25));option.value=block.block_id;$('annotation-block').append(option);
}
function renderAnnotations(rows){
  const latest=pageData?.latest_attempt;
  if(latest&&pageData.parse&&latest.run_id!==pageData.parse.parse_run_id)$('page-issues').prepend(el('p','这里展示上次保存的解析；最近一次任务状态：'+(labels[latest.state]||latest.state)+(latest.error?'。'+latest.error:''),'issue-row'));
  if(pageData?.mapping.content_kind_basis)$('mapping-state').textContent+=' · 内容分区依据文档边界';
  $('annotations').replaceChildren();
  for(const row of rows.slice().reverse()){
    const record=row.payload;let text;
    if(record.type==='PAGE_MAPPING')text='页码登记：'+(record.after.printed_page||'未标印刷页码')+' · '+record.after.content_kind;
    else text=record.basis+(record.corrected_text?'\n修订内容：'+record.corrected_text:'');
    const box=el('div',text,'annotation-row');
    if(record.corrected_table_grid){const details=el('details');details.append(el('summary','查看对照原页转录的表格'),renderTable({table_grid:record.corrected_table_grid,table_cells:record.corrected_table_cells||[]}));box.append(details);}
    box.append(el('small',(actorLabels[record.actor]||record.actor)+' · '+row.created.slice(0,19).replace('T',' ')));$('annotations').append(box);
  }
  if(!rows.length)$('annotations').append(el('p','本页暂无核对记录。','parser-info'));
}
$('document-list').addEventListener('change',()=>action(()=>loadDocument($('document-list').value)));
$('register-known').addEventListener('click',()=>action(async()=>{$('register-known').disabled=true;try{const data=await post('/api/documents/register-known',{});await library(data.document.id);message(data.reused?'已打开同一摘要的规范登记。':'规范已登记，尚未开始解析。');}finally{$('register-known').disabled=Boolean(activeJob);}}));
$('upload-form').addEventListener('submit',e=>{e.preventDefault();action(async()=>{
  const file=$('pdf-file').files[0];
  if(!file||!file.name.toLowerCase().endsWith('.pdf'))throw new Error('请选择 PDF 文件。');
  if(file.size>32*1024*1024)throw new Error('文件超过32MB。');
  const query=new URLSearchParams({filename:file.name,title:$('registration-title').value,standard_code:$('standard-code').value,edition:$('edition').value,source_description:$('source-description').value||'用户本机提供，来源待核实。'});
  $('upload-button').disabled=true;
  try{const data=await api('/api/documents/register?'+query,{method:'POST',headers:{'Content-Type':'application/pdf'},body:file});await library(data.document.id);message(data.reused?'相同文件已登记，已复用。':'PDF 已登记。');}finally{$('upload-button').disabled=false;}
});});
$('start-parse').addEventListener('click',()=>action(()=>startParse()));
$('go-page').addEventListener('click',()=>action(async()=>{const n=Number($('page-number').value);if(!Number.isInteger(n)||n<1||n>current.page_count)throw new Error('页序超出范围。');await loadPage(n);}));
$('page-number').addEventListener('keydown',e=>{if(e.key==='Enter')$('go-page').click();});
$('previous-page').addEventListener('click',()=>action(()=>loadPage(pageNumber-1)));
$('next-page').addEventListener('click',()=>action(()=>loadPage(pageNumber+1)));
$('page-filter').addEventListener('change',renderPages);
$('mapping-form').addEventListener('submit',e=>{e.preventDefault();action(async()=>{await post(base()+'/pages/'+pageNumber+'/mapping',{printed_page:$('printed-page').value.trim()||null,content_kind:$('content-kind').value,actor:'USER_RECORDED',basis:$('mapping-basis').value});message('页码登记已保存，历史记录保留。');await loadDocument(current.id,true);});});
$('annotation-form').addEventListener('submit',e=>{e.preventDefault();action(async()=>{await post(base()+'/pages/'+pageNumber+'/annotations',{run_id:pageData.parse.parse_run_id,block_id:$('annotation-block').value||null,type:$('annotation-type').value,actor:'USER_RECORDED',basis:$('annotation-basis').value,corrected_text:$('corrected-text').value||null});$('annotation-basis').value='';$('corrected-text').value='';message('核对记录已保存，原始解析未被覆盖。');await loadPage(pageNumber);});});
action(()=>library());

async function openCuratedSource(src,id){return action(async()=>{await loadPage(src.pdf_page,src.parse_run_id);if(pageNumber!==src.pdf_page)return;DocumentScope.focus(id);const r=document.createElementNS("http://www.w3.org/2000/svg","rect");const [x,y,x1,y1]=src.bbox;for(const [k,v] of Object.entries({x,y,width:x1-x,height:y1-y}))r.setAttribute(k,v);$("block-overlay").replaceChildren(r);});}
$("show-latest-parse").addEventListener("click",()=>action(async()=>{await loadPage(pageNumber,null);$("raw-page-details").open=true;$("raw-page-details").scrollIntoView({block:"nearest"});}));
