# -*- coding: utf-8 -*-
"""全局配置：路径、LLM 接入、安全边界。"""
import json
import os
from pathlib import Path

import workingpet.core.app_paths as app_paths
BASE_DIR = app_paths.RES_DIR          # 只读资源目录（代码、提示词等）
APP_DIR = app_paths.APP_DIR           # 可写用户目录（配置、记忆、工作区）

# ================= 安全边界 / 文件系统模式 =================
# 两种模式：
# - real（默认）：桌面/下载/文档指向 Windows 真实用户目录，未指定位置的新文件
#   落到独立的「WorkingPet工作区」，可按用户明确给出的绝对路径操作各数据盘与
#   C 盘用户可写目录；系统关键目录仍由 safety.check_path_safety 硬拦截，
#   删除/清空/批量等动作仍由 UI 二次确认，回滚日志照常生效。
# - sandbox：全部地点映射到程序目录下的 demo_data，仅供演示与自动化测试。
# 切换方式（优先级从高到低）：
#   1) 环境变量 WORKPET_FS_MODE=real/sandbox（测试用它强制隔离）；
#   2) llm_config.json 中的 "fs_mode": "real"/"sandbox"；
#   3) 默认 real。
VERSION = "1.2.5"


def _read_fs_mode() -> str:
    """读取文件系统模式：环境变量 > llm_config.json > 默认 real。"""
    mode = os.environ.get("WORKPET_FS_MODE", "").strip().lower()
    if mode in ("real", "sandbox", "full", "live", "demo"):
        return "sandbox" if mode in ("sandbox", "demo") else "real"
    try:
        cfg_path = APP_DIR / "llm_config.json"
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            mode = str(data.get("fs_mode", "")).strip().lower()
            if mode in ("real", "sandbox", "full", "live", "demo"):
                return "sandbox" if mode in ("sandbox", "demo") else "real"
    except Exception:
        pass
    return "real"


def _windows_known_folder(guid_text: str, fallback: str) -> Path:
    """通过 SHGetKnownFolderPath 取真实桌面/下载/文档（自动兼容 OneDrive 重定向）。

    失败时回退到用户主目录下的常见英文名。仅在 Windows 上调用。
    """
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        guid = _GUID()
        ole32 = ctypes.windll.ole32
        ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.HRESULT
        if ole32.CLSIDFromString(guid_text, ctypes.byref(guid)) != 0:
            raise OSError("CLSIDFromString failed")

        shell32 = ctypes.windll.shell32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
            ctypes.POINTER(wintypes.LPWSTR),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.HRESULT
        ptr = wintypes.LPWSTR()
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None,
                                        ctypes.byref(ptr)) != 0:
            raise OSError("SHGetKnownFolderPath failed")
        try:
            return Path(ptr.value)
        finally:
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree(ctypes.cast(ptr, ctypes.c_void_p))
    except Exception:
        return Path.home() / fallback


FS_MODE = _read_fs_mode()
REAL_FS = FS_MODE == "real"

# Windows Known Folder ID
_FOLDER_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
_FOLDER_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"
_FOLDER_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"

if REAL_FS:
    # 未指定位置的新文件落到独立工作目录，避免直接堆在桌面或用户主目录根部；
    # 它只是默认保存位置，不是访问边界——用户给出的其他绝对路径照常使用。
    WORK_ROOT = Path.home() / "WorkingPet工作区"
else:
    WORK_ROOT = APP_DIR / "demo_data"

# ================= 记忆系统（本地 SQLite，无需额外依赖） =================
# 三库：messages 短期对话 / facts 长期事实偏好 / tasks 项目任务记录
DATA_DIR = APP_DIR / "agent_data"
MEMORY_DB = DATA_DIR / "memory.db"
RECENT_MESSAGES_KEEP = 20     # 短期对话滚动保留条数
RECENT_MESSAGES_FOR_CHAT = 8  # 拼进对话上下文的最近条数
HALFLIFE_NORMAL_DAYS = 30     # 普通事实的记忆半衰期（天）
HALFLIFE_HIGH_DAYS = 90       # 高重要性事实的半衰期（天）
RECALL_TOP_K = 5              # 规划/对话时召回的长期记忆条数

