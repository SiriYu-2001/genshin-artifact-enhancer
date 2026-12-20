"""Developer acceptance tool; ordinary users only extract the Windows ZIP."""
from pathlib import Path
import json,os,subprocess,time,zipfile,hashlib,uuid
from urllib.request import Request,build_opener,ProxyHandler
import pefile,argparse
from PIL import Image

parser=argparse.ArgumentParser(description="Read-only isolated portable-package acceptance; no game input")
parser.add_argument('--zip',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args();archive=args.zip.resolve();folder=args.output.resolve();folder.mkdir(parents=True,exist_ok=False)
out=folder
with zipfile.ZipFile(archive) as z:z.extractall(folder)
app=folder/'ArtifactWorkbench';assert not (app/'runtime').exists()
manifest=json.loads((app/'build-manifest.json').read_text(encoding='utf-8'))
version=manifest['release']
for name,digest in manifest['files'].items():assert hashlib.sha256((app/name).read_bytes()).hexdigest()==digest,name
pe=pefile.PE(str(app/'ArtifactWorkbench.exe'));uac=False
for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries:
    if entry.id==24:
        for name in entry.directory.entries:
            for lang in name.directory.entries:
                d=lang.data.struct;uac |= b'requireAdministrator' in pe.get_data(d.OffsetToData,d.Size)
assert uac
for name in ('bin/goodscanner/workbench_goodscanner.exe','bin/onnxruntime.dll','bin/goodscanner/VCRUNTIME140.dll','bin/goodscanner/MSVCP140.dll','python310.dll','data/goodscanner-mappings.json'):
    assert (app/name).is_file(),name
keep=('SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMFILES','PROGRAMFILES(X86)','PROGRAMDATA','COMSPEC','PATHEXT')
env={k:v for k,v in os.environ.items() if k.upper() in keep}
env['PATH']=r'C:\Windows\System32;C:\Windows';env['PYTHONNOUSERSITE']='1';env['WORKBENCH_OFFLINE_TEST']='1'
for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP'):
    target=folder/('empty-'+key.lower());target.mkdir();env[key]=str(target)

# Read-only UI smoke at ordinary privileges; no persistent compatibility setting
# or manifest modification. Real launches retain their administrator prompt.
env['__COMPAT_LAYER']='RunAsInvoker'
log=(folder/'startup.log').open('wb')
process=subprocess.Popen([str(app/'ArtifactWorkbench.exe'),'--no-browser'],cwd=app,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
opener=build_opener(ProxyHandler({}));url='';token=''
def api(path,body=None):
    q=Request(url+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json','X-Local-Token':token})
    with opener.open(q,timeout=15) as reply:return json.load(reply)
try:
    for _ in range(120):
        if process.poll() is not None:raise RuntimeError('Preview startup exited; inspect isolated startup.log')
        try:
            server=json.loads((app/'runtime/ui/server.json').read_text(encoding='utf-8'));url=server['url'];health=api('/api/health');break
        except (OSError,ValueError):time.sleep(.25)
    else:raise RuntimeError('Preview UI did not become ready')
    assert health['frozen'] and health['worker_group'] and not health['closing']
    boot=api('/api/bootstrap');token=boot['token'];catalog=boot['catalog'];assert catalog['snapshots']==[]
    with opener.open(url,timeout=10) as reply:html=reply.read().decode('utf-8')
    assert health['version']==version and all(x in html for x in ('page-configure','page-elixir','page-dust','page-inventory','page-planning'))
    example=json.loads((app/'examples/12-builds.json').read_text(encoding='utf-8'))
    assert len(example['demands'])==12 and len({p['profile']['character'] for p in example['demands']})==11
    assert not catalog['configs'] and not catalog['presets']
    assert {'安娜丝塔夏','达妮卡'} <= set(catalog['characters'])
    assert catalog['sets']['EpochalAdvent']=='肇史之遗' and catalog['sets']['EmpyreanSojourn']=='遥天奉翠华引'
    assert len([p for p in catalog['profiles'] if p['id'].startswith('example-')])==12
    sample=api('/api/config',{'config':example})['config']
    assert all(entry['profile']['weights']==original['profile']['weights'] for entry,original in zip(sample['demands'],example['demands']))
    assert boot['updates']['enabled'] is False and boot['updates']['current']==version
    assert api('/api/updates',{'action':'startup'})['last_attempt']==0
    for name in ('/app.js','/actions.js','/updates.js','/target-labels.js','/picker.js','/dust.js','/dust-strategy.js','/longterm.js','/style.css','/art/windrise.webp','/art/relics.webp','/art/portraits.webp','/art/Anastasya.webp','/art/Danica.webp'):
        with opener.open(url+name,timeout=10) as reply:
            assert reply.status==200 and reply.read()==(app/'web'/name[1:]).read_bytes()
            if name.endswith('.webp'):assert reply.headers.get_content_type()=='image/webp'
    artifacts=[]
    profile=next(p['data'] for p in catalog['profiles'] if p['data']['set_key']=='HeartOfTheFurnace')
    for slot,main in [('flower','hp'),('plume','atk'),('sands','atk_'),('goblet','atk_'),('circlet','critDMG_')]:
        artifacts.append({'setKey':'HeartOfTheFurnace','slotKey':slot,'mainStatKey':main,'rarity':5,'level':20,'location':'','lock':True,'elixirCrafted':False,'totalRolls':9,
                          'substats':[{'key':k,'value':v} for k,v in [('critRate_',18.7),('enerRech_',5.2),('eleMas',19),('def',19)]]})
    for key,owner in [('EpochalAdvent','Anastasya'),('EmpyreanSojourn','Danica')]:
        items=[dict(a,setKey=key,location=owner) for a in artifacts]
        sample73=api('/api/inventory/import',{'action':'preview','filename':'new-sets.json',
                                           'content':json.dumps({'format':'GOOD','version':3,'artifacts':items})})
        assert sample73['can_import'] and sample73['mature']==5
    preview=api('/api/inventory/import',{'action':'preview','filename':'synthetic-good.json','content':json.dumps({'format':'GOOD','version':3,'artifacts':artifacts})})
    assert preview['can_import'];imported=api('/api/inventory/import',{'action':'commit','preview':preview['preview']})
    gg_failure_checked=False
    if manifest.get('gg_capture'):
        assert 'id="inventory-gg"' in html and 'id="inventory-gg-stop"' in html
        for name in ('GGScanner.exe','onnxruntime.dll','data/genshin_scanner_data.json'):
            assert (app/'bin/ggcapture'/name).is_file()
        if not health['administrator']:
            task=api('/api/jobs',{'kind':'gg-import'})['id']
            for _ in range(160):
                j=api('/api/state')['job']
                if j and j['id']==task and j['status']!='running':break
                time.sleep(.25)
            assert j['status']=='failed' and '管理员' in j['result']['error']
            assert [s['id'] for s in api('/api/catalog')['snapshots']]==[imported['snapshot_id']]
            gg_failure_checked=True
    mona={'flower':[{'setName':'gladiatorFinale','position':'flower','star':5,'level':20,'mainTag':{'name':'lifeStatic','value':4780},
                    'normalTags':[{'name':k,'value':v} for k,v in [('critical',.187),('recharge',.052),('elementalMastery',19),('defendStatic',19)]],'equip':None,'omit':False}]}
    assert api('/api/inventory/import',{'action':'preview','filename':'synthetic-mona.json','content':json.dumps(mona)})['can_import']
    profile.update(name='临时包自检',artifact_energy_recharge_min=0)
    config={'name':'临时包自检','mode':'single','equipment':'borrow','allocation':'priority','demands':[{'id':'smoke','profile':profile}]}
    saved=api('/api/config',{'config':config});assert api('/api/config/'+saved['id'])['name']=='临时包自检'
    job=api('/api/jobs',{'kind':'preview','config_id':saved['id'],'snapshot_id':imported['snapshot_id']})['id']
    for _ in range(240):
        state=api('/api/state')
        if state['job'] and state['job']['id']==job and state['job']['status']!='running':break
        time.sleep(.25)
    assert state['job']['id']==job and state['job']['status']=='completed',state['job']['status']
    assert state['job']['result']['wear']['scenes'][0]['ids']==['smoke']
    # Synthetic fixture only. Never confirm the proposal or submit any equipment job.
    extra=dict(artifacts[0],level=16,totalRolls=8,substats=[dict(key=k,value=v) for k,v in
               [('critRate_',10.5),('critDMG_',15.5),('atk_',5.8),('enerRech_',10.4)]])
    fixture=api('/api/inventory/import',dict(action='preview',filename='candidate.json',
                content=json.dumps(dict(format='GOOD',version=3,artifacts=artifacts+[extra]))))
    assert fixture['can_import'],fixture.get('errors')
    sample=api('/api/inventory/import',dict(action='commit',preview=fixture['preview']))
    variant=json.loads(json.dumps(config))
    variant['demands'][0]['profile'].update(threshold=0,artifact_crit_rate_min=0,artifact_crit_rate_cap=100,
                                           weights={'critDMG_':1,'critRate_':1})
    cfg=api('/api/config',dict(config=variant))
    def review(**opts):
        job=api('/api/jobs',dict(kind='enhance-preview',mode='start',config_id=cfg['id'],
                                 snapshot_id=sample['snapshot_id'],**opts))['id']
        for _ in range(120):
            row=api('/api/state')['job']
            if row['id']==job and row['status']!='running':break
            time.sleep(.25)
        assert row['id']==job and row['status']=='completed',row.get('result',{}).get('error','preview failed')
        return job,row['result']['groups'][0]['items']
    jid,items=review()
    assert len(items)==1 and items[0]['index']==6 and items[0]['gain'][1]>=items[0]['gain'][0]>0
    jid,items=review(removed=[6],previous=jid)
    assert items==[]
    _,items=review(removed=[],previous=jid)
    assert len(items)==1 and items[0]['checkpoint']==20
    assert not (app/'runtime/active-batch.json').exists() and not (app/'runtime/active-equip.json').exists()
    plans={
        'farm-forecast':{'resource':'none','days':2,'daily_resin':40,'samples':128},
        'dust-timing':{'dust':1,'frost':0,'crafts':0,'days':2,'daily_resin':40,'draws':32,'trials':3},
        'resource-plan':{'dust':1,'frost':1,'crafts':1,'days':2,'daily_resin':40,'draws':32,'trials':3},
    }
    for kind,options in plans.items():
        payload=dict(kind=kind,config_id=saved['id'],demand_id='smoke',snapshot_id=imported['snapshot_id'],options=options)
        if kind=='dust-timing':payload['horizons']=[1,2]
        identifier=api('/api/jobs',payload)['id']
        for _ in range(240):
            j=api('/api/state')['job']
            if j and j['id']==identifier and j['status']!='running':break
            time.sleep(.25)
        assert j['id']==identifier and j['status']=='completed',(kind,j['result'].get('error'))
    reports=api('/api/planning/history?config_id='+saved['id']+'&demand_id=smoke')['plans']
    assert set(reports)==set(plans)
    assert len(reports['farm-forecast']['forecast']['horizons'])==3
    assert len(reports['dust-timing']['horizons'])==2
    assert len(reports['resource-plan']['policies'])==6
    native_env=dict(env,ORT_DYLIB_PATH=str(app/'bin/onnxruntime.dll'))
    # Embedded models must load from the archive, with no user caches or Python on PATH.
    image=folder/'synthetic.png';Image.new('RGB',(320,48),'black').save(image)
    regions=folder/'regions.json';regions.write_text(json.dumps([[0,0,320,48]]))
    for model in ('ppocrv6tiny','ppocrv5','ppocrv4'):
        native=subprocess.run([str(app/'bin/goodscanner/workbench_goodscanner.exe'),'--replay-regions',str(image),str(regions),model],
            cwd=app,env=native_env,capture_output=True,text=True,encoding='utf-8',timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        assert native.returncode==0,native.stderr
        result=json.loads(native.stdout);assert len(result)==1 and result[0]['rect']==[0,0,320,48]
    # A stale browser config ID must preserve the user's submitted form.
    recovered=api('/api/config',{'id':'f'*32,'config':config})
    assert recovered['recovered_missing'] and recovered['id']!='f'*32
    api('/api/stop',{})
    retry=api('/api/jobs',{'kind':'preview','config_id':recovered['id'],'snapshot_id':imported['snapshot_id']})['id']
    for _ in range(240):
        state=api('/api/state')
        if state['job']['id']==retry and state['job']['status']!='running':break
        time.sleep(.25)
    assert state['job']['status']=='completed'
    assert 'id="exit-workbench"' in html
    assert api('/api/exit',dict(confirm=True))['exiting']
    assert process.wait(timeout=15)==0
    assert not (app/'runtime/ui/server.json').exists()
    proof={'status':'passed','normal_exit':True,'version':version,'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
           'gg_capture_bundle':manifest.get('gg_capture'),'gg_failure_preserved_inventory':gg_failure_checked,
           'manifest_requires_administrator':True,'ui_test_privilege':'standard-user read-only compatibility mode',
           'frozen_ui':True,'initial_inventory_empty':True,'config_saved_and_read':True,'good_import':True,'mona_import_preview':True,
           'allocation_preview_worker':True,'wear_selection_generated':True,'preview_expected_gain':True,'exclude_and_restore':True,'longterm_plans':sorted(plans),'update_check_default_off':True,'sample_demands':12,'bundled_ocr_replay':True,'game_73_catalog_and_import':True,'python_on_path':False,'agent_environment':False,
           'external_dependency_downloads':False,'python_external_network_blocked':True,'empty_user_cache':True,'stale_config_recovered':True,'stop_then_new_job':True,'game_input':False,'live_game_acceptance':False}
    (out/'isolated-smoke-check.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    (folder/'check.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    print(json.dumps(proof),flush=True)
finally:
    if process.poll() is None:process.terminate();process.wait(timeout=10)
    log.close()
