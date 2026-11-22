/* M5 CAD workflow. All displayed drawings and radii are tied to the current job. */
(()=>{
  const $=id=>document.getElementById(id),node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const fmt=v=>typeof v==='number'?Number(v.toPrecision(11)).toLocaleString('zh-CN',{maximumFractionDigits:6}):'—';
  const phases={WAITING:'等待处理',CHECKING_SOURCE:'核对上传原件',CONVERTING_DWG:'等待／执行DWG副本转换',READING_LAYER_INVENTORY:'读取图层清单',INVENTORY_READY:'图层清单就绪',ERROR:'任务需要处理'};
  const stateNames={QUEUED:'等待中',RUNNING:'处理中',READY:'已完成',FAILED:'任务失败',INTERRUPTED:'任务中断'};
  const unitNames={UNKNOWN:'图纸单位',FILE_DECLARED:'文件声明',INFERRED:'米（桩号推断）',USER_RECORDED:'使用者记录'};
  let drawing=null,inventory=null,geometry=null,geometryId=null,analysis=null,busy=false,sequence=0,selected=new Set(),active=null,inferenceAvailable=false;
  let bySegment=new Map(),byObject=new Map(),exactSelection=null,flowError='',listedDrawings=[],recognizedKind=null;
  const requestedTarget=new URLSearchParams(location.search).get('target_project'),freshFlow=new URLSearchParams(location.search).get('flow')==='1';
  function cadUrl(drawingId,analysisId=null){const q=new URLSearchParams(),previous=new URLSearchParams(location.search);if(drawingId&&previous.get('drawing')===drawingId&&previous.has('interpretation'))q.set('interpretation',previous.get('interpretation'));if(new URLSearchParams(location.search).get('mode')==='geometry')q.set('mode','geometry');if(drawingId)q.set('drawing',drawingId);if(analysisId)q.set('analysis',analysisId);if(requestedTarget)q.set('target_project',requestedTarget);if(freshFlow)q.set('flow','1');if(new URLSearchParams(location.search).has('geometric'))q.set('geometric','1');return '/cad'+(q.size?'?'+q:'');}
  function message(text,error=false){flowError=error?text:'';$('cad-message').textContent=text;$('cad-message').classList.toggle('error',error);}
  function clearDrawingRecord(){drawing=null;recognizedKind=null;$('drawing-state').textContent='';$('cad-retry').hidden=true;}
  async function api(path,data){const r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),d=await r.json();if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'请求未完成，请检查选择或刷新。');return d;}
  function ids(){return geometry?geometry.segments.filter(s=>exactSelection?exactSelection.has(s.segment_id):selected.has(s.object_id)).map(s=>s.segment_id):[];}
  function eligible(o){return o.segment_ids.length>0&&o.segment_ids.every(id=>bySegment.get(id)?.horizontal);}
  function previewRecommended(){const candidate=inventory?.layers.find(l=>l.candidate_score>0);if(!candidate)return;for(const o of $('cad-layers').options)o.selected=o.value===candidate.name;resetGeometry();layerHint();$('read-layers').click();}
  function guidance(){
    const flow=window.CadFlow;if(!flow)return;
    const focus=id=>()=>flow.focus(id),action=id=>()=>$(id).click();
    if(busy){flow.set({step:2,title:'正在读取图纸',detail:$('drawing-state').textContent||$('cad-message').textContent||'文件正在本机处理。',label:'处理中，请稍候…',disabled:true});return;}
    if(drawing&&['FAILED','INTERRUPTED'].includes(drawing.status)){flow.set({step:2,title:'图纸读取未完成',detail:drawing.error||'可以保留本次项目重试，也可以换一份DWG或DXF。',label:'重试读取 →',action:action('cad-retry'),secondary:{label:'导入新文件',action:()=>window.ToolNav.openTab('/start')}});return;}
    if(!inventory){flow.set({step:2,title:'选择本次要读取的图纸',detail:'从左侧列表打开已上传的图纸；新图纸从“导入文件”开始。',label:'选择已有图纸 →',action:focus('cad-library'),secondary:{label:'导入新文件',action:()=>window.ToolNav.openTab('/start')}});return;}
    if(recognizedKind&&recognizedKind!=='UNKNOWN'&&!geometry){flow.set({step:2,title:'已识别为'+({PROFILE:'纵断面图',SECTIONS:'横断面图',STANDARD:'标准横断面图'}[recognizedKind]||'断面图'),detail:'可以打开断面读取查看标注参数；也可查看左侧的图层信息。',label:'打开断面读取 →',action:()=>window.ToolNav.openTab($('semantic-link').href),secondary:{label:'查看图层与对象',action:focus('layer-panel')}});return;}
    if(inventory.paper_only){flow.set({step:2,title:'图形绘在布局空间',detail:'请在 CAD 中将路线以实际尺寸导出到模型空间，再上传 DWG 或 DXF。',label:'返回导入文件 →',action:()=>window.ToolNav.openTab('/start')});return;}
    const layers=[...$('cad-layers').selectedOptions];
    if(!geometry){const candidate=inventory.layers.find(l=>l.candidate_score>0);
      if(flowError){flow.set({step:2,title:'这次图层读取没有完成',detail:flowError+' 可先只读取一个路线图层，避免把地形、文字等一起选入。',label:candidate?'改为预览推荐图层 →':'重新选择图层 →',action:candidate?previewRecommended:focus('cad-layers'),secondary:{label:'自己选择图层',action:focus('cad-layers')}});return;}
      flow.set({step:2,title:'图纸已载入',detail:layers.length?`已选择 ${layers.map(l=>l.value).join('、')}。读取后会显示线条预览和圆弧参数。`:candidate?`可以先预览 ${candidate.name} 图层：${candidate.types.ARC||0} 个圆弧、${(candidate.types.LWPOLYLINE||0)+(candidate.types.POLYLINE||0)} 个多段线。预览后再判断是不是你的路线。`:'左侧图层是图纸内容的分组。先选择路线所在图层，再读取其中的线条。',
        label:layers.length?'读取所选图层 →':candidate?'预览推荐图层 →':'选择路线图层 →',
        action:layers.length?action('read-layers'):candidate?()=>{for(const o of $('cad-layers').options)o.selected=o.value===candidate.name;layerHint();$('read-layers').click();}:focus('cad-layers'),secondary:{label:'自己选择图层',action:focus('cad-layers')}});return;}
    if(!geometry.summary.arcs){
      const candidate=inventory.layers.find(l=>!geometry.layers.includes(l.name)&&l.types.ARC>0);
      const types=new Set(geometry.objects.map(o=>o.type));
      const detail=types.has('SPLINE')?'图层中含样条曲线。样条各处的半径可能不同，请提供原始圆弧中心线或直曲表。':
        types.size===1&&types.has('LINE')?'当前图层只有直线。若弯道已拆成短直线，请提供保留圆弧的中心线或直曲表。':'请检查路线图层中是否保留原始圆弧或带弧段的多段线。';
      flow.set({step:2,title:'当前图层没有读到圆弧半径',detail:detail+(candidate?' 也可查看 '+candidate.name+' 图层。':''),label:'查看图层 →',action:focus('cad-layers')});return;}
    if(!ids().length){flow.set({step:2,title:'请选择要检查的路线对象',detail:'在预览下方勾选路线对象；也可以先选中当前图层中全部可连接的线条。',label:'选择可连接对象 →',action:action('select-supported'),secondary:{label:'更换图层',action:focus('cad-layers')}});return;}
    if(!analysis){const candidate=inventory.layers.find(l=>l.candidate_score>0),other=candidate&&!geometry.layers.includes(candidate.name);
      flow.set({step:2,title:'路线对象已读取',detail:`已选 ${ids().length} 个线段。点“校核路线”即可查看弯道、桩号和各段长度。`+(other?` 如果选入了很多杂线，也可先预览 ${candidate.name} 图层。`:''),label:'校核路线 →',action:action('analyze-route'),secondary:other?{label:'预览推荐路线图层',action:previewRecommended}:{label:'调整对象或单位',action:focus('route-options')}});return;}
    if(!analysis.route.connected_open_chain){const candidate=inventory.layers.find(l=>l.candidate_score>0),other=candidate&&!geometry.layers.includes(candidate.name);
      flow.set({step:2,title:'选中的线条还没有连成一条路线',detail:`当前读取的是 ${geometry.layers.join('、')}，存在断裂、分叉或重叠。`+(other?` 可以先预览包含路线候选的 ${candidate.name} 图层，避免把其他内容一起选入。`:'下方列出了连接问题；取消道路以外的对象，再重新校核。'),label:other?'预览推荐路线图层 →':'查看连接问题并调整 →',action:other?previewRecommended:focus('route-problems'),secondary:{label:'调整所选对象',action:focus('cad-objects')}});return;}
    if(!analysis.route.curves.length){const candidate=inventory.layers.find(l=>l.candidate_score>0);flow.set({step:2,title:'当前图层没有读到圆弧半径',detail:`当前读取的是 ${geometry.layers.join('、')}。平面检查需要路线弯道的半径；${candidate?'可以改为预览 '+candidate.name+' 图层。':'请改选包含弯道的路线图层。'}`,label:candidate?'预览推荐路线图层 →':'返回选择图层 →',action:candidate?previewRecommended:focus('cad-layers')});return;}
    flow.set({step:2,title:`已读取 ${analysis.route.curves.length} 个弯道`,detail:'在弯道表中对照桩号与各段长度，看完可保存参数，继续设置设计条件。',label:'保存参数，设置条件 →',action:action('save-cad-project'),secondary:{label:'查看弯道与桩号',action:focus('analysis-panel')}});
  }
  function controls(){window.ToolShell?.refresh();
    for(const id of ['cad-library'])$(id).disabled=busy;
    $('cad-library').disabled=busy||(freshFlow&&!!drawing);$('cad-target-project').disabled=busy||freshFlow;
    $('read-layers').disabled=busy||!inventory||!$('cad-layers').selectedOptions.length;$('analyze-route').disabled=busy||!geometry||!ids().length;
    $('save-cad-project').disabled=busy||!analysis?.route.connected_open_chain||!analysis?.route.curves.length;
    $('cad-retry').disabled=busy;
    for(const id of ['cad-layers','include-hidden','route-unit','unit-basis','unit-conflict','route-tolerance','tolerance-unit','route-start','route-role','role-basis','select-supported','clear-selection'])$(id).disabled=busy;
    for(const row of $('cad-objects').querySelectorAll('[data-object]')){const object=byObject.get(row.dataset.object);row.querySelector('input').disabled=busy||!object||!eligible(object);}
    $('preview-recommended-layer').hidden=!inventory?.layers.some(l=>l.candidate_score>0);$('preview-recommended-layer').disabled=busy;
    if(inventory?.layers.length)$('preview-recommended-layer').textContent='预览推荐图层 '+inventory.layers[0].name;
    guidance();
  }
  async function operation(fn){if(busy)return;busy=true;controls();try{await fn();}catch(error){message(error.message,true);}finally{busy=false;controls();}}
  function resetGeometry(){exactSelection=null;geometry=null;geometryId=null;analysis=null;bySegment=new Map();byObject=new Map();selected.clear();active=null;inferenceAvailable=false;for(const id of ['geometry-panel','route-options','analysis-panel','cad-import'])$(id).hidden=true;$('cad-empty').hidden=false;$('route-unit').value='FILE';$('unit-basis').value='';$('unit-conflict').checked=false;$('route-role').checked=false;$('role-basis').value='';$('route-unit').querySelector('[value="INFERRED_METERS"]').disabled=true;}
  function dirty(resetInference=false){analysis=null;$('analysis-panel').hidden=true;$('cad-import').hidden=true;$('cad-import-result').replaceChildren();if(resetInference){inferenceAvailable=false;$('route-unit').querySelector('[value="INFERRED_METERS"]').disabled=true;if($('route-unit').value==='INFERRED_METERS')$('route-unit').value='FILE';}controls();}
  async function library(chosen){const d=await api('/api/cad/drawings'+(chosen?'?selected='+encodeURIComponent(chosen):''));listedDrawings=d.drawings;$('cad-library').replaceChildren();const empty=node('option','选择图纸…');empty.value='';$('cad-library').append(empty);for(const job of d.drawings){const o=node('option',`${job.filename} · ${stateNames[job.status]||job.status} · ${job.created_at.slice(5,16).replace('T',' ')}`);o.value=job.id;$('cad-library').append(o);}if(chosen)$('cad-library').value=chosen;return d.drawings;}
  function jobView(job){drawing=job;$('drawing-state').textContent=stateNames[job.status]+' · '+(phases[job.phase]||job.phase)+(job.error?'\n'+job.error:'');$('cad-retry').hidden=!['FAILED','INTERRUPTED'].includes(job.status);guidance();}
  async function waitJob(path,onUpdate,token,timeout=480000){const start=Date.now();while(true){const job=await api(path);if(token!==sequence)return null;onUpdate(job);if(!['QUEUED','RUNNING'].includes(job.status))return job;if(Date.now()-start>timeout)throw new Error('后台任务仍在处理，可稍后从读取记录查看进度；没有自动重试。');await new Promise(resolve=>setTimeout(resolve,1200));}}
  async function loadDrawing(id,preferredGeometry=null,preferredAnalysis=null,keepWorkbench=false){const token=++sequence;resetGeometry();clearDrawingRecord();inventory=null;$('layer-panel').hidden=true;const url=new URL(cadUrl(id),location.href);if(keepWorkbench)url.searchParams.set('geometric','1');if(preferredAnalysis)url.searchParams.set('analysis',typeof preferredAnalysis==='string'?preferredAnalysis:preferredAnalysis.id);history.replaceState(null,'',url);if(!id){controls();return;}message('正在核对图纸任务…');const job=await waitJob('/api/cad/drawings/'+id,jobView,token);if(!job)return;if(job.status!=='READY'){await library(id);throw new Error(job.error||'CAD任务未完成；原件与日志保留。');}inventory=await api('/api/cad/drawings/'+id+'/inventory');if(token!==sequence)return;const recognized=await api('/api/cad/drawings/'+id+'/recognition');if(token!==sequence)return;recognizedKind=recognized.kind;if(recognized.kind!=='UNKNOWN'&&!preferredAnalysis&&!new URLSearchParams(location.search).has('geometric')&&new URLSearchParams(location.search).get('mode')!=='geometry'){location.replace('/cad?mode=annotations&drawing='+id+(requestedTarget?'&target_project='+requestedTarget:'')+'&flow=1');return;}$('semantic-link').href='/cad?mode=annotations&drawing='+id+(requestedTarget?'&target_project='+requestedTarget:'')+'&flow=1';$('layer-panel').hidden=false;$('inventory-summary').textContent=`模型空间${inventory.modelspace_total}个对象 · 展开后${inventory.expanded_objects}个 · ${inventory.layers.length}个图层 · ${inventory.text_count}条文字`;
    $('cad-layers').replaceChildren();for(const layer of inventory.layers){const o=node('option',`${layer.name} · ARC ${layer.types.ARC||0} / 多段线 ${(layer.types.LWPOLYLINE||0)+(layer.types.POLYLINE||0)} / LINE ${layer.types.LINE||0}`);o.value=layer.name;o.selected=false;$('cad-layers').append(o);}layerHint();await library(id);
    const saved=preferredAnalysis||job.analyses?.[0]?.id,gid=preferredGeometry||job.analyses?.[0]?.geometry_id||job.geometry_jobs.find(g=>g.status==='READY')?.id;
    if(gid)await loadGeometry(gid,saved,token);else message('图层清单已就绪；选择图层后点击“读取所选图层”。');controls();}
  function layerHint(){const names=[...$('cad-layers').selectedOptions].map(o=>o.value),items=inventory?.layers.filter(l=>names.includes(l.name))||[];$('layer-hint').textContent=(items.length?items.map(l=>l.name+'：'+l.candidate_reason).join('；'):'请选择路线所在图层，可结合图层名称和预览确认。');controls();}
  async function loadGeometry(id,saved=null,token=sequence){message('正在读取所选图层的几何…');const job=await waitJob('/api/cad/geometries/'+id+'/job',g=>{$('drawing-state').textContent='图层几何：'+stateNames[g.status]+(g.error?' · '+g.error:'');},token);if(!job)return;if(job.status!=='READY')throw new Error(job.error||'几何读取失败。');const data=await api('/api/cad/geometries/'+id);if(token!==sequence)return;geometry=data;geometryId=id;analysis=null;exactSelection=null;bySegment=new Map(data.segments.map(s=>[s.segment_id,s]));byObject=new Map(data.objects.map(o=>[o.object_id,o]));selected=new Set(data.objects.filter(eligible).map(o=>o.object_id));active=null;for(const o of $('cad-layers').options)o.selected=data.layers.includes(o.value);$('include-hidden').checked=data.include_hidden;layerHint();$('route-options').hidden=false;$('geometry-panel').hidden=false;$('cad-empty').hidden=true;$('geometry-title').textContent=data.layers.join('、');$('geometry-summary').textContent=`${data.summary.objects}个对象 · ${data.summary.segments}个子段 · ${data.summary.arcs}处圆弧`;$('object-filter').value=data.objects.length>500?'ARCS':'ALL';$('object-search').value='';$('geometry-issues').replaceChildren(...data.issues.map(i=>node('p',`${i.type} · ${i.source_path.join(' / ')}：${i.reasons.join('；')}`)));renderObjects();renderPreview();selectSegment(data.segments.find(s=>s.type==='ARC')?.segment_id||data.segments[0]?.segment_id);message('几何已读取；勾选对象并校核路线，单位和用途分别记录。');if(saved){const previous=typeof saved==='string'?await api('/api/cad/analyses/'+saved+'?workbench=true'):saved;if(token!==sequence)return;if(previous.geometry_id===id){applyRequest(previous.request);renderAnalysis(previous);}}controls();}
  function renderObjects(){if(!geometry)return;const filter=$('object-filter').value,q=$('object-search').value.trim().toLowerCase();const rows=geometry.objects.filter(o=>(!q||(o.source_path.join('/')+' '+o.layer).toLowerCase().includes(q))&&(filter==='ALL'||filter==='ARCS'&&o.segment_ids.some(id=>bySegment.get(id).type==='ARC')||filter==='ISSUES'&&o.issues.length));$('cad-objects').replaceChildren();for(const o of rows.slice(0,500)){const row=node('div',undefined,'cad-object-row'),check=node('input');check.type='checkbox';check.checked=selected.has(o.object_id);check.indeterminate=!!exactSelection&&o.segment_ids.some(id=>exactSelection.has(id))&&!o.segment_ids.every(id=>exactSelection.has(id));check.disabled=!eligible(o);check.setAttribute('aria-label','选择对象 '+o.source_path.join('/'));check.addEventListener('change',()=>{if(check.checked)selected.add(o.object_id);else selected.delete(o.object_id);if(exactSelection)for(const id of o.segment_ids){if(check.checked)exactSelection.add(id);else exactSelection.delete(id);}check.indeterminate=false;dirty(true);renderPreview();updateSelection();});const b=node('button',`${o.type} · ${o.handle||'无Handle'} · ${o.layer}`);b.type='button';b.append(node('small',`${o.segment_ids.length}个子段 · ${o.source_path.join(' / ')}`));b.addEventListener('click',()=>selectObject(o));row.append(check,b);row.dataset.object=o.object_id;$('cad-objects').append(row);}if(rows.length>500)$('cad-objects').append(node('p','列表显示前500项；可按类型或Handle缩小范围。','cad-hint'));if(!rows.length)$('cad-objects').append(node('p','没有符合筛选的对象。','cad-hint'));updateSelection();}
  function updateSelection(){$('selection-count').textContent=`已选${selected.size}个对象 / ${ids().length}个子段`;controls();}
  function renderPreview(){if(!geometry)return;const eligibleSegments=geometry.segments.filter(s=>s.horizontal),shapes=eligibleSegments.slice(0,2000),group=$('cad-paths');group.replaceChildren();$('preview-note').textContent=shapes.length?`${shapes.length}/${eligibleSegments.length}个水平子段 · 按CAD颜色显示 · 金色为当前对象 · ${(eligibleSegments.length>2000?'预览仅显示前2000段；':'')}长度使用解析值`:'所选图层没有可预览的水平线段或圆弧。';if(!shapes.length)return;let xmin=Infinity,ymin=Infinity,xmax=-Infinity,ymax=-Infinity;for(const s of shapes)for(const [x,y] of s.preview_points){xmin=Math.min(xmin,x);xmax=Math.max(xmax,x);ymin=Math.min(ymin,y);ymax=Math.max(ymax,y);}const w=Math.max(xmax-xmin,1e-9),h=Math.max(ymax-ymin,1e-9),scale=Math.min(810/w,390/h),ox=(900-w*scale)/2,oy=(480-h*scale)/2;
    for(const s of shapes){const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',s.preview_points.map(([x,y],i)=>(i?'L':'M')+(ox+(x-xmin)*scale).toFixed(3)+','+(480-oy-(y-ymin)*scale).toFixed(3)).join(' '));path.setAttribute('stroke',s.color_hex==='#000000'?'#899ba8':s.color_hex);path.classList.add('cad-shape');path.classList.toggle('unselected',exactSelection?!exactSelection.has(s.segment_id):!selected.has(s.object_id));path.classList.toggle('active',active===s.segment_id);path.dataset.segment=s.segment_id;path.addEventListener('click',()=>selectSegment(s.segment_id));const title=document.createElementNS(path.namespaceURI,'title');title.textContent=`${s.type} · ${s.source_path.join(' / ')} · ${s.type==='ARC'?'R '+fmt(s.radius_raw):'L '+fmt(s.length_raw)}`;path.append(title);group.append(path);}}
  function selectObject(o){const id=o.segment_ids.find(id=>bySegment.get(id).type==='ARC')||o.segment_ids[0];if(id)selectSegment(id);else detail(o,null);}
  function selectSegment(id){if(!id||!bySegment.has(id))return;active=id;const s=bySegment.get(id);detail(byObject.get(s.object_id),s);for(const p of $('cad-paths').children)p.classList.toggle('active',p.dataset.segment===id);for(const row of $('cad-objects').children)row.classList.toggle('active',row.dataset.object===s.object_id);}
  function detail(o,s){const box=$('cad-detail'),dl=node('dl');box.replaceChildren();function field(label,value,big=false){dl.append(node('dt',label),node('dd',value,big?'number':''));}if(s){field(s.type==='ARC'?'WCS圆弧半径 · 图纸单位':'WCS子段长度 · 图纸单位',fmt(s.type==='ARC'?s.radius_raw:s.length_raw),true);if(s.type==='ARC'){field('源对象半径（变换前）',fmt(s.source_radius));field('圆弧长度',fmt(s.length_raw));}field('几何平面',s.horizontal?'水平二维几何':'非水平；未作路线投影');field('WCS起点 / 终点',s.start_wcs.map(fmt).join(', ')+'\n'+s.end_wcs.map(fmt).join(', '));}field('原对象路径',o.source_path.join(' / '));field('图层 / 原色',o.layer+' / '+o.color_hex);field('用途','按当前选中对象计算；用途记录可选填写');box.append(dl);for(const issue of o.issues)box.append(node('p',issue));const d=node('details');d.append(node('summary','源属性及坐标变换'),node('pre',JSON.stringify({raw:o.raw,transform_matrix:o.transform_matrix,segment:s?{id:s.segment_id,type:s.type,part:s.part,sweep_rad:s.sweep_rad,bulge:s.bulge,normal_wcs:s.normal_wcs}:null},null,2)));box.append(d);}
  function request(){return {segment_ids:ids(),unit_choice:$('route-unit').value,unit_basis:$('unit-basis').value,acknowledge_unit_conflict:$('unit-conflict').checked,tolerance:Number($('route-tolerance').value),tolerance_unit:$('tolerance-unit').value,start_choice:$('route-start').value,role_confirmed:$('route-role').checked,role_basis:$('role-basis').value};}
  function applyRequest(r){exactSelection=new Set(r.segment_ids);selected=new Set(r.segment_ids.map(id=>bySegment.get(id)?.object_id).filter(Boolean));inferenceAvailable=true;$('route-unit').querySelector('[value="INFERRED_METERS"]').disabled=false;$('route-unit').value=r.unit_choice;$('unit-basis').value=r.unit_basis;$('unit-conflict').checked=r.acknowledge_unit_conflict;$('route-tolerance').value=r.tolerance;$('tolerance-unit').value=r.tolerance_unit;$('route-start').value=r.start_choice;$('route-role').checked=r.role_confirmed;$('role-basis').value=r.role_basis;renderObjects();renderPreview();}
  function renderBends(result){
    const {route,units,station_evidence:evidence}=result;
    const metric=units.factor_to_m!=null;
    const details=new Map((result.curve_details?.curves||[]).map(d=>[d.segment_id,d]));
    const host=$('route-curves');
    host.replaceChildren();
    if(!route.curves.length)return;

    const table=node('table',undefined,'cad-table bend-table');
    const lengthUnit=units.kind==='INFERRED'?unitNames.INFERRED:metric?'米':'图纸单位';
    const caption=node('caption','半径和长度均使用'+lengthUnit);
    if(units.kind==='INFERRED'){
      const endpoints=evidence.endpoint_matches.map(m=>m.text).join(' 至 ');
      caption.append(node('span',`${endpoints}，桩号差 ${fmt(evidence.station_length_m)} m`,'unit-source'));
    }
    const head=table.createTHead().insertRow();
    for(const title of ['弯道','图上桩号','半径','前缓和段','中间圆弧','后缓和段','全弯总长']){
      const th=node('th',title);th.scope='col';head.append(th);
    }
    table.prepend(caption);
    const body=table.createTBody();
    for(const c of route.curves){
      const d=details.get(c.segment_id);
      const row=body.insertRow(),link=node('button',c.curve_id);
      link.type='button';
      link.title='定位圆弧 · '+c.source_path.join(' / ');
      link.addEventListener('click',()=>{
        selectSegment(c.segment_id);
        const target=$('cad-paths').querySelector('.active')?$('cad-preview'):$('cad-detail');
        target.scrollIntoView({block:'center'});
      });
      row.insertCell().append(link);
      const stationCell=row.insertCell();
      if(d){
        // The evidence pairs preserve the exact prefix and precision printed in the drawing.
        for(let i=0;i<d.evidence.length;i+=2){
          stationCell.append(node('span',d.evidence[i].text.trim()+' '+d.evidence[i+1].text.trim()));
        }
        stationCell.className='bend-stations';
      }else{
        stationCell.textContent=metric?'四个桩号未配齐':'单位待定';
      }
      for(const value of [metric?c.radius_m:c.radius_raw,d?.spiral_in_m,
                          d?.circular_length_m??(metric?c.length_m:c.length_raw),d?.spiral_out_m,d?.length_m]){
        row.insertCell().textContent=fmt(value);
      }
    }
    host.append(table);
    if(details.size<route.curves.length){
      host.append(node('p',metric?'未配齐的弯道显示实测圆弧；补齐对应的 ZH、HY、YH、HZ 后可计算缓和段和总长。':
        '当前按图纸单位显示圆弧实测值。要计算各段长度，请核对单位和起终点桩号。','cad-hint'));
    }
  }
  function renderAnalysis(r){analysis=r;const route=r.route,u=r.units;$('analysis-panel').hidden=false;inferenceAvailable=r.station_evidence.meter_consistency_candidate;$('route-unit').querySelector('[value="INFERRED_METERS"]').disabled=!inferenceAvailable;$('route-summary').replaceChildren();for(const [value,label] of [[r.selection.objects,'所选对象'],[route.edges,'连接子段'],[route.curves.length,'弯道'],[r.length_m==null?fmt(route.length_raw):fmt(r.length_m),r.length_m==null?'总长 · 图纸单位':'总长 m']]){const span=node('span');span.append(node('b',value),document.createTextNode(label));$('route-summary').append(span);}$('route-state').textContent=(route.connected_open_chain?'形成无分叉开链':'路线尚未形成可靠开链')+' · '+unitNames[u.kind]+' · '+(r.role.state==='USER_RECORDED'?'用途已由使用者记录':'中心线用途待确认');$('route-problems').replaceChildren(...route.problems.map(p=>node('p',p.message)));if(r.selection.unsupported_objects_in_layers)$('route-problems').append(node('p','所选图层另有'+r.selection.unsupported_objects_in_layers+'个读取问题；本次连接只针对明确勾选的子段。'));
    const ev=$('unit-evidence');ev.replaceChildren(node('p',u.basis),node('p',`文件$INSUNITS=${u.file_declaration.insunits}（${u.file_declaration.name}）；本次换算系数${u.factor_to_m==null?'未知':u.factor_to_m+' m/图纸单位'}。`),node('p',`容差${r.request.tolerance} ${r.request.tolerance_unit==='m'?'m':'图纸单位'}；最大端点差${fmt(route.max_endpoint_gap_raw)}图纸单位；原坐标未移动。`));r.station_evidence.endpoint_matches.forEach((m,i)=>ev.append(node('p',`端点${String.fromCharCode(65+i)}：`+(m?m.text+'，文字距端点'+fmt(m.distance_raw)+'图纸单位':'未找到唯一可关联桩号'))));ev.append(node('p',r.station_evidence.station_length_m==null?'没有可比较的两端桩号。':`桩号长度${fmt(r.station_evidence.station_length_m)} m；假设图纸单位为米时，差${fmt(r.station_evidence.difference_if_m)} m。`));for(const issue of r.station_evidence.issues)ev.append(node('p',issue));ev.append(node('p',r.station_evidence.interpretation));
    renderBends(r);
    $('cad-import').hidden=!route.connected_open_chain||!route.curves.length;
    const full=r.curve_details?.curves?.length||0;
    $('import-basis').textContent=`保存 ${route.curves.length} 项半径`+(full?`、${full} 组含前后缓和段的完整平曲线`:'')+`。单位依据：${unitNames[u.kind]}。`;
    history.replaceState(null,'',cadUrl(r.drawing_id,r.id));controls();}
  $('cad-library').addEventListener('change',()=>{const id=$('cad-library').value,q=new URLSearchParams(new URL(cadUrl(id),location.href).search);q.set('geometric','1');const url='/cad?'+q,active=new URLSearchParams(location.search).get('drawing');if(active){$('cad-library').value=active;window.ToolNav.openTab(url);}else if(id)location.assign(url);});$('cad-retry').addEventListener('click',()=>operation(async()=>{const job=await api('/api/cad/drawings/'+drawing.id+'/retry',{});await library(job.id);await loadDrawing(job.id);}));$('cad-layers').addEventListener('change',()=>{if(geometry)resetGeometry();layerHint();});$('include-hidden').addEventListener('change',()=>{if(geometry)resetGeometry();controls();});
  $('read-layers').addEventListener('click',()=>operation(async()=>{const layers=[...$('cad-layers').selectedOptions].map(o=>o.value);if(!layers.length)throw new Error('请至少选择一个图层。');resetGeometry();const job=await api('/api/cad/drawings/'+drawing.id+'/geometry',{layers,include_hidden:$('include-hidden').checked});await loadGeometry(job.id);}));
  $('object-filter').addEventListener('change',renderObjects);$('object-search').addEventListener('input',renderObjects);$('select-supported').addEventListener('click',()=>{selected=new Set(geometry.objects.filter(eligible).map(o=>o.object_id));exactSelection=null;dirty(true);renderObjects();renderPreview();});$('clear-selection').addEventListener('click',()=>{selected.clear();exactSelection=null;dirty(true);renderObjects();renderPreview();});
  $('preview-recommended-layer').addEventListener('click',previewRecommended);
  for(const id of ['route-unit','unit-basis','unit-conflict','route-tolerance','tolerance-unit','route-start','route-role','role-basis'])$(id).addEventListener('change',()=>dirty());
  $('analyze-route').addEventListener('click',()=>operation(async()=>{message('正在检查端点连接和单位证据…');const r=await api('/api/cad/geometries/'+geometryId+'/analyze',request());renderAnalysis(r);$('analysis-panel').scrollIntoView({block:'start'});message(r.route.connected_open_chain?'路线连接完成，已列出弯道参数。':'已记录路线连接问题；修正选择后重新校核。');}));
  $('save-cad-project').addEventListener('click',()=>operation(async()=>{if(!analysis)throw new Error('请先完成本次路线校核。');if(analysis.preview_only){const saved=await api('/api/cad/geometries/'+geometryId+'/analyze',analysis.request);renderAnalysis(saved);}let id=$('cad-target-project').value,p;if(id==='NEW'){p=await api('/api/projects',{title:$('cad-project-name').value.trim()||'CAD读取 · 路线参数'});id=p.id;}else p=await api('/api/projects/'+id);const result=await api('/api/cad/analyses/'+analysis.id+'/import',{project_id:id,expected_revision:p.head_revision,mode:'ACTUAL',scenario_speed_kmh:null});$('cad-target-project').value=id;$('cad-project-name').disabled=true;const box=$('cad-import-result');box.replaceChildren(node('p',`已保存${analysis.route.curves.length}项半径为数据v${result.head_revision}；速度、单位和用途来源随数据保存。`));const link=node('a','打开项目检查');link.href='/projects?project='+id+(freshFlow?'&flow=1':'');link.rel='noopener';box.append(link);message('CAD参数已保存。');location.assign('/projects?project='+id+'&flow=1&drawing='+drawing.id+'&reader=cad&analysis='+analysis.id);}));
  async function init(){if(freshFlow){$('save-cad-project').textContent='保存并进入条件设置 →';}const status=await api('/api/cad/status');$('converter-state').textContent=status.converter.available?'DWG转换器可用 · '+status.converter.version:'DWG转换器不可用 · 可上传DXF';const docs=await library();$('cad-target-project').value=requestedTarget||'NEW';if(requestedTarget){$('cad-target-project').value=requestedTarget;$('cad-project-name').disabled=true;}const q=new URLSearchParams(location.search),analysisId=q.get('analysis'),showBends=location.hash==='#analysis-panel';let selectedAnalysis=null;if(analysisId)selectedAnalysis=await api('/api/cad/analyses/'+analysisId+'?workbench=true');const id=selectedAnalysis?.drawing_id||q.get('drawing') ;if(id){$('cad-library').value=id;await operation(()=>loadDrawing(id,selectedAnalysis?.geometry_id,selectedAnalysis));if(showBends&&analysis)$('analysis-panel').scrollIntoView({block:'start'});}controls();}
  init().catch(e=>message(e.message,true));
})();
