/* M2 slice inspection and explicit evidence expansion; no query/model calls. */
window.DocumentChunks=(()=>{
  const $=id=>document.getElementById(id);
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const types={CLAUSE:'正文',TABLE:'表格',NOTE:'附注',DEFINITION:'定义',COMMENTARY:'条文说明'};
  const roles={PRIMARY:'主要依据',CONDITION:'适用条件',BACKGROUND:'背景',REFERENCE_ONLY:'参考'};
  let state=null,documentId=null,openSource=null,sequence=0,selection=0;
  async function read(path){const r=await fetch(path);const d=await r.json();if(!r.ok)throw new Error(d.detail||'片段读取失败');return d;}
  const base=()=>'/api/documents/'+encodeURIComponent(documentId)+'/chunks';
  function sourceButtons(parent){
    const row=node('div',undefined,'scope-evidence-links');
    for(const src of parent.source_locations){const b=node('button',`原页 PDF ${src.pdf_page} / 印刷 ${src.printed_page}`,'scope-source');b.type='button';b.addEventListener('click',()=>openSource(src,parent.entry_id));row.append(b);}return row;
  }
  async function show(){
    const token=++selection,doc=documentId,id=$('chunk-select').value;
    $('chunk-body').replaceChildren();$('chunk-evidence').replaceChildren();$('chunk-pack-button').hidden=true;
    if(!id){$('chunk-body').append(node('p','没有符合筛选条件的片段。','state-note'));return;}
    try{
      const d=await read(base()+'/'+encodeURIComponent(id));if(token!==selection||doc!==documentId)return;
      const p=d.parent,c=d.chunk;
      $('chunk-body').append(node('h3',p.title),node('p',`${types[c.kind]} · ${roles[c.role]} · ${c.token_count} token · 原页可定位`,'parser-info'),
        node('p',p.curated_text,'block-text'));
      if(p.table_grid)$('chunk-body').append(DocumentScope.renderTable(p));
      $('chunk-body').append(sourceButtons(p));
      const detail=node('details',undefined,'chunk-technical');detail.append(node('summary','查看切片文字、原解析与版本'));
      detail.append(node('p','检索文字（由程序根据已整理内容转写）'),node('pre',c.retrieval_text),
        node('p','原始解析文字（保留识别缺陷，未作为本片段整理正文）'),node('pre',p.raw_source_blocks.map(b=>b.raw_text).join('\n')),
        node('p',`片段：${c.chunk_id}\n层级：${c.clause_path.join(' → ')}\n版本：${d.revision}\n分词器：${d.tokenizer.encoding} / ${d.tokenizer.library} ${d.tokenizer.version}`,'chunk-version'));
      $('chunk-body').append(detail);$('chunk-pack-button').hidden=false;
    }catch(error){if(token===selection)$('chunk-body').append(node('p',error.message,'issue-row'));}
  }
  function filter(){
    if(!state)return;const kind=$('chunk-kind').value,q=$('chunk-filter').value.trim().toLowerCase(),previous=$('chunk-select').value;
    const filtered=state.chunks.filter(c=>(!kind||c.kind===kind)&&(c.title+' '+c.entry_id).toLowerCase().includes(q));
    $('chunk-select').replaceChildren();
    for(const c of filtered){const o=node('option',`${c.title} · ${c.token_count} token`);o.value=c.chunk_id;$('chunk-select').append(o);}
    const preferred=filtered.find(c=>c.chunk_id===previous)||filtered.find(c=>c.entry_id==='table-7.3.2')||filtered[0];
    if(preferred)$('chunk-select').value=preferred.chunk_id;
    $('chunk-filter-count').textContent=filtered.length+' / '+state.chunks.length+' 个片段';show();
  }
  async function load(id,callback){
    const token=++sequence;++selection;documentId=id;openSource=callback;state=null;
    $('semantic-chunks').hidden=true;$('chunk-body').replaceChildren();$('chunk-evidence').replaceChildren();
    try{
      const result=await read(base());if(token!==sequence)return;
      if(!result.snapshot)return;
      state=result;$('semantic-chunks').hidden=false;const s=result.snapshot.summary;
      $('chunk-summary').textContent=`${s.chunks} 个片段 · ${s.parents} 条父记录 · ${s.relations} 条关联 · ${s.source_pages.length} 个来源页`;
      $('chunk-stage').textContent='切片已就绪';
      try{const index=await read('/api/knowledge/'+encodeURIComponent(id)+'/status');if(token!==sequence)return;
        $('chunk-stage').textContent=index.native?'已向量化 · '+index.native.shape[0]+' × '+index.native.dimensions+'维':'切片已就绪 · 尚未建立有效向量索引';
        if(index.native){const link=node('a','打开规范检索');link.href='/knowledge?document='+encodeURIComponent(id);$('chunk-stage').append(document.createTextNode(' · '),link);}
      }catch(_){if(token===sequence)$('chunk-stage').textContent='切片已就绪 · 检索状态暂不可用';}
      $('chunk-export').href=base()+'/export';$('chunk-filter').value='';$('chunk-kind').value='';filter();
    }catch(error){if(token===sequence){$('semantic-chunks').hidden=false;$('chunk-summary').textContent=error.message;$('chunk-stage').textContent='片段暂不可用';$('chunk-export').removeAttribute('href');}}
  }
  $('chunk-kind').addEventListener('change',filter);$('chunk-filter').addEventListener('input',filter);$('chunk-select').addEventListener('change',show);
  $('chunk-pack-button').addEventListener('click',async()=>{
    const token=selection,doc=documentId,id=$('chunk-select').value;const box=$('chunk-evidence');box.replaceChildren(node('p','正在读取关联证据…','state-note'));
    try{
      const pack=await read(base()+'/'+encodeURIComponent(id)+'/evidence');if(token!==selection||doc!==documentId)return;
      box.replaceChildren(node('p',`共${pack.parents.length}条证据；依据已登记关系展开，包含正文、附注、采用条件与参考。`,'state-note'));
      for(const p of pack.parents){const row=node('details',undefined,'chunk-evidence-item');row.append(node('summary',p.title+' · '+roles[p.role]),node('p',p.curated_text,'block-text'));
        if(p.table_grid)row.append(DocumentScope.renderTable(p));row.append(sourceButtons(p));box.append(row);}
      const limits=node('ul',undefined,'chunk-limits');for(const limit of pack.scope_limits)limits.append(node('li',limit.title+'：'+limit.handling));box.append(limits);
      box.append(node('p','证据仍待独立复核。关联展开不构成正式合规结论。','state-note'));
    }catch(error){if(token===selection)box.replaceChildren(node('p',error.message,'issue-row'));}
  });
  return {load};
})();
