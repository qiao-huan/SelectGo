<div align="center">

# 选即 · SelectGo

**选中即用 —— 在任意应用里选中文字，翻译、问答就在指针下。**

[![Release](https://img.shields.io/github/v/release/qiao-huan/SelectGo?style=flat-square&label=release)](https://github.com/qiao-huan/SelectGo/releases)
[![Downloads](https://img.shields.io/github/downloads/qiao-huan/SelectGo/total?style=flat-square)](https://github.com/qiao-huan/SelectGo/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4?style=flat-square&logo=windows&logoColor=white)](#系统要求)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)

[功能特性](#功能特性) · [安装](#安装) · [快速上手](#快速上手) · [自动更新](#自动更新) · [配置](#配置) · [从源码运行与打包](#从源码运行与打包) · [版本历史](#版本历史)

</div>

---

## 简介

**选即 / SelectGo** 是一款常驻系统托盘的 Windows 划词 AI 助手。在浏览器、Word、PDF 阅读器、聊天窗口等任意应用里，用鼠标**拖选**文字，或**双击选词 / 三击选段**，松开鼠标后一个轻量的悬浮工具条会出现在指针位置：

- **学术翻译**：流式返回译文，自动按语义分段、关键词加粗，并提供可悬浮联动的左侧「原文栏」；
- **问一问**：对选中内容进行讲解，并可在结果下方继续多轮追问；
- **复制**：一键把选中文字复制到剪贴板；
- 所有请求都走 **OpenAI Chat Completions 兼容协议**，兼容 DeepSeek、OpenAI、通义千问、智谱 GLM、Kimi、硅基流动、Ollama 本地模型等，支持多套 API 按功能分配。

> 前身为「划译 / HuaYi」（v1.0.0–v1.8.0）；v2.0.0 起更名为「选即 / SelectGo」，旧版配置可自动迁移。

![结果浮窗与原文栏](docs/screenshots/result.png)

## 界面预览

| 悬浮按钮条 | 多轮追问 |
| --- | --- |
| ![悬浮按钮条](docs/screenshots/toolbar.png) | ![多轮追问](docs/screenshots/result-qa.png) |

| 设置 · 通用 | 设置 · 模型 API |
| --- | --- |
| ![设置通用](docs/screenshots/settings-general.png) | ![设置模型 API](docs/screenshots/settings-api.png) |

| 不翻译词 · 规则预览 | 不翻译词 · 标注法 |
| --- | --- |
| ![不翻译词](docs/screenshots/settings-rules-preview.png) | ![标注法](docs/screenshots/settings-rules-annotate-preview.png) |

---

## 功能特性

### 划词与悬浮工具条

- **三种触发方式**：拖选、**双击选词**、**三击选段**；普通单击不会误触。
- **指针对齐**：工具条弹出时「学术翻译」按钮中心正好位于鼠标松开处，无需移动鼠标即可点击。
- **可拖动**：按住左侧「译」字 Logo 可拖动工具条，松手后新位置成为结果窗锚点。
- **自动淡出**：默认 3 秒无操作自动淡出消失，可在设置中调为 0–30 秒（0 = 不自动消失）；拖动或点击按钮不会误触发。
- **复制按钮**：工具条最右侧提供「复制」，只复制选中文字，不发起模型请求。
- **不抢焦点**：工具条不激活窗口，不打断原应用的选区与焦点；在工具条外点击即收起。
- **截图软件友好**：检测到 Snipaste、PixPin、系统截图、QQ/微信截图等选区浮层时自动跳过划词，不会模拟 Ctrl+C 打断截图区域选择。

### 结果浮窗

- **流式输出**：SSE 逐段渲染，长文本窗口平滑增长，不抖动。
- **左侧原文栏**：鼠标悬浮在译文任一句上，左侧浮现对应原文句与句序，并将与悬浮词对应的原文单词加粗下划线。
- **阅读字体**：译文正文西文使用 Times New Roman、中文使用微软雅黑，流式输出与悬浮原文栏字体一致。
- **钉住置顶**：右上角图钉点亮后，点击窗外不关闭并保持置顶；默认点击窗外淡出消失。
- **可拖动**：按住标题栏拖动；窗口位置在流式增长时保持稳定。
- **多轮追问**：结果下方输入框支持连续提问，自动携带原文、首轮结果与历史问答。
- **按语义分段 / 关键词加粗**：自动按句与语义转折词分段；术语表、技术缩写、连字符术语、snake_case 等自动加粗，可独立开关。
- **不抢焦点**：结果展示、流式输出都不抢占前台焦点；只有点击追问输入框时才临时激活键盘输入。

### 不翻译词保护

提供两种可切换的实现方式（共用同一套规则）：

| | 屏蔽词方法（默认） | 标注法 |
| --- | --- | --- |
| 发给模型前 | 命中词替换为 `[[K0]]`、`[[K1]]` 等占位符 | 命中词用方括号框住：`[LLM]`、`[out-of-order]` |
| 提示词 | 自动追加占位符保留规则 | 自动追加“方括号内不翻译、去掉标注括号”规则 |
| 模型返回后 | 占位符还原为原词 | 去掉标注方括号，保留原有 `[1]`、`arr[0]`、`[text](url)` |
| 特点 | 不依赖模型遵循指令，最稳妥 | 内容更接近原文，效果取决于模型遵循度 |

内置规则与术语表：

- 非句首的大写词（如 `Intel`、`LLM`）；
- 含连字符 `-` 的词（如 `out-of-order`、`fine-grained`）；
- 可编辑的 15 词计算机体系结构术语表（token、decode、prefill、fork、LLM、embedding、agent、agentic、trace、harness、hypervisor、guest、host、enclave、prompt），支持常见词形变化；
- 自定义正则规则（多条、可启用/停用、即时预览命中情况）。

> 受保护词始终在内部正确还原/清理，结果窗底部不再显示“已保护 X 处”等统计标注。

### 多套模型 API 与翻译上下文

- 可保存多套 API 配置（名称、地址、密钥、模型、超时），选择一套当前启用；「学术翻译」与「问一问 / 多轮问答」可分别绑定不同配置。
- 翻译自动附带最近 N 次成功翻译记录（原文 + 译文，默认 3 条，可设 0–20）作为参考上下文，保持术语与语气一致；问一问与追问不读写上下文。
- 使用进程级共享 `requests.Session` 连接池（HTTP keep-alive），复用 TCP/TLS 长连接，降低后续请求端到端延迟。

### 自动更新

- 启动后后台检查 GitHub Releases 最新版本，发现新版本自动下载安装包，校验大小与 SHA-256。
- 下载完成后托盘通知提示，托盘右键菜单出现「安装更新 vX.Y.Z 并重启」，点击后静默安装并自动重启。
- 可在「设置 → 通用 → 自动检查并下载更新」关闭自动检查；托盘菜单「检查更新」或「设置 → 关于 → 检查更新」可随时手动检查。

---

## 安装

### 方式一：安装版（推荐）

1. 前往 [Releases](https://github.com/qiao-huan/SelectGo/releases/latest) 下载 `SelectGo-Setup-x.y.z.exe`。
2. 双击运行安装程序（**无需管理员权限**），程序会安装到 `%LOCALAPPDATA%\Programs\SelectGo`，并创建开始菜单快捷方式（可勾选创建桌面快捷方式）。
3. 安装完成后可勾选启动，之后会自动检查更新。
4. 卸载：Windows「设置 → 应用」中找到「选即 SelectGo」卸载，或开始菜单中的卸载快捷方式。

### 方式二：便携版

1. 下载 `SelectGo-vx.y.z-win64-portable.zip` 并解压。
2. 双击其中的 `SelectGo.exe` 即可运行，无需安装。

> **从旧版升级**：v2.0.0 的单实例名已改为 `SelectGo`，与旧版「划译 / HuaYi」互不识别。启动新版前请先从旧版托盘退出。新版首次启动会自动读取旧配置 `%APPDATA%\HuaYi\config.json`，保存后迁移到 `%APPDATA%\SelectGo\config.json`；同时会清理旧版 `HuaYi` 开机启动项。

### 系统要求

- Windows 10 1809+ / Windows 11（64 位）
- 需要自备可用的模型 API Key（本地 Ollama 可留空）
- 便携版与安装版均无需单独安装 Python

---

## 快速上手

1. **启动**：通过开始菜单/桌面快捷方式或 `SelectGo.exe` 启动，默认静默驻留系统托盘（不弹窗）。
2. **配置模型**：右键托盘图标 →「打开设置」→「模型 API」，填写 API 地址、Key、模型名，点击「测试连接」，再点右下角「保存并应用」。
3. **划词翻译**：在任意应用里拖选文字（或双击选词/三击选段），松开鼠标后出现工具条：
   - 点击「学术翻译」→ 左侧原文栏 + 右侧流式译文；
   - 点击「问一问」→ 讲解内容，可在下方继续追问；
   - 点击「复制」→ 复制选中文字到剪贴板。
4. **阅读辅助**：把鼠标悬浮在译文句子上，左侧原文栏显示对应原文句并对齐单词加下划线；按住标题栏可拖动结果窗，右上角图钉可钉住置顶。
5. **托盘菜单**：左键单击弹出菜单，右键也可打开菜单，双击直接打开设置；菜单包含「打开设置 / 检查更新 / 安装更新（如有）/ 暂停划词 / 退出选即」。

### 快捷操作一览

| 操作 | 效果 |
| --- | --- |
| 拖选后点击「学术翻译」/「问一问」 | 发起翻译或问答请求 |
| 拖选后点击「复制」 | 复制选中文字，不发起请求 |
| 双击选中词语 / 三击选中段落 | 与拖选一样弹出工具条（资源管理器与截图浮层中不触发） |
| 按住工具条左侧「译」图标 | 拖动工具条 |
| 按住结果窗标题栏 | 拖动结果窗 |
| 点击结果窗右上角图钉 | 钉住置顶 / 取消钉住 |
| 点击结果窗外 | 未钉住时淡出关闭并取消请求（滚轮不会误关） |
| 点击追问输入框 | 激活键盘输入，Enter 或「发送」继续提问 |

---

## 配置

### 设置页面

| 页面 | 内容 |
| --- | --- |
| **通用** | 启用划词、开机静默自启、自动检查并下载更新、最大选中长度、工具条自动消失秒数、翻译上下文记录数、功能开关、译文分段/加粗开关 |
| **模型 API** | 多套配置新增/编辑/启用/删除（编辑区按需展开、可收起），按功能分配（学术翻译 vs 问一问/多轮问答），服务预设与测试连接 |
| **提示词** | 学术翻译与问一问的独立提示词模板，支持 `{target_language}` 与 `{{selection}}` |
| **不翻译词** | 屏蔽词方法 / 标注法切换，内置大写词/连字符/术语表规则与自定义正则、即时预览；详细说明集中在标题旁的 `!` 感叹号悬停提示中 |
| **关于** | 版本信息、检查更新、配置目录与隐私说明 |

所有下拉框均忽略鼠标滚轮，避免滚动设置页时误改选项。

### 提示词模板

学术翻译默认提示词（计算机体系结构领域）：

```text
# Role
你是计算机体系结构专业的翻译专家，擅长将用户选中的文本翻译成{target_language}。

# Rules
- 翻译过程中尽量避免长难句、复合句，拆分为符合{target_language}表达习惯的短句。
- 不要有翻译腔，不要使用生僻、晦涩的词汇；专业术语按领域惯例处理。
- 忠实传达原意，不扩写、不漏译；如果原文已经是{target_language}，只需做必要的通顺润色。
- 原文中形如 [[K数字]] 的标记是受保护内容的占位符，必须原样保留在译文中，不要翻译、改写或删除。

# Output Format
1. 直接输出翻译结果，无需寒暄、解释、前缀或后缀。
2. 无需进行术语说明。
3. 保留原文的段落、换行、列表与 Markdown 等格式。

# User Input
{{selection}}
```

### 开放式接口配置

- 兼容 OpenAI Chat Completions 协议：Base URL 可填到 `/v1` 或完整 `/chat/completions`，未带路径时自动补全 `/v1/chat/completions`。
- 请求头使用 `Authorization: Bearer <key>`；本地 `localhost / 127.0.0.1` 可留空密钥。
- 内置预设：DeepSeek、OpenAI、通义千问、智谱 GLM、Kimi、硅基流动、Ollama 本地。
- 请求体只发送 `model`、`messages`、`stream`；流式响应中的 `reasoning_content` 会被忽略，只拼接正文 `content`。

### 配置文件

- 路径：`%APPDATA%\SelectGo\config.json`（可用环境变量 `SELECTGO_CONFIG_DIR` 覆盖目录）。
- 写入采用原子替换；损坏文件自动隔离为 `config.corrupt-*.json` 并恢复默认。
- 旧版路径：`%APPDATA%\HuaYi\config.json`（首次自动读取，下次保存后迁移）。
- 测试/多开可使用 `SELECTGO_INSTANCE_SUFFIX` 隔离单实例名；`SELECTGO_DISABLE_UPDATE_CHECK=1` 可禁用自动更新检查。
- 更新下载目录：`%LOCALAPPDATA%\SelectGo\updates`。

---

## 从源码运行与打包

### 环境要求

- Windows 10 1809+ / Windows 11（64 位）
- Python 3.10+（开发使用 3.13）

### 运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python main.py              # 静默启动到托盘
python main.py --settings   # 启动后打开设置
```

### 测试

```powershell
pip install -r requirements-dev.txt
pytest -q
```

### 打包

打包需要 [Inno Setup 6](https://jrsoftware.org/isinfo.php)（`ISCC.exe`）用于生成安装版；如果安装在默认路径或设置了 `ISCC` 环境变量，脚本会自动找到。

```powershell
python scripts/build.py
```

产物（`dist/` 仅保留最新版本）：

- `dist/SelectGo/SelectGo.exe`：目录版可执行文件
- `dist/SelectGo-v<版本>-win64-portable.zip`：便携版
- `dist/SelectGo-Setup-<版本>.exe`：安装版（Inno Setup，用户级安装，无需管理员权限）

### 发布 GitHub Releases

```text
python scripts/publish_releases.py --dry-run
set GITHUB_TOKEN=github_pat_xxx
python scripts/publish_releases.py
```

- 各版本 Release 说明：`docs/releases/vX.Y.Z.md`
- 会自动创建/更新 Release 并上传便携包与安装包；`publish_releases.py` 也支持读取 `%USERPROFILE%\.selectgo\github_token`。

### 命令行参数

| 参数 | 说明 |
| --- | --- |
| `--settings` | 启动后立即打开设置窗口 |
| `--silent` | 静默启动：只驻留托盘（开机自启使用） |
| `--diagnose REPORT.json` | 生成环境自检报告后退出 |
| `--version` | 输出版本号后退出 |

---

## 项目结构

```text
.
├─ main.py                     # 源码启动入口
├─ SelectGo.spec               # PyInstaller 配置（onedir）
├─ installer/
│  └─ SelectGo.iss             # Inno Setup 安装版脚本
├─ assets/                     # 图标与版本资源
├─ docs/
│  ├─ screenshots/             # README 截图
│  └─ releases/                # 各版本 Release 说明
├─ scripts/
│  ├─ build.py                 # 打包（PyInstaller + ZIP + 安装包）
│  ├─ make_screenshots.py      # 重新生成截图
│  └─ publish_releases.py      # 发布 GitHub Releases
├─ selectgo/
│  ├─ app.py                   # QApplication、单实例、静默启动、自启
│  ├─ controller.py            # 划词流程、多轮任务、设置、托盘、自动更新
│  ├─ config.py                # 配置模型与持久化/迁移
│  ├─ features.py              # 功能注册、提示词模板与上下文拼装
│  ├─ formatting.py            # 语义分段、关键词加粗、句级对齐辅助
│  ├─ masking.py               # 不翻译词规则、占位符/标注保护
│  ├─ llm.py                   # OpenAI 兼容客户端（keep-alive + SSE）
│  ├─ updater.py               # 自动更新（检查/下载/校验/静默安装重启）
│  ├─ diagnostics.py           # --diagnose 自检
│  ├─ win/                     # 鼠标钩子、UIA、剪贴板、取词、Win32 工具
│  └─ ui/                      # 工具条、结果窗、设置窗、主题与控件
└─ tests/                      # 自动化测试（pytest）
```

---

## 常见问题与已知限制

- **仅支持 Windows 10 1809+ / Windows 11（64 位）**，依赖 Win32 API 与 UI Automation。
- **需要自备大模型 API Key**；软件不内置任何密钥或免费额度。
- **仅兼容 OpenAI Chat Completions 协议**；Anthropic Messages、Gemini 原生 API 等需通过兼容网关转换。
- **划词触发方式**：拖选、双击选词、三击选段；不包含双击标题栏等系统操作，资源管理器（explorer.exe）中的双击不会触发。键盘 Shift+方向键选区不在支持范围内。
- **截图软件兼容**：内置识别 Snipaste、PixPin、系统截图、FastStone、ShareX 等进程，以及“无边框 + 置顶 + 分层 + 铺满屏幕”的通用浮层；极少数使用普通窗口框选的截图工具可能无法识别，可临时在托盘菜单「暂停划词」。
- **原文栏对齐为启发式近似**：原文与译文按句序对应（句数不一致时按比例映射），悬浮词对应的原文单词按句内相对位置选取，跨语言语序差异较大时可能指向邻近词，仅作阅读定位辅助。
- **不翻译词的遵循度取决于所选模型**：屏蔽词方法不额外依赖模型；标注法依赖模型遵循方括号规则。
- **管理员窗口**：UIPI 会阻止普通权限程序向管理员窗口挂钩或注入输入；需要在管理员程序中划词时，请以管理员身份运行。
- **自动更新**：仅适用于打包后的安装版/便携版；源码运行只检查不安装；下载需访问 GitHub Releases，受网络环境限制时可能失败，可手动前往 Releases 下载安装。
- **API Key 明文存储**在本机配置文件中；请自行注意文件访问权限。未做代码签名，首次运行可能触发 SmartScreen 提示。
- **翻译上下文**仅保存在本次运行内存中，重启后清空；每条截断到 1200 字。

---

## 版本历史

- 当前版本：**v2.1.2**
- 全部版本 Release：[Releases](https://github.com/qiao-huan/SelectGo/releases)
- 各版本变更说明：[docs/releases](docs/releases)

| 版本 | 亮点 |
| --- | --- |
| v2.1.2 | 模型 API 编辑区按需展开、移除多余提示；不翻译词页精简说明为感叹号提示；译文采用 Times New Roman + 微软雅黑 |
| v2.1.1 | 自动更新支持 GitHub API 限流回退（Releases 跳转解析） |
| v2.1.0 | 工具条复制按钮、双击选词/三击选段、安装版、自动更新、README 改版 |
| v2.0.0 | 更名「选即 / SelectGo」，配置平滑迁移 |
| v1.8.0 | 修复与 Snipaste 等截图工具冲突 |
| v1.7.0 | 精简界面（移除底部按钮、顶栏移动图标与多余说明文字） |
| v1.6.0 | 结果窗左侧原文栏、句级悬浮对齐与单词下划线 |
| v1.5.0 | HTTP 长连接 keep-alive、按钮条拖动与自动淡出 |
| v1.4.0 | 钉住置顶、淡出消失、平滑增长、翻译上下文、禁用下拉框滚轮 |
| v1.3.0 | 不翻译词「标注法」 |
| v1.2.0 | 按钮条对齐鼠标、多轮追问、多套 API、开机静默自启 |
| v1.1.0 | 体系结构专家提示词、内置保护规则与术语表 |
| v1.0.0 | 首个公开版本 |

---

<div align="center">

**选即 SelectGo** · 选中即用

[报告问题](https://github.com/qiao-huan/SelectGo/issues) · [查看 Releases](https://github.com/qiao-huan/SelectGo/releases)

</div>
