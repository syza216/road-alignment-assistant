'use strict';
let mainCase=null, candidateRule=null, scenarioReport=null, activeCurve=null, checkPending=false;
const caseNode=id=>document.getElementById(id);
const caseNumber=value=>typeof value==='number'?value.toLocaleString('zh-CN',{maximumFractionDigits:3}):'—';
function setCaseMessage(text,error=false){caseNode('case-message').textContent=text;caseNode('case-message').className='case-message'+(error?' error':'');}
function selectedCaseCurve(handle){
  const changed=activeCurve!==handle;
  activeCurve=handle;
  for(const row of caseNode('case-results').querySelectorAll('tr'))row.classList.toggle('active',row.dataset.handle===handle);
  for(const path of caseNode('route-paths').children)path.classList.toggle('active',path.dataset.handle===handle);
  if(changed&&typeof resetEvidenceAnswer==='function')resetEvidenceAnswer();
}
function routePreview(){
  const segments=mainCase.route_segments;
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  for(const s of segments)for(const [x,y]of s.points){minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);}
  const scale=Math.min(420/Math.max(maxX-minX,1),450/Math.max(maxY-minY,1));
  const position=([x,y])=>[90+(x-minX)*scale,510-(y-minY)*scale];
  const ns='http://www.w3.org/2000/svg';caseNode('route-paths').replaceChildren();caseNode('route-labels').replaceChildren();
  for(const s of segments){
    const path=document.createElementNS(ns,'path');path.dataset.handle=s.handle;
    path.setAttribute('d',s.points.map((p,i)=>(i?'L':'M')+position(p).map(n=>n.toFixed(2)).join(',')).join(' '));
    path.classList.add(s.type==='ARC'?'route-arc':'route-link');
    if(s.type==='ARC'){
      const curve=mainCase.curves.find(c=>c.handle===s.handle);
      path.setAttribute('tabindex','0');path.setAttribute('role','button');path.setAttribute('aria-label','选择 '+curve.curve_id+' 半径 '+caseNumber(curve.radius_raw));
      path.addEventListener('click',()=>selectedCaseCurve(s.handle));
      path.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();selectedCaseCurve(s.handle);}});
      const p=position(s.points[Math.floor(s.points.length/2)]),label=document.createElementNS(ns,'text');
      label.setAttribute('x',p[0]+14);label.setAttribute('y',p[1]-8);label.textContent=curve.curve_id+' / R'+caseNumber(curve.radius_raw);caseNode('route-labels').append(label);
    }
    caseNode('route-paths').append(path);
  }
  for(const [name,point]of [['起点 K0+000',segments[0].points[0]],['终点 K5+805.421',segments.at(-1).points.at(-1)]]){
    const p=position(point),label=document.createElementNS(ns,'text');label.setAttribute('x',p[0]-50);label.setAttribute('y',p[1]+23);label.textContent=name;caseNode('route-labels').append(label);
  }
}
function caseRows(){
  caseNode('case-results').replaceChildren();
  for(const curve of mainCase.curves){
    const check=scenarioReport?.results.find(r=>r.handle===curve.handle),calc=check?.conditional_calculation;
    const row=document.createElement('tr');row.dataset.handle=curve.handle;
    const first=document.createElement('td'),button=document.createElement('button');first.className='curve-identity';button.type='button';button.textContent=curve.curve_id+' / #'+curve.handle;button.addEventListener('click',()=>selectedCaseCurve(curve.handle));first.append(button);row.append(first);
    for(const [label,text]of [['半径（推定 m）',caseNumber(curve.radius_m_inferred)],['一般值（m）',caseNumber(calc?.threshold_m)]]){const td=document.createElement('td');td.className='numeric';td.dataset.label=label;td.textContent=text;row.append(td);}
    const resultCell=document.createElement('td'),tag=document.createElement('span');resultCell.className='conditional-cell';tag.className='calc-tag '+(calc?(calc.outcome==='MEETS_GENERAL_VALUE'?'meets':'below'):'waiting');tag.textContent=calc?calc.label:'待检查';resultCell.append(tag);row.append(resultCell);
    const status=document.createElement('td');status.className='formal-pending';status.textContent='待复核';row.append(status);caseNode('case-results').append(row);
  }
  if(activeCurve)selectedCaseCurve(activeCurve);
}
function resetScenario(){
  scenarioReport=null;caseNode('export-check-button').disabled=true;caseRows();
  const speed=caseNode('scenario-speed').value,threshold=candidateRule.thresholds_m_by_speed_kmh[speed];
  caseNode('rule-threshold').textContent=threshold!=null?'假设 '+speed+' km/h → 一般值 '+caseNumber(threshold)+' m':'先选择设计速度';
  caseNode('scenario-summary').textContent='选择速度后开始检查。';
  if(typeof resetEvidenceAnswer==='function')resetEvidenceAnswer();
}
async function runScenario(){
  if(!mainCase||checkPending)return;
  checkPending=true;caseNode('check-case-button').disabled=true;caseNode('scenario-speed').disabled=true;
  for(const b of document.querySelectorAll('[data-scenario-speed]'))b.disabled=true;
  caseNode('export-check-button').disabled=true;setCaseMessage('正在检查…');
  try{
    const speed=caseNode('scenario-speed').value;
    const response=await fetch('/api/main-case/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({design_speed_kmh:speed?Number(speed):null,mode:'scenario'})});
    const report=await response.json();if(!response.ok)throw new Error(typeof report.detail==='string'?report.detail:'核对失败，请重试。');
    scenarioReport=report;caseRows();
    caseNode('scenario-summary').textContent=speed?'假设 '+speed+' km/h · '+report.summary.meets_general_value+' 处达到一般值 · '+report.summary.below_general_value+' 处低于一般值':'设计速度未提供 · 8处待核';
    const reasons=[...new Set(report.results.flatMap(r=>r.review_reasons))];caseNode('review-reasons').replaceChildren();
    for(const text of reasons){const li=document.createElement('li');li.textContent=text;caseNode('review-reasons').append(li);}
    setCaseMessage('检查完成 · 采用假设条件');caseNode('export-check-button').disabled=false;
    if(typeof resetEvidenceAnswer==='function')resetEvidenceAnswer();
  }catch(error){setCaseMessage(error.message||'核对服务暂不可用。',true);}
  finally{checkPending=false;caseNode('check-case-button').disabled=false;caseNode('scenario-speed').disabled=false;for(const b of document.querySelectorAll('[data-scenario-speed]'))b.disabled=false;}
}
async function loadMainCase(){
  try{
    const response=await fetch('/api/main-case'),data=await response.json();if(!response.ok)throw new Error(data.detail||'主案例尚未配置。');
    mainCase=data.case;candidateRule=data.rule;caseNode('case-content').hidden=false;
    if(!mainCase.curves.length||!mainCase.route_segments.length)throw new Error('路线尚未形成可核对的圆曲线清单。');
    const facts=caseNode('route-facts');facts.replaceChildren();
    for(const [label,value]of [['几何总长',caseNumber(mainCase.length_raw)+' 图纸单位'],['起终点桩号长度',caseNumber(mainCase.station_length_m)+' m'],['米制一致性差值',mainCase.length_difference_if_m.toFixed(6)+' m'],['证据判断',mainCase.units.assessment==='CONSISTENT_WITH_METERS'?'路线数值与米制一致；尚未人工确认':'单位证据不足']]){
      const p=document.createElement('p'),small=document.createElement('span'),strong=document.createElement('strong');small.textContent=label;strong.textContent=value;p.append(small,strong);facts.append(p);
    }
    caseNode('rule-source').textContent='条款 '+candidateRule.source.clause+' / 表 '+candidateRule.source.table+' · PDF 第 '+candidateRule.source.pdf_page+' 页 / 印刷第 '+candidateRule.source.printed_page+' 页';
    caseNode('rule-hash').textContent='源 PDF SHA256 '+candidateRule.source.sha256;
    caseNode('rule-values').replaceChildren();
    for(const [speed,radius]of Object.entries(candidateRule.thresholds_m_by_speed_kmh).sort((a,b)=>Number(b[0])-Number(a[0]))){const p=document.createElement('p');p.textContent=speed+' km/h → '+caseNumber(radius)+' m';caseNode('rule-values').append(p);}
    routePreview();activeCurve=mainCase.curves.reduce((a,b)=>a.radius_raw<b.radius_raw?a:b).handle;resetScenario();
    setCaseMessage('图纸已载入 · '+mainCase.segment_count+' 段路线 · '+mainCase.curves.length+' 处圆曲线');
    window.dispatchEvent(new Event('main-case-ready'));
  }catch(error){setCaseMessage(error.message||'主案例暂时无法载入，可在下方继续查看 DXF 属性。',true);}
}
caseNode('scenario-speed').addEventListener('change',()=>{if(mainCase)resetScenario();});
caseNode('check-case-button').addEventListener('click',runScenario);
for(const button of document.querySelectorAll('[data-scenario-speed]'))button.addEventListener('click',()=>{if(mainCase&&!checkPending){caseNode('scenario-speed').value=button.dataset.scenarioSpeed;resetScenario();runScenario();}});
caseNode('export-check-button').addEventListener('click',()=>{if(scenarioReport)window.location.href='/api/checks/'+scenarioReport.report_id+'/export';});
loadMainCase();
