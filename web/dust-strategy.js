import {forecastHTML} from './longterm.js';
import {choiceName} from './target-labels.js';

const e=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const f=(x,n=4)=>Number.isFinite(x)?x.toFixed(n):'—';
const pct=x=>Number.isFinite(x)?f(x*100,1)+'%':'—';
const farm='farm-forecast',timing='dust-timing',joint='resource-plan';
const names={[farm]:'自然刷取预测',[timing]:'单次用尘时机',[joint]:'霜尘联合规划'};
const policies={stop:'留存资源',greedy_now:'现在逐手用',greedy_after_farming:'刷后逐手用',joint:'刷后向前看两手',only_dust:'只用尘',only_frost:'只用霜'};

function describe(move,stats,slots) {
  if(!move||move.action==='stop')return '保留资源';
  if(move.action==='farm_first')return '先刷取，期末更新库存再计算';
  if(move.action==='observe')return '先核实上次结果';
  const pair=(move.selected||[]).map(k=>stats[k]||k).join('＋');
  return [move.name||slots[move.slot]||move.slot,pair&&'锁'+pair,move.cost+' '+(move.action==='frost'?'霜':'尘')].filter(Boolean).join(' · ');
}

export function timingVerdict(h) {
  const [lo,hi]=h.wait_minus_now.mc95||[];
  return lo>0?'先刷再用':hi<0?'现在用':'两种时机差异不明确';
}
function timingBrief(r) {
  const h=r.horizons.find(v=>v.days===r.options.days)||r.horizons[0];
  const gain=h.wait_minus_now.mean;
  if(!r.options.dust)return '预算为 0，保留启圣之尘。';
  const diff=gain===0?'两者期末平均分相同':'刷后用比现在用平均'+(gain>0?'高':'低')+' '+f(Math.abs(gain))+' 分';
  return h.days+' 天 · '+timingVerdict(h)+'。'+diff+'。';
}
export function timingHTML(r,stats,slots) {
  const rows=r.horizons.map(h=>`<tr><th>${h.days} 天</th><td>${f(h.now_extra.mean)}</td><td>${f(h.wait_extra.mean)}</td>
    <td>${pct(h.now_extra_probability.mean)} → ${pct(h.wait_extra_probability.mean)}</td><td>${timingVerdict(h)}<br><small>分差 ${f(h.wait_minus_now.mean)}</small></td></tr>`).join('');
  return `<article class="panel forecast-output"><div class="plan-verdict"><span>最多一手 · 每尘收益优先</span>
    <h2>${timingBrief(r)}</h2><p>如果今天用，${e(describe(r.today,stats,slots))}。</p></div>
    <div class="table-wrap"><table><thead><tr><th>期限</th><th>现在用</th><th>刷后用</th><th>提升概率 · 现在 → 刷后</th><th>比较结论</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p>两列分数均为相对只刷取的额外期末收益。刷后可以改选新胚子，也可以保留尘。</p>
    <details><summary>用尘成本与抽样误差</summary><p>对同一批模拟掉落做配对比较。仅当分差的 95% 抽样区间不跨零时才建议一种时机。按升满级潜力估值，未计提前获得提升的使用价值。</p>
    ${r.horizons.map(h=>`<p>${h.days} 天 · ${h.trials} 条路径 · 平均用尘 ${f(h.current_dust.mean,2)} → ${f(h.delayed_dust.mean,2)} · 刷后减现在 ${h.wait_minus_now.mc95?'['+h.wait_minus_now.mc95.map(v=>f(v)).join(', ')+']':'样本不足'}</p>`).join('')}</details></article>`;
}

