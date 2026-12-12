// Five-piece equipment transaction; only BGI sends game input.
const tabs={flower:90,plume:201,sands:312,goblet:424,circlet:535};
function same(actual,wanted){return parser.signature(actual)===parser.signature(wanted);}
function characterName(rows){
    const text=rows.map(r=>parser.label(r.text)).join('');
    const m=/^(?:火|水|冰|雷|风|岩|草)元素[/／|丨!！]?(.*)$/.exec(text);
    return m?parser.label(m[1]):null;
}
async function character(aliases){
    let p=ops.observePage();
    if(p.kind==='equipment'){await ops.key('ESCAPE');p=await ops.waitPage('character');}
    if(p.kind!=='character'){
        ops.guard();await genshin.returnMainUi();ops.guard();await ops.key('C');p=await ops.waitPage('character');
    }
    let initial=null,previous=null;const seen=new Set();
    for(let step=0;step<150;step++){
        let name=characterName(ops.textRegion([125,15,430,65]));
        if(!name){await sleep(150);name=characterName(ops.textRegion([125,15,430,65]));}
        if(!name)throw Error('角色名称无法核实，未继续点击角色切换');
        if(aliases.includes(name)){
            p=ops.observePage();const menu=p.left.find(r=>parser.label(r.text)==='圣遗物');
            if(p.kind!=='character'||!menu)throw Error('角色圣遗物菜单未核实');
            await ops.click('artifact_menu',menu.x+menu.width/2,menu.y+menu.height/2,220);
            const rows=ops.textRegion([1510,970,390,80]);
            const enter=rows.find(r=>['替换','装备'].includes(parser.label(r.text)));
            if(!enter)throw Error('角色穿戴入口未核实');
            await ops.click('replace_entry',enter.x+enter.width/2,enter.y+enter.height/2,250);await ops.waitPage('equipment');
            return name;
        }
        if(initial===null)initial=name;
        if(name===initial&&previous!==null&&previous!==name&&seen.size>1)throw Error('当前角色列表中未找到目标角色');
        seen.add(name);previous=name;
        await ops.click('next_character',1850,530,130);
    }
    throw Error('角色定位超过限定次数');
}
async function setFilter(key){
    const name=mappings.sets[key];if(!name)throw Error('Unknown target artifact set');
    if(ops.observePage().kind!=='equipment')throw Error('不在穿戴列表，未打开套装筛选');
    await ops.click('set_filter_open',309,1008,170);
    const heading=ops.textRegion([120,5,600,75]);
    if(!heading.some(r=>parser.label(r.text)==='圣遗物套装筛选'))throw Error('套装筛选页面未核实');
    const selected=()=>ops.textRegion([1350,100,540,100]).some(r=>parser.label(r.text)===name);
    const apply=async()=>{
        const button=ops.textRegion([1510,975,390,75]).find(r=>parser.label(r.text)==='确认筛选');
        if(!button||!selected())throw Error('选中的套装与目标不符，未确认筛选');
        await ops.click('set_filter_apply',button.x+button.width/2,button.y+button.height/2,180);await ops.waitPage('equipment');
    };
    if(selected()){await apply();return;}
    const clear=ops.textRegion([15,975,610,75]).find(r=>/重置|清空/.test(parser.label(r.text)));
    if(!clear)throw Error('筛选重置按钮未核实');
    await ops.click('set_filter_clear',clear.x+clear.width/2,clear.y+clear.height/2,120);
    await ops.wheel(120,'bag');
    for(let page=0;page<8;page++){
        const rows=ops.textRegion([140,105,1120,865]);
        const matches=rows.filter(r=>parser.label(r.text)===name);
        if(matches.length===1){const r=matches[0];await ops.click('set_filter_item',r.x<700?77:728,r.y+r.height/2,130);await apply();return;}
        if(matches.length>1)throw Error('套装名称出现多个候选，未猜测选择');
        await ops.wheel(-24,'bag');await sleep(100);
    }
    throw Error('无法定位目标套装：'+name);
}
async function findItem(target){
    await ops.scrollEdge('equipment',1);let current=ops.getGrid('equipment'),firstRow=0,end=false;const seen=new Set();
    for(let page=0;page<200;page++){
        for(let ri=0;ri<current.rows.length;ri++)for(const cell of current.rows[ri].cells){
            if(cell.y<vision.layouts.equipment.gridTop+15)continue;
            const position=(firstRow+ri)*4+cell.col;if(seen.has(position))continue;seen.add(position);
            await ops.click('grid_item',cell.x,cell.y,110);
            const observed=await ops.readCard('equipment');
            if(observed.artifact&&same(observed.artifact,target))return observed.artifact;
        }
        if(end)throw Error('未找到属性完全一致的目标圣遗物，未点击装备');
        const moved=await ops.advance('equipment',current,firstRow);current=moved.grid;firstRow=moved.firstRow;end=moved.end;
        progress({stage:'locate_equipment',checked:seen.size,slot:target.slot,name:target.name});
    }
    throw Error('目标定位超过页数上限');
}
async function persist(intent){
    const nonce=job.id+'-'+intent.index;
    write('runtime/transactions/'+nonce+'.json',{phase:'pending',id:job.id,...intent});
    progress({stage:'awaiting_persistence',nonce,intent});
    for(let i=0;i<100;i++){
        ops.guard();
        const names=Array.from(file.readPathSync('runtime/acks')).map(p=>String(p).replace(/\\/g,'/').split('/').pop());
        if(names.includes(nonce+'.json')){
            let ack;try{ack=read('runtime/acks/'+nonce+'.json');}catch{await sleep(20);continue;}
            if(ack.id!==job.id||ack.nonce!==nonce||ack.allowed!==true)throw Error('计算服务未确认本次穿戴事务');
            return nonce;
        }
        await sleep(100);
    }
    throw Error('穿戴事务未落盘，未点击装备');
}
async function wear(target,aliases,allowBorrow,index){
    const before=(await ops.readCard('equipment')).artifact;
    if(!before||!same(before,target))throw Error('穿戴前目标属性发生变化，未点击装备');
    if(before.action==='卸下'&&aliases.includes(before.equipped))return {status:'already_correct',attributes:before};
    if(!['装备','替换'].includes(before.action))throw Error('穿戴按钮状态未核实');
    if(!allowBorrow&&before.equipped&&!aliases.includes(before.equipped))throw Error('禁止借用其他角色装备');
    const nonce=await persist({index,kind:'equip',artifact:target,aliases,allowBorrow,beforeOwner:before.equipped});
    const button=ops.textRegion([1470,978,400,72]).find(r=>parser.label(r.text)===before.action);
    if(!button)throw Error('穿戴按钮位置无法核实，未点击');
    await ops.click('wear_item',button.x+button.width/2,button.y+button.height/2,180);
    const dialog=ops.textRegion([500,260,925,540]);
    const confirm=dialog.find(r=>parser.label(r.text)==='确认'),cancel=dialog.find(r=>parser.label(r.text)==='取消');
    if(confirm||cancel){
        const text=dialog.map(r=>parser.clean(r.text)).join('');
        if(!confirm||!cancel||!text.includes('装备')||!(/更换|替换/.test(text)))throw Error('穿戴确认框不明，未确认');
        if(!allowBorrow){await ops.click('borrow_cancel',cancel.x+cancel.width/2,cancel.y+cancel.height/2);throw Error('游戏提示目标已被其他角色装备，已取消借用');}
        await ops.click('borrow_confirm',confirm.x+confirm.width/2,confirm.y+confirm.height/2,220);
    }
    for(let attempt=0;attempt<5;attempt++){
        const after=(await ops.readCard('equipment')).artifact;
        if(after&&same(after,target)&&after.action==='卸下'&&aliases.includes(after.equipped)){
            const receipt={status:'equipped',attributes:after,beforeOwner:before.equipped,nonce};
            write('runtime/transactions/'+nonce+'.json',{phase:'verified',id:job.id,...receipt});return receipt;
        }
        await sleep(100);
    }
    throw Error('穿戴结果未确认，保留事务且不重复点击');
}
async function equip(){
    if(!Array.isArray(job.loadouts)||!job.loadouts.length)throw Error('No equipment targets');
    const all=job.loadouts.flatMap(r=>r.items.map(i=>parser.signature(i)));
    if(new Set(all).size!==all.length)throw Error('穿戴方案有重复目标，未操作游戏');
    const results=[];let index=0;
    for(const loadout of job.loadouts){
        if(!Array.isArray(loadout.aliases)||!loadout.aliases.length||loadout.items.length!==5||new Set(loadout.items.map(a=>a.slot)).size!==5)throw Error('不完整的角色配装');
        const currentCharacter=await character(loadout.aliases);const items=[];let activeSet=null;
        for(const target of loadout.items){
            if(target.rarity!==5||target.level!==20)throw Error('当前穿戴验收只接受满级五星');
            await ops.click('slot_tab',tabs[target.slot],28,160);
            let actual;try{actual=(await ops.readCard('equipment')).artifact;}catch{actual=null;}
            if(!actual||!same(actual,target)){
                if(activeSet!==target.set_key){await setFilter(target.set_key);activeSet=target.set_key;}
                actual=await findItem(target);
            }
            if(job.verifyOnly){
                if(actual.action!=='卸下'||!loadout.aliases.includes(actual.equipped))throw Error('只读核验发现尚未穿戴目标圣遗物');
                items.push({status:'already_correct',attributes:actual});
            }else if(actual.action==='卸下'&&loadout.aliases.includes(actual.equipped))items.push({status:'already_correct',attributes:actual});
            else items.push(await wear(target,loadout.aliases,loadout.allowBorrow===true,index++));
            progress({stage:'equipment',character:currentCharacter,completed:items.length,total:5});
        }
        results.push({id:loadout.id,character:currentCharacter,items});
    }
    return {status:'completed',verified:true,loadouts:results,changed:results.flatMap(r=>r.items).filter(i=>i.status==='equipped').length};
}
return {equip};
