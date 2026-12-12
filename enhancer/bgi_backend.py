"""BGI is the sole image/input owner. This client only exchanges job records."""
from pathlib import Path
from datetime import datetime
import hashlib,json,os,shutil,sqlite3,time,uuid

ROOT=Path(__file__).resolve().parents[1]
GROUP='ArtifactWorkbenchBGI'
PROTOCOL=1

def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    os.replace(temp,path)

class BgiClient:
    def __init__(self,bgi_root=None,workbench_root=None):
        self.workbench=Path(workbench_root or ROOT)
        settings=self.workbench/'runtime/execution-backend.json'
        configured=read(settings) if settings.exists() else {}
        self.root=Path(bgi_root or os.environ.get('ARTIFACT_BGI_ROOT') or configured.get('bgi_root',r'C:\Program Files\BetterGI')).resolve()
        self.script=self.root/'User/JsScript'/GROUP
        self.runtime=self.script/'runtime'
        self.evidence=self.workbench/'runtime/bgi'

    def connection(self):
        try:state=read(self.runtime/'connection.json')
        except (OSError,ValueError):return {'state':'disconnected'}
        if state.get('state')=='ready' and time.time()*1000-state.get('at',0)>5000:state['state']='disconnected'
        return state

    def deploy(self):
        from .game_lease import GameLease
        with GameLease():return self._deploy()

    def _deploy(self):
        if not (self.root/'BetterGI.exe').is_file():raise FileNotFoundError('请选择已安装的 BetterGI 0.66.0 或兼容版本')
        self.runtime.mkdir(parents=True,exist_ok=True)
        for name in ('claims','acks','transactions','failures'):(self.runtime/name).mkdir(exist_ok=True)
        try:connection=read(self.runtime/'connection.json')
        except (OSError,ValueError):connection={}
        if connection.get('state')=='working':raise RuntimeError('BGI 作业运行中，不能替换执行器文件')
        for path in (ROOT/'bgi').rglob('*'):
            if path.is_file() and 'runtime' not in path.relative_to(ROOT/'bgi').parts:
                dst=self.script/path.relative_to(ROOT/'bgi');dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dst)
        group={'name':GROUP,'index':9999,'config':{},'projects':[{'name':'圣遗物工坊 BGI 执行器','folderName':GROUP,
                'type':'Javascript','status':'Enabled','runNum':1,'index':0}]}
        write(self.root/'User/ScriptGroup'/f'{GROUP}.json',group)

    def verify_deployment(self):
        for source in (ROOT/'bgi').rglob('*'):
            if source.is_file() and 'runtime' not in source.relative_to(ROOT/'bgi').parts:
                deployed=self.script/source.relative_to(ROOT/'bgi')
                if not deployed.is_file() or hashlib.sha256(source.read_bytes()).digest()!=hashlib.sha256(deployed.read_bytes()).digest():
                    raise RuntimeError('BGI 连接脚本版本不匹配，请在“识别与运行”重新安装连接脚本')

    def persist_intent(self,identifier,nonce,intent):
        self.evidence.mkdir(parents=True,exist_ok=True)
        payload=json.dumps(intent,ensure_ascii=False,sort_keys=True,allow_nan=False)
        with sqlite3.connect(self.evidence/'journal.sqlite3',timeout=5) as db:
            db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
            db.execute('CREATE TABLE IF NOT EXISTS operations(nonce TEXT PRIMARY KEY, job_id TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, receipt TEXT)')
            existing=db.execute('SELECT job_id,payload FROM operations WHERE nonce=?',(nonce,)).fetchone()
            if existing and existing!=(identifier,payload):raise ValueError('BGI operation ID reused with different parameters')
            db.execute('INSERT OR IGNORE INTO operations VALUES(?,?,?,?,?,NULL)',(nonce,identifier,payload,'pending',time.time()))

    def start_group(self):
        connection=self.runtime/'connection.json'
        for _ in range(12):
            try:state=read(connection)
            except (OSError,ValueError):state={}
            if state.get('state')=='ready' and time.time()*1000-state.get('at',0)<5000:return
            time.sleep(.05)
        raise RuntimeError('请先在 BGI 调度器运行 ArtifactWorkbenchBGI 连接脚本；0.66.0 的已运行实例不能通过命令行启动配置组')

    def run(self,kind,payload,*,timeout=180,progress=lambda _:None):
        from .game_lease import GameLease
        with GameLease():return self._run(kind,payload,timeout=timeout,progress=progress)

    def _run(self,kind,payload,*,timeout=180,progress=lambda _:None):
        if kind not in ('probe-replay','profile','inspect','scan','equip'):
            raise ValueError('BGI 强化尚未验收，禁止任何强化或素材消耗请求')
        identifier=uuid.uuid4().hex
        directory=self.evidence/(datetime.now().strftime('%Y%m%d-%H%M%S-')+identifier[:8]);directory.mkdir(parents=True)
        self.start_group()
        self.verify_deployment()
        request=dict(payload,protocol=PROTOCOL,id=identifier,kind=kind)
        lease=self.runtime/'leases'/identifier;lease.mkdir(parents=True)
        def heartbeat():write(lease/f'{int(time.time()*1000)+15000}.json',{'id':identifier})
        heartbeat();write(directory/'request.json',request)
        write(self.evidence/'active.json',{'id':identifier,'kind':kind,'directory':str(directory),'bgi_root':str(self.root),'status':'running'})
        write(self.runtime/'request.json',request)
        deadline=time.monotonic()+timeout;last=None;beat=0
        while time.monotonic()<deadline:
            result_path=self.runtime/'result.json'
            if result_path.exists():
                try:result=read(result_path)
                except (OSError,ValueError):result={}
                if result.get('id')==identifier:
                    result['directory']=str(directory)
                    write(directory/'result.json',result)
                    write(self.evidence/'active.json',{'id':identifier,'kind':kind,'directory':str(directory),'bgi_root':str(self.root),'status':result.get('status')})
                    if result.get('status')!='completed':raise RuntimeError(result.get('error','BGI task failed'))
                    return result
            from .job_control import stop_requested
            if stop_requested(self.workbench):
                write(lease/'stop.json',{'id':identifier})
                raise RuntimeError('已请求 BGI 停止；不会重发任务')
            if time.monotonic()-beat>=1:
                heartbeat();beat=time.monotonic()
                for old in lease.glob('*.json'):
                    if old.stem.isdecimal() and int(old.stem)<int(time.time()*1000)-20000:
                        try:old.unlink()
                        except OSError:pass
            try:state=read(self.runtime/'progress.json')
            except (OSError,ValueError):state=None
            if state and state.get('id')==identifier and state.get('stage')=='awaiting_persistence':
                intent=state.get('intent',{});nonce=state.get('nonce','')
                from .loadouts import fingerprint
                index=intent.get('index')
                allowed=kind=='equip' and intent.get('kind')=='equip' and type(index) is int and 0<=index<200 and nonce==identifier+'-'+str(index)
                assigned=[r for r in payload.get('loadouts',[]) if r.get('aliases')==intent.get('aliases')]
                allowed=allowed and len(assigned)==1 and intent.get('allowBorrow')==(assigned[0].get('allowBorrow') is True)
                if allowed:allowed=any(fingerprint(a)==fingerprint(intent.get('artifact',{})) for a in assigned[0]['items'])
                if not allowed:
                    write(lease/'stop.json',{'id':identifier});raise ValueError('BGI 请求的穿戴事务不属于冻结计划')
                self.persist_intent(identifier,nonce,intent)
                write(directory/'intents'/f'{nonce}.json',intent)
                ack=self.runtime/'acks'/f'{nonce}.json'
                if not ack.exists():write(ack,{'id':identifier,'nonce':nonce,'allowed':True})
            if state and state.get('id')==identifier and state!=last:progress(state);last=state
            time.sleep(.25)
        write(lease/'stop.json',{'id':identifier})
        raise TimeoutError('BGI 请求超时，已请求停止，未重发')

    def stop(self):
        try:active=read(self.evidence/'active.json')
        except (OSError,ValueError):return {'requested':False}
        identifier=active.get('id','')
        if len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):raise ValueError('Invalid active BGI job')
        if active.get('status')!='running':return {'requested':False}
        write(self.runtime/'leases'/identifier/'stop.json',{'id':identifier})
        return {'requested':True,'id':identifier}

    def replay(self,cases,regions,**kwargs):
        session=uuid.uuid4().hex;folder=self.runtime/'replays'/session;folder.mkdir(parents=True)
        entries=[]
        for i,case in enumerate(cases):
            src=Path(case['image']);dst=folder/f'{i}.png'
            if src.suffix.lower()!='.png':raise ValueError('Replay inputs must be original PNG frames')
            shutil.copy2(src,dst)
            entries.append({'id':str(i),'image':f'runtime/replays/{session}/{i}.png','regions':regions,'kind':case.get('kind','equipment')})
        return self.run('probe-replay',{'cases':entries},**kwargs)

