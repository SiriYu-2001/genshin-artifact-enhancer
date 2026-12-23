"""Owned GOODScanner backend: scanning, equipment and bounded enhancement."""
from datetime import datetime
from functools import lru_cache
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import uuid
from urllib.parse import urlparse

import requests

from .navigation import ROOT
from .game_geometry import supported_client
from .job_control import stop_requested
from .batch import save

REVISION='bffc4aad040eac0bb5f10c8b0b2ef86121fb29b5'


class InputNotSent(RuntimeError):
    """The request was positively rejected before any game operation was queued."""


def add_failure_note(error,message):
    """Keep the primary exception intact on packaged Python 3.10 as well."""
    if hasattr(error,'add_note'):error.add_note(message)
    else:
        error.__notes__=getattr(error,'__notes__',[])+[message]
        print(json.dumps({'phase':'backend_cleanup_failed','message':message},ensure_ascii=False),flush=True)


def failure_details(rows):
    # A skipped earlier slot can precede the actual failed flex slot in wire order.
    primary=[r for r in rows if r.get('status') not in ('skipped','aborted')]
    return '；'.join(dict.fromkeys(str(r.get('message',r.get('status'))) for r in (primary or rows)))


def explain_failure(details):
    if 'Stage preconditions not met' in details or 'Stage preconditions changed' in details:
        requirements=(('level_not_upgradable','当前目标已满20级，请更新库存后重新计算'),
                      ('material_tray_not_empty','素材栏不是空的，请先移除已放入的材料'),
                      ('stage_add_unverified','未确认“阶段放入”模式，请点击素材栏旁的齿轮，打开“开启阶段放入功能”，确认按钮显示“阶段放入”'),
                      ('low_rarity_filter_unverified','未确认“4星及以下素材”筛选，请把素材下拉框设为“4星及以下素材”'))
        fixes=[message for code,message in requirements if code in details]
        if not fixes:
            return '强化前置检查未通过，未点击阶段放入或强化。请检查目标未满20级、素材栏为空、按钮显示“阶段放入”、下拉框为“4星及以下素材”，并在放入设置中关闭五星素材。若画面已符合要求，请提供失败目录的 frame.png、error.json、request.json。'
        return '强化前置检查未通过，未点击阶段放入或强化。'+'；'.join(fixes)+'。若画面已符合要求，请提供失败目录的 frame.png、error.json、request.json。'
    if 'Stage observation unreadable' in details:
        fields=(('Material count OCR','材料栏数量（已放入项数/15）'),
                ('material count fraction','材料栏数量（已放入项数/15）'),
                ('Material count label','材料栏标题'),
                ('Enhancement title mismatch','圣遗物名称'),
                ('Current level OCR','当前等级'),
                ('Main stat label mismatch','主属性标签'),
                ('substat layout','副属性区域'),
                ('Substat keys changed','副属性种类'),
                ('Not enhancement page','强化页面标识'))
        field=next((label for token,label in fields if token in details),None)
        if field:
            return f'阶段放入后无法可靠识别{field}，未点击强化。失败诊断目录中的 frame.png、error.json 和 stage-observations.json 可用于排查。'
    for needle,message in (
        ('Stage setting enable unverified','未能确认“开启阶段放入功能”已打开，未重复切换开关、未放入素材。请检查放入设置；settings-observations.json 记录了切换后的读数。'),
        ('Stage setting switch unreadable','无法确认阶段放入开关的状态，未继续操作。请检查游戏的放入设置；失败画面及 settings-observations.json 已保存。'),
        ('Stage setting label unverified','无法识别“开启阶段放入功能”设置项，未继续操作。请检查游戏放入设置页面。'),
        ('Five-star setting switch unreadable','无法确认五星素材开关已关闭，已停止。请在放入设置中关闭“可快捷放入5星圣遗物作为强化素材”。'),
        ('Material settings dialog not recognized','无法确认游戏的放入设置弹窗，已停止后续点击。请检查失败画面，不要手动点击强化。'),
        ('Artifact filter controls not verified','圣遗物筛选面板未识别完整，已停止后续点击。请确认游戏在“背包 → 圣遗物”页面；失败目录中的 frame.png 和 observations.json 可用于排查。'),
        ('Stage add produced no materials','阶段放入后材料栏仍为空，未点击强化。请检查是否有可用的四星及以下素材或经验材料；若材料充足，请查看保存的阶段诊断。'),
        ('Stage target identity changed','阶段放入前后的目标属性不一致，未点击强化；已保存两次读数供核验。'),
        ('Stage experience changed','阶段放入前后的经验读数发生变化，未点击强化；已保存诊断。'),
        ('Stage material filter changed','阶段放入后的素材筛选不再是四星及以下，已阻止强化。'),
        ('Stage observation unreadable','阶段放入后的画面在限定时间内无法完整识别，未点击强化；失败画面已保存。'),
        ('Unresolved enhancement confirmation','本次强化的结果还未确认。请保持该圣遗物的强化页，点击“核对上次结果”；程序不会重发确认。'),
        ('Entry navigation blocked by unconfirmed enhancement','先核对上次强化结果。若需要读回游戏，请停在原目标的强化页；核对前不会自动返回或换页。'),
        ('Entry protected confirmation or material tray','检测到确认弹窗、重塑选择或未核实为空的材料栏。请手动处理当前页面后再开始。'),
        ('Entry filter panel is open','当前停在圣遗物筛选面板。请先关闭面板，确认返回圣遗物网格，再继续任务。'),
        ('Entry page unverified','未能确认游戏入口或切页结果，已停止导航。请先关闭游戏弹窗，扫描或强化切到“背包 → 圣遗物”，换装切到角色页或大世界。失败目录保留了入口画面。'),
        ('Game window activation failed','无法把原神切到前台。请点击游戏窗口，再继续任务。'),
        ('Target search interrupted','定位过程中翻页或截图被中断，尚未查完目标列表；这不表示圣遗物不存在。具体终止原因已记录，未确认强化。'),
        ('Borrowing is disabled','这件目标目前穿在其他角色身上，原配装禁止借用。可以手动卸下后重试，或在恢复面板明确勾选本次允许借用；不会自动放宽原配置。'),
        ('Exact equipment target not found','未找到与保存属性完全一致的换装目标，本部位未点击装备。可在角色圣遗物页重试穿戴；若库存有手动变化，请重新扫描或导入并计算配装。'),
        ('Equipment search scroll unverified','换装列表的滚动位置无法确认，搜索已停止；不表示目标不存在。请回到角色圣遗物页重试穿戴，仍失败请提供本次换装日志与失败画面。'),
        ('Equipment set filter unverified','未能确认换装套装筛选已生效，已停止定位。请回到角色圣遗物页后重试穿戴。'),
        ('Exact target not located','未找到属性一致的目标。请检查库存是否已变化，必要时重新导入或扫描。'),
        ('Five-star quick-add','未确认五星快捷放入已关闭。请在游戏的放入设置中关闭五星素材后重试。'),
        ('Five-star or unrecognized material','素材星级未通过检查，本次确认已被阻止。'),
        ('Four known substats','导入数据缺少第4条属性。请扫描当前筛选或更新导出文件。'),
        ('Enhancement title mismatch','无法精确识别当前圣遗物名称，已停止，未据此确认强化；原始失败画面和 OCR 读数已保存。'),
        ('Current level OCR','当前等级无法可靠识别，已停止，未据此确认强化；原始失败画面和等级读数已保存。'),
        ('material count fraction','材料栏数量无法可靠识别，已阻止强化；失败画面已保存。'),
        ('Main stat label mismatch','当前主属性标签未通过识别检查，已停止；失败画面已保存。'),
        ('Enhancement observation failed','当前强化页无法完整识别，已停止；失败画面和具体字段错误已保存。'),
    ):
        if needle in details:return message
    return 'GOODScanner 未完成：'+details


