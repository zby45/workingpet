# -*- coding: utf-8 -*-
"""LLM 客户端：双模式设计。

- 真实模式：通过 OpenAI 兼容接口调用豆包/通义等模型（需配置 API Key）。
- Mock 模式：内置中文规则解析器，无需任何 API Key 即可离线演示完整流程。

MVP-1 演示默认走 Mock 模式，方便在无 Key 环境下跑通；接入真实模型只需填 config。
"""
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import workingpet.core.config as config
from workingpet.brain.llm_http import chat_completions
from workingpet.brain.schema import load_plan

# 内置默认人设：设置面板 persona 留空时使用，可在界面修改后覆盖。
DEFAULT_PERSONA = (
    "你是一个常驻桌面的 AI 助手，名叫小助。用简洁、自然的中文回答用户，"
    "一般不超过两句话。你可以帮用户整理文件、填写 WPS 表格、生成文档，"
    "需要操作电脑时会先给出执行计划请用户确认。")

# 文件类型关键词 -> 通配符（具体类型在前，通用词在后；匹配大小写不敏感）
EXT_MAP = {
    "pdf": "*.pdf",
    "word": "*.docx",
    "文档": "*.docx",
    "excel": "*.xlsx",
    "表格": "*.xlsx",
    "图片": "*.png",
    "txt": "*.txt",
    "所有文件": "*",
    "所有": "*",
    "文件": "*",
}

LOCATION_WORDS = ["桌面", "下载", "文档"]

# 常见站点名 -> 首页 URL（离线「打开站点」用，避免被误判成启动本地程序）
_SITE_HOME = {
    "百度": "https://www.baidu.com",
    "必应": "https://www.bing.com",
    "谷歌": "https://www.google.com",
    "知乎": "https://www.zhihu.com",
    "哔哩哔哩": "https://www.bilibili.com",
    "B站": "https://www.bilibili.com",
    "b站": "https://www.bilibili.com",
    "淘宝": "https://www.taobao.com",
    "京东": "https://www.jd.com",
    "微博": "https://weibo.com",
    "抖音": "https://www.douyin.com",
    "小红书": "https://www.xiaohongshu.com",
}

# 可被指令拖入/写出的常见文件扩展名
_FILE_EXTS = ("txt", "xlsx", "docx", "pdf", "png", "jpg", "jpeg",
              "webp", "zip", "md", "csv")
# 绝对路径（含盘符、反斜杠、中文、引号）提取正则
_ABS_PATH_RE = re.compile(
    r'["“”]?([A-Za-z]:[\\/][^\s，。、；："“”]+?\.(?:' + "|".join(_FILE_EXTS) + r'))["“”]?',
    re.IGNORECASE)
# 绝对目录（盘符开头、无文件扩展名）提取正则；尾部可能带“里/中/下/文件夹”
_ABS_DIR_RE = re.compile(
    r'["“”]?([A-Za-z]:[\\/][^\s，。、；："“”）)]+?)["“”]?'
    r'(?=\s*(?:里|里面|中|下|的|文件夹|目录|$|[，。、；：,;]))',
    re.IGNORECASE)
# 引号内文本（中英文引号 / 书名号之外的常见成对引号）
_QUOTED_RE = re.compile(r'["“「『\']([^"”」』\']+?)["”」』\']')
# 常见中文程序别名 -> 可执行名（与 actions.APP_ALIASES 保持一致的离线副本，
# 仅用于解析阶段判断“这是一个程序目标”，真正解析在执行层完成）
_PROGRAM_ALIASES = {
    "记事本": "notepad.exe", "计算器": "calc.exe", "画图": "mspaint.exe",
    "资源管理器": "explorer.exe", "我的电脑": "explorer.exe",
    "文件管理器": "explorer.exe", "命令提示符": "cmd.exe",
    "浏览器": "explorer.exe", "word": "wps.exe", "wps文字": "wps.exe",
    "excel": "et.exe", "wps表格": "et.exe", "ppt": "wpp.exe",
    "wps演示": "wpp.exe", "记事本程序": "notepad.exe",
}


def _is_local_base(url: str) -> bool:
    """判断是否为本机 OpenAI 兼容地址（Ollama 等），本地服务无需 API Key。"""
    u = (url or "").lower()
    return ("127.0.0.1" in u or "localhost" in u or "0.0.0.0" in u)


