/* Source-pinned corpus view; all document strings are rendered as text. */
window.DocumentScope = (() => {
  let corpus = null, openSource = null, requestToken = 0;
  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => {const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const roles={PRIMARY:'主要依据',CONDITION:'适用条件',BACKGROUND:'背景依据',REFERENCE_ONLY:'仅供参考'};
  function sourceButton(entry, src) {
    const b=node('button',`PDF ${src.pdf_page} · 印刷 ${src.printed_page}`,'scope-source');b.type='button';
    b.addEventListener('click',()=>openSource?.(src,entry.id));return b;
  }
  function metricDetail(metric) {
    for(const b of $('scope-metrics').children)b.setAttribute('aria-pressed',String(b.dataset.metric===metric.id));
    const box=$('scope-detail');box.replaceChildren(node('h3',metric.title));
    box.append(node('p','需要的数据：'+metric.required_inputs.join('；')));
    const limits=node('ul');for(const text of metric.limitations)limits.append(node('li',text));box.append(limits);
    const links=node('div',undefined,'scope-evidence-links');
    for(const id of metric.entry_ids){const entry=corpus.entries.find(e=>e.id===id);const b=sourceButton(entry,entry.sources[0]);b.textContent=entry.title;links.append(b);}box.append(links);
  }
  async function load(documentId, callback) {
    const token=++requestToken;corpus=null;openSource=callback;$('course-scope').hidden=true;$('selected-reading').replaceChildren();
    const response=await fetch('/api/documents/'+encodeURIComponent(documentId)+'/corpus');
    const result=await response.json();if(token!==requestToken)return;
    if(!response.ok)throw new Error(result.detail||'选定资料校验失败。');
    corpus=result.corpus;
    if(!corpus){$('page-filter').value='ALL';return;}
    $('course-scope').hidden=false;$('page-filter').value='SCOPE';
    const s=corpus.summary;
    $('scope-summary').textContent=`${s.metrics} 类指标 · ${s.primary_tables} 张主要数值表 · ${s.entries} 条整理内容 · ${s.pages.length} 个来源页`;
    $('scope-notice').textContent='按指标整理正文、数值表与采用条件，支持原页定位。';

    $('scope-metrics').replaceChildren();
    for(const metric of corpus.metrics){const b=node('button',metric.title);b.type='button';b.dataset.metric=metric.id;b.addEventListener('click',()=>metricDetail(metric));$('scope-metrics').append(b);}
    metricDetail(corpus.metrics[0]);$('scope-exclusions').replaceChildren();
    for(const item of corpus.exclusions){const row=node('div',undefined,'scope-excluded');row.append(node('strong',item.title),node('p',item.reason+' '+item.handling));$('scope-exclusions').append(row);}
  }
  function table(entry) {
    const wrap=node('div',undefined,'block-table-wrap'),t=node('table',undefined,'block-table'),body=node('tbody'),covered=new Set();
    const merges=new Map((entry.merges||[]).map(m=>[m[0]+','+m[1],m]));
    for(const [r,row] of entry.table_grid.entries()){
      const tr=node('tr');
      for(const [c,value] of row.entries()){
        if(covered.has(r+','+c))continue;
        const td=node('td',value??'');const merge=merges.get(r+','+c);
        if(merge){td.rowSpan=merge[2];td.colSpan=merge[3];for(let y=r;y<r+merge[2];y++)for(let x=c;x<c+merge[3];x++)if(y!==r||x!==c)covered.add(y+','+x);}
        if(/^[\d.]+$/.test(td.textContent))td.className='numeric';tr.append(td);
      }body.append(tr);
    }t.append(body);wrap.append(t);return wrap;
  }
  function renderPage(data,activeIds=null) {
    const matches=corpus?.entries.filter(e=>e.sources.some(s=>s.pdf_page===data.mapping.pdf_page))||[];
    const entries=activeIds===null?matches:matches.filter(e=>activeIds.includes(e.id));
    const box=$('selected-reading');box.replaceChildren();
    $('raw-page-details').open=false;
    if(!entries.length)return;
    box.append(node('h3','条款摘录','reading-title'));
    for(const entry of entries){
      const item=node('article',undefined,'curated-entry');item.dataset.entry=entry.id;
      item.append(node('span',roles[entry.role],'block-label'),node('h3',entry.title),node('p',entry.text,'block-text'));
      if(entry.table_grid)item.append(table(entry));
      const links=node('div',undefined,'scope-evidence-links');for(const src of entry.sources)links.append(sourceButton(entry,src));item.append(links);
      const details=node('details',undefined,'curation-detail');details.append(node('summary','整理说明与关联依据'),node('p',entry.change_reason));
      for(const relation of entry.relations){const target=corpus.entries.find(e=>e.id===relation.target);if(target){const b=sourceButton(target,target.sources[0]);b.textContent=target.title;details.append(b);}else{const excluded=corpus.exclusions.find(e=>e.id===relation.target);details.append(node('p','未覆盖：'+excluded.title+'。'+excluded.handling));}}
      item.append(details);box.append(item);
    }
  }
  return {load,renderPage,renderTable:table,
    pages:()=>corpus?.summary.pages||[],
    hasPage:n=>Boolean(corpus?.summary.pages.includes(n)),
    preferredRun:n=>corpus?.entries.flatMap(e=>e.sources).find(s=>s.pdf_page===n)?.parse_run_id,
    location:(id,page)=>corpus?.entries.find(e=>e.id===id)?.sources.find(src=>src.pdf_page===page),
    focus:(id,scroll=true)=>{for(const e of document.querySelectorAll('.curated-entry'))e.classList.toggle('selected',e.dataset.entry===id);if(scroll)document.querySelector('.curated-entry.selected')?.scrollIntoView({block:'nearest'});}
  };
})();
