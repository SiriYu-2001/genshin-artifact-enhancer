const escapeHTML=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function createInventoryUI({api,catalog,selected,choose,refresh,scan,notify,instance}){
  const $=id=>document.getElementById(id);let preview=null,working=false,jobBusy=false;
  const captureKey='gg-import-pending-'+instance;
  let captureJob=null,finishing=false;
  const run=fn=>async(...args)=>{try{await fn(...args);}catch(e){notify(e.message,true);$('inventory-message').textContent=e.message;}finally{working=false;buttons();}};
  function buttons(){
    $('inventory-gg').disabled=working||jobBusy||finishing;
    $('inventory-file').disabled=working||jobBusy;$('inventory-scan').disabled=working||jobBusy;$('inventory-scan-all').disabled=working||jobBusy;
    $('inventory-import').disabled=working||jobBusy;$('inventory-confirm').disabled=working||jobBusy||!preview?.can_import;
  }
  function render(){
    const entries=catalog().snapshots;
    $('inventory-snapshot').innerHTML=entries.length?entries.map(s=>{
      const source=(s.label||'游戏扫描').replace(/^GOODScanner · /,'');
      return `<option value="${escapeHTML(s.id)}">${escapeHTML(s.date)} · ${Number(s.five_star).toLocaleString('zh-CN')} 件五星 · ${escapeHTML(source)}</option>`;
    }).join(''):'<option value="">还没有库存</option>';
    $('inventory-snapshot').value=selected();
    const s=entries.find(x=>x.id===selected());
    $('inventory-next').disabled=!s;
    $('inventory-snapshot').disabled=!entries.length;
    $('inventory-current').textContent=s
      ? `已选择 ${Number(s.five_star).toLocaleString('zh-CN')} 件五星圣遗物${s.ownership_stale?' · 装备归属可能已变化':''}`
      : '从下方选择一种导入方式，开始配置你的圣遗物。';
    $('page-inventory').classList.toggle('has-inventory',Boolean(s));
  }
  async function fileSelected(file){
    if(!file)return;
    if(file.size>10*1024*1024)throw Error('JSON 文件最大 10 MiB');
    working=true;preview=null;buttons();$('inventory-message').textContent='正在检查文件内容…';
    const content=await file.text();preview=await api('/api/inventory/import',{action:'preview',filename:file.name,content});
    const p=preview;
    $('inventory-preview').hidden=false;
    $('inventory-preview-body').innerHTML=`<h3>${escapeHTML(file.name)}</h3><p>${escapeHTML(p.format)} · 文件 ${p.total} 件 · 接收 ${p.accepted} 件五星 · 跳过 ${p.skipped_non_five} 件低星</p><p>满级 ${p.mature} 件 · 定制 ${p.defined} 件 · 开始培养时需核实来源 ${p.unknown_kind} 件 · 缺少第四词条 ${p.missing_preview} 件</p><p class="small muted">装备归属未知 ${p.unknown_owner} 件；莫娜标记忽略 ${p.excluded} 件；相同属性的额外物品 ${p.identical_extra} 件（分别保留）。</p>${p.error_count?`<p class="warning">${p.error_count} 件数据需要修正，尚未写入库存。</p><ul>${p.errors.map(e=>`<li>${escapeHTML(e.item)}：${escapeHTML(e.reason)}</li>`).join('')}</ul>`:''}${p.unknown_kind?`<p class="small muted">这份文件没有完整的定制标记。程序会在游戏中核实来源，普通圣遗物可继续培养。</p>`:""}<p class="small muted">${escapeHTML(p.scope)}</p>`;
    if(p.full_roll_history!=null){
      const note=document.createElement('p');
      note.textContent=`含完整逐次档位的五星圣遗物有 ${p.full_roll_history} 件，可用于启圣之尘计算。`;
      $('inventory-preview-body').append(note);
    }
    $('inventory-message').textContent=p.can_import?'检查完成，确认后保存到本地库存。':'请修正文件中的错误后重新导入。';
    $('inventory-preview').scrollIntoView?.({block:'nearest'});
    working=false;buttons();
  }
  $('inventory-import').onclick=()=>$('inventory-file').click();
  $('inventory-file').onchange=run(async e=>{const file=e.target.files[0];e.target.value='';await fileSelected(file);});
  const drop=$('inventory-drop');drop.ondragover=e=>{e.preventDefault();drop.classList.add('drag-over');};
  drop.ondragleave=()=>drop.classList.remove('drag-over');
  drop.ondrop=run(async e=>{e.preventDefault();drop.classList.remove('drag-over');await fileSelected(e.dataTransfer.files[0]);});
  $('inventory-confirm').onclick=run(async()=>{
    working=true;buttons();const result=await api('/api/inventory/import',{action:'commit',preview:preview.preview});
    await refresh();choose(result.snapshot_id);preview=null;render();$('inventory-preview').hidden=true;
    $('inventory-message').textContent=result.duplicate?'这份库存已经导入，已选中原有记录。':'库存已保存。下一步选择角色预设，或编辑评分和主属性。';
    notify(result.duplicate?'已选择已有库存':'库存导入成功');
  });
  $('inventory-snapshot').onchange=e=>{choose(e.target.value);render();};
  $('inventory-scan').onclick=run(()=>scan('current'));$('inventory-scan-all').onclick=run(()=>scan('all'));
  $('inventory-gg').onclick=run(async()=>{
    working=true;buttons();
    const job=await api('/api/jobs',{kind:'gg-import'});
    captureJob=job.id;window.sessionStorage.setItem(captureKey,job.id);
    preview=null;$('inventory-preview').hidden=true;jobBusy=true;
    $('inventory-gg-status').textContent='正在启动 GGScanner，请稍候。';
    $('inventory-gg-stop').disabled=false;$('inventory-gg-stop').hidden=false;
  });
  $('inventory-gg-stop').onclick=run(async()=>{
    if(!captureJob)return;
    $('inventory-gg-stop').disabled=true;
    await api('/api/stop',{kind:'gg-import',job_id:captureJob});
    $('inventory-gg-status').textContent='正在关闭本次采集器。';
  });
  async function state(s){
    const job=s.job;
    if(job?.kind!=='gg-import'){
      if(s.busy&&!jobBusy)$('inventory-message').textContent='有任务正在运行。请先停止任务，确认已停止后再导入 JSON。';
      else if(!s.busy&&jobBusy)$('inventory-message').textContent='任务已结束，可以导入 JSON 或重新扫描。';
      $('inventory-gg-stop').hidden=true;captureJob=null;
    }else{
      const active=job.status==='running'&&s.busy;
      captureJob=active?job.id:null;
      $('inventory-gg-stop').hidden=!active;$('inventory-gg-stop').disabled=!!s.stopping;
      let msg='正在启动 GGScanner，请稍候。';
      if(active){
        for(const line of [...job.logs].reverse()){
          try{const p=JSON.parse(line);if(p.phase?.startsWith('gg_')&&p.message){msg=p.message;break;}}catch{}
        }
        if(s.stopping)msg='正在关闭本次采集器。';
      }else if(job.status==='completed'&&job.result?.snapshot_id){
        const r=job.result;
        msg=`已保存 ${r.five_star} 件五星，其中 ${r.full_roll_history} 件带完整档位，${r.mature} 件已满级。`;
        if(window.sessionStorage.getItem(captureKey)===job.id&&!finishing){
          finishing=true;
          try{
            await refresh();
            if(catalog().snapshots.some(x=>x.id===r.snapshot_id)){
              choose(r.snapshot_id);render();window.sessionStorage.removeItem(captureKey);
            }
          }finally{finishing=false;}
        }
      }else{
        msg=job.status==='stopped'?'本次导入已取消。':(job.result?.error||'精确导入失败，请重试或选择已有 JSON。');
        if(window.sessionStorage.getItem(captureKey)===job.id)window.sessionStorage.removeItem(captureKey);
      }
      $('inventory-gg-status').textContent=msg;
    }
    jobBusy=s.busy;buttons();
  }
  return {render,state,previewFile:run(fileSelected)};
}
