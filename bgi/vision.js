// BGI-only visual adapter. No images or input are handled by the Python client.
const layouts={
    bag:{columns:8,firstX:180,gap:146.4,gridTop:170,gridBottom:958,bar:[1275,168,25,790]},
    equipment:{columns:4,firstX:100,gap:141.2,gridTop:110,gridBottom:957,bar:[599,110,14,847]}
};
function pixels(image,rect){
    const r=image.deriveCrop(...rect);
    try{
        // One native-to-JS string transfer avoids a managed call for every byte.
        const values=String(r.srcMat.dump()).match(/-?\d+(?:\.\d+)?/g).map(Number),width=r.width,height=r.height;
        if(values.length!==width*height*3)throw Error('BGI pixel buffer dimensions mismatch');
        return {width,height,pixel:(x,y)=>{const p=(y*width+x)*3;return [values[p+2],values[p+1],values[p]];}};
    }finally{r.dispose();}
}
function groups(mask,minLength=1){
    const out=[];let begin=null;
    for(let i=0;i<=mask.length;i++){
        if(mask[i]&&begin===null)begin=i;
        if(!mask[i]&&begin!==null){if(i-begin>=minLength)out.push([begin,i]);begin=null;}
    }
    return out;
}
function grid(image,kind,firstColumnOnly=false){
    const layout=layouts[kind],cells=[];
    for(let col=0;col<(firstColumnOnly?1:layout.columns);col++){
        const cx=layout.firstX+layout.gap*col,rect=[Math.round(cx-55),layout.gridTop,110,layout.gridBottom-layout.gridTop];
        const p=pixels(image,rect),mask=[];
        for(let y=0;y<p.height;y++){
            let light=0,left=0,right=0;
            for(let x=0;x<p.width;x+=2){const [r,g,b]=p.pixel(x,y);if(r>170&&g>165&&b>150&&Math.max(r,g,b)-Math.min(r,g,b)<85){light++;if(x<10)left++;if(x>=p.width-10)right++;}}
            mask.push(light/(p.width/2)>.57&&left>=3&&right>=3);
        }
        // Ignore short text holes within the light level strip.
        for(let y=2;y<mask.length-2;y++)if(!mask[y]&&mask[y-1]&&mask[y+1])mask[y]=true;
        for(const [start,end] of groups(mask,11)){
            if(start<2||end>=mask.length-1)continue;
            if(end-start>47)continue;
            const top=layout.gridTop+start;
            cells.push({col,x:Math.round(cx),y:Math.round(top-60),footer:top,bottom:layout.gridTop+end});
        }
    }
    cells.sort((a,b)=>a.footer-b.footer||a.col-b.col);
    const rows=[];
    for(const c of cells){let row=rows.find(r=>Math.abs(r.footer-c.footer)<9);if(!row){row={footer:c.footer,cells:[]};rows.push(row);}row.cells.push(c);}
    rows.sort((a,b)=>a.footer-b.footer);
    let acceptedRows=rows;
    const dense=rows.filter(r=>r.cells.length>=(firstColumnOnly?1:Math.ceil(layout.columns/2)));
    const distances=dense.slice(1).map((r,i)=>r.footer-dense[i].footer).filter(d=>d>=140&&d<=195).sort((a,b)=>a-b);
    const spacing=distances.length?distances[Math.floor(distances.length/2)]:(layout.spacing||null);
    if(spacing){layout.spacing=spacing;const anchor=dense[0]?.footer;
        if(anchor!=null)acceptedRows=rows.filter(r=>Math.abs((r.footer-anchor)-Math.round((r.footer-anchor)/spacing)*spacing)<=7);
    }
    for(const row of acceptedRows)row.cells.sort((a,b)=>a.col-b.col);
    const bar=pixels(image,layout.bar),bright=[];
    for(let y=0;y<bar.height;y++){
        let yes=0;
        for(let x=0;x<bar.width;x++){const [r,g,b]=bar.pixel(x,y);if(r>155&&g>155&&b>155&&Math.max(r,g,b)-Math.min(r,g,b)<60)yes++;}
        bright.push(yes>=3);
    }
    const ranges=groups(bright,12).sort((a,b)=>(b[1]-b[0])-(a[1]-a[0]));
    let scrollbar=null;
    if(ranges.length){
        let sx=0,n=0;
        for(let y=ranges[0][0];y<ranges[0][1];y++)for(let x=0;x<bar.width;x++){
            const [r,g,b]=bar.pixel(x,y);if(r>155&&g>155&&b>155&&Math.max(r,g,b)-Math.min(r,g,b)<60){sx+=x;n++;}
        }
        scrollbar={x:layout.bar[0]+sx/n,top:ranges[0][0]+layout.bar[1],bottom:ranges[0][1]+layout.bar[1],trackTop:layout.bar[1],trackBottom:layout.bar[1]+layout.bar[3]};
    }
    return {kind,rows:acceptedRows,spacing,scrollbar,cells:acceptedRows.flatMap(r=>r.cells)};
}
function recentToggle(image){
    const p=pixels(image,[1200,118,80,40]);let total=0,weighted=0;
    for(let y=12;y<28;y++)for(let x=10;x<70;x++){
        const [r,g,b]=p.pixel(x,y);if(r>190&&g>185&&b>175){total++;weighted+=x;}
    }
    if(total<25)return null;const mean=weighted/total;
    return mean<35?false:mean>45?true:null;
}
function inferredCardRect(image,kind){
    const left=kind==='bag'?1308:1420,right=kind==='bag'?1805:1900,top=kind==='bag'?115:95;
    const searchTop=kind==='bag'?420:330,searchBottom=790;
    const crop=image.deriveCrop(left,searchTop,right-left,searchBottom-searchTop);
    let small;
    try{
        const w=Math.round(crop.width/4),h=Math.round(crop.height/2);
        small=crop.srcMat.resize(new OpenCvSharp.OpenCvSharp.Size(w,h));
        const values=String(small.dump()).match(/-?\d+(?:\.\d+)?/g).map(Number);
        if(values.length!==w*h*3)return null;
        const mask=[];
        for(let y=0;y<h;y++){
            let green=0;
            for(let x=0;x<w;x++){const p=(y*w+x)*3,b=values[p],g=values[p+1],r=values[p+2];if(g>r+22&&g>b+15&&g>100)green++;}
            mask.push(green>=6);
        }
        const ranges=groups(mask,4);
        if(!ranges.length)return null;
        const bottom=Math.min(searchBottom,searchTop+ranges[0][1]*2+16);
        return [left,top,right-left,bottom-top];
    }finally{if(small)small.dispose();crop.dispose();}
}
function ownerBadge(image,kind){
    // Bag ownership uses dark text on the paper card. The white-text absence
    // test is only valid for the character equipment page.
    if(kind==='bag')return {textVisible:true,whitePixels:null,rect:[1310,905,495,60]};
    const rect=kind==='bag'?[1378,898,410,55]:[1515,906,355,48];
    const p=pixels(image,rect);let white=0;
    for(let y=0;y<p.height;y++)for(let x=0;x<p.width;x++){
        const [r,g,b]=p.pixel(x,y);if(r>225&&g>225&&b>225&&Math.max(r,g,b)-Math.min(r,g,b)<20)white++;
    }
    return {textVisible:white>=100,whitePixels:white,rect};
}
function panelStamp(image){
    const crop=image.deriveCrop(1330,475,335,205);let small;
    try{
        small=crop.srcMat.resize(new OpenCvSharp.OpenCvSharp.Size(84,51));
        const values=String(small.dump()).match(/-?\d+(?:\.\d+)?/g).map(Number),bits=[];
        if(values.length!==84*51*3)throw Error('Panel stability buffer mismatch');
        for(let i=0;i<values.length;i+=3){const b=values[i],g=values[i+1],r=values[i+2];bits.push(.299*r+.587*g+.114*b<165&&!(g>r+22&&g>b+15)?'1':'0');}
        return bits.join('');
    }finally{if(small)small.dispose();crop.dispose();}
}
function selectedCell(image,cell){
    const top=Math.round(cell.footer-110),height=90;let sides=0;
    for(const offset of [-72,54]){
        const p=pixels(image,[Math.round(cell.x+offset),top,18,height]);let lines=0;
        const light=c=>(c[0]+c[1]+c[2])/3;
        for(let y=0;y<p.height;y+=4){let found=false;for(let x=4;x<p.width-4;x++){
            const c=p.pixel(x,y);
            if(Math.min(...c)>215&&light(c)-Math.max(light(p.pixel(x-4,y)),light(p.pixel(x+4,y)))>22)found=true;
        }if(found)lines++;}
        if(lines/Math.ceil(height/4)>=.65)sides++;
    }
    return sides===2;
}
function stampChanged(a,b){if(!a||a.length!==b.length)return true;let n=0;for(let i=0;i<a.length;i++)if(a[i]!==b[i]&&++n>8)return true;return false;}
function card(image,kind,options={}){
    const broad=options.panelRect||[1300,95,605,695],inferred=options.panelRect?null:inferredCardRect(image,kind),earlier=[];
    let lastError,owner=null,action=null,badge=null;
    const variants=[...(inferred?[[inferred,1,false]]:[]),[broad,1,false],[broad,1,true],[broad,2,false]];
    for(const [panelRect,scale,binary] of variants){
        const panel=ocr(image,panelRect,scale,binary);
        try{
            const band=parser.starRect(panel),star=parser.stars(pixels(image,band));
            const levelText=panel.find(r=>/^\+(?:[0-9]|1[0-9]|20)$/.test(parser.label(r.text)));
            if(star.count&&levelText&&Number(parser.label(levelText.text).slice(1))>star.count*4)throw Error('Star evidence conflicts with artifact level');
            if(star.count!==5){if(star.count===null)throw Error('Star evidence unreadable');return {rarity:star.count,stars:star,starBand:band,panel};}
            if(owner===null){badge=ownerBadge(image,kind);owner=badge.textVisible?ocr(image,kind==='bag'?badge.rect:[1450,895,430,65]):[];}
            if(action===null)action=kind==='bag'?[]:ocr(image,[1470,978,400,72]);
            let artifact=parser.parseArtifact(panel,5,mappings,owner,action);
            if(!badge.textVisible){artifact.equipped='';artifact.ownerKnown=true;}
            if(kind==='bag'&&artifact.equipped===null&&owner.some(r=>r.x<1370&&r.width>120&&/[，。；！？]/.test(r.text))){
                artifact.equipped='';artifact.ownerKnown=true;artifact.ownerEvidence='description_in_footer';
            }
            if(artifact.equipped&&!artifact.ownerKnown){
                const line=owner.find(r=>r.text.endsWith('已装备'));
                if(line){
                    const refined=ocr(image,[Math.floor(line.x-8),Math.floor(line.y-5),Math.ceil(line.width+16),Math.ceil(line.height+10)],3,true);
                    const candidate=parser.parseArtifact(panel,5,mappings,refined,action);
                    if(candidate.ownerKnown){owner=refined;artifact=candidate;}
                }
            }
            if(!parser.numericAgreement(earlier,artifact))throw Error('Numeric OCR readings disagree; no operation permitted');
            const sourceText=panel.filter(r=>r.y<levelText.y).map(r=>parser.clean(r.text)).join('');
            const starY=band[1]+star.components.reduce((sum,p)=>sum+p.y,0)/star.components.length;
            const gap=levelText.y+levelText.height/2-starY;
            const ordinaryGap=kind==='bag'?(gap>=50&&gap<=85):(gap>=25&&gap<=58);
            artifact.enhancement_kind=sourceText.includes('祝圣之霜定义')?'defined':ordinaryGap&&!/祝圣|定义|定制/.test(sourceText)?'ordinary':'unknown';
            artifact.source_evidence={label:sourceText.includes('祝圣之霜定义'),levelStarGap:gap,ordinaryLayout:ordinaryGap};
            return {artifact,rarity:5,stars:star,starBand:band,panel,owner,action,ownerEvidence:badge,preprocessing:{scale,binary}};
        }catch(error){
            if(String(error.message).includes('Numeric OCR readings disagree'))throw error;
            lastError=error;earlier.push(panel);
        }
    }
    throw lastError;
}
function page(image){
    const top=ocr(image,[90,8,440,80]);
    const left=ocr(image,[100,115,220,240]);
    const footer=ocr(image,[1450,975,450,75]);
    const ts=top.map(r=>parser.label(r.text)),ls=left.map(r=>parser.label(r.text)),fs=footer.map(r=>parser.label(r.text));
    let kind='unknown';
    if(ts.includes('圣遗物')&&fs.some(t=>['强化','详情'].includes(t)))kind='bag';
    else if(ls.includes('属性')&&ls.includes('圣遗物'))kind='character';
    else if(fs.some(t=>['替换','装备','卸下'].includes(t))){
        const header=ocr(image,[1420,5,475,85]);
        if(header.some(r=>parser.label(r.text)==='对比')&&header.some(r=>parser.label(r.text)==='圣遗物推荐'))kind='equipment';
    }
    return {kind,top,left,footer};
}
return {pixels,groups,grid,card,page,layouts,recentToggle,inferredCardRect,ownerBadge,panelStamp,selectedCell,stampChanged};
