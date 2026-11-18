/* Course presentation navigation, with context-preserving reading tabs. */
(() => {
 const nav=document.querySelector('.tool-nav');if(!nav)return;
 const main=[['guide','课程说明'],['start','开始演示'],['projects','设计检查'],['documents','规范依据'],['rules','规则说明'],['experiments','改进实验']];
 const current=location.pathname.slice(1),query=new URLSearchParams(location.search);
 const section={cad:'start',reports:'projects',knowledge:'documents'}[current]||current;
 const links=items=>items.map(([path,label])=>`<a href="/${path}"${section===path?' aria-current="page"':''}>${label}</a>`).join('');
 nav.innerHTML=links(main);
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