def scan_inventory(scope='current'):
    from .model import Artifact,Stat
    from .import_inventory import legal_stat
    client=BgiClient()
    result=client.run('scan',{'scope':scope},timeout=7200,
        progress=lambda p:print(json.dumps({'phase':'scanning','backend':'BGI','scope':scope,'completed':p.get('visited',0),**p},ensure_ascii=False),flush=True))
    if result.get('complete') is not True:raise RuntimeError('BGI 扫描未完整结束，未发布库存快照')
    rows=[]
    for index,a in enumerate(result['artifacts'],1):
        # Validate observations without doing OCR or inventing unknown fields.
        item=Artifact(str(index),a['set_key'],a['slot'],a['main'],a['level'],tuple(Stat.from_dict(s) for s in a['substats']),5,special='ordinary')
        item.validate()
        if any(not legal_stat(s.key,float(s.value),a['level'],s.pending) for s in item.stats):raise RuntimeError('BGI 库存包含不合法的词条档位，未发布快照')
        rows.append({'index':index,'setKey':a['set_key'],'slotKey':a['slot'],'mainStatKey':a['main'],'level':a['level'],
                     'rarity':5,'name':a['name'],'substats':a['substats'],'lock':True,'lock_known':False,
                     'equip_raw':(a['equipped']+'已装备' if a['equipped'] else '') if a.get('ownerKnown') else '无法核实装备归属',
                     'special':a.get('enhancement_kind')=='defined','enhancement_kind':a.get('enhancement_kind','unknown'),'excluded':False})
    directory=ROOT/'runtime/bgi/scans'/('scan-'+result['id']);directory.mkdir(parents=True)
    write(directory/'enhancer-artifacts.json',rows);write(directory/'scan-count.json',{'requested':len(rows)})
    write(directory/'bgi-info.json',{'scope':scope,'complete':True,'account_complete':result.get('accountComplete',False),
          'visited':result['visited'],'skipped_lower':result['skippedLower'],'termination':result['termination'],
          'unknown_owner':sum(not a.get('ownerKnown') for a in result['artifacts'])})
    return directory

