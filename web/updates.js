const RELEASES='https://github.com/SiriYu-2001/genshin-artifact-enhancer/releases';
const labels={
  available:'有新正式版，建议查看更新说明后升级。',
  current:'当前已是最新正式版。',
  ahead:'本地版本高于最新正式版，无需降级。',
  unknown:'已查到正式版。当前为开发构建，无法自动比较版本号。',
  unchecked:'点击「立即检查」查询 GitHub 官方发布页。'
};

export function installUpdateCheck({api,initial}){
  const node=id=>document.getElementById(id);
  const panel=node('version-panel'),toggle=node('version-toggle'),auto=node('version-auto');
  const check=node('check-updates'),banner=node('version-banner'),status=node('version-status');
  const release=node('version-link');
  let current=initial,active=false,opener=toggle;
  function display(state,notify=false){
    current=state;
    const available=state.status==='available';
    auto.checked=Boolean(state.enabled);
    node('version-local').textContent=state.current;
    node('version-remote').textContent=state.latest||'尚未查到';
    node('version-time').textContent=state.checked?'上次成功检查 · '+new Date(state.checked*1000).toLocaleString('zh-CN'):'';
    const previousFailure=state.last_attempt>state.checked;
    status.classList.toggle('warning',Boolean(state.error||previousFailure));
    status.textContent=state.checking?'其他窗口正在检查，请稍后重试。':
      state.error||(previousFailure?'上次检查未成功，显示的是本机缓存。':labels[state.status]||labels.unchecked);
    release.href=state.latest?RELEASES+'/tag/'+encodeURIComponent(state.latest):RELEASES+'/latest';
    toggle.classList.toggle('has-update',available);
    toggle.title=available?'发现新正式版 '+state.latest:'版本与更新';
    toggle.setAttribute('aria-label',toggle.title);
    banner.hidden=true;
    if(available && notify && panel.hidden && !previousFailure && !state.error){
      node('version-view').textContent='发现新正式版 '+state.latest+' · 查看更新';
      banner.hidden=false;
    }
  }
  function show(from){
    opener=from;
    panel.hidden=false;banner.hidden=true;
    toggle.setAttribute('aria-expanded','true');
    check.focus({preventScroll:true});
  }
  function close(restore){
    panel.hidden=true;
    toggle.setAttribute('aria-expanded','false');
    if(restore)opener.focus({preventScroll:true});
  }
  async function request(action){
    if(active)return;
    active=true;
    check.disabled=auto.disabled=true;
    status.classList.remove('warning');
    status.textContent=action==='settings'?'正在保存设置…':'正在查询 GitHub 正式版…';
    try{
      const result=await api('/api/updates',action==='settings'?{action,enabled:auto.checked}:{action});
      display(result,action!=='settings');
    }catch(err){
      auto.checked=Boolean(current.enabled);
      status.classList.add('warning');
      status.textContent=err.message||'检查未完成，请稍后重试。';
    }finally{
      active=false;check.disabled=auto.disabled=false;
    }
  }
  toggle.onclick=()=>panel.hidden?show(toggle):close(true);
  node('version-close').onclick=()=>close(true);
  node('version-dismiss').onclick=()=>{banner.hidden=true;};
  node('version-view').onclick=()=>show(toggle);
  check.onclick=()=>request('check');
  node('version-footer-check').onclick=ev=>{show(ev.currentTarget);request('check');};
  auto.onchange=()=>request('settings');
  document.addEventListener('pointerdown',ev=>{
    if(!panel.hidden&&!panel.contains(ev.target)&&!toggle.contains(ev.target))close(false);
  });
  document.addEventListener('keydown',ev=>{
    if(ev.key==='Escape'&&!panel.hidden)close(true);
  });
  display(initial);
  // Never await this in boot. An unreachable GitHub must not block the workspace.
  if(initial.enabled)void request('startup');
}
