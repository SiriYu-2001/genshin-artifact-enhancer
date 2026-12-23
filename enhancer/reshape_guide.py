"""Prepare one selected Dust card, then observe the player's two decisions."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from .batch import save
from .dust import COST, NoMatureBuild, transition
from .dust_report import calculate
from .good_backend import ensure_backend, read
from .game_geometry import client_point
from .good_enhancement import request_matches, wire
from .job_control import stop_requested
from .loadouts import fingerprint
from .reshape_observer import Session, binding_for, read_session, states_equal
from .reshape_ocr import capture, live_frames, read_frame
from .ui_config import materialize_snapshot

KIND = 'reshape-guide'
ROW_Y = (228, 295, 362, 429)


def card_request(root, report, payload, data):
    import re
    source_id = payload.get('report_id', '')
    if not isinstance(source_id, str) or not re.fullmatch('[a-f0-9]{32}', source_id):
        raise ValueError('请重新选择一张已计算的推荐卡片')
    if not report or report.get('job_id') != source_id:
        raise ValueError('卡片已过期，请刷新重塑建议')
    mode = payload.get('objective')
    choices = report['rankings'].get(mode, [])
    if not choices:
        raise ValueError('此目标没有可执行的建议')
    choice = choices[0]
    options = report['options']
    cfg = data['dust']
    if any(cfg.get(k) != options.get(k) for k in ('budget','points','phase','four_line_only','respect_priority','metadata')):
        raise ValueError('预算、保底或筛选条件已变化，请重新计算重塑建议')
    if choice['cost'] > cfg['budget'] or choice['fingerprint'] != payload.get('fingerprint') or choice['selected'] != payload.get('selected'):
        raise ValueError('卡片身份、锁法或预算未经核实')
    if cfg['four_line_only'] and choice.get('upgrade_rolls_possible') != [5]:
        raise ValueError('只能准备已确认初始四词条的圣遗物')
    notice=payload.get('show_notice',True)
    if not isinstance(notice,bool):raise ValueError('重塑提示窗口设置无效')
    return {'source_report':source_id, 'objective':mode, 'choice':choice,'show_notice':notice}


def next_row(frame, wanted):
    marked = frame.get('marked')
    if marked is None:
        raise ValueError('词条选中标记不清楚，已停止点击')
    current, target = set(marked), set(wanted)
    if len(target)!=2 or not target.issubset(frame['stats']):
        raise ValueError('推荐的两个词条与游戏不符')
    if current == target:
        return None
    if frame['defined']:
        raise ValueError('定制件的两个固定词条与建议不符')
    change = current-target or target-current
    return next(i for i,key in enumerate(frame['stats']) if key in change)


def click_row(row, frame_size):
    """Only the four right-hand substat controls are addressable."""
    import win32api, win32con, win32gui, ctypes
    if type(row) is not int or not 0<=row<len(ROW_Y):
        raise ValueError('无效的词条行')
    if not ctypes.windll.shell32.IsUserAnAdmin():
        from .vision_session import request, LOCK
        from .navigation import ROOT
        return request(ROOT,LOCK,row=row,size=list(frame_size))
    u=ctypes.windll.user32
    u.SetThreadDpiAwarenessContext.restype=ctypes.c_void_p
    old=u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        h=win32gui.GetForegroundWindow()
        rect=win32gui.GetClientRect(h)
        if (win32gui.GetWindowText(h) not in ('原神','Genshin Impact') or
                win32gui.GetClassName(h) not in ('UnityWndClass','Qt5152QWindowIcon') or
                rect != (0,0,*frame_size)):
            raise ValueError('游戏焦点或客户区发生变化，已暂停选择词条')
        point=client_point(frame_size,1859,ROW_Y[row])
        pos=win32gui.ClientToScreen(h,point)
        win32api.SetCursorPos(pos)
        time.sleep(.10)
        if (win32api.GetCursorPos()!=pos or win32gui.GetForegroundWindow()!=h
                or win32gui.GetClientRect(h)!=rect or win32gui.ClientToScreen(h,point)!=pos
                or win32gui.GetAncestor(win32gui.WindowFromPoint(pos),2)!=h):
            raise ValueError('词条行被遮挡，已暂停选择')
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN,0,0,0,0)
        # Unity samples mouse buttons on frame boundaries. Back-to-back down/up
        # was missed on an ordinary unlocked row even with the correct position.
        try:time.sleep(.09)
        finally:win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP,0,0,0,0)
        time.sleep(.12)
        if win32gui.GetForegroundWindow()==h and win32gui.GetClientRect(h)==rect:
            win32api.SetCursorPos(win32gui.ClientToScreen(h,client_point(frame_size,1080,610)))
    finally:
        if old:u.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))


def open_piece(target, name, directory):
    body={'action':'reshape_open','operationId':str(uuid4()),'artifact':wire(target),
          'name':name,'sourceKind':target.special}
    _,res=ensure_backend().run('/enhance',body,directory/'locate','reshape_open',timeout=360)
    evidence=json.loads(res['results'][0]['message'])
    if not request_matches(evidence.get('request'),body) or evidence.get('preparedPage')!='reshape' or evidence.get('confirmed') is not False:
        raise ValueError('未取得指定圣遗物的重塑页定位回执')


def focus_for_preparation(root, emit):
    """Request focus once. If Windows defers activation, retain the clicked card."""
    import win32gui,win32con
    def is_game(h):
        return win32gui.GetWindowText(h) in ('原神','Genshin Impact') and win32gui.GetClassName(h) in ('UnityWndClass','Qt5152QWindowIcon')
    games=[]
    win32gui.EnumWindows(lambda h,_:games.append(h) if is_game(h) else None,None)
    if len(games)!=1:raise ValueError('未找到唯一的原神窗口')
    game=games[0]
    if game!=win32gui.GetForegroundWindow():
        if win32gui.IsIconic(game):win32gui.ShowWindow(game,win32con.SW_RESTORE)
        try:win32gui.SetForegroundWindow(game)
        except Exception:pass  # The foreground check below determines the outcome.
    deadline=time.monotonic()+90
    informed=False
    while time.monotonic()<deadline:
        if stop_requested(root):raise InterruptedError('已中断')
        if win32gui.GetForegroundWindow()==game:
            frame=capture()
            if frame is not None:return frame
        if not informed:
            emit({'stage':'waiting_focus','message':'请切回原神，工坊会继续本张卡片，无需重新点选。'})
            informed=True
        time.sleep(.18)
    raise ValueError('等待原神前台超时；本次没有点击游戏')


def read_ready(target, name, tmp, root, emit):
    last='等待重塑页面稳定'
    deadline=time.monotonic()+90
    failures=0
    while time.monotonic()<deadline and failures<5:
        if stop_requested(root):raise InterruptedError('已中断')
        im=capture()
        if im is None:
            time.sleep(.25);continue
        event=read_frame(im,tmp)
        if event['stage']=='ready' and states_equal(event,target,name) and event['phase'] is not None:
            event['client_size']=im.size
            return event
        if event['stage']=='confirm_spend':
            emit({'stage':'cancel_early_dialog','message':'准备尚未核实。请取消当前花尘弹窗，工坊会在原页继续核对。'})
            time.sleep(.4);continue
        last=event.get('reason',event['stage']);failures+=1
        time.sleep(.12)
    raise ValueError('无法核实目标重塑页：'+last)


def write_snapshot(root, snapshot, report_id, state):
    parent=root/'runtime/reshape-inventories';parent.mkdir(parents=True,exist_ok=True)
    dest=parent/('reshape-'+report_id)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage=Path(tmp)/'ready'
            materialize_snapshot(snapshot['path'],snapshot.get('updates'),stage)
            rows=read(stage/'enhancer-artifacts.json');prefix=Path(snapshot['path']).name
            for row in rows:
                change=state['overlay'].get(f"{prefix}:{row['index']}")
                if change:
                    row['substats']=change['substats'];row['enhancement_kind']=change['enhancement_kind']
                    row['special']=change['enhancement_kind']=='defined'
                    row['roll_history_metadata']=change['reshape_metadata']
                    row['computed_roll_hints']={}
            save(stage/'enhancer-artifacts.json',rows)
            save(stage/'reshape-info.json',{'source':snapshot['id'],'report':report_id,'spent':state['spent'],
                                              'ownership_stale':snapshot.get('ownership_stale', True)})
            stage.replace(dest)
    info = read(dest/'reshape-info.json', {})
    if (info.get('source'),info.get('report'),info.get('spent')) != (snapshot['id'],report_id,state['spent']):
        raise ValueError('重塑快照与本次核对记录不符')
    return {'id':sha256(str(dest.resolve()).encode()).hexdigest()[:16],'path':str(dest.resolve()),
            'ownership_stale':snapshot.get('ownership_stale',False),'label':'重塑后已核实的库存'}


def run(root, req, emit):
    source=req['source_report'];choice=req['choice'];sid=choice['id'];pair=sorted(choice['selected'])
    hand=root/'runtime/dust-hands'/source;hand.mkdir(parents=True,exist_ok=True)
    snap=req['snapshot'];config=Path(req['config']);cfg=read(config/'config.json')
    opt=cfg['dust'];budget=opt['budget'];active=root/'runtime/dust-hand-pending.json'
    if active.exists():
        marker = read(active,{})
        if (marker.get('report'),marker.get('id'),marker.get('pair')) != (source,sid,pair):
            raise ValueError('上一手重塑仍待核对，请返回原推荐卡片继续观察')
    # Ignore UI ranking order in the binding: the recorded request itself pins the pair.
    opts={'dust':budget,'points':opt['points'],'phase':opt['phase'],'frost':0,'crafts':0,
          'days':0,'four_line_only':opt['four_line_only']}
    journal = hand/'hand.sqlite3'
    intent = read(hand/'intent.json')
    if active.exists() and not journal.exists():
        raise ValueError('原手重塑记录缺失，无法核对，已停止导航')
    if journal.exists() and (intent or active.exists()):
        recorded = read_session(journal)
        if active.exists() and not (recorded['pending'] or recorded['history']):
            raise ValueError('待核对标记缺少本手记录，已停止导航')
        if recorded['pending'] or recorded['history']:
            if not intent or intent.get('id') != sid or intent.get('pair') != pair:
                raise ValueError('请用上次所选的卡片核对实际结果')
        if recorded['history']:
            # The user may already have kept a new version. Its fingerprint
            # and even its priority owner can now differ from the original card.
            if recorded['binding'] != binding_for(config,snap,req['demand_id'],opts):
                raise ValueError('已核实的重塑记录与本次库存或配置不符')
            return publish_hand(root, req, recorded, emit)
    with closing(Session(config,snap,req['demand_id'],opts,journal,guided=True)) as session, tempfile.TemporaryDirectory() as tmp:
        state = session.load()
        if sid not in session.items:
            raise ValueError('当前优先级分配已排除目标，请重新计算建议')
        target,name=session.items[sid]
        if (session.planner.identity_counts[fingerprint(target)]!=1 or fingerprint(target)!=choice['fingerprint']
                or target.level!=20 or target.rarity!=5):
            raise ValueError('库存目标不唯一或属性已改变，请更新库存')
        resuming = bool(state['pending'])
        if not resuming:
            save(hand/'intent.json',{'id':sid,'pair':pair})
            emit({'stage':'locating','name':name,'selected':pair,'message':'正在定位 '+name})
            first=focus_for_preparation(root,emit)
            entry=read_frame(first,tmp) if first is not None else {}
            if entry.get('stage')!='ready' or not states_equal(entry,target,name):
                open_piece(target,name,Path(req['output']).parent)
            expected=None
            for _ in range(5):
                f=read_ready(target,name,tmp,root,emit)
                if f['cost']!=COST[target.slot] or f['cost']!=choice['cost'] or f['cost']>min(f['balance'],budget):
                    raise ValueError('余额、费用或本次预算不匹配')
                if (f['points'],f['phase'])!=(state['points'],state['phase']):
                    changed=any(transition(f['points'],f['phase'],c)['guarantee']!=
                                transition(state['points'],state['phase'],c)['guarantee']
                                for c in (1,2) if c<=budget)
                    if changed:
                        return finish_report(config,snap,req,{'stage':'progress_changed','spent':0,
                            'remaining':budget,'points':f['points'],'phase':f['phase'],'balance':f['balance']},emit)
                    state.update(points=f['points'],phase=f['phase'])
                    with session.db:session.write(state)
                if f['guarantee']!=transition(f['points'],f['phase'],f['cost'])['guarantee'] or f['defined']!=(target.special=='defined'):
                    raise ValueError('本次保底或定制状态未经核实')
                if expected is not None and (f.get('marked') is None or set(f['marked'])!=expected):
                    import shutil
                    shutil.copy2(Path(tmp)/'frame.png',hand/'lock-unverified.png')
                    raise ValueError(f'勾选未核实，预期 {sorted(expected)}，画面读取 {f.get("marked")}，未再次点击')
                row=next_row(f,pair)
                if row is None:
                    event=session.feed(f,recommend=False)
                    if event['stage']!='ready' or not event['within_budget']:raise ValueError(event.get('reason','准备未核实'))
                    save(active,{'report':source,'id':sid,'pair':pair,'job':Path(req['output']).parent.name})
                    emit(dict(event,name=name,balance=f['balance'],points=f['points'],phase=f['phase'],guarantee=f['guarantee']))
                    break
                expected=set(f['marked']) ^ {list(f['stats'])[row]}
                if stop_requested(root):raise InterruptedError('已中断')
                click_row(row,f['client_size']);time.sleep(.38)
            else:raise ValueError('无法核实两条优先词条')
        if not session.load()['history']:
            last=None
            with live_frames() as stream:
                for im in stream:
                    if stop_requested(root):raise InterruptedError('已中断，核对记录保留')
                    if im is None:
                        time.sleep(.2);continue
                    f=read_frame(im,tmp)
                    if f['stage']=='ready' and not session.load()['pending'].get('result'):
                        # Once armed, never replace the before frame or issue further input.
                        event={'stage':'await_user','name':name,'cost':choice['cost'],'selected':pair}
                        before=session.load()['pending']['before']
                        cancel=(Path(req['output']).parent/'cancel-unspent').exists()
                        if cancel and states_equal(f,target,name) and all(f[k]==before[k] for k in ('balance','points','phase')):
                            with session.db:
                                state=session.load();state['pending']=None;session.write(state)
                            active.unlink(missing_ok=True)
                            emit({'stage':'cancelled','message':'已核实余额和进度未变，本手结束'})
                            return {'kind':KIND,'status':'cancelled','spent':0}
                        if f['balance']!=before['balance'] or (f['points'],f['phase'])!=(before['points'],before['phase']):
                            event={'stage':'needs_reconciliation','reason':'余额或保底已变化，缺少新旧对比证据，请勿再次重塑'}
                        elif (not states_equal(f,target,name) or f['pair']!=pair
                              or any(f[k] != before[k] for k in ('defined','cost','guarantee'))):
                            event={'stage':'needs_reconciliation','reason':'请核对原物品和选定词条'}
                        elif resuming:
                            # Re-enable the unspent cancellation control only
                            # after a fresh frame verifies the original hand.
                            event = dict(event,stage='ready',item=sid,remaining=budget,within_budget=True,
                                         balance=f['balance'],points=f['points'],phase=f['phase'],guarantee=f['guarantee'])
                            resuming = False
                    elif f['stage'] in ('ready','compare'):
                        event=session.feed(f,recommend=False)
                    else:event=f
                    if event!=last:
                        emit(event);last=event
                    if event['stage']=='settled':break
                    if f['stage'] in ('unverified','unknown') and not (hand/'unreadable.png').exists():
                        im.save(hand/'unreadable.png')
        return publish_hand(root, req, session.load(), emit)


def publish_hand(root, req, state, emit):
    source = req['source_report']
    choice = req['choice']
    if state['pending'] or len(state['history']) != 1:
        raise ValueError('等待唯一的已核实重塑结果')
    receipt = state['history'][0]
    if (receipt['item'] != choice['id'] or sorted(receipt['selected']) != sorted(choice['selected'])
            or receipt['cost'] != choice['cost'] or receipt['cost'] != state['spent']):
        raise ValueError('重塑结果与原卡片不符')
    updated = write_snapshot(root, req['snapshot'], source, state)
    result = finish_report(Path(req['config']), updated, req, dict(receipt,stage='settled'), emit)
    save(Path(req['output']),result)
    active = root/'runtime/dust-hand-pending.json'
    if read(active,{}).get('report') == source:
        active.unlink(missing_ok=True)
    return result


def finish_report(config,snapshot,req,receipt,emit):
    emit({'stage':'recalculating','message':'正在按实际状态计算下一手'})
    changes={'budget':receipt['remaining'],'points':receipt['points'],'phase':receipt['phase']}
    try:
        result=calculate(config,snapshot,req['demand_id'],overrides=changes,immediate=True)
    except NoMatureBuild:
        if receipt['stage'] != 'settled':
            raise
        # Choosing the offered roll can invalidate a hard CR/ER floor. The
        # receipt still stands even when there is no legal next recommendation.
        result={'kind':KIND,'status':'completed','options':changes,
                'message':'本手已核实。重塑后的库存缺少满足下限的满级配装，已停止推荐。'}
    result['guide']=receipt
    result['guide']['snapshot_id']=snapshot['id']
    return result
