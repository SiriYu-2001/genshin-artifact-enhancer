"""Read one original 16:9 game client frame. No input or window activation."""
import ctypes
from collections import deque
from contextlib import contextmanager
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Condition, Event, Thread
import unicodedata

import numpy as np
from PIL import Image, ImageGrab

from .equip import LABELS
from .game_geometry import REFERENCE, supported_client
from .recognition import label_edges
from .yas_client import ROOT, runtime_environment

SLOT_NAMES = dict(zip(("生之花","死之羽","时之沙","空之杯","理之冠"),
                      ("flower","plume","sands","goblet","circlet")))


def normalized(im):
    w,h=im.size
    if not supported_client(w,h):
        raise ValueError(f"需要完整 16:9 游戏客户区，收到 {w}×{h}")
    im=im.convert("RGB")
    return im if im.size==REFERENCE else im.resize(REFERENCE,Image.Resampling.LANCZOS)


def comparison_cards(im):
    probe=im.resize((192,108),Image.Resampling.BILINEAR)
    colors=[probe.getpixel(pt)[:3] for pt in ((40,37),(109,37),(40,63),(109,63))]
    return all(b>r+5 and b<155 for r,g,b in colors)


def capture():
    if os.name!="nt":raise ValueError("实时观察需要 Windows")
    u=ctypes.WinDLL("user32",use_last_error=True)
    u.GetForegroundWindow.restype=wintypes.HWND
    u.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    u.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    u.ClientToScreen.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.POINT)]
    u.SetThreadDpiAwarenessContext.argtypes=[ctypes.c_void_p]
    u.SetThreadDpiAwarenessContext.restype=ctypes.c_void_p
    prior=u.SetThreadDpiAwarenessContext(-4)
    try:
        hwnd=u.GetForegroundWindow()
        title=ctypes.create_unicode_buffer(128)
        u.GetWindowTextW(hwnd,title,len(title))
        if title.value not in ("原神","Genshin Impact"):return None
        rect=wintypes.RECT()
        origin=wintypes.POINT()
        if not u.GetClientRect(hwnd,ctypes.byref(rect)) or not u.ClientToScreen(hwnd,ctypes.byref(origin)):
            return None
        if not supported_client(rect.right,rect.bottom):
            raise ValueError(f"游戏客户区必须为 16:9，当前 {rect.right}×{rect.bottom}")
        image=ImageGrab.grab(bbox=(origin.x,origin.y,origin.x+rect.right,origin.y+rect.bottom),all_screens=True)
        current=wintypes.RECT()
        location=wintypes.POINT()
        if (u.GetForegroundWindow()!=hwnd or not u.GetClientRect(hwnd,ctypes.byref(current))
                or not u.ClientToScreen(hwnd,ctypes.byref(location))
                or (current.right,current.bottom,location.x,location.y)!=(rect.right,rect.bottom,origin.x,origin.y)):
            return None
        return image
    finally:
        if prior:u.SetThreadDpiAwarenessContext(prior)


@contextmanager
def live_frames():
    """Keep scene transitions while OCR or the planner is busy, in observation order."""
    queue=deque()
    lock=Condition();done=Event()
    def acquire():
        try:
            while not done.is_set():
                im=capture()
                if im is None:
                    scene="background"
                else:
                    # Dark blue old/new cards on the comparison screen. This
                    # coalesces the queue only; OCR independently validates every page.
                    scene="compare" if comparison_cards(im) else "other"
                with lock:
                    if queue and queue[-1][0]==scene:queue[-1]=(scene,im)
                    elif len(queue)<8:queue.append((scene,im))
                    else:raise RuntimeError("观察队列已满；请在当前页核对，保留本轮记录")
                    lock.notify()
                done.wait(.25)
        except Exception as exc:
            with lock:queue.append(("error",exc));lock.notify()
    worker=Thread(target=acquire,daemon=True);worker.start()
    def consume():
        while True:
            with lock:
                lock.wait_for(lambda:bool(queue))
                scene,im=queue.popleft()
            if scene=="error":raise im
            yield im
    try:
        yield consume()
    finally:
        done.set();worker.join(timeout=2)


def glyph_rect(img, rect, gold=False, button=False):
    x,y,w,h=rect
    a=img[y:y+h,x:x+w].astype(int)
    r,g,b=a.transpose(2,0,1)
    ink=(a.min(axis=2)>180)&(np.ptp(a,axis=2)<56)
    if gold:ink |= (r>188)&(g>155)&(b>82)&(r-b>30)
    if button and np.median(a.min(axis=2))>145:
        ink=a.max(axis=2)<145
    cols=np.flatnonzero(ink.sum(axis=0)>=2)
    if not len(cols):return rect
    left=max(0,int(cols[0])-5);right=min(w,int(cols[-1])+6)
    return [x+left,y,right-left,h]