def apply_loadouts(library_path,ids,scan,updates=None,policy='strict',*,full_audit=False):
    from .loadouts import plan_file,load_library,fingerprint
    plan=plan_file(library_path,ids,scan,updates,policy)
    if plan['status']=='blocked':raise RuntimeError('配装目标缺失、重复或存在冲突')
    library=load_library(library_path);loadouts=[]
    for identifier in ids:
        entry=library['loadouts'][identifier][-1]
        loadouts.append({'id':identifier,'aliases':entry.get('character_aliases',[entry['character']]),
             'allowBorrow':entry.get('equipment_policy')=='borrow',
             'items':[dict(i['attributes'],name=i['name']) for i in entry['items']]})
    client=BgiClient();result=client.run('equip',{'loadouts':loadouts},timeout=3600,
        progress=lambda p:print(json.dumps({'phase':'bgi_equipment',**{k:v for k,v in p.items() if k!='intent'}},ensure_ascii=False),flush=True))
    if not result.get('verified') or len(result.get('loadouts',[]))!=len(loadouts):raise RuntimeError('BGI 穿戴回执不完整')
    checked=[]
    for requested,actual in zip(loadouts,result['loadouts']):
        if actual['id']!=requested['id'] or len(actual['items'])!=5:raise RuntimeError('BGI 穿戴回执与目标角色不符')
        verified=[]
        for target,item in zip(requested['items'],actual['items']):
            a=item['attributes']
            if fingerprint(a)!=fingerprint(target) or a.get('equipped') not in requested['aliases'] or a.get('action')!='卸下':
                raise RuntimeError('BGI 穿戴回执缺少同帧完整属性或装备归属')
            verified.append({'slot':a['slot'],'fingerprint':fingerprint(a),'owner':a['equipped'],'attributes':a})
            item.update(slot=a['slot'],name=a['name'])
        checked.append(dict(actual,verified=verified))
    output={'status':'verified','backend':'BGI','loadouts':checked,'directory':result['directory']}
    write(ROOT/'runtime/active-equip.json',output)
    if full_audit:
        audit=client.run('equip',{'loadouts':loadouts,'verifyOnly':True},timeout=3600)
        if not audit.get('verified') or audit.get('changed')!=0:raise RuntimeError('BGI 第二遍穿戴核验未通过')
    return output
