// A user can change a set without renaming their preset. Label the set from
// the data being shown, never by parsing that free-form name or the live draft.
export function targetName(p,sets={}) {
  if(p.set_requirement==='2+2')return [p.character,'2+2',...(p.set_pool||[]).map(k=>sets[k]||k)].filter(Boolean).join(' · ');
  const set=sets[p.set_key]||p.set_label||p.set_key;
  return [p.character,set].filter(Boolean).join(' · ')||p.name||'未命名角色';
}

export function choiceName(entry,choices,sets) {
  const p=entry.profile;
  const repeated=choices.some(x=>x.id!==entry.id && x.profile.character===p.character && x.profile.set_key===p.set_key);
  const suffix=repeated ? ' · '+(p.name||'用途 '+(choices.indexOf(entry)+1)) : '';
  return targetName(p,sets)+suffix;
}

export function usageName(name,heading) {
  return name && name!==heading ? '方案名「'+name+'」' : '';
}

export function reportCaption(r,details=false) {
  const notes=[usageName(r.demand_name,targetName(r))];
  if(r.snapshot?.date) notes.push('库存 '+r.snapshot.date);
  if(details && r.snapshot?.label) notes.push(r.snapshot.label);
  if(details && r.calculated_at) notes.push('计算于 '+new Date(r.calculated_at*1000).toLocaleString());
  return notes.filter(Boolean).join(' · ');
}

// The UI receives a public summary, not the full profile saved by the worker.
// Allocation rows are flat, while library entries store attributes separately.
function wornSets(items=[],sets={}) {
  const counts=new Map();
  for(const item of items) {
    const key=item.attributes?.set_key||item.set_key;
    if(key) counts.set(key,(counts.get(key)||0)+1);
  }
  const four=[...counts].find(([,n])=>n>=4)?.[0];
  if(four)return sets[four]||four;
  const pairs=[...counts].filter(([,n])=>n>=2).map(([key])=>sets[key]||key);
  return pairs.length===2?'2+2 · '+pairs.join(' ＋ '):'';
}

export function resultHeading(row,sets) {
  const label=wornSets(row.items,sets);
  if(label) return [row.character,label].filter(Boolean).join(' · ');
  const p=row.effective_profile;
  if(p) return targetName({...p,character:p.character||row.character},sets);
  return row.character||row.name||'未命名角色';
}

export function loadoutCaption(l,sets) {
  const label=wornSets(l.items,sets);
  if(!label) return l.name||'';
  return [label,usageName(l.name,l.character+' · '+label)].filter(Boolean).join(' · ');
}