// Plot each currency independently: their costs have no fixed exchange rate.
function frontier(r,axis) {
  const rows=Object.entries(r.policies), values=rows.map(([,p])=>p.end_score);
  const low=Math.min(...values), span=Math.max(.001,Math.max(...values)-low);
  const max=Math.max(1,...rows.map(([,p])=>p[axis]));
  const x=v=>68+448*v/max, y=v=>166-132*(v-low)/span;
  const points=new Map();
  rows.forEach(([id,p],i)=>{
    const key=[x(p[axis]),y(p.end_score)].join(',');
    if(!points.has(key))points.set(key,{x:x(p[axis]),y:y(p.end_score),nums:[],eligible:false});
    const pt=points.get(key);
    pt.nums.push(i+1);
    pt.eligible||=r.empirical_pareto.includes(id);
  });
  return `<svg viewBox="0 0 580 209" role="img" aria-label="横轴平均用${axis==='dust_used'?'尘':'霜'}，纵轴期末平均分，数字对应策略表">
    ${[0,.5,1].map(p=>`<line x1="68" x2="516" y1="${y(low+p*span)}" y2="${y(low+p*span)}" stroke="#dcd6c9"/>
      <text x="57" y="${y(low+p*span)+4}" text-anchor="end">${f(low+p*span,3)}</text><text x="${x(p*max)}" y="192" text-anchor="middle">${f(p*max,2)}</text>`).join('')}
    ${[...points.values()].map(p=>`<circle cx="${p.x}" cy="${p.y}" r="6" fill="${p.eligible?'#287365':'#b7aa95'}" stroke="white" stroke-width="2"/>
      <text x="${p.x}" y="${p.y-11}" text-anchor="middle">${p.nums.join(' / ')}</text>`).join('')}</svg>`;
}
export function jointHTML(r,stats,slots) {
  const rows=Object.entries(r.policies).map(([k,v],i)=>`<tr><th>${i+1} · ${e(policies[k]||k)}${r.empirical_pareto.includes(k)?'<small class="pareto-mark">前沿</small>':''}</th>
    <td>${f(v.end_score)}</td><td>${pct(v.improvement.mean)}</td><td>${f(v.dust_used,2)}</td><td>${f(v.frost_used,2)}</td></tr>`).join('');
  const best=r.policies[r.recommended_policy];
  return `<article class="panel forecast-output"><div class="plan-verdict"><span>霜尘联合规划 · ${r.options.days} 天</span>
    <h2>${e(describe(r.next,stats,slots))}</h2><p>按「${e(policies[r.recommended_policy])}」估计，期末平均 ${f(best.end_score)} 分，平均使用 ${f(best.dust_used,2)} 尘、${f(best.frost_used,2)} 霜。</p></div>
    <p>只看期末评分，假设资源能留到期末。先刷取可以让决策用上新掉落，未计提前使用的收益。</p>
    <div class="table-wrap"><table><thead><tr><th>策略</th><th>期末平均分</th><th>超过起点</th><th>平均用尘</th><th>平均用霜</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="section-title"><h3>资源消耗与期末评分</h3><div class="segmented"><button class="selected" data-axis="dust_used" aria-pressed="true">用尘</button><button data-axis="frost_used" aria-pressed="false">用霜</button></div></div>
    <figure class="farm-trend" id="frontier-chart">${frontier(r,'dust_used')}</figure>
    <p class="small muted">横轴为所选资源的平均用量，纵轴为平均分。序号对应表格。绿色为样本帕累托前沿，其他已测策略无法同时做到两种消耗都不增加、得分不下降，且至少一项更好。</p>
    <details><summary>如何比较策略</summary><p>用 ${r.pilot_trials} 条独立预试验路径在两种刷后策略中选择，再用 ${r.options.trials} 条路径评估六种策略。表中最高分可能受抽样误差影响，前沿仅针对这些策略。</p><p>${e(r.scope)}</p></details></article>`;
}

