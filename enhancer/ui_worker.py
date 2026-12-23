"""Background CLI worker. No model or browser automation is used by the UI."""
import json
from pathlib import Path
import sys
import os
import time

from .navigation import ROOT
from .batch import save
from . import upgrade_review, result_equipment
from .ui_config import materialize_snapshot,validate


def _main(request=None):
    if request is None:request=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    output=Path(request['output']);kind=request['kind']
    job_started=time.time();data=None;result=None
    try:
        if kind==upgrade_review.KIND:
            result=upgrade_review.calculate(ROOT/'runtime',request)
        elif kind=='scan':
            from .workflow import fresh_scan
            scan=fresh_scan(request.get('scope','current'))
            import hashlib
            result={'status':'completed','scan_directory':str(scan),'snapshot_id':hashlib.sha256(str(scan.resolve()).encode()).hexdigest()[:16]}
        elif kind=='resume':
            from .batch import main as batch
            batch()
            state=json.loads((ROOT/'runtime/active-batch.json').read_text(encoding='utf-8'))
            result={'status':state['status'],'directory':state['directory'],
                    'report':json.loads((Path(state['directory'])/'summary.json').read_text(encoding='utf-8'))}
            policy=Path(state['directory'])/'auto-equip-policy.json'
            if policy.exists() and json.loads(policy.read_text(encoding='utf-8')).get('enabled') and state['status'] in ('finished','finished-with-deferred'):
                from .finish_equip import apply_finished
                result['equipment']=apply_finished(state,json.loads(policy.read_text(encoding='utf-8')).get('scene'))
                save(policy,{'enabled':False,'status':'verified'})
        elif kind=='retry-equip':
            from .equipment_recovery import retry_equipment
            result=retry_equipment(allow_borrow=request.get('allow_borrow',False))
        elif kind=='backend-check':
            from .execution_backend import selected
            if selected(ROOT)=='bgi':
                from .bgi_backend import BgiClient
                client=BgiClient();client.verify_deployment();connection=client.connection()
                if connection.get('state')!='ready':raise RuntimeError('BGI 尚未连接，请在调度器运行 ArtifactWorkbenchBGI 配置组')
                result={'status':'completed','backend':'BGI','game_input':False,'health':connection}
            else:
                from .good_backend import ensure_backend,REVISION
                client=ensure_backend()
                result={'status':'completed','backend':'GOODScanner','revision':REVISION,'game_input':False,
                        'health':client.request('GET','/health')}
        elif kind=='reconcile':
            from .good_enhancement import main as reconcile
            result=reconcile(reconcile_only=True)
        elif kind=='reshape-guide':
            from .reshape_guide import run
            from .guide_notice import GuideNotice
            notice=GuideNotice(request.get('show_notice',True))
            display={}
            def guide_event(event):
                display['latest']=event
                if event['stage'] in ('ready','compare','settled','progress_changed','cancelled'):
                    display[event['stage']]=event
                save(output.parent/'guide-event.json',display)
                notice.update(event)
                print(json.dumps({'phase':'dust_guide',**event},ensure_ascii=False),flush=True)
            try:result=run(ROOT,request,guide_event)
            finally:notice.close()
        elif kind=='reshape-watch':
            from .reshape_observer import watch
            result=watch(request['config'],request['snapshot'],request['demand_id'],request['options'],
                         ROOT/'runtime/reshape-sessions'/(request['session_id']+'.sqlite3'),policy=request['policy'])
        elif kind=='farm-forecast':
            from .farm_forecast import calculate
            result=calculate(request['config'],request['snapshot'],request['demand_id'],request['options'],
                             lambda x:print(json.dumps(x,ensure_ascii=False),flush=True))
        elif kind=='dust-timing':
            from .dust_timing import calculate
            result=calculate(request['config'],request['snapshot'],request['demand_id'],request['options'],
                             request['horizons'],lambda event:print(json.dumps(event,ensure_ascii=False),flush=True))
        elif kind=='resource-plan':
            from .resource_plan import calculate
            result=calculate(request['config'],request['snapshot'],request['demand_id'],request['options'],
                             lambda x:print(json.dumps(x,ensure_ascii=False),flush=True),
                             session=ROOT/'runtime/reshape-sessions'/(request['session_id']+'.sqlite3') if request.get('session_id') else None)
        elif kind in ('elixir','dust'):
            if kind=='elixir':from .elixir_report import calculate
            else:from .dust_report import calculate
            result=calculate(request['config'],request['snapshot'],request['demand_id'],
                             lambda x:print(json.dumps(x,ensure_ascii=False),flush=True),immediate=True)
        elif kind=='equip':
            from .equip import apply
            s=request['snapshot']
            library=ROOT/'runtime/loadouts/library.json'
            if 'result_signature' in request:
                if request['result_signature']!=upgrade_review.inventory_stamp(s):
                    raise ValueError('库存已改变，未执行穿戴。')
                library=output.parent/'result-library.json'
            result=apply(library,request['ids'],s['path'],s.get('updates'))
        else:
            config=Path(request['config']);data=validate(json.loads((config/'config.json').read_text(encoding='utf-8')))
            snapshot=request.get('snapshot')
            if kind=='preview':
                from .campaign_runtime import offline
                print(json.dumps({'phase':'planning','demands':len(data['demands'])}),flush=True)
                started=time.perf_counter()
                result=offline(config/'campaign.json',snapshot['path'],snapshot.get('updates'))
                from .telemetry import record
                record('plan','offline-campaign',started)
                result['status']='offline-preview'
                result_equipment.attach(output,result,result,snapshot,data)
                from .campaign_report import write_report
                write_report(result,output.with_suffix('.md'))
            elif kind=='start':
                scan=materialize_snapshot(snapshot['path'],snapshot.get('updates'),output.parent/('scan-'+output.parent.name))
                if data['mode']=='single':
                    from .workflow import start
                    start(config/(data['demands'][0]['id']+'.json'),'borrow' if data['equipment']=='borrow' else 'no-borrow',scan,review=request['review'])
                else:
                    from .campaign_runtime import start
                    start(config/'campaign.json',scan,review=request['review'])
                state=json.loads((ROOT/'runtime/active-batch.json').read_text(encoding='utf-8'))
                result={'status':state['status'],'directory':state['directory'],
                        'report':json.loads((Path(state['directory'])/'summary.json').read_text(encoding='utf-8'))}
                if data.get('auto_equip_after'):
                    save(Path(state['directory'])/'auto-equip-policy.json',{'enabled':True,'scene':data.get('equip_scene')})
                if data.get('auto_equip_after') and state['status'] in ('finished','finished-with-deferred'):
                    print(json.dumps({'phase':'equipping_final_builds'}),flush=True)
                    from .finish_equip import apply_finished
                    result['equipment']=apply_finished(state,data.get('equip_scene'))
                    save(Path(state['directory'])/'auto-equip-policy.json',{'enabled':False,'status':'verified'})
            else:raise ValueError('Unknown UI operation')
        if kind in ('start','resume'):
            if state.get('review_needed'):result['review_needed']=True
            result_equipment.attach_finished(output,result,state)
        save(output,result)
    except Exception as exc:
        if kind in ('start','resume'):
            manifest=ROOT/'runtime/active-batch.json'
            if manifest.exists():
                state=json.loads(manifest.read_text(encoding='utf-8'))
                if state.get('status') in ('running','prepared'):
                    state['status']='stopped' if (ROOT/'runtime/stop.signal').exists() else 'needs-attention'
                    save(manifest,state)
                if kind=='start' and data and data.get('auto_equip_after') and state.get('started',0)>=job_started:
                    save(Path(state['directory'])/'auto-equip-policy.json',{'enabled':True,'scene':data.get('equip_scene')})
        from .job_control import stop_requested
        failure=dict(result or {})
        equipment_path=ROOT/'runtime/active-equip.json'
        if kind in ('start','resume','equip','retry-equip') and equipment_path.exists() and equipment_path.stat().st_mtime>=job_started:
            equipment=json.loads(equipment_path.read_text(encoding='utf-8'))
            if equipment.get('loadouts'):
                if 'report' in failure:failure['equipment']=equipment
                else:failure['loadouts']=equipment['loadouts']
        stopped=stop_requested(ROOT)
        failure.update(status='stopped' if stopped else 'failed',error=str(exc))
        save(output,failure)
        raise


def main():
    request=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    if os.environ.get('WORKBENCH_JOB_KIND',request['kind'])!=request['kind']:
        raise ValueError('任务类型与提交时不符，未操作游戏。')
    if request['kind'] not in ('scan','start','resume','equip','retry-equip','backend-check','reconcile','reshape-guide'):
        return _main(request)
    from .game_lease import GameLease
    try:
        with GameLease():
            from .execution_backend import selected,require_supported
            require_supported(ROOT,request['kind'])
            if request['kind'] in ('start','resume'):
                previous=upgrade_review.check_worker(ROOT/'runtime',request)
            if selected(ROOT)=='goodscanner':
                from .good_backend import prepare_game_job
                prepare_game_job(ROOT)
                if getattr(sys,'frozen',False) and request['kind'] in ('start','resume','reshape-guide'):
                    # Resolve UAC before writing a consumable batch or a pending hand.
                    from .good_backend import ensure_backend
                    ensure_backend(ROOT)
            if request['kind']=='resume':
                upgrade_review.resume(ROOT/'runtime',previous,request['review'])
            return _main(request)
    except Exception as exc:
        output=Path(request['output'])
        if not output.exists():save(output,{'status':'failed','error':str(exc)})
        raise


if __name__=='__main__':main()