def read(path,default=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (ValueError,OSError):return default


def _running_image(pid):
    """Wait/query the image path only. No command lines or process memory."""
    if os.name!='nt' or type(pid) is not int or not (0<pid<=0xffffffff):
        return None
    from ctypes import wintypes as W
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];kernel.OpenProcess.restype=W.HANDLE
    kernel.CloseHandle.argtypes=[W.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
    kernel.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD];kernel.WaitForSingleObject.restype=W.DWORD
    handle=kernel.OpenProcess(0x1000|0x100000,False,pid) # limited query + synchronize
    if not handle:
        error=ctypes.get_last_error()
        if error==87:return None
        raise RuntimeError(f'无法核验后台进程是否退出（Windows 错误 {error}），请退出旧工坊后重试')
    try:
        outcome=kernel.WaitForSingleObject(handle,0)
        if outcome==0:return None
        if outcome!=0x102:raise RuntimeError(f'查询后台退出信号失败（Windows 错误 {ctypes.get_last_error()}），停止标记已保留')
        buffer=ctypes.create_unicode_buffer(32768);size=W.DWORD(len(buffer))
        if not kernel.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)):
            if kernel.WaitForSingleObject(handle,0)==0:return None
            raise RuntimeError(f'无法核验后台程序路径（Windows 错误 {ctypes.get_last_error()}），停止标记已保留')
        return Path(buffer.value)
    finally:kernel.CloseHandle(handle)


def owned_process_running(state):
    return bool(state.get('exe_path') and _running_image(state.get('pid'))==Path(state['exe_path']))


# The long-lived host keeps the exact Popen handle. A journal PID is never
# sufficient authority to kill a process after a UI restart or PID reuse.
_native_child=None


