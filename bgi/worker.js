const REQUEST='runtime/request.json';
const RESULT='runtime/result.json';
const parser=new Function(file.readTextSync('parser.js'))();
const mappings=JSON.parse(file.readTextSync('mappings.json'));
const timings=[];

function write(path,data){if(!file.writeTextSync(path,JSON.stringify(data)))throw Error('BGI could not persist '+path);}
function read(path){return JSON.parse(file.readTextSync(path));}
function ocr(image,rect,scale=1,binary=false){
    const started=Date.now();let inferAt;
    const cropped=image.deriveCrop(...rect);
    let enlarged=null,target=cropped;
    try {
        if(scale!==1||binary){
            let mat=cropped.srcMat.resize(new OpenCvSharp.OpenCvSharp.Size(cropped.width*scale,cropped.height*scale));
            if(binary){const gray=mat.cvtColor(OpenCvSharp.OpenCvSharp.ColorConversionCodes.BGR2GRAY);mat.dispose();mat=gray.threshold(180,255,OpenCvSharp.OpenCvSharp.ThresholdTypes.Binary);gray.dispose();}
            enlarged=new ImageRegion(mat,0,0);target=enlarged;
        }
        inferAt=Date.now();const results=target.findMulti(RecognitionObject.ocrThis),rows=[];
        for(let i=0;i<results.count;i++){
            const r=results[i];rows.push({text:String(r.text),x:r.x/scale+rect[0],y:r.y/scale+rect[1],width:r.width/scale,height:r.height/scale});
        }
        return rows;
    }finally{timings.push({rect,scale,binary,prepare_ms:(inferAt||Date.now())-started,ocr_ms:inferAt?Date.now()-inferAt:0,total_ms:Date.now()-started});if(enlarged)enlarged.dispose();cropped.dispose();}
}

async function run(){
    const started=Date.now();let result,operations;
    if(job.protocol!==1||!/^[-a-zA-Z0-9]{16,64}$/.test(job.id))throw Error('Invalid workbench request');
    const progress=data=>write('runtime/progress.json',{id:job.id,at:Date.now(),...data});
    try{
        const claims=Array.from(file.readPathSync('runtime/claims')).map(p=>String(p).replace(/\\/g,'/').split('/').pop());
        if(claims.includes(job.id+'.json'))throw Error('该作业已启动过，拒绝重复执行；请核对已有结果');
        write('runtime/claims/'+job.id+'.json',{id:job.id,kind:job.kind,started});
        const vision=new Function('parser','mappings','ocr',file.readTextSync('vision.js'))(parser,mappings,ocr);
        operations=new Function('job','parser','mappings','vision','ocr','read','progress',file.readTextSync('operations.js'))(job,parser,mappings,vision,ocr,read,progress);
        if(job.kind==='profile'){
            const samples=[];
            for(const rect of [[1300,95,605,695],[1308,115,493,590],[1320,415,475,280]]){
                for(let n=0;n<3;n++){
                    const captureAt=Date.now(),image=captureGameRegion(),capture_ms=Date.now()-captureAt;
                    try{const mark=timings.length;const rows=ocr(image,rect);samples.push({rect,capture_ms,rows:rows.length,timings:timings.slice(mark)});}finally{image.dispose();}
                }
            }
            result={status:'completed',samples,game_input:false};
            if(job.compareCards){
                const image=captureGameRegion();try{
                    const at=Date.now(),a=vision.card(image,'bag'),first_ms=Date.now()-at;
                    const secondAt=Date.now(),b=vision.card(image,'bag',{panelRect:[1300,95,605,695]});
                    result.comparison={inferred:vision.inferredCardRect(image,'bag'),first_ms,full_ms:Date.now()-secondAt,same:parser.signature(a.artifact)===parser.signature(b.artifact)};
                }finally{image.dispose();}
            }
        }else if(job.kind==='probe-replay'){
            const rows=[];
            for(const entry of job.cases){
                if(!/^runtime\/replays\/[-a-zA-Z0-9_/]+\.png$/.test(entry.image))throw Error('Replay path outside private work directory');
                const mat=file.readImageMatSync(entry.image);
                const image=new ImageRegion(mat,0,0);
                try{
                    let observation,error;
                    try{observation=vision.card(image,entry.kind||'equipment');}catch(e){error=String(e.message||e);}
                    rows.push({id:entry.id,width:image.width,height:image.height,...observation,error});
                }finally{image.dispose();}
                progress({stage:'replay',done:rows.length,total:job.cases.length});
            }
            result={status:'completed',rows};
        }else if(job.kind==='inspect'){
            const image=captureGameRegion();
            try{
                const regions={};for(const [key,rect] of Object.entries(job.regions)){regions[key]=ocr(image,rect);}
                const current=vision.page(image);let grid=null,card=null,error=null;
                if(current.kind==='unknown')file.writeImageSync('runtime/inspect-page-failure.png',image.srcMat);
                if(['bag','equipment'].includes(current.kind)){
                    grid=vision.grid(image,current.kind);
                    try{card=vision.card(image,current.kind);}catch(e){error=String(e.message||e);file.writeImageSync('runtime/inspect-failure.png',image.srcMat);}
                }
                result={status:'completed',width:image.width,height:image.height,regions,page:current,grid,card,error};
            }finally{image.dispose();}
        }else if(job.kind==='scan'){
            result=await operations.scan();
        }else if(job.kind==='equip'){
            const equipment=new Function('job','parser','mappings','vision','ops','read','write','progress',file.readTextSync('equipment.js'))(job,parser,mappings,vision,operations,read,write,progress);
            result=await equipment.equip();
        }else{
            throw Error('Unsupported BGI task; enhancement and material consumption are disabled');
        }
    }catch(error){result={status:'failed',error:String(error.message||error),stack:String(error.stack||'')};}
    finally{if(operations)operations.dispose();}
    write(RESULT,{protocol:1,id:job.id,engine:'BetterGI',version:getVersion(),seconds:(Date.now()-started)/1000,...result,
        timingSummary:{ocr_calls:timings.length,ocr_ms:timings.reduce((s,t)=>s+t.ocr_ms,0),prepare_ms:timings.reduce((s,t)=>s+t.prepare_ms,0)}});
    if(result.status==='failed')log.error('圣遗物工坊任务停止：{reason}',result.error);
}

return run();
