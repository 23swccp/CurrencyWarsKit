<p align="center">
  <img src="asset/logo.png" alt="CurrencyWarsKit Logo" width="200">
</p>

<h1 align="center">CurrencyWarsKit</h1>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Windows-0078D4" alt="Platform: Windows">
  <img src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&amp;logoColor=white" alt="Python: 3.12">
</p>

> **正在开发中**：功能、命令和数据格式可能调整。部分流程已通过实机或保存帧验证，完整对局与不同游戏状态的适配仍在进行中。

CurrencyWarsKit 是一个面向《崩坏：星穹铁道》「货币战争」玩法的 Windows 本地工具。它连接游戏窗口，提供截图、界面识别和可组合的命令，供外部 AI 或其他程序观察局势、做出决策并执行操作。

项目提供可供外部程序调用的 CLI，以及按条件刷开局的图形界面。它不内置 AI 模型，也不是全自动通关工具。

## 功能

- **刷开局**：按节点、词条、投资环境和目标角色购买条件推进或重开。
- **观察局势**：读取当前界面、备战槽位、角色（含前台／后台定位）、金币、等级、生命值、商店货名与价格，以及可见装备等信息，并保存对应截图。
- **运营与选择**：提供商店购买、刷新、购买经验、角色移动，以及投资策略、补给、遭遇、主角和武装箱等操作。
- **战斗与结算**：确认出战、监测战斗、处理“继续挑战”，并提供最近一场战斗回执和整局结算命令。
- **基础操作**：支持按截图坐标点击、拖动和按键，用于处理尚未封装的界面。

识别结果和动作验证以返回数据与截图为准。未识别出的值可能为 `null`，需要选择或确认的情况会交回调用方。各流程的支持范围和待验证事项见[设计文档](design/README.md)。

## 环境要求

- Windows，已运行《崩坏：星穹铁道》游戏窗口。
- Python 3.12；依赖版本见 `requirements.txt`，图形界面使用 PySide6。
- 当前界面识别与坐标主要适配 **1920 × 1080** 游戏画面；其他分辨率和界面变化尚待验证。
- 如果游戏以管理员权限运行，控制服务也需要相应权限。服务由启动命令的进程创建，不会自动提权。

### 安装依赖

在项目目录中使用 PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 准备 OCR 模型

识别功能需要在以下位置准备兼容 MaaFramework 的 OCR 模型：

```text
tools/.runtime/ocr-model/
├── det.onnx
├── rec.onnx
└── keys.txt
```

模型文件不包含在仓库中，模型来源与发布授权仍待确认；仅安装 Python 依赖还不能使用需要 OCR 的功能。

## 快速开始

先启动游戏并进入货币战争界面。在项目目录中执行：

```powershell
# 查看窗口，获取游戏窗口的 hwnd
.\.venv\Scripts\python.exe tools\cw.py windows

# 将 <hwnd> 替换为返回的窗口句柄，启动后台服务
.\.venv\Scripts\python.exe tools\cw.py start --hwnd <hwnd>

# 查看当前画面与识别结果
.\.venv\Scripts\python.exe tools\cw.py observe

# 查看服务状态
.\.venv\Scripts\python.exe tools\cw.py status

# 使用结束后停止服务
.\.venv\Scripts\python.exe tools\cw.py stop
```

命令输出 JSON。`observe` 只读当前画面，并在备战截图上标出当前布局的槽位名；`prepare` 会进入备战、收集奖励，并按 `data/synthesis_recipes.json` 的顺序自动合成已确认的装备配方。战后自动进入备战也会执行合成。`act` 命令会向游戏发送输入。合成待核对时停止并返回现场；请根据返回结果选择下一步操作。

启动时可加 `--input background` 选择实验性后台输入，默认仍为 `foreground`。后台模式默认使用 `FramePool` 截图，通过窗口消息操作，并短暂移动鼠标；也可用 `--method printwindow` 选择截图方式。游戏窗口应保持打开且不最小化，`ScreenDC` 不支持遮挡截图。操作期间同时使用鼠标可能互相干扰；游戏以管理员身份运行时服务也可能需要相同权限。`status` 的 `method` 和 `input_mode` 显示所选方式；切换模式需先停止服务再启动。遮挡时截图、点击、按键和拖动能否被游戏稳定接收均待实机验证；输入成功不代表游戏操作成功，请核对结果和截图。

截图保存在 `tools/.runtime/screenshots/`，服务日志和连接信息位于 `tools/.runtime/service/`。**每次服务成功启动时，截图目录会清空并从 `1.png` 重新编号**；需要保留的截图请先另存。

`service.log` 记录服务状态、失败原因和截图路径。MaaFramework 归档定期清理，当前日志保留。

## 常用命令

```powershell
# 查看完整命令和动作参数
.\.venv\Scripts\python.exe tools\cw.py --help
.\.venv\Scripts\python.exe tools\cw.py act --help
.\.venv\Scripts\python.exe tools\cw.py act buy --help

# 备战与商店：先确认当前画面，再按需要执行
.\.venv\Scripts\python.exe tools\cw.py prepare
.\.venv\Scripts\python.exe tools\cw.py act shop-open
.\.venv\Scripts\python.exe tools\cw.py act buy --slot shop_3
.\.venv\Scripts\python.exe tools\cw.py act shop-close
.\.venv\Scripts\python.exe tools\cw.py act move --from bench_1 --to front_1

# 战斗及最近一场战斗回执
.\.venv\Scripts\python.exe tools\cw.py act start-battle
.\.venv\Scripts\python.exe tools\cw.py battle-result
```

