(() => {
  'use strict';
  let reportId=document.querySelector('script[data-drawing-report]')?.dataset.drawingReport||null;
  let dialog,svg,scene,target,view,sequence=0,drag=null;
  const scenes=new Map(),ns='http://www.w3.org/2000/svg';
  const color=value=>({'#0000ff':'#748bff','#000000':'#eeeeee'}[value.toLowerCase()]||value);
  const el=(tag,attrs={})=>{const node=document.createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))node.setAttribute(key,String(value));return node;};
  const query=selector=>dialog.querySelector(selector);
  async function json(url){const response=await fetch(url);const data=await response.json();if(!response.ok)throw new Error(data.detail||'原图暂时无法打开。');return data;}
  function setView(box){view=box;svg.setAttribute('viewBox',box.join(' '));}
  function fit(extent,local=false){
    const [x1,y1,x2,y2]=extent,w=Math.max(x2-x1,.001),h=Math.max(y2-y1,.001);
    const ratio=svg.clientWidth/Math.max(svg.clientHeight,1);
    let width=local?Math.max(w*3,h*(target?.kind==='GEOMETRY'?3:12)):w*1.08;
    let height=local?Math.max(h*(target?.kind==='GEOMETRY'?3:6),width/ratio):h*1.08;
    width=Math.max(width,height*ratio);height=width/ratio;
    setView([(x1+x2-width)/2,(y1+y2-height)/2,width,height]);
  }
  function position(event){return new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());}
  function zoom(factor,point){
    if(!view)return;
    const total=Math.max(scene.bounds[2]-scene.bounds[0],scene.bounds[3]-scene.bounds[1],1);
    if(view[2]*factor<total/100000||view[2]*factor>total*5)return;
    const p=point||{x:view[0]+view[2]/2,y:view[1]+view[3]/2};
    setView([p.x-(p.x-view[0])*factor,p.y-(p.y-view[1])*factor,view[2]*factor,view[3]*factor]);
  }
  function init(){
    if(dialog)return;
    dialog=document.createElement('dialog');dialog.id='drawing-location-dialog';dialog.setAttribute('aria-labelledby','drawing-location-title');
    dialog.innerHTML=`<header class="drawing-location-header"><div><span class="drawing-location-eyebrow">报告对应原图</span><h2 id="drawing-location-title">正在定位…</h2><p class="drawing-location-file"></p></div><button type="button" data-drawing-action="close" aria-label="关闭原图">关闭 ×</button></header>
      <div class="drawing-location-info"><strong class="drawing-location-value"></strong><span class="drawing-location-note"></span><p class="drawing-location-annotation" hidden></p><p class="drawing-location-derivation" hidden></p></div>
      <div class="drawing-location-controls"><div><button type="button" data-drawing-action="focus">定位本项</button><button type="button" data-drawing-action="detail">放大标注</button><button type="button" data-drawing-action="all">查看全图</button><button type="button" data-drawing-action="in" aria-label="放大原图">＋</button><button type="button" data-drawing-action="out" aria-label="缩小原图">－</button></div><span>滚轮缩放 · 拖动平移</span></div>
      <div class="drawing-location-canvas"><svg role="img" aria-label="原始 CAD 图线及所选参数位置"></svg><p class="drawing-location-status" role="status">正在读取原图…</p></div>
      <footer class="drawing-location-footer"><span><i></i>黄色为当前对象；图线按原图颜色区分</span><span class="drawing-location-context"></span></footer>`;
    document.body.append(dialog);svg=query('svg');
    dialog.addEventListener('click',event=>{
      const action=event.target.closest('[data-drawing-action]')?.dataset.drawingAction;
      if(action==='close'){dialog.close();return;}
      if(!target||!scene)return;
      if(action==='focus')fit(target.context_bounds||target.bounds,!target.context_bounds);
      if(action==='detail')fit(target.bounds,true);
      if(action==='all')fit(scene.bounds);
      if(action==='in')zoom(.7);
      if(action==='out')zoom(1/.7);
    });
    dialog.addEventListener('close',()=>{sequence++;drag=null;});
    svg.addEventListener('wheel',event=>{if(!scene)return;event.preventDefault();zoom(event.deltaY<0?.83:1/.83,position(event));},{passive:false});
    svg.addEventListener('pointerdown',event=>{if(!view||event.button!==0)return;svg.setPointerCapture(event.pointerId);drag={x:event.clientX,y:event.clientY,view:[...view]};svg.classList.add('panning');});
    svg.addEventListener('pointermove',event=>{if(!drag)return;const scale=drag.view[2]/svg.clientWidth;setView([drag.view[0]-(event.clientX-drag.x)*scale,drag.view[1]-(event.clientY-drag.y)*scale,...drag.view.slice(2)]);});
    const end=()=>{drag=null;svg.classList.remove('panning');};
    svg.addEventListener('pointerup',end);svg.addEventListener('pointercancel',end);svg.addEventListener('lostpointercapture',end);
  }
  function render(){
    const fragment=document.createDocumentFragment();
    const paths=new Set(target.paths.map(p=>JSON.stringify(p)));
    for(const line of scene.lines){fragment.append(el('polyline',{points:line.points.map(p=>p.join(',')).join(' '),fill:'none',stroke:color(line.color),'stroke-width':1,'vector-effect':'non-scaling-stroke'}));}
    for(const text of scene.texts){
      const node=el('text',{x:text.x,y:text.y,fill:paths.has(JSON.stringify(text.path))?'#ffe066':color(text.color),'font-size':text.height,'text-anchor':text.anchor,'dominant-baseline':text.baseline,transform:`rotate(${text.rotation} ${text.x} ${text.y})`});
      text.text.split('\n').forEach((line,i)=>{const span=el('tspan',{x:text.x,dy:i?'1.3em':'0'});span.textContent=line;node.append(span);});fragment.append(node);
    }
    const highlight=el('g',{'data-drawing-highlight':target.item_id});
    for(const line of scene.lines.filter(line=>paths.has(JSON.stringify(line.path))))highlight.append(el('polyline',{points:line.points.map(p=>p.join(',')).join(' '),fill:'none',stroke:'#ffe066','stroke-width':5,'stroke-linecap':'round','vector-effect':'non-scaling-stroke'}));
    const [x1,y1,x2,y2]=target.bounds,pad=Math.max(x2-x1,y2-y1,.01)*.06;
    if(target.kind==='ANNOTATION')highlight.append(el('rect',{x:x1-pad,y:y1-pad,width:x2-x1+pad*2,height:y2-y1+pad*2,fill:'#ffe066','fill-opacity':.09,stroke:'#ffe066','stroke-width':2,'vector-effect':'non-scaling-stroke'}));
    fragment.append(highlight);svg.replaceChildren(fragment);fit(target.context_bounds||target.bounds,!target.context_bounds);
    query('.drawing-location-status').hidden=true;
  }
  async function open(item){
    if(!reportId)return;
    init();const request=++sequence,id=reportId;target=null;scene=null;view=null;
    query('#drawing-location-title').textContent=item+' · 正在定位';
    for(const selector of ['.drawing-location-file','.drawing-location-value','.drawing-location-note','.drawing-location-context'])query(selector).textContent='';
    for(const selector of ['.drawing-location-annotation','.drawing-location-derivation'])query(selector).hidden=true;
    const status=query('.drawing-location-status');status.textContent='正在读取原图…';status.hidden=false;
    svg.replaceChildren();if(!dialog.open)dialog.showModal();
    try{
      const found=await json('/api/projects/reports/'+encodeURIComponent(id)+'/drawing?item='+encodeURIComponent(item));
      if(request!==sequence)return;
      const drawing=scenes.get(found.scene_key)||await json(found.scene_url);
      if(request!==sequence)return;
      if(drawing.key!==found.scene_key)throw new Error('图纸版本发生变化，请重新打开。');
      if(scenes.size>=4)scenes.delete(scenes.keys().next().value);scenes.set(found.scene_key,drawing);
      target=found;scene=drawing;
      query('#drawing-location-title').textContent=found.item_id+' · '+found.title;
      query('.drawing-location-file').textContent=found.filename+' · 图层 '+found.layer;
      query('.drawing-location-value').textContent='本次检查值 '+found.value+' '+found.unit;
      query('.drawing-location-note').textContent=found.location_note;
      query('.drawing-location-context').textContent=drawing.context;
      query('[data-drawing-action="detail"]').textContent=found.kind==='ANNOTATION'?'放大标注':'放大对象';
      const annotation=query('.drawing-location-annotation');annotation.textContent='原始标注：'+found.annotation;annotation.hidden=!found.annotation;
      const derivation=query('.drawing-location-derivation');derivation.textContent=found.derivation;derivation.hidden=!found.derivation;
      render();
    }catch(error){if(request===sequence){status.textContent=error.message;query('#drawing-location-title').textContent=item+' · 原图定位';}}
  }
  document.addEventListener('click',event=>{const button=event.target.closest('[data-locate-item]');if(button)open(button.dataset.locateItem);});
  window.DrawingLocator={setReport(id){if(id!==reportId&&dialog?.open)dialog.close();reportId=id;},open};
})();
