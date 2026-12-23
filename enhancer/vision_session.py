"""One opt-in Windows vision host per Workbench UI.

The UI and planners remain standard-user processes. Only the signed-in
user's explicit game action asks Windows to launch this same application
with runas. The helper accepts fixed operations, never a command line,
executable, file name, destination URL, or arbitrary mouse position.
"""
import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .job_control import stop_requested

PREFIX = 'ArtifactWorkbench.Vision.'
WAIT = 0x00100000
QUERY = 0x1000
PROTOCOL = 1
TIMEOUT = 48
READY = 'engine'
RESTORE = 'restore-window'
LOCK = 'select-row'


def _identifier(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{32}',value):
        raise ValueError('无效的工坊会话。')
    return value


def _pipe(identity):
    return r'\\.\pipe\local-' + PREFIX + _identifier(identity)


def _event(identity):
    return 'Local\\' + PREFIX + _identifier(identity)


def elevated():
    return os.name=='nt' and bool(ctypes.windll.shell32.IsUserAnAdmin())


def active(identity):
    if os.name!='nt' or not identity:
        return False
    import win32event
    try:
        event=win32event.OpenEvent(WAIT,False,_event(identity))
    except (OSError,win32event.error):
        return False
    try:
        return win32event.WaitForSingleObject(event,0)==win32event.WAIT_OBJECT_0
    finally:
        event.Close()


def _same_program(pid):
    """Identify a Workbench peer with limited process information only."""
    import win32api
    if type(pid) is not int or pid<1:
        raise ValueError('工坊进程标识无效。')
    handle=win32api.OpenProcess(QUERY|WAIT,False,pid)
    try:
        query=ctypes.WinDLL('kernel32',use_last_error=True).QueryFullProcessImageNameW
        query.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
        buf=ctypes.create_unicode_buffer(32768)
        n=W.DWORD(len(buf))
        if not query(int(handle),0,buf,ctypes.byref(n)) or not Path(buf.value).samefile(sys.executable):
            raise ValueError('视觉会话来源与当前工坊不匹配。')
        return handle
    except BaseException:
        handle.Close()
        raise


def _group(identity,access):
    import win32job
    return win32job.OpenJobObject(access,False,'Local\\ArtifactWorkbench.Workers.'+_identifier(identity))


def _validate_worker(pid, identity):
    import win32job
    proc=_same_program(pid)
    try:
        group=_group(identity,win32job.JOB_OBJECT_QUERY)
        try:
            if not win32job.IsProcessInJob(proc,group):
                raise ValueError('请求不属于本次工坊任务。')
        finally:
            group.Close()
    finally:
        proc.Close()


def _authorize(pid, identity):
    from win32com.shell import shell,shellcon
    import pywintypes
    import win32con
    if not getattr(sys,'frozen',False):
        raise RuntimeError('源码调试的游戏操作需要管理员终端。发行包可按需授权。')
    try:
        result=shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS|0x100,
            lpVerb='runas',lpFile=sys.executable,
            lpParameters=subprocess.list2cmdline(['--vision-host',str(pid),_identifier(identity)]),
            lpDirectory=str(Path(sys.executable).parent),nShow=win32con.SW_HIDE)
        return result['hProcess']
    except (OSError,pywintypes.error) as exc:
        if getattr(exc,'winerror',None)==1223:
            raise RuntimeError('已取消管理员授权，未操作游戏。仍可导入文件和计算配装。') from exc
        raise RuntimeError('Windows 未能启动视觉执行器，请检查程序目录和系统权限。') from exc


def _read(pipe, deadline, check):
    import win32pipe,win32file
    while time.monotonic()<deadline:
        check()
        if win32pipe.PeekNamedPipe(pipe,0)[1]:
            return json.loads(win32file.ReadFile(pipe,2048)[1].decode('utf8'))
        time.sleep(.025)
    raise TimeoutError('视觉执行器未及时响应。已停止，不重发游戏操作。')


def _send(pipe, data):
    import win32file
    encoded=json.dumps(data,ensure_ascii=False).encode('utf8')
    if len(encoded)>1800:
        raise ValueError('视觉请求超出限制。')
    win32file.WriteFile(pipe,encoded)


def request(root, action=READY, *, row=None, size=None):
    """Single writer under GameLease. Each request has its own local-only pipe."""
    import win32pipe,win32event
    identity=os.environ.get('WORKBENCH_OWNER')
    pid=int(os.environ.get('WORKBENCH_UI_PID','0'))
    if not identity or not pid:
        raise RuntimeError('请从圣遗物工坊主界面启动游戏操作。')
    launch=None
    def check():
        if stop_requested(root):
            raise InterruptedError('已中断，未重发游戏操作。')
        if launch and win32event.WaitForSingleObject(launch,0)==0:
            raise RuntimeError('视觉执行器未能保持运行，请检查本地运行日志。')
    check()
    if action not in (READY,LOCK,RESTORE):
        raise ValueError('未知视觉操作。')
    # FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_REJECT_REMOTE_CLIENTS. Never
    # deserialize a Python object from another process.
    pipe=win32pipe.CreateNamedPipe(_pipe(identity),win32pipe.PIPE_ACCESS_DUPLEX|0x80000,
           win32pipe.PIPE_TYPE_MESSAGE|win32pipe.PIPE_READMODE_MESSAGE|win32pipe.PIPE_NOWAIT|8,
           1,4096,4096,0,None)
    try:
        if not active(identity):
            if action!=READY:
                raise RuntimeError('视觉会话已退出，请重新核对目标后再选择属性。')
            print(json.dumps(dict(phase='authorization',message='首次操作游戏，请确认 Windows 管理员授权。本次工坊会话内复用。')),flush=True)
            launch=_authorize(pid,identity)
        check()
        deadline=time.monotonic()+(TIMEOUT if action==READY else 3)
        while time.monotonic()<deadline:
            check()
            try:
                win32pipe.ConnectNamedPipe(pipe,None)
                break
            except win32pipe.error as exc:
                if exc.winerror==535:break  # ERROR_PIPE_CONNECTED
                if exc.winerror!=536:raise
                time.sleep(.025)
        else:
            raise TimeoutError('未能连接视觉执行器，请退出工坊后重试。')
        peer=win32pipe.GetNamedPipeClientProcessId(pipe)
        handle=_same_program(peer)
        try:
            check()
            _send(pipe,dict(version=PROTOCOL,op=action,row=row,size=size,deadline=deadline))
            reply=_read(pipe,deadline,check)
        finally:
            handle.Close()
        if reply.get('ok') is not True:
            raise RuntimeError(reply.get('message') or '视觉执行器未完成请求。')
    finally:
        pipe.Close()
        if launch:launch.Close()


