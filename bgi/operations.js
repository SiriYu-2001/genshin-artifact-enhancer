// Deterministic BGI navigation. The controller never accepts arbitrary input commands.
const allowedClicks=new Set(['artifact_bag_tab','filter_open','filter_reset','filter_apply','grid_item','artifact_menu',
    'replace_entry','slot_tab','set_filter_open','set_filter_clear','set_filter_item','set_filter_apply','next_character',
    'close_page','wear_item','borrow_confirm','borrow_cancel','recent_filter']);
const cancellation=dispatcher.getLinkedCancellationTokenSource();
const pageControl=new BvPage(cancellation.token);
async function focus(){guard();await pageControl.wait(1);guard();}
function guard(){
    const paths=Array.from(file.readPathSync('runtime/leases/'+job.id)).map(s=>String(s).replace(/\\/g,'/').split('/').pop());
    const deadlines=paths.filter(s=>/^\d{13}\.json$/.test(s)).map(s=>Number(s.slice(0,13)));
    if(paths.includes('stop.json')||!deadlines.length||Math.max(...deadlines)<Date.now())throw Error('Workbench stopped or heartbeat expired; BGI input stopped');
}
function frame(){guard();const image=captureGameRegion();if(image.width!==1920||image.height!==1080){image.dispose();throw Error('请将游戏窗口设为1920×1080');}return image;}
async function click(reason,x,y,delay=150){
    guard();if(!allowedClicks.has(reason)||x<0||x>1920||y<0||y>1080)throw Error('Input action outside BGI task contract');
    await focus();moveMouseTo(Math.round(x),Math.round(y));leftButtonClick();await sleep(delay);guard();
}
async function key(name){guard();if(!['B','C','ESCAPE'].includes(name))throw Error('Unsupported navigation key');await focus();keyDown(name);try{await sleep(65);}finally{keyUp(name);}await sleep(450);guard();}
async function wheel(amount,kind){
    guard();if(!Number.isInteger(amount)||Math.abs(amount)>120)throw Error('Wheel batch exceeds bounded range');
    await focus();moveMouseTo(kind==='bag'?1100:500,650);
    for(let i=0;i<Math.abs(amount);i++){guard();verticalScroll(Math.sign(amount));await sleep(12);}
    await sleep(100);guard();
}
function observePage(){const image=frame();try{return vision.page(image);}finally{image.dispose();}}
async function waitPage(kind,attempts=5){
    for(let i=0;i<attempts;i++){const p=observePage();if(p.kind===kind)return p;await sleep(120);}
    throw Error('未识别到'+kind+'页面，请返回背包圣遗物页或角色圣遗物页');
}
function textRegion(rect){const image=frame();try{return ocr(image,rect);}finally{image.dispose();}}
async function enterBag(scope){
    if(observePage().kind!=='bag'){
        guard();await genshin.returnMainUi();guard();await key('B');
        progress({stage:'bag_after_key',page:observePage()});
        await click('artifact_bag_tab',674,50,350);await waitPage('bag');
    }
    if(scope==='all'){
        await click('filter_open',166,1018,200);
        const rows=textRegion([10,10,580,1045]);
        const find=s=>rows.find(r=>parser.label(r.text)===s);
        if(!find('圣遗物筛选')||!find('重置')||!find('确认'))throw Error('全库扫描：未能核实筛选面板，未清空筛选');
        await click('filter_reset',find('重置').x+find('重置').width/2,find('重置').y+find('重置').height/2);
        const confirm=textRegion([390,970,180,75]).find(r=>parser.label(r.text)==='确认');
        if(!confirm)throw Error('重置后未能核实确认按钮');
        await click('filter_apply',confirm.x+confirm.width/2,confirm.y+confirm.height/2,300);await waitPage('bag');
        let f=frame(),enabled;try{enabled=vision.recentToggle(f);}finally{f.dispose();}
        if(enabled===null)throw Error('无法确认按获得时间展示五星开关，全库扫描未开始');
        if(enabled){await click('recent_filter',1236,138,200);f=frame();try{if(vision.recentToggle(f)!==false)throw Error('未确认全库筛选已恢复');}finally{f.dispose();}}
    }
    await scrollEdge('bag',1);await sleep(150);
    const image=frame();try{return {grid:vision.grid(image,'bag'),header:ocr(image,[1530,15,300,70])};}finally{image.dispose();}
}
async function readCard(kind,cell=null){
    let last;
    for(let i=0;i<3;i++){
        const image=frame();
        try{
            if(cell&&!vision.selectedCell(image,cell))throw Error('未确认目标格子已选中，未将旧面板当成新物品');
            const result=vision.card(image,kind);if(kind==='bag')result.visualStamp=vision.panelStamp(image);return result;
        }
        catch(error){last=error;if(i===2)file.writeImageSync('runtime/failures/'+job.id+'-card.png',image.srcMat);}
        finally{image.dispose();}
        await sleep(110);
    }
    throw last;
}
async function selectCard(cell,previousStamp){
    // The prior OCR frame may predate the currently displayed panel. Always
    // establish a fresh pre-click baseline, rather than propagating a lagged frame.
    const before=frame();try{previousStamp=vision.panelStamp(before);}finally{before.dispose();}
    await click('grid_item',cell.x,cell.y,20);
    const start=Date.now();
    while(Date.now()-start<600){
        const image=frame();
        try{
            if(vision.selectedCell(image,cell)){
                const stamp=vision.panelStamp(image);
                if(vision.stampChanged(previousStamp,stamp)||Date.now()-start>=180){
                    try{return {...vision.card(image,'bag'),visualStamp:stamp};}catch{return await readCard('bag',cell);}
                }
            }
        }finally{image.dispose();}
        await sleep(20);
    }
    throw Error('格子选择未确认，停止而不重复点击');
}
function getGrid(kind,firstColumnOnly=false){const image=frame();try{return vision.grid(image,kind,firstColumnOnly);}finally{image.dispose();}}
async function scrollEdge(kind,direction){
    let old=null,stationary=0;
    for(let attempt=0;attempt<60;attempt++){
        const g=getGrid(kind,true),bar=g.scrollbar;
        const atEdge=bar&&(direction>0?bar.top<=bar.trackTop+20:bar.bottom>=bar.trackBottom-20);
        if(bar&&attempt>0&&atEdge){
            await wheel(direction*4,kind);await sleep(90);
            const check=getGrid(kind,true);
            if(check.scrollbar&&Math.abs(check.scrollbar.top-bar.top)<=1&&Math.abs(check.scrollbar.bottom-bar.bottom)<=1&&
                JSON.stringify(check.rows.map(r=>r.footer))===JSON.stringify(g.rows.map(r=>r.footer)))return check;
            continue;
        }
        if(bar&&attempt<2){
            await focus();moveMouseTo(Math.round(bar.x),Math.round((bar.top+bar.bottom)/2));leftButtonDown();
            try{
                const from=(bar.top+bar.bottom)/2,to=direction>0?bar.trackTop+8:bar.trackBottom-8;
                for(let n=1;n<=12;n++){guard();moveMouseTo(Math.round(bar.x),Math.round(from+(to-from)*n/12));await sleep(15);}
            }finally{leftButtonUp();}
            await sleep(200);continue;
        }
        const signature=JSON.stringify({rows:g.rows.map(r=>r.footer),bar});
        stationary=signature===old?stationary+1:0;old=signature;
        if(!bar&&stationary>=2)return g;
        if(bar&&stationary>=3)throw Error('列表未到边界且滚动不再移动');
        progress({stage:direction>0?'scroll_to_top':'scroll_to_bottom',attempt:attempt+1});
        await wheel(direction*120,kind);await sleep(90);
    }
    throw Error('无法核实列表边界');
}
async function advance(kind,current,firstRow){
    const spacing=current.spacing||vision.layouts[kind].spacing;
    if(!spacing)throw Error('无法确认列表行间距，未继续滚动');
    let before=getGrid(kind,true),topRow=firstRow,stalled=0,batch=1;
    if(!before.rows.length)throw Error('列表位置证据缺失');
    for(let step=0;step<80;step++){
        const used=batch;await wheel(-used,kind);await sleep(70);
        const after=getGrid(kind,true);if(!after.rows.length)throw Error('滚动后无法识别列表位置');
        const delta=after.rows[0].footer-before.rows[0].footer;
        if(delta>spacing*.5){topRow++;stalled=0;}
        else if(delta < -spacing*.5 || delta>7)throw Error('列表移动超过可验证范围，停止而不猜测物品位置');
        else if(Math.abs(delta)<=2){stalled++;}
        else stalled=0;
        const movedPixels=delta>spacing*.5?spacing-delta:-delta;
        if(movedPixels>2)batch=Math.max(1,Math.min(4,Math.floor(spacing*.35/(movedPixels/used))));
        if(stalled>=2){
            const bar=after.scrollbar;
            if(bar && bar.bottom<bar.trackBottom-20)throw Error('滚动未移动但滚动条尚未到底，停止而不误判扫描完成');
            return {end:true,firstRow:topRow,grid:getGrid(kind),reason:bar?'verified_scrollbar_bottom':'stationary_short_list'};
        }
        before=after;
        if(topRow>=firstRow+Math.max(1,current.rows.length-1))return {end:false,firstRow:topRow,grid:getGrid(kind)};
    }
    throw Error('列表滚动超过限定次数');
}
async function scan(){
    const scope=job.scope||'current';if(!['all','current'].includes(scope))throw Error('Unknown scan scope');
    let initial=await enterBag(scope);const artifacts=[],observations=[];
    if(job.sampleEnd){
        if(!Number.isInteger(job.sampleLimit)||job.sampleLimit<1||job.sampleLimit>32)throw Error('尾页采样必须有1–32件上限，不能作为完整库存');
        await scrollEdge('bag',-1);
        if(job.sampleTailOffset){if(!Number.isInteger(job.sampleTailOffset)||job.sampleTailOffset<0||job.sampleTailOffset>8)throw Error('Invalid sample offset');for(let n=0;n<job.sampleTailOffset;n++)await wheel(120,'bag');}
        await sleep(150);initial={...initial,grid:getGrid('bag')};
    }
    if(!initial.grid.rows.length)throw Error('未识别到圣遗物格子，未开始扫描');
    let visited=0,skippedLower=0,lastStamp=null;
    let current=initial.grid,firstRow=0,end=false,termination='';const seen=new Set();
    for(let pageIndex=0;pageIndex<800;pageIndex++){
    for(let rowIndex=0;rowIndex<current.rows.length;rowIndex++){for(const cell of current.rows[rowIndex].cells){
        if(cell.y<vision.layouts.bag.gridTop+15)continue;
        const position=(firstRow+rowIndex)*vision.layouts.bag.columns+cell.col;
        if(seen.has(position))continue;
        let observation;
        if(job.sampleLimit&&job.conservativeSample){await click('grid_item',cell.x,cell.y,200);observation=await readCard('bag',cell);}
        else observation=await selectCard(cell,lastStamp);
        lastStamp=observation.visualStamp;visited++;
        if(observation.rarity>=1&&observation.rarity<5)skippedLower++;
        else if(observation.artifact){
            artifacts.push(observation.artifact);observations.push({position,cell,stars:observation.stars});
        }else throw Error('未能核实物品星级，停止扫描');
        seen.add(position);
        progress({stage:'scan',visited,accepted:artifacts.length,skippedLower,page:pageIndex+1});
        if(job.sampleLimit && visited>=job.sampleLimit){
            let scrollProbe=null;
            if(job.scrollProbe){const before=getGrid('bag');await wheel(-1,'bag');await sleep(180);const after=getGrid('bag');scrollProbe={before,after};}
            return {status:'completed',complete:false,termination:'sample_limit',scope,visited,skippedLower,artifacts,observations,initial,scrollProbe};
        }
    }}
    if(end){
        if(job.sampleEnd)return {status:'completed',complete:false,termination:'tail_sample',scope,visited,skippedLower,artifacts,observations,initial};
        const positions=[...seen].sort((a,b)=>a-b);
        if(positions.some((p,i)=>p!==i))throw Error('扫描位置存在间断，不导出为完整库存');
        const headerText=initial.header.map(r=>parser.clean(r.text)).join('');
        const headerMatch=/圣遗物(\d+)\/(\d+)/.exec(headerText),headerCount=headerMatch?Number(headerMatch[1]):null;
        if(scope==='all' && headerCount!==null && visited!==headerCount)throw Error('全库数量与实际检查位置不一致：'+visited+'/'+headerCount);
        return {status:'completed',complete:true,accountComplete:scope==='all',termination,scope,visited,skippedLower,artifacts,observations,headerCount};
    }
    const moved=await advance('bag',current,firstRow);current=moved.grid;firstRow=moved.firstRow;end=moved.end;termination=moved.reason||'';
    }
    throw Error('扫描超过页数上限，未标记完成');
}
return {scan,enterBag,readCard,getGrid,observePage,waitPage,guard,click,key,wheel,textRegion,frame,advance,scrollEdge,dispose:()=>cancellation.dispose()};
