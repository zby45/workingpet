# WorkingPet · 会干活的桌面宠物

自然语言驱动的 Windows 桌面自动化桌宠：**听懂指令 → 生成步骤计划 → 预览确认 → 执行并校验 → 失败重规划/回滚 → 可随时停止**。

本目录是去除课程文档、答辩材料、Live2D 示例模型、历史打包产物和一次性调试脚本后的干净源码版，只保留日常运行、演示、测试和打包所需文件。

---

## 1. 快速开始

### 环境要求

- Windows 10 / 11
- Python 3.10 及以上（开发验证使用过 3.10 与 3.13）
- 使用 WPS/Office 自动化时，本机需安装对应办公软件

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### 启动桌宠

```powershell
cd pet_shell
python pet_app.py
```

也可以直接双击 `pet_shell/启动桌宠.bat`。

### 命令行入口

```powershell
python main.py
```

### 沙箱演示

```powershell
$env:WORKPET_FS_MODE = "sandbox"
python run_demo.py
```

该演示会在 `demo_data/` 中重建“桌面 PDF 整理”场景，不操作真实桌面。`run_demo_excel.py` 和 `run_demo_doc.py` 会操作本机 WPS/Office，运行时不要移动鼠标和键盘。

---

## 2. 核心能力

- **规划—确认—执行—校验闭环**：模型或离线规则生成结构化步骤，敏感操作前需要确认，每一步执行后独立校验。
- **41 个注册动作**：文件整理、批量改名、压缩解压、查重清理、Excel/Word 处理、应用启动、剪贴板、截图、系统状态、待办、文本与图片处理、论文检索、火车票查询等。
- **失败恢复**：单步重试、失败后重规划、`BackupJournal` 逆序回滚。
- **协作式停止**：`CancelToken` 在步骤边界、重试等待和可中断等待处响应停止；已完成且不可撤销的副作用保留。
- **安全文件模式**：
  - `real`：默认真实文件系统，自动定位桌面、下载、文档并兼容 OneDrive；系统目录和裸盘根目录硬拦截。
  - `sandbox`：所有文件操作限制在 `demo_data/`，适合测试和课堂演示。
- **分层记忆**：短期对话、长期事实、记忆召回与巩固分离。
- **桌宠交互**：PySide6 透明置顶形象、对话气泡、任务队列、停止按钮、托盘、定时提醒、待办/日程/记忆/片段管理。
- **扩展通道**：本地 Vosk 语音识别、唤醒词、屏幕视觉输入、本地 Web 管理后台、Ollama/OpenAI 兼容模型通道。
- **离线兜底**：未配置模型或模型接口不可用时，文件整理等内置链路仍可通过本地规则运行。

---

## 3. 代码结构

```text
WorkingPet-Clean/
├── main.py                     # 命令行交互入口
├── run_demo.py                 # 文件整理沙箱演示
├── run_demo_excel.py           # Excel 自动化演示
├── run_demo_doc.py             # Word 文档生成演示
├── conftest.py                 # 测试强制 sandbox 模式
├── requirements.txt            # 运行依赖
├── requirements-build.txt      # 打包/构建额外依赖
├── llm_config.example.json      # 模型配置模板
│
├── workingpet/                 # 后端分层包
│   ├── core/                   # 路径、配置、安全、事件、JSON 存储、取消令牌
│   ├── storage/                # 待办、提醒、日程、知识库存储
│   ├── memory/                 # 记忆存储、召回、巩固
│   ├── brain/                  # 路由、规划、Schema、模型 HTTP、Agent 编排
│   ├── execution/              # 动作注册表、执行器、Windows 桌面 API
│   ├── integrations/           # 论文数据源、论文会话、火车票数据
│   ├── channels/               # 语音、唤醒词、视觉输入
│   └── interface/              # CLI 输出与本地 Web 仪表盘
│
├── pet_shell/                  # PySide6 桌宠界面
│   ├── pet_app.py              # 主窗口、任务线程、队列与停止状态机
│   ├── pet_character.py        # 日常角色形象与轻动画
│   ├── emotion.py              # 情绪规则
│   ├── emotion_face.py         # 情绪表情绘制
│   ├── tts.py                  # 语音播报
│   ├── hotkey.py               # 全局快捷键
│   ├── settings_dialog.py      # 模型、语音、快捷键等设置
│   ├── memory_dialog.py        # 记忆查看与纠错
│   ├── schedule_dialog.py      # 日程管理
│   ├── snippet_dialog.py       # 常用指令片段
│   ├── task_history_dialog.py  # 任务历史与重跑
│   ├── assets/pet.png          # 日常桌宠形象
│   └── 启动桌宠.bat
│
├── tests/                      # 30 个回归测试文件
├── scripts/
│   └── run_tests.py            # 子进程方式一键回归
└── packaging/
    ├── WorkingPet.spec         # PyInstaller 配置
    └── build.ps1               # Windows 打包脚本
```

