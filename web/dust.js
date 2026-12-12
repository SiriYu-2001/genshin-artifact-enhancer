import {dustStrategy} from './dust-strategy.js';
import {choiceName,reportCaption} from './target-labels.js';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const modes={efficiency:'每尘收益优先',expected_gain:'平均提升优先',probability:'成功概率优先',target_probability:'达标概率优先',target_gain:'目标内收益优先'};
const title={2:'普通重塑',3:'高阶重塑',4:'谕告重塑'};
const range=(a,b,d=3,m=1)=>`${(a*m).toFixed(d)}–${(b*m).toFixed(d)}`;
const metricRange=(lo,hi,d,m=1)=>lo===hi?(lo*m).toFixed(d):range(lo,hi,d,m);

function pairTable(item,objective,stats){
  if(item.error)return `<p>${esc(item.error)}</p>`;
  const metric={efficiency:'expected_gain',expected_gain:'expected_gain',probability:'probability',
    target_gain:'target_gain',target_probability:'target_probability'}[objective];
  const pairs=[...item.pair_comparison].sort((a,b)=>b[metric+'_lower']-a[metric+'_lower']);
  const weights=Object.fromEntries(item.substats.map(s=>[s.key,s.weight]));
  const second=Object.values(weights).sort((a,b)=>b-a)[1];
  const topSum=Math.max(...Object.values(weights))+second;
  const hasGoal=pairs[0]?.target_probability_lower!=null;
  const rows=pairs.map(a=>{
    const [x,y]=a.selected;
    const top=Math.abs(weights[x]+weights[y]-topSum)<1e-10;
    return `<tr><td>${a.selected.map(k=>esc(stats[k]||k)).join('＋')}${item.special==='ordinary'&&top?' · 权重最高':''}</td><td>${metricRange(a.probability_lower,a.probability_upper,2,100)}%</td><td>${metricRange(a.expected_gain_lower,a.expected_gain_upper,4)}</td>${hasGoal?`<td>${metricRange(a.target_probability_lower,a.target_probability_upper,2,100)}%</td><td>${metricRange(a.target_gain_lower,a.target_gain_upper,4)}</td>`:''}</tr>`;
  }).join('');
  const bases=item.substats.map(s=>{
    const v=item.recorded_initials?.[s.key];
    return v==null?'':esc(stats[s.key]||s.key)+' '+v+(s.key.endsWith('_')?'%':'');
  }).filter(Boolean);
  return `<p>${item.special==='ordinary'?'六种锁法按当前目标的收益下界排序。区间重叠时，实际名次可能随初始档位改变。':'这件圣遗物仅计算已核对的固定锁定词条。'}</p><p>${bases.length?'逐次档位记录的初值有 '+bases.join('、')+'。':''}${item.initial_exact?'四条初值与随机强化次数均已确定。':'初值或随机强化次数仍有多种可能。'}</p><div class="table-wrap"><table><thead><tr><th>锁定词条</th><th>整套提升概率</th><th>保留较好结果的期望提升</th>${hasGoal?'<th>达标概率</th><th>目标内收益</th>':''}</tr></thead><tbody>${rows}</tbody></table></div>`;
}
function slotEmblem(slot) {
  const paths={
    flower:'M16 4Q23 -2 23 10Q35 10 27 19Q31 31 19 26Q13 36 9 25Q-2 24 6 15Q0 5 12 9Z M16 13a4 4 0 1 0 .01 0',
    plume:'M4 28L23 9 M8 24Q5 16 14 9Q20 4 29 3L26 14L20 15L24 18Q19 25 8 24Z M14 18V12 M11 21L17 20',
    sands:'M6 4H26 M6 28H26 M9 5C9 15 15 13 15 16S9 18 9 27 M23 5C23 15 17 13 17 16S23 18 23 27 M11 10H21 M12 24L16 21L20 24',
    goblet:'M8 5H24L23 13Q22 19 16 20Q10 19 9 13Z M8 8H4Q4 16 11 16 M24 8H28Q28 16 21 16 M16 20V26 M10 28L16 26L22 28Z M12 9H20',
    circlet:'M4 9L11 15L16 5L21 15L28 9L24 24H8Z M8 20H24 M16 13L18 16L16 19L14 16Z M9 27H23'
  };
  return paths[slot]?`<svg class="slot-emblem" viewBox="0 0 32 32" aria-hidden="true"><path d="${paths[slot]}"/></svg>`:'';
}

