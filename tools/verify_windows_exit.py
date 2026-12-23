"""Verify the lifetime of workers in clean, disposable copies of the Windows ZIP.

The default mode never sends game input. --live explicitly requests a
current-filter scan for each copy and needs the normal Windows desktop and a UAC confirmation.
Run outside the installation being tested. No process-name based cleanup.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import zipfile
from urllib.request import Request, build_opener, ProxyHandler

import ctypes
from ctypes import wintypes as W
import win32api
import win32con
import win32event
import win32gui
import win32process


def read(file):
    return json.loads(file.read_bytes())


def eventually(query, seconds, message):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        if query():
            return
        time.sleep(.05)
    raise RuntimeError(message)


def closed(port):
    with socket.socket() as s:
        s.settimeout(.4)
        return s.connect_ex(('127.0.0.1', port)) != 0


def handle(pid, path, stack):
    h = win32api.OpenProcess(win32con.SYNCHRONIZE|0x1000, False, pid)
    stack.callback(h.Close)
    query=ctypes.WinDLL('kernel32').QueryFullProcessImageNameW
    query.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
    buffer=ctypes.create_unicode_buffer(32768)
    size=W.DWORD(len(buffer))
    assert query(int(h),0,buffer,ctypes.byref(size)) and Path(buffer.value).samefile(path)
    return h


def alive(h):
    return win32event.WaitForSingleObject(h, 0) == win32event.WAIT_TIMEOUT


def disposable_delete(parent, path):
    # Never delete an installation supplied by a user, even via a junction.
    full = path.resolve(strict=True)
    if (full != path or full.parent != parent or not re.fullmatch(r'wb-exit-[a-z0-9_]{8}',full.name)
            or not (full/'ArtifactWorkbench/ArtifactWorkbench.exe').is_file()):
        raise ValueError('Refusing to remove unverified test directory')
    for base, dirs, files in os.walk(full, followlinks=False):
        for name in dirs+files:
            item=Path(base)/name
            if item.lstat().st_file_attributes & 0x400:
                raise ValueError('Reparse point in test directory')
    shutil.rmtree(full)
    assert not full.exists()


def start_replay(app, identity, env, api, boot, resources, recorded=None):
    """Test OS ownership without impersonating a game or changing the ZIP.

    First verify a real packaged worker is created in the UI's job. Then
    run a short-lived fixture launcher in that same job, leaving the real
    native scanner processing read-only frames after its launcher exits.
    The test releases its job handle BEFORE the UI is stopped.
    """
    from PIL import Image
    import win32job
    import sys
    assert re.fullmatch('[0-9a-f]{32}',identity)
    access=win32job.JOB_OBJECT_ASSIGN_PROCESS | win32job.JOB_OBJECT_QUERY
    job=win32job.OpenJobObject(access,False,'Local\\ArtifactWorkbench.Workers.'+identity)
    try:
        profile=boot['catalog']['profiles'][0]['data']
        config=dict(name='Exit check',mode='single',equipment='borrow',allocation='priority',
                    demands=[dict(id='case1',profile=profile)])
        cid=api('config',dict(config=config))['id']
        inventory=[dict(setKey=profile['set_key'], slotKey=slot, mainStatKey=main, level=20,
                        rarity=5,location='',lock=True,elixirCrafted=False,totalRolls=9,
                        substats=[dict(key=k,value=v) for k,v in [('critRate_',18.7),
                                   ('enerRech_',5.2),('eleMas',19),('def',19)]])
                   for slot,main in zip(['flower','plume','sands','goblet','circlet'],
                                        ['hp','atk','atk_','atk_','critDMG_'])]
        preview=api('inventory/import',dict(action='preview',filename='fixture.json',
                    content=json.dumps(dict(format='GOOD',version=3,artifacts=inventory))))
        assert preview['can_import']
        sid=api('inventory/import',dict(action='commit',preview=preview['preview']))['snapshot_id']
        task=api('jobs',dict(kind='preview',config_id=cid,snapshot_id=sid))
        worker=api('state')['job']
        assert worker['id']==task['id']
        ph=win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION,False,worker['worker_pid'])
        try:assert win32job.IsProcessInJob(ph,job)
        finally:ph.Close()
        eventually(lambda:not api('state')['busy'],30,'calculation pending')
        assert api('state')['job']['status']=='completed'
        probe=app/'runtime'/'exit-proof'
        probe.mkdir()
        frame=probe/'sample.png'
        if recorded:
            frame=recorded.resolve(strict=True)
            region=[1325,124,400,50]
        else:
            Image.new('RGB',(320,48),'black').save(frame)
            region=[0,0,320,48]
        row=json.dumps(dict(frame=str(frame),regions=[dict(name='sample',rect=region)]))
        (probe/'test.jsonl').write_text((row+'\n')*8000,encoding='utf-8')
        native=app/'bin/goodscanner/workbench_goodscanner.exe'
        helper=probe/'start.py'
        helper.write_text("""import subprocess,sys
