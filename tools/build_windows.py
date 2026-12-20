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
    parser.add_argument('--frostflake',type=Path,default=ROOT/'bin/cocogoat-control.exe')
    parser.add_argument('--goodscanner-bin',type=Path,default=ROOT/'bin/goodscanner/workbench_goodscanner.exe')
    parser.add_argument('--ggcapture-dir',type=Path,default=ROOT/'bin/ggcapture',
                        help='Pinned upstream GGScanner with onnxruntime.dll and public mapping cache')
    args=parser.parse_args()
    args.yas_bin_dir=args.yas_bin_dir.resolve()
    args.frostflake=args.frostflake.resolve()
    args.goodscanner_bin=args.goodscanner_bin.resolve()
    out=(args.output or ROOT/'dist'/datetime.now().strftime('%Y%m%d-%H%M%S')).resolve()
    if out.exists():raise RuntimeError('Use a new output directory; existing user data must never be removed')
    out.mkdir(parents=True)
    import onnxruntime
    ort=Path(onnxruntime.__file__).parent/'capi/onnxruntime.dll'
    for p in (ort,args.frostflake,args.goodscanner_bin,args.yas_bin_dir/'yas_artifact.exe',args.yas_bin_dir/'yas_readonly.exe'):
        if not p.is_file():raise FileNotFoundError(p)
    command=[sys.executable,'-m','PyInstaller','--onedir','--contents-directory','.',
             '--name','ArtifactWorkbench','--console','--hide-console','hide-early','--noupx','--uac-admin',
             '--paths',str(ROOT),'--collect-submodules','enhancer',
             '--distpath',str(out),'--workpath',str(out/'build'),'--specpath',str(out/'spec')]
    for excluded in ('torch','tensorflow','scipy','matplotlib','pandas','onnxruntime','tkinter','IPython','notebook','pytest'):
        command+=['--exclude-module',excluded]
    for folder in ('web','layouts','data','profiles','campaigns'):
        command+=['--add-data',str(ROOT/folder)+':'+folder]
    command+=['--add-data',str(ROOT/'examples/12-builds.json')+':examples']
    for asset in ('manifest.json','mappings.json','main.js','equipment.js','operations.js','parser.js','vision.js','worker.js'):
        command+=['--add-data',str(ROOT/'bgi'/asset)+':bgi']
    for name in ('Start-Controller.ps1','Start-ControllerBootstrap.ps1','Start-BgiScript.ps1','patch_yas.py','yas_readonly.rs','Build-Yas.ps1','patch_goodscanner.py','workbench_goodscanner.rs','patch_good_enhancement.py','workbench_enhance.rs','patch_workbench_feedback.py','patch_workbench_equip.py','patch_workbench_focus.py','patch_workbench_filtered_scan.py','patch_workbench_grid_evidence.py','patch_workbench_equipment_recovery.py','workbench_equipment_scroll.rs','patch_workbench_entry.py','workbench_entry.rs'):
        command+=['--add-data',str(ROOT/'tools'/name)+':tools']
    command+=['--add-data',str(ROOT/'tools/workbench_grid.rs')+':tools']
    command+=['--add-data',str(ROOT/'tools/workbench-entry-assets')+':tools/workbench-entry-assets']
    for name in ('yas_artifact.exe','yas_readonly.exe'):
        command+=['--add-binary',str(args.yas_bin_dir/name)+':vendor/yas/target/release']
    command+=['--add-binary',str(ort)+':bin','--add-binary',str(args.frostflake)+':bin',
              '--add-binary',str(args.goodscanner_bin)+':bin/goodscanner',str(ROOT/'desktop.py')]
    with (out/'build.log').open('w',encoding='utf-8') as log:
        subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    app=out/'ArtifactWorkbench'
    sys.path.insert(0,str(ROOT))
    from enhancer.gg_capture import RELEASE,stage_bundle
    stage_bundle(args.ggcapture_dir.resolve(),app/'bin/ggcapture',public_data=ROOT/'tools/gg-scanner-data.json')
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
                 'bcrypt','cryptography','psutil','pywin32','MarkupSafe','simplejson','zstandard','cffi','pycparser','chardet',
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
    (licenses/'SOURCES.txt').write_text('Project and matching yas source archive:\nhttps://github.com/SiriYu-2001/genshin-artifact-enhancer/releases\nyas upstream: https://github.com/1803233552/yas\nCommit: 614245fde088667216b80ff2133a7a44ebeb4d1f\nModified yas source and dependencies are provided as a separate Release asset.\nFrostflake is bundled unmodified; upstream: https://github.com/YuehaiTeam/frostflake\nSee THIRD_PARTY_NOTICES.md.\n',encoding='utf-8')
    (app/'开始使用.txt').write_text('圣遗物工坊 · Windows 便携版\n\n完整解压后双击 ArtifactWorkbench.exe，自动打开本地网页。不需要安装 Python 或 Agent。不要只复制 EXE。\n完全退出请点网页右上角电源按钮，或右击系统托盘星形图标选择「退出工坊」。关闭标签页或中断任务不会退出程序。\n配置与扫描数据存入同目录 runtime，请备份整个 runtime。请放在有写权限的文件夹。\n已包含 GOODScanner 后台、模型与 ONNX Runtime（旧兼容文件不参与新执行流程），不需要额外下载安装。\n扫描、换装、逐阶段强化统一使用 GOODScanner。无需手动开启任何插件。\n双击 ArtifactWorkbench.exe 时 Windows 会请求管理员授权；允许后进入工坊。\n独立工坊适配简体中文和 16:9 游戏窗口，含 3840×2160。可从大世界、背包或角色页开始。点击扫描后由程序自动切回游戏，不要按 Win 键（这是中断键）。\n永不消耗五星圣遗物作为强化素材。重塑可辅助定位和锁词条，花尘和取舍须手动确认。\n多角色示例位于 examples/12-builds.json，可用「导入培养配置」载入。\n任务运行时按左/右Win键或网页显示的备用快捷键中断，也可点击紧急中断。\n升级保留 runtime；不要公开上传使用后的整个目录。\n',encoding='utf-8-sig')
    files=[p for p in app.rglob('*') if p.is_file()]
    assert not (app/'runtime').exists()
    manifest={'release':args.version,'build':datetime.now().isoformat(),'python':sys.version,'pyinstaller':metadata.version('PyInstaller'),'gg_capture':RELEASE,
              'files':{str(p.relative_to(app)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    (app/'build-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=out/'ArtifactWorkbench-portable.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in app.rglob('*'):
            if p.is_file():z.write(p,Path('ArtifactWorkbench')/p.relative_to(app))
    print(json.dumps({'exe':str(app/'ArtifactWorkbench.exe'),'zip':str(archive),'bytes':archive.stat().st_size},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