export function dustResultHTML(r,objective,STAT,SLOT){
  const rows=r.rankings?.[objective]||[];
  const eligible=r.options.four_line_only?(r.inventory||[]).filter(a=>!a.error&&a.upgrade_rolls_possible?.length===1&&a.upgrade_rolls_possible[0]===5).length:null;
  const coverage=eligible==null?`候选 ${r.candidate_count} 件`:`满级库存 ${r.candidate_count} 件 · 确认初始四词条且可评估 ${eligible} 件`;
  const cards=Object.entries(modes).map(([k,label])=>{const a=r.rankings?.[k]?.[0];if(!a)return '';
    return `<button type="button" class="panel elixir-card dust-prepare-card ${k===objective?'is-selected':''}" data-objective="${k}"><span class="hand-card-title"><span class="tag">${label}</span>${slotEmblem(a.slot)}</span><h3>${esc(a.name)} · ${SLOT[a.slot]}</h3><p>${a.selected.map(s=>esc(STAT[s]||s)).join(' ＋ ')}</p><div class="score">${k==='target_probability'?range(a.target_probability_lower,a.target_probability_upper,1,100)+'%':k==='target_gain'?range(a.target_gain_lower,a.target_gain_upper)+' 分':k==='probability'?range(a.probability_lower,a.probability_upper,1,100)+'%':k==='efficiency'?range(a.expected_gain_lower/a.cost,a.expected_gain_upper/a.cost)+' 分/尘':range(a.expected_gain_lower,a.expected_gain_upper)+' 分'}</div><p>${k==='probability'?'平均提升 '+range(a.expected_gain_lower,a.expected_gain_upper,3)+' 分':'成功率 '+range(a.probability_lower,a.probability_upper,1,100)+'%'}</p><p>${a.cost} 个尘 · 本次${title[a.next_state.guarantee]}（至少${a.next_state.guarantee}次）</p><p>${a.initial_exact?'已确定初始底子':'初值存在不确定性，按保守下界排序'}</p><span class="small">前往重塑 →</span></button>`;}).join('');
  return `<div class="panel"><h2>${esc(r.character)} · ${esc(r.set_label)}</h2><p class="small muted">${esc(reportCaption(r))}</p><div class="elixir-meta"><span>基准 ${range(...r.baseline)} 分</span><span>预算 ${r.options.budget} 个尘</span><span>${r.target_score==null?'':'目标 '+r.target_score+' 分 · '}进度 ${r.options.points}/6</span><span>本轮已完成 ${r.options.phase} 次高阶</span><span>保留优先级装备 ${r.reserved_count} 件</span></div><p>${coverage} · 待补录 ${r.deferred_count} 件 · 暴击计分上限 ${r.crit_cap}%</p>${r.message?`<p class="warning">${esc(r.message)}</p>`:''}</div><div class="elixir-cards">${cards}</div><details class="panel comparison-panel"><summary>查看候选明细 · ${modes[objective]}</summary><div class="table-wrap"><table><thead><tr><th>圣遗物与所选副词条</th><th>成本／本次保底</th><th>整套提升概率</th><th>平均提升</th><th>若为三次保底</th><th>若为四次保底</th><th>底子</th><th>达标概率 / 目标内收益</th></tr></thead><tbody>${rows.map(a=>`<tr><td>${esc(a.name)} · ${SLOT[a.slot]}<br><small>${esc(a.set_label)} · ${a.selected.map(s=>esc(STAT[s]||s)).join('＋')}</small></td><td>${a.cost}尘／${a.next_state.guarantee}次</td><td>${range(a.probability_lower,a.probability_upper,2,100)}%</td><td>${range(a.expected_gain_lower,a.expected_gain_upper,4)}</td><td>${range(a.guarantees['3'].expected_gain_lower,a.guarantees['3'].expected_gain_upper,4)}</td><td>${range(a.guarantees['4'].expected_gain_lower,a.guarantees['4'].expected_gain_upper,4)}</td><td>${a.upgrade_rolls_possible.join('或')}次随机强化<br><small>${a.initial_exact?'初值已确定':'初值未知，区间结果'}</small></td><td>${a.target_gain_lower==null?'未设置目标':range(a.target_probability_lower,a.target_probability_upper,1,100)+'%<br>'+range(a.target_gain_lower,a.target_gain_upper)+' 分'}</td></tr>`).join('')}</tbody></table></div></details><details class="panel note-panel"><summary>计算范围与结果说明</summary><p>${esc(r.scope)}</p><p>区间重叠时不能认定排名严格优于其他选择。下方可补录初始值和定制锁定词条；重塑后需更新库存和全局进度，再重算建议。失败或选择保留原结果也会消耗尘并推进进度。</p></details>${r.deferred?.length?`<details class="panel"><summary>需要核验的 ${r.deferred.length} 件</summary>${r.deferred.map(x=>`<p>${esc(x.name)}：${esc(x.reason)}</p>`).join('')}</details>`:''}`;
}

