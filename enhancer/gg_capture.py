"""One-shot GOOD import through the pinned GGScanner application's loopback API."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import UUID, uuid4

RELEASE = "v2026.11.27"
BINARIES = {
    "GGScanner.exe": "062d15ed78a8465345fd79b43a77acec87413b4bb10a06912092cc8be383af56",
    "onnxruntime.dll": "579b636403983254346a5c1d80bd28f1519cd1e284cd204f8d4ff41f8d711559",
}
DATA_FILE = "data/genshin_scanner_data.json"
DATA_SHA = "4e2fce77cd467475638a0307cab45ffc250a6c0d1484b73bc3ff9264661236ea"
STAGED = "received-good.pending"
LIMIT = 10*1024*1024
KIND = "gg-import"


def stage_bundle(source, destination, *, initialize_cache=False, public_data=None):
    """Copy only public, pinned dependencies. Never copy a scanner's user data."""
    source, destination = Path(source), Path(destination)
    (destination/"data").mkdir(parents=True, exist_ok=True)
    for name, digest in BINARIES.items():
        if not (source/name).is_file():
            raise ValueError(f"精确导入组件缺少 {name}，请解压含 GGScanner 的完整工坊包。")
        shutil.copyfile(source/name, destination/name)
        if hashlib.sha256((destination/name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"精确导入组件 {name} 与已验证版本不匹配。")
    try:
        if public_data is None:
            cache = json.loads((source/DATA_FILE).read_text(encoding="utf-8-sig"))
            data = cache["data"]
            fetched_at = int(cache["fetchedAt"])
        else:
            # Packaging: use the reviewed public snapshot, never a local account cache.
            data = json.loads(Path(public_data).read_bytes())
            fetched_at = int(time.time())
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise ValueError("GGScanner 公共映射缺失或损坏，请重新解压完整工坊包。") from exc
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()
    if hashlib.sha256(canonical).hexdigest() != DATA_SHA:
        raise ValueError("GGScanner 游戏映射与已验证版本不匹配。")
    # In each isolated runtime this cache has just been populated from the bundle.
    stamp = int(time.time()) if initialize_cache else fetched_at
    (destination/DATA_FILE).write_text(json.dumps({"fetchedAt":stamp,"data":data},ensure_ascii=False),encoding="utf-8")


def read_good(body, started_ms):
    """Preserve the exact JSON value inside the transport wrapper."""
    decoder = json.JSONDecoder()
    raw = body.decode("utf-8").strip()
    if not raw.startswith("{"):
        raise ValueError("GGScanner 响应格式无效。")
    index = 1
    fields = {}
    original = None
    while True:
        while index < len(raw) and raw[index].isspace(): index += 1
        key, index = decoder.raw_decode(raw,index)
        if not isinstance(key,str) or key in fields:
            raise ValueError("GGScanner 响应字段无效。")
        sep = re.match(r"\s*:\s*",raw[index:index+128])
        if not sep: raise ValueError("GGScanner 响应格式无效。")
        index += sep.end()
        start = index
        value, index = decoder.raw_decode(raw,index)
        if key == "data":
            original = raw[start:index]
            if not isinstance(value,dict) or value.get("format")!="GOOD" or value.get("version")!=3 or not isinstance(value.get("artifacts"),list) or not value["artifacts"]:
                raise ValueError("GGScanner 尚未提供非空 GOOD v3 圣遗物库存。")
        fields[key] = value if key!="data" else True
        while index < len(raw) and raw[index].isspace(): index += 1
        if index==len(raw)-1 and raw[index]=="}": break
        if index >= len(raw) or raw[index] != ",": raise ValueError("GGScanner 响应格式无效。")
        index += 1
    try: UUID(fields.get("sessionId",""))
    except (AttributeError,TypeError,ValueError) as exc: raise ValueError("本次 GG 登录会话未经核验。") from exc
    if (original is None or type(fields.get("revision")) is not int or fields["revision"]<1
            or type(fields.get("updatedAt")) is not int or fields["updatedAt"]<started_ms-1000):
        raise ValueError("GGScanner 返回的库存不属于本次采集。")
    return original


def request_inventory(port):
    # Fixed loopback address, no proxy, no redirects and no game-operation routes.
    conn=HTTPConnection("127.0.0.1",port,timeout=3)
    try:
        conn.request("GET","/continuous")
        response=conn.getresponse()
        body=response.read(LIMIT+4097)
        if len(body)>LIMIT+4096:raise ValueError("GG 库存超出单次导入大小限制。")
        if response.status==200:return body
        error=json.loads(body).get("error")
        if response.status==503 and error=="continuous_capture_no_data":return None
        if error=="continuous_capture_disabled":raise ValueError("GGScanner 的库存监听未开启。")
        raise ValueError("GGScanner 未能采集库存，请检查管理员权限和游戏版本。")
    finally:
        conn.close()


def diagnostics(directory):
    """Only parse readiness and aggregate counters, never log packet or identity data."""
    logs=list((directory/"log").glob("*.log"))
    if not logs:return False,False,0,0
    try:
        with max(logs,key=lambda p:p.stat().st_mtime).open("rb") as stream:
            stream.seek(0,2); stream.seek(max(0,stream.tell()-32768))
            tail=stream.read().decode("utf-8","replace")
    except OSError:return False,False,0,0
    lines=[line for line in tail.splitlines() if "listenerReady=" in line]
    line=lines[-1] if lines else ""
    ready="listenerReady=true" in line or "监听已启动" in tail or "listener started" in tail.lower()
    verified="uidVerified=true" in line
    def count(key):
        m=re.search(r"\b"+key+r"=(\d+)\b",line)
        return int(m[1]) if m else 0
    return ready,verified,count("decryptedCommands"),count("rejectedCommands")


@contextmanager
def owned_scanner(directory):
    import psutil
    import win32api,win32con,win32event,win32gui,win32job,win32process
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    cfg={"schema_version":1,"server_port":port,"continuous_capture":True,"capture_dump_packets":False,
         "capture_include_artifacts":True,"capture_include_characters":False,"capture_include_weapons":False,
         "capture_include_achievements":False,"capture_only_keep_latest_export":True}
    (directory/"data/good_config.json").write_text(json.dumps(cfg),encoding="utf-8")
    job=win32job.CreateJobObject(None,"Local\\ArtifactWorkbench.GGCapture."+uuid4().hex)
    process=thread=None
    try:
        info=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,info)
        startup=win32process.STARTUPINFO()
        startup.dwFlags=win32con.STARTF_USESHOWWINDOW;startup.wShowWindow=win32con.SW_HIDE
        exe=str(directory/"GGScanner.exe")
        process,thread,pid,_=win32process.CreateProcess(exe,subprocess.list2cmdline([exe,"--agent-mode"]),
            None,None,False,win32con.CREATE_SUSPENDED|subprocess.CREATE_NO_WINDOW,None,str(directory),startup)
        win32job.AssignProcessToJobObject(job,process)
        win32process.ResumeThread(thread)
        owner=psutil.Process(pid)
        def owns_listener():
            if win32event.WaitForSingleObject(process,0)==win32event.WAIT_OBJECT_0:
                raise ValueError("GGScanner 已退出，未收到本次库存。")
            return any(c.status==psutil.CONN_LISTEN and c.laddr.ip=="127.0.0.1" and c.laddr.port==port
                       for c in owner.net_connections(kind="tcp4"))
        yield port,owns_listener
    finally:
        try:
            if process and win32event.WaitForSingleObject(process,0)==win32event.WAIT_TIMEOUT:
                def close_window(hwnd,_):
                    if win32process.GetWindowThreadProcessId(hwnd)[1]==pid:
                        win32gui.PostMessage(hwnd,win32con.WM_CLOSE,0,0)
                    return True
                try:win32gui.EnumWindows(close_window,None)
                finally:
                    if win32event.WaitForSingleObject(process,1500)==win32event.WAIT_TIMEOUT:
                        win32api.TerminateProcess(process,1)
                    win32event.WaitForSingleObject(process,2000)
        finally:
            if thread:thread.Close()
            if process:process.Close()
            job.Close()


