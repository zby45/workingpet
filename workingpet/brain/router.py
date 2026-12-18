# -*- coding: utf-8 -*-
"""意图分类与路由（规则优先、确定性可测；为后续 LLM 分类预留接口）。

把用户输入分到四类：
- desktop_task ：桌面自动化任务（文件 / WPS 表格 / 文档），走规划-确认-执行；
- chat         ：普通闲聊 / 问答，交给大模型直接回答，不碰桌面；
- memory_list  ：询问「你记住了什么」；
- memory_forget：要求「忘掉……」。

规则无法判定时默认走 chat（安全：宁可对话，也不误操作桌面）。
"""
import re
from typing import Tuple

# 强桌面动作词 / 对象词
_DESKTOP_VERBS = [
    "整理", "归档", "归置", "归类", "移动", "移到", "移至", "复制", "拷贝",
    "重命名", "改名", "命名", "新建文件夹", "创建文件夹", "建文件夹",
    "填表", "填写", "填一下", "填入", "录入", "生成", "写一份", "做一份",
    "打开表格", "新建文档",
    # 扩展动作（写文本文件 / 剪贴板 / 启动应用）
    "写到", "写入", "保存到", "保存为", "写进", "新建一个", "创建一个",
    "剪贴板", "抄下来",
    "打开", "启动", "运行",
    # 查找文件 / 文件名替换
    "查找", "找一下", "找下", "搜一下", "搜索", "找出", "找找", "找",
    "替换", "换成", "替换成", "替换为", "改成", "改为",
    # 压缩 / 解压（此前漏判，会被误分到闲聊导致只口头教步骤）
    "压缩", "解压", "解压缩", "打包", "解开压缩",
    # 系统桌面动作
    "锁屏", "锁定电脑", "关机", "定时关机", "取消关机",
    "截图", "截屏", "截个屏", "清空回收站", "回收站", "快捷方式",
    # 读取类 / 浏览器搜索
    "读取文件", "读取表格", "文件内容", "网页搜索", "搜索网页",
    # 第二轮黑盒补充：口语化读取、查重、批量编号、压缩、保存
    "读一下", "读下", "看下", "看一下", "有哪些数据", "写了什么", "汇总",
    "查重", "重复文件", "找重复", "去重", "清理重复", "删掉重复",
    "编号", "前缀", "统一改名", "加前缀",
    "打成", "zip", "压缩包", "保存到", "保存", "抄到",
]
_DESKTOP_OBJECTS = ["文件夹", "pdf", "word", "docx", "excel", "xlsx", "表格",
                    "文档", "桌面", "下载", "论文资料",
                    "txt", "记事本", "计算器", "文件", "软件", "程序",
                    "回收站", "快捷方式", "截图"]

# 创建文件夹的动作词根：配合「文件夹」对象做组合判定，覆盖「建个/弄一个/
# 创建/新建/建一个叫」等口语变体，避免漏到 chat 导致模型只口头教步骤、不真正执行
_FOLDER_ACTION_ROOTS = ["新建", "创建", "建", "弄", "开", "做"]

_FORGET_WORDS = ["忘掉", "忘记", "别再记", "删除记忆", "清除记忆", "别记住"]
_LIST_WORDS = ["你记住了什么", "记住了什么", "你记得什么", "记得我什么",
               "记忆列表", "你都记住", "记住哪些", "记得哪些"]
# 主动记忆写入：「记住：/帮我记住 / 我不吃…」直接落成长期事实
_REMEMBER_PREFIX = ("记住：", "记住，", "记住我", "记得：", "帮我记住", "记住一下")
# 论文检索 / 分析意图：含这些词即走桌面任务（规划 search_papers / analyze_paper）
_PAPER_WORDS = ["论文", "文献", "分析第", "分析这篇", "分析该篇"]

# 出行查询意图：火车票 / 酒店，仅做查询页打开与条件预填（不登录、不代下单、不支付）
_TRAVEL_WORDS = ["火车票", "车票", "高铁", "动车", "车次", "火车",
                 "酒店", "民宿", "订房", "订酒店", "订车票", "住宿"]

# 系统状态查看（只读）
_STATUS_WORDS = ["CPU", "内存占用", "占用多少", "系统状态", "电量", "电池",
                 "磁盘占用", "进程数", "电脑卡不卡", "硬件占用"]