ANCHORS=frozenset(("keep","accept","confirm","dialog_cancel","dialog_ok","modal_cancel","modal_ok","action"))


def region_page(name):
    if name in ANCHORS:return "anchor"
    if name.startswith(("old_","new_","comparison_")):return "compare"
    if name.startswith(("dialog_","modal_")):return "dialog"
    return "ready"


def read_frame(image, directory):
    frame=normalized(image)
    pixels=np.asarray(frame)
    regions=json.loads((ROOT/"layouts/reshape-1920.json").read_text(encoding="utf-8"))["regions"]
    for i,y in enumerate((228,295,362,429)):
        regions.append({"name":f"hits{i}","rect":[1170,y-12,21,24]})
    for field in regions:
        name=field["name"]
        if "value" in name or name in ("balance","progress_after","comparison_name",
                                        "confirm","keep","accept","hint_lower","hint_upper"):
            field["rect"]=glyph_rect(pixels,field["rect"],gold=name in ("comparison_name","keep","accept","hint_lower","hint_upper"),
                                     button=name=="confirm")
    directory=Path(directory)
    layout=directory/"regions.json";png=directory/"frame.png"
    frame.save(png,compress_level=1)
    exe=ROOT/"vendor/yas/target/release/yas_readonly.exe"
    def recognize(pages):
        layout.write_text(json.dumps({"regions":[r for r in regions if region_page(r["name"]) in pages]}),encoding="utf-8")
        subprocess.run([str(exe),"--ocr-image",str(png.resolve()),"--observe-layout",str(layout.resolve())],
                       cwd=directory,env=runtime_environment(),stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE,timeout=25,check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        return json.loads((directory/"observation.json").read_text(encoding="utf-8"))["text"]
    guess="compare" if comparison_cards(frame) else "ready"
    fields=recognize(("anchor",guess))
    actual=page_from_anchors(normalize_fields(fields))
    if actual not in (guess,"unknown"):
        # The pixel heuristic only schedules work. Read every missing field of
        # the OCR-identified page from the very same immutable frame.
        fields.update(recognize((actual,)))
        (directory/"observation.json").write_text(json.dumps({"text":fields},ensure_ascii=False),encoding="utf-8")
    event=parse(fields,pixels)
    if event["stage"]=="compare":
        event["frame_id"]=sha256(frame.tobytes()).hexdigest()
    return event


def text(v):
    return re.sub(r"\s+","",str(v)).translate(str.maketrans({"％":"%","／":"/","，":","}))


def integer(value):
    if not re.fullmatch(r"[0-9]{1,6}",text(value)):raise ValueError("数量不可读")
    return int(text(value))


def measure(fields,label,value):
    k=LABELS.get(label_edges(text(fields[label])))
    v=text(fields[value])
    if not k or not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d)?%?",v):
        raise ValueError(f"{label} 的名称或数值不可读")
    percent=v.endswith("%")
    if k in ("hp","atk","def") and percent:k+="_"
    if k.endswith("_")!=percent:raise ValueError("属性单位冲突")
    return k,float(v.rstrip("%").replace(",",""))


def panel(fields,prefix):
    main,value=measure(fields,prefix+"main",prefix+"main_value")
    stats=[measure(fields,prefix+"stat"+str(i),prefix+"value"+str(i)) for i in range(4)]
    if len(dict(stats))!=4 or main in dict(stats):
        raise ValueError("副词条重复")
    return {"main":main,"main_value":value,"stats":dict(stats)}


def selected_rows(pixels, labels, x, ys):
    keys=[]
    for k,y in zip(labels,ys):
        a=pixels[y-11:y+12,x-11:x+12].astype(int)
        r,g,b=a.transpose(2,0,1)
        count=np.sum((r>220)&(g>155)&(b<155)&(r-b>75))
        if count>230:keys.append(k)
        elif count>85:return None
    return sorted(keys) if len(keys)<=2 else None


def selected(pixels, labels, x, ys):
    keys=selected_rows(pixels,labels,x,ys)
    return keys if keys is not None and len(keys)==2 else None


def phase_icons(pixels):
    active=[]
    for x in (1546,1682,1817):
        r,g,b=pixels[875:925,x-25:x+25].astype(int).transpose(2,0,1)
        if np.mean((r>200)&(g>170)&(b<180)&(r-b>60))>.55:active.append(True)
        elif np.mean((r<140)&(g<140)&(b>r+4))>.45:active.append(False)
        else:return None
    phases=[[False,False,False],[True,False,False],[True,True,False]]
    return phases.index(active) if active in phases else None


