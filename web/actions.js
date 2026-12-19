// Bind the controls to the displayed job. The worker revalidates inventory and policy.
const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));

function bounds(pair, percent=false) {
  if (!pair) return '—';
  const digits = percent ? 2 : 4;
  const [a,b] = pair.map(x => (x * (percent ? 100 : 1)).toFixed(digits));
  return (a === b ? a : a+'–'+b) + (percent ? '%' : ' 分');
}

function quantity(n) {
  return Number(n.toFixed(2));
}

export function showCandidates(root, result, jobId, ui) {
  const {slot, stat, sets, submit, back} = ui;
  const candidates = result.groups.flatMap(g => g.items);
  const unique = new Set(candidates.map(a => a.index));
  const removed = new Set(result.removed);
  const isResume = result.mode === 'resume';
  function row(a, group) {
    const stats = a.stats.map(s => esc(stat[s.key] || s.key)+' +'+esc(s.value)+
      (s.key.endsWith('_') ? '%' : '')+(s.pending ? '（待激活）' : '')).join(' · ');
    const reason = a.bootstrap ? '起步套装需要此件' : a.inspect ? '先在游戏核实来源，再按阈值判断' :
      '提升概率下限达到 '+quantity(group.threshold*100)+'%';
    return `<li class="candidate-row" data-item="${a.index}">
      <div class="candidate-info"><strong>${esc(a.name)} · ${esc(slot[a.slot])}</strong>
        <span class="small muted"> #${a.index} ${a.locked?'已锁定':''}</span>
        <p>${esc(sets[a.set_key] || a.set_key)} · ${esc(stat[a.main] || a.main)}${a.owner?' · '+esc(a.owner)+' 已装备':''}</p>
        <p class="small muted">${stats}</p></div>
      <div class="candidate-progress"><span class="small muted">下一检查点</span><strong>+${a.level} → +${a.checkpoint}</strong></div>
      <div class="candidate-progress"><span class="small muted">整套提升概率</span><strong>${bounds(a.probability,true)}</strong></div>
      <div class="candidate-progress"><span class="small muted">期望提升</span><strong>${bounds(a.gain)}</strong></div>
      <button class="btn" type="button" data-toggle-item="${a.index}" aria-pressed="false">移出本轮</button>
      <div class="candidate-reason small">${reason}</div></li>`;
  }
  const blocks = result.groups.map(g => {
    const detail = g.status==='bootstrap'
      ? '尚无满级基准。起步套装达标率估计 '+(100*g.feasibility).toFixed(1)+'%，预计整套 '+g.score.toFixed(3)+' 分。优先凑齐一套，普通阈值暂不适用。'
      : g.status==='missing_mature_build' ? '缺少满足条件的组合，暂不强化。'
      : '提升阈值 '+quantity(100*g.threshold)+'% · 暂缓 '+g.deferred+' 件';
    return `<details class="panel candidate-group" ${g.items.length?'open':''}>
      <summary>${esc(g.character)} · ${esc(g.name)} <span class="count">${g.items.length ? g.items.length+' 件' : g.status==='missing_mature_build'?'暂时无法成套':g.deferred?'暂缓 '+g.deferred+' 件':'无达标候选'}</span></summary>
      <p class="small muted">${detail}</p><ul>${g.items.map(a=>row(a,g)).join('')}</ul></details>`;
  }).join('');
  root.className='candidate-review';
  root.innerHTML=`<section class="panel candidate-summary">
    <div class="panel-heading"><div><h2>${isResume?'继续前核对':'本轮强化预览'}</h2>
    <p class="small muted">${esc(result.source)} ${esc(result.date)} · 预览不消耗材料</p></div>
    <span class="tag">${result.auto_equip?'完成后自动穿戴 '+esc(result.scene):'仅强化，不自动穿戴'}</span></div>
    <p>提升概率看这件升到 +20 后能否提高整套得分。期望提升把未提高的结果按零分计算，区间来自词条取整。</p>
    <p class="small muted">确认后将消耗材料，每个阶段重新评估。普通候选低于阈值就停，新增候选需再次确认。永不使用五星素材。</p>
    ${result.prior_count?'<p>此前已移出 '+result.prior_count+' 件，本次继续排除。</p>':''}
    ${unique.size?'':'<p class="notice">没有可执行的候选。可调整角色配置，或返回「只计算配装」直接穿戴。</p>'}
    </section>
    <div class="panel review-actions"><div><strong data-review-count aria-live="polite"></strong>
    <p class="small muted" data-review-note></p></div>
    <div class="button-row"><button type="button" class="btn" data-review-back>返回配置</button>
    <button type="button" class="btn" data-review-reset>全部恢复</button>
    <button type="button" class="btn primary" data-review-confirm></button></div></div>
    ${blocks}`;
  const find = selector => root.querySelector(selector);
  const confirm = find('[data-review-confirm]');
  const initial = new Set(result.removed);
  const dirty = () => [...initial].some(i=>!removed.has(i)) ||
    candidates.some(a=>a.bootstrap && removed.has(a.index));
  function update() {
    const count = [...unique].filter(i=>!removed.has(i)).length;
    find('[data-review-count]').textContent = '已选 '+count+' 件 · 移出 '+removed.size+' 件';
    find('[data-review-note]').textContent = dirty() ? '起步套装或移出记录变更，请先重算。' : '同一件跨角色同步移出，不删除库存。';
    find('[data-review-reset]').hidden = !removed.size;
    confirm.disabled = !dirty() && !count;
    confirm.textContent = dirty() ? '重算候选' : !count ? '未选择候选' : isResume ? '确认并继续强化' : '确认并执行强化';
    for (const btn of root.querySelectorAll('[data-toggle-item]')) {
      const off = removed.has(Number(btn.dataset.toggleItem));
      btn.closest('li').classList.toggle('omitted',off);
      btn.textContent=off?'恢复':'移出本轮';
      btn.setAttribute('aria-pressed',String(off));
    }
  }
  for (const btn of root.querySelectorAll('[data-toggle-item]')) btn.onclick=()=>{
    const id = Number(btn.dataset.toggleItem);
    if (removed.has(id)) removed.delete(id); else removed.add(id);
    update();
  };
  find('[data-review-reset]').onclick=()=>{removed.clear();update();};
  find('[data-review-back]').onclick=back;
  confirm.onclick=async()=>{
    if(confirm.disabled)return;
    confirm.disabled=true;
    const context=isResume ? {} : {config_id:result.config_id,snapshot_id:result.snapshot_id};
    try {
      await submit(dirty()
        ? {kind:'enhance-preview',mode:result.mode,...context,removed:[...removed],previous:jobId}
        : {kind:result.mode,...context,preview_id:jobId,confirm_enhancement:result.mode,omit:[...removed].filter(i=>unique.has(i)),fresh:false});
    } finally {if(root.contains(confirm))update();}
  };
  update();
}

