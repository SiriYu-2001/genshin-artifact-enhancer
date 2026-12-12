// Pure parsing and visual geometry. Executed inside BGI; Node only runs tests.
const labels={'生命值':'hp','攻击力':'atk','防御力':'def','元素精通':'eleMas','元素充能效率':'enerRech_',
    '暴击率':'critRate_','暴击伤害':'critDMG_','治疗加成':'heal_','物理伤害加成':'physical_dmg_',
    '火元素伤害加成':'pyro_dmg_','水元素伤害加成':'hydro_dmg_','冰元素伤害加成':'cryo_dmg_',
    '雷元素伤害加成':'electro_dmg_','风元素伤害加成':'anemo_dmg_','岩元素伤害加成':'geo_dmg_','草元素伤害加成':'dendro_dmg_'};
const slots={'生之花':'flower','死之羽':'plume','时之沙':'sands','空之杯':'goblet','理之冠':'circlet'};
function clean(s){return String(s).replace(/\s/g,'').replace(/％/g,'%').replace(/＋/g,'+').replace(/（/g,'(').replace(/）/g,')');}
function label(s){return clean(s).replace(/^[“”‘’"'·•・●、:：.。]+|[“”‘’"'·•・●:：.。]+$/g,'');}
function assert(value,message){if(!value)throw Error(message);}
function unique(values,message){const v=[...new Set(values)];assert(v.length===1,message);return v[0];}
function signature(a){return JSON.stringify([a.set_key,a.slot,a.rarity,a.main,a.level,[...a.substats].sort((a,b)=>a.key.localeCompare(b.key)).map(s=>[s.key,s.value,!!s.pending])]);}
function parseStat(text,level){
    const t=clean(text).replace(/^[.·•・●]+(?=[\u4e00-\u9fff])/,'').replace(/[·•・●]+$/,'').replace(/↑$/,'');
    if(!/^(生命值|攻击力|防御力|元素精通|元素充能效率|暴击率|暴击伤害)\+/.test(t))return null;
    const m=/^(生命值|攻击力|防御力|元素精通|元素充能效率|暴击率|暴击伤害)\+((?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?:\.\d+)?)(%?)(\(待激活\))?$/.exec(t);
    assert(m,'Unreadable substat: '+t);
    let key=labels[m[1]];if(['hp','atk','def'].includes(key)&&m[3])key+='_';
    assert(key.endsWith('_')===!!m[3],'Substat unit mismatch');
    const pending=!!m[4],value=Number(m[2].replace(/,/g,''));
    assert(!pending||level<4,'Pending stat at invalid level');
    assert(Number.isFinite(value)&&value>0,'Invalid substat number');
    assert(key.endsWith('_')||Number.isInteger(value),'Flat substat must display an integer');
    return {key,value,pending};
}
function numericAgreement(earlier,artifact){
    for(const rows of earlier)for(const row of rows){
        let s;try{s=parseStat(row.text,artifact.level);}catch{continue;}
        if(s){const found=artifact.substats.find(x=>x.key===s.key);if(found&&(found.value!==s.value||found.pending!==s.pending))return false;}
    }
    return true;
}
const rollCache=new Map();
function possibleRollCounts(stat,level,mappings){
    const tiers=mappings.rolls?.[stat.key];if(!tiers)return null;
    const target=Math.round(stat.value*100),tolerance=stat.key.endsWith('_')?5.01:50.01,counts=[];
    let previous=new Set([0]);
    for(let n=1;n<=(stat.pending?1:1+Math.floor(level/4));n++){
        const key=stat.key+':'+n;
        let sums=rollCache.get(key);
        if(!sums){sums=new Set();for(const x of previous)for(const t of tiers)sums.add(x+t);rollCache.set(key,sums);}
        if([...sums].some(v=>Math.abs(v-target)<=tolerance))counts.push(n);
        previous=sums;
    }
    return counts;
}
function parseArtifact(rows,starCount,mappings,ownerRows=[],actionRows=[]){
    assert(starCount===5,'Five-star evidence missing');
    const texts=rows.map(r=>({...r,t:label(r.text)})).sort((a,b)=>a.y-b.y||a.x-b.x);
    const pieces=[];
    for(const [set,bySlot] of Object.entries(mappings.names))for(const [slot,name] of Object.entries(bySlot)){
        const row=texts.find(r=>r.t===name);if(row)pieces.push({set,slot,name,row});
    }
    assert(pieces.length<=1,'Multiple artifact names recognized');
    const named=pieces[0];
    const recognizedSlots=texts.filter(r=>slots[r.t]).map(r=>slots[r.t]);
    const slot=unique([...recognizedSlots,...(named?[named.slot]:[])],'Artifact slot cannot be verified');
    const title=texts.find(r=>slots[r.t])||{y:named.row.y+named.row.height};
    const levels=texts.filter(r=>/^\+(?:[0-9]|1[0-9]|20)$/.test(r.t));
    const level=unique(levels.map(r=>Number(r.t.slice(1))),'Artifact level unreadable');
    const levelRow=levels[0];
    const mainRows=texts.filter(r=>r.y>title.y && r.y<levelRow.y && labels[r.t]);
    let main=unique(mainRows.map(r=>labels[r.t]),'Artifact main stat unreadable');
    if(['hp','atk','def'].includes(main)&&!((slot==='flower'&&main==='hp')||(slot==='plume'&&main==='atk')))main+='_';
    const setRows=texts.filter(r=>r.y>levelRow.y).flatMap(r=>Object.entries(mappings.sets).filter(([,name])=>r.t===name||r.t.startsWith(name+':')||r.t.startsWith(name+'：')).map(([key])=>({key,row:r})));
    const set=unique([...setRows.map(r=>r.key),...(named?[named.set]:[])],'Artifact set unreadable or contradictory');
    const setRow=setRows.find(r=>r.key===set)?.row||texts.find(r=>r.y>levelRow.y&&r.t.includes('件套'))||{y:Infinity};
    const stats=[];
    for(const r of texts.filter(r=>r.y>levelRow.y && r.y<setRow.y)){
        const stat=parseStat(r.text,level);if(stat)stats.push(stat);
    }
    assert(stats.length===4 && new Set(stats.map(s=>s.key)).size===4 && !stats.some(s=>s.key===main),'Incomplete/duplicate substats');
    assert(stats.filter(s=>s.pending).length<=1,'Multiple pending stats');
    if(mappings.rolls){
        let totals=new Set([0]);
        for(const stat of stats){const counts=possibleRollCounts(stat,level,mappings);assert(counts?.length,'Illegal substat roll value: '+stat.key+'='+stat.value);totals=new Set([...totals].flatMap(n=>counts.map(c=>n+c)));}
        assert(totals.has(3+Math.floor(level/4))||totals.has(4+Math.floor(level/4)),'Substats cannot form a legal enhancement history');
    }
    const name=mappings.names[set]?.[slot];assert(name,'Unknown artifact piece');
    if(named)assert(set===named.set,'Artifact title conflicts with recognized set');
    // Set + slot uniquely determine the display name. A rare unreadable glyph
    // in that redundant name is not allowed to override the full attribute identity.
    const ownerGroups=[];
    for(const r of [...ownerRows].sort((a,b)=>a.y-b.y||a.x-b.x)){
        let group=ownerGroups.find(g=>Math.abs(g.y-r.y)<12);
        if(!group){group={y:r.y,rows:[]};ownerGroups.push(group);}group.rows.push(r);
    }
    const ownerLines=ownerGroups.map(g=>g.rows.sort((a,b)=>a.x-b.x).map(r=>label(r.text)).join('')).filter(s=>/已装备$/.test(s));
    const ownerText=ownerLines[0]||'';
    let equipped=null,ownerKnown=false;if(ownerLines.length===1){
        const match=/^(.{1,50})已装备$/.exec(ownerText);
        if(match){equipped=match[1];ownerKnown=Object.values(mappings.characters).includes(equipped);}
    }
    const actions=actionRows.map(r=>label(r.text)).filter(t=>['替换','装备','卸下'].includes(t));
    return {name,set_key:set,slot,rarity:5,main,level,substats:stats,equipped,ownerKnown,action:actions.length===1?actions[0]:null};
}
function starRect(rows){
    const level=rows.find(r=>/^\+(?:[0-9]|1[0-9]|20)$/.test(label(r.text)));
    assert(level,'No level anchor for star recognition');
    const main=rows.filter(r=>r.y<level.y&&labels[label(r.text)]).sort((a,b)=>b.y-a.y)[0];
    assert(main,'No main-stat anchor for star recognition');
    const top=main.y+main.height-2,height=level.y-top-1;
    assert(height>=25&&height<=210,'Unexpected artifact star band');
    return [Math.round(main.x-25),Math.round(top),210,Math.round(height)];
}
function bmp(bytes){
    const a=Array.from(bytes);const u16=i=>a[i]|a[i+1]<<8;const u32=i=>(a[i]|a[i+1]<<8|a[i+2]<<16|a[i+3]<<24)>>>0;
    assert(a[0]===66&&a[1]===77,'BGI BMP conversion failed');
    const offset=u32(10),width=u32(18),signedHeight=u32(22)|0,height=Math.abs(signedHeight),bits=u16(28);
    assert([24,32].includes(bits)&&u32(30)===0&&width>0&&height>0,'Unsupported BGI bitmap layout');
    const stride=((width*bits+31)>>5)<<2;
    const pixel=(x,y)=>{const at=offset+(signedHeight>0?height-1-y:y)*stride+x*(bits/8);return [a[at+2],a[at+1],a[at]];};
    return {width,height,pixel};
}
function stars(image){
    const {width:w,height:h,pixel}=image;const mask=new Uint8Array(w*h);
    for(let y=0;y<h;y++)for(let x=0;x<w;x++){
        const [r,g,b]=pixel(x,y);mask[y*w+x]=r>225&&g>165&&r-b>75&&g-b>50?1:0;
    }
    const seen=new Uint8Array(w*h),components=[];
    for(let p=0;p<mask.length;p++)if(mask[p]&&!seen[p]){
        const queue=[p];seen[p]=1;let xmin=w,xmax=0,ymin=h,ymax=0,count=0;
        for(let k=0;k<queue.length;k++){
            const n=queue[k],x=n%w,y=Math.floor(n/w);xmin=Math.min(xmin,x);xmax=Math.max(xmax,x);ymin=Math.min(ymin,y);ymax=Math.max(ymax,y);count++;
            for(const [dx,dy] of [[1,0],[-1,0],[0,1],[0,-1]]){
                const xx=x+dx,yy=y+dy;if(xx<0||xx>=w||yy<0||yy>=h)continue;const nn=yy*w+xx;
                if(mask[nn]&&!seen[nn]){seen[nn]=1;queue.push(nn);}
            }
        }
        if(count>=80&&xmax-xmin>=13&&xmax-xmin<=31&&ymax-ymin>=13&&ymax-ymin<=31)components.push({x:(xmin+xmax)/2,y:(ymin+ymax)/2,count});
    }
    components.sort((a,b)=>a.x-b.x);
    if(!components.length)return {count:null,components};
    for(let i=1;i<components.length;i++)if(Math.abs(components[i].y-components[0].y)>4||components[i].x-components[i-1].x<25||components[i].x-components[i-1].x>42)return {count:null,components};
    return {count:components.length,components};
}
return {clean,label,parseArtifact,signature,bmp,stars,starRect,possibleRollCounts,numericAgreement,parseStat};