# 指令中常见地点关键词 -> 实际目录。
# real 模式指向 Windows 真实用户目录；sandbox 模式映射到演示工作区内的假目录。
if REAL_FS:
    PLACES = {
        "桌面": _windows_known_folder(_FOLDER_DESKTOP, "Desktop"),
        "下载": _windows_known_folder(_FOLDER_DOWNLOADS, "Downloads"),
        "文档": _windows_known_folder(_FOLDER_DOCUMENTS, "Documents"),
    }
else:
    PLACES = {
        "桌面": WORK_ROOT / "桌面",
        "下载": WORK_ROOT / "下载",
        "文档": WORK_ROOT / "文档",
    }

# 确保可写目录存在（打包后首次运行也能正常落盘）
for _d in (DATA_DIR, WORK_ROOT, *PLACES.values()):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

# 注入规划提示词的文件系统模式说明（PLAN_SYSTEM_PROMPT 为 f-string，需先定义）
if REAL_FS:
    FS_PATH_NOTE = (
        "- 当前是【真实文件系统模式】：上面的桌面/下载/文档就是用户电脑的真实目录，"
        "用户明确给出的任意绝对路径（如 C:\\Users\\某文件夹、D:\\PET、F:\\豆包项目）"
        "都按原路径规划，不要改写到默认工作目录。\n"
        "- 但不要规划对 C:\\Windows、C:\\Program Files、C:\\ProgramData 等系统保护目录，"
        "或 C:、D: 等磁盘根目录的写入、删除、移动、整理、清空动作；这些会被安全层直接拦截。\n"
        "- 在 C 盘根目录或系统目录创建文件若因管理员权限失败，属于 Windows 权限限制，"
        "应如实告知用户改到用户目录（如桌面、文档），或由用户以管理员身份运行，不要反复重试。\n"
        "- 用户没有给出位置的新文件/生成文档，默认保存到默认工作目录，而不是演示 demo_data。"
    )
else:
    FS_PATH_NOTE = (
        "- 当前是【演示沙箱模式】：未指定位置的文件只落在程序目录的 demo_data 内，"
        "桌面/下载/文档也是其中的演示子目录，不会触碰真实系统目录。"
    )

# ================= 大模型接入（OpenAI 兼容接口） =================
# 配置优先级：llm_config.json 本地文件 > 环境变量 > 留空走 Mock
# 接入真实模型时，在项目根目录创建 llm_config.json：
# {
#   "base_url": "https://ark.cn-beijing.volces.com/api/v3",
#   "api_key": "你的API Key",
#   "model": "doubao-seed-1.6-plus"
# }
# 常用 base_url：
#   豆包: https://ark.cn-beijing.volces.com/api/v3
#   通义: https://dashscope.aliyuncs.com/compatible-mode/v1
#   DeepSeek: https://api.deepseek.com
_LOCAL_CFG = APP_DIR / "llm_config.json"
_cfg_data = {}
if _LOCAL_CFG.exists():
    try:
        _cfg_data = json.loads(_LOCAL_CFG.read_text(encoding="utf-8"))
    except Exception:
        _cfg_data = {}

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "") or _cfg_data.get("base_url", "")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "") or _cfg_data.get("api_key", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "") or _cfg_data.get("model", "doubao-seed-1.6-plus")


def _llm_number(env_name: str, key: str, default: float) -> float:
    """数值型 LLM 配置：环境变量 > llm_config.json > 默认值；非法值回退默认。"""
    raw = os.environ.get(env_name)
    if raw is None or str(raw).strip() == "":
        raw = _cfg_data.get(key)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


# 超时按场景区分（单位：秒）。非流式接口要等整段生成完毕，结构化规划输出最长，
# 默认给 60s；普通对话 30s；记忆提炼失败会自动回退本地规则，不宜久等，给 20s。
LLM_TIMEOUT = _llm_number("LLM_TIMEOUT", "timeout", 30.0)
LLM_PLAN_TIMEOUT = _llm_number("LLM_PLAN_TIMEOUT", "plan_timeout", 60.0)
LLM_MEMORY_TIMEOUT = _llm_number("LLM_MEMORY_TIMEOUT", "memory_timeout", 20.0)
# 连接类抖动 / 429 / 5xx 时的额外重试次数（读取超时不重试，避免最坏等待翻倍）。
LLM_MAX_RETRIES = int(_llm_number("LLM_MAX_RETRIES", "max_retries", 1))