def service_native_stop():
    global _native_child
    if _native_child is None:return
    process,shutdown,since=_native_child
    if process.poll() is not None:
        _native_child=None
    elif shutdown.is_file():
        if since is None:
            _native_child=(process,shutdown,time.monotonic())
        elif time.monotonic()-since>=1.2:
            process.kill()
            _native_child=None


def same_backend_instance(first,second):
    """A client may stop only its original instance, never a newer owner record."""
    return bool(first.get('instance')) and all(first.get(k)==second.get(k)
        for k in ('instance','pid','directory','exe_path','endpoint'))


def stop_owned_backend(root=ROOT,grace=2,*,expected_state=None):
    """Signal only this instance. The spawning host owns the kill handle."""
    root=Path(root)
    state=read(root/'runtime/goodscanner/server.json',{}) if expected_state is None else dict(expected_state)
    if state.get('directory'):
        directory=Path(state['directory']).resolve()
        if not directory.is_relative_to((root/'runtime/goodscanner/instances').resolve()):raise RuntimeError('后台目录不属于当前工坊')
        if directory.exists():(directory/'shutdown.signal').touch()
    deadline=time.monotonic()+grace
    while owned_process_running(state) and time.monotonic()<deadline:
        service_native_stop()
        time.sleep(.1)
    if owned_process_running(state):
        if not state.get('instance') or not state.get('directory') or not state.get('exe_path'):
            raise RuntimeError('后台身份无法核验，保留中断标记。请退出旧工坊后重试。')
        raise RuntimeError('后台尚未退出，停止标记已保留。请从右上角退出工坊后重新打开。')
    current=read(root/'runtime/goodscanner/server.json',{})
    if state and (same_backend_instance(state,current) or expected_state is None and state==current):
        state['state']='stopped';save(root/'runtime/goodscanner/server.json',state)


def legacy_controller_running(root):
    """A stale JSON 'running' flag is not a live legacy controller."""
    state=read(Path(root)/'runtime/session.json',{})
    if state.get('state')!='running':return False
    if _running_image(state.get('pid'))==(Path(root)/'bin/cocogoat-control.exe').resolve():return True
    host=_running_image(state.get('controller_pid'))
    return host is not None and host.name.lower() in ('powershell.exe','pwsh.exe')


def prepare_game_job(root=ROOT):
    """A new explicit game request may clear stop only after the old backend exits."""
    root=Path(root);stop=root/'runtime/stop.signal'
    unique=os.environ.get('ENHANCER_JOB_STOP_FILE')
    if unique and Path(unique).exists():raise RuntimeError('本次任务已中断；请重新开始任务')
    if not stop.exists():return
    stop_owned_backend(root)
    deadline=time.monotonic()+2
    legacy=root/'runtime/session.json'
    while legacy_controller_running(root) and time.monotonic()<deadline:time.sleep(.1)
    if legacy_controller_running(root):raise RuntimeError('旧版霜华控制器仍在运行，请退出旧工坊后重试；当前版不需要手动启动插件')
    if unique and Path(unique).exists():raise RuntimeError('本次任务已中断；请重新开始任务')
    stop.unlink(missing_ok=True)


def progress_notice(path,payload,stage,completed,total,context=None):
    current=path=='/scan' and payload.get('preserveFilters') is True
    notice={'phase':'scanning' if path=='/scan' else 'good_enhancement' if path=='/enhance' else 'good_equipment',
            'backend':'GOODScanner','stage':stage,'completed':completed,'total':None if current else total}
    if path=='/scan':notice.update(scope='current' if current else 'all',total_known=not current)
    if path=='/enhance' and context:
        notice.update({key:context[key] for key in ('target_name','target_set','off_piece') if key in context})
    return notice


