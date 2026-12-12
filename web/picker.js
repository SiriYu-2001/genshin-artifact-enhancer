// One floating list for editable fields and existing single-choice selects.
// The original controls remain the source of truth for validation and saving.
export function installPickers({characters,sets,pool,toggle}) {
  const byId=id=>document.getElementById(id);
  const character=byId('character'), setsInput=byId('set-search');
  const panel=document.createElement('div');
  panel.className='choice-panel';
  panel.hidden=true;
  panel.innerHTML='<input class="choice-filter" role="combobox" aria-label="搜索选项" aria-autocomplete="list" aria-expanded="true" aria-controls="choice-options" autocomplete="off" placeholder="输入名称筛选…"><div id="choice-options" role="listbox" aria-label="可选项"></div><p class="small muted" role="status" hidden></p>';
  document.body.append(panel);
  const search=panel.querySelector('input'),list=byId('choice-options'),empty=panel.querySelector('p');
  let source=null,rows=[],cursor=-1,applying=false;
  const multi=()=>source===setsInput;
  const editor=()=>source?.tagName==='SELECT'?search:source;
  const norm=s=>s.normalize('NFKC').toLowerCase().replace(/\s/g,'');
  const arrow=el=>el?.closest('.choice-field')?.querySelector('[data-picker]');
  function close(restore=false) {
    if(!source)return;
    const old=source;
    editor().removeAttribute('aria-activedescendant');
    source.setAttribute('aria-expanded','false');
    arrow(source)?.setAttribute('aria-expanded','false');
    source=null;
    panel.hidden=true;
    if(old===setsInput)old.value='';
    rows=[];
    cursor=-1;
    if(restore)old.focus({preventScroll:true});
  }
  function place() {
    if(!source)return;
    const box=source.getBoundingClientRect(),pad=10,gap=5;
    const w=Math.min(window.innerWidth-2*pad,Math.max(box.width,source===character?252:306));
    const below=window.innerHeight-box.bottom-pad-gap;
    const above=box.top-(document.querySelector('.masthead')?.offsetHeight||0)-gap;
    const up=below<240 && above>below;
    const space=Math.max(110,up?above:below);
    panel.style.width=w+'px';
    panel.style.left=Math.max(pad,Math.min(box.left,window.innerWidth-w-pad))+'px';
    panel.style.maxHeight=Math.min(space,402)+'px';
    panel.style.top=up?'auto':box.bottom+gap+'px';
    panel.style.bottom=up?window.innerHeight-box.top+gap+'px':'auto';
  }
  function highlight(i,scroll=true) {
    if(cursor>=0)list.children[cursor]?.classList.remove('pointed');
    cursor=i;
    const item=list.children[i];
    if(!item){editor().removeAttribute('aria-activedescendant');return;}
    item.classList.add('pointed');
    editor().setAttribute('aria-activedescendant',item.id);
    if(scroll) {
      if(item.offsetTop<list.scrollTop)list.scrollTop=item.offsetTop;
      if(item.offsetTop+item.offsetHeight>list.scrollTop+list.clientHeight)
        list.scrollTop=item.offsetTop+item.offsetHeight-list.clientHeight;
    }
  }
  function choices() {
    if(source===character)return characters().map(label=>({label,value:label,selected:label===source.value}));
    if(multi())return Object.entries(sets()).map(([value,label])=>({value,label,selected:pool().includes(value)}));
    return Array.from(source.options).filter(o=>!o.hidden&&!o.disabled&&!o.parentElement.disabled)
      .map(o=>({label:o.label,value:o.value,option:o,selected:o.selected,
        group:o.parentElement.tagName==='OPTGROUP'?o.parentElement.label:''}));
  }
  function render(query='',keep=false) {
    const q=norm(query),previous=list.scrollTop;
    list.dataset.filtered=q?'yes':'';
    rows=choices().filter(r=>!q||norm(r.label).includes(q)||(multi()&&norm(r.value).includes(q)));
    list.setAttribute('aria-multiselectable',String(multi()));
    const options=document.createDocumentFragment();
    rows.forEach((row,i)=>{
      const item=document.createElement('div');
      item.id='choice-option-'+i;
      item.dataset.index=String(i);
      item.setAttribute('role','option');
      item.setAttribute('aria-selected',String(row.selected));
      const label=document.createElement('span');
      label.textContent=row.label;
      item.append(label);
      if(row.group){const note=document.createElement('small');note.textContent=row.group;item.append(note);}
      options.append(item);
    });
    list.replaceChildren(options);
    empty.hidden=rows.length>0;
    empty.textContent=source===character?'没有匹配角色，可以保留输入的名称。':'没有匹配的选项';
    list.scrollTop=keep?previous:0;
    place();
    let target=rows.findIndex(r=>r.selected);
    if(q||multi())target=0;
    if(keep)target=Math.min(cursor,rows.length-1);
    highlight(rows.length?Math.max(0,target):-1,!keep);
  }
  function open(el,query='') {
    if(el.disabled||el.hidden)return;
    if(source!==el)close();
    source=el;
    panel.hidden=false;
    search.hidden=el.tagName!=='SELECT';
    search.value=query;
    el.setAttribute('aria-expanded','true');
    el.setAttribute('aria-controls',list.id);
    arrow(el)?.setAttribute('aria-expanded','true');
    editor().focus({preventScroll:true});
    if(el===setsInput&&!query)el.value='';
    render(query);
  }
  function choose(index) {
    const row=rows[index],el=source;
    if(!row||!el)return;
    if(multi()){
      toggle(row.value);
      el.value='';
      render('',true);
      return;
    }
    if(row.option && (row.option.closest('select')!==el||row.option.disabled||el.disabled)){close();return;}
    close(true);
    if(el===character) {
      if(el.value===row.value)return;
      el.value=row.value;
      applying=true;
      try{el.dispatchEvent(new window.Event('input',{bubbles:true}));}
      finally{applying=false;}
    } else {
      if(row.option.selected)return;
      el.selectedIndex=row.option.index;
      el.dispatchEvent(new window.Event('input',{bubbles:true}));
    }
    el.dispatchEvent(new window.Event('change',{bubbles:true}));
  }
  list.addEventListener('mousedown',e=>e.preventDefault());
  list.addEventListener('click',e=>{
    const opt=e.target.closest('[role=option]');
    if(opt)choose(Number(opt.dataset.index));
  });
  search.addEventListener('input',()=>render(search.value));
  for(const input of [character,setsInput]) {
    input.setAttribute('role','combobox');
    input.setAttribute('aria-expanded','false');
    input.setAttribute('aria-autocomplete','list');
    input.addEventListener('input',()=>{if(!applying)open(input,input.value);});
    input.addEventListener('click',()=>{if(source!==input)open(input);});
    const button=arrow(input);
    button.addEventListener('mousedown',e=>e.preventDefault());
    button.addEventListener('click',()=>{
      if(source===input && !list.dataset.filtered){close(true);return;}
      open(input);
      if(input===character)input.select();
    });
  }
  function isSelect(el){return el?.tagName==='SELECT'&&!el.matches(':disabled')&&!el.multiple&&el.size<=1;}
  function outside(e){
    if(!panel.contains(e.target)&&e.target!==source&&!e.target.closest('[data-picker]'))close();
  }
  document.addEventListener('pointerdown',outside,true);
  document.addEventListener('focusin',outside,true);
  document.addEventListener('click',outside,true);
  // Cancel the system menu before it opens, including for dynamically added lists.
  document.addEventListener('mousedown',e=>{
    if(e.button===0 && isSelect(e.target)){e.preventDefault();open(e.target);}
  },true);
  document.addEventListener('touchstart',e=>{
    if(e.touches.length===1 && isSelect(e.target)){e.preventDefault();open(e.target);}
  },{capture:true,passive:false});
  document.addEventListener('click',e=>{
    if(isSelect(e.target)){e.preventDefault();if(source!==e.target)open(e.target);}
  },true);
  document.addEventListener('keydown',e=>{
    if(e.isComposing||e.keyCode===229)return;
    const el=e.target, key=e.key;
    if(!source && isSelect(el) && !e.ctrlKey && !e.metaKey &&
         (['ArrowDown','ArrowUp','Enter',' '].includes(key)||key.length===1)){
      e.preventDefault();open(el,key.length===1&&key!==' '?key:'');return;
    }
    if(!source && (el===character||el===setsInput) && (key==='ArrowDown'||key==='ArrowUp')){
      e.preventDefault();open(el);return;
    }
    if(!source)return;
    if(key==='Tab'){close(true);return;}
    if(key==='Escape'){e.preventDefault();close(true);return;}
    if(key==='Enter'){e.preventDefault();if(cursor>=0)choose(cursor);else close(true);return;}
    if(key==='ArrowDown'||key==='ArrowUp'){
      e.preventDefault();
      if(rows.length)highlight((cursor+(key==='ArrowDown'?1:-1)+rows.length)%rows.length);
    }
  });
  document.addEventListener('scroll',e=>{if(source&&!panel.contains(e.target))close();},true);
  window.addEventListener('resize',place);
  return {close};
}