# 待办清单意图
_TODO_WORDS = ["待办", "代办", "提醒我", "记一下", "事项", "做完了", "完成第",
               "待办清单", "待办事项"]

# 文本本地统计 / 大模型处理意图
_TEXT_WORDS = ["字数", "多少字", "行数", "词数", "摘要", "概括", "翻译",
               "润色", "统计文字", "文字处理"]

# 图片批量处理意图
_IMAGE_WORDS = ["图片缩放", "缩小图片", "图片缩小", "改尺寸", "调整尺寸",
                "批量缩放", "缩小", "缩放", "放大",
                "转格式", "图片格式", "转换图片", "图片转"]


class IntentRouter:
    def classify(self, text: str) -> Tuple[str, dict]:
        t = (text or "").strip()
        low = t.lower()

        # 1) 记忆管理
        if any(w in t for w in _FORGET_WORDS):
            return "memory_forget", {"target": self._forget_target(t)}
        if any(w in t for w in _LIST_WORDS) or t.strip() in ("记忆", "你的记忆"):
            return "memory_list", {}
        if t.startswith(_REMEMBER_PREFIX):
            target = re.sub(r"^(帮我)?记住[：:，,]?\s*", "", t).strip()
            return "memory_remember", {"target": target}

        # 2) 桌面任务：动作词命中，或「生成…文档/表格」这类组合
        if any(v in t for v in _DESKTOP_VERBS):
            return "desktop_task", {}
        # Excel 单元格赋值：『A2 填“张三”』『B2=计算机学院』，且提到表格
        if re.search(r"[A-Za-z]{1,3}\d{1,4}\s*(?:填|=|是)", t) and (
                "xlsx" in low or "表格" in t or "excel" in low):
            return "desktop_task", {}
        # 完整盘符路径 + 常见文件操作语义词（读/写/保存/改名/压缩/转换…）
        if re.search(r"[A-Za-z]:[\\/]", t) and any(w in t for w in (
                "读", "看", "写", "保存", "改名", "重命名", "压缩", "解压",
                "转换", "转成", "查重", "重复", "清理", "填", "生成", "复制",
                "移动", "找", "统计", "翻译", "润色")):
            return "desktop_task", {}
        if ("生成" in t or "做" in t) and any(o in low for o in
                                              ("文档", "word", "docx", "表格", "excel")):
            return "desktop_task", {}
        if any(o in low for o in ("pdf", "文件夹")) and any(
                v in t for v in ("收", "捡", "收拾", "清", "分", "挪", "搬")):
            return "desktop_task", {}
        # 文件夹创建：「文件夹」对象 + 明确的创建类动作词根，即桌面任务
        if "文件夹" in t and any(root in t for root in _FOLDER_ACTION_ROOTS):
            return "desktop_task", {}
        # 论文检索 / 分析
        if any(w in t for w in _PAPER_WORDS):
            return "desktop_task", {}
        # 出行查询（火车票 / 酒店，仅查询预填）
        if any(w in t for w in _TRAVEL_WORDS):
            return "desktop_task", {}
        # 系统状态 / 待办 / 文本处理 / 图片批量处理
        if any(w in t for w in _STATUS_WORDS):
            return "desktop_task", {}
        if any(w in t for w in _TODO_WORDS):
            return "desktop_task", {}
        if any(w in t for w in _TEXT_WORDS):
            return "desktop_task", {}
        if any(w in t for w in _IMAGE_WORDS):
            return "desktop_task", {}
        # 组合：图片/照片 + 转换格式或尺寸调整（含 jpg/png/webp 后缀）
        if any(img in t for img in ("图片", "照片")) and any(
                act in low for act in
                ("转", "格式", "缩放", "缩小", "放大", "尺寸", "jpg", "png", "webp")):
            return "desktop_task", {}

        # 3) 其余按闲聊处理
        return "chat", {}

    @staticmethod
    def _forget_target(text: str) -> str:
        """从『忘掉 XXX』里抽出要遗忘的对象。"""
        for w in _FORGET_WORDS:
            if w in text:
                tail = text.split(w, 1)[1]
                tail = re.sub(r"^[掉了一下把关于那这条些个的]+", "", tail)
                tail = tail.strip(" ，。,.!！?？")
                return tail
        return ""
