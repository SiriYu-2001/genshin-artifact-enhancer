"""Read-only enhancement proposals and single-use, inventory-bound approvals."""
from pathlib import Path
import hashlib
import json
import time

from .batch import apply_updates, save
from .campaign import Campaign, Demand, plan
from .capped import expected_gain
from .job_control import pending_operations
from .model import Profile
from .report import load_scan

KIND = 'enhance-preview'
MAX_AGE = 30 * 60
STALE = '配置、库存或任务已变化，请重新预览强化。'


def read(path):
    return Path(path).read_bytes() if Path(path).is_file() else b''


def load(path):
    return json.loads(read(path) or b'{}')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def inventory_stamp(snapshot):
    root = Path(snapshot['path'])
    paths = [root / name for name in ('enhancer-artifacts.json', 'scan-count.json',
             'ownership-overrides.json', 'good.json', 'import-info.json', 'snapshot-source.json',
             'reshape-info.json')]
    if snapshot.get('updates'):
        paths.append(Path(snapshot['updates']))
    return files_digest(paths)


def files_digest(paths):
    return digest([(str(path), hashlib.sha256(read(path)).hexdigest()) for path in paths])


def inputs(runtime, mode, config=None, snapshot=None):
    if pending_operations(runtime):
        raise ValueError('仍有强化消耗待核对，请先核对上次结果。')
    if (runtime/'dust-hand-pending.json').exists():
        raise ValueError('请先核对上一手重塑。')
    state = load(runtime/'active-batch.json')
    extra = [runtime/'active-equip.json', runtime/'execution-backend.json']
    if mode == 'resume':
        if state.get('status') not in ('stopped', 'needs-attention', 'cancelled'):
            raise ValueError('没有可继续的强化任务。')
        directory = Path(state['directory'])
        snapshot = dict(path=state['scan_directory'], updates=str(directory/'inventory-updates.json'))
        extra.append(directory/'auto-equip-policy.json')
        if state.get('kind') == 'campaign':
            file = Path(state['config'])
            extra += [file] + [file.parent/d['profile'] for d in load(file)['demands']]
        else:
            extra.append(Path(state['profile']))
        extra.extend(Path(run)/'target-state.json' for run in state['runs'])
    elif mode == 'start' and snapshot and config:
        if state.get('status') not in (None, 'finished', 'finished-with-deferred', 'cancelled'):
            raise ValueError('还有未结束的强化任务，请先继续或结束本轮。')
        if config['equipment'] == 'protected' and snapshot.get('ownership_stale'):
            raise ValueError('装备归属可能已过期，请先更新库存。')
    else:
        raise ValueError('预览需要已保存的配置和库存。')
    stamp = digest([mode, config, snapshot, state, inventory_stamp(snapshot), files_digest(extra)])
    return state, snapshot, stamp


def position(identifier):
    return int(identifier.rsplit(':', 1)[1])


def reserved(scan, indices):
    return [f'{Path(scan).name}:{i}' for i in indices]


def approved(state, demand, candidate):
    """Only the reviewed physical item, demand and bootstrap policy may run."""
    review = state.get('review')
    if review is None:  # CLI batches created outside the desktop workflow.
        return True
    index = position(candidate['id'])
    return (index not in review['removed'] and
            [demand, index, bool(candidate.get('bootstrap'))] in review['allowed'])


def pause_for_review(manifest, state):
    state.update(status='stopped', review_needed=True)
    save(manifest, state)
    print(json.dumps({'message':'重算后出现未确认的新候选，已暂停。请预览后继续。'}), flush=True)


def prepare(backend, payload, request, config):
    mode = payload.get('mode')
    _, _, stamp = inputs(backend.runtime, mode, config, request.get('snapshot'))
    removed = payload.get('removed', [])
    if not isinstance(removed, list) or any(type(i) is not int or i < 1 for i in removed):
        raise ValueError('移出清单无效。')
    if removed or payload.get('previous'):
        report = previous(backend, payload.get('previous'), mode, stamp)
        known = {a['index'] for g in report['groups'] for a in g['items']} | set(report['removed'])
        if not set(removed) <= known:
            raise ValueError('只能移出预览中出现的圣遗物。')
    request.update(mode=mode, stamp=stamp, removed=sorted(set(removed)))


def previous(backend, identifier, mode, stamp):
    job = backend.job or {}
    if (job.get('kind') != KIND or job.get('status') != 'completed' or identifier != job['id']
            or job.get('stop_requested') or time.time()-job['finished'] > MAX_AGE):
        raise ValueError('强化预览已失效，请重新预览。')
    report = load(job['output'])
    if (report.get('mode') != mode or job['request']['stamp'] != stamp
            or job.get('review_hash') != digest(report)):
        raise ValueError(STALE)
    return report


def authorize(backend, payload, request, config):
    mode = request['kind']
    if payload.get('confirm_enhancement') != mode or (mode == 'start' and payload.get('fresh') is not False):
        raise ValueError('请先预览本轮候选，并明确确认执行强化。')
    state, _, stamp = inputs(backend.runtime, mode, config, request.get('snapshot'))
    report = previous(backend, payload.get('preview_id'), mode, stamp)
    visible = {a['index'] for g in report['groups'] for a in g['items']}
    omitted = payload.get('omit', [])
    if (not isinstance(omitted, list) or any(type(i) is not int or i not in visible for i in omitted)
            or any(a['bootstrap'] and a['index'] in omitted for g in report['groups'] for a in g['items'])):
        raise ValueError('起步套装已变更或移出项无效，请重算候选。')
    removed = set(report['removed']) | set(omitted)
    allowed = [[g['demand'], a['index'], a['bootstrap']] for g in report['groups']
               for a in g['items'] if a['index'] not in removed]
    if not allowed:
        raise ValueError('当前没有可执行候选。')
    if mode == 'resume':
        removed.update((state.get('review') or {}).get('removed', []))
    request['review'] = dict(mode=mode, stamp=stamp, allowed=allowed, removed=sorted(removed))