export function createDustUI(h){
  const $=h.$;let result=null,job=null;
  let shownScope=null,version=0,loading=null,completedJob=null;
  const opts=()=>h.draft().dust??=({budget:0,points:0,phase:0,objective:'efficiency',respect_priority:true,metadata:{},four_line_only:true});
  const strategy=dustStrategy(h,opts);
  const safe=fn=>async(...a)=>{try{await fn(...a);}catch(e){h.notify(e.message,true);}};
  function clearResult(message){
    result=null;
    $('dust-results').className='empty-state';$('dust-results').textContent=message;
    $('dust-export').disabled=true;$('dust-pair-compare').hidden=true;$('dust-metadata').hidden=true;
  }
  function matchesBudget(r){
    const o=opts();
    return ['budget','points','phase','respect_priority'].every(k=>r.options[k]===o[k])
      && (r.options.four_line_only??true)===(o.four_line_only??true);
  }
  function loadResult(force=false){
    const entry=h.selected(),config=h.configId(),snapshot=$('snapshot').value;
    if(entry.profile.set_requirement==='2+2'){
      shownScope=null;version++;
      clearResult('当前用途为 2+2，请切换至四件套用途查看重塑建议。');
      return;
    }
    const scope=new URLSearchParams({config_id:config||'',demand_id:entry.id,snapshot_id:snapshot,
      character:entry.profile.character,set_key:entry.profile.set_key}).toString();
    if(!force&&scope===shownScope){
      if(result&&!matchesBudget(result))clearResult('用尘条件已变化，请重新计算下一手。');
      return loading;
    }
    shownScope=scope;
    const serial=++version;
    if(!config||!snapshot){
      clearResult('选择库存并计算当前角色的重塑建议。');return;
    }
    clearResult('正在读取'+entry.profile.character+'的重塑建议…');
    loading=h.api('/api/dust/latest?'+scope).then(r=>{
      if(version!==serial)return;
      if(r&&!matchesBudget(r))clearResult('用尘条件已变化，请重新计算下一手。');
      else if(r)render(r);
      else clearResult(entry.profile.character+'在这份配置和库存下还没有重塑建议。点击「计算下一手」即可生成。');
    }).catch(err=>{
      if(version===serial){shownScope=null;clearResult('读取建议失败：'+err.message);}
    });
    return loading;
  }
  function form(){
    strategy.form();
    $('dust-four-only').checked=opts().four_line_only??true;
    const d=h.draft(),o=opts(),selected=h.selected();
    const choices=d.mode==='single'?[selected]:d.demands;
    const paired=selected.profile.set_requirement==='2+2';
    $('dust-set-note').hidden=!paired;
    $('dust-calculate').disabled=paired||Boolean(job);
    const labels=choices.map(x=>`<option value="${esc(x.id)}">${esc(choiceName(x,choices,h.catalog().sets))}</option>`).join('');
    for(const id of ['dust-target','dust-result-target']){$(id).innerHTML=labels;$(id).value=selected.id;}
    $('dust-snapshot').innerHTML=$('snapshot').innerHTML;$('dust-snapshot').value=$('snapshot').value;
    $('dust-goal').value=selected.profile.resource_target_score??'';
    const advanced=document.querySelector('[data-advanced=dust]');if(advanced&&(selected.profile.resource_target_score!=null||!o.respect_priority))advanced.open=true;
    for(const k of ['budget','points','phase','objective'])$('dust-'+k).value=o[k];$('dust-priority').checked=o.respect_priority;
    const next=o.phase===2?4:3;
    $('dust-rule').textContent=`再用 ${6-o.points} 尘触发保底${next}次 · 本手花羽至少 ${o.points>=5?next:2} 次，沙杯冠至少 ${o.points>=4?next:2} 次`;
    return loadResult();
  }
  function render(r){result=r;$('dust-results').className='';$('dust-results').innerHTML=dustResultHTML(r,opts().objective,h.STAT,h.SLOT);$('dust-export').disabled=false;
    const compare=$('dust-pair-compare'),select=$('dust-pair-item'),old=select.value;
    compare.hidden=!r.inventory.some(a=>a.pair_comparison);
    if(!compare.hidden){
      const current=r.rankings?.[opts().objective]?.[0]?.id;
      select.innerHTML=r.inventory.map(a=>`<option value="${esc(a.id)}">${esc(a.name)} · ${esc(a.set_label)} · #${esc(a.id.split(':').at(-1))}</option>`).join('');
      select.value=r.inventory.some(a=>a.id===old)?old:(current||r.inventory[0].id);
      select.onchange=()=>{const a=r.inventory.find(a=>a.id===select.value);$('dust-pair-table').innerHTML=a?pairTable(a,opts().objective,h.STAT):'';};
      select.onchange();
    }
    $('dust-metadata').hidden=false;const previous=$('dust-item').value;
    $('dust-item').innerHTML='<option value="">选择要补录的圣遗物…</option>'+r.inventory.map(a=>`<option value="${esc(a.id)}">${esc(a.name)} · ${h.SLOT[a.slot]} · ${a.id.split(':').at(-1)}${a.error?' · 待核验':''}</option>`).join('');
    if(r.inventory.some(a=>a.id===previous))$('dust-item').value=previous;editor();
  }
  function editor(){
    const a=result?.inventory.find(x=>x.id===$('dust-item').value);$('dust-item-editor').hidden=!a;if(!a)return;
    const m=opts().metadata[a.fingerprint]||{};$('dust-rolls').value=m.upgrade_rolls??'';
    $('dust-item-stats').textContent=a.substats.map(s=>`${h.STAT[s.key]} ${s.value}`).join(' · ');
    $('dust-initials').innerHTML=a.substats.map(s=>`<label>${esc(h.STAT[s.key])}初始值<select data-dust-base="${s.key}"><option value="">未知，保留范围</option>${h.catalog().rolls[s.key].map(v=>`<option value="${v}" ${m.initial_values?.[s.key]===v?'selected':''}>${v}${s.key.endsWith('_')?'%':''}</option>`).join('')}</select></label>`).join('');
    $('dust-defined').hidden=a.special==='ordinary';$('dust-defined-pair').innerHTML=a.substats.map(s=>`<label class="check-line"><input type="checkbox" data-dust-pair="${s.key}" ${(m.defined_pair||[]).includes(s.key)?'checked':''}>${esc(h.STAT[s.key])}</label>`).join('');
  }
  for(const id of ['dust-target','dust-result-target'])$(id).onchange=e=>{h.select(e.target.value);form();};
  $('dust-snapshot').onchange=e=>{h.snapshot(e.target.value);form();};
  for(const k of ['budget','points','phase','objective'])$('dust-'+k).onchange=e=>{opts()[k]=k==='objective'?e.target.value:Number(e.target.value);h.persist();form();if(result&&k==='objective')render(result);};
  $('dust-four-only').onchange=e=>{
    opts().four_line_only=e.target.checked;h.persist();strategy.form();
    if(result && result.options.four_line_only!==e.target.checked)clearResult('筛选条件已修改，请计算重塑建议。');
  };
  $('dust-goal').oninput=e=>{h.selected().profile.resource_target_score=e.target.value===''?null:e.target.valueAsNumber;h.persist();strategy.form();};
  $('dust-priority').onchange=e=>{opts().respect_priority=e.target.checked;h.persist();form();};
  $('dust-calculate').onclick=safe(async()=>{
    if(!h.validateForm($('dust-form')))throw Error('请填写有效的预算和进度');
    const demand_id=h.selected().id,snapshot_id=$('snapshot').value,config_id=await h.save();
    await h.api('/api/jobs',{kind:'dust',config_id,demand_id,snapshot_id});
    h.showPage('dust');await h.refresh();
  });
  $('dust-stop').onclick=safe(async()=>{if(job)await h.api('/api/stop',{kind:'dust',job_id:job});await h.refresh();});
  $('dust-save').onclick=safe(async()=>{if(!h.validateForm($('dust-form')))throw Error('参数无效');await h.save();h.notify('启圣之尘设置已保存');});
  $('dust-export').onclick=()=>result&&h.download(result,'启圣之尘建议-'+result.character);
  $('dust-item').onchange=editor;
  $('dust-meta-save').onclick=safe(async()=>{
    const a=result?.inventory.find(x=>x.id===$('dust-item').value);if(!a)return;
    const initial_values={};document.querySelectorAll('[data-dust-base]').forEach(x=>{if(x.value!=='')initial_values[x.dataset.dustBase]=Number(x.value);});
    const meta={initial_values};if($('dust-rolls').value!=='')meta.upgrade_rolls=Number($('dust-rolls').value);
    if(a.special!=='ordinary'){const pair=[...document.querySelectorAll('[data-dust-pair]:checked')].map(x=>x.dataset.dustPair);if(pair.length!==2)throw Error('请填写游戏锁定的两条副词条');meta.defined_pair=pair;}
    opts().metadata[a.fingerprint]=meta;h.persist();await h.save();h.notify('底子信息已保存，请重新计算以验证合法性和更新建议');
  });
  $('dust-meta-clear').onclick=safe(async()=>{const a=result?.inventory.find(x=>x.id===$('dust-item').value);if(a){delete opts().metadata[a.fingerprint];h.persist();await h.save();editor();}});
  let guideBusy=false, appliedGuide=null, activeHand=null;
  $('dust-results').onclick=safe(async e=>{
    const button=e.target.closest('.dust-prepare-card');
    if(!button||guideBusy||!result?.job_id)return;
    if(!matchesBudget(result))throw Error('用尘条件已变化，请重新计算下一手。');
    const mode=button.dataset.objective, card=result.rankings?.[mode]?.[0];
    if(!card)return;
    if((opts().four_line_only??true)!==result.options.four_line_only || (opts().four_line_only&&JSON.stringify(card.upgrade_rolls_possible)!=='[5]'))throw Error('请按当前四词条筛选重新计算');
    const config_id=h.configId(),demand_id=h.selected().id,snapshot_id=$('snapshot').value;
    const payload={kind:'reshape-guide',config_id,demand_id,snapshot_id,report_id:result.job_id,
      objective:mode,fingerprint:card.fingerprint,selected:card.selected,show_notice:$('dust-guide-notice').checked};
    guideBusy=true;
    try{
      await h.api('/api/jobs',payload);
      $('dust-guide-panel').hidden=false;$('dust-guide-detail').textContent='正在准备 '+card.name;
      await h.refresh();
    }catch(err){guideBusy=false;$('dust-guide-panel').hidden=false;$('dust-guide-detail').textContent=err.message;throw err;}
  });
  $('dust-guide-cancel').onclick=safe(async()=>{if(activeHand)await h.api('/api/dust-guide/cancel',{job_id:activeHand});});
  function guideState(s){
    guideBusy=s.busy;
    for(const button of $('dust-results').querySelectorAll('.dust-prepare-card'))button.disabled=guideBusy;
    const j=s.job;if(j?.kind!=='reshape-guide')return;
    const panel=$('dust-guide-panel'),ctx=j.guide_context||{};
    if(ctx.config_id!==h.configId()||ctx.demand_id!==h.selected().id){panel.hidden=true;return;}
    panel.hidden=false;activeHand=s.busy?j.id:null;
    const log=j.guide_event||{},last=log.latest||{},cmp=log.compare,after=log.settled||j.result?.guide,ready=log.ready;
    const fmt=xs=>xs?.map(v=>Number(v).toFixed(3)).join('–')||'不可行';
    const answer={adopt_new:'建议采用新版',keep_old:'建议保留旧版',keep_tie:'整套同分，建议保留旧版',same_result:'新旧属性相同',no_clear_gain:'评分区间重叠，无法判定'};
    let detail=last.message||last.reason||'正在定位卡片上的圣遗物…';
    if(ready)detail=ready.name+' · '+ready.selected.map(k=>h.STAT[k]).join('＋')+' · 本手 '+ready.cost+' 尘 · 保底 '+ready.guarantee+' 次。请你在游戏里确认是否重塑。';
    if(cmp)detail=(answer[cmp.suggestion]||'待核对')+' · 旧整套 '+fmt(cmp.old_score)+' 分，新整套 '+fmt(cmp.new_score)+' 分。请你在游戏里选择并确认。';
    if(last.stage==='needs_reconciliation')detail+=' '+last.reason;
    if(after)detail=after.stage==='progress_changed'?'已按游戏实际保底重新计算，请重新选择卡片。':
      '已核实'+({new:'采用新版',old:'保留旧版',same:'新旧相同'}[after.kept]||'结果')+' · 本手 '+after.cost+' 尘 · 剩余预算 '+after.remaining+' 尘 · 进度 '+after.points+'/6。'+(j.status==='running'?'正在重算下一手。':'等待你点击下一张卡。');
    if(last.stage==='cancelled')detail=last.message;
    if(j.status==='failed'||j.status==='stopped')detail=j.result?.error||'已暂停；重新点原卡可核对本手。';
    $('dust-guide-detail').textContent=detail;
    $('dust-guide-values').textContent=cmp?.before?Object.entries(cmp.before).map(([k,v])=>{
      const unit=k.endsWith('_')?'%':'';
      return (h.STAT[k]||k)+' '+v+unit+' → '+cmp.offered[k]+unit;
    }).join(' · '):'';
    $('dust-guide-cancel').hidden=!activeHand||!ready||!!cmp;
    if(j.status==='completed'&&after&&appliedGuide!==j.id){
      const snapshot=$('snapshot').value;
      if(snapshot!==ctx.snapshot_id&&snapshot!==after.snapshot_id)return;
      appliedGuide=j.id;
      const conf=opts();
      if(conf.budget===ready?.remaining || snapshot===ctx.snapshot_id&&after.stage==='progress_changed' || conf.budget===after.remaining){
        Object.assign(conf,{budget:after.remaining,points:after.points,phase:after.phase});h.persist();
      }
      h.refreshCatalog().then(()=>{
        if(h.configId()!==ctx.config_id || h.selected().id!==ctx.demand_id)return;
        if($('snapshot').value===ctx.snapshot_id)h.snapshot(after.snapshot_id);
        form();strategy.refresh();loadResult(true);
      }).catch(err=>{appliedGuide=null;h.notify(err.message,true);});
    }
  }
  return {form,render,strategy,state(s){guideState(s);strategy.state(s);$('dust-calculate').disabled=s.busy||h.selected().profile.set_requirement==='2+2';job=s.busy&&s.job?.kind==='dust'?s.job.id:null;$('dust-stop').hidden=!job;if(s.job?.kind!=='dust')return;
    const j=s.job;let message='正在读取库存…';for(const line of [...j.logs].reverse()){try{const x=JSON.parse(line);if(x.phase==='longterm'){message=`长期对照：已模拟 ${x.done}/${x.total} 条未来路径`;break;}if(x.phase==='dust'){message=`${x.character}：已分析 ${x.done}/${x.total} 件`;break;}}catch{}}
    $('dust-status').textContent=j.status==='running'?message:j.status==='completed'?'建议已计算并保存；实际重塑由你手动决定。':j.status==='stopped'?'计算已停止，设置已保留。':j.result?.error||'计算失败';
    if(j.status==='completed'&&completedJob!==j.id){completedJob=j.id;loadResult(true);}
  },async restore(){await strategy.restore();await form();}};
}
