"""Explicit executor selection. BGI failures never fall back to a second controller."""
from pathlib import Path
import json,os

def selected(root):
    override=os.environ.get('ARTIFACT_EXECUTION_BACKEND')
    path=Path(root)/'runtime/execution-backend.json'
    configured=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    name=override or configured.get('backend','goodscanner')
    if name not in ('bgi','goodscanner'):raise ValueError('Unknown game execution backend')
    return name

def require_supported(root,operation):
    if selected(root)=='bgi' and operation=='reshape-guide':
        raise ValueError('重塑引导需要选择工坊的 GOODScanner 后端')
    if selected(root)=='bgi' and operation in ('enhance','start','resume','reconcile','retry-equip'):
        raise RuntimeError('BGI 后端目前仅开放扫描和穿戴验收；强化尚未通过验收，未调用旧执行器')
