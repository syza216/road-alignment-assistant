(() => {
  'use strict';
  window.ListActions = function ({key, undoButton, removeUrl, restoreUrl, refresh, notify, run}) {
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
    return {remove: async row=>{
      if(!row)return;
      if(!confirm(`删除“${row.title}”？\n将从列表移除这一项${row.duplicate_count>1?`及其 ${row.duplicate_count-1} 份重复副本`:""}。\n原始数据、关联图纸和历史报告链接保留，可用“撤销删除”恢复。`))return;
      const result=await post(removeUrl(row.id),{expected_group:row.group_token});
      remember(result.batch_id);await refresh('remove');notify('已从列表删除；需要恢复时点击“撤销删除”。');
    }};
  };
})();
