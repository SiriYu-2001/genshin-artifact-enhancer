"""Loopback-only local control panel with one background operation at a time."""
from collections import deque
from datetime import datetime
import hashlib
import os
import traceback
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse
import uuid

from .navigation import ROOT
from .batch import save
from .ui_config import compile_config,MAINS
from .model import MEANS,ROLLS
from .sets import SET_LABELS
from . import gg_capture, upgrade_review, result_equipment
from .update_check import UpdateCheck

ASSETS=Path(__file__).resolve().parents[1]/'web'
PLANNING_JOBS=('farm-forecast','dust-timing','resource-plan')
PASSIVE_JOBS=(upgrade_review.KIND,'preview','elixir','dust','reshape-watch',*PLANNING_JOBS)


def read(path,default=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return default


def public_report(data):
    if not data:return None
    if data.get('kind') == upgrade_review.KIND:
        return data
    if data.get('kind')=='farm-forecast':
        return {k:data[k] for k in ('kind','status','error','character','set_label','demand_name','options','forecast') if k in data}
    if data.get('kind')=='reshape-guide':
        return {k:data[k] for k in ('kind','status','error','guide','options','message','spent') if k in data}
    if data.get('kind')=='dust-timing':
        return {k:data[k] for k in ('kind','status','error','character','demand_name','options','today','horizons') if k in data}
    if data.get('kind')==gg_capture.KIND:
        return {k:data[k] for k in ('kind','status','error','snapshot_id','five_star','full_roll_history',
                                     'mature','skipped_lower_rarity','duplicate') if k in data}
    if data.get('kind')=='resource-plan':
        return {k:data[k] for k in ('kind','status','character','demand_name','options','baseline','next','base_notes','inventory',
                                     'policies','empirical_pareto','recommended_policy','pilot_trials','pilot_joint_minus_greedy','method','scope') if k in data}
    if data.get('kind')=='dust':
        return {k:data[k] for k in ('kind','status','character','demand_name','set_label','options','baseline','reserved_count',
            'crit_cap','current_transitions','inventory','deferred','scope','rankings','candidate_count','deferred_count','incompatible_count','message','target_score','longterm','guide') if k in data}
    if data.get('kind')=='elixir':
        return {k:data[k] for k in ('kind','status','character','demand_name','demand_id','set_label','options',
            'remaining','baseline','reserved_count','p_four','p_three','scope','configuration','message','rankings','resource_comparison','longterm') if k in data}
    if 'report' in data:
        result=public_report(data['report']);result['status']=data.get('status',result.get('status'))
        if data.get('equipment'):result['equipment']=public_report(data['equipment']).get('equipment',[])
        for k in ('wear','review_needed','error'):
            if data.get(k):result[k]=data[k]
        return result
    keys=('status','wear','scores','items','confirmations','conflicts','shared_items','transfers','blocked_demands','error','scan_directory','snapshot_id','backend','revision','health','game_input')
    result={k:data[k] for k in keys if k in data}
    if 'loadouts' in data:
        result['equipment']=[{'id':r['id'],'character':r['character'],'verified_slots':len(r.get('verified',[])),
                              'changed':sum(a.get('status')=='equipped' for a in r.get('items',[])),
                              'items':[{'name':a.get('name'),'slot':a.get('slot'),'status':a.get('status')} for a in r.get('items',[])]}
                             for r in data['loadouts']]
    if 'demands' in data:
        result['demands']=[{k:r[k] for k in ('id','name','character','status','score','before','gain','independent_score','items','threshold','eligible_count','bootstrap','artifact_energy_recharge_min','artifact_energy_recharge_total','artifact_crit_rate_min','artifact_crit_rate_total') if k in r}
                           | {'deferred_count':len(r.get('deferred',[]))} for r in data['demands']]
    from .review_report import review_items
    result['review_items']=review_items(data)
    result['remaining_count']=len(data.get('remaining_eligible',[]))
    result['deferred_count']=len(data.get('deferred',[]))
    return result


class Backend:
    def __init__(self,root=ROOT):
        self.root=Path(root);self.runtime=self.root/'runtime';self.directory=self.runtime/'ui'
        self.directory.mkdir(parents=True,exist_ok=True)
        from .ui_storage import LocalStore
        self.store=LocalStore(self.directory/'workbench.sqlite3')
        self.updates=UpdateCheck(self.root)
        for p in (self.directory/'configs').glob('*/config.json'):
            data=read(p)
            if data and not self.store.is_deleted(p.parent.name) and self.store.config(p.parent.name) is None:self.store.save_config(p.parent.name,data)
        self.token=secrets.token_urlsafe(32);self.lock=threading.Lock();self.job=None;self.process=None
        self.snapshots={};self.jobs={};self._catalog_cache=None;self._catalog_time=0
        self.stop_available=False
        self.stopping=False;self.stop_error=None
        self.closing=False
        self.workers=None
        self.monitor_thread=None
        self.shutdown_callback=None
        self.tray=None
        from .job_control import recover_orphaned_jobs
        recover_orphaned_jobs(self.runtime)
        self.cleanup_previews={}
        self.import_previews={}
        previous=sorted((self.directory/'jobs').glob('*/job.json'),key=lambda p:p.stat().st_mtime,reverse=True)
        if previous:
            job=read(previous[0])
            if job and job.get('status')!='running':
                log=previous[0].parent/'stdout.log'
                lines=log.read_text(encoding='utf-8',errors='replace').splitlines()[-100:] if log.exists() else []
                job['logs']=deque(lines,maxlen=200);self.job=job;self.jobs[job['id']]=job

    def config_path(self,identifier):
        if not isinstance(identifier,str) or len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):
            raise ValueError('配置ID无效')
        path=self.directory/'configs'/identifier
        data=self.store.config(identifier)
        if data is None:
            if self.store.is_deleted(identifier):raise ValueError('配置已删除，请从回收站恢复，或导出草稿后另建配置')
            raise ValueError('配置不存在')
        if not (path/'config.json').exists():compile_config(data,path)
        return path

    def configurations(self):
        return [{'id':r['id'],'name':r['config']['name'],'mode':r['config']['mode'],'count':len(r['config']['demands'])}
                for r in self.store.configurations()]

    def save_config(self,payload):
        identifier=payload.get('id') or uuid.uuid4().hex
        recovered=False
        if payload.get('id'):
            try:self.config_path(identifier)
            except ValueError as exc:
                if str(exc)!='配置不存在':raise
                identifier=uuid.uuid4().hex;recovered=True
        data=compile_config(payload['config'],self.directory/'configs'/identifier)
        revision=self.store.save_config(identifier,data)
        self._catalog_cache=None
        return {'id':identifier,'config':data,'revision':revision,'recovered_missing':recovered}

    def busy(self):
        return self.stopping or bool(self.process and self.process.poll() is None) or bool(self.job and self.job.get('status')=='running')

    def manage_engine(self,payload=None):
        from .execution_backend import selected
        from .bgi_backend import BgiClient
        if payload is not None:
            if self.busy():raise ValueError('请先结束当前任务，再切换执行后端')
            from .job_control import pending_operations
            if pending_operations(self.runtime):raise ValueError('先核对原执行器的未确认操作，不能切换后端绕过')
            name=payload.get('backend')
            if name not in ('bgi','goodscanner'):raise ValueError('请选择有效执行后端')
            values={'backend':name}
            if name=='bgi':
                client=BgiClient(payload.get('bgi_root'),self.root);client.deploy();values['bgi_root']=str(client.root)
            save(self.runtime/'execution-backend.json',values);self._catalog_cache=None
        client=BgiClient(workbench_root=self.root)
        return {'backend':selected(self.root),'bgi_root':str(client.root),'bgi':client.connection(),
                'enhancement_available':selected(self.root)!='bgi'}

    def storage(self):
        from .storage_management import inspect
        result=inspect(self.runtime)
        result.pop('files');result.pop('fingerprint')
        return {**result,'directory':str(self.runtime.resolve()),'configs':self.store.configurations(),
                'trash':self.store.trash(),'history_limit':20}

    def import_inventory(self,payload):
        from .import_inventory import parse_document,commit_import
        with self.lock:
            if self.busy():raise ValueError('任务运行中不能导入库存，请先停止或等待完成')
            self.import_previews={k:v for k,v in self.import_previews.items() if time.time()-v[0]<600}
            action=payload.get('action')
            if action=='delete_original':
                snap=self.snapshot(payload.get('snapshot_id'))
                directory=Path(snap['path']).resolve()
                if directory.parent!=(self.runtime/'imports').resolve():
                    raise ValueError('仅支持删除导入库存的原始 GOOD')
                info=read(directory/'import-info.json',{})
                digest=info.get('original_sha256')
                if not digest or digest!=payload.get('sha256'):
                    raise ValueError('原始 GOOD 摘要不匹配')
                (directory/'good.json').unlink(missing_ok=True)
                self._catalog_cache=None
                return {'original_deleted':True,'snapshot_id':snap['id']}
            if action=='preview':
                rows,summary=parse_document(payload.get('content'))
                token=secrets.token_hex(16)
                if len(self.import_previews)>=3:self.import_previews.pop(next(iter(self.import_previews)))
                original=payload['content'] if summary['format'].startswith('GOOD ') else None
                self.import_previews[token]=(time.time(),rows,summary,str(payload.get('filename','')),original)
                return {'preview':token,**summary}
            if action=='commit':
                stored=self.import_previews.pop(payload.get('preview',''),None)
                if not stored:raise ValueError('导入预览已过期，请重新选择文件')
                _,rows,summary,label,original=stored
                directory,duplicate=commit_import(self.runtime,rows,summary,label,original_good=original)
                self._catalog_cache=None;self.catalog(refresh=True)
                identifier=hashlib.sha256(str(directory.resolve()).encode()).hexdigest()[:16]
                return {'snapshot_id':identifier,'duplicate':duplicate,'summary':summary}
            raise ValueError('未知库存导入操作')

    def manage_presets(self,payload):
        from .ui_config import validate
        if payload.get('action')=='save':
            data=validate({'name':'角色预设','mode':'single','equipment':'borrow','allocation':'priority',
                           'demands':[{'id':'preset','profile':payload.get('profile',{})}],'scenarios':None})
            identifier=self.store.save_preset(data['demands'][0]['profile'])
        elif payload.get('action')=='delete':
            identifier=payload.get('id','')
            if identifier not in {r['id'] for r in self.store.presets()}:raise ValueError('自定义预设不存在；内置示例不能删除')
            self.store.delete_preset(identifier)
        else:raise ValueError('未知预设操作')
        self._catalog_cache=None
        return {'id':identifier,'presets':self.store.presets()}

    def manage_storage(self,payload):
        from .storage_management import inspect,clean,regular_tree
        with self.lock:
            if self.state()['busy']:raise ValueError('任务运行中不能管理数据，请等待完成')
            action=payload.get('action')
            if action in ('archive','restore','purge'):
                identifier=payload.get('id','')
                if not isinstance(identifier,str) or len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):raise ValueError('配置ID无效')
                pending = self.pending_guide()
                if action != 'restore' and pending and pending.get('config_id') == identifier:
                    raise ValueError('这套配置有待核对的重塑记录，请先完成核对或取消未花尘的一手')
                if action=='purge':
                    if payload.get('confirm')!=identifier:raise ValueError('请确认彻底删除此配置')
                    if not self.store.is_deleted(identifier):raise ValueError('先将配置移入回收站')
                    # Keep the tombstone; otherwise a JSON copy or stale tab can resurrect it.
                    directory=self.directory/'configs'/identifier
                    if directory.exists():
                        paths=list(directory.rglob('*'))
                        if not regular_tree(directory,self.runtime.resolve()) or any(not regular_tree(p,self.runtime.resolve()) for p in paths):raise ValueError('配置目录含链接，拒绝删除')
                        for p in sorted(paths,key=lambda p:len(p.parts),reverse=True):
                            if p.is_file():p.unlink()
                            elif p.is_dir():p.rmdir()
                        directory.rmdir()
                    self.store.purge(identifier)
                elif action=='archive':self.store.archive(identifier)
                else:self.store.restore(identifier)
                self._catalog_cache=None
                return {'ok':True}
            if action=='compact':
                self.store.compact();return {'ok':True}
            if action=='preview':
                result=inspect(self.runtime,0)
                token=secrets.token_hex(16)
                self.cleanup_previews={token:(time.time(),result)}
                return {k:v for k,v in result.items() if k!='files'}|{'preview':token,'examples':[f['path'] for f in result['files'][:12]]}
            if action=='clean':
                stored=self.cleanup_previews.pop(payload.get('preview',''),None)
                if not stored or time.time()-stored[0]>300:raise ValueError('预览已过期，请重新预览')
                return clean(self.runtime,stored[1])
            raise ValueError('未知数据管理操作')

    def catalog(self,refresh=False):
        if not refresh and self._catalog_cache and time.monotonic()-self._catalog_time<15:return self._catalog_cache
        manifests=[read(p) for p in [self.runtime/'active-batch.json',*self.runtime.glob('previous-batch-*.json'),
                                     *self.runtime.glob('campaign-*/previous-batch.json')]]
        by_scan={}
        paths=(set(self.runtime.glob('controller-*/job-*/enhancer-artifacts.json'))|set(self.runtime.glob('imports/import-*/enhancer-artifacts.json'))
               |set(self.runtime.glob('goodscanner/scans/scan-*/enhancer-artifacts.json'))|set(self.runtime.glob('bgi/scans/scan-*/enhancer-artifacts.json')))
        paths.update(self.runtime.glob('reshape-inventories/reshape-*/enhancer-artifacts.json'))
        for state in manifests:
            if not state:continue
            scan=Path(state.get('scan_directory',''));updates=Path(state.get('directory',''))/'inventory-updates.json'
            if (scan/'enhancer-artifacts.json').exists():paths.add(scan/'enhancer-artifacts.json')
            if updates.exists():
                previous=by_scan.get(str(scan.resolve()))
                if not previous or updates.stat().st_mtime>previous.stat().st_mtime:by_scan[str(scan.resolve())]=updates
        self.snapshots={}
        equip=read(self.runtime/'active-equip.json',{})
        equip_time=(self.runtime/'active-equip.json').stat().st_mtime if equip.get('status')=='verified' else 0
        for path in sorted(paths,key=lambda p:p.stat().st_mtime,reverse=True):
            count=read(path.parent/'scan-count.json',{}).get('requested')
            raw=read(path,[])
            if not count or len(raw)!=count or {a.get('index') for a in raw}!=set(range(1,count+1)):continue
            identifier=hashlib.sha256(str(path.parent.resolve()).encode()).hexdigest()[:16]
            update=by_scan.get(str(path.parent.resolve()))
            modified=max(path.stat().st_mtime,update.stat().st_mtime if update else 0)
            source=read(path.parent/'snapshot-source.json')
            imported=read(path.parent/'import-info.json')
            gg=(imported or {}).get('gg_capture')
            if gg:
                if update and update.stat().st_mtime<=gg['observed_at']:update=None
                modified=max(modified,gg['observed_at'])
            goodscan=read(path.parent/'goodscanner-info.json')
            bgiscan=read(path.parent/'bgi-info.json')
            self.snapshots[identifier]={'id':identifier,'path':str(path.parent.resolve()),'updates':str(update) if update else None,
                'count':count,'five_star':sum(a.get('rarity')==5 for a in raw),'date':datetime.fromtimestamp(modified).strftime('%m-%d %H:%M'),
                'revision':str(modified),
                'ownership_stale':bool(equip_time>modified or source),'label':imported['label'] if imported else path.parent.name,'derived':bool(source),
                'source':'import' if imported else 'scan','engine':'GOODScanner' if goodscan else None,
                'import_summary':imported['summary'] if imported else None,
                'original_good_sha256':imported.get('original_sha256') if imported and (path.parent/'good.json').is_file() else None}
            if goodscan:self.snapshots[identifier]['label']='GOODScanner · '+goodscan.get('scope','五星库存')
            reshape = read(path.parent/'reshape-info.json')
            if reshape:
                self.snapshots[identifier].update(label='重塑后已核实的库存',
                    ownership_stale=reshape.get('ownership_stale') is not False or equip_time > path.stat().st_mtime)
            if gg:self.snapshots[identifier].update(label='GG 精确导入',engine='GGScanner')
            if bgiscan:self.snapshots[identifier].update(engine='BGI',label='BGI · '+('全库五星' if bgiscan.get('scope')=='all' else '当前筛选'))
        profiles=[{'id':p.stem,'data':read(p)} for p in (self.root/'profiles').glob('*.json')]
        example=read(self.root/'examples/12-builds.json')
        if example:
            from .ui_config import validate
            for entry in validate(example)['demands']:
                p=entry['profile']
                profiles.append({'id':entry['id'],'data':p})
        library=read(self.runtime/'loadouts/library.json',{'loadouts':{}})
        saved=[{'id':identifier,'name':revs[-1]['name'],'character':revs[-1]['character'],'revision':revs[-1]['revision'],
                'items':revs[-1]['items']} for identifier,revs in library.get('loadouts',{}).items() if revs]
        from .import_inventory import DATA
        result={'profiles':profiles,'sets':SET_LABELS,'main_options':MAINS,'means':{k:float(v) for k,v in MEANS.items()},
                'engines':{'scan':'GOODScanner','equipment':'GOODScanner','enhancement':'GOODScanner',
                           'installed':(self.root/'bin/goodscanner/workbench_goodscanner.exe').is_file()},
                'characters':sorted(set(DATA['characters'].values())),
                'presets':self.store.presets(),
                'snapshots':[{k:v for k,v in s.items() if k not in ('path','updates')} for s in self.snapshots.values()],
                'loadouts':saved,'configs':self.configurations(),'rolls':{k:[float(v) for v in values] for k,values in ROLLS.items()}}
        engine=self.manage_engine()
        result['engines'].update(engine)
        if engine['backend']=='bgi':result['engines'].update(scan='BGI',equipment='BGI',enhancement='未开放')
        self._catalog_cache=result;self._catalog_time=time.monotonic();return result

    def snapshot(self,identifier):
        self.catalog(refresh=True)
        if identifier not in self.snapshots:raise ValueError('请先在“库存导入”页导入 JSON 或扫描库存')
        return self.snapshots[identifier]

    def pending_guide(self):
        marker = read(self.runtime/'dust-hand-pending.json', {})
        if not marker:
            return None
        jobs = self.directory/'jobs'
        job_id = marker.get('job', '')
        if isinstance(job_id, str) and re.fullmatch(r'[0-9a-f]{32}', job_id):
            candidates = [jobs/job_id/'request.json']
        else:
            # Older installations stored only the source card, item and pair.
            candidates = sorted(jobs.glob('*/request.json'),key=lambda p:p.stat().st_mtime,reverse=True)
        for path in candidates:
            req = read(path, {})
            choice = req.get('choice', {})
            if (req.get('kind') == 'reshape-guide' and req.get('source_report') == marker.get('report')
                    and all(k in req for k in ('config_id','demand_id','objective','snapshot'))
                    and choice.get('id') == marker.get('id')
                    and sorted(choice.get('selected', [])) == marker.get('pair')):
                return dict(req,config=str(path.parent/'config'))
        return None

    def latest_elixir(self,kind='elixir',*,scope=None):
        versions=None
        pending = self.pending_guide() if kind == 'dust' and scope else None
        pinned = None
        if pending and scope[:3] == (pending['config_id'],pending['demand_id'],pending['snapshot']['id']):
            pinned = pending['source_report']
        for path in sorted((self.directory/'jobs').glob('*/job.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            if pinned and path.parent.name != pinned:
                continue
            job=read(path,{})
            guided=kind=='dust' and job.get('kind')=='reshape-guide'
            if (job.get('kind')==kind or guided) and job.get('status')=='completed':
                request=job.get('request',{})
                source=request.get('snapshot',{})
                output=None
                if guided:
                    output=read(path.parent/'result.json',{})
                    if output.get('kind')!='dust':continue
                    source=dict(source,id=output['guide']['snapshot_id'])
                    if output['guide']['stage']=='settled':source.update(label='重塑后已核实的库存',date=datetime.fromtimestamp(job['finished']).strftime('%m-%d %H:%M'))
                if scope is not None:
                    config_id,demand_id,snapshot_id,character,set_key=scope
                    if request.get('demand_id')!=demand_id or source.get('id')!=snapshot_id:
                        continue
                    if request.get('config_id'):
                        if request['config_id']!=config_id:continue
                    else:
                        # Older jobs saved only their frozen configuration. Match a
                        # saved revision even if the user subsequently edited it.
                        if versions is None:
                            versions=[v['config'] for v in self.store.history(config_id)]
                        if read(path.parent/'config/config.json') not in versions:continue
                result=public_report(output or read(path.parent/'result.json'))
                if result:
                    if scope is not None and (result.get('character')!=character or result.get('set_label')!=SET_LABELS.get(set_key)):
                        continue
                    result['job_id']=job['id'];result['calculated_at']=job.get('finished')
                    result['snapshot']={k:source[k] for k in ('label','date','ownership_stale') if k in source}
                    return result
        return None

    def planning_history(self, config_id, demand_id):
        """Only settled hands and successful simulations for this saved demand."""
        plans, hands = {}, []
        if not config_id or not demand_id:return {'plans':plans,'hands':hands}
        self.config_path(config_id)
        for path in sorted((self.directory/'jobs').glob('*/job.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            job=read(path,{})
            req=job.get('request',{})
            if (req.get('config_id'),req.get('demand_id'))!=(config_id,demand_id):continue
            if job.get('status')!='completed':continue
            kind=job.get('kind')
            if kind=='reshape-guide':
                receipt=(read(path.parent/'result.json',{}).get('guide') or {})
                if receipt.get('stage')=='settled':
                    hands.append(dict(time=job.get('finished'),name=req.get('choice',{}).get('name'),
                        **{k:receipt.get(k) for k in ('kept','cost','remaining','points','phase')}))
                continue
            if kind not in PLANNING_JOBS or kind in plans:continue
            report=public_report(read(path.parent/'result.json'))
            if not report or report.get('kind')!=kind:continue
            snapshot=req.get('snapshot',{})
            frozen=read(path.parent/'config/config.json',{})
            # Expose only the inputs compared by the local editor, never job paths.
            context={k:frozen.get(k) for k in ('mode','equipment','allocation','scenarios','demands','dust','elixir')}
            report.update(job_id=job['id'],calculated_at=job.get('finished'),context=context,
                          snapshot={k:snapshot.get(k) for k in ('id','revision','date','label','ownership_stale')})
            plans[kind]=report
        return {'plans':plans,'hands':hands}

    def state(self):
        job=None
        if self.job:
            job={k:v for k,v in self.job.items() if k not in ('logs','output','request')}
            job['logs']=list(self.job['logs'])[-70:]
            if self.job['kind']=='reshape-guide':
                req=self.job['request']
                job['guide_context']={k:req[k] for k in ('config_id','demand_id','source_report','objective')}
                job['guide_context']['snapshot_id']=req['snapshot']['id']
                job['guide_event']=read(Path(self.job['output']).parent/'guide-event.json',{})
            job['result']=public_report(read(self.job['output']))
            if job['result'] and self.job.get('request',{}).get('snapshot'):
                source=self.job['request']['snapshot']
                job['result']['snapshot']={k:source[k] for k in ('label','date','ownership_stale') if k in source}
            if job['status']=='running' and job['kind'] in ('start','resume'):
                active=read(self.runtime/'active-batch.json',{})
                directory=Path(active.get('directory',''))
                summary=directory/'summary.json'
                if summary.exists() and summary.stat().st_mtime>=job['started']:
                    job['result']=public_report(read(summary))
        active=read(self.runtime/'active-batch.json',{})
        session=read(self.runtime/'session.json',{})
        from .telemetry import recent
        unfinished=active.get('status') not in (None,'finished','finished-with-deferred','cancelled')
        failed_game=bool(self.job and self.job.get('kind') in ('scan','start','resume','equip','retry-equip','reconcile') and self.job.get('status')=='failed' and not self.job.get('stop_requested'))
        self.stop_available=unfinished or failed_game
        from .job_control import pending_operations
        from .equipment_recovery import recovery_state
        equipment_recovery=recovery_state(self.runtime)
        pending=pending_operations(self.runtime)
        hand=self.pending_guide()
        guide_context = None
        if hand:
            guide_context = {k:hand[k] for k in ('config_id','demand_id','source_report','objective')}
            guide_context['snapshot_id'] = hand['snapshot']['id']
        return {'equipment_recovery':equipment_recovery,'pending_reshape':guide_context,'job':job,'hotkey':self.hotkey.status() if getattr(self,'hotkey',None) else None,'can_resume':active.get('status') in ('stopped','needs-attention','cancelled'),
                'unfinished_batch':unfinished,'can_stop':bool(self.process and self.process.poll() is None) or self.stop_available,
                'needs_reconciliation':bool(pending),'pending_record_count':len(pending),
                'controller':session.get('state','stopped'),'busy':self.busy(),'stopping':self.stopping,'stop_error':self.stop_error,
                'timings':recent(self.runtime/'timings.jsonl')}

    def submit(self,payload):
        with self.lock:
            if self.closing:raise ValueError('工坊正在退出，不能提交新任务。')
            if self.busy():raise ValueError('正在结束上一个任务，请等待停止完成' if self.stopping else '已有任务运行中，请先等待完成或停止')
            kind=payload.get('kind')
            from .execution_backend import require_supported
            require_supported(self.root,kind)
            if kind not in ('scan','start','resume','equip','retry-equip','backend-check','reconcile','reshape-guide',gg_capture.KIND,*PASSIVE_JOBS):raise ValueError('未知操作')
            request={'kind':kind}
            data=None
            selected_result=None
            resuming_preview=kind==upgrade_review.KIND and payload.get('mode')=='resume'
            if kind in ('scan','start'):
                request['scope']=payload.get('scope','current')
                if request['scope'] not in ('all','current'):raise ValueError('扫描范围无效')
            if kind in ('start','reshape-guide') or (kind in PASSIVE_JOBS and not resuming_preview):
                config=self.config_path(payload.get('config_id'));data=self.store.config(payload['config_id'])
                request.update(config=str(config),config_id=payload['config_id'])
                if kind=='reshape-guide' or kind in PASSIVE_JOBS or not payload.get('fresh',True):
                    snapshot=self.snapshot(payload.get('snapshot_id'))
                    if data['equipment']=='protected' and snapshot['ownership_stale']:
                        raise ValueError('快照之后发生过换装，装备归属可能过期。不借用模式请先重新扫描，或勾选开始时重新扫描。')
                    request['snapshot']=snapshot
                if kind in ('elixir','dust','reshape-watch','reshape-guide',*PLANNING_JOBS):
                    identifier=payload.get('demand_id')
                    if identifier not in {d['id'] for d in data['demands']}:raise ValueError('请选择当前配置中的培养目标')
                    request['demand_id']=identifier
                    request['config_id']=payload['config_id']
                    selected=next(d['profile'] for d in data['demands'] if d['id']==identifier)
                    if selected.get('set_requirement')=='2+2':
                        raise ValueError('霜尘规划需要指定四件套。请另选四件套用途，2+2 配装不会被修改。')
                if kind=='reshape-guide':
                    from .reshape_guide import card_request
                    hand = self.pending_guide()
                    if (self.runtime/'dust-hand-pending.json').exists():
                        if not hand or (hand['config_id'],hand['demand_id'],hand['snapshot']['id'],hand['source_report']) != (
                                payload['config_id'],identifier,snapshot['id'],payload.get('report_id')):
                            raise ValueError('上一手尚待核对，请回到原角色和库存的重塑卡片')
                        # Resume the exact frozen request. Changed scoring/priority
                        # settings must not replace evidence about an existing hand.
                        data = read(Path(hand['config'])/'config.json')
                        if not data:raise ValueError('原卡片的配置快照丢失，已保留重塑记录')
                    profile=next(d['profile'] for d in data['demands'] if d['id']==identifier)
                    scope=(payload['config_id'],identifier,snapshot['id'],profile['character'],profile['set_key'])
                    report=self.latest_elixir('dust',scope=scope)
                    request.update(card_request(self.root,report,payload,data))
                    if hand and (request['choice']['id'] != hand['choice']['id'] or
                                 sorted(request['choice']['selected']) != sorted(hand['choice']['selected'])):
                        raise ValueError('请点击上次所选的重塑卡片，核对同一件圣遗物和词条')
                    original=read(self.directory/'jobs'/request['source_report']/'config/config.json',{})
                    if original.get('demands')!=data['demands'] or any(original.get(k)!=data.get(k) for k in ('allocation','equipment','scenarios')):
                        raise ValueError('培养预设已变化，请先重新计算卡片')
                    if not hand and any(read(f,{}).get('source')==snapshot['id'] for f in self.runtime.glob('reshape-inventories/reshape-*/reshape-info.json')):
                        raise ValueError('该库存已有实机重塑结果，请选择重塑后的库存')
                if kind=='farm-forecast':
                    from .farm_forecast import settings
                    request['options']=settings(payload.get('options'))
                if kind in ('resource-plan','reshape-watch','dust-timing'):
                    from .resource_plan import settings
                    settings(payload.get('options'))
                    request['options']=payload.get('options') or {}
                if kind=='dust-timing':
                    from .dust_timing import checked_days
                    request['horizons']=checked_days(payload.get('horizons'))
                if kind=='reshape-watch' or kind=='resource-plan' and 'session_id' in payload:
                    session_id=payload.get('session_id') or uuid.uuid4().hex
                    if not isinstance(session_id,str) or not __import__('re').fullmatch(r'[0-9a-f]{32}',session_id):
                        raise ValueError('重塑会话编号无效')
                    request['session_id']=session_id
                if kind=='reshape-watch':
                    request['policy']=payload.get('policy','joint')
                    if request['policy'] not in ('joint','greedy_after_farming'):raise ValueError('观察建议策略无效')
            if kind==upgrade_review.KIND:
                upgrade_review.prepare(self,payload,request,data)
            if kind=='equip':
                ids=payload.get('ids')
                if 'result_job' in payload:
                    snapshot,selected_result=result_equipment.prepare(self,payload)
                else:
                    snapshot=self.snapshot(payload.get('snapshot_id'))
                    library=read(self.runtime/'loadouts/library.json',{'loadouts':{}})
                    if not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or any(i not in library['loadouts'] for i in ids):raise ValueError('请选择已保存的配装')
                request.update(ids=ids,snapshot=snapshot)
            if kind=='retry-equip':
                from .equipment_recovery import recovery_state
                from .job_control import pending_operations
                if not recovery_state(self.runtime):raise ValueError('没有可重试的换装任务')
                if pending_operations(self.runtime):raise ValueError('请先核对未确认的强化结果')
                if read(self.runtime/'active-batch.json',{}).get('status') not in (None,'finished','finished-with-deferred','cancelled'):
                    raise ValueError('请先完成或结束当前强化任务，再恢复穿戴')
                request['allow_borrow']=payload.get('allow_borrow',False)
                if type(request['allow_borrow']) is not bool:raise ValueError('本次借用选项必须为布尔值')
            if kind=='resume' and not self.state()['can_resume']:raise ValueError('没有可继续的强化任务')
            # A read-only inventory scan never clears an enhancement journal.
            # Keep it available for recalculation while consumption stays blocked.
            if kind in ('start','resume','equip','reshape-guide'):
                active=read(self.runtime/'active-batch.json',{})
                from .job_control import pending_operations
                if pending_operations(self.runtime):raise ValueError('上次强化结果仍待核对。请先点击“核对上次结果”；导入文件和计算配装不受影响。')
                if kind!='resume' and active.get('status') not in (None,'finished','finished-with-deferred','cancelled'):
                    raise ValueError('还有未完成的强化任务，请先继续该任务')
            if kind in ('start','resume','equip','retry-equip','scan') and (self.runtime/'dust-hand-pending.json').exists():
                raise ValueError('有一手实际重塑尚待核对，请回到启圣之尘页恢复原卡片')
            if kind in ('start','resume'):
                upgrade_review.authorize(self,payload,request,data)
            identifier=uuid.uuid4().hex;directory=self.directory/'jobs'/identifier;directory.mkdir(parents=True)
            if selected_result is not None:
                result_equipment.freeze(directory,request,selected_result)
            if 'config' in request:
                compile_config(data,directory/'config')
                request['config']=str(directory/'config')
            request['output']=str(directory/'result.json');save(directory/'request.json',request)
            env=dict(__import__('os').environ,WORKBENCH_JOB_KIND=kind,PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1',ENHANCER_JOB_STOP_FILE=str(directory/'stop.signal'))
            cmd=[sys.executable,'-u','-m','enhancer.ui_worker',str(directory/'request.json')]
            if self.workers is not None:
                process=self.workers.spawn(cmd,cwd=self.root,env=env)
            else:
                process=subprocess.Popen(cmd,cwd=self.root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                         text=True,encoding='utf-8',errors='replace',env=env,
                                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            job={'id':identifier,'kind':kind,'status':'running','started':time.time(),'logs':deque(maxlen=200),
                 'output':request['output'],'request':request,'stop_requested':False,'worker_pid':process.pid}
            save(directory/'job.json',{k:v for k,v in job.items() if k!='logs'})
            self.process=process;self.job=job;self.jobs[identifier]=job
            if kind in ('scan','start','resume','equip','retry-equip','reconcile'):self.stop_available=True
            self.monitor_thread=threading.Thread(target=self.monitor,args=(process,job,directory),daemon=True)
            self.monitor_thread.start()
            return {'id':identifier} | ({'session_id':request['session_id']} if kind=='reshape-watch' else {})

    def monitor(self,process,job,directory):
        # An inherited stdout pipe may stay open after the worker exits. It must
        # not keep the job "running" or block a subsequent import forever.
        def drain():
            with (directory/'stdout.log').open('w',encoding='utf-8') as log:
                for line in process.stdout:
                    log.write(line);log.flush();job['logs'].append(line.rstrip())
        reader=threading.Thread(target=drain,daemon=True);reader.start()
        code=process.wait();reader.join(timeout=.5)
        prepared=None;import_error=None
        if job['kind']==gg_capture.KIND and code==0 and not job['stop_requested']:
            try:prepared=gg_capture.prepare_import(directory)
            except (OSError,ValueError) as exc:import_error=str(exc)
        with self.lock:
            if job['kind']==gg_capture.KIND:
                if job['stop_requested']:
                    save(directory/'result.json',{'kind':gg_capture.KIND,'status':'stopped'})
                elif code==0:
                    try:
                        if import_error:raise ValueError(import_error)
                        received=read(directory/'result.json',{})
                        save(directory/'result.json',gg_capture.publish(self.runtime,prepared,received['observed_at']))
                    except (KeyError,OSError,ValueError) as exc:
                        code=1
                        save(directory/'result.json',{'kind':gg_capture.KIND,'status':'failed','error':str(exc)})
            job['exit_code']=code;job['finished']=time.time()
            output=read(job['output'],{})
            if code==0 and job['kind']==upgrade_review.KIND:
                job['review_hash']=upgrade_review.digest(output)
            if code==0 and job['kind'] in ('start','resume','preview') and output.get('wear'):
                job['wear_hash']=output['wear']['signature']
            if code==0 and job['kind']=='reshape-guide' and output.get('guide'):
                config_id=job['request']['config_id']
                current=self.store.config(config_id)
                previous=read(directory/'config/config.json',{}).get('dust',{})
                if current and all(current['dust'].get(k)==previous.get(k) for k in ('budget','points','phase')):
                    current['dust'].update({k:output['options'][k] for k in ('budget','points','phase')})
                    self.save_config({'id':config_id,'config':current})
            job['status']='stopped' if job['stop_requested'] else 'completed' if code==0 else 'failed'
            if code==0 and output.get('status')=='finished-with-deferred':job['status']='deferred'
            # An old completion callback must never cancel a newer campaign.
            if self.job is job:
                if not self.closing and job['stop_requested'] and job['kind'] in ('start','resume','equip'):
                    from .job_control import cancel_batch
                    cancel_batch(self.runtime)
                if job['kind'] in ('scan','start','resume','equip','retry-equip','reconcile'):
                    self.stop_available=job['status']=='failed' and not job['stop_requested']
            save(directory/'job.json',{k:v for k,v in job.items() if k!='logs'})
        if job['kind']==gg_capture.KIND:
            gg_capture.clean_job_files(directory)
        # Disk cleanup must never hold the task-submission/stop lock.
        try:
            from .storage_management import finish_cleanup
            cleanup=finish_cleanup(self.runtime,job)
            save(directory/'screenshot-cleanup.json',cleanup)
        except Exception as exc:
            save(directory/'screenshot-cleanup.json',{'error':str(exc)})
        self._catalog_cache=None

    def request_exit(self):
        """Refuse new work and leave all unfinished operation journals intact."""
        with self.lock:
            if self.closing:return
            self.closing=True
            job=self.job
            if job and job.get('status')=='running':
                job['stop_requested']=True
                try:
                    (self.directory/'jobs'/job['id']/'stop.signal').touch()
                    if job['kind'] not in PASSIVE_JOBS and job['kind']!=gg_capture.KIND:
                        (self.runtime/'stop.signal').touch()
                except OSError:
                    traceback.print_exc()
        if self.shutdown_callback:
            threading.Thread(target=self.shutdown_callback,name='workbench-exit',daemon=True).start()

    def drain(self):
        """Try cooperative shutdown, then close only this installation's job."""
        job=self.job or {}
        try:
            if job.get('status')=='running' and job.get('stop_requested') and job.get('kind') in ('scan','equip','backend-check'):
                from .execution_backend import selected
                if selected(self.root)=='bgi':
                    from .bgi_backend import BgiClient
                    BgiClient(workbench_root=self.root).stop()
            if self.process and self.process.poll() is None:
                try:self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:pass
            until=time.monotonic()+3
            while self.stopping and time.monotonic()<until:
                time.sleep(.05)
            from .good_backend import stop_owned_backend
            state=read(self.runtime/'goodscanner/server.json',{})
            if (state and self.workers and state.get('owner')==self.workers.identity
                    and state.get('state') in ('running','starting') and not self.stopping):
                stop_owned_backend(self.root,expected_state=state)
        except Exception:
            traceback.print_exc()
        finally:
            if self.workers:self.workers.close()
            if self.monitor_thread:self.monitor_thread.join(timeout=3)

    def stop(self,expected=None):
        with self.lock:
            if self.closing:return {'stopped':False,'stopping':True}
            if self.stopping:return {'stopped':False,'stopping':True}
            if expected and (not self.job or expected.get('job_id')!=self.job['id'] or expected.get('kind')!=self.job['kind']):
                raise ValueError('任务已变化，请刷新状态后再停止')
            if self.job and self.job['kind']==gg_capture.KIND and self.job['status']=='running':
                self.job['stop_requested']=True
                (self.directory/'jobs'/self.job['id']/'stop.signal').touch()
                if self.process and self.process.poll() is None:
                    self.stopping=True;self.stop_error=None
                    threading.Thread(target=self.finish_stop,args=(self.process,self.job,False),daemon=True).start()
                return {'stopped':False,'stopping':True}
            if expected and (not self.process or self.process.poll() is not None):return {'stopped':False}
            math_running=self.process and self.process.poll() is None and self.job and self.job['kind'] in PASSIVE_JOBS
            if not math_running:(self.runtime/'stop.signal').touch()
            from .execution_backend import selected
            if not math_running and selected(self.root)=='bgi':
                from .bgi_backend import BgiClient
                BgiClient(workbench_root=self.root).stop()
            if self.job and __import__('re').fullmatch(r'[0-9a-f]{32}',self.job.get('id','')):
                marker=self.directory/'jobs'/self.job['id']/'stop.signal';marker.parent.mkdir(parents=True,exist_ok=True);marker.touch()
            if not self.process or self.process.poll() is not None:
                from .job_control import cancel_batch
                ended=cancel_batch(self.runtime)
                if self.job and self.job.get('kind') in ('scan','start','resume','equip','retry-equip','reconcile') and self.job.get('status')=='failed':
                    self.job.update(stop_requested=True,status='stopped');ended=True
                    if __import__('re').fullmatch(r'[0-9a-f]{32}',self.job.get('id','')):
                        save(self.directory/'jobs'/self.job['id']/'job.json',{k:v for k,v in self.job.items() if k!='logs'})
                self.stop_available=False
                return {'stopped':ended,'batch_cancelled':ended}
            self.job['stop_requested']=True
            self.stopping=True;self.stop_error=None
            if self.job['kind'] in PASSIVE_JOBS:self.process.terminate()
            threading.Thread(target=self.finish_stop,args=(self.process,self.job,not math_running),daemon=True).start()
            return {'stopped':False,'stopping':True}

    def finish_stop(self,process,job,game):
        error=None
        try:
            from .job_control import terminate_job
            if job['kind']==gg_capture.KIND:terminate_job(process,self.runtime,grace=8)
            else:terminate_job(process,self.runtime)
            if game:
                from .execution_backend import selected
                if selected(self.root)=='bgi':
                    from .bgi_backend import BgiClient
                    client=BgiClient(workbench_root=self.root);client.stop()
                    deadline=time.monotonic()+5
                    while client.connection().get('state')=='working' and time.monotonic()<deadline:time.sleep(.1)
                    if client.connection().get('state')=='working':raise RuntimeError('BGI 尚未确认停止，请在 BGI 停止连接脚本；计算和导入仍可使用')
                else:
                    from .good_backend import stop_owned_backend
                    stop_owned_backend(self.root)
        except Exception as exc:error=str(exc)
        finally:
            with self.lock:
                if self.job is job:
                    self.stop_error=error;self.stopping=False
                    if process.poll() is not None:
                        job.update(status='stopped',finished=time.time())
                        from .job_control import cancel_batch
                        if not self.closing and game and job['kind'] in ('start','resume','equip','retry-equip','reconcile'):
                            cancel_batch(self.runtime)
                    if __import__('re').fullmatch(r'[0-9a-f]{32}',job.get('id','')):
                        save(self.directory/'jobs'/job['id']/'job.json',{k:v for k,v in job.items() if k!='logs'})

    def emergency_stop(self):
        if self.job and self.job['kind']==gg_capture.KIND and self.job['status']=='running':
            return self.stop({'kind':gg_capture.KIND,'job_id':self.job['id']})
        # Write first: input/scanner loops can observe this even if another lock is held.
        (self.runtime/'stop.signal').touch()
        from .execution_backend import selected
        if selected(self.root)=='bgi':
            from .bgi_backend import BgiClient
            BgiClient(workbench_root=self.root).stop()
        result=self.stop()
        save(self.runtime/'emergency-stop.json',{'at':time.time(),'source':'global_hotkey_or_button',
                                                'active_job_stopped':result.get('stopped',False),'stopping':result.get('stopping',False)})
        return {'stopped':True,'controller_stop_requested':True}

    def save_loadouts(self):
        if not self.job or self.job['status'] not in ('completed','deferred'):raise ValueError('请先完成一次配装计算')
        request=self.job['request'];result=read(self.job['output'],{})
        allocation=Path(self.job['output'])
        if result.get('wear') and (allocation.parent/'wear.json').is_file():
            allocation=allocation.parent/'wear.json'
        elif 'demands' not in result:
            allocation=Path(result.get('directory',''))/'allocation-final.json'
        if not allocation.exists() or 'demands' not in read(allocation,{}):raise ValueError('该任务没有可保存的多需求配装；可先使用只计算')
        from .loadouts import save_allocation
        added=save_allocation(allocation,self.runtime/'loadouts/library.json');self._catalog_cache=None
        return {'saved':added}


def make_handler(backend):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,status,data,mime='application/json; charset=utf-8'):
            body=json.dumps(data,ensure_ascii=False).encode() if mime.startswith('application/json') else data
            self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers();self.wfile.write(body)
        def trusted(self):
            host=self.headers.get('Host','')
            expected=f'127.0.0.1:{self.server.server_port}'
            return host==expected and self.headers.get('Origin',f'http://{expected}')==f'http://{expected}'
        def do_GET(self):
            if not self.trusted():self.send(403,{'error':'只允许本地页面访问'});return
            path=urlparse(self.path).path
            if path=='/api/health':
                import ctypes
                from .package_info import build_info
                self.send(200,{'app':'artifact-workbench','instance':hashlib.sha256(str(ROOT).encode()).hexdigest()[:16],
                               **build_info(backend.root),
                               'frozen':bool(getattr(sys,'frozen',False)),
                               'closing':backend.closing,'tray':bool(backend.tray and backend.tray.visible),
                               'worker_group':backend.workers is not None,
                               'administrator':bool(ctypes.windll.shell32.IsUserAnAdmin()) if sys.platform=='win32' else False});return
            if path=='/api/bootstrap':
                from .package_info import build_info
                self.send(200,{'token':backend.token,'instance':backend.store.instance(),
                              'build':build_info(backend.root),'updates':backend.updates.state(),
                              'catalog':backend.catalog(),'draft':backend.store.latest_draft()});return
            if path=='/api/draft/latest':self.send(200,backend.store.latest_draft());return
            if path=='/api/catalog':self.send(200,backend.catalog(refresh=True));return
            if path=='/api/state':self.send(200,backend.state());return
            if path=='/api/engine':self.send(200,backend.manage_engine());return
            if path=='/api/storage':self.send(200,backend.storage());return
            if path=='/api/elixir/latest':self.send(200,backend.latest_elixir());return
            if path=='/api/dust/latest':
                query=urlparse(self.path).query
                scope=None
                if query:
                    params=parse_qs(query,keep_blank_values=True)
                    keys=('config_id','demand_id','snapshot_id','character','set_key')
                    if set(params)!=set(keys) or any(len(params[k])!=1 or not params[k][0] for k in keys):
                        self.send(400,{'error':'需要配置、角色用途和库存快照'});return
                    scope=tuple(params[k][0] for k in keys)
                self.send(200,backend.latest_elixir('dust',scope=scope));return
            if path=='/api/resource-plan/latest':self.send(200,backend.latest_elixir('resource-plan'));return
            if path=='/api/planning/history':
                params=parse_qs(urlparse(self.path).query)
                try:
                    result=backend.planning_history(params.get('config_id',[''])[0],params.get('demand_id',[''])[0])
                except ValueError as exc:self.send(400,{'error':str(exc)});return
                self.send(200,result);return
            if path=='/api/dust-timing/latest':self.send(200,backend.latest_elixir('dust-timing'));return
            if path.startswith('/api/reshape-sessions/'):
                identifier=path.rsplit('/',1)[-1]
                if not __import__('re').fullmatch(r'[0-9a-f]{32}',identifier):
                    self.send(400,{'error':'会话编号无效'});return
                from .reshape_observer import session_status
                try:result=session_status(backend.runtime/'reshape-sessions'/(identifier+'.sqlite3'))
                except ValueError as exc:self.send(404,{'error':str(exc)});return
                self.send(200,result);return
            if path.startswith('/api/config/'):
                try:
                    parts=path.strip('/').split('/');identifier=parts[2];backend.config_path(identifier)
                    self.send(200,backend.store.history(identifier) if len(parts)==4 and parts[3]=='history' else backend.store.config(identifier))
                except ValueError as exc:self.send(400,{'error':str(exc)})
                return
            if path in ('/art/windrise.webp', '/art/relics.webp', '/art/portraits.webp',
                        '/art/Anastasya.webp', '/art/Danica.webp'):
                self.send(200,(ASSETS/path[1:]).read_bytes(),'image/webp')
                return
            name={'/':'index.html','/app.js':'app.js','/actions.js':'actions.js','/updates.js':'updates.js','/target-labels.js':'target-labels.js','/picker.js':'picker.js','/inventory.js':'inventory.js','/storage.js':'storage.js','/dust.js':'dust.js','/dust-strategy.js':'dust-strategy.js','/longterm.js':'longterm.js','/style.css':'style.css'}.get(path)
            if not name:self.send(404,{'error':'Not found'});return
            mime={'html':'text/html; charset=utf-8','js':'text/javascript; charset=utf-8','css':'text/css; charset=utf-8'}[name.rsplit('.',1)[1]]
            self.send(200,(ASSETS/name).read_bytes(),mime)
        def do_POST(self):
            if not self.trusted() or self.headers.get('X-Local-Token')!=backend.token:
                self.send(403,{'error':'本地会话已失效，请刷新页面'});return
            try:
                path=urlparse(self.path).path
                length=int(self.headers.get('Content-Length','0'))
                limit=12*1024*1024 if path=='/api/inventory/import' else 512000
                if not 0<length<=limit:raise ValueError('请求大小无效')
                data=json.loads(self.rfile.read(length))
                path=urlparse(self.path).path
                if path=='/api/exit':
                    if not isinstance(data,dict) or data.get('confirm') is not True:
                        raise ValueError('请确认退出工坊。')
                    backend.request_exit()
                    self.send(202,{'exiting':True})
                    return
                if backend.closing:
                    self.send(409,{'error':'工坊正在退出。'})
                    return
                if path=='/api/config':result=backend.save_config(data)
                elif path=='/api/updates':result=backend.updates.handle(data)
                elif path=='/api/engine':result=backend.manage_engine(data)
                elif path=='/api/inventory/import':result=backend.import_inventory(data)
                elif path=='/api/presets':result=backend.manage_presets(data)
                elif path=='/api/storage':result=backend.manage_storage(data)
                elif path=='/api/draft':result=backend.store.save_draft(data['client'],data['sequence'],data['payload'])
                elif path=='/api/jobs':result=backend.submit(data)
                elif path=='/api/dust-guide/cancel':
                    with backend.lock:
                        j=backend.job
                        if not j or j['id']!=data.get('job_id') or j['kind']!='reshape-guide' or j['status']!='running':
                            raise ValueError('重塑观察任务已变化')
                        (Path(j['output']).parent/'cancel-unspent').touch()
                    result={'requested':True}
                elif path=='/api/stop':result=backend.stop(data)
                elif path=='/api/emergency-stop':result=backend.emergency_stop()
                elif path=='/api/save-loadouts':result=backend.save_loadouts()
                else:self.send(404,{'error':'Not found'});return
                self.send(200,result)
            except (ValueError,KeyError,TypeError) as exc:self.send(400,{'error':str(exc)})
            except Exception as exc:self.send(500,{'error':str(exc)})
    return Handler


def serve(port=8766):
    backend=Backend();server=ThreadingHTTPServer(('127.0.0.1',port),make_handler(backend))
    from .hotkey import EmergencyHotkey
    from .desktop_tray import Tray
    from .worker_group import WorkerGroup
    url=f'http://127.0.0.1:{server.server_port}'
    marker=backend.directory/'server.json'
    backend.hotkey=EmergencyHotkey(backend.emergency_stop,lambda:bool(backend.process and backend.process.poll() is None) or backend.stop_available)
    try:
        if os.name=='nt':
            backend.workers=WorkerGroup()
        def shutdown():
            try:backend.drain()
            finally:server.shutdown()
        backend.shutdown_callback=shutdown
        backend.hotkey.start()
        if os.name=='nt':
            backend.tray=Tray(url,backend)
            backend.tray.start()
        save(marker,{'url':url,'pid':os.getpid(),'worker_group':backend.workers.identity if backend.workers else None})
        print(f'圣遗物工坊：{url}',flush=True)
        server.serve_forever(poll_interval=.1)
    finally:
        if not backend.closing:backend.drain()
        backend.hotkey.close()
        if backend.tray:backend.tray.close()
        server.server_close()
        if read(marker,{}).get('pid')==os.getpid():
            marker.unlink(missing_ok=True)