def wait_good(directory,port,owns_listener,emit,cancel,*,started_ms,clock=time.monotonic,sleep=time.sleep):
    start=clock();listening=None;last=None;bad_since=None;first_rejected=0
    def phase(code,message):
        nonlocal last
        if code!=last:
            emit({"phase":code,"message":message});last=code
    while True:
        if cancel():raise InterruptedError("已取消 GG 精确导入。")
        now=clock()
        if now-start>=420:raise ValueError("等待新库存超时。请点击重试，等监听就绪后再启动原神。")
        if listening is None and now-start>=60:raise ValueError("GGScanner 监听未能就绪，请检查组件与管理员权限。")
        if owns_listener():
            try:body=request_inventory(port)
            except (OSError,HTTPException):body=None
            else:
                if body is not None:
                    if cancel():raise InterruptedError("已取消 GG 精确导入。")
                    phase("gg_validate","已收到本次登录的库存，正在核对逐次强化档位。")
                    return read_good(body,started_ms)
                ready,verified,decoded,rejected=diagnostics(directory)
                if ready and listening is None:listening=now
                if verified:
                    phase("gg_identified","已识别本次登录，正在等待圣遗物库存。")
                    if not decoded and rejected:
                        if bad_since is None:bad_since,first_rejected=now,rejected
                        elif now-bad_since>=30 and rejected>first_rejected:
                            raise ValueError("已识别账号，但 GGScanner 持续无法解析库存。请在下一次监听就绪后完整重启原神。")
                    else:bad_since=None
                elif ready:
                    bad_since=None
                    phase("gg_listening","监听已就绪。现在启动原神并进门；游戏已打开时，请完整退出客户端再从启动器进入。")
        sleep(.5)


