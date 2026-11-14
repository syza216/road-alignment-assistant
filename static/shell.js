/* Shared navigation for the local product. */
(() => {
 const nav=document.querySelector('.tool-nav');if(!nav)return;
 const main=[['start','导入文件'],['projects','项目'],['cad','图纸'],['knowledge','规范查询'],['reports','报告']];
 const more=[['documents','规范资料'],['rules','检查规则'],['experiments','检索优化'],['tasks','后台任务'],['guide','使用说明']];
 const current=location.pathname.slice(1);
 const links=items=>items.map(([path,label])=>`<a href="/${path}"${current===path?' aria-current="page"':''}>${label}</a>`).join('');
 nav.innerHTML=links(main)+`<details class="nav-more"><summary${more.some(x=>x[0]===current)?' class="selected"':''}>工具与资料</summary><div>${links(more)}</div></details>`;
 if(new URLSearchParams(location.search).get('flow')==='1')document.body.classList.add('fresh-flow');
 document.addEventListener('click',e=>{if(!e.target.closest('.nav-more'))nav.querySelector('details').open=false;});
 document.addEventListener('keydown',e=>{if(e.key==='Escape')nav.querySelector('details').open=false;});
})();
