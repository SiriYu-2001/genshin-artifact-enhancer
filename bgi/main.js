// One user start connects BGI to the local workbench. Job logic reloads only
// between jobs, so development and later runs do not need repeated UI starts.
(async function () {
    function read(path){return JSON.parse(file.readTextSync(path));}
    function write(path,value){if(!file.writeTextSync(path,JSON.stringify(value)))throw Error('Cannot persist '+path);}
    // Reconnecting never replays a job left behind by a crash.
    let last='';try{last=read('runtime/request.json').id||'';}catch{}
    log.info('圣遗物工坊：BGI 执行器已连接，等待任务；强化功能尚未开放。');
    try{
        while(true){
            write('runtime/connection.json',{protocol:1,state:'ready',at:Date.now(),version:getVersion()});
            let job;try{job=read('runtime/request.json');}catch{}
            if(job && job.id!==last){
                last=job.id;
                if(job.kind==='disconnect')break;
                const code=file.readTextSync('worker.js');
                write('runtime/connection.json',{protocol:1,state:'working',id:job.id,at:Date.now(),version:getVersion()});
                try{await new Function('job',code)(job);}
                catch(error){write('runtime/result.json',{protocol:1,id:job.id,engine:'BetterGI',status:'failed',error:String(error.message||error),stack:String(error.stack||'')});}
            }
            await sleep(250);
        }
    }finally{write('runtime/connection.json',{protocol:1,state:'disconnected',at:Date.now()});}
})();