def collect(root, job_dir, emit):
    import ctypes
    from .game_lease import GameLease
    if os.name!="nt" or not ctypes.windll.shell32.IsUserAnAdmin():
        raise ValueError("GG 精确导入需要 Windows 管理员权限，请以管理员身份打开圣遗物工坊。")
    root,job_dir=Path(root),Path(job_dir)
    cancel=lambda:(job_dir/"stop.signal").exists()
    emit({"phase":"gg_starting","message":"正在启动 GGScanner，请等工坊提示监听就绪后再进门。"})
    with GameLease(), TemporaryDirectory(dir=job_dir,prefix="gg-session-",ignore_cleanup_errors=True) as tmp:
        directory=Path(tmp)
        stage_bundle(root/"bin/ggcapture",directory,initialize_cache=True)
        if getattr(sys,"frozen",False):
            # The child loads native dependencies relative to its own executable.
            for name in ("VCRUNTIME140.dll","VCRUNTIME140_1.dll","MSVCP140.dll","MSVCP140_1.dll"):
                shutil.copyfile(root/"bin/goodscanner"/name,directory/name)
        if cancel():raise InterruptedError("已取消 GG 精确导入。")
        started_ms=int(time.time()*1000)
        with owned_scanner(directory) as (port,owns):
            raw=wait_good(directory,port,owns,emit,cancel,started_ms=started_ms)
            observed_at=time.time()
        if cancel():raise InterruptedError("已取消 GG 精确导入。")
        (job_dir/STAGED).write_bytes(raw.encode("utf-8"))
    return {"kind":KIND,"status":"received","observed_at":observed_at}


def prepare_import(directory):
    from .import_inventory import parse_document
    raw=(directory/STAGED).read_bytes().decode("utf-8")
    rows,summary=parse_document(raw)
    if not summary["can_import"]:
        reason=summary["errors"][0]["reason"] if summary["errors"] else "库存中没有可用五星"
        raise ValueError("GG 库存未通过校验："+reason)
    if not any(r.get("roll_history_metadata") for r in rows):
        raise ValueError("这份库存缺少逐次强化记录，可通过普通 JSON 导入使用。")
    return raw,rows,summary


def publish(runtime,prepared,observed_at):
    from .import_inventory import commit_import
    raw,rows,summary=prepared
    path,duplicate=commit_import(runtime,rows,summary,"GG 精确导入",original_good=raw,
                                 gg_capture={"release":RELEASE,"observed_at":observed_at})
    return {"kind":KIND,"status":"completed","snapshot_id":hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16],
            "five_star":len(rows),"full_roll_history":summary["full_roll_history"],"mature":summary["mature"],
            "skipped_lower_rarity":summary["skipped_non_five"],"duplicate":duplicate}


def clean_job_files(directory):
    """Remove only this finished worker's staged export and isolated scanner copies."""
    for attempt in range(3):
        try:
            (directory/STAGED).unlink(missing_ok=True)
            for p in directory.glob("gg-session-*"):
                if p.is_dir() and not p.is_symlink() and p.resolve().parent==directory.resolve():
                    shutil.rmtree(p)
            return
        except OSError:
            if attempt<2:time.sleep(.2)
    # Let restart recovery retry without blocking other jobs on a locked file.
    (directory/"gg-cleanup-needed").touch()