def hit_counts(fields,pixels,keys):
    counts={}
    for i,(key,y) in enumerate(zip(keys,(228,295,362,429))):
        r,g,b=pixels[y-10:y+11,1170:1191].astype(int).transpose(2,0,1)
        disk=(r>190)&(g>146)&(b<176)&(r-b>52)
        if disk.sum()>120:
            count=unicodedata.normalize("NFKC",fields.get(f"hits{i}",""))
            if count not in ("1","2","3","4","5"):return None
            counts[key]=int(count)
        elif disk.sum()<55:
            # A zero is indicated by a small light bullet at the row centre.
            if np.mean((r[8:13,8:13]>155)&(g[8:13,8:13]>130))<.65:return None
            counts[key]=0
        else:return None
    return counts if sum(counts.values()) in (4,5) else None


def normalize_fields(fields):
    f={k:text(v) for k,v in fields.items()}
    # The animated background can add punctuation outside the title. Preserve
    # internal punctuation and every digit, including the numeric fields below.
    for k in ("comparison_slot","comparison_name","action","defined"):
        if k in f:
            f[k]=label_edges(f[k])
    if "title" in f and f["title"].count("/") == 1:
        slot,name=f["title"].split("/")
        f["title"]=label_edges(slot)+"/"+label_edges(name)
    for k in ("keep","accept","confirm","dialog_cancel","dialog_ok","modal_cancel","modal_ok"):
        f[k]=label_edges(f.get(k,"")).translate(str.maketrans("採結確認維狀","采结确认维状"))
    return f


def page_from_anchors(f):
    if f["keep"]=="维持原状" and f["accept"]=="采用重塑结果" and f["confirm"]=="确认":return "compare"
    if any(f[p+"_cancel"]=="取消" and f[p+"_ok"]=="确认" for p in ("modal","dialog")):return "dialog"
    if f.get("action") in ("重塑","高阶重塑","谕告重塑"):return "ready"
    return "unknown"


def parse(fields,pixels):
    if pixels.shape[:2]!=(1080,1920):raise ValueError("输入缺少已验证的 16:9 游戏客户区")
    f=normalize_fields(fields)
    page=page_from_anchors(f)
    try:
        if page=="compare":
            old,new=panel(f,"old_"),panel(f,"new_")
            if (old["main"],old["main_value"],set(old["stats"]))!=(new["main"],new["main_value"],set(new["stats"])):
                raise ValueError("新旧属性不属于同一件")
            old_pair=selected(pixels,old["stats"],883,(457,510,563,616))
            new_pair=selected(pixels,new["stats"],1574,(457,510,563,616))
            if not old_pair or old_pair!=new_pair:raise ValueError("新旧两侧锁定词条未核实")
            return {"stage":"compare","name":f["comparison_name"],"slot":SLOT_NAMES[f["comparison_slot"]],
                    **old,"new_stats":new["stats"],"pair":old_pair}
        if page=="dialog":
            body="".join(f.get(k,"") for k in ("modal_title","modal_body","dialog_body1","dialog_body2"))
            if "启圣之尘" in body and "消耗" in body:return {"stage":"confirm_spend","reason":"等待玩家确认费用"}
            if "重塑" in body:return {"stage":"confirm_choice","reason":"等待玩家确认重塑选择"}
            return {"stage":"unknown"}
        if page!="ready":
            return {"stage":"unknown"}
        slot,name=f["title"].split("/")
        if slot not in SLOT_NAMES or not name:raise ValueError("物品标题不可读")
        attrs=panel(f,"")
        progress=re.fullmatch(r"([0-5])/6",f.get("progress",""))
        if not progress:raise ValueError("当前圣言解明进度不可读")
        hint=f.get("hint_upper","")+" "+f.get("hint_lower","")
        # Future milestone descriptions may also be visible. Read the guarantee
        # on the current instruction line together with the action label.
        current={"重塑":2,"高阶重塑":3,"谕告重塑":4}[f["action"]]
        if not re.search(rf"至少{current}次",hint):raise ValueError("本次保底说明不清楚")
        rows=selected_rows(pixels,attrs["stats"],1859,(228,295,362,429))
        return {"stage":"ready","name":name,"slot":SLOT_NAMES[slot],**attrs,
                "marked":rows,"pair":rows if rows is not None and len(rows)==2 else None,
                "hits":hit_counts(f,pixels,attrs["stats"]),
                "defined":f.get("defined")=="祝圣之霜定义","balance":integer(f["balance"]),
                "cost":integer(f["cost"]),"points":int(progress[1]),"phase":phase_icons(pixels),
                "guarantee":current}
    except (KeyError,ValueError) as exc:
        return {"stage":"unverified","reason":str(exc)}
