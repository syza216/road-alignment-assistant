(() => {
  'use strict';
  window.ListActions = function ({key, undoButton, removeUrl, batchUrl, restoreUrl, refresh, notify, run}) {
    let batch=null;
    try { batch=localStorage.getItem(key); } catch {}
    function remember(value) {
      batch=value;undoButton.hidden=!batch;
      try { if(batch)localStorage.setItem(key,batch);else localStorage.removeItem(key); } catch {}
    }
    async function post(url, data={}) {
      const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      const body=await r.json();if(!r.ok)throw Error(typeof body.detail==='string'?body.detail:'删除未完成，请刷新后重试。');return body;
    }
    remember(batch);
    undoButton.addEventListener('click',()=>run(async()=>{
      if(!batch)return;
      undoButton.disabled=true;
      try {await post(restoreUrl(batch));remember(null);await refresh('restore');notify('已撤销删除，记录已回到列表。');}
      finally {undoButton.disabled=false;}
    }));
    async function remove(rows, many) {
      rows=[...new Map(rows.filter(Boolean).map(row=>[row.group_token,row])).values()];
      if(!rows.length)return;
      const copies=rows.reduce((n,row)=>n+row.duplicate_count-1,0);
      const title=many?`批量删除选中的 ${rows.length} 项？\n${rows.slice(0,5).map(r=>'• '+r.title).join('\n')}${rows.length>5?'\n……':''}`:`删除“${rows[0].title}”？`;
      if(!confirm(`${title}\n将从列表移除所选项${copies?'及其 '+copies+' 份重复记录':''}。\n原始数据、关联图纸和历史报告链接保留，点击“撤销删除”可整批恢复。`)){notify('已取消删除。');return;}
      const result=await post(many?batchUrl:removeUrl(rows[0].id),many?
        {items:rows.map(row=>({id:row.id,expected_group:row.group_token}))}:{expected_group:rows[0].group_token});
      remember(result.batch_id);await refresh('remove',rows);notify(`已删除 ${rows.length} 项；点击“撤销删除”可整批恢复。`);
    }
    return {remove:row=>remove([row],false),removeMany:rows=>remove(rows,true)};
  };
})();
