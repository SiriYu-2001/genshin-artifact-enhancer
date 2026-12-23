"""Keep only Workbench workers and their descendants in a Windows kill-on-close job.

The UI owns the sole non-inheritable job handle. Supplying JOB_LIST at process
creation also covers termination between spawn and the first worker instruction.
Browser launches stay outside this job, as do other installations.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import subprocess
import time
import uuid


class _Startup(C.Structure):
    _fields_ = [
        ('cb', W.DWORD), ('reserved', W.LPWSTR), ('desktop', W.LPWSTR), ('title', W.LPWSTR),
        *[(n,W.DWORD) for n in ('x','y','cx','cy','cols','rows','fill','flags')],
        ('show', W.WORD), ('reservedSize', W.WORD), ('reservedBytes', C.c_void_p),
        ('stdin', W.HANDLE), ('stdout', W.HANDLE), ('stderr', W.HANDLE),
        ('attributes', C.c_void_p),
    ]


class _ProcessInfo(C.Structure):
    _fields_ = [('process', W.HANDLE), ('thread', W.HANDLE), ('pid', W.DWORD), ('tid', W.DWORD)]


def _spawn(argv, cwd, env, job, task, stdin, stdout):
    import _winapi
    api = C.WinDLL('kernel32', use_last_error=True)
    init = api.InitializeProcThreadAttributeList
    init.argtypes = [C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)]
    update = api.UpdateProcThreadAttribute
    update.argtypes = [C.c_void_p, W.DWORD, C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p]
    free = api.DeleteProcThreadAttributeList
    free.argtypes = [C.c_void_p]
    free.restype = None
    create = api.CreateProcessW
    create.argtypes = [W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL, W.DWORD,
                       C.c_void_p, W.LPCWSTR, C.POINTER(_Startup), C.POINTER(_ProcessInfo)]
    size = C.c_size_t()
    init(None, 2, 0, C.byref(size))
    if not size.value:
        raise C.WinError(C.get_last_error())
    attrs = C.create_string_buffer(size.value)
    if not init(attrs, 2, 0, C.byref(size)):
        raise C.WinError(C.get_last_error())
    try:
        # PROC_THREAD_ATTRIBUTE_HANDLE_LIST, PROC_THREAD_ATTRIBUTE_JOB_LIST.
        handles = (W.HANDLE*2)(stdin, stdout)
        # Assign both jobs atomically. Cancellation targets the inner job;
        # forced exit of the UI always closes the entire outer session.
        jobs = (W.HANDLE*2)(int(job),int(task))
        for key, values in ((0x20002, handles), (0x2000D, jobs)):
            if not update(attrs, 0, key, values, C.sizeof(values), None, None):
                raise C.WinError(C.get_last_error())
        si = _Startup(cb=C.sizeof(_Startup), flags=subprocess.STARTF_USESTDHANDLES,
                      stdin=stdin, stdout=stdout, stderr=stdout, attributes=C.addressof(attrs))
        pi = _ProcessInfo()
        # Environment is constructed by the Workbench, never from request JSON.
        block = C.create_unicode_buffer(''.join(f'{k}={env[k]}\0' for k in sorted(env, key=str.upper))+'\0')
        cmd = C.create_unicode_buffer(subprocess.list2cmdline(argv))
        flags = subprocess.CREATE_NO_WINDOW | 0x00080000 | 0x00000400  # extended startup, Unicode
        if not create(argv[0], cmd, None, None, True, flags, block, str(cwd), C.byref(si), C.byref(pi)):
            raise C.WinError(C.get_last_error())
        _winapi.CloseHandle(pi.thread)
        return subprocess.Handle(pi.process), pi.pid
    finally:
        free(attrs)


class _Worker:
    """The monitor needs only a read pipe and the original process handle."""
    def __init__(self, handle, pid, stream, task):
        self.handle, self.pid, self.stdout = handle, pid, stream
        self.task = task

    def terminate_tree(self):
        import win32job
        win32job.TerminateJobObject(self.task, 1)

    def wait(self, timeout=None):
        import _winapi
        ms = _winapi.INFINITE if timeout is None else max(0, int(timeout * 1000))
        if _winapi.WaitForSingleObject(self.handle, ms) == _winapi.WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired('ArtifactWorkbench', timeout)
        return _winapi.GetExitCodeProcess(self.handle)

    def poll(self):
        try:
            return self.wait(0)
        except subprocess.TimeoutExpired:
            return None

    def terminate(self):
        import _winapi
        try:
            _winapi.TerminateProcess(self.handle, 1)
        except PermissionError:
            if self.poll() is None:
                raise

    kill = terminate


class WorkerGroup:
    def __init__(self):
        import win32job
        self.identity = uuid.uuid4().hex
        self.job = win32job.CreateJobObject(None, 'Local\\ArtifactWorkbench.Workers.'+self.identity)
        info = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
        info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)

    def spawn(self, argv, *, cwd, env):
        import msvcrt,win32job
        if not self.job:
            raise RuntimeError('工坊正在退出。')
        env = dict(env, WORKBENCH_OWNER=self.identity)
        task = win32job.CreateJobObject(None,'Local\\ArtifactWorkbench.Task.'+uuid.uuid4().hex)
        rd, wr = os.pipe()
        stream = os.fdopen(rd, 'r', encoding='utf-8', errors='replace')
        try:
            with os.fdopen(wr, 'wb') as target, open(os.devnull, 'rb') as source:
                for f in (source,target):
                    os.set_inheritable(f.fileno(),True)
                handle, pid = _spawn(argv, cwd, env, self.job, task,
                                     msvcrt.get_osfhandle(source.fileno()),
                                     msvcrt.get_osfhandle(target.fileno()))
            return _Worker(handle, pid, stream, task)
        except Exception:
            task.Close()
            stream.close()
            raise

    def active(self):
        import win32job
        return win32job.QueryInformationJobObject(
            self.job, win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']

    def close(self):
        if not self.job:
            return
        import win32job
        try:
            if self.active():
                win32job.TerminateJobObject(self.job, 1)
                deadline = time.monotonic()+3
                while self.active() and time.monotonic()<deadline:
                    time.sleep(.025)
        finally:
            self.job.Close()
            self.job = None