运行时生成的 `agent_data/`、`demo_data/`、日志、模型目录和打包产物均不纳入源码版本管理。

---

## 4. 架构与执行流程

```text
自然语言输入（GUI / CLI / 语音 / Web）
        │
        ▼
channels：STT、唤醒词、视觉输入
        │
        ▼
brain：Router 意图路由 → Planner 结构化规划 → LLM/离线解析 → Agent 编排
        │
        ▼
execution：Runner 逐步执行
        ├─ ACTIONS 注册表查找动作
        ├─ 路径安全检查
        ├─ 执行 + 结果校验 + 重试
        ├─ CancelToken 响应停止
        ├─ 失败重规划
        └─ BackupJournal 记录副作用并逆序回滚
        │
        ▼
storage / memory / integrations：JSON 存储、SQLite 记忆、论文与出行能力
        │
        ▼
pet_shell / CLI / Web：状态、报告、确认与可视化
```

### 注册制动作扩展

新增一个原子能力时，通常只需：

1. 在 `workingpet/execution/actions.py` 实现 `exec_xxx(params)` 和校验函数；
2. 注册到 `ACTIONS`；
3. 在 `workingpet/brain/schema.py` 补充动作名和参数说明；
4. 必要时补充规划提示词、中文展示映射和测试。

规划器、执行器和 Schema 共用同一套动作名称，避免各层动作清单不一致。

---

## 5. 模型配置

复制配置模板：

```powershell
Copy-Item llm_config.example.json llm_config.json
```

填写 OpenAI 兼容接口信息：

```json
{
  "base_url": "https://你的接口地址/api/v3",
  "api_key": "你的 API Key",
  "model": "可用的模型或接入点 ID",
  "fs_mode": "real"
}
```

- `llm_config.json` 已在 `.gitignore` 中，不要把真实 API Key 提交或截图外发。
- 模型不可用、Key 无效或接入点不存在时，系统会降级到离线规则解析。
- 若出现 `InvalidEndpointOrModel.NotFound`，表示模型/接入点 ID 不存在、账号无权限或未开通，需要更换为有效 ID。
- `fs_mode` 也可用环境变量 `WORKPET_FS_MODE=real|sandbox` 临时覆盖，环境变量优先级最高。

---

## 6. 测试

```powershell
$env:WORKPET_FS_MODE = "sandbox"
python scripts\run_tests.py
```

测试以独立子进程运行，避免脚本式测试中的 `sys.exit` 影响 pytest 收集。缺少 PySide6 时，GUI 用例会自动跳过；在安装了 PySide6 的环境中可直接运行：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python tests\test_face.py
python tests\test_pet_character.py
```

---

## 7. 打包

```powershell
python -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

产物位于 `packaging/dist/WorkingPet/`。PyInstaller 配置会收集：

- `workingpet` 全部后端子模块；
- `pet_shell` 平铺 GUI 模块；
- `pet_shell/assets/pet.png`；
- pywinauto、pyautogui、python-docx、openpyxl、Vosk/sounddevice 等延迟导入依赖。

Vosk 模型体积较大，不随源码分发；需要离线语音时，将模型放到 `models/vosk-model-small-cn-0.22/` 后再打包。

---

## 8. 安全边界

- 删除、清空、批量移动/改名、关机等敏感操作需要显式确认。
- `C:\Windows`、`Program Files`、ProgramData、裸盘根目录等系统关键位置由 `workingpet/core/safety.py` 硬拦截。
- 文件移动、重命名、覆盖等副作用写入备份日志；最终失败时尝试逆序恢复。
- 协作式停止不能强杀正在阻塞的 COM 调用、系统对话框或单次网络请求，只能在当前动作返回后的步骤边界生效。
- 本项目仅用于课程学习和本机授权自动化，请勿用于未经许可的操作。