export function wearControls(root, wear, jobId, submit) {
  const panel=document.createElement('section');
  panel.className='panel wear-panel';
  const scenes=wear.scenes;
  const choices=wear.rows.map((r,i)=>`<option value="d${i}">${esc(r.character)} · ${esc(r.name)}</option>`).join('');
  const teams=scenes.map((g,i)=>`<option value="s${i}" ${g.ids.length?'':'disabled'}>${esc(g.label)} · 按优先级穿戴 ${g.ids.length} 人</option>`).join('');
  panel.innerHTML=`<div class="panel-heading"><h2>穿戴本次结果</h2><span class="tag">只换装，不强化</span></div>
    <div class="wear-row"><label>选择角色或场景<select data-wear-selection>${teams}${choices}</select></label>
    <button type="button" class="btn primary" data-wear-action>确认穿戴</button></div>
    <p data-wear-names aria-live="polite"></p>
    <p class="small muted">${wear.borrow?'允许借用其他角色的装备。':'不借用其他角色的装备。'}按优先级时，同一角色只穿第一套可行方案，跳过与前面冲突的方案。不会改写已保存的配装。</p>`;
  const select=panel.querySelector('select');
  const button=panel.querySelector('button');
  function request(){
    const i=Number(select.value.slice(1));
    const selection=select.value.startsWith('s')?{scene:i,ids:scenes[i].ids}:{single:wear.rows[i].id,ids:[wear.rows[i].id]};
    return {kind:'equip',result_job:jobId,...selection};
  }
  select.onchange=()=>{
    const ids=request().ids;
    panel.querySelector('[data-wear-names]').textContent='将穿戴 '+wear.rows.filter(r=>ids.includes(r.id)).map(r=>r.character+'（'+r.name+'）').join('、');
    button.disabled=!ids.length;
  };
  select.onchange();
  button.onclick=async()=>{
    if(button.disabled)return;
    button.disabled=true;
    try{await submit(request());}finally{button.disabled=false;}
  };
  root.prepend(panel);
}