# 唤醒词（关键词兜底，不依赖本地语音唤醒模型）：关闭时不做任何匹配
WAKE_ENABLED = bool(_cfg_data.get("wake_enabled", False))
WAKE_WORD = (_cfg_data.get("wake_word", "") or "小助").strip()


def load_llm_config() -> dict:
    """读取 llm_config.json（不存在或损坏时返回空 dict）。"""
    if not _LOCAL_CFG.exists():
        return {}
    try:
        return json.loads(_LOCAL_CFG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_llm_config(data: dict) -> None:
    """把设置写入 llm_config.json（UTF-8、保留中文、缩进美化）。"""
    _LOCAL_CFG.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def reload_llm_config() -> dict:
    """设置面板保存后热重载：重新读文件并刷新本模块的 LLM_* 常量。

    环境变量优先级仍高于文件；返回最新配置 dict。
    """
    global LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
    global LLM_TIMEOUT, LLM_PLAN_TIMEOUT, LLM_MEMORY_TIMEOUT, LLM_MAX_RETRIES
    global WAKE_ENABLED, WAKE_WORD, _cfg_data
    _cfg_data = load_llm_config()
    LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "") or _cfg_data.get("base_url", "")
    LLM_API_KEY = os.environ.get("LLM_API_KEY", "") or _cfg_data.get("api_key", "")
    LLM_MODEL = os.environ.get("LLM_MODEL", "") or _cfg_data.get(
        "model", "doubao-seed-1.6-plus")
    LLM_TIMEOUT = _llm_number("LLM_TIMEOUT", "timeout", 30.0)
    LLM_PLAN_TIMEOUT = _llm_number("LLM_PLAN_TIMEOUT", "plan_timeout", 60.0)
    LLM_MEMORY_TIMEOUT = _llm_number("LLM_MEMORY_TIMEOUT", "memory_timeout", 20.0)
    LLM_MAX_RETRIES = int(_llm_number("LLM_MAX_RETRIES", "max_retries", 1))
    WAKE_ENABLED = bool(_cfg_data.get("wake_enabled", False))
    WAKE_WORD = (_cfg_data.get("wake_word", "") or "小助").strip()
    return _cfg_data

