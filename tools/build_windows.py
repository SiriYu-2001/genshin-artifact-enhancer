"""Build a private-data-free portable Windows folder and ZIP; never overwrite a build."""
import argparse
from datetime import datetime
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--version',default='development-preview')
    parser.add_argument('--yas-bin-dir',type=Path,default=ROOT/'vendor/yas/target/release')
    parser.add_argument('--goodscanner-bin',type=Path,default=ROOT/'bin/goodscanner/workbench_goodscanner.exe')
    args=parser.parse_args()
    args.yas_bin_dir=args.yas_bin_dir.resolve()
    args.goodscanner_bin=args.goodscanner_bin.resolve()
    out=(args.output or ROOT/'dist'/datetime.now().strftime('%Y%m%d-%H%M%S')).resolve()
    if out.exists():raise RuntimeError('Use a new output directory; existing user data must never be removed')
    out.mkdir(parents=True)
    import onnxruntime
    ort=Path(onnxruntime.__file__).parent/'capi/onnxruntime.dll'
    for p in (ort,args.goodscanner_bin,args.yas_bin_dir/'yas_readonly.exe'):
        if not p.is_file():raise FileNotFoundError(p)
    command=[sys.executable,'-m','PyInstaller','--onedir','--contents-directory','.',
             '--name','ArtifactWorkbench','--console','--hide-console','hide-early','--noupx',
             '--paths',str(ROOT),'--collect-submodules','enhancer','--hidden-import','win32com.shell.shell','--hidden-import','win32com.shell.shellcon',
             '--distpath',str(out),'--workpath',str(out/'build'),'--specpath',str(out/'spec')]
    for excluded in ('torch','tensorflow','scipy','matplotlib','pandas','onnxruntime','tkinter','IPython','notebook','pytest','psutil'):
        command+=['--exclude-module',excluded]
    for folder in ('web','layouts','data','profiles','campaigns'):
        command+=['--add-data',str(ROOT/folder)+':'+folder]
    command+=['--add-data',str(ROOT/'examples/12-builds.json')+':examples']
    for asset in ('manifest.json','mappings.json','main.js','equipment.js','operations.js','parser.js','vision.js','worker.js'):
        command+=['--add-data',str(ROOT/'bgi'/asset)+':bgi']
    # Native code and build patches are distributed in the matching source
    # archives. The installed application only needs the optional BGI launcher.
    command+=['--add-data',str(ROOT/'tools/Start-BgiScript.ps1')+':tools']
    for name in ('yas_readonly.exe',):
        command+=['--add-binary',str(args.yas_bin_dir/name)+':vendor/yas/target/release']
    command+=['--add-binary',str(ort)+':bin',
              '--add-binary',str(args.goodscanner_bin)+':bin/goodscanner',str(ROOT/'desktop.py')]
    with (out/'build.log').open('w',encoding='utf-8') as log:
        subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    app=out/'ArtifactWorkbench'
    sys.path.insert(0,str(ROOT))
    if {f.name for f in app.rglob('*.exe')}!={'ArtifactWorkbench.exe','workbench_goodscanner.exe','yas_readonly.exe'}:
        raise RuntimeError('Unexpected executable in visual-only package')
    # Child executable has a different application directory: carry its VC DLLs locally.
    for name in ('VCRUNTIME140.dll','VCRUNTIME140_1.dll','MSVCP140.dll','MSVCP140_1.dll'):
        if not (app/name).is_file():raise FileNotFoundError('Missing bundled runtime: '+name)
        shutil.copy2(app/name,app/'bin/goodscanner'/name)
    # Preserve our source and relevant build patches; no inventory, tokens or images.
    source=app/'source';(source/'enhancer').mkdir(parents=True)
    for p in (ROOT/'enhancer').glob('*.py'):shutil.copy2(p,source/'enhancer'/p.name)
    shutil.copy2(ROOT/'desktop.py',source/'desktop.py')
    shutil.copy2(ROOT/'requirements.txt',source/'requirements.txt')
    shutil.copy2(__file__,source/'build_windows.py')
    docs=app/'docs';docs.mkdir()
    for name in ('资源规划使用指南.md','长期资源策略与数学模型.md','启圣之尘与霜尘规划.md','单版本霜尘联合规划.md','Windows便携版.md','库存导入与角色预设.md','统一强化执行器与培养约束.md'):
        shutil.copy2(ROOT/'docs'/name,docs/name)
    licenses=app/'third-party';licenses.mkdir()
    for name in ('numpy','Pillow','requests','opencv-python','onnxruntime','PyInstaller','certifi','urllib3','charset-normalizer','idna',
                 'bcrypt','cryptography','pywin32','MarkupSafe','simplejson','zstandard','cffi','pycparser','chardet',
                 'pyreadline3','packaging','setuptools','wheel','colorama','coloredlogs','humanfriendly','flatbuffers',
                 'protobuf','sympy','mpmath','altgraph','pyinstaller-hooks-contrib','importlib-metadata','zipp'):
        try:dist=metadata.distribution(name)
        except metadata.PackageNotFoundError:continue
        for item in dist.files or []:
            if any('license' in part.lower() or 'copying' in part.lower() for part in Path(item).parts) and Path(item).suffix.lower() not in ('.py','.pyc','.pyo','.pyd') and dist.locate_file(item).is_file():
                target=licenses/name/Path(item).name;target.parent.mkdir(exist_ok=True)
                shutil.copy2(dist.locate_file(item),target)
    pylicense=Path(sys.base_prefix)/'LICENSE.txt'
    if pylicense.exists():shutil.copy2(pylicense,licenses/'Python-LICENSE.txt')
    for name in ('LICENSE','THIRD_PARTY_NOTICES.md'):
        if (ROOT/name).exists():shutil.copy2(ROOT/name,app/name)
    if (ROOT/'licenses').exists():shutil.copytree(ROOT/'licenses',licenses/'upstream')
    (licenses/'SOURCES.txt').write_text('Project and matching yas source archive:\nhttps://github.com/SiriYu-2001/genshin-artifact-enhancer/releases\nyas upstream: https://github.com/1803233552/yas\nCommit: 614245fde088667216b80ff2133a7a44ebeb4d1f\nModified yas source and dependencies are provided as a separate Release asset.\nSee THIRD_PARTY_NOTICES.md.\n',encoding='utf-8')
    (app/'开始使用.txt').write_text('圣遗物工坊 · Windows 便携版\n\n完整解压后双击 ArtifactWorkbench.exe，自动打开本地网页。不需要安装 Python 或 Agent。不要只复制 EXE。\n完全退出请点网页右上角电源按钮，或右击系统托盘星形图标选择「退出工坊」。关闭标签页或中断任务不会退出程序。\n配置与扫描数据存入同目录 runtime，请备份整个 runtime。请放在有写权限的文件夹。\n已包含 GOODScanner 后台、模型与 ONNX Runtime，不需要额外下载安装。\n扫描、换装、逐阶段强化统一使用 GOODScanner。无需手动开启任何插件。\n打开工坊和导入 JSON 不需要管理员权限。首次操作游戏时请允许 Windows 授权，同一工坊会话内复用。\n独立工坊适配简体中文和 16:9 游戏窗口，含 3840×2160。可从大世界、背包或角色页开始。点击扫描后由程序自动切回游戏，不要按 Win 键（这是中断键）。\n永不消耗五星圣遗物作为强化素材。重塑可辅助定位和锁词条，花尘和取舍须手动确认。\n多角色示例位于 examples/12-builds.json，可用「导入培养配置」载入。\n任务运行时按左/右Win键或网页显示的备用快捷键中断，也可点击紧急中断。\n升级保留 runtime；不要公开上传使用后的整个目录。\n',encoding='utf-8-sig')
    from check_visual_bundle import verify_visual_bundle
    verify_visual_bundle(app)
    files=[p for p in app.rglob('*') if p.is_file()]
    assert not (app/'runtime').exists()
    manifest={'release':args.version,'build':datetime.now().isoformat(),'python':sys.version,'pyinstaller':metadata.version('PyInstaller'),'vision_only':True,
              'files':{str(p.relative_to(app)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    (app/'build-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=out/'ArtifactWorkbench-portable.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in app.rglob('*'):
            if p.is_file():z.write(p,Path('ArtifactWorkbench')/p.relative_to(app))
    print(json.dumps({'exe':str(app/'ArtifactWorkbench.exe'),'zip':str(archive),'bytes':archive.stat().st_size},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
