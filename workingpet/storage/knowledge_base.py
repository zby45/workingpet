# -*- coding: utf-8 -*-
"""轻量本地资料问答：关键词检索 + 大模型作答（轻 RAG，无需向量库）。

支持 txt/md/json/csv 直接读取，docx 用 python-docx，pdf 需 PyMuPDF（可选）。
索引与分块结果存 agent_data/kb_index.json。
"""
import json
import re
from pathlib import Path

import workingpet.core.config as config
CHUNK = 500
TOP_K = 5


def _index_file():
    return Path(config.DATA_DIR) / "kb_index.json"


def _read_docx(p):
    try:
        from docx import Document
        d = Document(str(p))
        return "\n".join(par.text for par in d.paragraphs if par.text.strip())
    except Exception:
        return ""


def _read_pdf(p):
    try:
        import fitz
        doc = fitz.open(str(p))
        return "\n".join(page.get_text() for page in doc)
    except Exception:
        return ""


def _extract(p):
    suf = p.suffix.lower()
    if suf in (".txt", ".md", ".json", ".csv"):
        try:
            return p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""
    if suf == ".docx":
        return _read_docx(p)
    if suf == ".pdf":
        return _read_pdf(p)
    return ""


def build_index(folder):
    folder = Path(folder)
    chunks = []
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        text = _extract(p)
        if not text or not text.strip():
            continue
        text = re.sub(r"\s+", " ", text)
        for i in range(0, len(text), CHUNK):
            seg = text[i:i + CHUNK].strip()
            if seg:
                chunks.append({"source": str(p), "text": seg})
    data = {"folder": str(folder), "chunks": chunks}
    f = _index_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return len(chunks)


def _tokens(s):
    return re.findall(r"[a-z0-9]+|[一-鿿]", s.lower())


def search(question, k=TOP_K):
    f = _index_file()
    if not f.exists():
        return []
    data = json.loads(f.read_text(encoding="utf-8"))
    q = _tokens(question)
    scored = []
    for ch in data["chunks"]:
        toks = _tokens(ch["text"])
        if not toks:
            continue
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        score = sum(tf.get(t, 0) for t in q)
        if score:
            scored.append((score, ch))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:k]]


def answer(question, llm):
    hits = search(question)
    if not hits:
        return "资料里没有找到和“%s”相关的内容。" % question
    context = "\n\n".join("【%s】%s" % (Path(c["source"]).name, c["text"])
                          for c in hits)
    # 在线模式：交大模型依据材料作答。
    if llm is not None and not getattr(llm, "use_mock", False):
        system = ("你是资料问答助手。只能依据下面给出的材料回答问题，材料里没有的"
                  "内容要明确说没有，不要编造；回答简洁并标注来源文件名。")
        return llm.chat(question, system=system,
                        extra_context="参考材料：\n" + context)
    # 离线兜底：不调用大模型，直接汇总检索到的本地片段并标注来源，
    # 保证未配置模型时问答仍能返回资料内容，而不是普通闲聊。
    return ("（离线模式，未调用大模型）根据检索到的本地资料：\n" + context)