with open('results.jsonl','wb') as output,open('scanner.log','wb') as log:
    p=subprocess.Popen([sys.argv[1],'--replay-corpus','test.jsonl','ppocrv4'],
                       stdin=subprocess.DEVNULL,stdout=output,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    print(p.pid)
""",encoding='utf-8')
        # Use the exact launcher implementation shipped in the tested ZIP.
        from importlib.util import spec_from_file_location,module_from_spec
        spec=spec_from_file_location('wb_group',app/'source/enhancer/worker_group.py')
        group=module_from_spec(spec)
        spec.loader.exec_module(group)
        launcher=group.WorkerGroup.__new__(group.WorkerGroup)
        launcher.job=job
        launcher.identity=identity
        child=launcher.spawn([sys._base_executable,'-I','-S',str(helper),str(native)],cwd=probe,
                             env=dict(env,ORT_DYLIB_PATH=str(app/'bin/onnxruntime.dll')))
        assert child.wait(10)==0,child.stdout.read()[:150]
        with child.stdout:pid=int(child.stdout.readline())
        h=handle(pid,native,resources)
        assert win32job.IsProcessInJob(h,child.task), 'native process outside its worker job'
        query=win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION,False,pid)
        try:assert win32job.IsProcessInJob(query,job)
        finally:query.Close()
        eventually(lambda:(probe/'results.jsonl').stat().st_size>0,30,'no OCR result')
        with (probe/'results.jsonl').open(encoding='utf-8') as f:
            sample=json.loads(f.readline())['result']['fields']['sample']
        if recorded:assert sample.strip()
        assert alive(h)
        assert win32job.QueryInformationJobObject(job,win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']>=1
        return h
    finally:
        job.Close()


def run(archive, output, action, live, recorded=None):
    testdir=Path(tempfile.mkdtemp(prefix='wb-exit-',dir=output))
    print('Testing',action,testdir.name,flush=True)
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            if not (testdir/name).resolve().is_relative_to(testdir):
                raise ValueError('Invalid ZIP path')
        z.extractall(testdir)
    app=testdir/'ArtifactWorkbench'
    exe=app/'ArtifactWorkbench.exe'
    rt=app/'runtime'
    assert not rt.exists()
    manifest=read(app/'build-manifest.json')
    for f,d in manifest['files'].items():
        assert hashlib.sha256((app/f).read_bytes()).hexdigest()==d, f
    keep={'SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA',
          'PROGRAMFILES','PROGRAMFILES(X86)','PROGRAMDATA','COMSPEC','PATHEXT'}
    env={k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(PATH=r'C:\Windows\System32;C:\Windows',PYTHONNOUSERSITE='1')
    if not live:
        env.update(WORKBENCH_OFFLINE_TEST='1')
    for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP'):
        path=testdir/key
        path.mkdir()
        env[key]=str(path)
    transport=build_opener(ProxyHandler({}))
    token=''
    def api(route, payload=None):
        content=json.dumps(payload).encode() if payload is not None else None
        q=Request(url+'/api/'+route,data=content,headers={'Content-Type':'application/json','X-Local-Token':token})
        with transport.open(q,timeout=10) as res:
            return json.load(res)

    def task(payload,timeout=40):
        job=api('jobs',payload)['id']
        eventually(lambda: not api('state')['busy'],timeout,'job did not stop')
        result=api('state')['job']
        if result['id']!=job or result['status']!='completed':
            raise RuntimeError(str((result.get('result') or {}).get('error','job failed'))[:320])
        return result['result']

    with ExitStack() as resources:
        log=resources.enter_context((output/(testdir.name+'.log')).open('wb'))
        p=subprocess.Popen([str(exe),'--no-browser'],cwd=app,env=env,
                           stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            marker=rt/'ui/server.json'
            eventually(lambda: marker.exists() or p.poll() is not None,30,'workbench did not start')
            assert p.poll() is None, 'workbench exited during startup'
            ui=read(marker)
            url=ui['url']
            assert ui['pid']==p.pid and re.fullmatch('http://127[.]0[.]0[.]1:87[0-9]{2}',url)
            health=api('health')
            assert health['frozen'] and health['worker_group'] and health['version']==manifest['release']
            if live:assert not health['administrator']
            boot=api('bootstrap')
            assert not boot['catalog']['snapshots']
            token=boot['token']
            assert api('state')['hotkey']['registered']
            result=dict(action=action,version=manifest['release'],tray=health['tray'],live=live)
            if live:
                print('Scanning current filter only',flush=True)
                scan=task(dict(kind='scan',scope='current'),300)
                coverage=read(Path(scan['scan_directory'])/'coverage.json')
                assert coverage['complete'] and not coverage['missed'] and coverage['accepted']>0
                result['scan_complete']=True
                worker=api('state')['job']['worker_pid']
                def worker_exited():
                    try:proc=win32api.OpenProcess(win32con.SYNCHRONIZE,False,worker)
                    except win32api.error as exc:
                        if exc.winerror==87:return True
                        raise
                    try:return not alive(proc)
                    finally:proc.Close()
                eventually(worker_exited,5,'finished worker is still running')
                backend=read(rt/'goodscanner/server.json')
                assert backend['owner']==ui['worker_group'] and backend['state']=='running'
                native=handle(backend['pid'],app/'bin/goodscanner/workbench_goodscanner.exe',resources)
                service_port=int(backend['endpoint'].rsplit(':',1)[1])
                assert alive(native) and not closed(service_port)
            else:
                service_port=None
                native=start_replay(app,ui['worker_group'],env,api,boot,resources,recorded)
                result.update(replayed=True,recorded=bool(recorded),real_worker_in_job=True)
            print('Verified resident scanner after worker exit',flush=True)
            if action=='tray':
                assert health['tray']
                hwnd=win32gui.FindWindow('ArtifactWorkbench.Tray.'+str(p.pid),None)
                assert hwnd and win32process.GetWindowThreadProcessId(hwnd)[1]==p.pid
            # Leave a synthetic journal in the isolated runtime. Exiting must
            # never clear unconfirmed consumption (including on a forced kill).
            pending=rt/'run-fixture/pending.json'
            pending.parent.mkdir()
            pending.write_text('{"id":"offline-test"}',encoding='utf-8')
            start=time.monotonic()
            if action=='force':
                p.kill()  # TerminateProcess on the UI handle only. Never kill the tree.
            elif action=='tray':
                win32gui.PostMessage(hwnd,win32con.WM_COMMAND,102,0)
            else:
                assert api('exit',dict(confirm=True))['exiting']
            code=p.wait(timeout=20)
            if action!='force':assert code==0
            assert win32event.WaitForSingleObject(native,4000)==win32event.WAIT_OBJECT_0
            assert read(pending)==dict(id='offline-test')
            if action!='force':assert not marker.exists()
            assert closed(int(url.rsplit(':',1)[1])) and (not live or closed(service_port))
            assert not win32gui.FindWindow('ArtifactWorkbench.Tray.'+str(p.pid),None)
            result.update(pending_preserved=True,ports_closed=True,scanner_exited=True,
                          exit_seconds=round(time.monotonic()-start,3))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
    disposable_delete(output,testdir)
    result['directory_deleted']=True
    print(json.dumps(result),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zip',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--recorded',type=Path,help='Local 1920x1080 inventory test frame for offline replay')
    parser.add_argument('--cases',nargs='+',choices=['web','tray','force'],default=['web','force','tray'])
    opts=parser.parse_args()
    output=opts.output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    proof=dict(archive_sha256=hashlib.sha256(opts.zip.read_bytes()).hexdigest(),cases=[])
    for case in opts.cases:
        proof['cases'].append(run(opts.zip,output,case,opts.live,opts.recorded))
        (output/'exit-check.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
