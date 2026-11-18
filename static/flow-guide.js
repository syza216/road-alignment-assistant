/* One visible next action, shared by drawing reading and project checking. */
(() => {
  const main=document.querySelector('main');if(!main)return;
  const node=(tag,id)=>{const n=document.createElement(tag);if(id)n.id=id;return n;};
  const guide=node('section','flow-guide');guide.className='flow-guide';guide.setAttribute('aria-labelledby','flow-title');
  const step=node('p','flow-step'),title=node('h2','flow-title'),detail=node('p','flow-detail');
  step.className='lesson-step';guide.append(step,title,detail);
  const progress=main.querySelector('.flow-progress')||main.querySelector('.workflow-strip');
  const intro=main.querySelector('.tool-intro');if(progress)progress.after(guide);else if(intro)intro.after(guide);else main.prepend(guide);
  const dock=node('section','flow-actions');dock.className='flow-actions';dock.setAttribute('aria-label','当前操作');
  const context=node('span','flow-context'),secondary=node('button','flow-secondary'),primary=node('button','flow-next');
  primary.type=secondary.type='button';primary.className='button primary';secondary.className='button secondary';secondary.hidden=true;
  dock.append(context,secondary,primary);document.body.append(dock);document.body.classList.add('has-flow-guide');
  let current={};primary.addEventListener('click',()=>{if(!primary.disabled)current.action?.();});secondary.addEventListener('click',()=>current.secondary?.action());
  function focus(id){const target=document.getElementById(id);if(!target)return;for(let p=target;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;
    target.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
    const input=target.matches('input,select,button,a,summary')?target:target.querySelector('input:not([disabled]),select:not([disabled]),button:not([disabled])');
    if(input)input.focus({preventScroll:true});else{target.tabIndex=-1;target.focus({preventScroll:true});}
  }
  window.CadFlow={focus,set(value){current=value;guide.hidden=dock.hidden=!!value.hidden;if(value.hidden)return;
    step.textContent=['① 选择设计文件','② 把图纸读成参数','③ 按条件比较数值','④ 解释结果与依据'][value.step-1]||'';
    title.textContent=value.title||'';detail.textContent=value.detail||'';
    context.textContent=value.context||value.title||'';primary.textContent=value.label||'正在准备…';primary.disabled=!!value.disabled||!value.action;
    secondary.hidden=!value.secondary;secondary.textContent=value.secondary?.label||'';secondary.disabled=!!value.disabled;
    document.querySelectorAll('.workflow-strip li').forEach((item,i)=>{if(i===value.step-1)item.setAttribute('aria-current','step');else item.removeAttribute('aria-current');});
  }};
  window.CadFlow.set({step:location.pathname==='/projects'?3:2,title:'正在加载本次文件',detail:'正在读取文件与项目记录。',disabled:true});
})();
