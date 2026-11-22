/* Keep the working tab alive while reading references, reports or another workspace. */
(() => {
 const names={'/guide':'课程说明','/start':'文件导入','/projects':'设计检查','/cad':'图纸读取',
   '/documents':'规范依据','/knowledge':'规范检索','/rules':'规则说明','/reports':'报告列表',
   '/experiments':'改进实验','/archive':'历史归档'};
 function pageName(url){
   if(!url||url.origin!==location.origin)return '';
   if(url.pathname.startsWith('/api/')&&url.pathname.includes('/reports/'))return '检查报告';
   if(url.pathname==='/documents'&&url.searchParams.get('tab')==='search')return '规范检索';
   return names[url.pathname]||'';
 }
 const here=new URL(location.href);
 const ref=document.referrer?new URL(document.referrer):null;
 const previous=window.navigation?.entries().slice(0,window.navigation.currentEntry.index).reverse().find(entry=>!entry.sameDocument);
 const previousUrl=previous?.url?new URL(previous.url):null;
 const firstEntry=window.navigation?window.navigation.currentEntry.index===0:history.length===1;
 let origin=null;
 try{
   const key='cad-reference-origin';
   if(firstEntry&&pageName(ref)&&performance.getEntriesByType('navigation')[0]?.type==='navigate')sessionStorage.setItem(key,ref.href);
   else if(!ref&&performance.getEntriesByType('navigation')[0]?.type==='navigate')sessionStorage.removeItem(key);
   const saved=sessionStorage.getItem(key);if(saved)origin=new URL(saved);
 }catch{}
 if(!origin&&firstEntry&&pageName(ref))origin=ref;
 const source=pageName(previousUrl)?previousUrl:pageName(origin)?origin:pageName(ref)?ref:null;
 const toolbar=document.querySelector('.toolbar a');
 const projectOf=url=>url?.searchParams.get('project')||url?.searchParams.get('target_project');
 const contextProject=[projectOf(here),projectOf(toolbar?new URL(toolbar.href):null),projectOf(source)].find(id=>/^[a-f0-9]{32}$/.test(id||''));
 function projectUrl(){
   let id=contextProject;
   try{id=id||localStorage.getItem('cad-last-project');}catch{}
   return /^[a-f0-9]{32}$/.test(id||'')?'/projects?project='+id:'/projects';
 }
 const host=document.querySelector('.tool-header')||document.querySelector('main')||document.body;
 if(source||toolbar||!['/guide','/start','/projects'].includes(here.pathname)){
   const back=toolbar||document.createElement('a');
   let fallback=toolbar?.getAttribute('href')||'/projects';
   if(!toolbar){
     fallback=projectUrl();
     if(here.pathname==='/experiments'||here.pathname==='/archive')fallback='/guide';
   }
   back.id='page-return';back.target=source?'_self':'_blank';back.relList.add('noopener');back.href=source?.href||fallback;
   back.textContent=source?'← 返回'+pageName(source):'← '+(toolbar?'返回':'打开')+(pageName(new URL(fallback,location.href))||'工作台');
   if(!toolbar){back.className='page-return';host.prepend(back);}
   if(source)back.addEventListener('click',event=>{
     if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
     event.preventDefault();
     if(previous&&source===previousUrl){
       window.navigation.traverseTo(previous.key);
     }else if(origin){
       window.close();
       setTimeout(()=>{if(!window.closed)location.assign(source.href);},180);
     }else if(previous||history.length>1)history.back();
     else location.assign(source.href);
   });
 }
 function openTab(url){
   const link=document.createElement('a');link.href=url;link.target='_blank';link.rel='noopener';link.click();
 }
 function prepare(link){
   if(!link||!link.hasAttribute('href')||link.id==='page-return'||link.hasAttribute('download'))return;
   const url=new URL(link.href,location.href),current=new URL(location.href);
   if(url.origin!==current.origin||url.pathname===current.pathname&&url.search===current.search)return;
   if(link.matches('.index-link')||url.pathname.endsWith('/export')||url.searchParams.get('download')==='true')return;
   if(contextProject&&['/guide','/rules','/documents','/knowledge'].includes(url.pathname)&&!url.searchParams.has('project')){
     url.searchParams.set('project',contextProject);link.href=url.pathname+url.search+url.hash;
   }
   if(contextProject&&url.pathname==='/projects'&&!url.search)link.href=projectUrl()+url.hash;
   if(current.pathname!=='/guide'||['/documents','/rules','/knowledge'].includes(url.pathname)){
     link.target='_blank';link.relList.add('noopener');
     if(!link.title)link.title='在新标签页打开';
   }
 }
 document.querySelectorAll('a[href]').forEach(prepare);
 // Links in report rows, the CAD workspace and the navigation bar are built after load.
 for(const type of ['focusin','pointerover','click','contextmenu']){
   document.addEventListener(type,event=>{const a=event.target.closest?.('a');if(a)prepare(a);},true);
 }
 document.addEventListener('click',event=>{
   const a=event.target.closest?.('a');if(a&&a.id!=='page-return'&&a.href===location.href&&!location.hash)event.preventDefault();
 });
 function record(url,push){
   const next=new URL(url,location.href);
   if(contextProject&&next.pathname===location.pathname&&!next.searchParams.has('project'))next.searchParams.set('project',contextProject);
   if(next.href!==location.href)history[push?'pushState':'replaceState'](null,'',next);
 }
 window.ToolNav={openTab,record,source,projectUrl};
})();

