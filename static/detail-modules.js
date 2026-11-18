(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let design=null,pack=null,facts={},selected=null;
  const vertical=['crest_radius','sag_radius','vertical_curve_length'];
  const definitions={
    deflection_angle_deg:['交点转角（°）','number',0,180],
    includes_transitions:['长度包括两端缓和曲线','bool'],
    grade_segment_kind:['坡段类别','select',[['','未知'],['ORDINARY','普通独立坡段'],['RELIEF','连续上坡的缓和坡段']]],
    grade_percent:['本坡段纵坡（%，上坡正、下坡负）','number',-100,100],
    restricted:['本项采用条件','select',[['','按项目正常条件 / 未确认'],['false','正常条件：一般值'],['true','受限条件：最小值或极限值']]],
    justification:['技术经济论证资料出处','text'],
    segment_context:['本项所在路段','select',[['','沿用项目路段类型'],['OPEN_ROAD','普通路段'],['BRIDGE','桥梁'],['TUNNEL','隧道'],['UNKNOWN','未知']]],
    tunnel_length_m:['所属隧道全长（m）','number',0.001,100000],
    basic_spiral_pair:['同一圆曲线两端的基本回旋线组合','bool'],
    spiral_in_m:['前回旋线长度 Ls1（m）','number',0.001,100000],
    circular_length_m:['中间圆曲线长度 Lc（m）','number',0.001,100000],
    spiral_out_m:['后回旋线长度 Ls2（m）','number',0.001,100000],
    circular_radius_m:['中间圆曲线半径 R（m，可选）','number',0.001,1000000],
    next_straight_length_m:['至下一完整曲线之间的直线长度（m）','number',0,100000],
    has_next_curve:['本次所选路线后方还有圆曲线','bool'],
    adjacent_turn:['相邻圆曲线转向关系','select',[['','未知'],['SAME','同向'],['OPPOSITE','反向']]],
    bridge_part:['桥梁位置','select',[['','未填写'],['MAIN','桥上'],['APPROACH','桥头引道']]],
    bridge_scale:['桥梁规模','select',[['','未填写'],['LARGE_MEDIUM','大桥 / 中桥'],['OTHER','其他（含小桥）'],['UNKNOWN','未知']]],
    mixed_traffic_busy:['是否位于城镇附近混合交通繁忙处','bool'],
    evidence_note:['本项补充参数的资料出处','text']
  };
  function fields(item){
    if(item.metric==='horizontal_curve_length')return ['deflection_angle_deg','includes_transitions','restricted','basic_spiral_pair','spiral_in_m','circular_length_m','spiral_out_m','circular_radius_m','has_next_curve','next_straight_length_m','adjacent_turn','evidence_note'];
    if(item.metric==='min_grade_length')return ['grade_segment_kind','grade_percent','evidence_note'];
    if(vertical.includes(item.metric))return ['restricted','justification','evidence_note'];
    return [];
  }
  function editor(){
    const item=design.measurements.find(m=>m.id===selected);
    $('detail-fields').innerHTML='';$('detail-apply-family').hidden=!item||!vertical.includes(item.metric);
    if(!item)return;
    $('detail-item-value').textContent='读取值：'+item.value+' '+item.unit+'。这里补充采用条件，原始测量值保持在来源记录中。';
    $('detail-fields').innerHTML=fields(item).map(key=>{
      const [label,type,low,high]=definitions[key],v=(Object.hasOwn(facts[item.id]||{},key)?facts[item.id][key]:item[key])??'';
      let input;
      if(type==='bool'||type==='select'){
        const opts=type==='bool'?[['','未知'],['true','是'],['false','否']]:low;
        input='<select data-detail-field="'+key+'" id="detail-'+key+'">'+opts.map(([value,text])=>'<option value="'+value+'"'+(String(v)===value?' selected':'')+'>'+text+'</option>').join('')+'</select>';
      }else input='<input data-detail-field="'+key+'" id="detail-'+key+'" type="'+type+'" value="'+esc(v)+'" '+(type==='number'?'step="any" min="'+low+'" max="'+high+'"':'maxlength="600"')+'>';
      return '<div><label for="detail-'+key+'">'+label+'</label>'+input+'</div>';
    }).join('');
  }
  function capture(){
    if(!selected)return;
    const values={...(facts[selected]||{})};
    for(const input of $('detail-fields').querySelectorAll('[data-detail-field]')){
      const key=input.dataset.detailField,raw=input.value;
      values[key]=definitions[key][1]==='number'?(raw===''?null:Number(raw)):
        ['includes_transitions','restricted','basic_spiral_pair','mixed_traffic_busy','has_next_curve'].includes(key)?(raw===''?null:raw==='true'):
        ['grade_segment_kind','segment_context','adjacent_turn','bridge_part','bridge_scale'].includes(key)?(raw||null):raw;
    }
    facts[selected]=values;
  }
  function selectionStatus(){
    const enabled=[...$('detail-module-list').querySelectorAll('input:checked')].map(e=>e.dataset.moduleId);
    const saved=(design.detail_settings?.enabled??pack.modules.map(m=>m.id)).filter(id=>pack.modules.some(m=>m.id===id));
    const changed=enabled.length!==saved.length||enabled.some(id=>!saved.includes(id));
    const withInput=pack.modules.filter(m=>enabled.includes(m.id)&&design.measurements.some(item=>m.metrics.includes(item.metric))).length;
    const relevant=pack.modules.filter(m=>design.measurements.some(item=>m.metrics.includes(item.metric)));
    $('detail-selection-summary').textContent=`本图 ${withInput} 类${changed?' · 待保存':''}`;
    $('detail-selection-status').hidden=true;
    $('detail-settings').hidden=!relevant.length;
  }
  window.DetailModules={
    render(data,catalog){
      design=data;pack=catalog;facts=structuredClone(data.detail_settings?.facts||{});
      const enabled=data.detail_settings?.enabled??pack.modules.map(m=>m.id);
      $('detail-module-list').innerHTML=pack.modules.map(m=>'<label class="detail-module-option"'+(data.measurements.some(item=>m.metrics.includes(item.metric))?'':' hidden')+'><input type="checkbox" data-module-id="'+esc(m.id)+'"'+(enabled.includes(m.id)?' checked':'')+'><span><strong>'+esc(m.title)+'</strong><small>'+esc(m.scope)+'</small></span></label>').join('');
      const eligible=data.measurements.filter(m=>fields(m).length);
      $('detail-item').innerHTML=eligible.map(m=>'<option value="'+esc(m.id)+'">'+esc(m.id+' · '+m.value+' '+m.unit)+'</option>').join('');
      selected=eligible[0]?.id??null;editor();
      $('detail-empty').hidden=eligible.length>0;$('detail-editor').hidden=!eligible.length;
      selectionStatus();
    },
    collect(){return {enabled:[...$('detail-module-list').querySelectorAll('input:checked')].map(e=>e.dataset.moduleId),facts:structuredClone(facts)};},
    focusItem(id){if(!design?.measurements.some(m=>m.id===id&&fields(m).length))return;capture();selected=id;$('detail-item').value=id;editor();$('detail-settings').open=true;}
  };
  $('detail-module-list').addEventListener('input',selectionStatus);
  $('detail-enable-all').addEventListener('click',()=>{for(const box of $('detail-module-list').querySelectorAll('label:not([hidden]) input'))box.checked=true;$('detail-module-list').dispatchEvent(new Event('input',{bubbles:true}));});
  $('detail-item').addEventListener('input',e=>e.stopPropagation());
  $('detail-item').addEventListener('change',()=>{selected=$('detail-item').value;editor();});
  $('detail-fields').addEventListener('input',capture);
  $('detail-apply-family').addEventListener('click',()=>{
    capture();const source=facts[selected]||{};
    for(const item of design.measurements.filter(m=>vertical.includes(m.metric)))facts[item.id]={...(facts[item.id]||{}),restricted:source.restricted??null,justification:source.justification||'',evidence_note:source.evidence_note||''};
    $('detail-item-value').textContent='已将采用条件与论证出处填入本项目所有竖曲线参数，保存后生效。';
    $('detail-fields').dispatchEvent(new Event('input',{bubbles:true}));
  });
})();
