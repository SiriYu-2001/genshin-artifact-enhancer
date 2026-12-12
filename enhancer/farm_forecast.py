"""Explicit, offline natural farming forecast with an optional one-item comparison."""
from pathlib import Path

from .longterm import settings as forecast_settings


def settings(options):
    if not isinstance(options,dict) or options.get('resource') not in ('none','dust','elixir'):
        raise ValueError('请选择仅刷取、期末重塑或期末定制')
    values={k:v for k,v in options.items() if k!='resource'}
    return dict(forecast_settings(values),enabled=True,resource=options['resource'])


def calculate(config,snapshot,demand_id,options,progress=lambda event:None):
    from .campaign import Campaign,allocate
    from .batch import apply_updates
    from .model import Profile
    from .report import load_scan
    from .longterm import calculate as forecast
    import json

    params=settings(options)
    opts=dict(params)
    resource=opts.pop('resource')
    config=Path(config)
    campaign=Campaign.load(config/'campaign.json')
    index=next((i for i,d in enumerate(campaign.demands) if d.id==demand_id),None)
    if index is None:raise ValueError('请选择角色与用途')
    profile=campaign.demands[index].profile
    if profile.data['set_requirement']!=4:raise ValueError('长期规划暂只支持四件套')
    if campaign.equipment=='protected' and snapshot.get('ownership_stale'):
        raise ValueError('装备归属已过期，请更新库存')
    if resource=='none':
        pool,names,coverage=load_scan(snapshot['path'])
        if not coverage['complete']:raise ValueError('需要完整库存快照')
        if snapshot.get('updates'):
            pool=apply_updates(pool,json.loads(Path(snapshot['updates']).read_text(encoding='utf-8-sig')))
        if campaign.allocation=='priority' and index:
            campaign.demands=campaign.demands[:index+1]
            # Earlier builds reserve their items. The forecast only needs their
            # allocation, not their low-level enhancement recommendations.
            profile=Profile(allocate(pool,campaign,names)['demands'][-1]['effective_profile'])
        result=forecast(pool,profile,{'kind':'farm-forecast','options':{},'actions':[]},opts,progress=progress)
        result['scope']='只模拟自然掉落。两套各占一半，另一套可作散件。按升满至 +20 后的潜力重新配装。'
    else:
        overrides={'longterm':opts,'objective':'efficiency'}
        if resource=='dust':
            from .dust_report import calculate as report
            advice=report(config,snapshot,demand_id,progress,overrides=overrides)
        else:
            from .elixir_report import calculate as report
            overrides['compare_dust']=False
            advice=report(config,snapshot,demand_id,progress,overrides=overrides,single_only=True)
        result=advice['longterm']
    return dict(kind='farm-forecast',status='completed',character=profile.data['character'],
                demand_name=profile.data['name'],set_label=profile.data['set_label'],options=params,forecast=result)