// Compare only the saved inputs relevant to scoring. Compiled profiles contain
// derived fields that can differ from the editor's draft after reloading.
function relevant(config) {
  const d=config.dust||{}, f=config.elixir||{};
  const demands=(config.demands||[]).map(({id,profile:p})=>[id,p.character,p.name,[...new Set([p.character,...(p.character_aliases||[])])],
    p.set_key,p.set_requirement??4,p.set_requirement==='2+2'?p.set_pool:[],p.main_stats,p.weights,p.artifact_crit_rate_cap,
    p.artifact_crit_rate_min??0,p.artifact_energy_recharge_min??0,p.threshold,p.resource_target_score??null]);
  return [config.mode,config.equipment,config.allocation,config.scenarios??null,demands,d.budget,d.points,d.phase,
    d.four_line_only??true,d.respect_priority??true,d.metadata||{},f.budget,f.remaining_by_set||{},f.respect_priority??true,f.minimum_gain??0];
}
function canonical(obj) {
  return JSON.stringify(obj,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
    Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
}
export function staleReason(report,config,snap,options,horizons) {
  if(!report?.context||!snap||!report.snapshot?.revision)return '历史条件不完整';
  if(report.snapshot.id!==snap.id||report.snapshot.revision!==snap.revision||
     Boolean(report.snapshot.ownership_stale)!==Boolean(snap.ownership_stale))return '库存已变化';
  if(canonical(relevant(report.context))!==canonical(relevant(config)))return '配置、预算或保底已变化';
  if(Object.entries(options).some(([k,v])=>report.options[k]!==v))return '模拟条件已变化';
  if(horizons&&canonical(report.horizons.map(h=>h.days))!==canonical([...new Set(horizons)].sort((a,b)=>a-b)))return '模拟期限已变化';
  return '';
}

export function dustStrategy(h,dustOptions) {
  const $=h.$, field=id=>$('dust-plan-'+id), mode=()=>field('mode').value;
  let reports={}, scope='', loading=null, seen=null, activeJob=null, busy=false, pending=false;
  let periods={}, previous=mode(), lastRender='', dirty=false;
  const preferences='planning-v1-'+(h.instance||'local');
  try{
    const saved=JSON.parse(localStorage.getItem(preferences));
    if(saved?.periods)periods=saved.periods;
    if(Object.hasOwn(names,saved?.mode))field('mode').value=previous=saved.mode;
  }catch{}
  function remember(m=mode()) {
    periods[m]={days:field('days').value,resin:field('resin').value,second:field('second').value,
      resource:$('plan-resource').value,samples:$('plan-samples').value,rate:$('plan-rate').value};
    try{localStorage.setItem(preferences,JSON.stringify({mode:mode(),periods}));}catch{}
  }
  function restorePeriod(m) {
    const o=periods[m]||{},r=reports[m],p=r?.options||{};
    const legacy=dustOptions().longterm;
    field('days').value=o.days??p.days??(m===farm&&legacy?.enabled?legacy.days:42);
    field('second').value=o.second??(r?r.horizons?.find(x=>x.days!==p.days)?.days??'':90);
    field('resin').value=o.resin??p.daily_resin??(m===farm&&legacy?.enabled?legacy.daily_resin:180);
    if(m===farm){
      $('plan-resource').value=o.resource??p.resource??'none';
      $('plan-samples').value=o.samples??p.samples??legacy?.samples??128;
      $('plan-rate').value=o.rate??p.five_star_per_20??legacy?.five_star_per_20??1.065;
    }
  }
  function settings(m) {
    const saved=m===mode()?null:periods[m];
    const r=reports[m],p=r?.options||{};
    const days=saved?Number(saved.days):m===mode()?field('days').valueAsNumber:p.days??42;
    const resin=saved?Number(saved.resin):m===mode()?field('resin').valueAsNumber:p.daily_resin??180;
    const options={days,daily_resin:resin};
    const d=dustOptions(),f=h.elixirOptions();
    if(m===farm){
      Object.assign(options,{resource:$('plan-resource').value,samples:Number($('plan-samples').value),five_star_per_20:$('plan-rate').valueAsNumber});
    }else{
      Object.assign(options,{dust:d.budget,frost:m===joint?f.budget:0,
        crafts:m===joint?f.remaining_by_set?.[h.selected().profile.set_key]??2:0});
    }
    if(m===timing){
      const second=saved?saved.second:m===mode()?field('second').value:r?.horizons?.find(x=>x.days!==days)?.days??'';
      return {options,horizons:second===''?[days]:[days,Number(second)]};
    }
    return {options};
  }
  function reason(m) {
    const snap=h.catalog().snapshots.find(s=>s.id===$('snapshot').value);
    const data=settings(m);
    return staleReason(reports[m],h.serialized(),snap,data.options,data.horizons);
  }
  function updateBrief() {
    const el=$('dust-plan-brief'),r=reports[timing];
    if(!el)return;
    if(!r)el.textContent='想比较今天重塑和刷后重塑的收益？';
    else {
      const why=reason(timing);
      el.textContent=why?'单次用尘时机 · '+why+'，需要更新模拟。':'每尘收益优先 · '+timingBrief(r);
    }
  }
  function render() {
    updateBrief();
    const m=mode(),r=reports[m],el=field('result'),paired=h.selected().profile.set_requirement==='2+2';
    const why=r?reason(m):'';
    const stamp=JSON.stringify([scope,m,r?.job_id,why,paired,dirty]);
    if(stamp===lastRender)return;
    lastRender=stamp;
    if(paired){el.innerHTML='<div class="empty-state"><h3>请选择四件套用途</h3><p>长期模拟暂只支持四件套。你可以换一个用途，现有 2+2 配置会保留。</p></div>';return;}
    if(!r){
      const copy=m===farm?'查看刷取前、中期和期末的预计提升，找出最难靠自然掉落替换的部位。':m===timing?'在相同的未来掉落下，对比今天用尘和刷取后再选一件的收益。':'比较六种资源分配策略，查看期末平均分与两种资源的消耗。';
      el.innerHTML=`<div class="empty-state plan-empty"><span class="relic ${m===farm?'backpack':m===timing?'feather':'journal'}"></span><h3>${names[m]}</h3><p>${copy}</p><p class="small">${dirty?'历史报告暂时无法读取。':'设置条件后点击「开始模拟」。模拟只做计算，不会消耗游戏资源。'}</p></div>`;
      return;
    }
    const meta=[r.character,r.snapshot.date&&'库存 '+r.snapshot.date,r.options.days+' 天','每天 '+r.options.daily_resin+' 树脂',
      m!==farm&&r.options.dust+' 尘',m===joint&&r.options.frost+' 霜',m===joint&&r.options.crafts+' 次定制',r.calculated_at&&new Date(r.calculated_at*1000).toLocaleString()].filter(Boolean).map(e).join(' · ');
    const html=m===farm?forecastHTML(r.forecast,h.STAT,h.SLOT,({dust:'尘',elixir:'霜'})[r.options.resource]):
      m===timing?timingHTML(r,h.STAT,h.SLOT):jointHTML(r,h.STAT,h.SLOT);
    el.innerHTML=why?`<div class="panel obsolete"><h2>需要更新模拟</h2><p>${why}。旧结果仅供回顾，请按当前条件重新模拟。</p>
       <details><summary>查看上次模拟</summary><p class="small muted">${meta}</p>${html}</details></div>`:
       `<p class="plan-meta small muted">${meta}</p>${html}`;
  }
  field('result').onclick=ev=>{
    const button=ev.target.closest('[data-axis]');
    if(!button||!reports[joint])return;
    for(const b of field('result').querySelectorAll('[data-axis]')){
      b.classList.toggle('selected',button===b);b.setAttribute('aria-pressed',String(button===b));
    }
    $('frontier-chart').innerHTML=frontier(reports[joint],button.dataset.axis);
  };
  function history(hands) {
    $('dust-history-count').textContent=hands.length+' 手';
    $('dust-history-body').innerHTML=!hands.length?'<p class="small muted">当前配置和用途暂无已核实的重塑记录。</p>':
      '<div class="table-wrap"><table><thead><tr><th>确认时间</th><th>圣遗物</th><th>保留结果</th><th>花尘 / 剩余</th><th>解明进度</th></tr></thead><tbody>'+
      hands.map(a=>`<tr><td>${e(new Date(a.time*1000).toLocaleString())}</td><td>${e(a.name||'—')}</td><td>${({new:'新版',old:'原版',same:'相同'})[a.kept]||'已核实'}</td><td>${a.cost} / ${a.remaining}</td><td>${a.points}/6 · 高阶 ${a.phase} 次</td></tr>`).join('')+'</tbody></table></div>';
  }
  let serial=0;
  function load(force=false) {
    const id=h.configId(),d=h.selected().id;
    const key=JSON.stringify([id,d]);
    if(key===scope&&!force)return loading;
    const seq=++serial;
    if(key!==scope){
      scope=key;reports={};history([]);lastRender='';
      if(!activeJob)field('status').textContent='';
    }
    dirty=false;
    if(!id)return;
    loading=h.api('/api/planning/history?'+new URLSearchParams({config_id:id,demand_id:d})).then(data=>{
      if(serial!==seq)return;
      reports=data.plans||{};history(data.hands||[]);
      if(!periods[mode()])restorePeriod(mode());
      lastRender='';form(false);
    }).catch(err=>{
      if(serial!==seq)return;
      dirty=true;reports={};render();field('status').textContent=err.message;
    });
    return loading;
  }
  function form(fetch=true) {
    if(fetch)load();
    const m=mode(),d=h.selected(),p=d.profile,o=dustOptions(),f=h.elixirOptions();
    const choices=h.draft().mode==='single'?[d]:h.draft().demands;
    $('plan-target').innerHTML=choices.map(x=>`<option value="${e(x.id)}">${e(choiceName(x,choices,h.catalog().sets))}</option>`).join('');
    $('plan-target').value=d.id;
    $('plan-snapshot').innerHTML=$('snapshot').innerHTML;
    $('plan-snapshot').value=$('snapshot').value;
    for(const b of document.querySelectorAll('[data-plan]'))b.setAttribute('aria-pressed',String(b.dataset.plan===m));
    const natural=m===farm,resource=$('plan-resource').value;
    const dust=m!==farm||resource==='dust',frost=m===joint||natural&&resource==='elixir';
    for(const [id,visible] of Object.entries({'dust-plan-second':m===timing,'dust-plan-dust':dust,
      'dust-plan-frost':frost,'dust-plan-crafts':frost,'plan-resource':natural,'plan-samples':natural})){
      $(id+'-field').hidden=!visible;$(id).disabled=!visible;
    }
    $('plan-natural-details').hidden=!natural;$('plan-rate').disabled=!natural;
    $('plan-pity').hidden=!dust;
    field('dust').value=o.budget;field('frost').value=f.budget;field('crafts').value=f.remaining_by_set?.[p.set_key]??2;
    for(const name of ['points','phase']){
      $('plan-'+name).innerHTML=$('dust-'+name).innerHTML;
      $('plan-'+name).value=o[name];
    }
    $('plan-four').checked=o.four_line_only??true;
    field('context').textContent=p.set_requirement==='2+2'?'请切换至四件套用途。':p.character+' · '+(h.catalog().sets[p.set_key]||p.set_key);
    $('plan-explain').textContent=natural&&resource==='none'?'仅考虑自然掉落，不安排定制或重塑。':m===timing?'按每尘收益最多选择一手。保底与预算和重塑页共用。':'材料预算、保底及剩余次数与霜尘页共用。预算是上限，填 0 可保留材料。';
    field('start').disabled=busy||pending||p.set_requirement==='2+2';
    render();
  }
  function setMode(m) {
    if(!Object.hasOwn(names,m))return;
    remember(previous);previous=m;field('mode').value=m;
    restorePeriod(m);remember();form();
    if(!activeJob)field('status').textContent='';
  }
  for(const button of document.querySelectorAll('[data-plan]'))button.onclick=()=>setMode(button.dataset.plan);
  field('mode').onchange=()=>setMode(mode());
  $('plan-target').onchange=ev=>{h.select(ev.target.value);form();};
  $('plan-snapshot').onchange=ev=>{h.snapshot(ev.target.value);form();};
  for(const id of ['days','resin','second'])field(id).oninput=()=>{remember();render();};
  for(const id of ['plan-resource','plan-samples','plan-rate'])$(id).onchange=()=>{remember();form();};
  for(const name of ['points','phase'])$('plan-'+name).onchange=ev=>{
    dustOptions()[name]=Number(ev.target.value);$('dust-'+name).value=ev.target.value;h.persist();render();
  };
  $('plan-four').onchange=ev=>{
    dustOptions().four_line_only=$('dust-four-only').checked=ev.target.checked;h.persist();render();
  };
  function syncBudget(name) {
    const input=field(name),value=Number(input.value);
    if(!input.checkValidity()||!Number.isInteger(value))return;
    if(name==='dust')dustOptions().budget=value;
    else if(name==='frost')h.elixirOptions().budget=value;
    else (h.elixirOptions().remaining_by_set??={})[h.selected().profile.set_key]=value;
    $(({dust:'dust-budget',frost:'elixir-budget',crafts:'elixir-quota'})[name]).value=value;
    h.persist();render();
  }
  for(const name of ['dust','frost'])field(name).oninput=()=>syncBudget(name);
  field('crafts').onchange=()=>syncBudget('crafts');
  const safe=fn=>async ev=>{
    try{await fn(ev);}catch(err){field('status').textContent=err.message;h.notify(err.message,true);}
  };
  field('form').onsubmit=safe(async ev=>{
    ev.preventDefault();
    if(busy||pending||!h.validateForm(field('form')))return;
    const kind=mode(),demand_id=h.selected().id,snapshot_id=$('snapshot').value;
    if(!snapshot_id)throw Error('请先选择库存快照');
    if(h.selected().profile.set_requirement==='2+2')throw Error('长期规划暂只支持四件套');
    const inputs=settings(kind);
    pending=true;field('start').disabled=true;
    try{
      remember();
      const config_id=await h.save();
      if(kind===timing)Object.assign(inputs.options,{draws:512,trials:256});
      const job=await h.api('/api/jobs',{kind,config_id,snapshot_id,demand_id,...inputs});
      activeJob={id:job.id,kind};
      field('status').textContent='正在准备库存…';await h.refresh();
    }finally{pending=false;field('start').disabled=busy;}
  });
  field('stop').onclick=safe(async()=>{
    if(activeJob)await h.api('/api/stop',{job_id:activeJob.id,kind:activeJob.kind});
  });
  function state(s) {
    const j=s.job,planning=j&&Object.hasOwn(names,j.kind);
    busy=s.busy;
    field('start').disabled=busy||pending||h.selected().profile.set_requirement==='2+2';
    activeJob=planning&&busy?{id:j.id,kind:j.kind}:null;
    field('stop').hidden=!activeJob;
    if(!planning)return;
    if(activeJob){
      const log=[...(j.logs||[])].reverse().map(v=>{try{return JSON.parse(v);}catch{return {};}}).find(v=>v.total>0&&'done' in v);
      field('status').textContent=names[j.kind]+' · '+(s.stopping?'正在停止…':log?log.done+' / '+log.total:'准备中…');return;
    }
    if(seen===j.id)return;
    seen=j.id;
    if(j.status==='completed')load(true);
    if(j.kind===mode())field('status').textContent=j.status==='completed'?'模拟完成，结果已保存在本机。':j.status==='stopped'?'模拟已停止，保留之前的报告。':j.result?.error||'模拟未完成。';
  }
  return {form,setMode,state,refresh:()=>load(true),async restore(){
    restorePeriod(mode());form();await loading;
  }};
}
