"""Windows notification icon. Browser launches are never owned worker jobs."""
import os
import threading
import traceback
import webbrowser


def open_workbench(url):
    if os.name == 'nt':
        # A new browser process must not hold the portable directory as its cwd.
        os.startfile(url, cwd=os.environ.get('SystemRoot', 'C:\\Windows'))
    else:
        webbrowser.open(url)


def tray_icon():
    """32px brass four-point star, matching the page's brand mark."""
    import struct
    import win32gui
    pixels = bytearray()
    for row in range(32):
        for col in range(32):
            x,y = abs(col-15.5),abs(row-15.5)
            distance = (x*x+y*y)**.5
            if distance > 15.5:
                color = (0,0,0,0)
            elif distance >= 14 or (x+.9)*(y+.9) < 13:
                color = (105,195,244,255)
            else:
                color = (67,51,36,255)
            pixels.extend(color)
    header = struct.pack('<IiiHHIIiiII',40,32,64,1,32,0,len(pixels),0,0,0,0)
    return win32gui.CreateIconFromResource(header+bytes(pixels)+bytes(128),True)


class Tray:
    OPEN = 101
    QUIT = 102
    CALLBACK = 0x8005
    REMOVE = 0x8006

    def __init__(self, url, backend):
        self.url = url
        self.backend = backend
        self.ready = threading.Event()
        self.hwnd = None
        self.visible = False
        self.thread = threading.Thread(target=self._run, name='workbench-tray', daemon=True)

    def start(self):
        self.thread.start()
        self.ready.wait(timeout=3)

    def close(self):
        if self.hwnd:
            import win32gui
            try:
                win32gui.PostMessage(self.hwnd,self.REMOVE,0,0)
            except win32gui.error:
                pass
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def _run(self):
        import win32api, win32con as wc, win32gui as gui
        instance = win32api.GetModuleHandle(None)
        name = 'ArtifactWorkbench.Tray.' + str(os.getpid())
        icon = None
        atom = None
        try:
            restart = gui.RegisterWindowMessage('TaskbarCreated')
            icon = tray_icon()
            def install(hwnd):
                try:
                    flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP
                    gui.Shell_NotifyIcon(gui.NIM_ADD,(hwnd,1,flags,self.CALLBACK,icon,
                                                     '圣遗物工坊 · '+self.url.split(':')[-1]))
                    self.visible = True
                except gui.error:
                    self.visible = False
                    traceback.print_exc()

            def command(hwnd, key):
                if key == self.OPEN:
                    open_workbench(self.url)
                elif key == self.QUIT:
                    if self.backend.busy():
                        answer = gui.MessageBox(hwnd,'退出会中断当前任务。已保存的进度和待核对记录会保留。确定退出吗？',
                            '退出圣遗物工坊',wc.MB_YESNO | wc.MB_ICONWARNING | wc.MB_DEFBUTTON2)
                        if answer != wc.IDYES:
                            return
                    self.backend.request_exit()

            def proc(hwnd, msg, wp, lp):
                if msg == self.CALLBACK:
                    if lp == wc.WM_LBUTTONUP:
                        command(hwnd,self.OPEN)
                    elif lp == wc.WM_RBUTTONUP:
                        menu = gui.CreatePopupMenu()
                        try:
                            gui.AppendMenu(menu,wc.MF_STRING,self.OPEN,'打开圣遗物工坊')
                            gui.AppendMenu(menu,wc.MF_SEPARATOR,0,'')
                            gui.AppendMenu(menu,wc.MF_STRING,self.QUIT,'退出工坊')
                            x,y = gui.GetCursorPos()
                            gui.SetForegroundWindow(hwnd)
                            gui.TrackPopupMenu(menu,wc.TPM_RIGHTBUTTON | wc.TPM_LEFTALIGN,x,y,0,hwnd,None)
                            gui.PostMessage(hwnd,wc.WM_NULL,0,0)
                        finally:
                            gui.DestroyMenu(menu)
                elif msg == wc.WM_COMMAND:
                    command(hwnd,wp & 0xffff)
                elif msg == restart:
                    install(hwnd)
                elif msg == wc.WM_CLOSE:
                    command(hwnd,self.QUIT)
                elif msg == self.REMOVE:
                    gui.DestroyWindow(hwnd)
                elif msg == wc.WM_DESTROY:
                    if self.visible:
                        self.visible = False
                        try:
                            gui.Shell_NotifyIcon(gui.NIM_DELETE,(hwnd,1))
                        except gui.error:
                            pass
                    self.hwnd = None
                    gui.PostQuitMessage(0)
                else:
                    return gui.DefWindowProc(hwnd,msg,wp,lp)
                return 0

            cls = gui.WNDCLASS()
            cls.hInstance,cls.lpszClassName,cls.lpfnWndProc = instance,name,proc
            atom = gui.RegisterClass(cls)
            self.hwnd = gui.CreateWindow(atom,'圣遗物工坊',0,0,0,0,0,0,0,instance,None)
            install(self.hwnd)
            self.ready.set()
            gui.PumpMessages()
        except Exception:
            traceback.print_exc()
        finally:
            self.ready.set()
            if self.hwnd:
                gui.DestroyWindow(self.hwnd)
            if atom:
                gui.UnregisterClass(name,instance)
            if icon:
                gui.DestroyIcon(icon)
