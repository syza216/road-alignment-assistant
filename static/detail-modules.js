(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let design=null,pack=null,facts={},source={},items=[],selected=null;
  let bends=new Map();
  const vertical=['crest_radius','sag_radius','vertical_curve_length'];
  const definitions={
    deflection_angle_deg:['交点转角（°）','number',0,180],
    includes_transitions:['长度包括两端缓和曲线','bool'],
    grade_segment_kind:['坡段类别','select',[['','未知'],['ORDINARY','普通独立坡段'],['RELIEF','连续上坡的缓和坡段']]],
    grade_percent:['本坡段纵坡（%，上坡正、下坡负）','number',-100,100],
    restricted:['本项采用条件','select',[['','按项目正常条件 / 未确认'],['false','正常条件：一般值'],['true','受限条件：最小值或极限值']]],
    justification:['技术经济论证资料出处','text'],
    basic_spiral_pair:['同一圆曲线两端的基本回旋线组合','bool'],
    spiral_in_m:['前回旋线长度 Ls1（m）','number',0.001,100000],
    circular_length_m:['中间圆曲线长度 Lc（m）','number',0.001,100000],
    spiral_out_m:['后回旋线长度 Ls2（m）','number',0.001,100000],
    circular_radius_m:['中间圆曲线半径 R（m，可选）','number',0.001,1000000],
    next_straight_length_m:['至下一完整曲线之间的直线长度（m）','number',0,100000],
    has_next_curve:['本次所选路线后方还有圆曲线','bool'],
    adjacent_turn:['相邻圆曲线转向关系','select',[['','未知'],['SAME','同向'],['OPPOSITE','反向']]],
    evidence_note:['本项补充参数的资料出处','text']
  };
  const metricLabels={horizontal_curve_length:'全弯总长',horizontal_radius:'圆弧半径',min_grade_length:'坡段长度',
    crest_radius:'凸形竖曲线半径',sag_radius:'凹形竖曲线半径',vertical_curve_length:'竖曲线长度'};
  const bendLengths=['circular_radius_m','spiral_in_m','circular_length_m','spiral_out_m'];
  const planar=[...bendLengths,'deflection_angle_deg','includes_transitions','basic_spiral_pair',
    'has_next_curve','next_straight_length_m','adjacent_turn'];
  const shortLabels={circular_radius_m:'圆弧半径',spiral_in_m:'前缓和段',circular_length_m:'中间圆弧',spiral_out_m:'后缓和段',
    deflection_angle_deg:'交点转角',includes_transitions:'总长含两端缓和段',basic_spiral_pair:'基本回旋线组合',
    has_next_curve:'后方还有弯道',next_straight_length_m:'至下一弯的直线',adjacent_turn:'两弯转向'};
  const known=v=>v!=null&&v!==''&&v!=='UNKNOWN';
  const enabled=id=>$('detail-module-list').querySelector('[data-module-id="'+id+'"]')?.checked;
  const displayNumber=n=>Number.isFinite(n)?n.toLocaleString('zh-CN',{maximumFractionDigits:3,useGrouping:false}):'—';

  function itemTitle(item){
    const b=bends.get(item.id);
    if(b)return b.label;
    const code=item.id.startsWith('CAD.')?'':item.id.split('.')[0]+' · ';
    if(item.metric==='horizontal_curve_length'){
      const n=design.measurements.filter(m=>m.metric===item.metric).findIndex(m=>m.id===item.id)+1;
      return '第 '+n+' 弯 · '+code+'桩号未提供 · '+displayNumber(item.value)+' '+item.unit;
    }
    return code+metricLabels[item.metric]+' '+displayNumber(item.value)+' '+item.unit;
  }
  function series(item){
    if(item.metric==='horizontal_curve_length')return planar;
    if(item.metric==='min_grade_length')return ['grade_segment_kind','grade_percent'];
    if(vertical.includes(item.metric))return ['restricted','justification'];
    return [];
  }
  function inputKeys(item,value){
    if(item.metric==='horizontal_curve_length'){
      const keys=[];
      const speed=Number($('condition-speed').value);
      if((enabled('spiral_composition')||enabled('spiral_minimum'))&&(!speed||speed>=60)){
        keys.push('basic_spiral_pair');
        if(value('basic_spiral_pair')!==false)keys.push('spiral_in_m','circular_length_m','spiral_out_m');
      }
      if(enabled('adjacent_straight')){
        if(!known(value('adjacent_turn'))||!known(value('next_straight_length_m'))||known(value('has_next_curve')))keys.push('has_next_curve');
        if(value('has_next_curve')===true||(!known(value('has_next_curve'))&&
            (known(value('next_straight_length_m'))||known(value('adjacent_turn')))))keys.push('next_straight_length_m','adjacent_turn');
      }
      return keys;
    }
    if(item.metric==='min_grade_length'&&enabled('maximum_grade_length'))return ['grade_percent'];
    if(vertical.includes(item.metric)&&enabled('vertical_limits'))return value('restricted')===true?['restricted','justification']:['restricted'];
    return [];
  }
  function displayValue(key,value){
    if(typeof value==='number')return displayNumber(value);
    const def=definitions[key];
    if(def[1]==='select')return def[2].find(([v])=>v===String(value))?.[1]||String(value);
    return typeof value==='boolean'?(value?'是':'否'):String(value);
  }
  function makeInput(key,value){
    const [label,type,low,high]=definitions[key],id='detail-'+key;
    let input;
    if(type==='bool'||type==='select'){
      const options=type==='bool'?[['','请选择'],['true','是'],['false','否']]:low;
      input='<select id="'+id+'" data-detail-field="'+key+'">'+options.map(([v,text])=>
        '<option value="'+esc(v)+'"'+(v===String(value??'')?' selected':'')+'>'+esc(text)+'</option>').join('')+'</select>';
    }else{
      input='<input id="'+id+'" data-detail-field="'+key+'" type="'+type+'" value="'+esc(value)+'" '+
        (type==='number'?'step="any" min="'+low+'" max="'+high+'"':'maxlength="600"')+'>';
    }
    return '<div><label for="'+id+'">'+esc(label)+'</label>'+input+'</div>';
  }
  function editor(){
    const item=items.find(m=>m.id===selected);
    $('detail-editor').hidden=!item;
    if(!item)return;
    const imported=source.facts?.[item.id]||{},current=facts[item.id]||{};
    const original=k=>imported[k]??item[k];
    const value=k=>Object.hasOwn(current,k)?current[k]:item[k];
    const group=series(item),b=bends.get(item.id),stations=b?.stations||{};
    const sizes=[],anchors=[],other=[];
    for(const tag of ['ZH','HY','YH','HZ'])if(stations[tag])anchors.push([tag+' 桩号',stations[tag]]);
    for(const key of group){
      if(!known(original(key)))continue;
      const suffix=key.endsWith('_m')?' m':key==='deflection_angle_deg'?'°':'';
      const row=[shortLabels[key]||definitions[key][0],displayValue(key,original(key))+suffix];
      (bendLengths.includes(key)?sizes:other).push(row);
    }
    sizes.push([metricLabels[item.metric],displayNumber(item.value)+' '+(item.unit==='UNKNOWN'?'图纸单位':item.unit)]);
    $('detail-readings').innerHTML=[sizes,anchors,other].filter(rows=>rows.length).map(rows=>
      '<dl>'+rows.map(([label,val])=>'<div><dt>'+esc(label)+'</dt><dd>'+esc(val)+'</dd></div>').join('')+'</dl>').join('');
    const editable=inputKeys(item,value).filter(k=>!known(original(k))||value(k)!==original(k));
    const main=[],optional=[];
    for(const key of editable){
      const inherited=key==='restricted'&&!known(value(key))&&$('condition-normal').value==='true';
      (inherited?optional:main).push(makeInput(key,value(key)));
    }
    if(editable.length&&!known(imported.evidence_note))optional.push(makeInput('evidence_note',value('evidence_note')));
    $('detail-fields').innerHTML=(main.length?'<h4>本项补充</h4>'+main.join(''):'')+
      (optional.length?'<details><summary>补充说明（可选）</summary>'+optional.join('')+'</details>':'');
    $('detail-item-value').textContent=item.metric==='horizontal_radius'?'当前只读到圆弧半径。补齐四个桩号并重新校核后可检查三段长度。':
      item.source.kind==='CAD'?'图纸读取值':'文件读取值';
    $('detail-apply-family').hidden=!vertical.includes(item.metric)||!editable.includes('restricted')||!known(value('restricted'));
  }
  function capture(event){
    const input=event.target,key=input.dataset.detailField;
    if(!key||!selected)return;
    const type=definitions[key][1],raw=input.value;
    const val=raw===''?null:type==='number'?Number(raw):type==='bool'||key==='restricted'?raw==='true':raw;
    const record=facts[selected]??={};
    record[key]=type==='text'?(val??''):val;
  }
  function selectionStatus(){
    const enabled=[...$('detail-module-list').querySelectorAll('input:checked')].map(e=>e.dataset.moduleId);
    const saved=(design.detail_settings?.enabled??pack.modules.map(m=>m.id)).filter(id=>pack.modules.some(m=>m.id===id));
    const changed=enabled.length!==saved.length||enabled.some(id=>!saved.includes(id));
    const withInput=pack.modules.filter(m=>enabled.includes(m.id)&&design.measurements.some(item=>m.metrics.includes(item.metric))).length;
    const relevant=pack.modules.filter(m=>design.measurements.some(item=>m.metrics.includes(item.metric)));
    $('detail-selection-summary').textContent=`本图 ${withInput} 类${changed?' · 待保存':''}`;
    $('detail-selection-status').hidden=true;
    $('detail-settings').hidden=!relevant.length&&!items.length;
    $('detail-enable-all').hidden=!relevant.length;
  }
  window.DetailModules={
    render(data,catalog,imported){
      design=data;pack=catalog;source=imported||{};bends=new Map(Object.entries(source.bends||{}));facts=structuredClone(data.detail_settings?.facts||{});
      const enabled=data.detail_settings?.enabled??pack.modules.map(m=>m.id);
      $('detail-module-list').innerHTML=pack.modules.map(m=>'<label class="detail-module-option"'+(data.measurements.some(item=>m.metrics.includes(item.metric))?'':' hidden')+'><input type="checkbox" data-module-id="'+esc(m.id)+'"'+(enabled.includes(m.id)?' checked':'')+'><span><strong>'+esc(m.title)+'</strong><small>'+esc(m.scope)+'</small></span></label>').join('');
      const bendNumber=id=>Number(bends.get(id).curve_id?.slice(1)??Infinity);
      const orderedBends=[...bends.keys()].sort((a,b)=>bendNumber(a)-bendNumber(b));
      const byId=new Map(data.measurements.map(m=>[m.id,m]));
      items=[...orderedBends.map(id=>byId.get(id)),...data.measurements.filter(m=>!bends.has(m.id)&&series(m).length)];
      $('detail-item-label').textContent=items.length&&items.every(m=>m.metric.startsWith('horizontal_'))?'选择弯道':'选择检查对象';
      $('detail-item').replaceChildren(...items.map(m=>new Option(itemTitle(m),m.id)));
      selected=items[0]?.id??null;editor();
      selectionStatus();
    },
    collect(){return {enabled:[...$('detail-module-list').querySelectorAll('input:checked')].map(e=>e.dataset.moduleId),facts:structuredClone(facts)};},
    refresh:editor,
    focusItem(id){if(!items.some(m=>m.id===id))return;selected=id;$('detail-item').value=id;editor();$('detail-settings').open=true;}
  };
  $('detail-module-list').addEventListener('input',()=>{selectionStatus();editor();});
  $('detail-enable-all').addEventListener('click',()=>{for(const box of $('detail-module-list').querySelectorAll('label:not([hidden]) input'))box.checked=true;$('detail-module-list').dispatchEvent(new Event('input',{bubbles:true}));});
  $('detail-item').addEventListener('input',e=>e.stopPropagation());
  $('detail-item').addEventListener('change',()=>{selected=$('detail-item').value;editor();});
  $('detail-fields').addEventListener('input',capture);
  $('detail-fields').addEventListener('change',event=>{
    if(['basic_spiral_pair','restricted','has_next_curve'].includes(event.target.dataset.detailField))editor();
  });
  $('condition-normal').addEventListener('change',editor);
  $('condition-speed').addEventListener('input',editor);
  $('detail-apply-family').addEventListener('click',()=>{
    const from=facts[selected]||{};
    for(const item of items.filter(m=>vertical.includes(m.metric))){
      const values=facts[item.id]??={};
      for(const key of ['restricted','justification','evidence_note']){
        if(!known(source.facts?.[item.id]?.[key])&&Object.hasOwn(from,key))values[key]=from[key];
      }
    }
    $('detail-item-value').textContent='已将采用条件与论证出处填入本项目所有竖曲线参数，保存后生效。';
    $('detail-fields').dispatchEvent(new Event('input',{bubbles:true}));
  });
})();
