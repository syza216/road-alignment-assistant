'use strict';
const $ = id => document.getElementById(id);
let drawing = null;
let selected = null;
let uploading = false;
const fmt = value => typeof value === 'number' ? Number(value.toPrecision(10)).toLocaleString('zh-CN',{maximumFractionDigits:6}) : '—';

function message(text, kind='') {
  $('message').textContent = text;
  $('message').className = 'message ' + kind;
}

function addField(label, value, options={}) {
  const wrapper=document.createElement('div'), dt=document.createElement('dt'), dd=document.createElement('dd');
  dt.textContent=label; dd.textContent=value;
  dd.className=options.hero?'numeric hero-value':options.numeric?'numeric':'';
  if(options.note){const note=document.createElement('small');note.textContent=options.note;dd.append(note);}
  wrapper.append(dt,dd); $('entity-fields').append(wrapper);
}

function selectEntity(handle) {
  const entity=drawing?.entities.find(e=>e.handle===handle);
  if(!entity)return;
  selected=handle;
  $('detail-empty').hidden=true; $('detail-content').hidden=false;
  $('entity-title').textContent=entity.type+' #'+entity.handle;
  $('entity-state').textContent=entity.extraction_state==='READ'?'属性已读取':'需要复核';
  $('entity-state').className='badge'+(entity.extraction_state==='READ'?'':' amber');
  $('entity-fields').replaceChildren();
  if(entity.type==='ARC'){
    addField('半径原始值',fmt(entity.raw.radius)+' '+(drawing.units.symbol||'图纸单位'),{hero:true,note:'读取 CAD 几何属性，不采用标注文字推测。'});
    addField('按文件声明换算',entity.normalized_m.radius!=null?fmt(entity.normalized_m.radius)+' m':'暂不能换算',{numeric:true,note:'单位声明尚需人工确认。'});
    if(entity.raw.center_ocs)addField('圆心 / OCS',entity.raw.center_ocs.map(fmt).join(', '));
    if(entity.raw.start_angle_deg!=null)addField('起止角 / 逆时针',fmt(entity.raw.start_angle_deg)+'° → '+fmt(entity.raw.end_angle_deg)+'°');
    if(entity.raw.extrusion)addField('OCS 法向量',entity.raw.extrusion.map(fmt).join(', '));
  }else if(entity.type==='LINE'){
    addField('线段长度原始值',fmt(entity.raw.length)+' '+(drawing.units.symbol||'图纸单位'),{hero:true});
    addField('按文件声明换算',entity.normalized_m.length!=null?fmt(entity.normalized_m.length)+' m':'暂不能换算',{numeric:true});
    if(entity.raw.start_wcs)addField('起点 / WCS',entity.raw.start_wcs.map(fmt).join(', '));
    if(entity.raw.end_wcs)addField('终点 / WCS',entity.raw.end_wcs.map(fmt).join(', '));
  }else if(['TEXT','MTEXT'].includes(entity.type))addField('文字内容',entity.raw.text||'空文字');
  addField('图层',entity.layer); addField('对象编号 Handle',entity.handle);
  addField('源文件',drawing.source.filename); addField('对象用途','尚未确认为道路中心线');
  $('entity-issues').replaceChildren();
  entity.issues.forEach(text=>{const p=document.createElement('p');p.textContent=text;$('entity-issues').append(p);});
  $('entity-issues').hidden=!entity.issues.length;
  for(const row of $('object-list').querySelectorAll('button')){
    row.classList.toggle('selected',row.dataset.handle===handle);
    row.setAttribute('aria-pressed',String(row.dataset.handle===handle));
  }
  for(const path of $('geometry').querySelectorAll('path'))path.classList.toggle('selected',path.dataset.handle===handle);
}

function renderObjects(){
  const filter=$('type-filter').value;
  const layer=$('layer-filter').value;
  const list=drawing.entities.filter(e=>(layer==='ALL'||e.layer===layer)&&(filter==='ALL'||(filter==='REVIEW'?e.extraction_state==='NEEDS_REVIEW':e.type===filter)));
  $('object-list').replaceChildren(); $('object-count').textContent=list.length;
  // The parser rejects over 20,000 entities; this UI renders a bounded first page.
  list.slice(0,500).forEach(entity=>{
    const row=document.createElement('button');row.className='object-row';row.type='button';row.dataset.handle=entity.handle;
    row.setAttribute('aria-label',entity.type+' #'+entity.handle+' 图层 '+entity.layer);
    row.setAttribute('aria-pressed',String(entity.handle===selected));
    for(const [className,text]of [['object-type',entity.type+' #'+entity.handle],['object-layer',entity.layer],['object-value',entity.type==='ARC'?'R '+fmt(entity.raw.radius):entity.type==='LINE'?'L '+fmt(entity.raw.length):'属性 →']]){
      const span=document.createElement('span');span.className=className;span.textContent=text;row.append(span);
    }
    row.classList.toggle('selected',entity.handle===selected);
    row.addEventListener('click',()=>selectEntity(entity.handle));$('object-list').append(row);
  });
  if(list.length===0){const p=document.createElement('p');p.className='muted list-empty';p.textContent='没有符合筛选条件的对象。';$('object-list').append(p);}
  if(list.length>500){const p=document.createElement('p');p.className='muted list-empty';p.textContent='为保持页面流畅，列表展示前 500 个对象；JSON 包含全部读取结果。';$('object-list').append(p);}
}

