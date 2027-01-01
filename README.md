# LUT 套片 · LUT Photo App

> 本地 Windows 照片 LUT 工具：浏览 LUT 预览、调整体强度、按颜色取色微调、看大图对比，最后按原分辨率批量套用并导出 JPEG。
>
> 纯本地运行，不需要登录或联网；只监听 `127.0.0.1`。界面中文。

![主界面](docs/screenshot-main.png)

## 功能

- **照片**：JPG / PNG / WebP / BMP / TIFF；多选或全选，也可以不勾选直接套用当前预览照片。
- **LUT**：`.cube` 3D LUT（17/33/65 等）；单文件、`.zip`、整个文件夹导入；文件夹会递归筛选 `.cube` / `.zip`。
- **LUT 管理**：每个 LUT 有缩略预览；收藏置顶；双击重命名（Enter/失焦保存，Esc 取消）；右键菜单：重命名、收藏/取消收藏（按状态二选一显示）、删除；底部「管理」可批量删除。
- **颜色微调**：取色器从高清原图采样，取一种颜色后单独调相近颜色的强度和范围（CIELAB ΔE），不影响其他颜色。
- **对比**：按住看原图；分割对比（左右/上下、换边、拖动分割线）。
- **缩放平移**：滚轮以鼠标为中心缩放（100%–800%），放大后拖动平移；取色模式下拖动=平移、单击=取色。
- 整体强度默认 **50%**，滑杆 0–100%。
- 按原分辨率套用；导出 JPEG（质量 93），多张自动打包 ZIP。
- 左右面板宽度可拖（也可双击恢复默认）；窄屏自动上下堆叠。

照片选择和管理删除是两套独立的勾选：不管理时勾选 = 套用哪些照片；点底部「管理」后勾选 = 要删除哪些照片，行尾 × 和「删除所选」只在管理时出现。没勾照片时「套用当前照片」直接使用当前预览那张。

## 下载安装（Windows）

到 [Releases](https://github.com/Ethan20041014/lut-photo-app/releases/latest) 下载最新版安装包：

- 文件：`LutPhotoApp-Setup-1.0.0.exe`
- Windows 10 / 11 64 位；安装到当前用户目录，不需要管理员权限
- 安装后会创建开始菜单快捷方式；启动后会出现一个小控制窗口并自动打开浏览器
- 应用数据目录：`%LOCALAPPDATA%\LutPhotoApp`（内含 `luts/` 和各次套用的导出结果 `_data/out/`）
- 卸载不会删除 `%LOCALAPPDATA%\LutPhotoApp` 里的个人数据和 LUT；需要清理时请手动删除

> 构建产物未做代码签名，Windows SmartScreen 可能提示；选择「更多信息 → 仍要运行」即可。

已经可以运行源代码时，也可以直接用 `python launcher.py`，效果和安装版一致。

## 使用

1. 点「添加照片」选择照片；点照片切换预览，勾选决定「套用所选」的照片。
2. 在右侧点一个 LUT 看大图预览，滑杆调整体强度；「取色」可以对相近颜色单独调强度。
3. 按住看原图或开分割对比检查效果。
4. 点「套用所选（N 张）」导出；没有勾照片时会变成「套用当前照片」。
5. 每次导出都会出现在下方结果列表，可逐个下载；多张结果可下载 ZIP。

LUT 很多时可以用星标收藏置顶，或进入底部的「管理」做批量删除；双击 LUT 名字可以重命名（重命名只改应用内显示名，不改 `.cube` 文件）。

## LUT 与版权

支持 `.cube` 3D LUT；1D LUT 不支持。HEIC/HEIF 需要安装 `pillow-heif`（默认未安装），相机 RAW 不支持。

本仓库**只包含三个由代码生成的演示 LUT**（`luts/demo-*.cube`）和一张生成的样张 `sample.jpg`，不包含任何第三方 LUT 库或用户照片。你可以自行导入有权的 LUT；请遵守 LUT 的授权条款。

## 数据与隐私

- 所有照片、LUT 和导出结果都保存在本机；应用只监听 `127.0.0.1`，不向外部服务发送数据。
- 安装版数据目录：`%LOCALAPPDATA%\LutPhotoApp`；源码运行时默认在项目目录（可用 `LUT_APP_DATA` 环境变量覆盖）。
- 照片列表保存在 `_data/photos.json`，重启后会恢复。
- 输出为 JPEG，不保留 EXIF / ICC（按 sRGB 处理）。
- 颜色微调、当前选中的 LUT、当前选区属于页面状态，刷新浏览器后清空。

## 开发

需要 Python 3.10+、Pillow、numpy。

```powershell
pip install -r requirements.txt
python server.py
# 打开 http://127.0.0.1:8765/
```

也可以运行 `python launcher.py`（带小控制窗口），或双击 `start.bat`。

演示 LUT / 样张可重新生成：

```powershell
python tools/make_demo_luts.py
```

测试（应用运行着时）：

```powershell
python tools/smoke_test.py http://127.0.0.1:8765
python tools/selective_test.py
```

## 打包 Windows 安装包

1. 安装 Python 依赖和打包依赖：

   ```powershell
   pip install -r requirements-dev.txt
   ```

2. 安装 [Inno Setup 6](https://jrsoftware.org/isdl.php)（用于生成安装包）。

3. 生成：

   ```powershell
   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
   ```

构建产物：

- `dist\LutPhotoApp.exe`：独立应用（PyInstaller 单文件，带控制窗口）
- `dist\LutPhotoApp-Setup-1.0.0.exe`：Windows 安装包（Inno Setup）

打包时只会把 `luts/demo-*.cube` 打进应用；其他 LUT 和 `_data/` 都不会进入成品。

## 目录

```text
lut-app/
├─ server.py           本地 HTTP 服务 + API（含打包后的数据路径处理）
├─ lut_core.py         .cube 解析、三线性插值、Lab 取色强度
├─ index.html          单文件界面（HTML/CSS/JS）
├─ launcher.py         桌面启动器（Tkinter 小窗口）
├─ assets/             应用图标
├─ luts/               演示 LUT（其他 LUT 默认被 git 忽略）
├─ tools/              测试脚本、演示 LUT 生成器
├─ packaging/          PyInstaller + Inno Setup 构建脚本
├─ docs/               README 截图
├─ start.bat           源码运行脚本
├─ requirements.txt    运行依赖
├─ requirements-dev.txt 打包依赖
└─ _data/              运行数据（自动生成，不提交）
```

## License

[MIT](LICENSE) · Copyright (c) 2027 Ethan20041014
