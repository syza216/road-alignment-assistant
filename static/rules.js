/* Source-bound M4 library. Human fields remain blank; no automatic review. */
(()=>{
  const $=id=>document.getElementById(id),n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
  const labels={UNVERIFIED:'未启用',VERIFIED:'已复核',RETIRED:'已停用'},actions={VERIFY:'确认复核',ACTIVATE:'激活',DEACTIVATE:'暂停使用',REVOKE:'撤回复核',RETIRE:'停用'};
  let library=null,record=null,parents=[],detailLibrary=[],busy=false,sequence=0;
  const courseUsable=r=>r.source_current&&r.effective_state!=='RETIRED'&&!['REVOKE','RETIRE','DEACTIVATE'].includes(r.review_events?.at(-1)?.action);
  function message(text,error=false){$('rule-message').textContent=text;$('rule-message').classList.toggle('error',error);}
  async function api(path,data){const r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),value=await r.json();if(!r.ok)throw new Error(typeof value.detail==='string'?value.detail:'请求未完成，请检查输入。');return value;}
  function controls(){for(const b of document.querySelectorAll('.rule-sidebar button'))b.disabled=busy;}
  async function operation(fn){if(busy)return;busy=true;controls();try{await fn();}catch(e){message(e.message,true);}finally{busy=false;controls();}}
  function sourceLink(p){const row=n('div');for(const src of p.source_locations){const a=n('a',`PDF ${src.pdf_page} / 印刷 ${src.printed_page}`);a.href=`/documents?document=${record.body.document_id}&page=${src.pdf_page}`;a.target='_blank';a.rel='noopener';row.append(a);}return row;}
  function sourceTable(p){
    const wrap=n('div',undefined,'block-table-wrap'),table=n('table',undefined,'block-table'),covered=new Set(),merges=new Map(p.merges.map(m=>[m[0]+','+m[1],m]));
    for(const [r,row] of p.table_grid.entries()){const tr=n('tr');for(const [c,value] of row.entries()){if(covered.has(r+','+c))continue;const td=n('td',value??'');td.dataset.row=r;td.dataset.col=c;const m=merges.get(r+','+c);if(m){td.rowSpan=m[2];td.colSpan=m[3];for(let y=r;y<r+m[2];y++)for(let x=c;x<c+m[3];x++)if(y!==r||x!==c)covered.add(y+','+x);}if(record.body.thresholds.some(t=>t.value_cell.row===r&&t.value_cell.col===c))td.classList.add('selected-rule-cell');tr.append(td);}table.append(tr);}wrap.append(table);return wrap;
  }
  function focusCell(t){for(const td of $('source-table').querySelectorAll('td'))td.classList.toggle('focus-rule-cell',Number(td.dataset.row)===t.value_cell.row&&Number(td.dataset.col)===t.value_cell.col);$('cell-notice').textContent=`${t.speed_kmh} km/h → ${t.value} ${record.body.unit}；原表第${t.value_cell.row+1}行、第${t.value_cell.col+1}列。速度表头位于第${t.speed_cell.row+1}行、第${t.speed_cell.col+1}列。`;}
  function detailTable(headers,rows){
    const wrap=n('div',undefined,'block-table-wrap'),table=n('table',undefined,'thresholds'),head=n('tr'),body=n('tbody');
    for(const title of headers)head.append(n('th',title));const thead=n('thead');thead.append(head);table.append(thead);
    for(const values of rows){const row=n('tr');for(const value of values)row.append(n('td',value??'—'));body.append(row);}table.append(body);wrap.append(table);return wrap;
  }
  function detailValues(m){
    const p=m.parameters,rows=[],headers=['检查内容','规则值 / 比较方法'];
    switch(m.id){
      case 'small_angle':
        return detailTable(['速度 km/h','正常条件：长度 L（m）','受限条件：长度 L（m）'],p.speeds.map((v,i)=>[v,`L > ${p.coefficients[i]} / α，同时满足表7.8.1一般值`,`L ≥ ${p.minimums[i]}`]));
      case 'spiral_minimum':
        return detailTable(['速度 km/h','前回旋线 Ls1（m）','后回旋线 Ls2（m）'],p.speeds.map((v,i)=>[v,`≥ ${p.minimums_m[i]}`,`≥ ${p.minimums_m[i]}`]));
      case 'spiral_composition':
        rows.push(['三段长度接近性','列出 Ls1 : Lc : Ls2、最长/最短比及长度差。1 : 1 : 1 是等长参考，条文未给允许偏差。'],['两端回旋线参数比',`较大 A / 较小 A ≤ ${p.maximum_parameter_ratio}；A² = R × Ls。两端连接同一圆曲线时，等价于较长 Ls ≤ ${p.maximum_parameter_ratio**2} × 较短 Ls。`]);break;
      case 'adjacent_straight':
        rows.push(['同向圆曲线之间',`建议直线长度 L ≥ ${p.same_multiplier} × v（m）`],['反向圆曲线之间',`建议直线长度 L ≥ ${p.opposite_multiplier} × v（m）`],['符号与结果','v 为设计速度的 km/h 数值；作为建议项，分别显示达到或未达到建议值。']);break;
      case 'relief_grade':
        rows.push(['缓和坡段长度','L > 表8.3.1对应速度的最小坡长（m），严格大于'],[`速度 ≤ ${p.speed_break} km/h`,`纵坡绝对值 ≤ ${p.low_speed_max_grade}%`],[`速度 > ${p.speed_break} km/h`,`纵坡绝对值 ≤ ${p.high_speed_max_grade}%`]);break;
      case 'vertical_limits':
        rows.push(['正常条件','半径或长度 ≥ 表8.6.1对应的一般值'],['受限条件','半径或长度 ≥ 表8.6.1对应的极限值，并记录技术经济论证资料出处'],['比较对象','凸形竖曲线半径、凹形竖曲线半径、竖曲线长度；单位均为 m']);break;
      case 'tunnel_grade':
        rows.push(['隧道全长',`≥ ${p.minimum_length} m`],['纵坡绝对值',`> ${p.lower}% 且 < ${p.upper}%；两端都不含等号`]);break;
      case 'maximum_grade_length':
        return detailTable(['纵坡绝对值（%）',...p.speeds.map(v=>`${v} km/h`)],Object.entries(p.lengths_by_grade).map(([grade,values])=>[grade,...values.map(v=>v===null?'表内未列':`L ≤ ${v} m`)]));
      case 'highland_grade':
        rows.push(['采用速度与海拔',`速度 ≤ ${p.maximum_speed} km/h，海拔 ≥ ${p.minimum_elevation_m} m`],['纵坡上限',`|i| ≤ max(${p.floor_percent}%, 表8.2.1基础上限 − 表8.2.2折减百分点)`],['共享海拔端点','同时列出相邻区间的两种取值；两种取值结论不同时，提示补充采用依据。']);break;
      case 'bridge_grade':
        rows.push(['大桥 / 中桥桥上',`建议纵坡绝对值 ≤ ${p.main_recommended_max}%`],['桥头引道',`建议纵坡绝对值 ≤ ${p.approach_recommended_max}%`],['城镇混合交通繁忙处',`桥上及桥头引道纵坡绝对值 ≤ ${p.busy_max}%`],['路线约束叠加',`仍受路线最大纵坡及高原折减约束；${p.fourth_class_speed} km/h四级公路、海拔 ≥ ${p.fourth_class_altitude_m} m时另叠加 ${p.fourth_class_max}% 上限。`]);break;
      case 'visual_vertical':
        return detailTable(['速度 km/h','凸形竖曲线建议半径（m）','凹形竖曲线建议半径（m）'],p.speeds.map((v,i)=>[v,`≥ ${p.radii.crest_radius[i]}`,`≥ ${p.radii.sag_radius[i]}`]));
      default:rows.push(['采用方法',m.scope]);
    }
    return detailTable(headers,rows);
  }
  const detailInputs={
    small_angle:'设计速度、完整平曲线长度、交点转角 α（°）、是否包括两端缓和曲线、正常或受限条件。计算时转角不足2°按2°取值。',
    spiral_composition:'设计速度、完整平曲线长度、前回旋线 Ls1、圆曲线 Lc、后回旋线 Ls2，以及基本组合关系；圆曲线半径 R 可用于计算 A。长度单位为 m。',
    spiral_minimum:'设计速度、基本组合关系及三段长度（m）；前后回旋线分别比较，三段之和需与完整平曲线对应。',
    adjacent_straight:'设计速度、是否还有下一圆曲线、两曲线的同向/反向关系及中间直线长度（m）。',
    relief_grade:'设计速度、坡段长度（m）、本坡段纵坡（%）及“连续上坡缓和坡段”类别。',
    vertical_limits:'设计速度、竖曲线类型、半径或长度（m）、正常/受限条件及受限取值的论证出处。',
    tunnel_grade:'本项所在路段类型、隧道全长（m）、本坡段纵坡（%）、是否采用经论证的放宽条件。',
    maximum_grade_length:'设计速度、本坡段纵坡（%）及坡长（m）。表间坡度采用偏大坡度行预筛，单独标明，不作为精确插值结果。',
    highland_grade:'设计速度、纵坡（%）、海拔（m）、冰雪地区条件及是否采用经论证的特殊纵坡。',
    bridge_grade:'设计速度、纵坡（%）、桥上/桥头引道、桥梁规模、混合交通情况、海拔、冰雪及特殊采用条件。',
    visual_vertical:'设计速度、凸形/凹形竖曲线类别及半径（m）。作为视觉优化建议，基础一般值与极限值仍分别检查。'
  };
  function selectDetail(id,push=false){
    const entry=detailLibrary.find(r=>r.module.id===id);if(!entry)throw new Error('没有找到这项细则。');++sequence;
    const m=entry.module;$('rule-card').hidden=true;$('detail-rule-card').hidden=false;
    for(const b of document.querySelectorAll('.rule-sidebar .rule-item'))b.setAttribute('aria-pressed',String(b.dataset.module===id));
    $('detail-rule-group').textContent=entry.group;$('detail-rule-title').textContent=m.title;
    $('detail-rule-state').textContent=m.review_record?.status||labels[m.review_state]||m.review_state;
    $('detail-rule-state').className='rule-state '+(m.review_state==='VERIFIED'?'verified':'');
    $('detail-rule-version').textContent='细则 v'+m.version;$('detail-rule-basis').textContent='JTG D20—2017 · '+m.table;
    $('detail-rule-scope').textContent=m.scope;
    $('detail-rule-warning').hidden=entry.source_current;$('detail-rule-warning').textContent='本机规范来源未就绪或已有变化，请在规范资料中核对对应版本。';
    $('detail-rule-values').replaceChildren(detailValues(m));$('detail-rule-inputs').textContent=detailInputs[id]||m.scope;
    $('detail-rule-limits').replaceChildren(...m.not_covered.map(text=>n('li',text)));
    const evidence=$('detail-rule-evidence');evidence.replaceChildren();
    if(m.transcription&&!m.transcription.startsWith('已过'))evidence.append(n('p',m.transcription,'rule-detail-text'));
    for(const p of entry.parents){const d=n('details',undefined,'rule-related');d.open=p.entry_id===m.location_entry;d.append(n('summary',p.title),n('p',p.curated_text));
      if(p.table_grid?.length)d.append(detailTable(p.table_grid[0],p.table_grid.slice(1)));
      for(const loc of p.source_locations){const a=n('a',`PDF ${loc.pdf_page} / 印刷 ${loc.printed_page}`);a.href=`/documents?document=${encodeURIComponent(p.document_id)}&page=${loc.pdf_page}`;a.target='_blank';a.rel='noopener';d.append(a);}evidence.append(d);
    }
    if(!entry.parents.length)evidence.append(n('p','对应规范资料接入后显示来源条款与表格。','rule-hint'));
    $('detail-source-pages').textContent=`${m.table} · PDF ${m.location.pdf_page} / 印刷 ${m.location.printed_page}`;
    const image=$('detail-source-image');image.hidden=!entry.document_id;
    for(const id of ['detail-source-page','detail-source-large'])$(id).hidden=!entry.document_id;
    if(entry.document_id){image.src=`/api/documents/${encodeURIComponent(entry.document_id)}/pages/${m.location.pdf_page}/image`;image.alt=`规范PDF第${m.location.pdf_page}页，印刷第${m.location.printed_page}页`;$('detail-source-page').href=`/documents?document=${encodeURIComponent(entry.document_id)}&page=${m.location.pdf_page}`;$('detail-source-large').href=image.src;}else image.removeAttribute('src');
    const q=new URLSearchParams(location.search);q.delete('rule');q.delete('version');q.set('module',id);window.ToolNav.record('/rules?'+q+(push?'':location.hash),push);message('');document.querySelector('.rule-sidebar .rule-item[aria-pressed="true"]')?.scrollIntoView({block:'center'});$('detail-rule-card').scrollIntoView({block:'start'});
  }
  function detailNavigation(){
    for(const [prefix,group] of [['horizontal','平面细则'],['vertical','纵断面细则']]){
      const rows=detailLibrary.filter(r=>r.group===group),list=$(prefix+'-rule-list');list.replaceChildren();$(prefix+'-rule-count').textContent=rows.length+' 项';
      for(const {module:m} of rows){const b=n('button',m.title,'rule-item');b.type='button';b.dataset.module=m.id;b.setAttribute('aria-pressed','false');b.append(n('small',`v${m.version} · ${m.review_record?.status||labels[m.review_state]||m.review_state}`));b.addEventListener('click',()=>operation(()=>selectDetail(m.id,true)));list.append(b);}
    }
  }
  function render(){
    const b=record.body;$('detail-rule-card').hidden=true;$('rule-card').hidden=false;$('rule-title').textContent=b.title;$('rule-scope').textContent=b.scope;
    $('rule-state').textContent=courseUsable(record)?'可用于数值比较 · 来源一致':'暂不可用 · 查看来源状态';$('rule-state').className='rule-state '+(record.effective_state==='VERIFIED'?'verified':record.effective_state==='RETIRED'?'retired':'');
    $('binding-warning').hidden=record.source_current;if(!record.source_current)$('binding-warning').textContent='来源需要重新绑定：'+record.binding_issue;
    $('threshold-table').replaceChildren();const table=n('table',undefined,'thresholds'),head=n('tr');for(const h of ['速度 km/h','规则值','原表位置'])head.append(n('th',h));table.append(head);
    for(const t of b.thresholds){const tr=n('tr');tr.append(n('td',t.speed_kmh),n('td',`${b.comparator} ${t.value} ${b.unit}`));const loc=n('td'),button=n('button',`行${t.value_cell.row+1} / 列${t.value_cell.col+1}`);button.type='button';button.addEventListener('click',()=>focusCell(t));loc.append(button);tr.append(loc);table.append(tr);}$('threshold-table').append(table);
    const p=parents.find(p=>p.entry_id===b.table_entry_id);$('source-table').replaceChildren(sourceTable(p));const src=p.source_locations[0];$('source-image').src=`/api/documents/${b.document_id}/pages/${src.pdf_page}/image`;$('source-image').alt=`规范PDF第${src.pdf_page}页，印刷第${src.printed_page}页`;
    $('source-page').href=`/documents?document=${b.document_id}&page=${src.pdf_page}`;$('source-large').href=$('source-image').src;$('source-pages').textContent=`${p.title} · PDF ${src.pdf_page} / 印刷 ${src.printed_page}`;
    const svg=$('source-box');svg.replaceChildren();svg.setAttribute('viewBox',`0 0 ${src.page_width_pt} ${src.page_height_pt}`);const rect=document.createElementNS('http://www.w3.org/2000/svg','rect');for(const [name,value] of Object.entries({x:src.bbox[0],y:src.bbox[1],width:src.bbox[2]-src.bbox[0],height:src.bbox[3]-src.bbox[1]}))rect.setAttribute(name,value);svg.append(rect);
    $('condition-list').replaceChildren();for(const a of b.applicability.all){const li=n('li'),tag=n('span',a.kind==='CONSERVATIVE_SCOPE'?'本工具范围':'规范条件','rule-condition-tag');li.append(tag,document.createTextNode(a.reason));$('condition-list').append(li);}
    $('related-entries').replaceChildren();for(const p of parents.filter(p=>p.entry_id!==b.table_entry_id)){const d=n('details',undefined,'rule-related');d.append(n('summary',p.title),n('p',p.curated_text),sourceLink(p));$('related-entries').append(d);}
    $('rule-limits').replaceChildren(...b.limitations.map(v=>n('li',v)));$('cell-notice').textContent='浅蓝色单元格为本规则使用的行；点击上方位置可突出某一个数值。';controls();
  }
  async function selectRule(id,version,push=false){const token=++sequence;message('正在读取规则及原表…');const v=version?'?version='+Number(version):'',d=await api('/api/rules/'+id+'/evidence'+v);if(token!==sequence)return;record=d.rule;parents=d.parents;for(const b of document.querySelectorAll('.rule-sidebar .rule-item'))b.setAttribute('aria-pressed',String(b.dataset.rule===id));render();window.ToolNav.record('/rules?rule='+encodeURIComponent(id)+'&version='+record.version+(push?'':location.hash),push);message('');document.querySelector('.rule-sidebar .rule-item[aria-pressed="true"]')?.scrollIntoView({block:'center'});$('rule-card').scrollIntoView({block:'start'});}
  async function reload(id,version,moduleId){const [base,details]=await Promise.all([api('/api/rules'),api('/api/rules/detail-modules')]);library=base;detailLibrary=details.modules;detailNavigation();const s=library.summary;$('library-summary').textContent=`${s.rules} 类基础规则 · ${s.thresholds} 个基础阈值 · ${detailLibrary.length} 类细则`;$('rule-list').replaceChildren();for(const r of library.rules){const b=n('button',r.body.title,'rule-item');b.type='button';b.dataset.rule=r.rule_id;b.append(n('small',`v${r.version} · ${labels[r.effective_state]}${r.active?' · 已激活':''}`));b.addEventListener('click',()=>operation(()=>selectRule(r.rule_id,null,true)));$('rule-list').append(b);}if(moduleId){selectDetail(moduleId);return;}if(!library.rules.length){$('rule-card').hidden=true;message('尚无基础规则。导入并整理规范后，可建立检查规则。');return;}await selectRule(id&&library.rules.some(r=>r.rule_id===id)?id:library.rules[0].rule_id,version);}
  async function init(){if(location.hash==='#section-scope'){for(const id of ['check-scope','section-scope'])$(id).open=true;}
  const q=new URLSearchParams(location.search);await reload(q.get('rule'),q.get('version'),q.get('module'));controls();if(location.hash==='#section-scope')$('section-scope')?.scrollIntoView();}
  window.addEventListener('popstate',()=>init().catch(e=>message(e.message,true)));init().catch(e=>message(e.message,true));
})();