class GoodClient:
    def __init__(self,state,root=ROOT):
        self.root=Path(root);self.state=state
        url=urlparse(state.get('endpoint',''))
        if url.scheme!='http' or url.hostname!='127.0.0.1' or not url.port or url.username or url.password or url.path:
            raise ValueError('GOODScanner endpoint must be a dedicated loopback port')
        self.http=requests.Session();self.http.trust_env=False
        self.http.headers.update(Authorization='Bearer '+state['token'],Origin='http://127.0.0.1')

    def request(self,method,path,body=None):
        allowed=('/workbench','/health','/status','/result?jobId=','/artifacts?jobId=') if method=='GET' else ('/scan','/equip','/enhance')
        if not any(path==p or (p.endswith('=') and path.startswith(p)) for p in allowed):raise ValueError('Unsupported GOODScanner operation')
        if method=='POST' and stop_requested(self.root):raise InputNotSent('已中断，不再发送游戏操作')
        response=self.http.request(method,self.state['endpoint']+path,json=body,allow_redirects=False,timeout=2 if path in ('/workbench','/health') else 8)
        if response.is_redirect is True:raise RuntimeError('拒绝视觉执行器重定向，未重发操作。')
        if not response.ok:
            try:message=response.json().get('error',f'HTTP {response.status_code}')
            except ValueError:message=f'HTTP {response.status_code}'
            error=InputNotSent if method=='POST' and response.status_code in (400,401,403,409,413) else RuntimeError
            raise error('GOODScanner：'+message)
        return response.json()

    def ready(self):
        try:
            value=self.request('GET','/workbench')
            return value.get('instance')==self.state['instance'] and value.get('revision')==REVISION
        except (requests.RequestException,ValueError,RuntimeError):return False

    def stop_failed_operation(self,directory,error):
        # A lost reply is not proof that the native worker stopped. Stop only
        # this client's instance; a stale client must not signal a newer one.
        cleanup_error=None
        try:
            current=read(self.root/'runtime/goodscanner/server.json',{})
            if same_backend_instance(self.state,current):
                (self.root/'runtime/stop.signal').touch()
        except Exception as exc:
            add_failure_note(error,'无法保存全局中断标记，仍将停止本次后台：'+str(exc))
        try:
            stop_owned_backend(self.root,expected_state=self.state)
        except Exception as exc:
            cleanup_error=str(exc)
            add_failure_note(error,'原请求失败后未能确认其后台退出；保留原请求记录，不重发操作：'+cleanup_error)
        try:
            save(Path(directory)/'interrupted.json',{'error':str(error),'instance':self.state.get('instance'),
                'backend_exit_confirmed':cleanup_error is None,'cleanup_error':cleanup_error,
                'request_replayed':False})
        except Exception as exc:
            add_failure_note(error,'后台中断诊断无法保存：'+str(exc))

    def game_window(self):
        """Recover fullscreen minimization after UAC only before a submission."""
        window=self.request('GET','/workbench').get('window',{})
        if window.get('found') and (window.get('width'),window.get('height'))==(0,0):
            from .vision_session import restore_game
            print(json.dumps({'phase':'preflight','message':'游戏窗口已最小化，正在恢复。如果没有自动展开，请切回原神。'},ensure_ascii=False),flush=True)
            restore_game(self.root)
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                if stop_requested(self.root):raise InputNotSent('已中断，未向游戏发送操作。')
                time.sleep(.2)
                window=self.request('GET','/workbench').get('window',{})
                if not window.get('found') or (window.get('width'),window.get('height'))!=(0,0):
                    break
            else:
                raise InputNotSent('原神窗口仍处于最小化状态。请从任务栏恢复游戏后重试，未向游戏发送操作。')
        return window

    def run(self,path,payload,directory,stage,timeout=1200,progress_context=None):
        window=self.game_window()
        if not window.get('found'):raise RuntimeError('未找到唯一的原神窗口。请先打开游戏；导入 JSON 和计算配装不需要打开游戏。')
        width, height = window.get('width'), window.get('height')
        if not supported_client(width, height):
            raise RuntimeError(f"自动操作需要 16:9 游戏客户区，当前为 {width}×{height}。请调整游戏分辨率后重试。")
        if window.get('supported') is False:
            raise RuntimeError(f"当前控制器不支持 {width}×{height}，请使用同一版本的完整工坊。")
        if stage in ('open','scan','preflight','reshape_open'):
            print(json.dumps({'phase':'preflight','message':f'已确认 {width}×{height} 游戏窗口，接下来自动切到游戏'},ensure_ascii=False),flush=True)
        directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
        intent={'stage':stage,'payload':payload,'state':'submitting','started':time.time()}
        save(directory/'request.json',intent)
        if path=='/enhance' and stage=='open' and progress_context:
            print(json.dumps(progress_notice(path,payload,stage,0,0,progress_context),ensure_ascii=False),flush=True)
        try:
            return self.run_submitted(path,payload,directory,stage,intent,timeout,progress_context)
        except InputNotSent:
            raise  # Positive rejection before queuing: no uncertain input to stop.
        except Exception as exc:
            self.stop_failed_operation(directory,exc)
            raise

    def run_submitted(self,path,payload,directory,stage,intent,timeout,progress_context):
        # POST exactly once. A timeout is not permission to replay an equip action.
        answer=self.request('POST',path,payload)
        identifier=answer.get('jobId')
        try:uuid.UUID(identifier)
        except (ValueError,TypeError,AttributeError):raise RuntimeError('GOODScanner 返回无效任务编号；没有重复提交')
        intent.update(state='submitted',job_id=identifier);save(directory/'request.json',intent)
        deadline=time.monotonic()+timeout;notice=0;last=None;advanced=time.monotonic();completed=None
        while time.monotonic()<deadline:
            if stop_requested(self.root):raise RuntimeError('已请求中断；未确认操作保留，不自动重发')
            blocked=read(Path(self.state['directory'])/'failures'/f'input-{identifier}.json',{})
            if blocked.get('jobId') == identifier and blocked.get('reason') == 'game_geometry_changed':
                raise RuntimeError('游戏窗口位置或分辨率发生变化，已停止输入。请保持窗口稳定，核对当前进度后继续。')
            if blocked.get('jobId')==identifier and blocked.get('reason')=='game_focus_lost':
                raise RuntimeError('原神已失去前台焦点，已停止鼠标键盘输入。请切回游戏：扫描或强化从“背包 → 圣遗物”开始，换装可从“角色 → 圣遗物”开始。未确认的消耗不会重复执行。')
            state=self.request('GET','/status')
            if state.get('jobId')!=identifier:raise RuntimeError('GOODScanner 任务编号发生变化，停止读取旧结果')
            if state.get('state')=='completed':break
            if state.get('state') not in ('running','pending','queued'):raise RuntimeError('GOODScanner 未正常执行任务：'+str(state.get('state')))
            progress=state.get('scanProgress',{}).get('artifacts',{}) if path=='/scan' else state.get('progress',{})
            pair=(progress.get('completed',0),progress.get('total',0))
            if path=='/scan':
                if pair[0]!=completed:completed=pair[0];advanced=time.monotonic()
                elif time.monotonic()-advanced>=90:
                    # Do not pretend a stuck final page is a complete inventory.
                    save(directory/'stalled.json',{'job_id':identifier,'completed':completed,'total':pair[1],
                        'reason':'no_scan_progress_90_seconds'})
                    raise RuntimeError('扫描连续 90 秒没有新增识别结果，已停止等待并请求结束本次后台。请确认停在背包圣遗物页；可重新扫描当前筛选或导入 JSON。请提供本次 stdout.log 与失败目录，不能将这次结果视为完整库存。')
            if pair!=last and time.monotonic()-notice>=2:
                print(json.dumps(progress_notice(path,payload,stage,*pair,context=progress_context),ensure_ascii=False),flush=True)
                last=pair;notice=time.monotonic()
            time.sleep(.25)
        else:
            raise RuntimeError('GOODScanner 任务超时，已停止等待并请求结束本次后台；未确认操作不会自动重发')
        result=self.request('GET','/result?jobId='+identifier)
        save(directory/'result.json',result)
        expected=['artifacts'] if path=='/scan' else ['enhance:0'] if path=='/enhance' else [f'equip:{i}' for i in range(len(payload['equip']))]
        rows=result.get('results',[])
        if len(rows)!=len(expected) or {r.get('id') for r in rows}!=set(expected):raise RuntimeError('GOODScanner 结果缺项或重复，不能视为完成')
        good={'already_correct'} if payload.get('verifyOnly') else {'success','already_correct'}
        failed=[r for r in rows if r.get('status') not in good]
        if failed:raise RuntimeError(explain_failure(failure_details(failed)))
        return identifier,result


