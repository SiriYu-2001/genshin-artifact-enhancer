const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const n=(v,d=3)=>Number.isFinite(v)?v.toFixed(d):'—';
const span=(metric,m=1,d=m===100?1:3)=>{
  const [a,b]=metric.estimate.map(x=>n(m*x,d));
  return a===b?a:a+'–'+b;
};
const format=(metric,m=1)=>span(metric,m)+(m===100?'%':'')+'<br><small>'+
  (metric.mc95?'抽样95%区间 '+metric.mc95.map(v=>n(v*m)).join('–'):'样本中未观察到差异')+'</small>';

function trend(rows) {
  if(rows.length<2)return '';
  const high=Math.max(0.01,...rows.map(h=>h.natural_gain.estimate[1]));
  const x=h=>62+456*h.days/rows.at(-1).days,y=v=>146-v/high*118;
  const line=k=>rows.map(h=>x(h)+','+y(h.natural_gain.estimate[k])).join(' ');
  return `<figure class="farm-trend"><figcaption>自然刷取带来的整套平均提升 <small>单位为评分</small></figcaption>
    <svg viewBox="0 0 560 185" role="img" aria-label="自然刷取的平均提升上下界，逐期数值见下表">
    ${[0,.5,1].map(p=>`<line x1="62" x2="518" y1="${y(high*p)}" y2="${y(high*p)}" stroke="#dbd8ce"/><text x="51" y="${y(high*p)+4}" text-anchor="end">${n(high*p)}</text>`).join('')}
    <polygon points="${line(0)} ${line(1).split(' ').reverse().join(' ')}" fill="#37877e2b"/>
    ${[1,0].map(k=>`<polyline points="${line(k)}" fill="none" stroke="${k?'#b68b4c':'#287365'}" stroke-width="2.6"/>`+
      rows.map(h=>`<circle cx="${x(h)}" cy="${y(h.natural_gain.estimate[k])}" r="4" fill="${k?'#b68b4c':'#287365'}"/>`).join('')).join('')}
    ${rows.map(h=>`<text x="${x(h)}" y="171" text-anchor="middle">第 ${h.days} 天</text>`).join('')}</svg>
    <small>青色为估计下界，金色为上界。连线仅连接已模拟的时间点。</small></figure>`;
}

export function forecastHTML(r,STAT,SLOT,resource) {
  if(!r)return '';
  const end=r.horizons.at(-1), base=r.baseline;
  const hardest=end.slots.reduce((a,b)=>!a||b.probability.estimate[1]<a.probability.estimate[1]?b:a,null);
  const tied=end.slots.filter(s=>s.probability.estimate[1]===hardest?.probability.estimate[1]);
  const note=hardest&&tied.length<end.slots.length?'按概率上界看，'+tied.map(s=>SLOT[s.slot]).join('、')+'最难靠刷取提升。':'';
  const overall=base?'期末整套平均分约 '+span({estimate:base.map((v,i)=>v+end.natural_gain.estimate[i])})+'。':'';
  return `<article class="panel forecast-output">
    <div class="plan-verdict"><span>自然刷取 · ${end.days} 天</span><h2>预计提升 ${span(end.natural_gain)} 分</h2>
    <p>${overall}整套有提升的概率为 ${span(end.natural_probability,100)}%。${note}</p></div>
    ${trend(r.horizons)}
    <div class="table-wrap"><table><thead><tr><th>天数</th><th>预计五星件数</th><th>平均提升</th><th>提升概率</th></tr></thead>
    <tbody>${r.horizons.map(h=>`<tr><th>${h.days} 天</th><td>${n(h.expected_drops,1)}</td><td>${format(h.natural_gain)}</td><td>${format(h.natural_probability,100)}</td></tr>`).join('')}</tbody></table></div>
    <h3>各部位自然提升难度</h3><p class="small muted">截至第 ${end.days} 天，仅加入该部位新掉落时，整套可提升的概率。五个概率不能相加。</p>
    <div class="slot-bars">${end.slots.map(s=>`<div><b>${SLOT[s.slot]}</b><span><i style="width:${s.probability.estimate[1]*100}%"><i style="width:${s.probability.estimate[0]/(s.probability.estimate[1]||1)*100}%"></i></i></span><strong>${span(s.probability,100)}%</strong></div>`).join('')}</div>
    ${r.horizons.slice().reverse().map(h=>`<details class="comparison-panel" ${h===end?'open':''}><summary>第 ${h.days} 天 · 部位明细${resource?'与期末每'+resource+'收益':''}</summary>
    <div class="table-wrap"><table><thead><tr><th>部位</th><th>改善整套的概率</th><th>平均提升</th></tr></thead><tbody>
    ${h.slots.map(s=>`<tr><th>${SLOT[s.slot]}</th><td>${format(s.probability,100)}</td><td>${format(s.gain)}</td></tr>`).join('')}</tbody></table></div>
    ${resource?`<h3>期末每${resource}收益优先 · 单次选择</h3><div class="table-wrap"><table><thead><tr><th>当前候选</th><th>成本</th><th>额外提升</th><th>每${resource}收益</th><th>提升概率</th></tr></thead><tbody>
    ${h.rankings.efficiency.map(a=>`<tr><td>${esc(a.name||SLOT[a.slot])} · ${SLOT[a.slot]} ${esc(STAT[a.main]||'')}<br><small>${a.selected.map(k=>esc(STAT[k]||k)).join('＋')}${a.next_state?' · 保底'+a.next_state.guarantee+'次':''}</small></td><td>${a.cost}${resource}</td><td>${format(a.expected_gain)}</td><td>${format(a.efficiency)}</td><td>${format(a.probability,100)}</td></tr>`).join('')||'<tr><td colspan="5">当前没有可用的单次候选。</td></tr>'}</tbody></table></div>`:''}</details>`).join('')}
    <details><summary>模拟假设与不确定性</summary><p>${esc(r.scope)}</p><p>${r.options.samples} 条路径，按每 20 树脂平均 ${esc(r.options.five_star_per_20)} 件五星计算。结果区间反映词条数值的不确定性，抽样区间另列。</p>
    ${resource?`<p>从 ${r.eligible_action_count} 个当前动作中筛选 ${r.shortlist_count} 个进行对照。新掉落会参与配装，但不会作为重塑候选。</p>`:''}
    <p>${esc(r.limits)}</p></details></article>`;
}
