import {createInventoryUI} from './inventory.js';
import {installPickers} from './picker.js';
import {showCandidates,wearControls} from './actions.js';
import {installUpdateCheck} from './updates.js';
import {choiceName,reportCaption,resultHeading,usageName,loadoutCaption} from './target-labels.js';
import {storageUI} from './storage.js';
import {createDustUI} from './dust.js';
const STAT={critRate_:'暴击率',critDMG_:'暴击伤害',atk_:'百分比攻击',atk:'固定攻击',enerRech_:'元素充能',eleMas:'元素精通',hp_:'百分比生命',hp:'固定生命',def_:'百分比防御',def:'固定防御',heal_:'治疗加成',physical_dmg_:'物伤',pyro_dmg_:'火伤',hydro_dmg_:'水伤',cryo_dmg_:'冰伤',electro_dmg_:'雷伤',anemo_dmg_:'风伤',geo_dmg_:'岩伤',dendro_dmg_:'草伤'};
const SLOT={flower:'花',plume:'羽',sands:'沙',goblet:'杯',circlet:'冠'};
const WEIGHTS=['critRate_','critDMG_','atk_','atk','enerRech_','eleMas','hp_','hp','def_','def'];
const $=id=>document.getElementById(id);
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const copy=x=>JSON.parse(JSON.stringify(x));
let catalog,token,draft,active=0,configId=null,latestResult=null,busy=false,dragId=null,toastTimer,renderStamp='';
let autosaveTimer,draftSequence=Date.now(),draftClient,contextTime=0;
let lastElixir=null,activeElixirJob=null,dustUI=null,lastEmergencyAt=0;
let storagePanel=null,inventoryPanel=null,selectedPreset=null,storageInstance='default';
const cacheKey=name=>`artifact-workbench-${storageInstance}-${name}-v2`;

// The order matches rows of twelve in the bundled character atlas.
const PORTRAITS = [
  '刻晴', '爱可菲', '瓦雷莎', '梦见月瑞希', '茜特菈莉', '玛薇卡', '恰斯卡', '希诺宁', '玛拉妮', '基尼奇', '艾梅莉埃', '克洛琳德',
  '希格雯', '阿蕾奇诺', '千织', '闲云', '娜维娅', '芙宁娜', '那维莱特', '莱欧斯利', '林尼', '白术', '迪希雅', '艾尔海森',
  '流浪者', '纳西妲', '赛诺', '妮露', '提纳里', '夜兰', '神里绫人', '八重神子', '申鹤', '荒泷一斗', '埃洛伊', '珊瑚宫心海',
  '雷电将军', '宵宫', '神里绫华', '枫原万叶', '优菈', '胡桃', '魈', '阿贝多', '甘雨', '达达利亚', '钟离', '莫娜',
  '七七', '可莉', '温迪', '迪卢克', '琴', '伊法', '伊安珊', '蓝砚', '欧洛伦', '卡齐娜', '赛索斯', '嘉明',
  '夏沃蕾', '夏洛蒂', '菲米尼', '琳妮特', '绮良良', '卡维', '米卡', '瑶瑶', '珐露珊', '莱依拉', '坎蒂丝', '多莉',
  '柯莱', '鹿野院平藏', '久岐忍', '云堇', '五郎', '托马', '九条裟罗', '早柚', '烟绯', '罗莎莉亚', '辛焱', '迪奥娜',
  '砂糖', '重云', '诺艾尔', '班尼特', '菲谢尔', '凝光', '行秋', '北斗', '香菱', '安柏', '雷泽', '凯亚',
  '芭芭拉', '丽莎', '丝柯克', '塔利雅', '伊涅芙', '菈乌玛', '爱诺', '菲林斯', '奈芙尔', '杜林', '雅珂达', '哥伦比娅',
  '兹白', '叶洛亚', '法尔伽', '莉奈娅', '尼可', '洛恩', '布伦妮', '桑多涅', '奥黛塔', '阿罗夏',
];
const EXTRA_PORTRAITS = new Map([
  ['安娜丝塔夏', 'anastasya'], ['Anastasya', 'anastasya'],
  ['达妮卡', 'danica'], ['Danica', 'danica'],
]);
function portrait(character, aliases=[]) {
  const names = [character, ...(Array.isArray(aliases) ? aliases : [])];
  if (character === '木偶') names.push('桑多涅');
  if (character === '少女') names.push('哥伦比娅');
  const name = names.find(n => PORTRAITS.includes(n) || EXTRA_PORTRAITS.has(n));
  const extra = EXTRA_PORTRAITS.get(name);
  if (extra) return `<span class="portrait ${extra}" aria-hidden="true"></span>`;
  const index = PORTRAITS.indexOf(name);
  if (index < 0) return '<span class="portrait anonymous" aria-hidden="true">✦</span>';
  const left = (index % 12) * 100 / 11;
  const top = Math.floor(index / 12) * 100 / 9;
  return `<span class="portrait" style="background-position:${left}% ${top}%" aria-hidden="true"></span>`;
}

function renderIdentity(p) {
  $('editor-portrait').innerHTML = portrait(p.character,p.character_aliases);
  $('editor-kicker').textContent = draft.mode === 'multi' ? '优先级 '+(active+1) : '培养目标';
  $('editor-title').textContent = p.character || '培养需求';
}