def check_worker(runtime, request):
    review = request.get('review') or {}
    mode = request['kind']
    if review.get('mode') != mode or not review.get('allowed'):
        raise ValueError('缺少本轮强化预览确认，已停止。')
    cfg = load(Path(request['config'])/'config.json') if mode == 'start' else None
    state, _, stamp = inputs(runtime, mode, cfg, request.get('snapshot'))
    if stamp != review.get('stamp'):
        raise ValueError(STALE)
    return state


def resume(runtime, state, review):
    # A previously interrupted item must re-enter the planner with its latest
    # verified attributes. Never replay its old request or discard a receipt.
    if pending_operations(runtime):
        raise ValueError('尚有未核对的强化。')
    state.update(status='prepared', review=review, review_needed=False)
    if state.get('jobs') and state['jobs'][-1]['status'] == 'running':
        state['jobs'][-1]['status'] = 'replanned'
    save(runtime/'active-batch.json', state)


def _card(a, name, decision, profile, prepared):
    bootstrap = bool(decision.get('bootstrap'))
    inspect = a.special == 'unknown' or decision['action'] == 'inspect'
    ordinary = not (bootstrap or inspect)
    return dict(index=position(a.id), name=name, slot=a.slot, main=a.main, set_key=a.set_key,
                level=a.level, checkpoint=min(20, 4*(a.level//4+1)), bootstrap=bootstrap,
                inspect=inspect, locked=a.locked, owner=a.equipped,
                stats=[dict(key=s.key, value=float(s.value), pending=s.pending) for s in a.stats],
                probability=[decision['probability_lower'], decision['probability_upper']] if ordinary else None,
                gain=expected_gain(a, profile, prepared) if ordinary else None)


def calculate(runtime, request):
    mode = request['mode']
    cfg = load(Path(request['config'])/'config.json') if mode == 'start' else None
    state, snapshot, stamp = inputs(runtime, mode, cfg, request.get('snapshot'))
    if stamp != request['stamp']:
        raise ValueError(STALE)
    scan = Path(snapshot['path'])
    pool, names, coverage = load_scan(scan)
    if not coverage['complete']:
        raise ValueError('库存不完整，请重新扫描或导入。')
    changes = load(snapshot['updates']) if snapshot.get('updates') else {}
    committed, prior = {}, []
    if mode == 'resume':
        prior = (state.get('review') or {}).get('removed', [])
        for directory in state['runs']:
            obs = load(Path(directory)/'target-state.json')
            if obs:
                changes[f"{scan.name}:{obs['index']}"] = obs
        policy = load(Path(state['directory'])/'auto-equip-policy.json')
        if state.get('kind') == 'campaign':
            campaign = Campaign.load(state['config'])
            committed = state.get('bootstrap_plans', {})
        else:
            p = Profile.load(state['profile'])
            campaign = Campaign([Demand('single', p)], 'borrow' if state['ownership']=='borrow'
                                else 'protected', 'priority', None, [])
            committed = {'single':state.get('bootstrap_plan')}
    else:
        campaign = Campaign.load(Path(request['config'])/'campaign.json')
        if cfg['mode'] == 'single':
            campaign.demands[0].id = 'single'
            campaign.scenarios = None
        policy = dict(enabled=cfg.get('auto_equip_after', False), scene=cfg.get('equip_scene'))
    removed = set(request['removed']) | set(prior)
    blocked = set(reserved(scan, removed))
    if (blocked | set(changes)) - set(names):
        raise ValueError(STALE)
    campaign.reserved_ids = sorted(set(campaign.reserved_ids) | blocked)
    pool = apply_updates(pool, changes)
    lookup = {a.id:a for a in pool}
    cache = {}
    def progress(i, total, name):
        print(json.dumps(dict(phase='review', message=f'正在预览 {i}/{total} · {name}，尚未执行强化。')), flush=True)
    result = plan(pool, campaign, names, cache=cache, bootstrap_plans=committed, progress=progress)
    groups = []
    for row in result['demands']:
        p = Profile(row['effective_profile'])
        prepared = cache.pop(row['id']).get('baseline')
        items = []
        for decision in row['decisions']:
            if decision['action'] not in ('enhance', 'inspect'):
                continue
            a = lookup[decision['id']]
            if a.id in blocked:
                raise ValueError('已移出物品意外返回候选，已阻止执行。')
            items.append(_card(a, names[a.id], decision, p, prepared))
        boot = row.get('bootstrap') or {}
        groups.append(dict(demand=row['id'], character=row['character'], name=row['name'],
                           threshold=row['threshold'], items=items, status=row['status'],
                           deferred=len(row['deferred']), feasibility=boot.get('feasibility_probability_estimate'),
                           score=boot.get('expected_score_lower_model')))
    if inputs(runtime, mode, cfg, request.get('snapshot'))[2] != stamp:
        raise ValueError(STALE)
    scene = policy.get('scene')
    labels = campaign.scenario_names or []
    return dict(kind=KIND, status='preview', mode=mode, groups=groups, removed=request['removed'],
                prior_count=len(prior), source=snapshot.get('label','上次任务库存'), date=snapshot.get('date',''),
                auto_equip=bool(policy.get('enabled')), scene=labels[scene] if type(scene) is int and 0<=scene<len(labels) else '',
                config_id=request.get('config_id'), snapshot_id=snapshot.get('id'))
