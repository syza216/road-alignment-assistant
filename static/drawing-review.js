(()=>{
const $=id=>document.getElementById(id),q=new URLSearchParams(location.search),drawing=q.get('drawing');let result=null,busy=false,target=q.get('target_project'),error='',changed=false;
const names={PROFILE:'纵断面',SECTIONS:'逐桩横断面',STANDARD:'标准横断面',UNKNOWN:'未识别类型'};
const fields={left_width:'左路基宽 m',right_width:'右路基宽 m',total_width:'总宽 m',design_elevation:'设计高程 m',ground_elevation:'地面高程 m',cut_area:'挖方面积 m²',fill_area:'填方面积 m²',fill_height:'填方高 m',cut_depth:'挖方深 m',left_crossfall:'左横坡 %',right_crossfall:'右横坡 %'};
function el(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
function fmt(v){return typeof v==='number'?Number(v.toFixed(4)).toLocaleString('zh-CN'):v??'—';}
async function api(path,data){const r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const a=await r.json();if(!r.ok)throw Error(typeof a.detail==='string'?a.detail:'处理失败，请检查输入。');return a;}
function guidance(){
 const flow=window.CadFlow;if(!flow)return;
 const geometry=()=>location.assign($('geometry-link').href),settings=()=>flow.focus('kind');
 if(!drawing){flow.set({step:2,title:'先选择一张图纸',detail:'从开始检查上传DWG或DXF，读取结果会显示在这里。',label:'返回开始检查 →',action:()=>location.assign('/start')});return;}
 if(busy){flow.set({step:2,title:'正在处理本次图纸',detail:$('message').textContent||'读取完成后即可继续，无需重复上传。',label:'处理中，请稍候…',disabled:true});return;}
 if(error){flow.set({step:2,title:'这次读取没有完成',detail:error,label:'重试读取 →',action:()=>run(analyze),secondary:{label:'修改读取设置',action:settings}});return;}
 if(!result){flow.set({step:2,title:changed?'读取设置已修改':'准备读取图纸',detail:'按当前类型和标注单位重新读取，更新后再继续。',label:'按当前设置读取 →',action:()=>run(analyze),secondary:{label:'修改读取设置',action:settings}});return;}
 if(result.measurements.length){flow.set({step:2,title:`已读取 ${result.measurements.length} 项参数`,detail:'参数和源标注已关联。保存到项目后，可设置设计条件并运行检查。',label:'保存参数，设置条件 →',action:()=>$('save').click(),secondary:{label:'查看读取的参数',action:()=>flow.focus('result')}});return;}
 if(result.kind==='UNKNOWN'||!(result.sections?.length||result.standard_parameters?.length)){
  flow.set({step:2,title:'还没有读到可用的断面参数',detail:'如果这是平面图，请进入路线图层读取；如果是纵断面或横断面，先选择正确的图纸类型再试一次。',label:'进入平面路线读取 →',action:geometry,secondary:{label:'手动选择图纸类型',action:settings}});return;
 }
 const hasTarget=result.options.target_width_m!=null||result.options.target_crossfall_pct!=null;
 flow.set({step:hasTarget?4:3,title:`${names[result.kind]}已读取${hasTarget?'并完成目标核对':''}`,detail:hasTarget?'查看实际宽度、横坡与项目目标的差异，再打开报告。横断面使用本页的目标核对流程。':'横断面在本页继续：填写目标宽度或横坡，重新计算差异，也可直接导出已读取的参数；它不进入平纵线形的七类规则检查。',
 label:hasTarget?'查看横断面报告 →':'设置横断面目标 →',action:()=>hasTarget?location.assign($('export-html').href):flow.focus('width'),
 secondary:{label:hasTarget?'调整目标':'查看已有读取报告',action:()=>hasTarget?flow.focus('width'):location.assign($('export-html').href)}});
}
function controls(){for(const id of ['analyze','kind','unit','width','crossfall','gap','ordinary'])$(id).disabled=busy||!drawing;$('save').disabled=busy||!result?.measurements.length;guidance();}
async function run(fn){if(busy)return;busy=true;error='';controls();try{await fn();}catch(e){error=e.message;$('message').textContent=e.message;}finally{busy=false;controls();}}
function table(title,headers,rows,refs){const parent=$('tables');parent.append(el('h2',title));const wrap=el('div');wrap.className='results';const t=el('table'),head=el('tr');headers.forEach(h=>head.append(el('th',h)));head.append(el('th','来源'));t.append(head);rows.forEach((row,i)=>{const tr=el('tr');row.forEach(v=>tr.append(el('td',fmt(v))));const td=el('td'),d=el('details');d.append(el('summary','查看原文 / 对象'),el('pre',JSON.stringify(refs?.[i]||[],null,2)));td.append(d);tr.append(td);t.append(tr);});wrap.append(t);parent.append(wrap);}
function render(a){result=a;$('result').hidden=false;$('filename').textContent=a.filename;$('summary').textContent=[names[a.kind],a.summary.measurements?`${a.summary.measurements} 项规则参数`:null,a.summary.sections?`${a.summary.sections} 个横断面`:null,a.summary.standard_parameters?`${a.summary.standard_parameters} 项标准断面参数`:null,`一致性/项目目标检查：${a.summary.checks.PASS||0} 项通过，${a.summary.checks.FAIL||0} 项差异`].filter(Boolean).join(' · ');
const base=`/api/cad/drawings/${drawing}/interpretations/${a.id}/export`;for(const f of ['csv','html','json'])$('export-'+f).href=base+'?format='+f;
$('tables').replaceChildren();$('issues').replaceChildren(...a.issues.map(s=>el('p',s)));if(a.dimension_unit)$('issues').prepend(el('p','尺寸标注单位：'+a.dimension_unit+'；按图内单位说明换算为米。')); $('save-panel').hidden=!a.measurements.length;$('result').before($('save-panel'));$('section-settings').hidden=a.kind==='PROFILE';
if(a.grades?.length)table('纵坡与完整坡长',['编号','坡度 %','坡长（标注单位）'],a.grades.map(g=>[g.id,g.grade_pct,g.length]),a.grades.map(g=>g.evidence));
if(a.vertical_curves?.length)table('竖曲线参数',['编号','形状','半径（标注单位）','切线长 T','长度 2T'],a.vertical_curves.map(c=>[c.id,c.metric==='crest_radius'?'凸形':c.metric==='sag_radius'?'凹形':'未确定',c.radius,c.tangent,c.length]),a.vertical_curves.map(c=>c.evidence));
if(a.sections?.length){const keys=Object.keys(fields).filter(k=>a.sections.some(s=>k in s.values));table('逐桩横断面参数',['桩号',...keys.map(k=>fields[k]),'左右宽度之和 m'],a.sections.map(s=>[s.station,...keys.map(k=>s.values[k]),s.width_sum]),a.sections.map(s=>s.evidence));}
if(a.standard_parameters?.length)table('标准断面标注',['类型','部位','数值','单位'],a.standard_parameters.map(s=>[s.kind==='DIMENSION'?'尺寸':'横坡',s.label,s.value,s.unit]),a.standard_parameters.map(s=>s.evidence));
if(a.side_slopes?.length)table('边坡标注（按近邻桩号关联）',['桩号','坡率','关联说明'],a.side_slopes.map(s=>[s.station,'1:'+s.ratio,s.association]),a.side_slopes.map(s=>s.evidence));
if(a.checks.length)table('标注一致性与项目目标检查',['项目','读取/计算值','对照值','结果'],a.checks.map(c=>[c.label,c.actual,c.expected,c.status==='PASS'?'通过':'发现差异']),a.checks.map(c=>c.evidence));
if(a.earthwork){const e=a.earthwork;$('tables').append(el('h2','土方估算'),el('p',`挖方 ${fmt(e.cut_m3)} m³ · 填方 ${fmt(e.fill_m3)} m³ · 已连接 ${e.intervals.length} 个区间 · 跳过 ${e.skipped.length} 个区间`),el('p',e.method));}
$('reading-current').textContent=`已识别：${names[a.kind]} · 本次标注长度单位：${{m:'米',cm:'厘米',mm:'毫米'}[a.annotation_unit]||a.annotation_unit}。如与图纸不符，展开下方修改。`;
$('message').textContent=a.measurements.length?'读取完成，可直接保存参数并进入规则检查。':'读取完成，参数与检查结果如下。';changed=false;}
async function analyze(){const num=id=>$(id).value===''?null:Number($(id).value);result=null;$('result').hidden=$('save-panel').hidden=true;$('message').textContent='正在读取标注、属性块与尺寸…';guidance();render(await api(`/api/cad/drawings/${drawing}/interpret`,{kind:$('kind').value,annotation_unit:$('unit').value,target_width_m:num('width'),target_crossfall_pct:num('crossfall'),max_gap_m:num('gap')}));}
$('analyze').onclick=()=>run(analyze);
for(const id of ['kind','unit','width','crossfall','gap'])$(id).addEventListener('input',()=>{result=null;changed=true;error='';$('result').hidden=true;$('save-panel').hidden=true;$('message').textContent='设置已变更，点击下方“按当前设置读取”更新结果。';controls();});
$('save').onclick=()=>run(async()=>{if(!result?.measurements.length)return;$('message').textContent='正在保存参数并进入条件设置…';guidance();let project;if(target)project=await api('/api/projects/'+target);else{project=await api('/api/projects',{title:result.filename.slice(0,120)});target=project.id;history.replaceState(null,'',`/drawing-review?drawing=${drawing}&target_project=${target}&flow=1`);}
await api(`/api/cad/drawings/${drawing}/interpretations/${result.id}/import`,{project_id:target,expected_revision:project.head_revision,ordinary_slopes:$('ordinary').checked});location.assign('/projects?project='+target+'&flow=1&drawing='+drawing+'&reader=drawing-review&reading_result='+result.id);});
run(async()=>{if(!drawing)throw Error('请从“导入文件”上传 DWG 或 DXF 图纸。');$('geometry-link').href='/cad?drawing='+drawing+'&geometric=1&flow=1'+(target?'&target_project='+target:'');const saved=q.get('interpretation');if(saved&&/^[a-f0-9]{32}$/.test(saved)){const a=await api(`/api/cad/drawings/${drawing}/interpretations/${saved}`);const o=a.options;for(const [id,value] of Object.entries({kind:o.kind,unit:o.annotation_unit,width:o.target_width_m??'',crossfall:o.target_crossfall_pct??'',gap:o.max_gap_m}))$(id).value=value;render(a);}else await analyze();});
})();
