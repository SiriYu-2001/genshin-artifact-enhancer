# Windows 便携版与源码构建

普通用户只下载 Release 的 `ArtifactWorkbench-v1.2.1-windows-x64.zip`，完整解压到有写权限的目录，双击 `ArtifactWorkbench.exe` 并允许 Windows 管理员提示。网页会自动打开。不要只复制 EXE。

Windows 包已包含修改版 GOODScanner、内嵌 OCR 模型、离线游戏映射、ONNX Runtime、Python 和所需运行库；兼容用 yas／霜华文件也随包提供。无需另行下载插件、Python、Node、模型或 Agent，也无需手动启动 GOODScanner GUI。扫描、强化和穿戴统一使用包内 GOODScanner，子进程继承主程序权限。支持 Windows x64、16:9 游戏客户区（含 3840×2160）、简体中文。

## 怎样完全退出

- 点网页右上角的电源按钮「退出工坊」，再确认退出。若关闭了网页，在 Windows 通知区域右击星形图标，选择「退出工坊」。单击托盘图标可重新打开网页。
- 关闭标签页会保留本地服务。「紧急中断」只停止任务，方便继续计算和核对。彻底退出时会释放热键、端口和工坊管理的扫描进程。外部浏览器、原神、独立启动的 BGI 与其他目录的工坊不在回收范围内。
- 有任务时建议先中断并核对未确认的结果，再退出。强制结束可能来不及保存最新草稿。在任务管理器中结束主进程后，Windows 会回收本次启动的工作进程。下次打开时若有待核对项，请核对后再继续。
- 删除或迁移前请备份需要的 `runtime` 数据。不要在待删除的目录里开着终端。旧版本已遗留的独立进程需按程序路径单独关闭。

## 更新提示

在页脚点击「检查更新」，或在右上角打开「版本与更新」。启动时检查默认关闭，开启后每 24 小时最多自动查询一次。仅向 GitHub 请求该公开仓库的正式版信息，在本机比较，不上传本地配置、库存、设备标识或版本号。GitHub 会收到正常请求携带的来源 IP。不能联网时仍可使用离线功能。程序不会自动安装新版本。

## 使用顺序

1. 在“库存导入”选择 GOOD／莫娜 JSON，或进入游戏“背包 → 圣遗物”后扫描。默认扫描当前筛选；扫描全部会清空筛选。
2. 在“角色与预设”填写主属性、评分、暴击计分封顶及圣遗物额外充能下限。
3. 选择「只计算配装」后，在结果页选择一名角色或一个场景，确认穿戴。该操作不会启动强化。
4. 选择「预览强化」查看候选，确认后才消耗材料。勾选重扫会先操作游戏扫描当前筛选。移出按物品对全队生效，本轮续跑保留。更改起步套装时先重算候选。
5. 若中断后有消耗待核对，先核对上次结果，再点「预览并继续」。完成后自动穿戴仅在预览中标明开启时执行。定制与重塑仍由玩家手动确认。

扫描和强化会先确认已进入背包圣遗物网格，换装会先确认角色页。可从大世界、背包、普通角色页进入，已识别的圣遗物详情或替换列表会逐层退出。筛选面板和无法确认的弹窗需手动关闭。核对上次强化时应停在原目标的强化页。

任务开始时程序会尝试聚焦游戏。运行期间请保持游戏前台；失焦会停止输入并提示处理方法。Win 是中断键，不要用它切回游戏。备用快捷键以网页显示为准。程序永不使用五星圣遗物作强化素材。

配置数据库为 `runtime/ui/workbench.sqlite3`，配装库为 `runtime/loadouts/library.json`。升级前退出旧版并备份整个 runtime，再迁移到新目录。公开 ZIP 不包含 runtime；不要把使用后的整个目录公开上传。

## 个人数据

用「导入培养配置」打开随包的 `examples/12-builds.json` 即可加载 12 项多角色示例。该文件不绑定库存。GG 精确导入是可选项，需要正常登录游戏。请等监听就绪再启动游戏，进入大世界后等待工坊校验。GOOD 原始文件、操作记录和重塑证据只存本机。不要分享已经运行过的程序目录。

## 开发者构建

以下仅针对源码构建，普通用户无需执行。Release 同时提供主项目源码、GOODScanner 和 yas 对应源码。对应源码包包含已经应用的修改、模型、锁定文件及依赖源码，不要再次打补丁。

GOODScanner 固定上游 `bffc4aad040eac0bb5f10c8b0b2ef86121fb29b5`。解压到 vendor/goodscanner，使用 Rust nightly 和 MSVC C++ 工具链：

```powershell
Push-Location vendor/goodscanner
cargo build --release --locked --offline -p genshin_scanner --bin workbench_goodscanner
Pop-Location
```

从未经修改的固定上游开始时，使用 tools/patch_goodscanner.py，它会依次应用强化、反馈、换装和失焦保护补丁。yas 对应源码解压到 vendor/yas，编译 yas_artifact 与 yas_readonly。公开二进制通过 --remap-path-prefix 清除本机构建路径。

主程序使用 Python 3.10、requirements.txt 和 PyInstaller 6.22.3：

```powershell
python -m pip install -r requirements.txt
python -m pip install pyinstaller==6.22.3
python tools/build_windows.py --version v1.2.1 --goodscanner-bin vendor/goodscanner/target/release/workbench_goodscanner.exe
```

构建器还需要兼容 yas 产物、bin/cocogoat-control.exe 和 onnxruntime.dll；可用 --yas-bin-dir、--frostflake 指定来源。GG 精确导入依赖固定版本 GGScanner v2026.11.27。可从本次 Windows 包的 bin/ggcapture 取得经校验的程序、ONNX Runtime 和公开映射，或用 --ggcapture-dir 指定相同版本的目录。摘要见 enhancer/gg_capture.py。成品 Windows ZIP 已包含这些文件。构建器不复制 runtime，并拒绝覆盖已有输出目录。

## 验证

`python -m unittest discover -s tests -v` 运行离线测试。游戏验收需显式提供自己的库存/配装，并在允许游戏操作的管理员环境中进行。当前版的实际验收范围及限制见 RELEASE_NOTES.md；不把离线通过表述为所有游戏状态均已实测。
