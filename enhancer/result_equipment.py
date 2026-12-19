"""Wear exact displayed builds, without changing the user's saved loadout library."""
from pathlib import Path

from .batch import apply_updates, save
from .campaign import allocate, Campaign, Demand
from .finish_equip import select_final
from .loadouts import plan_file, save_allocation
from .model import Profile
from .report import load_scan
from .upgrade_review import inventory_stamp, digest, load


def attach(output, result, allocation, snapshot, config=None):
    valid = [row for row in allocation['demands'] if row['status']=='ready'
             and len(row['items'])==5 and all(a['level']==20 for a in row['items'])]
    if not valid:
        return
    rows = [dict(id=row['id'], character=row['character'], name=row['name']) for row in valid]
    scenes = []
    for i in range(len(allocation.get('scenarios') or [None])):
        chosen, _ = select_final(allocation, i)
        names = allocation.get('scenario_names') or []
        scenes.append(dict(label=names[i] if i<len(names) else '全部角色',
                           ids=[row['id'] for row in chosen]))
    options = dict(rows=rows, scenes=scenes, borrow=allocation.get('equipment')=='borrow')
    payload = dict(options=options, snapshot=snapshot, signature=inventory_stamp(snapshot),
                   demands=valid, equipment=allocation['equipment'], config=config)
    save(Path(output).parent/'wear.json', payload)
    result['wear'] = dict(options, signature=digest(payload))


def attach_finished(output, result, state):
    if state.get('status') not in ('finished','finished-with-deferred') or result.get('equipment'):
        return
    directory = Path(state['directory'])
    snap = dict(path=state['scan_directory'], updates=str(directory/'inventory-updates.json'))
    if state.get('kind') == 'campaign':
        allocation = load(directory/'plan.json')
    else:
        pool, names, coverage = load_scan(snap['path'])
        if not coverage['complete']:
            return
        p = Profile.load(state['profile'])
        policy = 'borrow' if state['ownership']=='borrow' else 'protected'
        campaign = Campaign([Demand('single', p)], policy, 'priority', None, [])
        allocation = allocate(apply_updates(pool, load(snap['updates'])), campaign, names)
        result['report']['demands'] = allocation['demands']
    attach(output, result, allocation, snap)


def prepare(backend, payload):
    job = backend.job or {}
    if (job.get('status') not in ('completed','deferred') or job.get('kind') not in ('preview','start','resume')
            or job['id'] != payload.get('result_job') or job.get('stop_requested')):
        raise ValueError('配装结果已变化，请重新计算。')
    record = load(Path(job['output']).parent/'wear.json')
    if not record or digest(record) != job.get('wear_hash'):
        raise ValueError('找不到对应的穿戴方案，请重新计算。')
    opts = record['options']
    snap = record['snapshot']
    if job['kind']=='preview':
        current = backend.snapshot(snap['id'])
        if current != snap or record['config'] != backend.store.config(job['request']['config_id']):
            raise ValueError('库存或角色配置已变化，请重新计算。')
    if inventory_stamp(snap) != record['signature']:
        raise ValueError('装备属性已变化，请重新计算。')
    if snap.get('ownership_stale') and not opts['borrow']:
        raise ValueError('库存的装备归属已过期，请先更新。')
    if payload.get('single') is not None:
        key = payload['single']
        if key not in {r['id'] for r in opts['rows']}:
            raise ValueError('请选择结果中的完整配装。')
        ids = [key]
    else:
        i = payload.get('scene')
        if type(i) is not int or not 0 <= i < len(opts['scenes']):
            raise ValueError('请选择有效的穿戴场景。')
        ids = opts['scenes'][i]['ids']
    if not ids or payload.get('ids') != ids:
        raise ValueError('角色或场景与显示的穿戴清单不一致。')
    rows = [row for row in record['demands'] if row['id'] in ids]
    return snap, dict(demands=rows, equipment=record['equipment'])


def freeze(directory, request, allocation):
    snapshot = request['snapshot']
    file = directory/'selected.json'
    library = directory/'result-library.json'
    save(file, allocation)
    save_allocation(file, library)
    plan = plan_file(library, request['ids'], snapshot['path'], snapshot.get('updates'))
    if plan['status'] != 'ready':
        raise ValueError('目标缺失、属性重复或存在穿戴冲突，未操作游戏。')
    if allocation['equipment']=='protected' and any(o['previous_owner'] for o in plan['operations']):
        raise ValueError('有装备已被其他角色穿戴，请核对借用策略。')
    request['result_signature'] = inventory_stamp(snapshot)