def visual_settings(raw):
    """Local tuning only. Do not forward paths, ports or export options to the host."""
    if not isinstance(raw,dict):
        return {}
    settings={}
    for name,value in raw.items():
        if name in ('ocr_pool_v4_override','ocr_pool_v5_override') and type(value) is int and 0<=value<=16:
            settings[name]=value
        elif name in ('char_tab_delay','char_next_delay','char_open_delay','char_close_delay',
                      'inv_scroll_delay','inv_tab_delay','inv_open_delay','artifact_initial_wait',
                      'artifact_panel_timeout','artifact_extra_delay','mgr_transition_delay',
                      'mgr_action_delay','mgr_cell_delay','mgr_scroll_delay') and type(value) is int and 0<=value<=15000:
            settings[name]=value
        elif name=='hdr_mode' and type(value) is bool:
            settings[name]=value
        elif name=='hdr_white_point' and type(value) in (int,float) and 0<value<=10000:
            settings[name]=value
        elif name=='capture_method' and value in ('bit_blt','print_window','wgc'):
            settings[name]=value
        elif name in ('traveler_name','wanderer_name','manekin_name','manekina_name') and isinstance(value,str) and len(value)<=64:
            settings[name]=value
    return settings


def ensure_backend(root=ROOT):
    if os.name!='nt':raise RuntimeError('视觉执行器需要 Windows')
    owner=os.environ.get('WORKBENCH_OWNER')
    if not ctypes.windll.shell32.IsUserAnAdmin():
        from .vision_session import request,active
        if not owner or not os.environ.get('WORKBENCH_UI_PID'):
            raise RuntimeError('请从工坊主界面启动游戏操作，或在管理员终端运行命令行。')
        if stop_requested(root):raise RuntimeError('已中断，未启动游戏操作。')
        marker=Path(root)/'runtime/goodscanner/server.json'
        if active(owner):
            state=read(marker,{})
            if state.get('owner')==owner and state.get('state')=='running':
                client=GoodClient(state,root)
                if client.ready():return client
        request(root)
        state=read(marker,{})
        if state.get('owner')!=owner or state.get('state')!='running':
            raise RuntimeError('未能核对当前视觉执行器，未操作游戏。')
        client=GoodClient(state,root)
        if not client.ready():raise RuntimeError('视觉执行器尚未就绪，请重试。')
        return client
    root=Path(root);runtime=root/'runtime';runtime.mkdir(exist_ok=True)
    directory=runtime/'goodscanner';directory.mkdir(exist_ok=True)
    executable=root/'bin/goodscanner/workbench_goodscanner.exe'
    if not executable.is_file():raise RuntimeError('发行包缺少 GOODScanner 后台程序，请完整解压新版 ZIP')
    digest=hashlib.sha256(executable.read_bytes()).hexdigest()
    state=read(directory/'server.json',{})
    if stop_requested(root):raise RuntimeError('存在中断标记，请从界面开始新任务后重试')
    mapping=root/'data/goodscanner-mappings.json'
    if not mapping.is_file():raise RuntimeError('发行包缺少 GOODScanner 离线游戏映射')
    mapping_bytes=mapping.read_bytes()
    mapping_hash=hashlib.sha256(mapping_bytes).hexdigest()
    if (state.get('state')=='running' and state.get('exe_hash')==digest
            and state.get('mapping_hash')==mapping_hash and state.get('owner')==owner):
        try:client=GoodClient(state,root)
        except (ValueError,KeyError):client=None
        if client is not None and client.ready():
            if stop_requested(root):raise RuntimeError('后台检查期间已请求中断，未开始新操作')
            return client
    # A failed health check does not prove the old process is dead. Preserve its
    # identity until bounded shutdown succeeds, including starting/failed states.
    if state:
        if state.get('pid') and not state.get('exe_path'):
            raise RuntimeError('旧后台记录缺少程序路径，无法安全确认退出；请关闭旧工坊后重试')
        if state.get('state') in ('running','starting','failed') and not state.get('pid'):
            raise RuntimeError('旧后台记录缺少进程编号，无法安全确认退出；请关闭旧工坊后重试')
        stop_owned_backend(root,expected_state=state)
    if stop_requested(root):raise RuntimeError('存在中断标记，请从界面开始新任务后重试')
    instance=uuid.uuid4().hex;work=directory/'instances'/instance;(work/'data').mkdir(parents=True)
    (work/'data/mappings.json').write_bytes(mapping_bytes)
    config={'lang':'zh','scan_characters':False,'scan_weapons':False,'scan_artifacts':True,'scan_achievements':False,
            'dump_images':False,'dump_job_data':False,'save_on_cancel':False,'only_keep_latest_export':False,
            'ocr_pool_v4_override':2,'ocr_pool_v5_override':2}
    config.update(visual_settings(read(directory/'settings.json',{})))
    save(work/'config.json',config)
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    token=secrets.token_urlsafe(32)
    env=dict(os.environ,WORKBENCH_GOOD_TOKEN=token,WORKBENCH_GOOD_INSTANCE=instance,
             WORKBENCH_ENHANCE_DIR=str(directory/'enhancement'),
             WORKBENCH_STOP_FILE=str(runtime/'stop.signal'),ORT_DYLIB_PATH=str(root/'bin/onnxruntime.dll'),RAYON_NUM_THREADS='4')
    shutdown=work/'shutdown.signal'
    with (work/'server.log').open('wb') as log:
        process=subprocess.Popen([str(executable),str(port),str(work/'config.json'),str(shutdown)],cwd=work,env=env,
                                 stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    global _native_child
    _native_child=(process,shutdown,None)
    state={'state':'starting','pid':process.pid,'owner':owner,'instance':instance,'endpoint':f'http://127.0.0.1:{port}',
           'token':token,'directory':str(work),'exe_hash':digest,'mapping_hash':mapping_hash,'exe_path':str(executable),'revision':REVISION}
    try:
        save(directory/'server.json',state);client=GoodClient(state,root)
        deadline=time.monotonic()+40
        while time.monotonic()<deadline:
            if stop_requested(root):raise RuntimeError('后台启动期间已请求中断，未开始游戏操作')
            if client.ready():
                if stop_requested(root):raise RuntimeError('后台启动期间已请求中断，未开始游戏操作')
                state['state']='running';save(directory/'server.json',state)
                print(json.dumps({'phase':'good_ready','backend':'GOODScanner','message':'包内 GOODScanner 已就绪；扫描、穿戴与强化使用统一后台'},ensure_ascii=False),flush=True)
                return client
            if process.poll() is not None:break
            time.sleep(.25)
        raise RuntimeError('GOODScanner 启动失败，请查看 runtime/goodscanner/instances 下的 server.log')
    except Exception as exc:
        # Popen owns this exact process handle, even if saving its state failed.
        # Never leave it running after returning a failed/cancelled launch.
        try:
            shutdown.touch()
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill();process.wait(timeout=2)
            if process.poll() is None:raise RuntimeError('后台退出信号尚未确认')
        except Exception as cleanup:
            try:(runtime/'stop.signal').touch()
            except Exception as marker:add_failure_note(exc,'无法保存中断标记：'+str(marker))
            add_failure_note(exc,'后台启动失败且退出未确认，请关闭此工坊后重试：'+str(cleanup))
            raise exc from cleanup
        state['state']='failed'
        try:save(directory/'server.json',state)
        except Exception as persistence:add_failure_note(exc,'后台已退出，但无法保存失败状态：'+str(persistence))
        raise


def scan_inventory(scope='all'):
    if scope not in ('all','current'):raise ValueError('扫描范围必须为当前筛选或全部库存')
    from .import_inventory import parse_document
    client=ensure_backend();directory=ROOT/'runtime/goodscanner/scans'/('scan-'+uuid.uuid4().hex)
    directory.mkdir(parents=True,exist_ok=True)
    identifier,result=client.run('/scan',{'characters':False,'weapons':False,'artifacts':True,'achievements':False,'artifactMode':'all','preserveFilters':scope=='current'},
                                 directory,'scan',timeout=2400)
    artifacts=client.request('GET','/artifacts?jobId='+identifier)
    if not isinstance(artifacts,list) or not artifacts:raise RuntimeError('GOODScanner 没有返回本次任务的完整圣遗物数据')
    audit=read(Path(client.state['directory'])/'receipts'/f'scan-{identifier}.json',{})
    validate_scan_audit(audit,identifier,len(artifacts),scope)
    save(directory/'coverage.json',audit)
    document={'format':'GOOD','version':3,'source':'GOODScanner','artifacts':artifacts}
    save(directory/'good.json',document)
    rows,summary=parse_document(json.dumps(document))
    save(directory/'validation.json',summary)
    if not summary['can_import']:raise RuntimeError(f"GOODScanner 数据校验未通过：{summary['error_count']} 件；详见本轮 validation.json")
    if summary['unknown_kind']:raise RuntimeError('GOODScanner 导出缺少定制标记，不能将不完整元数据当成新扫描')
    save(directory/'enhancer-artifacts.json',rows)
    save(directory/'scan-count.json',{'requested':len(rows),'source':'goodscanner','game_scan_verified':scope=='all','scope':'five_star','scan_scope':scope,
                                     'inventory_total':audit['expected'],'visited':audit['visited'],'skipped_lower_rarity':audit['skipped_lower_rarity']})
    save(directory/'goodscanner-info.json',{'revision':REVISION,'job_id':identifier,'summary':summary,'scope':'当前筛选已读取库存' if scope=='current' else '全部五星库存'})
    print(json.dumps({'scan_finished':str(directory),'backend':'GOODScanner','five_star':len(rows)},ensure_ascii=False),flush=True)
    return directory


def validate_scan_audit(audit,identifier,count,scope='all'):
    keys=('expected','visited','five_star','accepted','skipped_lower_rarity','unknown_rarity','missed','skipped_positions')
    valid=all(type(audit.get(k)) is int and audit[k]>=0 for k in keys)
    endings=('Exhausted','EmptyCell','UnchangedPage') if scope=='current' else ('Exhausted',)
    scoped=audit.get('scope')=='observed_filter_results' and audit.get('account_complete') is False
    valid=valid and audit.get('jobId')==identifier and audit.get('complete') is True and audit.get('termination') in endings
    if scope == 'current':
        valid = valid and scoped
    elif scope == 'all':
        # Legacy receipts predate these fields. When present, all full-scan
        # claims must agree, even if the five-star subtotal is self-consistent.
        header = audit.get('inventory_header_count', audit.get('expected'))
        valid = (valid and audit.get('scope') in (None, 'full_inventory')
                 and audit.get('account_complete', True) is True
                 and type(header) is int and header == audit['expected'])
    else:
        valid = False
    valid=valid and audit['expected']==audit['visited']==audit['five_star']+audit['skipped_lower_rarity']
    valid=valid and audit['five_star']==audit['accepted']==count and not any(audit[k] for k in ('unknown_rarity','missed','skipped_positions'))
    if not valid:raise RuntimeError('GOODScanner 缺少完整遍历凭据或数量不符；本轮库存不会发布为完整扫描')


@lru_cache(maxsize=1)
def _mapping_index(path):
    # This bundled file is immutable during a worker's lifetime. Identity checks
    # visit the whole inventory, often thousands of times per target.
    mapping = read(path, {})
    sets = {}
    for row in mapping.get('artifactSets', []):
        name = row.get('n', {}).get('zh')
        if name:
            sets.setdefault(name, []).append(row['id'])
    return sets, mapping.get('characters', [])


def set_key_to_good(key):
    from .sets import SET_LABELS
    sets, _ = _mapping_index(ROOT/'data/goodscanner-mappings.json')
    found = sets.get(SET_LABELS.get(key), ())
    if len(found)!=1:raise ValueError('GOODScanner 套装映射不明确：'+key)
    return found[0]


def character_key(aliases):
    _, characters = _mapping_index(ROOT/'data/goodscanner-mappings.json')
    found={r['id'] for r in characters if r.get('n',{}).get('zh') in aliases}
    if len(found)!=1:raise ValueError('GOODScanner 无法唯一定位角色，请补充游戏中的正式角色名')
    return next(iter(found))


def good_artifact(artifact):
    if artifact.rarity!=5 or artifact.level!=20 or len(artifact.stats)!=4 or any(s.pending for s in artifact.stats):
        raise ValueError('当前 GOODScanner 穿戴适配仅接受已核验完整属性的 +20 五星物品')
    return {'setKey':set_key_to_good(artifact.set_key),'slotKey':artifact.slot,'mainStatKey':artifact.main,'level':20,'rarity':5,
            'substats':[{'key':s.key,'value':float(s.value)} for s in artifact.stats],'location':'','lock':artifact.locked,
            'elixirCrafted':artifact.special=='defined'}


def wire_identity(row):
    return (row.get('setKey'),row.get('slotKey'),row.get('mainStatKey'),row.get('level'),row.get('rarity'),
            tuple(sorted((s['key'],round(float(s['value']),6)) for s in row.get('substats',[]))),
            tuple(sorted((s['key'],round(float(s['value']),6)) for s in row.get('unactivatedSubstats',[]))))


def validate_receipts(receipts,payload,job_id,owner):
    receipts=[r for r in receipts if r and r.get('jobId')==job_id and r.get('sameFrame') is True and r.get('ownerKey')==owner]
    from collections import Counter
    expected=Counter(wire_identity(r['artifact']) for r in payload['equip'])
    actual=Counter(wire_identity(r.get('expected',{})) for r in receipts)
    if actual!=expected or any(not r.get('matchDetails') or not r.get('ownerRaw') for r in receipts):
        raise RuntimeError('GOODScanner 未返回每一件的同帧属性与归属复核凭据')
    return receipts


def apply_loadouts(library_path,ids,scan,updates=None,policy='strict',*,full_audit=False):
    from .loadouts import load_library,plan_file,fingerprint
    from .report import load_scan
    from .batch import apply_updates
    plan=plan_file(library_path,ids,scan,updates,policy)
    if plan['status']=='blocked':raise RuntimeError('配装包含缺失、重复或冲突的物品，未启动换装')
    library=load_library(library_path);pool,_,_=load_scan(scan)
    if updates:pool=apply_updates(pool,read(updates,{}))
    lookup={a.id:a for a in pool}
    prior=read(ROOT/'runtime/active-equip.json',{})
    if prior.get('directory') and (Path(prior['directory'])/'equip-pending.json').exists():
        raise RuntimeError('上次换装尚未确认。先核对原任务状态；不会自动重复提交装备请求')
    directory=ROOT/'runtime'/datetime.now().strftime('equip-good-%Y%m%d-%H%M%S-%f');directory.mkdir(parents=True)
    save(directory/'plan.json',plan)
    result={'status':'running','backend':'GOODScanner','directory':str(directory),'inventory_source':str(scan),'loadouts':[]}
    queue=[]
    import re
    for row in plan['loadouts']:
        if row['status']!='ready':continue
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',row['id']):raise ValueError('配装 ID 无效')
        entry=library['loadouts'][row['id']][-1]
        owner=character_key(entry.get('character_aliases',[entry['character']]))
        targets=[lookup[r['artifact_id']] for r in row['items']]
        if len(targets)!=5 or len({a.slot for a in targets})!=5:raise ValueError('需要完整五件配装')
        queue.append({'id':row['id'],'character':entry['character'],'entry':entry,
            'payload':{'equip':[{'artifact':good_artifact(a),'location':owner} for a in targets],
                       'allowBorrow':entry.get('equipment_policy')=='borrow'}})
    save(directory/'equipment-queue.json',queue)
    save(directory/'result.json',result);save(ROOT/'runtime/active-equip.json',result)
    from .equipment_recovery import execute_queue
    try:return execute_queue(directory,result,queue,ensure_backend(),full_audit=full_audit)
    except Exception as exc:
        result.update(status='needs-attention',error=str(exc))
        save(directory/'result.json',result);save(ROOT/'runtime/active-equip.json',result)
        raise