`navigate` 会尝试进入标准博弈、复位最高职级并开始对局；它会实际操作游戏。战斗回执只保存在当前服务会话中，识别不出的胜负或生命值会保留为未知。`last_progress_percent` 是最后一次读到的顶部挑战进度，整场未读到时为 `null`。最后一关的整局结算使用 `act settle`，详见[战斗阶段](design/battle.md)和[整局结算](design/settlement.md)。

### 按条件刷到备战节点（实机交接待确认）

图形界面可运行 `.\.venv\Scripts\python.exe tools\gui.py`。桌面端启动时自动请求 Windows 管理员权限。已获得权限时直接打开，取消授权时退出。独立运行命令行不会主动提权。配置好节点后点击“运行”，程序自动查找游戏并连接。右上角的插头图标可单独连接，命令行可使用 `cw.py connect-game`。点击主窗口的“停止”或“工具 → 停止服务”中断刷取并停止后台服务。关闭界面不会停止服务。

连接 1920×1080 游戏窗口，从无未完成对局的货币战争首页执行：

```powershell
.\.venv\Scripts\python.exe tools\cw.py reroll --until-node 1-3 --min-hp 60 --attempts 10
```

本服务独占本轮操作，使用项目自身的导航、选择、运营和战斗操作推进。节点和血量达标返回现场截图与局势；血量不足或开局不符且尚有次数时放弃重开。`--attempts` 是总局数，默认只尝试一局。用完次数时保留最后一局。无法确认目标、已越过目标或遇到未完成对局时停止。若节点处在选择主角或幕后茶歇的备战入口，交接保留该入口。另一个终端执行 `cw.py stop` 可中断并关闭服务。运行期间请让本服务独占窗口输入。

备战页可用 `cw.py act withdraw` 放弃对局并等待返回首页。完整链路已用保存帧回放，游戏内输入仍待验证，见[放弃当前对局](design/withdraw.md)。

可选 `--character 白露 --quantity 2 --refresh-limit 3`，每局最多刷新商店 3 次并购买 2 个白露；达到数量后继续至目标节点，未达数量则重开。免费和付费刷新均计入上限。`native-reroll` 是相同流程的别名。旧版外部攻略和玩家名参数已移除；词条缺席无法确认和未支持的选择界面会停在现场；完整流程仍待实机验证，详见[原生刷局流程](design/native-reroll.md)。

### 节点式开局筛选

节点式刷局范围截至 1-3 备战。可在「添加下一步」中选择「打到 1-2」或「打到 1-3」，再连接角色、装备判断或保留开局。直接连接「打到 1-3」会自动推进中间关卡。新节点的游戏内衔接待实机验证。

打开图形界面后可编辑并保存节点方案，连接首领词条、奇遇伙伴、投资环境、角色和装备条件及重开、保留终点。“运行”先确认当前页面，在货币战争首页、模式选择或首领信息页运行当前画布；走到重开时继续下一局，直到保留或停止服务。识别不完整或无法衔接时停在现场，整条流程待实机验证。在需要购买的备战阶段添加“刷商店”，选择角色、购买张数和刷新上限，再连接买够与未买够两个出口。没有选择投资环境就要进入备战或重开时，默认选第一项。“工具 → 预览”可逐条切换模拟分支，查看自动步骤和最终停留页面。也可使用 `cw.py opening-check` 校验或演练方案。文件格式和限制见[节点式开局筛选](design/opening-rules.md)。

### 查看识别区域

```powershell
.\.venv\Scripts\python.exe tools\cw.py overlay on
.\.venv\Scripts\python.exe tools\cw.py observe
.\.venv\Scripts\python.exe tools\cw.py status
.\.venv\Scripts\python.exe tools\cw.py overlay off
```

识别操作进行时，识别区域画在前台的目标窗口上。同一帧的区域一起显示，新帧产生标注时替换，操作返回结果或出错时清除。切到其他窗口时隐藏。屏幕截图排除显示层。`status` 中的 `overlay` 表示开关，`overlay_status` 提供当前显示状态、最近一次标注和错误。显示失败时，游戏操作仍按自身结果返回。

## 工作方式

```text
外部 AI / 调用方
      │ CLI 命令与 JSON 结果
      ▼
本机服务 ── MaaFramework ── 游戏窗口
      │
      ├─ 截图、OCR、模板匹配
      ├─ 界面动作与结果核对
      └─ 战斗监测与奖励收集
```

CLI 负责参数和 JSON 输出；常驻服务复用窗口连接及识别资源，并串行执行游戏操作。服务与 CLI 之间使用本机 HTTP 通信；该协议是项目内部接口。

主要代码：

| 路径 | 内容 |
| --- | --- |
| `tools/cw.py` | 命令行入口 |
| `tools/service.py` | 本机服务、窗口连接和操作调度 |
| `tools/gui.py`、`tools/opening_editor.py` | 窗口连接和节点方案编辑界面 |
| `tools/game/` | 槽位坐标、输入和游戏数据 |
| `tools/screens/` | 单界面识别与动作 |
| `tools/flow/` | 跨界面流程 |
| `asset/`、`data/` | 识别素材与游戏数据 |
| `test/` | 自动化测试与保存帧 |

## 开发与测试

```powershell
$env:PYTHONPATH = "$PWD\tools"
.\.venv\Scripts\python.exe -m unittest discover -s test -q
```

测试使用模拟输入，不向真实游戏窗口发送操作。项目正在开发，游戏版本、界面布局和识别素材变化都可能影响结果；设计及验证状态见对应的[设计页](design/README.md)。

## 许可证

本项目代码采用 [MIT License](LICENSE)。游戏画面、角色形象及第三方组件按各自的权利和许可使用。