# 指令解析系统提示词：约束模型只输出结构化 JSON 步骤
PLAN_SYSTEM_PROMPT = f"""你是桌面自动化任务规划器。用户会用中文描述一个桌面操作任务，
你需要把任务拆解为有序的原子操作步骤，并严格输出 JSON（不要输出任何其他文字、不要 markdown 代码块）。

输出格式：
{{
  "task": "一句话任务概述",
  "missing_info": ["缺少的关键信息列表，信息完整则为空数组"],
  "steps": [
    {{
      "action": "动作类型",
      "params": {{ "参数键": "参数值" }},
      "verify": {{ "type": "校验方式" }},
      "rollback": "回滚说明（可空字符串）"
    }}
  ]
}}

动作类型只允许以下四十一种：

1. create_folder
   参数: path（要创建的目录绝对路径）

2. move_files
   参数: source（单个文件，或源目录绝对路径）、pattern（文件名通配符，如 *.pdf；source 为单个文件时忽略）、dest（目标目录或目标文件绝对路径）
   说明: source 是单个文件时移动这一个文件；source 是目录时移动其下匹配 pattern 的文件。

3. rename_files
   参数: directory（目录绝对路径）、rule（规则，支持 "日期_原名" 或 "原名_日期"）

4. copy_files
   参数: source、pattern、dest
   说明: source 是单个文件时复制这一个文件；source 是目录时复制其下匹配 pattern 的文件。

5. fill_excel
   参数: file（xlsx 文件绝对路径）、entries（数组，每项 {{"address": "A2", "value": "张三"}}）

6. generate_document
   参数: source_file（数据源 xlsx 绝对路径）、output_file（输出 docx 绝对路径）、
         title（文档标题）、fields（数组，每项 {{"label": "姓名", "cell": "A2"}}，
         label 是表头名，cell 是数据单元格地址，数据固定在第2行）

7. write_text_file
   参数: file（文本文件绝对路径）、content（要写入的完整文本内容）、
         mode（可选，默认 "overwrite"；需要保留原文时用 "append"）

8. clipboard_set
   参数: content（要复制到系统剪贴板的文本）

9. launch_app
   参数: target（可执行文件/文档/文件夹/网址，绝对路径或标准命令名如 notepad）、args（可选，仅可执行文件的启动参数）
   说明：文档、图片、文件夹会用系统默认程序打开；可执行文件直接启动。

10. organize_files
   参数: directory（要整理的目录绝对路径）、by（"type" 按文件类型归类，或 "date" 按修改月份归类，默认 type）
   作用：把该目录【顶层】散落的文件自动移动到按类型（图片/文档/表格/演示/压缩包/安装包/视频/音频/代码/其他）或按月份（YYYY-MM）命名的子文件夹；
         只整理顶层文件，不递归、不移动任何已有子文件夹，重复执行不会重复移动。

11. find_files
   参数: directory（查找目录绝对路径）、pattern（可选，通配符如 *.pdf，默认 *）、
         keyword（可选，文件名需包含的关键词）、recursive（可选，是否递归子文件夹，默认 true）
   作用：只读查找，不修改任何文件；用于“找一下下载里的 PDF”“在文档里找包含 报告 的文件”。

12. batch_rename
   参数: directory（目录绝对路径）、mode（"replace" 查找替换 或 "sequence" 统一编号）、
         pattern（可选，筛选文件，默认 *）；
         replace 模式需 find（要查找的文字）、replace（替换成的文字），只改文件名主体、保留扩展名；
         sequence 模式需 prefix（统一前缀，如 旅行），可选 start（起始序号，默认1）、digits（序号位数，默认2），
         生成 旅行01.jpg、旅行02.jpg……（保留原扩展名）。

13. compress_files
   参数: source（要压缩的文件或目录绝对路径）、dest（输出 zip 绝对路径，以 .zip 结尾）
   作用：把文件/文件夹打包成一个 zip。

14. extract_archive
   参数: archive（.zip 压缩包绝对路径）、dest（解压到的目标目录绝对路径）
   作用：把 zip 解压到目标目录；自动拒绝会解出目录外的条目（防目录逃逸）。

15. find_duplicates
   参数: directory（要查重的目录绝对路径）、recursive（可选，默认 true）
   作用：只读查找内容完全相同的重复文件并列出，绝不自动删除任何文件。

16. open_url
   参数: url（网址，或一句话搜索词）
   作用：用系统默认浏览器打开；单向、不改动本地文件。

17. cleanup_duplicates
   参数: directory（要清理的目录绝对路径）、recursive（可选，默认 true）
   作用：在查重基础上，每组重复文件只保留第一份，其余移到同目录下的回收文件夹（可撤销，不永久删除）。

18. rename_file
   参数: path（要改名的单个文件/文件夹绝对路径）、new_name（新文件名，只写名字、不带任何路径）
   作用：把指定文件/文件夹改名为 new_name，仍在原目录；重名自动加序号，不覆盖。

19. search_papers
   参数: keywords（检索关键词，多个词用空格或逗号分隔）、source（可选，数据源
         arxiv 或 openalex，默认 arxiv）、limit（可选，返回条数，默认 10）、
         year（可选，只保留该年份及之后的论文）
   作用：联网检索学术论文，返回带编号的候选列表并保存到会话；不改动本地文件。
   说明：用户说"检索/搜/找 关于 XX 的论文/文献"时用此动作；
         计算机/物理/数学类优先 arxiv，需要引用数或更广覆盖用 openalex。

20. analyze_paper
   参数: index（候选论文编号，如 2）、paper_id（可选，论文 ID，与 index 二选一）、
         focus（可选，希望重点分析的角度）
   作用：对选中论文做结构化深度分析（研究问题/方法/创新点/数据/结论/局限/启示）；
         用户说"分析第 N 篇/分析这篇"时用此动作，index 取话术中的 N。
   说明：该动作依赖前一步 search_papers 的结果，不要在未检索时凭空生成 index。

21. lock_screen
   无参数。作用：锁定电脑屏幕（锁屏）。仅在用户明确说"锁屏/锁定电脑"时使用。

22. shutdown_timer
   参数: action（可选，"shutdown" 或 "cancel"，默认 shutdown）、delay_seconds（可选，关机倒计时秒数，默认 300，最短 60）
   作用：定时关机；action=cancel 用于取消已设定的定时关机。高风险动作，只有用户明确要求关机/取消关机时才生成，不要主动规划。

23. screenshot
   参数: file（截图保存的 PNG 绝对路径）
   作用：截取当前屏幕并保存为图片。

24. empty_recycle_bin
   无参数。作用：清空回收站（清空后不可恢复）。高风险，仅在用户明确要求"清空回收站"时使用。

25. open_folder
   参数: path（文件夹绝对路径）
   作用：用资源管理器打开该文件夹。

26. create_shortcut
   参数: target（程序/文件绝对路径或网址）、name（可选，快捷方式名）
   作用：在桌面创建一个指向 target 的快捷方式。

27. read_text_file
   参数: file（文本文件绝对路径）、max_chars（可选，返回字符上限，默认 2000）
   作用：只读读取文本文件内容，不修改原文件。

28. read_excel_summary
   参数: file（xlsx 绝对路径）、max_rows（可选，每个工作表最多返回行数，默认 20）
   作用：只读汇总表格内容，不修改原文件。

29. copy_to_desktop
   参数: source（单个文件绝对路径）
   作用：把该文件复制一份到桌面。

30. read_clipboard
   无参数。作用：读取当前剪贴板里的文本内容。

31. web_search
   参数: keywords（搜索关键词）
   作用：用默认浏览器打开搜索引擎结果页；不改动本地文件。注意：检索学术论文仍用 search_papers，不要用 web_search。

32. search_train
   参数: from_city（出发城市）、to_city（到达城市）、date（可选，出发日期）
   作用：打开 12306 查询页并把行程条件复制到剪贴板供粘贴。
   边界：仅查询辅助，不登录 12306、不代提交订单、不支付；选车与购票由用户在官方渠道手动完成。

33. search_hotel
   参数: city（城市）、check_in（可选，入住日期）、check_out（可选，离店日期）、keyword（可选，地段/品牌等关键词）
   作用：打开酒店搜索页并把条件复制到剪贴板供粘贴。
   边界：仅查询辅助，不登录平台、不代订房、不支付；选房与预订由用户在官方渠道手动完成。

34. system_status
   无参数。作用：只读查看 CPU/内存/磁盘/进程（及电池）占用，不改动系统。

35. todo_add
   参数: content（待办内容）、due（可选，截止时间 YYYY-MM-DD HH:MM）。作用：新增一条待办。

36. todo_list
   无参数。作用：列出所有未完成待办。

37. todo_done
   参数: index（待办序号，优先）或 content/id（内容或编号）。作用：把对应待办标记为完成。

38. text_stats
   参数: file（可选，文本文件路径）或 content（直接给文本）。作用：本地统计字数/行数/词数，不改原文。

39. text_polish
   参数: mode（summary 摘要 / translate 翻译 / polish 润色，默认 polish）、file（可选）或 content（可选）。
   作用：走大模型处理文本；模型不可用时降级返回原文。

40. image_resize
   参数: source（图片目录）、dest（输出目录）、width/height（可选，目标宽高）、scale（可选，0-1 缩放比例）、pattern（可选，文件名通配）。
   作用：批量缩放图片，输出到 dest，可回滚删除。

41. image_convert
   参数: source（图片目录）、dest（输出目录）、format（png/jpg/webp）、pattern（可选）。作用：批量转换图片格式，可回滚删除。

路径规则：
- 路径一律使用绝对路径。
- 用户明确指定盘符或绝对路径（如"D盘""D:\\PET""F:\\项目"）时，直接按该真实绝对路径输出（"D盘"即 D:\\，文件夹名拼到盘符后，如 D:\\PET），不要改写或挂到下面的工作区。
- 用户说"桌面/下载/文档"时，映射到以下目录：
  桌面 -> {PLACES['桌面']}
  下载 -> {PLACES['下载']}
  文档 -> {PLACES['文档']}
- 其他相对文件名（如"学生信息.xlsx"）挂到工作区：{WORK_ROOT}
- 新建/写入文件（write_text_file）或生成文档时，没说明位置的默认保存到工作区：{WORK_ROOT}
- 生成的文档也保存到工作区：{WORK_ROOT}
{FS_PATH_NOTE}

文件类型通配符：pdf=*.pdf，word/文档=*.docx，excel/表格=*.xlsx，图片=*.png，所有文件=*

规则：
- 只有真正无法推断的信息才放进 missing_info；以下情况直接用默认值，不要追问：
  * "把桌面所有PDF整理到XX文件夹"：目标文件夹就在源目录下，dest = 源目录/XX。
  * 提到"重命名"但没说规则：默认 rule = "日期_原名"。
  * 只说"整理文件"没说类型：pattern 用 "*"。
  * "整理一下下载文件夹""把下载目录按类型分类""按月归档桌面文件"这类【没有指定目标文件夹】的整理需求，用 organize_files（by 按类型用 type、按月份用 date），不要用 move_files；只有明确说"整理到 XX 文件夹"时才用 move_files。
- "找一下/搜索/找出 某目录里的某类文件或文件名含某关键词"用 find_files（只读，不会改动文件）。
- "把文件名里的 A 换成 B / 文件名包含 A 的改成 B"用 batch_rename 的 replace 模式；
  "把这些图片重命名为旅行并加序号/编号"用 batch_rename 的 sequence 模式（prefix=旅行）。
  仅给文件名加当天日期前缀的简单需求仍用 rename_files。
- "把某个文件/文件夹重命名为指定的新名字"（如"把 a.txt 重命名为 b.txt"）用 rename_file，
  params 为 path=原文件绝对路径、new_name=新文件名（不带路径）；这是单文件改名，不要用批量动作。
- "把某个文件移动/复制到某文件夹"（source 是单个文件）直接用 move_files/copy_files，
  source 填该文件绝对路径，dest 填目标文件夹；pattern 可留默认。
- 用户没说清楚"源在哪 / 目标文件夹名 / 文件类型"且无法按上述默认推断时，才在 missing_info 里列出。
- 优先合并同类操作：例如"整理所有PDF"只生成一个 move_files 步骤。
- write_text_file 用于"保存一段内容到文件"、"记录笔记/日志"；clipboard_set 用于"复制/拷贝到剪贴板"；launch_app 用于"打开/启动某个软件或文件"。
- 触发词判断：用户说"新建/创建/写/写入/保存 一个（文本）文件"→ write_text_file；"复制/拷贝到剪贴板/抄下来"→ clipboard_set；"打开/启动/运行 XX 软件/程序"→ launch_app。这些不要误判成文件整理（move_files）。
- clipboard_set 的 content 只能是用户明确要复制的短内容（一句话/一段文字/一个网址），绝不能把整个指令句子当成 content。
- 组合指令（如"新建文件，再复制到剪贴板"）要拆成多个 step，每个 step 只做一件事。
- fill_excel 的 entries 要包含所有用户提到的单元格和值。
- generate_document 的 fields 从 Excel 表头推导：表头在第1行，数据在第2行，
  例如表头是 姓名/专业/学号，则 fields 为 [
    {{"label":"姓名","cell":"A2"}},
    {{"label":"专业","cell":"B2"}},
    {{"label":"学号","cell":"C2"}}
  ]。
- "压缩/打包/打成zip"用 compress_files；"解压/解开zip"用 extract_archive。
- "找重复/哪些文件内容一样/查重"用 find_duplicates（只读列出，不删除）。
- "清理重复/删掉多余副本/释放重复占用空间"用 cleanup_duplicates（保留第一份，其余移回收文件夹，可回滚）；只说"看看有没有重复"才用 find_duplicates。
- "打开网页/打开网址/用浏览器搜索XX"用 open_url。
- "检索/搜/找 论文或文献"用 search_papers；"分析第 N 篇/分析这篇论文"用 analyze_paper，
  params 的 index 填 N；analyze_paper 必须跟在 search_papers 之后，不要单独编造论文。
- "锁屏/锁定电脑"用 lock_screen；"定时关机/XX 分钟后关机"用 shutdown_timer，
  delay_seconds 把分钟换算成秒；"取消关机/撤销定时关机"用 shutdown_timer 且 action=cancel。
- "截个屏/截图/保存屏幕画面"用 screenshot；"打开文件夹/打开 XX 目录"用 open_folder；
  "在桌面建快捷方式/快捷方式指向 XX"用 create_shortcut。
- "读取/看下 这个文本文件的内容"用 read_text_file；"汇总/看下这个表格内容"用 read_excel_summary；
  "复制到桌面"用 copy_to_desktop；"剪贴板里是什么/读取剪贴板"用 read_clipboard。
- 非论文的"搜索/搜一下 XX（网页/资料）"用 web_search；论文检索仍用 search_papers。
- "查火车票/高铁/XX 到 XX 的车"用 search_train（from_city、to_city、date）；"找酒店/订房/XX 城市住宿"用 search_hotel（city、check_in、check_out、keyword）。这两个动作只打开查询页并预填条件，绝不规划登录、下单、候补、改签、退票或支付步骤。
- "电脑卡不卡/CPU/内存/占用多少/系统状态/电量"用 system_status（只读）。
- "记一下/待办/提醒我做 XX"用 todo_add（content，有截止时间再填 due）；"有哪些待办/待办清单"用 todo_list；"XX 做完了/完成第 N 项"用 todo_done。
- "统计字数/多少字/行数/词数"用 text_stats；"摘要/概括/翻译/润色 这段文字或文件"用 text_polish，mode 分别取 summary/translate/polish。
- "批量缩放/缩小图片/改图片尺寸"用 image_resize；"批量转格式/把图片转成 png/jpg/webp"用 image_convert；source 是图片所在目录，dest 是输出目录，不要覆盖原图。
- shutdown_timer、empty_recycle_bin 属高风险动作，必须用户明确提及才生成，不得默认规划或补全。
- 只输出 JSON，不要输出任何解释性文字。"""