function renderPreview(){
  const layer=$('layer-filter').value;
  const candidates=drawing.entities.filter(e=>e.preview&&(layer==='ALL'||e.layer===layer));
  const shapes=candidates.slice(0,1000);
  $('preview-scope').textContent=(layer==='ALL'?'全部图层':layer)+' · '+shapes.length+' 个可预览对象'+(candidates.length>1000?'（仅示意前 1000 个）':'');
  $('geometry').replaceChildren();$('preview-empty').hidden=shapes.length>0;
  if(!shapes.length){$('preview-empty').querySelector('strong').textContent='这份图纸没有本版支持的平面几何';$('preview-empty').querySelector('p').textContent='可以在下方列表查看对象类型和暂未解析的原因。';return;}
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  for(const entity of shapes)for(const [x,y]of entity.preview.points){minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);}
  const spanX=Math.max(maxX-minX,1e-6),spanY=Math.max(maxY-minY,1e-6);
  const scale=Math.min(650/spanX,360/spanY),offsetX=(800-spanX*scale)/2,offsetY=(500-spanY*scale)/2;
  for(const entity of shapes){
    const p=document.createElementNS('http://www.w3.org/2000/svg','path');
    p.setAttribute('d',entity.preview.points.map(([x,y],i)=>(i?'L':'M')+(offsetX+(x-minX)*scale).toFixed(3)+','+(500-offsetY-(y-minY)*scale).toFixed(3)).join(' '));
    p.dataset.handle=entity.handle;p.classList.toggle('arc',entity.type==='ARC');p.setAttribute('tabindex','0');p.setAttribute('role','button');
    p.setAttribute('aria-label','在图中选择 '+entity.type+' #'+entity.handle);
    p.addEventListener('click',()=>selectEntity(entity.handle));
    p.addEventListener('keydown',e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();selectEntity(entity.handle);}});
    $('geometry').append(p);
  }
}

async function upload(file){
  if(!file||uploading)return;
  if(!file.name.toLowerCase().endsWith('.dxf')){message('当前支持 DXF。请在 CAD 软件中将 DWG 另存为 DXF。','error');return;}
  if(file.size>32*1024*1024){message('文件超过 32 MB，请先导出局部 DXF。','error');return;}
  uploading=true;$('drawing-file').disabled=true;$('export-button').disabled=true;
  message('正在本机读取对象属性…','loading');
  try{
    const response=await fetch('/api/drawings?filename='+encodeURIComponent(file.name),{method:'POST',body:file,headers:{'Content-Type':'application/octet-stream'}});
    const result=await response.json();if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'读取失败，请检查 DXF 文件。');
    drawing=result;selected=null;
    $('file-info').hidden=false;$('file-name').textContent=result.source.filename;
    $('file-metadata').textContent=result.source.dxf_version+' · '+(result.source.bytes/1024).toFixed(1)+' KB · SHA256 '+result.source.sha256.slice(0,12)+'…';
    $('stat-total').textContent=result.summary.total;$('stat-arcs').textContent=result.summary.arcs;$('stat-unit').textContent=result.units.name;
    $('layer-filter').replaceChildren();
    const allLayers=document.createElement('option');allLayers.value='ALL';allLayers.textContent='全部图层';$('layer-filter').append(allLayers);
    [...new Set(result.entities.map(e=>e.layer))].sort((a,b)=>a.localeCompare(b,'zh-CN')).forEach(layer=>{const option=document.createElement('option');option.value=layer;option.textContent=layer;$('layer-filter').append(option);});
    $('type-filter').value=result.summary.total>500&&result.summary.arcs?'ARC':'ALL';renderObjects();renderPreview();
    const unsupported=Object.entries(result.summary.unsupported_types);
    $('unsupported-note').hidden=!unsupported.length;
    $('unsupported-note').textContent='暂未解析：'+unsupported.map(([k,v])=>k+' × '+v).join('、')+'。这些对象未计入已读取几何。';
    if(result.entities.length)selectEntity((result.entities.find(e=>e.type==='ARC')||result.entities[0]).handle);
    else{$('detail-content').hidden=true;$('detail-empty').hidden=false;}
    message('已读取 '+result.summary.total+' 个模型空间对象。请选择对象，核对数值和单位。','success');
    $('export-button').disabled=false;
  }catch(error){message(error.message||'无法连接本机服务，请重新启动个人 CAD 助手。','error');$('export-button').disabled=!drawing;}
  finally{uploading=false;$('drawing-file').disabled=false;}
}

$('drawing-file').addEventListener('change',event=>upload(event.target.files[0]));
$('type-filter').addEventListener('change',()=>{if(drawing)renderObjects();});
$('layer-filter').addEventListener('change',()=>{if(drawing){renderObjects();renderPreview();const firstVisible=drawing.entities.find(e=>e.layer===$('layer-filter').value&&e.type==='ARC');if(firstVisible)selectEntity(firstVisible.handle);else if(selected)selectEntity(selected);}});
$('export-button').addEventListener('click',()=>{if(drawing)window.location.href='/api/drawings/'+drawing.drawing_id+'/export';});
for(const name of ['dragenter','dragover'])$('drop-zone').addEventListener(name,event=>{event.preventDefault();$('drop-zone').classList.add('dragging');});
for(const name of ['dragleave','drop'])$('drop-zone').addEventListener(name,event=>{event.preventDefault();$('drop-zone').classList.remove('dragging');if(name==='drop')upload(event.dataTransfer.files[0]);});
fetch('/api/health').then(r=>{if(!r.ok)throw new Error();$('service-status').textContent='本机服务已连接';}).catch(()=>{$('service-status').textContent='本机服务未连接';message('请先启动个人 CAD 助手。','error');});