def _restore_minimized_game(root):
    """Ask Windows to restore only the game's one minimized client. No input."""
    import win32gui,win32con
    games=[]
    def inspect(hwnd,_):
        if (win32gui.GetWindowText(hwnd) in ('原神','Genshin Impact') and
                win32gui.GetClassName(hwnd) in ('UnityWndClass','Qt5152QWindowIcon')):
            games.append(hwnd)
    win32gui.EnumWindows(inspect,None)
    if len(games)!=1:
        raise RuntimeError('未找到唯一的原神窗口，未尝试恢复。')
    hwnd=games[0]
    if stop_requested(root) or not win32gui.IsIconic(hwnd):
        return
    # Async prevents a suspended fullscreen client from blocking STOP/exit.
    restore=ctypes.WinDLL('user32',use_last_error=True).ShowWindowAsync
    restore.argtypes=[W.HWND,ctypes.c_int]
    restore.restype=W.BOOL
    restore(hwnd,win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except win32gui.error:
        pass  # Windows can require a manual switch. The worker checks size again.


def restore_game(root):
    if os.name!='nt' or stop_requested(root):
        return
    if elevated():
        _restore_minimized_game(root)
    elif active(os.environ.get('WORKBENCH_OWNER')):
        request(root,RESTORE)


def dispatch(root, message):
    if (not isinstance(message,dict) or message.get('version')!=PROTOCOL or
            set(message)!={'version','op','row','size','deadline'}):
        raise ValueError('视觉请求格式无效。')
    if stop_requested(root) or not time.monotonic()<message['deadline']<=time.monotonic()+TIMEOUT+1:
        raise ValueError('视觉请求已停止或过期。')
    if message['op']==READY and message['row'] is None and message['size'] is None:
        from .good_backend import ensure_backend
        ensure_backend(root)
        return
    if message['op']==RESTORE and message['row'] is None and message['size'] is None:
        _restore_minimized_game(root)
        return
    if message['op']==LOCK and type(message['row']) is int and 0<=message['row']<4:
        from .game_geometry import supported_client
        size=message['size']
        if isinstance(size,list) and len(size)==2 and supported_client(*size):
            from .reshape_guide import click_row
            click_row(message['row'],tuple(size))
            return
    raise ValueError('视觉请求不在允许的操作范围内。')


def run_host(root,pid,identity):
    """The Windows job's only long-lived handle stays in the unelevated UI."""
    import win32api,win32job,win32event,win32file,win32pipe,win32con
    if not getattr(sys,'frozen',False) or not elevated():
        raise RuntimeError('视觉执行器未取得 Windows 授权。')
    marker=json.loads((Path(root)/'runtime/ui/server.json').read_bytes())
    if (marker.get('pid'),marker.get('worker_group'))!=(pid,identity):
        raise ValueError('工坊会话已更换。')
    parent=_same_program(pid)
    event=None
    try:
        if win32event.WaitForSingleObject(parent,0)==0:return
        group=_group(identity,win32job.JOB_OBJECT_ASSIGN_PROCESS|win32job.JOB_OBJECT_QUERY)
        try:
            if not win32job.IsProcessInJob(win32api.GetCurrentProcess(),group):
                win32job.AssignProcessToJobObject(group,win32api.GetCurrentProcess())
        finally:
            group.Close()
        os.environ['WORKBENCH_OWNER']=identity
        os.environ.pop('ENHANCER_JOB_STOP_FILE',None)
        event=win32event.CreateEvent(None,True,False,_event(identity))
        if win32api.GetLastError()==183:return
        win32event.SetEvent(event)
        from .good_backend import service_native_stop
        while win32event.WaitForSingleObject(parent,75)==win32event.WAIT_TIMEOUT:
            service_native_stop()
            try:
                # SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION. The pipe
                # server cannot impersonate the elevated client.
                pipe=win32file.CreateFile(_pipe(identity),win32con.GENERIC_READ|win32con.GENERIC_WRITE,
                    0,None,win32con.OPEN_EXISTING,0x110000,None)
            except win32file.error as exc:
                if exc.winerror in (2,231):continue
                raise
            try:
                try:
                    _validate_worker(win32pipe.GetNamedPipeServerProcessId(pipe),identity)
                    msg=_read(pipe,time.monotonic()+3,lambda:None)
                    dispatch(root,msg)
                    _send(pipe,dict(ok=True))
                except Exception as exc:
                    try:_send(pipe,dict(ok=False,message=str(exc)[:360]))
                    except (OSError,win32file.error):pass
            finally:
                pipe.Close()
    finally:
        if event:event.Close()
        parent.Close()