class LLMClient:
    """指令解析入口：parse(text) -> plan dict"""

    def __init__(self, use_mock: Optional[bool] = None):
        # 有 Key，或配置了本机兼容地址（如 Ollama http://127.0.0.1:11434/v1，
        # 本地服务无需 Key）即走在线兼容接口；其余回退离线 Mock。
        if use_mock is not None:
            self.use_mock = use_mock
        else:
            online = bool(config.LLM_API_KEY) or _is_local_base(config.LLM_BASE_URL)
            self.use_mock = not online

    # ---------------- 对外入口 ----------------
    def parse(self, text: str, extra_context: str = "") -> Dict:
        text = (text or "").strip()
        if not text:
            return {"task": "", "missing_info": ["指令为空"], "steps": []}
        if self.use_mock:
            return self._mock_parse(text)
        return self._llm_parse(text, extra_context=extra_context)

    # ---------------- 通用对话（chat 意图） ----------------
    def chat(self, text: str, system: str = "", history=None,
             extra_context: str = "") -> str:
        """普通问答：不操作桌面，直接返回模型回复。离线 Mock 给简易应答。

        角色人设优先取设置面板保存的 persona；留空则用内置默认性格。
        """
        if not system:
            persona = config.load_llm_config().get("persona", "") or DEFAULT_PERSONA
            system = persona
        if extra_context:
            system = system + "\n\n" + extra_context
        if self.use_mock:
            clean = re.sub(r"[？?！!。，,；;、\s]+$", "", text)
            return f"（离线模式）我收到了：{clean}。当前未配置大模型，仅能处理桌面自动化指令。"
        try:
            messages = [{"role": "system", "content": system}]
            for h in (history or [])[-6:]:
                if h.get("role") in ("user", "assistant") and h.get("content"):
                    messages.append({"role": h["role"], "content": h["content"]})
            messages.append({"role": "user", "content": text})
            content = chat_completions(
                base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY,
                model=config.LLM_MODEL, messages=messages, temperature=0.5,
                timeout=config.LLM_TIMEOUT,
                max_retries=config.LLM_MAX_RETRIES)
            return (content or "").strip()
        except Exception as e:  # noqa: BLE001
            return f"对话服务暂不可用（{e}），已切换离线，仍可下达桌面操作指令。"

    def replan_steps(self, request: str, completed_text: str,
                     failed_step: Dict, error: str) -> Optional[Dict]:
        """失败后自我重规划：返回新 plan（含剩余 steps）；不可用/出错返回 None。

        Mock 模式不支持重规划，返回 None，由执行层安全回滚。
        """
        if self.use_mock:
            return None
        try:
            system = config.PLAN_SYSTEM_PROMPT + (
                "\n\n注意：这是一次【失败后的自我重规划】。前面的步骤已经"
                "执行成功，不要重复它们；你只需从当前断点开始给出后续剩余步骤。"
                "请针对报错原因更换更稳妥的做法，动作仍只能从可用原子动作中选择。")
            user = (
                f"原始任务：{request}\n\n"
                f"已成功完成的步骤：\n{completed_text}\n\n"
                f"失败的步骤：动作={failed_step.get('action')}，"
                f"参数={failed_step.get('params')}\n"
                f"报错信息：{error}\n\n"
                f"请输出从断点继续的剩余步骤（JSON：task/missing_info/steps）。")
            raw = chat_completions(
                base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY,
                model=config.LLM_MODEL,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                temperature=0.1, json_object=True,
                timeout=config.LLM_PLAN_TIMEOUT,
                max_retries=config.LLM_MAX_RETRIES)
            raw = self._strip_code_fence(raw)
            return load_plan(raw)
        except Exception:  # 网络/限流/解析失败：交由执行层回滚
            return None

    def chat_json(self, system: str, user: str) -> str:
        """要求模型只输出 JSON 的对话（供记忆提炼等使用）；Mock 模式直接抛错以走规则兜底。"""
        if self.use_mock:
            raise RuntimeError("mock 模式不支持 chat_json")
        raw = chat_completions(
            base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY,
            model=config.LLM_MODEL,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=0.1, json_object=True,
            timeout=config.LLM_MEMORY_TIMEOUT,
            max_retries=config.LLM_MAX_RETRIES)
        return self._strip_code_fence(raw)

    # ---------------- 真实模式：大模型规划 ----------------
    def _llm_parse(self, text: str, extra_context: str = "") -> Dict:
        try:
            user_content = f"用户指令：{text}"
            if extra_context:
                user_content = extra_context + "\n\n" + user_content
            raw = chat_completions(
                base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY,
                model=config.LLM_MODEL,
                messages=[
                    {"role": "system", "content": config.PLAN_SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.1, json_object=True,
                timeout=config.LLM_PLAN_TIMEOUT,
                max_retries=config.LLM_MAX_RETRIES)
            # 容错：部分模型即使要求 json_object 仍会包 markdown 代码块
            raw = self._strip_code_fence(raw)
            plan = load_plan(raw)
        except Exception as e:  # 网络/限流等：退回 Mock 保证流程可用
            plan = self._mock_parse(text)
            plan.setdefault("_fallback_reason", str(e))
        return plan

    @staticmethod
    def _strip_code_fence(text: str) -> str:
        """去掉模型可能加的 ```json ... ``` 包裹。"""
        t = text.strip()
        if t.startswith("```"):
            lines = t.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            t = "\n".join(lines).strip()
        return t

    # ---------------- Mock 模式：中文规则解析 ----------------
    def _mock_parse(self, text: str) -> Dict:
        """按优先级依次尝试各离线规则解析器；全部不命中再走通用文件移动兜底。

        顺序原则：先拦截网址/搜索，再拦截无参数系统动作，最后才落到文件整理类，
        避免「打开百度」被误判成启动本地程序、「解压」被误判成移动文档等。
        """
        for parser in (
            self._mock_parse_url,
            self._mock_parse_mkdir,
            self._mock_parse_todo,
            self._mock_parse_system,
            self._mock_parse_travel,
            self._mock_parse_copy,
            # 写操作 / 强格式动作必须先于“读取”分支，避免含 .txt/.xlsx
            # 的改名、填表、生成文档、保存内容被误判成读取。
            self._mock_parse_rename_file,
            self._mock_parse_excel,
            self._mock_parse_document,
            self._mock_parse_write_text,
            self._mock_parse_text,
            self._mock_parse_image,
            self._mock_parse_paper,
            self._mock_parse_dup,
            self._mock_parse_archive,
            self._mock_parse_simple,
            self._mock_parse_find,
            self._mock_parse_batch,
            self._mock_parse_organize,
        ):
            plan = parser(text)
            if plan is not None:
                return plan
        return self._mock_parse_move_fallback(text)

    def _mock_parse_move_fallback(self, text: str) -> Dict:
        """通用文件移动兜底：源位置/类型/目标文件夹齐全才规划，否则追问缺信息。"""
        """支持示例指令：『把桌面所有PDF整理到论文资料文件夹并重命名』

        解析规则（演示用，覆盖课程示例）：
        1. 地点词：桌面/下载/文档 -> 映射到安全工作区
        2. 文件类型：pdf/word/excel/图片/所有
        3. 目标文件夹：『到<名字>文件夹』
        4. 是否含『重命名』-> 追加 rename_files 步骤
        """
        source_dir, pattern = self._extract_source(text)
        dest_name = self._extract_dest(text)

        missing = []
        if source_dir is None:
            missing.append("源位置（桌面/下载/文档）")
        if pattern is None:
            missing.append("文件类型（如 PDF/Word/Excel）")
        if dest_name is None:
            missing.append("目标文件夹名称")

        if missing:
            return {"task": "解析指令", "missing_info": missing, "steps": []}

        dest_path = (config.WORK_ROOT / dest_name).resolve()
        source_path = (config.WORK_ROOT / source_dir).resolve()

        steps = [
            {"action": "create_folder", "params": {"path": str(dest_path)},
             "verify": {"type": "path_exists", "target": str(dest_path)}, "rollback": ""},
            {"action": "move_files", "params": {"source": str(source_path),
                                                "pattern": pattern, "dest": str(dest_path)},
             "verify": {"type": "moved_count", "min": 1, "dest": str(dest_path)},
             "rollback": "将已移动文件按日志移回原目录"},
        ]

        if "重命名" in text:
            steps.append(
                {"action": "rename_files", "params": {"directory": str(dest_path),
                                                      "rule": "日期_原名"},
                 "verify": {"type": "name_pattern", "directory": str(dest_path),
                            "prefix": date.today().isoformat()},
                 "rollback": "将文件名前缀回退为原名"}
            )

        return {"task": text, "missing_info": [], "steps": steps}

    # ---------------- 离线解析辅助 ----------------
    @staticmethod
    def _plan(task: str, steps: List[Dict], missing: Optional[List[str]] = None) -> Dict:
        return {"task": task, "missing_info": missing or [], "steps": steps}

    @staticmethod
    def _clean_file_token(raw: str) -> str:
        """清洗正则捕获到的文件名：去目录、首尾引号，以及被吃进来的“把/将/给”。"""
        name = Path(str(raw)).name
        name = LLMClient._unquote(name)
        # 形如 把"论文草稿.pdf / 将“成绩表.xlsx
        name = re.sub(r"^(?:把|将|给|对|跟|和)+[\s\"'“”‘’]*", "", name)
        name = name.strip("\"'“”‘’ ").strip()
        return name

    @staticmethod
    def _extract_file(text: str, exts=None) -> Optional[Path]:
        """提取指令中的文件路径：优先盘符绝对路径，其次引号/工作区相对文件名。"""
        exts = exts or _FILE_EXTS
        m = _ABS_PATH_RE.search(text)
        if m:
            return Path(m.group(1).strip("\"'“”‘’")).resolve()
        # 引号内带扩展名的文件名（如 “论文草稿.pdf”）
        for q in LLMClient._quoted_values(text):
            q = q.strip()
            if re.search(r"\.(?:" + "|".join(exts) + r")$", q, re.IGNORECASE):
                name = LLMClient._clean_file_token(q)
                if name:
                    return (config.WORK_ROOT / name).resolve()
        m = re.search(
            r"([A-Za-z0-9_\-\u4e00-\u9fff（）()【】\[\] .\"'“”‘’]+\.(?:"
            + "|".join(exts) + r"))",
            text, re.IGNORECASE)
        if m:
            name = LLMClient._clean_file_token(m.group(1))
            if name:
                return (config.WORK_ROOT / name).resolve()
        return None

    @staticmethod
    def _locate_by_name(name: str) -> Optional[Path]:
        """在工作区与各地点目录下按文件名浅层递归查找已存在的文件。"""
        name = LLMClient._clean_file_token(name)
        if not name:
            return None
        roots = [config.WORK_ROOT]
        try:
            roots.extend(p for p in config.PLACES.values() if p not in roots)
        except Exception:  # noqa: BLE001
            pass
        for root in roots:
            try:
                if not Path(root).exists():
                    continue
                for hit in Path(root).rglob(name):
                    if hit.is_file():
                        return hit.resolve()
            except Exception:  # noqa: BLE001
                continue
        return None

    @staticmethod
    def _extract_dir(text: str) -> tuple:
        """返回 (地点词, 目录 Path)；未提地点时默认工作区根。"""
        for w in ("桌面", "下载", "文档"):
            if w in text:
                return w, config.PLACES[w]
        return None, config.WORK_ROOT

    @staticmethod
    def _clean_tail(s: str) -> str:
        """去掉句尾标点与明显的占位词，避免拼进动作参数。"""
        return re.sub(r"[，。、；：,!?；:！？\s]+$", "", s or "")

    @staticmethod
    def _bad_folder_name(name: str) -> bool:
        """候选名若是地点/动作/指代词组合（如“在桌面创建一个”），视为缺名称。"""
        bare = ("桌面", "下载", "文档", "这个", "那个", "新建", "创建",
                "一个", "新建一个", "弄一个")
        if name in bare:
            return True
        return any(w in name for w in ("在", "创建", "新建", "弄", "一个"))

    # ---------------- 第二轮：路径 / 引号 / 内联文本通用提取 ----------------
    @staticmethod
    def _unquote(s: str) -> str:
        """去掉首尾空白与成对中英文引号。"""
        if s is None:
            return ""
        return str(s).strip().strip('"\'“”‘’「」『』').strip()

    @staticmethod
    def _quoted_values(text: str) -> List[str]:
        """取出所有成对引号内的内容（中文/英文/直角引号）。"""
        return [LLMClient._unquote(m) for m in _QUOTED_RE.findall(text or "") if m.strip()]

    @staticmethod
    def _extract_abs_dir(text: str) -> Optional[Path]:
        """提取盘符绝对目录；若给的是文件路径，则返回其所在目录。无则 None。"""
        mf = _ABS_PATH_RE.search(text)
        if mf:
            p = Path(mf.group(1))
            if p.suffix:
                return p.parent
        m = _ABS_DIR_RE.search(text)
        if m:
            raw = m.group(1).strip().rstrip("\\/")
            raw = re.sub(r"(文件夹|目录)$", "", raw)
            raw = re.sub(r"(里面|里边|里|中|下)$", "", raw).rstrip("\\/")
            if re.match(r"^[A-Za-z]:[\\/]", raw):
                return Path(raw)
        return None

    def _extract_named_place_dir(self, text: str) -> Optional[Path]:
        """识别『桌面的论文资料文件夹』『下载/安装包』这类地点下的子目录。"""
        m = re.search(r"(桌面|下载|文档)\s*的\s*([^\s，。、；：“”\"']+?)\s*(?:文件夹|目录)", text)
        if m:
            sub = self._clean_tail(m.group(2))
            if sub and not self._bad_folder_name(sub):
                return config.PLACES[m.group(1)] / sub
        m = re.search(r"(桌面|下载|文档)[\\/]+([^\s，。、；：“”\"']+)", text)
        if m:
            sub = self._clean_tail(m.group(2))
            if sub:
                return config.PLACES[m.group(1)] / sub
        return None

    def _extract_any_dir(self, text: str, default_workspace: bool = True) -> Optional[Path]:
        """综合提取操作目录：绝对路径 > 地点所属子目录 > 地点词 > 工作区根。

        default_workspace=False 时，若指令未给出任何位置则返回 None，
        供需要区分“用户没说目录”的追问场景使用。
        """
        d = self._extract_abs_dir(text)
        if d is not None:
            return d
        d = self._extract_named_place_dir(text)
        if d is not None:
            return d
        loc = next((w for w in ("桌面", "下载", "文档") if w in text), None)
        if loc is not None:
            return config.PLACES[loc]
        # 形如“相册文件夹/论文资料文件夹”的相对目录名（无地点词）
        m = re.search(r"([一-龥A-Za-z0-9_\-]+?)\s*(?:文件夹|目录)", text)
        if m and not self._bad_folder_name(m.group(1)):
            name = m.group(1)
            if name not in ("压缩包", "安装包", "文件夹"):
                return config.WORK_ROOT / name
        return config.WORK_ROOT if default_workspace else None

    @staticmethod
    def _after_colon(text: str) -> str:
        """取内容分隔冒号后的载荷。

        优先中文冒号（路径里的盘符是英文 ``D:``，不会误判）；英文冒号仅当
        它不是“单字母盘符冒号”时才作为分隔符。取不到返回空串。
        """
        text = text or ""
        candidates = [i for i, ch in enumerate(text) if ch == "："]
        for i in range(len(text) - 1):
            if text[i] == ":" and not (i == 1 and text[i - 1].isalpha()):
                candidates.append(i)
        if not candidates:
            return ""
        i = max(candidates)
        return text[i + 1:].strip().strip('"\'“”').strip()

    @staticmethod
    def _is_filler_value(value: str) -> bool:
        """判断槽位内容是否只是“这句话/这段备忘”之类的指代，而非真实载荷。"""
        v = re.sub(r"[。！？!?，,\s]+$", "", (value or "").strip())
        return (not v) or v in {
            "这句话", "这段话", "这段文字", "这段备忘", "这段内容", "内容",
            "文本", "备忘", "一下", "这个", "那个", "这些", "如下", "下面的内容",
        }

    # ---------------- Mock：网址 / 网页搜索（优先于启动应用） ----------------
    def _mock_parse_url(self, text: str) -> Optional[Dict]:
        low = text.lower()
        # 1) 直接给出网址
        m = re.search(r"https?://\S+", text)
        if not m:
            m = re.search(r"www\.\S+", low)
        if m:
            url = self._clean_tail(m.group(0))
            return self._plan(
                f"打开网页 {url}",
                [{"action": "open_url", "params": {"url": url},
                  "verify": {"type": "launched"}, "rollback": ""}])

        # 2) 网页 / 联网搜索：抽取关键词，交 web_search
        search_kw = self._extract_search_keyword(text)
        if search_kw and any(w in text for w in
                             ("网页", "网上", "联网", "互联网", "搜索引擎",
                              "浏览器", "百度", "谷歌", "必应", "搜")):
            return self._plan(
                f"联网搜索：{search_kw}",
                [{"action": "web_search", "params": {"keywords": search_kw},
                  "verify": {"type": "launched"}, "rollback": ""}])

        # 3) 打开站点首页（不含“搜”，避免把搜索词当成站点名）
        if any(k in text for k in ("打开", "启动", "进入", "打开下")):
            for site, home in _SITE_HOME.items():
                if site in text and "搜" not in text:
                    return self._plan(
                        f"打开{site}",
                        [{"action": "open_url", "params": {"url": home},
                          "verify": {"type": "launched"}, "rollback": ""}])
        return None

    @staticmethod
    def _extract_search_keyword(text: str) -> str:
        """从『在网页上搜一下 XX』里抽出 XX；抽不到返回空串。"""
        kw = text
        for w in ("在网页上", "网页上", "在网上", "网上", "联网", "互联网",
                  "用浏览器", "浏览器", "搜索引擎", "打开", "启动", "运行",
                  "搜一下", "搜索一下", "搜一下", "搜索", "查一下", "网页",
                  "百度", "谷歌", "必应", "关于", "的方案", "资料"):
            kw = kw.replace(w, " ")
        return re.sub(r"[，。、；：,!?；:！？\s]+", " ", kw).strip()

    # ---------------- Mock：创建文件夹 ----------------
    def _mock_parse_mkdir(self, text: str) -> Optional[Dict]:
        if "文件夹" not in text and "目录" not in text:
            return None
        if not any(k in text for k in ("新建", "创建", "建一个", "建个",
                                        "弄一个", "创建一个", "新建一个", "开个")):
            return None
        _, base = self._extract_dir(text)
        name = None
        m = re.search(r"(?:叫|名为|名字是|名称是|名叫)\s*[‘'\"']?([^\s，。、’'\"']+)", text)
        if m:
            name = m.group(1)
        else:
            m = re.search(r"([^\s，。、]+?)\s*文件夹", text)
            if m and not self._bad_folder_name(m.group(1)):
                name = m.group(1)
        if not name:
            return self._plan("创建文件夹", [], ["目标文件夹名称"])
        path = (base / name).resolve()
        return self._plan(f"创建文件夹 {name}", [
            {"action": "create_folder", "params": {"path": str(path)},
             "verify": {"type": "path_exists", "target": str(path)},
             "rollback": "删除本次新建的空文件夹"}])

    # ---------------- Mock：待办清单 ----------------
    def _mock_parse_todo(self, text: str) -> Optional[Dict]:
        # 列出待办
        if any(w in text for w in ("有哪些待办", "待办清单", "列出待办",
                                   "待办事项", "我的待办", "待办列表")):
            return self._plan("列出待办事项", [
                {"action": "todo_list", "params": {},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 完成待办（第 N 项 / 内容）
        if any(w in text for w in ("做完了", "完成第", "标为完成", "标记完成",
                                    "完成待办", "把第", "项完成")):
            mi = re.search(r"第\s*(\d+)\s*项", text)
            key = mi.group(1) if mi else self._clean_tail(
                re.sub(r".*?(完成|做完|标为|标记|第\s*\d+\s*项)", "", text))
            return self._plan("完成待办", [
                {"action": "todo_done",
                 "params": {"index": key} if mi else {"content": key},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 新增待办
        if any(w in text for w in ("记一下", "提醒我", "待办", "别忘了",
                                    "要做", "计划做", "记得做", "代办")):
            content = text
            for w in ("记一下", "提醒我", "待办", "代办", "别忘了", "要做",
                      "计划做", "记得做", "请", "帮我", "我", "要"):
                content = content.replace(w, " ")
            content = self._clean_tail(content)
            if not content:
                return self._plan("新增待办", [], ["待办内容"])
            return self._plan(f"添加待办：{content}", [
                {"action": "todo_add", "params": {"content": content},
                 "verify": {"type": "launched"}, "rollback": ""}])
        return None

    # ---------------- Mock：系统 / 桌面动作 ----------------
    def _mock_parse_system(self, text: str) -> Optional[Dict]:
        # 锁屏
        if any(w in text for w in ("锁屏", "锁定电脑", "锁定屏幕", "锁住电脑")):
            return self._plan("锁定电脑", [
                {"action": "lock_screen", "params": {},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 取消定时关机
        if any(w in text for w in ("取消关机", "撤销关机", "取消定时关机",
                                    "放弃关机", "终止关机")):
            return self._plan("取消定时关机", [
                {"action": "shutdown_timer", "params": {"action": "cancel"},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 定时关机（N 分钟后关机）
        if "关机" in text:
            mm = re.search(r"(\d+)\s*(分钟|min|分钟后)", text)
            delay = max(60, int(mm.group(1)) * 60) if mm else 300
            return self._plan(f"设定 {delay} 秒后关机", [
                {"action": "shutdown_timer",
                 "params": {"action": "shutdown", "delay_seconds": delay},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 截图
        if any(w in text for w in ("截图", "截屏", "截个屏", "保存屏幕", "屏幕画面")):
            stamp = time.strftime("%Y%m%d%H%M%S")
            f = config.WORK_ROOT / f"截图_{stamp}.png"
            return self._plan("截取屏幕", [
                {"action": "screenshot", "params": {"file": str(f.resolve())},
                 "verify": {"type": "file_exists", "file": str(f.resolve())},
                 "rollback": "删除本次生成的截图"}])
        # 系统状态（只读）
        if any(w in text for w in ("系统状态", "CPU", "内存占用", "磁盘占用",
                                    "进程数", "电脑卡不卡", "电量", "电池",
                                    "硬件占用", "占用多少", "资源占用")):
            return self._plan("查看系统状态", [
                {"action": "system_status", "params": {},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 清空回收站
        if "回收站" in text and any(w in text for w in ("清空", "删除", "清一下")):
            return self._plan("清空回收站", [
                {"action": "empty_recycle_bin", "params": {},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 复制到桌面（单个文件）
        if any(w in text for w in ("复制到桌面", "拷贝到桌面", "复制一份到桌面")):
            src = self._extract_file(text)
            if src is None:
                return self._plan("复制文件到桌面", [], ["要复制到桌面的文件"])
            return self._plan(f"复制 {src.name} 到桌面", [
                {"action": "copy_to_desktop", "params": {"source": str(src)},
                 "verify": {"type": "copied"}, "rollback": "删除桌面副本"}])
        # 打开文件夹：『打开下载/桌面/文档 文件夹』
        if "打开" in text and any(w in text for w in ("桌面", "下载", "文档", "文件夹")):
            _, directory = self._extract_dir(text)
            return self._plan(f"打开文件夹：{directory.name}", [
                {"action": "open_folder", "params": {"path": str(directory)},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 创建快捷方式
        if "快捷方式" in text:
            target, name = self._extract_shortcut_target(text)
            if not target:
                return self._plan("创建快捷方式", [], ["快捷方式指向的程序或文件"])
            params = {"target": target}
            if name:
                params["name"] = name
            return self._plan(f"创建快捷方式：{name or target}", [
                {"action": "create_shortcut", "params": params,
                 "verify": {"type": "launched"}, "rollback": "删除新建的快捷方式"}])
        return None

    def _extract_shortcut_target(self, text: str):
        """提取快捷方式目标与展示名。

        支持：完整文件路径、引号内名称、『指向/目标是 X』、常见程序中文名
        （记事本/计算器…），以及多轮追问合并后的『补充：X』槽位值。
        返回 (target, display_name)；无法确定时返回 ("", "")。
        """
        # 1) 真实文件路径
        f = self._extract_file(text)
        if f is not None:
            return str(f), f.stem
        # 2) 引号内目标
        quoted = self._quoted_values(text)
        if quoted:
            q = quoted[-1]
            return q, Path(q).stem or q
        # 3) 常见程序别名（中文名 / exe 名）
        low = text.lower()
        for cn, exe in _PROGRAM_ALIASES.items():
            if cn.lower() in low:
                return exe, cn if re.search(r"[一-龥]", cn) else Path(exe).stem
        # 4) “指向 X / 目标是 X / 程序 X”
        m = re.search(
            r"(?:指向|目标是|目标为|目标叫|程序是|应用是|打开)\s*"
            r"([^\s，。、；：“”\"']+)", text)
        if m:
            raw = self._unquote(m.group(1))
            if raw and "快捷方式" not in raw and not self._is_filler_value(raw):
                return raw, Path(raw).stem or raw
        # 5) 追问合并槽位：“补充：记事本”
        m = re.search(r"补充[：:]\s*([^\s，。、；：]+)", text)
        if m:
            raw = self._unquote(m.group(1))
            if raw and not self._is_filler_value(raw):
                return raw, Path(raw).stem or raw
        return "", ""

    # ---------------- Mock：出行查询（仅预填，不登录/不下单） ----------------
    def _mock_parse_travel(self, text: str) -> Optional[Dict]:
        if any(w in text for w in ("火车票", "车票", "高铁", "动车", "车次", "火车")):
            mc = re.search(r"(\S+?)\s*(?:到|去往|去)\s*(\S+?)(?:的?(?:车票|火车票|高铁|动车|车次|火车))?$", text)
            frm = to = ""
            if mc:
                frm, to = mc.group(1), mc.group(2)
                for w in ("帮我", "查一下", "查", "我想", "买", "订", "一下"):
                    frm = frm.replace(w, "")
            if not frm or not to:
                return self._plan("查询火车票", [], ["出发城市", "到达城市"])
            return self._plan(f"查询火车票：{frm} → {to}", [
                {"action": "search_train",
                 "params": {"from_city": frm.strip(), "to_city": to.strip()},
                 "verify": {"type": "launched"}, "rollback": ""}])
        if any(w in text for w in ("酒店", "民宿", "订房", "住宿", "订酒店")):
            city = re.sub(r"(找|订|预订|查|查询|酒店|民宿|住宿|房间|帮我|一下|在)\s*", "", text).strip()
            if not city:
                return self._plan("查询酒店", [], ["要查询的城市"])
            return self._plan(f"查询酒店：{city}", [
                {"action": "search_hotel", "params": {"city": city},
                 "verify": {"type": "launched"}, "rollback": ""}])
        return None

    # ---------------- Mock：读取 / 文本处理 ----------------
    _READ_XLSX_WORDS = ("读", "看", "汇总", "内容", "数据", "哪些", "显示",
                        "浏览", "查一下", "看下", "瞧瞧", "写了什么", "有什么")
    _READ_TXT_WORDS = ("读", "看", "内容", "写了什么", "显示", "浏览", "瞧瞧",
                       "念", "说了什么")

    def _inline_text(self, text: str, exts=("txt",)) -> tuple:
        """文本类动作的内容来源：优先文件，其次冒号/引号内联文本。

        返回 (file_or_None, content_or_None)。冒号前若是“保存到/写入某文件”，
        说明冒号后是要写入文件的内容，不属于统计/翻译的内联输入，此时不取用。
        """
        f = self._extract_file(text, exts)
        if f is not None:
            return f, None
        # 引号内联（如 翻译成英文：“你好世界” 或 统计“你好世界”的字数）
        quoted = self._quoted_values(text)
        if quoted:
            return None, quoted[-1]
        # 冒号内联
        before_colon = re.split(r"[：:]", text)[0]
        is_write_target = bool(re.search(
            r"(保存到|写入|写到|写进|保存为|存到|保存成)\s*[A-Za-z]:[\\/]", before_colon))
        payload = self._after_colon(text)
        if payload and not is_write_target and not self._is_filler_value(payload):
            return None, payload
        return None, None

    def _mock_parse_text(self, text: str) -> Optional[Dict]:
        low = text.lower()
        # 读取表格汇总：必须有“读取/查看/汇总”意图，不能仅凭 .xlsx 抢占填表/生成文档
        wants_xlsx_read = (
            ".xlsx" in low and any(w in text for w in self._READ_XLSX_WORDS)
        ) or any(w in text for w in ("汇总表格", "表格汇总", "读取表格",
                                     "表格里有哪些数据", "表里有哪些数据"))
        if wants_xlsx_read and not any(w in text for w in
                                       ("填入", "填写", "填表", "填一", "生成")):
            f = self._extract_file(text, ("xlsx",))
            if f is None:
                return self._plan("读取表格汇总", [], ["要读取的表格文件（.xlsx）"])
            return self._plan(f"读取表格 {f.name}", [
                {"action": "read_excel_summary", "params": {"file": str(f)},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 读取文本文件：必须有明确读取动词，避免“保存到 x.txt：内容”被误判读取
        wants_txt_read = (
            (".txt" in low or "文本文件" in text)
            and any(w in text for w in self._READ_TXT_WORDS)
            and not any(w in text for w in
                        ("保存到", "写入", "写到", "写进", "保存为", "存到", "重命名", "改名"))
        ) or any(w in text for w in ("读取文本", "读一下文本", "文件内容",
                                     "读一下", "看下文本", "写了什么"))
        if wants_txt_read:
            f = self._extract_file(text, ("txt",))
            if f is None:
                return self._plan("读取文本文件", [], ["要读取的文本文件（.txt）"])
            return self._plan(f"读取文本 {f.name}", [
                {"action": "read_text_file", "params": {"file": str(f)},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 读取剪贴板
        if any(w in text for w in ("剪贴板里是什么", "读取剪贴板", "看看剪贴板",
                                    "读剪贴板", "剪贴板内容")):
            return self._plan("读取剪贴板", [
                {"action": "read_clipboard", "params": {},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 文本统计（支持内联文本或文件）
        if any(w in text for w in ("字数", "多少字", "行数", "词数", "统计文字",
                                    "统计字数", "字数统计", "多少个字符")):
            f, inline = self._inline_text(text)
            params = {}
            if f is not None:
                params["file"] = str(f)
            elif inline:
                params["content"] = inline
            else:
                return self._plan("统计文本字数/行数/词数", [],
                                  ["要统计的文本或 txt 文件"])
            return self._plan("统计文本字数/行数/词数", [
                {"action": "text_stats", "params": params,
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 摘要 / 翻译 / 润色（支持内联文本或文件）
        if any(w in text for w in ("翻译", "润色", "摘要", "概括", "改写")):
            mode = ("translate" if "翻译" in text else
                    "summary" if any(w in text for w in ("摘要", "概括")) else
                    "polish")
            f, inline = self._inline_text(text)
            params = {"mode": mode}
            if f is not None:
                params["file"] = str(f)
            elif inline:
                params["content"] = inline
            else:
                return self._plan(f"文本{mode}处理", [],
                                  ["要处理的文本或 txt 文件"])
            return self._plan(f"文本{mode}处理", [
                {"action": "text_polish", "params": params,
                 "verify": {"type": "launched"}, "rollback": ""}])
        return None

    # ---------------- Mock：单文件改名 ----------------
    def _mock_parse_rename_file(self, text: str) -> Optional[Dict]:
        """识别『把 <文件> 重命名为 <新名>』（单文件，保留扩展名由执行层补齐）。"""
        if not re.search(r"(重命名|改名|更名|命名)", text):
            return None
        if not re.search(r"(为|成)", text):
            return None
        # 目录批量规则（统一编号 / 查找替换 / 日期前缀）交给 batch / rename_files
        if any(w in text for w in ("统一", "批量", "所有文件", "编号", "序号",
                                   "前缀", "替换", "换成", "日期")):
            return None
        src = self._extract_file(text)
        mn = re.search(
            r"(?:重命名|改名|更名|命名)(?:为|成)\s*[“\"'「『]?"
            r"([^”\"'」』\s，。、；：]+)", text)
        new_name = self._unquote(mn.group(1)) if mn else ""
        # 去掉可能被吃进来的句尾语气词
        new_name = re.sub(r"(吧|呀|啊|呢|哦)$", "", new_name).strip()
        if not new_name:
            return None
        if src is None:
            return self._plan("重命名文件", [], ["要改名的文件（含路径或文件名）"])
        # 只给了文件名（可能还带引号）且默认位置没有时，到工作区/各目录找同名文件
        if not src.exists():
            hit = self._locate_by_name(src.name)
            if hit is not None:
                src = hit
        return self._plan(f"重命名 {src.name} 为 {new_name}", [
            {"action": "rename_file",
             "params": {"path": str(src), "new_name": new_name},
             "verify": {"type": "renamed"},
             "rollback": "把文件名改回原名"}])

    # ---------------- Mock：写文本文件（支持冒号后置内容） ----------------
    def _mock_parse_write_text(self, text: str) -> Optional[Dict]:
        if not re.search(r"(保存到|保存为|保存成|写入|写到|写进|存到|存为)", text):
            return None
        f = self._extract_file(text, ("txt", "md"))
        if f is None:
            return None
        content = ""
        # 1) 文件路径之后的冒号内容：保存到 X.txt：<正文>
        mfile = _ABS_PATH_RE.search(text)
        tail = text[mfile.end():] if mfile else ""
        mc = re.search(r"[：:]\s*(.+)$", tail, re.S)
        if mc and not self._is_filler_value(mc.group(1)):
            content = mc.group(1).strip().strip('"\'“”')
        # 2) 引号内正文
        if not content:
            quoted = self._quoted_values(text)
            quoted = [q for q in quoted if not q.lower().endswith((".txt", ".md"))]
            if quoted:
                content = quoted[-1]
        # 3) “把 <内容> 保存到 …”中的内容（排除指代词）
        if not content:
            m = re.search(
                r"(?:把|将|给)?\s*(.+?)\s*(?:保存到|保存为|保存成|写入|写到|写进|存到|存为)",
                text)
            if m:
                cand = m.group(1)
                cand = re.sub(r"^(这段|这个|这些|一下|把|将)", "", cand).strip()
                if cand and not self._is_filler_value(cand) and not re.search(
                        r"[A-Za-z]:[\\/]", cand):
                    content = cand
        if not content:
            return self._plan(f"写入文本文件 {f.name}", [],
                              ["要写入的内容（可在路径后用冒号给出）"])
        return self._plan(f"写入文本文件 {f.name}", [
            {"action": "write_text_file",
             "params": {"file": str(f), "content": content},
             "verify": {"type": "file_exists", "file": str(f)},
             "rollback": "恢复文件原内容（原文件不存在则删除）"}])

    # ---------------- Mock：图片批量处理 ----------------
    def _image_source_dir(self, text: str) -> Path:
        """图片来源目录：绝对路径/“相册”等命名目录 > 地点 > 默认“图片”。"""
        d = self._extract_abs_dir(text)
        if d is not None:
            return d
        named = self._extract_named_place_dir(text)
        if named is not None:
            return named
        # “把相册里的图片…”这类相对命名目录（无“文件夹”后缀）
        m = re.search(r"([一-龥A-Za-z0-9_\-]{1,20}?)\s*(?:里|中)\s*的?\s*(?:图片|照片)", text)
        if m and m.group(1) not in ("所有", "全部", "这些", "那些"):
            return config.WORK_ROOT / m.group(1)
        loc = next((w for w in ("桌面", "下载", "文档") if w in text), None)
        if loc is not None:
            return config.PLACES[loc]
        return config.WORK_ROOT / "图片"

    def _mock_parse_image(self, text: str) -> Optional[Dict]:
        # 转换格式
        m = re.search(r"转[成为]?\s*(png|jpg|jpeg|webp)", text, re.IGNORECASE)
        is_convert = bool(m) or any(w in text for w in (
            "转格式", "图片转", "转换图片", "图片格式", "转成", "都转成", "转换成"))
        is_resize = any(w in text for w in (
            "缩放", "缩小", "放大", "改尺寸", "调整尺寸", "改大小",
            "图片尺寸", "图片大小"))
        if not (is_convert or is_resize):
            return None
        src = self._image_source_dir(text)
        if is_convert:
            fmt = (m.group(1).lower() if m else "webp")
            dest = config.WORK_ROOT / "图片_转换"
            return self._plan(f"批量转换图片为 {fmt}", [
                {"action": "image_convert",
                 "params": {"source": str(src), "dest": str(dest), "format": fmt},
                 "verify": {"type": "launched"}, "rollback": "删除转换出的图片"}])
        # 缩放 / 改尺寸
        if is_resize:
            dest = config.WORK_ROOT / "图片_缩放"
            params = {"source": str(src), "dest": str(dest)}
            mw = re.search(r"宽\s*(\d+)", text)
            mh = re.search(r"高\s*(\d+)", text)
            if mw:
                params["width"] = int(mw.group(1))
            if mh:
                params["height"] = int(mh.group(1))
            if not mw and not mh:
                params["scale"] = 0.5
            return self._plan("批量缩放图片", [
                {"action": "image_resize", "params": params,
                 "verify": {"type": "launched"}, "rollback": "删除缩放出的图片"}])
        return None

    # ---------------- Mock：论文检索 / 分析 ----------------
    def _mock_parse_paper(self, text: str) -> Optional[Dict]:
        # 分析第 N 篇（必须有编号，避免凭空生成 index）
        ma = re.search(r"分析第\s*(\d+)\s*篇", text)
        if ma or any(w in text for w in ("分析这篇", "分析该篇", "分析这篇论文")):
            index = int(ma.group(1)) if ma else None
            if index is None:
                return None  # 未检索出候选，不凭空规划
            return self._plan(f"分析第 {index} 篇论文", [
                {"action": "analyze_paper", "params": {"index": index},
                 "verify": {"type": "launched"}, "rollback": ""}])
        # 检索论文 / 文献：检索动词与“论文/文献”之间允许较长的主题定语，
        # 如“检索关于大模型记忆机制的论文”。
        file_ops = ("文件夹", "移动", "复制", "拷贝", "压缩", "打包", "整理",
                    "重命名", "改名", "删除文件")
        academic_hint = ("关于", "研究", "机制", "算法", "模型", "综述", "领域",
                         "方向", "主题", "相关")
        verb_paper = re.search(
            r"(检索|搜索|搜|找|查找|查询|查|推荐|下载|订阅).{0,24}?(论文|文献)", text)
        explicit = any(w in text for w in (
            "检索论文", "搜论文", "找论文", "查论文", "下载论文", "推荐论文",
            "找一篇论文", "文献综述", "论文作者", "论文标题", "arXiv", "openalex"))
        is_file_management = (
            any(w in text for w in file_ops)
            and not any(w in text for w in academic_hint))
        if (verb_paper or explicit) and not is_file_management:
            kw = re.sub(r"\s+", " ", self._clean_tail(re.sub(
                r"(检索|搜索|搜|找|查找|查询|查一下|查询一下|推荐|下载|订阅|"
                r"论文|文献|关于|的|一下|相关)", " ", text))).strip()
            return self._plan(f"检索论文：{kw or '相关'}", [
                {"action": "search_papers", "params": {"keywords": kw or "research"},
                 "verify": {"type": "launched"}, "rollback": ""}])
        return None

    # ---------------- Mock：查重 / 清理重复 ----------------
    def _mock_parse_dup(self, text: str) -> Optional[Dict]:
        directory = self._extract_any_dir(text, default_workspace=True)
        if any(w in text for w in ("清理重复", "清理掉重复", "删掉多余副本", "删除重复",
                                    "清理副本", "释放重复占用", "移除重复", "清理掉")):
            return self._plan("清理重复文件", [
                {"action": "cleanup_duplicates", "params": {"directory": str(directory)},
                 "verify": {"type": "launched"}, "rollback": "把回收文件夹内的副本移回原处"}])
        if any(w in text for w in ("查重", "找重复", "重复文件", "内容一样",
                                    "哪些文件相同", "重复副本", "相同的文件")):
            return self._plan("查重内容重复文件", [
                {"action": "find_duplicates", "params": {"directory": str(directory)},
                 "verify": {"type": "launched"}, "rollback": ""}])
        return None

    # ---------------- Mock：压缩 / 解压 ----------------
    def _mock_parse_archive(self, text: str) -> Optional[Dict]:
        # 解压
        if any(w in text for w in ("解压", "解压缩", "解开压缩", "解开zip", "解压包")):
            archive = self._extract_file(text, ("zip",))
            if archive is None:
                return self._plan("解压压缩包", [], ["要解压的压缩包（.zip）"])
            dest = config.WORK_ROOT / (archive.stem + "_解压")
            return self._plan(f"解压 {archive.name}", [
                {"action": "extract_archive",
                 "params": {"archive": str(archive), "dest": str(dest)},
                 "verify": {"type": "launched"}, "rollback": "删除解压出的文件"}])
        # 压缩 / 打包
        if (any(w in text for w in ("压缩", "打包", "打成", "打成zip",
                                    "打成压缩包", "压缩成zip"))
                or "zip" in text.lower()):
            src = self._extract_file(text)
            if src is not None:
                source = str(src)
            else:
                # 绝对目录 / “桌面的X文件夹” / 地点目录
                d = self._extract_any_dir(text, default_workspace=False)
                if d is not None:
                    source = str(d)
                else:
                    m = re.search(r"(?:把|将)\s*(.+?)\s*(?:打成|压缩|打包)", text)
                    if m:
                        name = self._clean_tail(m.group(1))
                        name = re.sub(r"文件夹$", "", name).strip()
                        # 去掉残留的“桌面的”所属前缀（正常已由 named 解析覆盖）
                        mm = re.match(r"^(桌面|下载|文档)\s*的\s*(.+)$", name)
                        if mm:
                            source = str(
                                (config.PLACES[mm.group(1)] / mm.group(2)).resolve())
                        else:
                            source = str((config.WORK_ROOT / name).resolve())
                    else:
                        source = str(self._extract_dir(text)[1])
            # 压缩包按源对象命名，避免多个压缩任务互相覆盖、也便于核对
            try:
                src_path = Path(source)
                zip_stem = src_path.name or "打包"
                dest = config.WORK_ROOT / f"{zip_stem}.zip"
            except Exception:  # noqa: BLE001
                dest = config.WORK_ROOT / "打包.zip"
            return self._plan("压缩文件为 zip", [
                {"action": "compress_files",
                 "params": {"source": source, "dest": str(dest)},
                 "verify": {"type": "launched"}, "rollback": "删除生成的压缩包"}])
        return None

    # ---------------- Mock：复制（区别于移动） ----------------
    def _mock_parse_copy(self, text: str) -> Optional[Dict]:
        if not (("复制" in text or "拷贝" in text) and "到" in text):
            return None
        if "剪贴板" in text:
            return None  # 剪贴板复制走 simple 规则
        _, source_dir = self._extract_dir(text)
        pattern = self._extract_pattern(text)
        dest_name = self._extract_dest(text)
        if dest_name is None:
            return self._plan("复制文件", [], ["目标文件夹名称"])
        dest = (config.WORK_ROOT / dest_name).resolve()
        src = self._extract_file(text)
        if src is not None:
            source = str(src)
        elif source_dir != config.WORK_ROOT:
            source = str(source_dir)  # 按目录批量复制
        else:
            return self._plan("复制文件", [], ["要复制的文件"])
        return self._plan(f"复制文件到 {dest_name}", [
            {"action": "copy_files",
             "params": {"source": source, "pattern": pattern, "dest": str(dest)},
             "verify": {"type": "copied"}, "rollback": "删除复制出的副本"}])

    def _extract_pattern(self, text: str) -> str:
        low = text.lower()
        ext = next((k for k in EXT_MAP if k.lower() in low), None)
        return EXT_MAP[ext] if ext else "*"

    # ---------------- Mock：简单单动作指令（写文本/剪贴板/启动） ----------------
    def _mock_parse_simple(self, text: str) -> Optional[Dict]:
        """识别写文本文件、复制到剪贴板、启动应用三类单动作指令。

        不匹配返回 None，交给文件整理规则继续判断。
        """
        # 写文本文件：『把<内容>写到/保存到/写入 <文件名>.txt』
        m = re.search(r"(?:把|将|给)?\s*(.+?)\s*(?:写到|写入|保存到|保存为|写进)\s*(.+?\.txt)", text)
        if m:
            content = m.group(1).strip()
            raw_file = m.group(2).strip()
            file_path = Path(raw_file)
            if not file_path.is_absolute():
                file_path = config.WORK_ROOT / raw_file
            return {
                "task": f"写入文本文件 {raw_file}",
                "missing_info": [],
                "steps": [{
                    "action": "write_text_file",
                    "params": {"file": str(file_path.resolve()), "content": content},
                    "verify": {"type": "file_exists", "file": str(file_path.resolve())},
                    "rollback": "恢复文件原内容（原文件不存在则删除）",
                }],
            }

        # 复制到剪贴板：『把<内容>复制/拷贝到剪贴板』，
        # 也支持『把这句话抄到剪贴板：<真实内容>』这种冒号后置载荷。
        if "剪贴板" in text and ("复制" in text or "拷贝" in text or "抄" in text):
            content = ""
            # 1) 剪贴板之后的冒号内容（A22）
            tail = text.split("剪贴板", 1)[1] if "剪贴板" in text else ""
            after = self._after_colon(tail) or self._after_colon(text)
            if after and not self._is_filler_value(after):
                content = after
            # 2) 引号内容
            if not content:
                quoted = self._quoted_values(text)
                if quoted:
                    content = quoted[-1]
            # 3) “把 X 复制到剪贴板”中的 X
            if not content or self._is_filler_value(content):
                m = re.search(
                    r"(?:把|将|给)?\s*(.+?)\s*(?:复制|拷贝|抄)\s*(?:到|进)?\s*剪贴板",
                    text)
                cand = m.group(1).strip() if m else \
                    text.split("剪贴板")[0].strip().lstrip("把将给")
                cand = re.sub(r"^(这句|这段|这个|一下)", "", cand).strip()
                if cand and not self._is_filler_value(cand):
                    content = cand
            if not content:
                return self._plan("复制到剪贴板", [], ["要复制的文本内容"])
            return {
                "task": "复制到剪贴板",
                "missing_info": [],
                "steps": [{
                    "action": "clipboard_set",
                    "params": {"content": content},
                    "verify": {"type": "clipboard_equal"},
                    "rollback": "恢复执行前的剪贴板内容",
                }],
            }

        # 启动应用：『打开/启动/运行 <本地程序或文件>』；网址与站点首页已被
        # _mock_parse_url 先行拦截，这里只处理本地程序/文件。
        if any(k in text for k in ("打开", "启动", "运行")) and "文件" not in text:
            m = re.search(r"(?:打开|启动|运行)\s*(.+?)(?:[。！？]|$)", text)
            if m:
                target = m.group(1).strip()
                if any(w in target for w in ("整理", "生成", "填写", "搜索", "网页")):
                    return None
                if any(site in target for site in _SITE_HOME):
                    return None
                return {
                    "task": f"启动 {target}",
                    "missing_info": [],
                    "steps": [{
                        "action": "launch_app",
                        "params": {"target": target},
                        "verify": {"type": "launched"},
                        "rollback": "",
                    }],
                }
        return None

    def _mock_parse_organize(self, text: str) -> Optional[Dict]:
        """识别『整理/归类/分类/归档/收拾 下载/桌面/文档 文件夹』的智能整理指令。

        与 move_files 区分：本动作没有『到 XX 文件夹』的明确目标，而是按类型/月份
        自动建分类子文件夹；明确指定目标文件夹的交给通用 move_files 规则。
        """
        if not any(k in text for k in ("整理", "归类", "分类", "归档", "收拾")):
            return None
        loc = next((w for w in ("下载", "桌面", "文档") if w in text), None)
        if loc is None:
            return None
        if re.search(r"到\s*[^，。,\s]+?\s*文件夹", text):
            return None  # 明确目标文件夹，走 move_files
        by = ("date" if any(k in text for k in
                            ("按月", "按月份", "按日期", "按时间", "月份", "日期"))
              else "type")
        directory = config.PLACES[loc]
        mode_cn = "修改月份" if by == "date" else "文件类型"
        return {
            "task": f"按{mode_cn}智能整理{loc}文件夹",
            "missing_info": [],
            "steps": [{
                "action": "organize_files",
                "params": {"directory": str(directory.resolve()), "by": by},
                "verify": {"type": "organized"},
                "rollback": "把文件移回原位置，删除本次新建的空分类文件夹",
            }],
        }

    def _mock_parse_find(self, text: str) -> Optional[Dict]:
        """识别『找一下/搜索 下载/桌面/文档/绝对目录 里的 pdf / 包含关键词的文件』。"""
        if not any(k in text for k in
                   ("查找", "找一下", "找下", "搜一下", "搜索", "找出", "找找",
                    "找", "查一下", "查查", "有没有")):
            return None
        has_loc = (self._extract_abs_dir(text) is not None
                   or self._extract_named_place_dir(text) is not None
                   or any(w in text for w in ("桌面", "下载", "文档")))
        if not has_loc:
            return None
        directory = self._extract_any_dir(text)
        loc = next((w for w in ("桌面", "下载", "文档") if w in text), directory.name)
        # 去掉地点词与路径，避免把“文档/桌面”或目录名误判成文件类型
        scope = re.sub(r"[A-Za-z]:[\\/][^\s，。、；：“”\"']+", " ", text)
        for w in ("桌面", "下载", "文档"):
            scope = scope.replace(w, "")
        low = scope.lower()
        ext = next((k for k in EXT_MAP if k.lower() in low and k not in
                    ("所有文件", "所有", "文件", "文档")), None)
        pattern = EXT_MAP[ext] if ext else "*"
        keyword = ""
        # 引号内关键词优先（如 包含“报告”的 Word 文件）
        quoted = self._quoted_values(text)
        if quoted and re.search(r"(包含|含|名字|名称|关键词|叫)", text):
            keyword = quoted[0]
        if not keyword:
            mk = re.search(
                r"(?:包含|名字里有|名称里有|名称含|名字含|文件名含|关键词是|含)"
                r"\s*[“\"']?([^”\"'\s，。、的]+)", scope)
            if mk:
                keyword = self._unquote(mk.group(1))
        return {
            "task": f"在{loc}查找文件",
            "missing_info": [],
            "steps": [{
                "action": "find_files",
                "params": {"directory": str(directory.resolve()),
                           "pattern": pattern, "keyword": keyword, "recursive": True},
                "verify": {"type": "found"},
                "rollback": "",
            }],
        }

    def _mock_parse_batch(self, text: str) -> Optional[Dict]:
        """识别批量改名：文件名查找替换 / 统一编号（支持绝对目录与追问槽位）。"""
        loc = next((w for w in ("下载", "桌面", "文档") if w in text), None)
        dir_path = self._extract_any_dir(text, default_workspace=False)
        has_batch_word = any(k in text for k in (
            "编号", "序号", "前缀", "替换", "换成", "改成", "改为",
            "重命名", "改名", "命名"))
        if dir_path is None and loc is None:
            # 有批量改名动作却没给目录：危险操作不默认扫工作区，先追问目录；
            # 多轮补充“下载文件夹”等槽位后，合并句会重新进入本解析器。
            if not has_batch_word:
                return None
            return self._plan("批量改名", [],
                              ["要批量处理的文件夹（完整路径，或桌面/下载/文档）"])
        if dir_path is None:
            dir_path = config.PLACES[loc]
        directory = str(Path(dir_path).resolve())
        loc_name = loc or Path(directory).name

        # 日期加原名：统一加当天日期前缀（rename_files，而非查找替换）
        if any(k in text for k in ("日期加原名", "加日期", "按日期重命名",
                                    "日期前缀", "原名前加日期", "日期_原名")):
            return {
                "task": f"按日期加原名重命名（{loc_name}）",
                "missing_info": [],
                "steps": [{
                    "action": "rename_files",
                    "params": {"directory": directory, "rule": "日期_原名"},
                    "verify": {"type": "renamed"},
                    "rollback": "按日志把文件名前缀回退为原名",
                }],
            }

        # 统一编号 / 加前缀编号：
        # 『把相册图片统一加前缀“旅行”编号』『重命名为 旅行01 这样的序号』
        if ("编号" in text or "序号" in text or
                ("前缀" in text and any(k in text for k in
                                        ("统一", "批量", "命名", "改名", "加")))):
            prefix = ""
            quoted = self._quoted_values(text)
            if quoted:
                prefix = quoted[0]
            if not prefix:
                mp = re.search(r"前缀\s*[“\"']?([^”\"'\s，。、编号序号]+)", text)
                if mp:
                    prefix = self._unquote(mp.group(1))
            if not prefix:
                mp = re.search(
                    r"(?:重命名|命名|改名)(?:为|成)\s*([^\s，。、]+?)"
                    r"(?:加|带|用)?(?:序号|编号)", text)
                if mp:
                    prefix = mp.group(1).strip()
            prefix = prefix or "文件"
            return {
                "task": f"统一编号批量改名（{loc_name}，前缀 {prefix}）",
                "missing_info": [],
                "steps": [{
                    "action": "batch_rename",
                    "params": {"directory": directory, "mode": "sequence",
                               "pattern": "*", "prefix": prefix,
                               "start": 1, "digits": 2},
                    "verify": {"type": "renamed"},
                    "rollback": "按日志把文件名改回原名",
                }],
            }

        # 查找替换
        if any(k in text for k in ("替换", "换成", "替换成", "替换为", "改成", "改为")):
            m = re.search(
                r"^(.*?)(?:替换成|替换为|替换|换成|改成|改为)\s*([^\s，。、]+)", text)
            if not m:
                return None
            left, right = m.group(1), self._unquote(
                re.split(r"[，。；;]", m.group(2).strip())[0])
            mm = re.search(r"(?:里的|中的|里|文件名中|名字中|名称中)([^\s，。、]+?)$", left)
            if mm:
                find = self._unquote(mm.group(1))
            else:
                find = left
                # 去掉盘符绝对路径，避免把目录当成要替换的文件名片段
                find = re.sub(r"[A-Za-z]:[\\/][^\s，。、；：]+", " ", find)
                for w in ("把", "将", "文件名", "名字", "名称", "桌面", "下载",
                          "文档", "文件", "里", "中", "的"):
                    find = find.replace(w, "")
                find = self._unquote(find.strip())
            if not find or not right:
                return None
            return {
                "task": f"文件名查找替换（{loc_name}）",
                "missing_info": [],
                "steps": [{
                    "action": "batch_rename",
                    "params": {"directory": directory, "mode": "replace",
                               "pattern": "*", "find": find, "replace": right},
                    "verify": {"type": "renamed"},
                    "rollback": "按日志把文件名改回原名",
                }],
            }
        return None

    # ---------------- Mock 辅助 ----------------
    _CELL_ASSIGN_RE = re.compile(
        r"([A-Za-z]{1,3}\d{1,4})\s*"
        r"(?:填入|填写|填上|填|=|是)\s*"
        r"[“\"'‘]?\s*([^”\"'’，,；;]+?)\s*[”\"'’]?"
        r"(?=\s*(?:[，,；;]|$|[A-Za-z]{1,3}\d{1,4}\s*(?:填|=)))")

    def _mock_parse_excel(self, text: str) -> Optional[Dict]:
        """识别 Excel 填表指令，返回 plan；不匹配返回 None。

        支持写法：
        1. 『把张三填入 学生信息.xlsx 的 A2』
        2. 『填写 学生信息.xlsx A2=张三 B2=计算机系』
        3. 『把 成绩表.xlsx 的 A2 填“张三”，B2 填“计算机学院”』（多格、中文引号）
        """
        f = self._extract_file(text, ("xlsx",))

        # 写法1：把<值>填入<文件>的<单元格>
        m = re.search(r"把\s*(.+?)\s*填入\s*(.+?\.xlsx)\s*的\s*([A-Za-z]+\d+)", text)
        if m:
            raw_file = f if f is not None else m.group(2).strip()
            return self._excel_plan(str(raw_file),
                                    [{"address": m.group(3).upper(),
                                      "value": self._unquote(m.group(1))}])

        # 写法2/3：单元格赋值（A2=值，或 A2 填“值”），可一次多格
        pairs = self._CELL_ASSIGN_RE.findall(text)
        if pairs and (f is not None or "xlsx" in text.lower()):
            entries = []
            for addr, val in pairs:
                val = self._unquote(val).strip()
                val = re.sub(r"(吧|呀|啊|呢|哦)$", "", val).strip()
                if val:
                    entries.append({"address": addr.upper(), "value": val})
            if entries:
                raw_file = str(f) if f is not None else ""
                if not raw_file:
                    mf = re.search(r"([^\s，。、]+?\.xlsx)", text, re.IGNORECASE)
                    raw_file = mf.group(1) if mf else "表格.xlsx"
                return self._excel_plan(raw_file, entries)
        return None

    def _excel_plan(self, raw_file: str, entries: List[Dict]) -> Dict:
        """构造 fill_excel 步骤：文件按绝对路径优先，相对路径挂到工作区。"""
        file_path = Path(raw_file)
        if not file_path.is_absolute():
            file_path = config.WORK_ROOT / raw_file
        path = str(file_path.resolve())
        return {
            "task": f"填写 {raw_file}",
            "missing_info": [],
            "steps": [{
                "action": "fill_excel",
                "params": {"file": path, "entries": entries},
                "verify": {"type": "cells_equal", "file": path},
                "rollback": "还原填写前的单元格原值",
            }],
        }

    # ---------------- Mock：文档生成指令 ----------------
    def _mock_parse_document(self, text: str) -> Optional[Dict]:
        """识别文档生成指令，返回 plan；不匹配返回 None。

        支持写法：
        1. 『根据 学生信息.xlsx 生成一份学生个人简介 Word 文档』
        2. 『从 学生信息.xlsx 生成 学生简介.docx』
        字段默认取表头行（第1行）作为 label，第2行作为数据来源。
        """
        if not ("生成" in text and ("文档" in text or "word" in text.lower() or "docx" in text.lower())):
            return None

        # 提取源 xlsx 文件（支持“根据/从/基于/用/依据/利用 …”）
        sf = self._extract_file(text, ("xlsx",))
        mf = re.search(r"(?:根据|从|基于|依据|利用|用)\s*([^\s，。、]+?\.xlsx)",
                       text, re.IGNORECASE)
        if sf is not None:
            raw_source = str(sf)
        elif mf:
            raw_source = mf.group(1).strip()
        else:
            return None

        # 提取标题：『生成一份<标题>文档』或『生成<标题>.docx』
        title = "个人简介"
        mt = re.search(r"生成(?:一份|一个)?\s*(.+?)(?:\s*(?:word|文档|docx))", text, re.IGNORECASE)
        if mt:
            candidate = mt.group(1).strip()
            # 回溯可能把“一份”留在捕获组里，这里再剥一次
            candidate = re.sub(r"^(?:一份|一个|个|份)+", "", candidate).strip()
            if candidate and len(candidate) <= 30:
                title = candidate

        # 输出文件名：标题 + .docx
        output_name = f"{title}.docx"
        mo = re.search(r"生成\s*([^\s，。、]+?\.docx)", text, re.IGNORECASE)
        if mo:
            output_name = mo.group(1).strip()

        # 解析路径
        source_path = Path(raw_source)
        if not source_path.is_absolute():
            source_path = config.WORK_ROOT / raw_source
        output_path = config.WORK_ROOT / output_name

        # 默认字段：从表头读取 label，数据在第2行
        fields = self._read_excel_fields(source_path)
        # 文件暂不可读/表头缺失时，用句中显式点名的字段兜底，
        # 如“用成绩表.xlsx 里的姓名、专业、学号生成文档”。
        if not fields or (len(fields) == 1 and fields[0].get("label") == "内容"):
            named = self._named_doc_fields(text)
            if named:
                fields = named

        return {
            "task": f"根据 {raw_source} 生成 {output_name}",
            "missing_info": [],
            "steps": [{
                "action": "generate_document",
                "params": {
                    "source_file": str(source_path.resolve()),
                    "output_file": str(output_path.resolve()),
                    "title": title,
                    "fields": fields,
                },
                "verify": {"type": "file_exists", "file": str(output_path.resolve())},
                "rollback": "删除生成的文档，恢复备份",
            }],
        }

    def _read_excel_fields(self, file_path: Path) -> List[Dict]:
        """读取 Excel 表头（第1行）作为字段 label，数据单元格固定在第2行。"""
        try:
            import openpyxl
            wb = openpyxl.load_workbook(file_path)
            ws = wb.active
            fields = []
            for col in range(1, ws.max_column + 1):
                label = ws.cell(row=1, column=col).value
                if label:
                    cell_addr = openpyxl.utils.get_column_letter(col) + "2"
                    fields.append({"label": str(label), "cell": cell_addr})
            wb.close()
            return fields
        except Exception:  # noqa: BLE001
            return [{"label": "内容", "cell": "A2"}]

    @staticmethod
    def _named_doc_fields(text: str) -> List[Dict]:
        """从“用 X.xlsx 里的姓名、专业、学号生成文档”提取显式字段名。"""
        m = re.search(
            r"\.xlsx[^。；;]*?里的\s*([^。；;]+?)"
            r"(?:生成|制作|做一|输出|导出|写一)", text, re.IGNORECASE)
        if not m:
            return []
        raw = m.group(1)
        parts = re.split(r"[、,，；;和\s]+", raw)
        labels, seen = [], set()
        for p in parts:
            p = LLMClient._unquote(p).strip()
            # 去掉“等信息/等字段/这些列”等尾巴
            p = re.sub(r"(等)?(信息|字段|数据|内容|列|资料)+$", "", p).strip()
            if p and 1 < len(p) <= 12 and p not in seen:
                seen.add(p)
                labels.append(p)
        fields = []
        for i, label in enumerate(labels[:26]):
            col = chr(ord("A") + i)
            fields.append({"label": label, "cell": f"{col}2"})
        return fields

    def _extract_source(self, text: str):
        """返回 (地点词, 通配符)；无法识别返回 (None, None)。"""
        low = text.lower()
        loc = next((w for w in LOCATION_WORDS if w in text), None)
        ext = next((k for k in EXT_MAP if k.lower() in low), None)
        return loc, (EXT_MAP[ext] if ext else None)

    def _extract_dest(self, text: str) -> Optional[str]:
        """提取『到XXX文件夹』中的目标文件夹名。

        优先匹配带『文件夹』后缀的写法；其次兼容『移到下载』这类
        不带后缀的写法（以标点/连接词/句尾为边界）。
        """
        m = re.search(r"到\s*([^，。,\s]+?)\s*文件夹", text)
        if m:
            return m.group(1).strip()
        m = re.search(r"到\s*([^，。,\s]+?)(?:[，。]|并|且|然后|$)", text)
        if m:
            return m.group(1).strip()
        return None