function elixirOptions(){return draft.elixir??=( {budget:4,remaining_by_set:{},minimum_gain:0,objective:'expected_gain',respect_priority:true} );}
function renderElixirForm(){
  if(!draft||!catalog)return;
  const e=elixirOptions(),p=profile(),entries=draft.mode==='single'?[draft.demands[active]]:draft.demands;
  $('elixir-target').innerHTML=entries.map(d=>`<option value="${esc(d.id)}">${esc(choiceName(d,entries,catalog.sets))}</option>`).join('');
  $('elixir-target').value=draft.demands[active].id;
  $('elixir-snapshot').innerHTML=$('snapshot').innerHTML;$('elixir-snapshot').value=$('snapshot').value;
  $('elixir-snapshot-note').textContent=$('snapshot-note').textContent;
  $('elixir-goal').value=p.resource_target_score??'';$('elixir-compare').checked=!!e.compare_dust;
  const advanced=document.querySelector('[data-advanced=elixir]');if(advanced&&(p.resource_target_score!=null||e.compare_dust||e.minimum_gain>0||!e.respect_priority))advanced.open=true;
  $('elixir-budget').value=e.budget;$('elixir-quota').value=e.remaining_by_set[p.set_key]??2;
  $('elixir-minimum').value=e.minimum_gain;$('elixir-objective').value=e.objective;$('elixir-priority').checked=e.respect_priority;
  const paired=p.set_requirement==='2+2';
  $('elixir-quota').disabled=paired;
  $('elixir-calculate').disabled=busy||paired;
  $('elixir-results').hidden=paired;
  $('elixir-export').disabled=paired||!lastElixir;
  $('elixir-profile-note').textContent=paired?'霜尘规划暂只支持四件套，请选择四件套用途。':`${catalog.sets[p.set_key]||p.set_key} · 四件套 · 暴击率计分上限 ${p.artifact_crit_rate_cap}% · ${draft.equipment==='borrow'?'允许借用':'不借用其他角色装备'}。评分和主属性沿用培养配置。`;
}
const ELIXIR_OBJECTIVES={expected_gain:'平均提升优先',probability:'成功概率优先',efficiency:'每个霜收益优先',target_probability:'达标概率优先',target_gain:'目标内收益优先'};
function elixirActionName(plan){return plan.actions.map(a=>`${SLOT[a.slot]} · ${STAT[a.main]||a.main}（${a.selected.map(k=>STAT[k]||k).join('＋')}）`).join(' / ');}
const range=(a,b,digits=3,scale=1)=>`${(a*scale).toFixed(digits)}–${(b*scale).toFixed(digits)}`;
export function elixirResultHTML(result,objective='expected_gain'){
  if(!result)return '';
  const ranks=result.rankings||{},plans=ranks[objective]||[];
  const cards=Object.entries(ELIXIR_OBJECTIVES).map(([key,title])=>{
    const p=ranks[key]?.[0];if(!p)return '';
    const value=key==='target_probability'?range(p.target_probability_lower,p.target_probability_upper,1,100)+'%':key==='target_gain'?range(p.target_gain_lower,p.target_gain_upper)+' 分':key==='probability'?range(p.probability_lower,p.probability_upper,1,100)+'%':key==='efficiency'?(p.expected_gain_lower/p.cost).toFixed(3)+' 分/霜':range(p.expected_gain_lower,p.expected_gain_upper)+' 分';
    return `<article class="panel elixir-card ${key===objective?'is-selected':''}" data-objective="${key}"><span class="tag">${title}</span><h3>${esc(elixirActionName(p))}</h3><div class="score">${value}</div><p>${p.cost} 个霜 · ${p.definitions} 次定制${p.method==='sampled_fixed_pair'?' · 固定双件候选':''}</p></article>`;
  }).join('');
  const details=plans.length?`<details class="panel comparison-panel"><summary>查看候选明细 · ${ELIXIR_OBJECTIVES[objective]}</summary><div class="table-wrap"><table><thead><tr><th>选择</th><th>霜 / 次数</th><th>提升概率</th><th>平均提升</th><th>每霜提升</th><th>计算方式</th><th>达标概率 / 目标内收益</th></tr></thead><tbody>${plans.map(p=>`<tr><td>${esc(elixirActionName(p))}</td><td>${p.cost} / ${p.definitions}</td><td>${range(p.probability_lower,p.probability_upper,2,100)}%</td><td>${range(p.expected_gain_lower,p.expected_gain_upper,4)}</td><td>${(p.expected_gain_lower/p.cost).toFixed(4)}</td><td>${p.method==='enumerated'?'离散枚举':`20万组双件模拟<br><small>平均提升95%半宽 ±${p.metrics.lo.expected_gain_95_halfwidth.toFixed(4)}</small>`}</td><td>${p.target_gain_lower==null?'未设置目标':range(p.target_probability_lower,p.target_probability_upper,1,100)+'%<br>'+range(p.target_gain_lower,p.target_gain_upper)+' 分'}</td></tr>`).join('')}</tbody></table></div></details>`:'';
  const c=result.configuration||{};
  return `<article class="panel"><h2>${esc(result.character)} · ${esc(result.set_label)}</h2><p class="small muted">${esc(reportCaption(result,true))}</p><div class="elixir-meta"><span>基准 ${range(...result.baseline,4)} 分</span><span>预算 ${result.options.budget} 个霜</span><span>剩余 ${result.remaining} 次</span><span>最低提升 ${result.options.minimum_gain} 分</span><span>定制四词条 1/3</span><span>保留高优先级装备 ${result.reserved_count} 件</span></div><p class="small muted">目标 ${c.target_score??'未设置'} 分 · 暴击率计分上限 ${c.crit_cap}% · ${c.equipment==='borrow'?'允许借用':'不借用'} · ${c.allocation==='priority'?'按配置优先级与场景':'独立优化当前角色'}。分数单位为平均词条，不是伤害百分比。</p>${result.message?`<p class="warning">${esc(result.message)}</p>`:''}</article><div class="elixir-cards">${cards}</div>${details}${resourceComparisonHTML(result.resource_comparison)}<details class="panel note-panel"><summary>计算范围与结果说明</summary><p>${esc(result.scope)}</p><p>结果使用本次保存的配置与库存；修改预算、次数或角色规则后请重新计算。做完第一件后，应更新库存再推荐第二件。单次区间来自库存显示取整；双件另有模拟误差，区间不包含所有机制参数的不确定性。</p></details>`;
}
function renderElixirResult(result){lastElixir=result;$('elixir-results').className='';$('elixir-results').innerHTML=elixirResultHTML(result,elixirOptions().objective);$('elixir-export').disabled=profile().set_requirement==='2+2';}
function resourceComparisonHTML(c){
  if(!c)return '';
  const rows=[...c.elixir.map(a=>({a,resource:'霜',name:elixirActionName(a)})),...c.dust.map(a=>({a,resource:'尘',name:`${a.name} · ${a.selected.map(k=>STAT[k]||k).join('＋')}`}))];
  return `<article class="panel"><h2>换胚还是重塑 · 单次机会对照</h2><p class="small muted">${esc(c.note)} · 尘预算 ${c.dust_options.budget} · 进度 ${c.dust_options.points}/6 · 已触发高阶 ${c.dust_options.phase} 次</p><div class="table-wrap"><table><thead><tr><th>选择</th><th>材料</th><th>提升概率</th><th>平均提升</th><th>达标概率 / 目标内收益</th></tr></thead><tbody>${rows.map(({a,resource,name})=>`<tr><td>${esc(name)}</td><td>${a.cost} 个${resource}</td><td>${range(a.probability_lower,a.probability_upper,2,100)}%</td><td>${range(a.expected_gain_lower,a.expected_gain_upper,4)}</td><td>${a.target_gain_lower==null?'未设置目标':range(a.target_probability_lower,a.target_probability_upper,1,100)+'%<br>'+range(a.target_gain_lower,a.target_gain_upper)+' 分'}</td></tr>`).join('')}</tbody></table></div><p class="small muted">${c.deferred_count} 件重塑底子待核验。没有自动定制或重塑动作。</p></article>`;
}
async function launchElixir(){
  if(!validateForm($('elixir-form')))throw Error('请填写有效的预算与最低提升');
  if(elixirOptions().compare_dust){draft.dust??={budget:0,points:0,phase:0,objective:'efficiency',respect_priority:true,metadata:{}};draft.dust.respect_priority=elixirOptions().respect_priority;}
  const demand=draft.demands[active].id,config_id=await saveCurrent();
  await api('/api/jobs',{kind:'elixir',config_id,demand_id:demand,snapshot_id:$('snapshot').value});
  lastElixir=null;renderStamp='';$('elixir-export').disabled=true;$('elixir-results').innerHTML='<div class="panel"><p>正在根据所选库存计算…</p></div>';
  showPage('elixir');await refreshState();
}