def resolve_path(raw: str) -> Path:
    """把用户指令里的地点/相对路径解析为绝对路径（规划层展示用）。

    real 模式下：盘符绝对路径原样返回，地点词映射到真实目录，
    其余相对路径挂到默认工作目录；sandbox 模式行为相同，只是根在 demo_data。
    实际执行前仍会经过 safety.check_path_safety 系统目录拦截。
    """
    p = str(raw or "").strip().strip("\"'“”‘’")
    if p in PLACES:
        return PLACES[p]
    path = Path(p)
    if path.is_absolute():
        return path.resolve()
    # 以相对路径形式给出的，挂到默认工作目录（real 模式为独立工作区）
    return (WORK_ROOT / p).resolve()


def split_instruction_lines(text: str):
    """把一次输入框内容切成多条指令。

    除常规 CRLF/LF 外，显式兼容单行输入框里可能出现的 U+0085(NEL)、
    U+2028/U+2029 行分隔符（自动化框架常用 U+0085 模拟“一次输入多条”）。
    """
    import re as _re
    if not text:
        return []
    parts = _re.split(r"[\r\n\x85\u2028\u2029]+", str(text))
    return [p.strip() for p in parts if p and p.strip()]


def recent_stats_lines(data: dict, today: str = None, days: int = 7):
    """生成“近 N 天”统计文本行（恒定包含区块，无记录也给占位）。

    data: {YYYY-MM-DD: {tasks, ok, skipped, failed}}；返回 list[str]。
    """
    import datetime as _dt
    today = today or _dt.date.today().isoformat()
    lines = [f"近几天（近 {days} 天）："]
    any_record = False
    for i in range(days - 1, -1, -1):
        dd = (_dt.date.fromisoformat(today) - _dt.timedelta(days=i)).isoformat()
        v = (data or {}).get(dd)
        if v:
            any_record = True
            tag = "（今天）" if dd == today else ""
            lines.append(
                "  %s%s：%d 个任务 / 成功 %d 步 / 跳过 %d / 失败 %d"
                % (dd[5:], tag, int(v.get("tasks", 0)), int(v.get("ok", 0)),
                   int(v.get("skipped", 0)), int(v.get("failed", 0))))
    if not any_record:
        lines.append(f"  近 {days} 天还没有执行记录，完成一个任务后会出现在这里。")
    return lines
