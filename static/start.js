(()=>{
  const $=id=>document.getElementById(id);let project=null,uploaded=null,working=false,nextUrl=null;
  const message=t=>$('fresh-message').textContent=t;
  async function api(path,data,options){const response=await fetch(path,options||{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const value=await response.json();if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:'文件处理失败，请检查格式后重试。');return value;}
  $('fresh-file').onchange=()=>{const f=$('fresh-file').files[0];if(nextUrl){project=null;nextUrl=null;$('fresh-recovery').hidden=true;}uploaded=null;$('selected-file').textContent=f?f.name+' · '+(f.size/1024).toFixed(1)+' KB':'尚未选择文件';if(f&&!$('fresh-name').value)$('fresh-name').value=f.name.replace(/\.[^.]+$/,'').slice(0,120);};
  $('fresh-form').onsubmit=async event=>{event.preventDefault();if(working)return;if(nextUrl){location.assign(nextUrl);return;}const file=$('fresh-file').files[0];if(!file)return;working=true;for(const id of ['fresh-submit','fresh-file','fresh-name'])$(id).disabled=true;
    try{
      const ext=file.name.split('.').pop().toLowerCase(),cad=['dwg','dxf'].includes(ext);if(!cad&&!['json','csv'].includes(ext))throw Error('请选择 DWG、DXF、JSON 或 CSV 文件。');if(!file.size||file.size>(cad?32*1024*1024:256*1024))throw Error('文件为空或超过允许大小。');
      // Upload validation precedes project creation where possible. A failed retry reuses this project's ID.
      let content,preview;
      if(!cad){try{content=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}catch{throw Error('参数文件需使用 UTF-8 编码。');}if(ext==='json')JSON.parse(content);else{preview=await api('/api/projects/csv/preview',null,{method:'POST',headers:{'Content-Type':'text/csv'},body:content});if(preview.ambiguous_fields.length||preview.required_fields.some(f=>!preview.suggested_mapping[f]))throw Error('CSV 列无法自动对应。请使用安装说明中的参数表格式，至少包含 measurement_id、metric、value、unit 列；也可以导入 CAD 图纸。');}}
      if(!project){message('正在创建本次项目…');project=await api('/api/projects',{title:$('fresh-name').value.trim()||file.name.replace(/\.[^.]+$/,'').slice(0,120)});$('fresh-recovery').href='/projects?project='+project.id;$('fresh-recovery').hidden=false;}
      if(cad){message('正在上传图纸到本机，接下来自动识别图纸类型…');if(!uploaded)uploaded=await api('/api/cad/drawings?filename='+encodeURIComponent(file.name),null,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});nextUrl='/cad?drawing='+uploaded.id+'&target_project='+project.id+'&flow=1';location.assign(nextUrl);}
      else{message('正在保存参数文件…');const mapping=preview?.suggested_mapping||{},modeField=mapping.mode;const csvMode=modeField&&preview.preview[0]?.values[modeField]==='ACTUAL'?'ACTUAL':'SIMULATION';await api('/api/projects/'+project.id+'/import',{format:ext,filename:file.name,content,expected_revision:project.head_revision,mapping,csv_mode:csvMode});nextUrl='/projects?project='+project.id+'&flow=1';location.assign(nextUrl);}
    }catch(error){message(error.message+(project?' 可修正后重试，本次已创建的项目会复用。':' 请修正后重试。'));}finally{working=false;for(const id of ['fresh-submit','fresh-file','fresh-name'])$(id).disabled=false;}
  };
})();