export function serializeDraft(d,selected=0){
  const out=copy(d);if(out.mode==='single'){out.demands=[out.demands[selected]];out.scenarios=null;out.allocation='priority';}
  return out;
}
export function moveDemand(d,from,to){
  if(to<0||to>=d.demands.length)return from;
  const [item]=d.demands.splice(from,1);d.demands.splice(to,0,item);return to;
}
export function probabilityPercent(value){return Number(value)*100;}
export function importDraft(value){
  if(value.character&&value.main_stats&&value.weights){
    return {version:1,name:value.name||value.character+'培养计划',mode:'single',
      equipment:value.allowed_equipped_characters?.includes('*')?'borrow':'protected',allocation:'priority',
      demands:[{id:'imported-profile',profile:value}],scenarios:null};
  }
  return value;
}
function context(){return {config:draft,active_index:active,config_id:configId,ui:{fresh:$('fresh-scan').checked,snapshot_id:$('snapshot').value}};}
async function flushDraft(){
  if(!token||!draftClient)return;
  const sequence=draftSequence=Math.max(Date.now(),draftSequence+1);
  try{const r=await api('/api/draft',{client:draftClient,sequence,payload:context()});if(!r.ignored)$('save-state').textContent=`已自动保存到本地数据库 · v${r.revision}`;return !r.ignored;}
  catch(e){$('save-state').textContent='浏览器草稿已保存；数据库同步失败';return false;}
}
function persist(){contextTime=Date.now();try{localStorage.setItem(cacheKey('draft'),JSON.stringify(draft));localStorage.setItem(cacheKey('context'),JSON.stringify({...context(),updated:contextTime}));}catch{}$('save-state').textContent='草稿已保存，正在同步数据库…';clearTimeout(autosaveTimer);autosaveTimer=setTimeout(flushDraft,650);}
function changed(){persist();renderDemands();}
function notify(message,error=false){const el=$('toast');el.textContent=message;el.className=error?'error':'';el.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.hidden=true,error?7000:3500);}
async function api(path,body){const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Local-Token':token},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw Error(data.error||'本地服务请求失败');return data;}
function protect(fn){return async(...args)=>{try{return await fn(...args);}catch(e){notify(e.message,true);}};}
function validateForm(form){
  const invalid=form.querySelector(':invalid');
  if(invalid){
    const page=form.closest('.page');if(page&&!page.classList.contains('active'))showPage(page.id.slice(5));
    for(let parent=invalid.parentElement;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
  }
  return form.reportValidity();
}
function download(data,name){const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name.replace(/[\\/:*?"<>|]/g,'_')+'.json';a.click();URL.revokeObjectURL(url);}
function profile(){return draft.demands[active].profile;}
function showPage(name){
  if(!document.getElementById('page-'+name))name='inventory';
  const switched=!$('page-'+name).classList.contains('active');
  document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+name));
  document.querySelectorAll('.nav').forEach(n=>{const selected=n.dataset.page===name;n.classList.toggle('active',selected);if(selected)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');});
  const names={inventory:'库存导入',configure:'角色与预设',run:'运行与结果',elixir:'祝圣之霜',dust:'启圣之尘',planning:'长期规划',loadouts:'我的配装',engine:'识别与运行',guide:'使用指南',storage:'数据管理'};
  $('current-page-title').textContent=names[name]||name;
  document.title=(names[name]||name)+' · 圣遗物工坊';
  if(switched){
    document.documentElement.scrollTop=0;
    document.querySelector('.primary-nav .active')?.scrollIntoView?.({block:'nearest',inline:'nearest'});
  }
  if(name==='inventory')inventoryPanel?.render();if(name==='storage')storagePanel?.refresh();if(name==='elixir')renderElixirForm();if(name==='dust')dustUI?.form();if(name==='planning')dustUI?.strategy.form();
  window.history.replaceState(null,'','#'+name);
}
function makeDemand(p){return {id:'d-'+Math.random().toString(36).slice(2,10),profile:copy(p)};}
function renderDemands(){
  const multi=draft.mode==='multi';const entries=multi?draft.demands:[draft.demands[active]];
  $('demand-count').textContent=entries.length;$('demand-heading').textContent=multi?'需求优先级':'培养目标';
  $('priority-hint').textContent=multi?'从上到下依次优先。点选一个需求可单独调整阈值。':'每个需求有独立的套装和评分。';
  $('add-demand').hidden=!multi;$('scenario-area').hidden=!multi;$('allocation').disabled=!multi;
  $('mode-single').classList.toggle('selected',!multi);$('mode-multi').classList.toggle('selected',multi);
  $('mode-single').setAttribute('aria-pressed',String(!multi));$('mode-multi').setAttribute('aria-pressed',String(multi));
  $('mode-description').textContent=multi?'扫描一次，按优先级处理全部需求':'针对一个角色的一套配装';
  $('demand-list').innerHTML=entries.map(entry=>{const i=draft.demands.indexOf(entry),p=entry.profile;return `<div class="demand-card ${i===active?'active':''}" data-demand="${esc(entry.id)}" draggable="${multi}" tabindex="0" role="button" aria-label="编辑${esc(p.character)}"><div class="demand-top">${portrait(p.character,p.character_aliases)}<h3>${esc(p.character||'未命名角色')}</h3>${multi?`<span class="rank">${i+1}</span>`:''}</div><p>${esc(p.set_requirement==='2+2'?'2+2 · '+(p.set_pool||[]).map(k=>catalog.sets[k]).join(' / '):catalog.sets[p.set_key]||p.set_key)}</p><div class="demand-bottom"><span>强化 ${Number.isFinite(p.threshold)?+(p.threshold*100).toFixed(6)+'%':'待填写'} · 暴击 ≥${p.artifact_crit_rate_min??0}% / 计分 ${p.artifact_crit_rate_cap}% · 充能 ≥${p.artifact_energy_recharge_min??0}%</span>${multi?`<button class="icon-btn" data-move="-1" title="提高优先级" aria-label="提高优先级">↑</button><button class="icon-btn" data-move="1" title="降低优先级" aria-label="降低优先级">↓</button><button class="icon-btn" data-remove="1" title="删除需求" aria-label="删除需求">×</button>`:''}</div></div>`;}).join('');
}
function renderSetChoice() {
  const p=profile(), pairs=p.set_requirement==='2+2';
  const selected=pairs&&Array.isArray(p.set_pool)?p.set_pool:[];
  for(const [id,on] of [['set-four',!pairs],['set-pairs',pairs]]) {
    $(id).classList.toggle('selected',on);
    $(id).setAttribute('aria-pressed',String(on));
  }
  $('four-field').hidden=pairs;
  $('set-key').disabled=pairs;
  $('pairs-field').hidden=!pairs;
  $('set-search').disabled=!pairs;
  $('set-search').setCustomValidity(pairs&&selected.length<2?'请至少选择两个不同的套装':'');
  $('set-count').textContent='已选 '+selected.length+' 套';
  $('set-chips').innerHTML=selected.map(key=>
    `<button type="button" class="chip on" data-set-remove="${esc(key)}" aria-label="移除${esc(catalog.sets[key])}">${esc(catalog.sets[key])} <span aria-hidden="true">×</span></button>`).join('');
  $('set-hint').textContent=pairs?'从所选套装中任选两种，各至少 2 件。第五件不限，也可以穿成 3 件和 2 件。':'同一套装至少 4 件，第五件不限，也可以穿满 5 件。';
}
function togglePool(key) {
  const p=profile();
  if(p.set_requirement!=='2+2'||!catalog.sets[key])return;
  p.set_pool=p.set_pool.includes(key)?p.set_pool.filter(x=>x!==key):[...p.set_pool,key];
  renderSetChoice();changed();renderScenes();
}
function setMode(pairs) {
  const p=profile();
  p.set_requirement=pairs?'2+2':4;
  if(pairs&&!Array.isArray(p.set_pool))p.set_pool=p.set_key?[p.set_key]:[];
  renderSetChoice();changed();renderScenes();
}
function renderEditor(){
  const p=profile();renderIdentity(p);
  $('set-search').value='';
  renderSetChoice();
  $('character').value=p.character;$('profile-name').value=p.name;$('aliases').value=(p.character_aliases||[]).filter(a=>a!==p.character).join('，');$('set-key').value=p.set_key;
  $('threshold').value=+(p.threshold*100).toFixed(6);$('crit-cap').value=p.artifact_crit_rate_cap;$('crit-min').value=p.artifact_crit_rate_min??0;$('energy-min').value=p.artifact_energy_recharge_min??0;
  $('main-stats').innerHTML=['sands','goblet','circlet'].map(slot=>`<div class="main-card"><strong>${SLOT[slot]}</strong><div class="chips">${catalog.main_options[slot].map(key=>`<button type="button" class="chip ${p.main_stats[slot].includes(key)?'on':''}" data-slot="${slot}" data-stat="${key}" aria-pressed="${p.main_stats[slot].includes(key)}">${esc(STAT[key]||key)}</button>`).join('')}</div></div>`).join('');
  $('weights').innerHTML=WEIGHTS.map(key=>`<label class="weight-box"><span>${STAT[key]}</span><input required type="number" min="0" max="100" step="0.01" data-weight="${key}" aria-label="${STAT[key]}权重" value="${p.weights[key]??0}"><small>均值 ${catalog.means[key]}${key.endsWith('_')?'%':''}</small></label>`).join('');
}
function renderScenes(){
  $('custom-scenes').checked=draft.scenarios!==null;$('add-scene').hidden=draft.scenarios===null;
  $('scenes').innerHTML=(draft.scenarios||[]).map((s,i)=>`<div class="scene"><div class="scene-head"><input data-scene-name="${i}" aria-label="场景名称" value="${esc(s.name)}"><button class="icon-btn" data-remove-scene="${i}" aria-label="删除场景">×</button></div><div class="scene-checks">${draft.demands.map(d=>`<label class="check-line"><input type="checkbox" data-scene="${i}" data-id="${d.id}" ${s.demands.includes(d.id)?'checked':''}>${esc(choiceName(d,draft.demands,catalog.sets))}</label>`).join('')}</div></div>`).join('');
  $('auto-equip-after').checked=!!draft.auto_equip_after;
  $('equip-scene').hidden=!(draft.auto_equip_after&&draft.scenarios?.length>1&&draft.mode==='multi');
  $('equip-scene').innerHTML='<option value="">选择完成后穿戴的场景…</option>'+(draft.scenarios||[]).map((s,i)=>`<option value="${i}">${esc(s.name)}</option>`).join('');
  $('equip-scene').value=draft.equip_scene??'';
}
function renderDraft(){active=Math.min(active,draft.demands.length-1);$('config-name').value=draft.name;$('equipment').value=draft.equipment;$('allocation').value=draft.allocation;renderDemands();renderEditor();renderScenes();renderElixirForm();}
function renderPresetOptions(){
  $('template-select').innerHTML='<option value="">选择角色预设…</option><optgroup label="我的预设">'+(catalog.presets||[]).map(p=>`<option value="user:${esc(p.id)}">${esc(p.data.character)} · ${esc(p.data.name)}</option>`).join('')+'</optgroup><optgroup label="内置示例">'+catalog.profiles.map(p=>`<option value="${esc(p.id)}">${esc(p.data.name)}</option>`).join('')+'</optgroup>';
}
function renderCatalog(){
  const e=catalog.engines||{},bgi=e.backend==='bgi';
  $('execution-backend').value=e.backend||'goodscanner';$('bgi-root').value=e.bgi_root||'';
  $('engine-title').textContent=bgi?'BGI 负责识别与游戏操作':'统一执行器：GOODScanner';
  $('check-backend').textContent=bgi?'检查 BGI 连接':'检查 GOODScanner 连接';
  $('engine-connection-state').textContent=bgi?'连接状态：'+(e.bgi?.state==='ready'?'已连接':e.bgi?.state==='working'?'作业运行中':'未连接，请在 BGI 调度器运行 ArtifactWorkbenchBGI 配置组一次。'):'原执行后端已启用。';
  $('engine-limit').hidden=!bgi;
  $('engine-scan-note').textContent=bgi?'请使用简体中文和 1920×1080 窗口，先在 BGI 运行工坊连接脚本。':'按游戏内筛选读取圣遗物。支持简体中文和 16:9 游戏窗口，含 4K。';
  const snapshot=$('snapshot').value;
  $('snapshot').innerHTML=catalog.snapshots.length?catalog.snapshots.map(s=>`<option value="${s.id}">${s.date} · ${s.five_star} 件五星${s.engine==='GGScanner'?' · GG 精确导入':s.source==='import'?' · JSON 导入':s.derived?' · 记录快照':''}</option>`).join(''):'<option value="">请先导入或扫描库存</option>';
  if(catalog.snapshots.some(s=>s.id===snapshot))$('snapshot').value=snapshot;
  $('saved-configs').innerHTML='<option value="">打开已保存配置…</option>'+catalog.configs.map(c=>`<option value="${c.id}">${esc(c.name)} · ${c.count}需求</option>`).join('');
  renderLibrary();snapshotNote();renderElixirForm();renderPresetOptions();inventoryPanel?.render();
}
function snapshotNote(){const s=catalog.snapshots.find(s=>s.id===$('snapshot').value);$('snapshot-note').textContent=!s?'请先到“库存导入”页选择 JSON 或扫描库存。':s.ownership_stale?'此快照之后有换装记录，装备归属可能过期；不借用模式需重新扫描。':s.source==='import'?`已选 JSON 库存：${s.five_star} 件五星。结果仅针对文件内库存；缺少状态的信息会保留待核验。`:'可用于离线计算。若在任务外变更了库存，请重新导入或扫描。';$('snapshot-note').className='small '+(s?.ownership_stale?'warning':'muted');}
function renderLibrary(){
  $('loadout-list').innerHTML=catalog.loadouts.length?catalog.loadouts.map(l=>`<article class="panel loadout-card"><label class="check-line"><input type="checkbox" value="${esc(l.id)}" class="loadout-check">${portrait(l.character)}${esc(l.character)}<span class="tag">v${l.revision}</span></label><p class="small muted">${esc(loadoutCaption(l,catalog.sets))}</p>${l.items.map(a=>`<div class="loadout-item"><span>${SLOT[a.attributes.slot]}</span><span>${esc(a.name)}</span><small>+${a.attributes.level} · ${STAT[a.attributes.main]||a.attributes.main}</small></div>`).join('')}</article>`).join(''):'<div class="empty-state"><h3>还没有保存配装</h3><p>完成只计算后，点击“保存为本地配装”。</p></div>';
}
function itemTable(items){return `<div class="table-wrap"><table><thead><tr><th>部位</th><th>圣遗物</th><th>主属性</th><th>当前装备者（快照）</th></tr></thead><tbody>${items.map(a=>`<tr><td>${SLOT[a.slot]||'—'}</td><td>${esc(a.name||a.id)}${a.substats?`<br><small>${a.substats.map(s=>esc(STAT[s.key]||s.key)+' '+s.value).join(' · ')}</small>`:''}</td><td>${esc(STAT[a.main]||a.main||'—')}</td><td>${esc(a.equipped||'闲置')}</td></tr>`).join('')}</tbody></table></div>`;}
function renderResults(result,job){
  if(!result)return;
  latestResult=result;$('download-result').disabled=false;
  const host=$('results');
  document.querySelector('.result-heading h2').textContent=result.kind==='enhance-preview'?'强化候选':'配装结果';
  if(result.kind==='enhance-preview'){
    showCandidates(host,result,job.id,{slot:SLOT,stat:STAT,sets:catalog.sets,submit:submitAction,back:()=>$('return-config').click()});
    return;
  }
  if(result.review_needed){host.className='panel';host.textContent='重算后出现未确认的新目标，已暂停。点击「预览并继续」核对下一批候选。';return;}
  if(result.kind==='gg-import'&&result.status==='completed'){$('results').className='panel';$('results').textContent=`GG 精确导入完成，已保存 ${result.five_star} 件五星圣遗物，其中 ${result.full_roll_history} 件具备完整档位。`;return;}
  if(result.status==='stopped'){$('results').className='panel';$('results').textContent='任务已停止。已完成的记录保留，可回到库存导入或配置页面开始新任务。';return;}
  if(result.kind==='dust'){$('results').className='panel';$('results').textContent='启圣之尘建议已保存，请在“启圣之尘”页查看。';return;}
  if(['farm-forecast','dust-timing','resource-plan'].includes(result.kind)){$('results').className='panel';$('results').innerHTML='<button class="text-action" data-go="planning" data-plan-link="'+result.kind+'">查看长期规划结果 →</button>';return;}
  if(result.kind==='elixir'){renderElixirResult(result);$('results').className='panel';$('results').textContent='祝圣之霜建议已保存，请在“祝圣之霜”页查看。';return;}
  if(result.backend==='BGI'&&result.health){$('results').className='panel';$('results').textContent='BGI 已连接，版本 '+result.health.version+'。本次没有游戏输入。';return;}
  if(result.backend==='GOODScanner'&&result.health){$('results').className='panel';$('results').textContent=`GOODScanner 已连接 · ${result.health.gameAlive?'检测到游戏窗口':'游戏未运行（连接检查仍有效）'} · 本次没有游戏输入。`;return;}
  const rows=result.demands;
  let html='';
  if(rows){html=rows.map(r=>`<article class="panel result-card"><div class="panel-heading">${portrait(r.character)}<div><h2>${esc(resultHeading(r,catalog.sets))}</h2><p class="small muted">${esc([r.status==='ready'?'完整配装':r.status==='bootstrap'?'建立起始套装':'暂无可行组合',usageName(r.name,resultHeading(r,catalog.sets))].filter(Boolean).join(' · '))}</p></div><div class="score">${r.score==null?'—':r.score.toFixed(4)} <small>分</small></div></div><div class="result-meta">${r.threshold!=null?`<span>强化阈值 ${+(r.threshold*100).toFixed(6)}%</span>`:""}<span>达标候选 ${r.eligible_count??0}</span>${r.artifact_crit_rate_total!=null?`<span>圣遗物暴击 ${r.artifact_crit_rate_total.toFixed(1)}% / ≥${r.artifact_crit_rate_min??0}%</span>`:""}${r.artifact_energy_recharge_total!=null?`<span>额外充能 ${r.artifact_energy_recharge_total.toFixed(1)}% / ≥${r.artifact_energy_recharge_min??0}%</span>`:""}<span>暂缓候选 ${r.deferred_count??0}</span><span>独立上限 ${r.independent_score?.toFixed(4)??'—'}</span>${r.gain!=null?`<span>变化 ${r.gain>=0?'+':''}${r.gain.toFixed(4)}</span>`:''}</div>${r.bootstrap?`<p class="notice">起始套装预计得分 ${r.bootstrap.expected_score_lower_model.toFixed(3)}；全部下限达标概率估计 ${(r.bootstrap.feasibility_probability_estimate*100).toFixed(1)}%。${r.bootstrap.samples} 次模拟，${r.bootstrap.search_limited?'已达搜索上限，仅为当前找到的最佳方案':'已完成采样目标的组合搜索'}。先培养这套起点，形成满级基准后再使用概率阈值。</p>`:''}${itemTable(r.items||[])}</article>`).join('');
    if(result.transfers?.length)html+=`<div class="panel"><h3>让装关系</h3>${result.transfers.map(t=>`<p class="small">${esc(t.from_character)}${t.outside_list?'（名单外）':''} → ${esc(t.to_demand)}：${esc(t.name)}</p>`).join('')}</div>`;
    if(result.conflicts?.length)html+=`<p class="warning">${result.conflicts.length} 件装备存在同时使用冲突。</p>`;
  }
  if(result.scores){html+=`<article class="panel"><h2>强化前后</h2><div class="table-wrap"><table class="score-table"><thead><tr><th>模式</th><th>起点</th><th>当前</th><th>提升</th></tr></thead><tbody>${Object.entries(result.scores).map(([k,s])=>`<tr><td>${k==='borrow'?'允许借用':'不借用'}</td><td>${s.before?.toFixed(4)??'—'}</td><td>${s.after?.toFixed(4)??'—'}</td><td>${s.gain?.toFixed(4)??'—'}</td></tr>`).join('')}</tbody></table></div><p class="small muted">达标候选 ${result.remaining_count??0} · 暂缓候选 ${result.deferred_count??0} · 强化确认 ${result.confirmations??0} 次</p></article>`;
  }else if(result.scan_directory){html='<div class="panel"><h2>扫描完成</h2><p class="muted">库存已保存，可以回到配置页预览或复用本次扫描。</p></div>';
  }else if(result.error&&!html){html=`<div class="panel"><h2>需要处理</h2><p class="warning">${esc(result.error)}</p></div>`;}
  if(result.error&&!html.includes('需要处理'))html+=`<article class="panel"><h2>需要处理</h2><p class="warning">${esc(result.error)}</p></article>`;
  if(result.review_items?.length)html+=`<article class="panel"><h2>暂缓的候选与未配齐的需求</h2><p class="small muted">这不是“强化结果待核对”：以下项目没有被强制强化，也不阻止已可行配装的穿戴。</p>${result.review_items.map(r=>`<div class="result-card"><h3>${esc(r.demand? r.demand+' · ':'')}${esc(r.name)}${r.level!=null?' · +'+r.level:''}</h3><p>${esc(r.reason)}</p>${r.probability_lower!=null?`<p>提升概率 ${(r.probability_lower*100).toFixed(2)}%–${(r.probability_upper*100).toFixed(2)}%${r.threshold!=null?' · 阈值 '+(r.threshold*100).toFixed(2)+'%':''}</p>`:''}<p class="small muted">${esc(r.suggestion)}</p></div>`).join('')}<div class="button-row"><button class="btn" data-go="configure">调整角色配置</button><button class="btn" data-go="inventory">更新库存</button></div></article>`;
  if(result.equipment?.length)html+=result.equipment.map(r=>`<article class="panel result-card"><h2>${esc(r.character)} · 穿戴核验</h2><p class="small muted">已核验 ${r.verified_slots}/5 部位 · 实际变更 ${r.changed} 件</p>${r.items.map(a=>`<p class="small">${SLOT[a.slot]} · ${esc(a.name)} · ${a.status==='equipped'?'已穿戴':'原本正确'}</p>`).join('')}</article>`).join('');
  if(html){$('results').className='';$('results').innerHTML=(result.snapshot?.ownership_stale?'<div class="panel note-panel"><p class="warning">这是历史快照计算结果。快照之后发生过换装，表中的装备者与让装关系可能已变化；不借用规划需要新的归属数据。</p></div>':'')+html;}
  if(result.wear&&!result.error&&['completed','deferred'].includes(job?.status))wearControls(host,result.wear,job.id,submitAction);
}
function detailFromLogs(logs){for(let i=logs.length-1;i>=0;i--){try{const x=JSON.parse(logs[i]);if(x.message)return x.message;if(x.phase==='good_enhancement'&&x.stage==='open'&&x.target_set)return `正在定位${x.off_piece?'散件候选':'目标圣遗物'}：${x.target_set} · ${x.target_name||''}。${x.off_piece?'这件可来自其他套装，最终配装仍须满足目标套装约束。':''}`;if(x.phase==='good_enhancement')return ({open:'正在定位并核实圣遗物…',step:'正在阶段放入并核验素材…',reconcile:'正在核对上次强化结果…',leave:'正在保存结果并返回背包…'}[x.stage]||'正在核实游戏画面…');if(x.phase==='dust')return `启圣之尘：已分析 ${x.done}/${x.total} 件，不操作游戏。`;if(x.phase==='elixir')return `祝圣之霜：已枚举 ${x.done}/${x.total} 种选择，不操作游戏。`;if(x.phase==='elixir_pairs')return '正在比较两次定制的固定候选方案，不操作游戏。';if(x.level!==undefined&&x.probability_before!==undefined)return x.probability_before==null?`正在建立起始套装：当前 +${x.level}。`:`当前 +${x.level}，上一步提升概率 ${(x.probability_before*100).toFixed(2)}%。`;if(x.eligible!==undefined)return `库存重算：${x.eligible} 件候选达到概率阈值。`;if(x.phase==='equipping_final_builds')return '强化已结束，正在按优先级穿戴最终配装。';if(x.stopped)return '单件决策已结束，正在更新库存并重算下一件。';if(x.phase==='planning')return `正在为 ${x.demands} 个需求计算配装与强化概率，本阶段不操作游戏。`;if(x.phase==='bgi_equipment')return `BGI · ${x.character||''} · ${x.stage==='equipment'?'穿戴核验':'定位目标'} ${x.completed??x.checked??0}/${x.total||'…'}`;if(x.phase==='scanning'&&x.backend==='BGI')return `BGI 已检查 ${x.visited??x.completed??0} 件，读到 ${x.accepted??0} 件五星；按可见列表末尾结束。`;if(x.phase==='scanning')return x.scope==='current'?`正在扫描当前筛选：已检查 ${x.completed??0} 件，总数将在到达列表末尾后确定。`:x.backend==='GOODScanner'?`GOODScanner 正在扫描全库：${x.completed??0} / ${x.total||'读取中'}。`:'正在扫描库存…';if(x.phase==='good_equipment')return `GOODScanner · ${x.stage==='preflight'?'核验五件是否存在':x.stage==='verify'?'复核属性和归属':'执行穿戴'} · ${x.completed??0}/${x.total||5}`;if(x.phase==='enhancing'&&x.demand)return `正在培养 ${x.character||""} · ${x.candidate?.name||"圣遗物"}${x.candidate?.bootstrap?" · 建立起始套装":x.threshold!=null?` · 强化阈值 ${+(x.threshold*100).toFixed(6)}%`:""}。`;if(x.scan_finished)return '扫描完成，正在计算最优配装。';if(x.preflight)return `换装预检：${x.preflight}`;if(x.slot&&x.status)return `部位 ${SLOT[x.slot]}：${x.status==='equipped'?'穿戴已核验':'原本正确，跳过'}`;}catch{}}return '本地脚本正在处理，请保持游戏界面可用。';}
let exiting=false;
function installExit(){
  const dialog=$('exit-dialog'),cancel=$('exit-cancel'),confirm=$('exit-confirm');
  const message=$('exit-message'),title=$('exit-title');
  $('exit-workbench').onclick=()=>{
    if(exiting)return;
    title.textContent=busy?'停止任务并退出工坊？':'退出圣遗物工坊？';
    message.textContent=(busy?'当前任务会中断，已保存的进度和待核对记录会保留。':'')+
      '将关闭本地服务和本次工坊的扫描后台。只关闭浏览器标签页会让工坊继续运行。';
    dialog.showModal();
  };
  cancel.onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(exiting)e.preventDefault();};
  confirm.onclick=async()=>{
    if(exiting)return;
    exiting=true;
    cancel.disabled=confirm.disabled=true;
    clearTimeout(autosaveTimer);
    try{
      const saved=await flushDraft();
      if(saved===false&&!window.confirm('草稿未能同步到本地数据库。仍要退出吗？')){
        exiting=false;cancel.disabled=confirm.disabled=false;return;
      }
      const response=await api('/api/exit',{confirm:true});
      if(!response.exiting)throw Error('未能提交退出请求。');
    }catch(e){
      exiting=false;cancel.disabled=confirm.disabled=false;
      message.textContent='未能确认退出，请查看系统托盘。'+e.message;
      return;
    }
    nextScan=null;
    clearInterval(window.__pollTimer);
    cancel.hidden=confirm.hidden=true;
    title.textContent='正在退出工坊';
    message.textContent='正在释放扫描后台、快捷键和本地服务…';
    for(let i=0;i<60;i++){
      await new Promise(resolve=>setTimeout(resolve,250));
      try{
        if((await api('/api/health')).closing)continue;
      }catch{}
      title.textContent='本地服务已断开';
      message.textContent='可以关闭此标签页。再次使用时请打开 ArtifactWorkbench.exe。';
      $('connection').textContent='已断开';
      $('connection-dot').className='';
      return;
    }
    title.textContent='退出尚未确认';
    message.textContent='请检查系统托盘或任务管理器。';
  };
}
async function refreshState(){
  if(exiting)return;
  try{const state=await api('/api/state');if(exiting)return;busy=state.busy;await inventoryPanel?.state(state);dustUI?.state(state);if(state.hotkey?.last_stop_requested>lastEmergencyAt){lastEmergencyAt=state.hotkey.last_stop_requested;notify('已紧急中断当前任务；未确认记录已保留');}$('hotkey-status').textContent=[state.hotkey?.win_registered?'Win键：有任务时中断，保留系统功能':'',state.hotkey?.registered?state.hotkey.shortcut+'：全局紧急中断':'',state.hotkey?.error||''].filter(Boolean).join(' · ')||'全局快捷键未启用；可使用紧急中断按钮';
    if(state.timings?.length)$('timings').innerHTML=`<table><thead><tr><th>读取类型</th><th>次数</th><th>平均</th><th>P90</th></tr></thead><tbody>${state.timings.map(t=>`<tr><td>${esc(t.name)}</td><td>${t.count}</td><td>${t.average_ms} ms</td><td>${t.p90_ms} ms</td></tr>`).join('')}</tbody></table>`;
    document.body.classList.toggle('task-running',Boolean(busy));
    $('run-hotkeys').textContent=$('hotkey-status').textContent;
    $('connection-dot').className='online';$('connection').textContent=busy?'本地任务运行中':'本地服务已连接';
    for(const id of ['scan-only','preview','start','equip-loadouts','elixir-calculate'])$(id).disabled=busy;
    if(catalog.engines?.enhancement_available===false)$('start').disabled=true;
    if(profile().set_requirement==='2+2')$('elixir-calculate').disabled=true;
    $('save-engine').disabled=busy;
    window.__unfinishedBatch=!!state.unfinished_batch;$('return-config').disabled=busy;$('reconciliation-notice').hidden=!state.needs_reconciliation;
    window.__needsReconciliation=state.needs_reconciliation;$('resume').textContent=state.needs_reconciliation?'核对上次结果':'预览并继续';$('resume').disabled=busy||!(state.can_resume||state.needs_reconciliation);$('stop').disabled=!(state.can_stop??(busy||state.unfinished_batch));
    $('equipment-recovery').hidden=!state.equipment_recovery;$('retry-equip').disabled=busy||!!state.needs_reconciliation||!!state.unfinished_batch;$('retry-equip-borrow').disabled=busy;
    if(state.equipment_recovery)$('equipment-recovery-detail').textContent=(state.equipment_recovery.characters||[]).join('、')+'。'+state.equipment_recovery.hint;
    const job=state.job;activeElixirJob=busy&&job?.kind==='elixir'?job.id:null;$('elixir-stop').hidden=!activeElixirJob;if(!job)return;
    document.querySelector('.steps').hidden=['elixir','dust','farm-forecast','dust-timing','resource-plan'].includes(job.kind);
    if(job.kind==='elixir'){
      let detail='正在读取库存并计算基准配装…';
      for(const line of [...job.logs].reverse()){try{const x=JSON.parse(line);if(x.phase==='longterm'){detail=`长期对照：已模拟 ${x.done}/${x.total} 条未来路径`;break;}if(x.phase==='elixir'){detail=`${x.character}：已枚举 ${x.done}/${x.total} 种单次选择`;break;}if(x.phase==='elixir_pairs'){detail='正在联合比较两次定制候选…';break;}}catch{}}
      $('elixir-status').textContent=job.status==='running'?detail:job.status==='completed'?'建议已计算并保存，可切换优先目标查看。':job.status==='stopped'?'本次计算已停止，设置已保留。':job.result?.error||'计算失败，请查看运行日志。';
    }
    const labels={running:'任务正在运行',completed:'任务完成',deferred:'强化已结束，部分候选暂缓',failed:'任务已停止，需要处理',stopped:'本轮已结束，进度已保存'};
    const kind={'enhance-preview':'强化预览','gg-import':'GG 精确导入',preview:'离线配装计算',scan:'扫描库存',reconcile:'核对上次结果',start:'序贯强化',resume:'继续强化',equip:'独立穿戴','retry-equip':'恢复穿戴',elixir:'祝圣之霜建议',dust:'启圣之尘建议','farm-forecast':'自然刷取预测','dust-timing':'单次用尘时机','resource-plan':'霜尘联合规划'};
    $('run-title').textContent=state.stopping?'正在停止输入并退出后台':labels[job.status]||job.status;$('run-dot').className='status-dot '+job.status;
    const sec=Math.floor(((job.finished||Date.now()/1000)-job.started));$('elapsed').textContent=`${kind[job.kind]} · ${Math.floor(sec/60)}分${sec%60}秒`;
    $('run-detail').textContent=job.status==='running'?detailFromLogs(job.logs):job.status==='failed'?(job.result?.error||'请展开日志查看原因。未确认的操作不会自动重复提交。'):job.status==='deferred'?'达标候选已处理完。暂缓原因和处理建议见下方明细，不需要强行确认。':job.status==='stopped'?'可以开始其他任务，也可以选择继续上次进度。':'结果与记录已保存到本机。';
    if(job.kind==='enhance-preview'&&job.status==='completed'){
      $('run-title').textContent='预览完成，尚未执行强化';
      $('run-detail').textContent='核对候选，移出不想培养的圣遗物。只有点击确认才会执行。';
    }
    if(job.result?.review_needed){$('run-title').textContent='发现新候选，已暂停';$('run-detail').textContent='请选择「预览并继续」，已确认的强化进度会保留。';}
    if(state.stopping)$('run-detail').textContent='正在确认工作进程和游戏后台退出。完成后可以导入库存或开始新任务。';
    else if(state.stop_error)$('run-detail').textContent='停止未完成：'+state.stop_error;
    else if(job.status==='stopped')$('run-detail').textContent=state.equipment_recovery?'强化进度已保留，可使用下方入口恢复穿戴。':state.can_resume?'已停止，可以继续上次强化或开始其他任务。':job.kind==='scan'?'已停止。扫描不能续扫，请回到“库存导入”重新扫描或导入 JSON。':'本轮已结束，已完成的进度保留；可以开始其他任务。';
    if(!busy&&!state.stop_error&&state.needs_reconciliation&&['start','resume','reconcile'].includes(job.kind))$('run-detail').textContent='本次任务已停止，上次强化结果仍待核对。可返回配置重新计算，或重新扫描 / 导入库存；自动强化与穿戴暂不可用。';
    $('run-progress').hidden=!busy;$('logs').textContent=job.logs.join('\n')||'等待脚本输出…';
    $('save-loadouts').disabled=busy||!job.result?.demands||!['completed','deferred'].includes(job.status);
    const stamp=job.id+job.status+JSON.stringify(job.result);if(stamp!==renderStamp){renderStamp=stamp;renderResults(job.kind==='elixir'&&job.result?.kind==='elixir'?{...job.result,calculated_at:job.finished}:job.result,job);}
    if(!busy&&window.__lastBusy){catalog=await api('/api/catalog');renderCatalog();if(job.kind==='scan'&&job.result?.snapshot_id){$('snapshot').value=job.result.snapshot_id;$('fresh-scan').checked=false;snapshotNote();inventoryPanel?.render();persist();}}
    window.__lastBusy=busy;
    if(nextScan && nextScan.id===job.id && !busy){
      const pending=nextScan;nextScan=null;
      if(job.status==='completed'&&job.result?.snapshot_id){
        $('fresh-scan').checked=false;
        await submitAction({kind:'enhance-preview',mode:'start',config_id:pending.config,snapshot_id:job.result.snapshot_id});
      }
    }
  }catch(e){$('connection-dot').className='';$('connection').textContent='本地服务未连接';}
}
async function saveCurrent(){if(!validateForm($('profile-form')))throw Error('请补全有效的数字与角色配置');const result=await api('/api/config',{id:configId,config:serializeDraft(draft,active)});configId=result.id;persist();$('save-state').textContent='已保存到本地数据库';if(result.recovered_missing)notify('原配置记录不存在，已将当前表单保存为新配置');return result.id;}
let nextScan=null, submitting=false, submittedDraft='';
const actionContext=()=>JSON.stringify([configId,$('snapshot').value,serializeDraft(draft,active)]);
async function submitAction(data,afterScan=null){
  if(submitting||exiting)return;
  submitting=true;
  try{
    if((data.kind==='start'||data.result_job||data.previous)&&submittedDraft&&submittedDraft!==actionContext()){
      throw Error('当前配置或库存选择已更改，请重新计算。');
    }
    const reply=await api('/api/jobs',data);
    nextScan=afterScan?{id:reply.id,config:afterScan}:null;
    submittedDraft=actionContext();
    renderStamp='';latestResult=null;
    $('download-result').disabled=true;
    $('results').className='empty-state';
    $('results').innerHTML='<h3>正在准备本次任务</h3><p>正在读取库存，请稍候。</p>';
    showPage('run');
  }catch(e){notify(e.message,true);return;}
  finally{submitting=false;}
  await refreshState();
}
async function launch(kind,scope="current"){
  const fresh=kind==='start'&&$('fresh-scan').checked;
  if(['preview','equip','start'].includes(kind)&&!fresh&&!$('snapshot').value){showPage('inventory');throw Error('请先导入或扫描库存');}
  const data={kind};if(['start','preview'].includes(kind))data.config_id=await saveCurrent();
  if(fresh)return submitAction({kind:'scan',scope:'current'},data.config_id);
  if(['start','preview','equip'].includes(kind))data.snapshot_id=$('snapshot').value;
  if(kind==='start'||kind==='resume'){data.kind='enhance-preview';data.mode=kind;}
  if(kind==='scan')data.scope=scope;
  if(kind==='retry-equip'){data.allow_borrow=$('retry-equip-borrow').checked;$('retry-equip-borrow').checked=false;}
  if(kind==='equip')data.ids=[...document.querySelectorAll('.loadout-check:checked')].map(x=>x.value);
  await submitAction(data);
}
function events(){
  installExit();
  installPickers({
    characters:()=>[...new Set([...(catalog.characters||[]),...catalog.profiles.map(p=>p.data.character),
      ...(catalog.presets||[]).map(p=>p.data.character),...draft.demands.filter((_,i)=>i!==active).map(d=>d.profile.character)])]
      .filter(Boolean).sort((a,b)=>a.localeCompare(b,'zh-CN')),
    sets:()=>catalog.sets,pool:()=>profile().set_pool||[],toggle:togglePool,
  });
  $('set-four').onclick=()=>setMode(false);
  $('set-pairs').onclick=()=>setMode(true);
  $('set-chips').onclick=e=>{const b=e.target.closest('[data-set-remove]');if(b)togglePool(b.dataset.setRemove);};
  document.addEventListener('click',e=>{const link=e.target.closest('[data-go]');if(!link)return;e.preventDefault();showPage(link.dataset.go);if(link.dataset.planLink)dustUI?.strategy.setMode(link.dataset.planLink);if(link.dataset.anchor)document.getElementById(link.dataset.anchor)?.scrollIntoView?.({block:'start',behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches?'auto':'smooth'});});
  document.querySelectorAll('.nav').forEach(b=>b.addEventListener('click',()=>showPage(b.dataset.page)));
  $('elixir-target').onchange=e=>{active=draft.demands.findIndex(d=>d.id===e.target.value);renderDraft();persist();};
  $('elixir-goal').oninput=e=>{profile().resource_target_score=e.target.value===''?null:e.target.valueAsNumber;persist();};
  $('elixir-compare').onchange=e=>{elixirOptions().compare_dust=e.target.checked;persist();};
  $('elixir-budget').oninput=e=>{elixirOptions().budget=e.target.valueAsNumber;persist();};
  $('elixir-minimum').oninput=e=>{elixirOptions().minimum_gain=e.target.valueAsNumber;persist();};
  $('elixir-quota').onchange=e=>{elixirOptions().remaining_by_set[profile().set_key]=Number(e.target.value);persist();};
  $('elixir-objective').onchange=e=>{elixirOptions().objective=e.target.value;persist();if(lastElixir)renderElixirResult(lastElixir);};
  $('elixir-priority').onchange=e=>{elixirOptions().respect_priority=e.target.checked;persist();};
  $('elixir-snapshot').onchange=e=>{$('snapshot').value=e.target.value;snapshotNote();renderElixirForm();persist();};
  $('elixir-edit').onclick=()=>showPage('configure');
  $('elixir-save').onclick=protect(async()=>{if(!validateForm($('elixir-form')))throw Error('请填写有效的定制参数');await saveCurrent();notify('定制设置已保存到本地数据库');});
  $('elixir-calculate').onclick=protect(launchElixir);
  $('elixir-export').onclick=()=>lastElixir&&download(lastElixir,'祝圣之霜建议-'+lastElixir.character);
  $('elixir-stop').onclick=protect(async()=>{if(activeElixirJob)await api('/api/stop',{job_id:activeElixirJob,kind:'elixir'});await refreshState();});
  $('mode-single').onclick=()=>{draft.mode='single';changed();renderDraft();};$('mode-multi').onclick=()=>{draft.mode='multi';changed();renderDraft();};
  $('config-name').oninput=e=>{draft.name=e.target.value;changed();};
  $('character').oninput=e=>{profile().character=e.target.value;profile().character_aliases=[e.target.value];$('aliases').value='';renderIdentity(profile());changed();};
  $('profile-name').oninput=e=>{profile().name=e.target.value;changed();};$('aliases').oninput=e=>{profile().character_aliases=[profile().character,...e.target.value.split(/[,，、]/).map(x=>x.trim()).filter(Boolean)];changed();};
  $('set-key').onchange=e=>{profile().set_key=e.target.value;profile().set_label=catalog.sets[e.target.value];changed();renderScenes();};
  $('save-engine').onclick=protect(async()=>{await api('/api/engine',{backend:$('execution-backend').value,bgi_root:$('bgi-root').value||undefined});catalog=await api('/api/catalog');renderCatalog();notify('执行后端已保存；BGI 模式请先运行连接脚本');});
  $('threshold').oninput=e=>{profile().threshold=e.target.valueAsNumber/100;changed();};$('crit-cap').oninput=e=>{profile().artifact_crit_rate_cap=e.target.valueAsNumber;changed();};$('crit-min').oninput=e=>{profile().artifact_crit_rate_min=e.target.valueAsNumber;changed();};$('energy-min').oninput=e=>{profile().artifact_energy_recharge_min=e.target.valueAsNumber;changed();};
  $('weights').oninput=e=>{if(e.target.dataset.weight){profile().weights[e.target.dataset.weight]=e.target.valueAsNumber;changed();}};
  $('main-stats').onclick=e=>{const b=e.target.closest('[data-stat]');if(!b)return;const values=profile().main_stats[b.dataset.slot],i=values.indexOf(b.dataset.stat);if(i<0)values.push(b.dataset.stat);else values.splice(i,1);changed();renderEditor();};
  $('equipment').onchange=e=>{draft.equipment=e.target.value;changed();};$('allocation').onchange=e=>{draft.allocation=e.target.value;changed();};
  $('template-select').onchange=e=>{const id=e.target.value;const custom=id.startsWith('user:');const template=(custom?(catalog.presets||[]):catalog.profiles).find(t=>t.id===(custom?id.slice(5):id));if(template){selectedPreset=custom?template.id:null;draft.demands[active].profile=copy(template.data);changed();renderDraft();$('delete-preset').disabled=!selectedPreset;$('preset-note').textContent=custom?'已套用本地预设；修改后保存会更新同角色、同用途的预设。':'内置示例仅作起点，请核对当前养成下的权重与暴击率上限。';}e.target.value='';};
  $('save-preset').onclick=protect(async()=>{if(!validateForm($('profile-form')))throw Error('请先补全角色评分');const r=await api('/api/presets',{action:'save',profile:profile()});selectedPreset=r.id;catalog=await api('/api/catalog');renderPresetOptions();$('delete-preset').disabled=false;notify('角色预设已保存到本地数据库');});
  $('delete-preset').onclick=protect(async()=>{if(!selectedPreset||!window.confirm('删除所选自定义预设？当前培养配置保留。'))return;await api('/api/presets',{action:'delete',id:selectedPreset});selectedPreset=null;catalog=await api('/api/catalog');renderPresetOptions();$('delete-preset').disabled=true;notify('预设已删除');});
  $('add-demand').onclick=()=>{if(draft.demands.length>=40)return notify('最多40个需求',true);draft.demands.push(makeDemand(profile()));active=draft.demands.length-1;profile().name+=' · 新用途';if(draft.scenarios)draft.scenarios[0]?.demands.push(draft.demands[active].id);changed();renderDraft();};
  $('demand-list').onclick=e=>{const card=e.target.closest('[data-demand]');if(!card)return;const i=draft.demands.findIndex(d=>d.id===card.dataset.demand);if(e.target.dataset.move){active=moveDemand(draft,i,i+Number(e.target.dataset.move));changed();}else if(e.target.dataset.remove){if(draft.demands.length===1)return;const [removed]=draft.demands.splice(i,1);draft.scenarios?.forEach(s=>s.demands=s.demands.filter(id=>id!==removed.id));active=Math.min(i,draft.demands.length-1);changed();}else active=i;renderDraft();};
  $('demand-list').onkeydown=e=>{if(e.key==='Enter'&&e.target.dataset.demand)e.target.click();};
  $('demand-list').ondragstart=e=>{dragId=e.target.closest('[data-demand]')?.dataset.demand;};$('demand-list').ondragover=e=>e.preventDefault();
  $('demand-list').ondrop=e=>{e.preventDefault();const target=e.target.closest('[data-demand]')?.dataset.demand;if(!target||!dragId)return;active=moveDemand(draft,draft.demands.findIndex(d=>d.id===dragId),draft.demands.findIndex(d=>d.id===target));changed();renderDraft();};
  $('custom-scenes').onchange=e=>{draft.scenarios=e.target.checked?[{name:'全部同时备齐',demands:draft.demands.map(d=>d.id)}]:null;changed();renderScenes();};
  $('add-scene').onclick=()=>{draft.scenarios.push({name:'场景 '+(draft.scenarios.length+1),demands:[]});changed();renderScenes();};
  $('scenes').oninput=e=>{if(e.target.dataset.sceneName!==undefined){draft.scenarios[+e.target.dataset.sceneName].name=e.target.value;changed();}};
  $('scenes').onchange=e=>{if(e.target.dataset.scene===undefined)return;const s=draft.scenarios[+e.target.dataset.scene],id=e.target.dataset.id;if(e.target.checked)s.demands.push(id);else s.demands=s.demands.filter(x=>x!==id);changed();};
  $('scenes').onclick=e=>{if(e.target.dataset.removeScene!==undefined){draft.scenarios.splice(+e.target.dataset.removeScene,1);changed();renderScenes();}};
  $('snapshot').onchange=()=>{snapshotNote();renderElixirForm();inventoryPanel?.render();persist();};$('fresh-scan').onchange=persist;
  $('auto-equip-after').onchange=e=>{draft.auto_equip_after=e.target.checked;changed();renderScenes();};
  $('equip-scene').onchange=e=>{draft.equip_scene=e.target.value===''?null:Number(e.target.value);changed();};
  $('save-config').onclick=protect(async()=>{await saveCurrent();catalog=await api('/api/catalog');renderCatalog();notify('配置已保存');});
  $('save-as').onclick=protect(async()=>{configId=null;await saveCurrent();persist();catalog=await api('/api/catalog');renderCatalog();notify('已另存为新配置');});
  $('restore-draft').onclick=protect(async()=>{const saved=await api('/api/draft/latest');if(!saved)throw Error('数据库中暂无草稿');draft=saved.payload.config;active=saved.payload.active_index||0;configId=saved.payload.config_id||null;renderDraft();persist();notify('已恢复数据库草稿');});
  $('saved-configs').onchange=protect(async e=>{if(!e.target.value)return;configId=e.target.value;draft=await api('/api/config/'+configId);active=0;renderDraft();persist();$('save-state').textContent='已打开保存的配置';});
  $('export-config').onclick=()=>download(serializeDraft(draft,active),draft.name);
  $('import-config').onclick=()=>$('import-file').click();$('import-file').onchange=protect(async e=>{const file=e.target.files[0];if(!file)return;const data=importDraft(JSON.parse(await file.text()));const saved=await api('/api/config',{config:data});draft=saved.config;configId=saved.id;active=0;renderDraft();persist();catalog=await api('/api/catalog');renderCatalog();notify('配置已导入');e.target.value='';});
  for(const [id,kind] of [['check-backend','backend-check'],['preview','preview'],['start','start'],['resume','resume'],['equip-loadouts','equip']])$(id).onclick=protect(()=>launch(kind));
  $('emergency-stop').onclick=protect(async()=>{await api('/api/emergency-stop',{});notify('已发出中断请求，正在确认后台退出');await refreshState();});
  $('retry-equip').onclick=protect(()=>launch('retry-equip'));
  $('return-config').onclick=protect(async()=>{if(busy)return;if(window.__unfinishedBatch){await api('/api/stop',{});await refreshState();if(busy)return;}showPage('configure');notify(window.__needsReconciliation?'可以编辑配置并只计算配装；待核对记录仍保留':'可以调整配置并重新计算；已完成的进度保留');});
  $('resume').onclick=protect(()=>launch(window.__needsReconciliation?'reconcile':'resume'));$('stop').onclick=protect(async()=>{await api('/api/stop',{});notify('正在结束本轮；已完成的进度会保留');await refreshState();});
  $('save-loadouts').onclick=protect(async()=>{await api('/api/save-loadouts',{});catalog=await api('/api/catalog');renderCatalog();notify('五件配装已保存到本地库');});
  $('download-result').onclick=()=>latestResult&&download(latestResult,'圣遗物配装结果');
  $('refresh-library').onclick=protect(async()=>{catalog=await api('/api/catalog');renderCatalog();});
}
export async function boot(){
  const data=await api('/api/bootstrap');token=data.token;catalog=data.catalog;storageInstance=data.instance||'default';
  if($('build-version'))$('build-version').textContent=`${data.build?.version||'开发版'} · ${data.build?.backend||'GOODScanner'} · 离线运行`;
  const fallback=catalog.profiles.find(p=>p.id==='奥黛塔')||catalog.profiles[0];if(!fallback)throw Error('没有可用的初始角色配置');
  draft={version:1,name:'我的圣遗物培养计划',mode:'single',equipment:'borrow',allocation:'priority',demands:[makeDemand(fallback.data)],scenarios:null};
  let localContext=null;
  try{draftClient=localStorage.getItem(cacheKey('client'));if(!draftClient){draftClient='browser-'+Math.random().toString(36).slice(2)+Date.now().toString(36);localStorage.setItem(cacheKey('client'),draftClient);}const stored=JSON.parse(localStorage.getItem(cacheKey('draft')));if(stored?.demands?.length&&stored.mode&&stored.demands.every(d=>d.profile?.main_stats&&d.profile?.weights))draft=stored;localContext=JSON.parse(localStorage.getItem(cacheKey('context')));if(localContext){active=localContext.active_index||0;configId=localContext.config_id||null;contextTime=localContext.updated||0;}}catch{draftClient='session-'+Date.now();}
  // Legacy local drafts have no timestamp; preserve them instead of guessing.
  if(data.draft&&(!localStorage.getItem(cacheKey('draft'))||(contextTime&&data.draft.updated*1000>contextTime))){draft=data.draft.payload.config;active=data.draft.payload.active_index||0;configId=data.draft.payload.config_id||null;localContext=data.draft.payload;}
  $('set-key').innerHTML=Object.entries(catalog.sets).map(([k,v])=>`<option value="${k}">${esc(v)}</option>`).join('');
  renderPresetOptions();
  renderDraft();renderCatalog();if(localContext?.ui){$('fresh-scan').checked=localContext.ui.fresh!==false;if(catalog.snapshots.some(s=>s.id===localContext.ui.snapshot_id))$('snapshot').value=localContext.ui.snapshot_id;snapshotNote();}renderElixirForm();events();
  dustUI=createDustUI({$,STAT,SLOT,instance:storageInstance,serialized:()=>serializeDraft(draft,active),api,notify,download,showPage,persist,elixirOptions,refreshCatalog:async()=>{catalog=await api('/api/catalog');renderCatalog();},validateForm,save:saveCurrent,refresh:refreshState,draft:()=>draft,configId:()=>configId,catalog:()=>catalog,selected:()=>draft.demands[active],select:id=>{active=draft.demands.findIndex(d=>d.id===id);renderDraft();persist();},snapshot:id=>{$('snapshot').value=id;snapshotNote();persist();}});
  await dustUI.restore();
  const previousElixir=await api('/api/elixir/latest');if(previousElixir){renderElixirResult(previousElixir);$('elixir-status').textContent='已恢复上次保存的定制建议。';}
  storagePanel=storageUI({api,notify,download,changed:async removed=>{
    catalog=await api('/api/catalog');
    if(removed.includes(configId)){
      clearTimeout(autosaveTimer);
      if(catalog.configs.length){configId=catalog.configs[0].id;draft=await api('/api/config/'+configId);}
      else {configId=null;draft={version:1,name:'新的培养计划',mode:'single',equipment:'borrow',allocation:'priority',demands:[makeDemand(fallback.data)],scenarios:null};}
      active=0;renderDraft();persist();await flushDraft();
    }
    renderCatalog();
  }});
  inventoryPanel=createInventoryUI({api,instance:storageInstance,catalog:()=>catalog,selected:()=>$('snapshot').value,choose:id=>{$('snapshot').value=id;$('fresh-scan').checked=false;snapshotNote();renderElixirForm();persist();},refresh:async()=>{catalog=await api('/api/catalog');renderCatalog();},scan:scope=>launch('scan',scope),notify});
  inventoryPanel.render();await refreshState();await flushDraft();showPage(window.location.hash?window.location.hash.slice(1):'inventory');
  window.ArtifactWorkbench={getDraft:()=>copy(draft),serialize:()=>serializeDraft(draft,active),showPage,flushDraft,importInventory:file=>inventoryPanel.previewFile(file),
    dispose:()=>{clearTimeout(autosaveTimer);clearTimeout(toastTimer);clearInterval(window.__pollTimer);}};
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&!exiting){clearTimeout(autosaveTimer);flushDraft();}});
  window.__pollTimer=setInterval(refreshState,1600);
  installUpdateCheck({api,initial:data.updates||{current:data.build?.version||'开发版'}});
}
if(typeof document!=='undefined')window.__appReady=boot().catch(e=>{notify(e.message,true);throw e;});
