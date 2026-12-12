"""Small optional Windows status window. It never activates or receives mouse input."""
import time
from threading import Event, Thread


class GuideNotice:
    def __init__(self, enabled):
        self.enabled=enabled
        self.closed=Event()
        self.message=''
        self.thread=None

    def update(self, event):
        if not self.enabled:return
        if event['stage']=='ready':
            self.message=f"{event['name']}\n已锁好两条属性 · 本手 {event['cost']} 尘\n请在游戏中决定是否重塑。"
        elif event['stage']=='compare':
            label={'adopt_new':'建议采用新版','keep_old':'建议保留旧版','keep_tie':'整套同分，建议保留旧版',
                   'same_result':'新旧属性相同','no_clear_gain':'无法判定，请自行选择'}[event['suggestion']]
            def score(values):
                if not values:return '不可行'
                return '–'.join(dict.fromkeys(f'{x:.3f}' for x in values))
            self.message=f"{label}\n整套 {score(event['old_score'])} → {score(event['new_score'])}\n请在游戏中选择并确认。"
        elif event['stage']=='settled':
            self.message=f"已核实本手 · 剩余 {event['remaining']} 尘\n正在更新推荐卡片。"
        if self.message and self.thread is None:
            self.thread=Thread(target=self.show,daemon=True);self.thread.start()

    def show(self):
        import win32api,win32con as c,win32gui as g
        from .game_geometry import client_point
        import ctypes
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        game=g.FindWindow('UnityWndClass','原神') or g.FindWindow('UnityWndClass','Genshin Impact')
        if not game:return
        size=g.GetClientRect(game)[2:]
        x,y=g.ClientToScreen(game,client_point(size,10,890))
        flags=c.WS_EX_NOACTIVATE|c.WS_EX_TOPMOST|c.WS_EX_TOOLWINDOW|c.WS_EX_TRANSPARENT
        hwnd=g.CreateWindowEx(flags,'STATIC',self.message,c.WS_POPUP|c.WS_BORDER|c.SS_LEFT, x,y,320,88,0,0,win32api.GetModuleHandle(None),None)
        try:
            g.ShowWindow(hwnd,c.SW_SHOWNOACTIVATE)
            previous=None
            while not self.closed.wait(.1):
                if previous!=self.message:
                    g.SetWindowText(hwnd,self.message);previous=self.message
                g.PumpWaitingMessages()
        finally:g.DestroyWindow(hwnd)

    def close(self):
        self.closed.set()
        if self.thread:self.thread.join(timeout=1)