/* Course navigation and the tabs within each workspace. */
(() => {
 const nav=document.querySelector('.tool-nav');if(!nav)return;
 const main=[['guide','课程说明'],['start','开始演示'],['projects','设计检查'],['documents','规范依据'],['rules','规则说明'],['experiments','改进实验']];
 const current=location.pathname.slice(1),query=new URLSearchParams(location.search);
 const section={cad:'start',reports:'projects',knowledge:'documents'}[current]||current;
 const links=items=>items.map(([path,label])=>`<a href="/${path}"${section===path?' aria-current="page"':''}>${label}</a>`).join('');
 nav.innerHTML=links(main);
 const source=window.ToolNav.source;
 for(const link of nav.querySelectorAll('a')){
   const dest=new URL(link.href);
   if(dest.pathname===source?.pathname&&dest.pathname!==location.pathname){
     link.href=source.href;
     link.addEventListener('click',event=>{
       if(event.ctrlKey||event.shiftKey||event.metaKey||event.altKey)return;
       event.preventDefault();document.getElementById('page-return').click();
     });
   }else if(dest.pathname===location.pathname){
     link.addEventListener('click',event=>{if(!event.ctrlKey&&!event.shiftKey&&!event.metaKey&&!event.altKey)event.preventDefault();});
   }else if(dest.pathname==='/projects'){
     link.href=window.ToolNav.projectUrl();
   }
 }
 document.querySelectorAll('.tool-local').forEach(node=>node.textContent='课程演示');
 if(query.get('flow')==='1')document.body.classList.add('fresh-flow');
 const version=document.querySelector('meta[name="app-version"]')?.content;
 if(version){const badge=document.createElement('span');badge.className='app-version';badge.textContent='v'+version;badge.title='当前运行版本';nav.after(badge);}
 let items=[],active='',key='',label='';
 if(current==='documents'){
  items=[['register','原文对照'],['chunks','知识切片'],['search','规范检索']];key='tab';active=query.get('tab')||'register';label='规范依据视图';
  document.body.classList.add('standards-'+active);
  const title=document.querySelector('.tool-intro h1');if(title)title.textContent=active==='search'?'规范检索':active==='chunks'?'知识切片':'规范依据';
  const corpus=document.getElementById('corpus-panel');if(corpus)corpus.open=active==='chunks';
 }else if(current==='cad'){
  items=[['geometry','平面路线'],['annotations','纵断面 / 横断面']];key='mode';active=query.get('mode')==='annotations'?'annotations':'geometry';label='读取方式';
 }
 let tabs;
 function destination(value){
  const q=new URLSearchParams(location.search);q.set(key,value);
  if(current==='documents'){
   const selected=document.getElementById('document-list')?.value||document.getElementById('library')?.value;
   if(selected)q.set('document',selected);
  }
  if(current==='cad'){
   if(value==='geometry')q.set('geometric','1');else q.delete('geometric');
  }
  return '/'+current+'?'+q;
 }
 function refresh(){
  if(!tabs)return;
  for(const link of tabs.querySelectorAll('a')){
   link.href=destination(link.dataset.value);
   const disabled=current==='cad'&&link.dataset.value==='annotations'&&!new URLSearchParams(location.search).get('drawing');
   if(disabled){link.setAttribute('aria-disabled','true');link.title='先从下方列表选择图纸';}
   else{link.removeAttribute('aria-disabled');link.removeAttribute('title');}
  }
 }
 if(items.length){
  tabs=document.createElement('nav');tabs.className='workspace-tabs';tabs.setAttribute('aria-label',label);
  if(current!=='documents'){const caption=document.createElement('span');caption.textContent=label;tabs.append(caption);}
  for(const [value,text] of items){const link=document.createElement('a');link.dataset.value=value;link.textContent=text;if(value===active)link.setAttribute('aria-current','page');tabs.append(link);}
  document.querySelector('.tool-intro')?.after(tabs);
  tabs.addEventListener('click',e=>{const link=e.target.closest('a');if(!link)return;refresh();if(link.getAttribute('aria-disabled')==='true')e.preventDefault();});refresh();
 }
 window.ToolShell={refresh};
})();
