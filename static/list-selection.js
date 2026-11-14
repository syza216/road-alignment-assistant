(() => {
  'use strict';
  window.ListSelection = function (root, {onDelete}) {
    let rows=[], selected=new Set(), busy=false;
    const all=root.querySelector('[data-list-all]'),count=root.querySelector('[data-list-count]'),button=root.querySelector('[data-list-delete]');
    function sync() {
      all.checked=rows.length>0&&selected.size===rows.length;
      all.indeterminate=selected.size>0&&selected.size<rows.length;
      all.disabled=busy||!rows.length;
      count.textContent=`已选 ${selected.size} 项`;
      button.disabled=busy||!selected.size;
      for(const box of root.querySelectorAll('[data-list-select]')){
        box.checked=selected.has(box.dataset.listSelect);box.disabled=busy;
      }
    }
    root.addEventListener('change',event=>{
      const box=event.target;
      if(busy)return;
      if(box===all)selected=box.checked?new Set(rows.map(r=>r.group_token)):new Set();
      else if(box.matches('[data-list-select]')){
        if(!rows.some(r=>r.group_token===box.dataset.listSelect))return;
        if(box.checked)selected.add(box.dataset.listSelect);else selected.delete(box.dataset.listSelect);
      }else return;
      sync();
    });
    button.addEventListener('click',()=>{if(!busy)onDelete(rows.filter(r=>selected.has(r.group_token)));});
    sync();
    return {
      setRows(value){rows=value;const tokens=new Set(rows.map(r=>r.group_token));selected=new Set([...selected].filter(t=>tokens.has(t)));sync();},
      setBusy(value){busy=value;sync();},
      clear(){selected.clear();sync();}
    };
  };
  window.ListBatch = function (root, options) {
    const controls=window.ListSelection(root,options),items=root.querySelector('[data-list-items]');
    return {...controls,setRows(rows){
      items.replaceChildren();
      for(const row of rows){
        const label=document.createElement('label');label.className='list-batch-item';
        const box=document.createElement('input');box.type='checkbox';box.dataset.listSelect=row.group_token;
        const text=document.createElement('span'),title=document.createElement('span'),meta=document.createElement('small');
        title.textContent=row.title;meta.textContent=(row.updated_at||row.created_at||'').slice(0,16).replace('T',' ')+(row.duplicate_count>1?` · 含 ${row.duplicate_count} 条记录`:'');
        text.append(title,meta);label.append(box,text);items.append(label);
      }
      if(!rows.length){const empty=document.createElement('p');empty.textContent='暂无记录';items.append(empty);}
      controls.setRows(rows);
    }};
  };
})();
