# -*- coding: utf-8 -*-
"""论文数据源客户端：用标准库访问开放学术 API，统一标准化为同一结构。

支持：
- arXiv          ：免费、无需 Key，Atom XML（适合 CS/物理/数学）
- OpenAlex       ：免费、无需 Key，JSON，覆盖广、带引用数
- Semantic Scholar：可选，无 Key 时限流严格（429），失败自动抛出可识别错误

仅依赖标准库（urllib / json / xml），不引入第三方包，便于 PyInstaller 打包。
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Union

USER_AGENT = "WorkingPet/1.1 (academic search; mailto:workingpet@example.com)"
DEFAULT_TIMEOUT = 20

# 数据源标识 -> 中文名
SOURCE_LABELS = {
    "arxiv": "arXiv",
    "openalex": "OpenAlex",
    "semantic_scholar": "Semantic Scholar",
}

_ARXIV_NS = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}


class PaperSearchError(Exception):
    """检索失败的可识别异常，message 为可直接展示给用户的中文说明。"""


# ================= 对外入口 =================

def search_papers(keywords: Union[str, List[str]], source: str = "arxiv",
                  limit: int = 10, year: Optional[int] = None,
                  timeout: int = DEFAULT_TIMEOUT) -> List[Dict]:
    """按关键词检索论文，返回标准化条目列表（按相关度排序）。

    :param keywords: 关键词，字符串（逗号/空格分隔）或列表
    :param source: arxiv / openalex / semantic_scholar
    :param limit: 最多返回条数
    :param year: 仅保留该年份及之后发表的论文（可选）
    """
    kws = normalize_keywords(keywords)
    if not kws:
        raise PaperSearchError("没有有效的检索关键词")
    limit = max(1, min(int(limit or 10), 50))
    source = (source or "arxiv").strip().lower()

    if source == "arxiv":
        papers = _search_arxiv(kws, limit, timeout)
    elif source == "openalex":
        papers = _search_openalex(kws, limit, timeout)
    elif source == "semantic_scholar":
        papers = _search_semantic_scholar(kws, limit, timeout)
    else:
        raise PaperSearchError(f"不支持的数据源：{source}")

    if year:
        papers = [p for p in papers if _paper_year(p) >= int(year)]
    return papers[:limit]


def normalize_keywords(keywords: Union[str, List[str]]) -> List[str]:
    """把字符串/列表形式的关键词拆成去重后的关键词列表。"""
    if isinstance(keywords, (list, tuple)):
        raw = [str(k) for k in keywords]
    else:
        raw = re.split(r"[,，;；\s]+", str(keywords))
    out: List[str] = []
    for k in raw:
        k = k.strip()
        if k and k not in out:
            out.append(k)
    return out


# ================= 网络辅助 =================

def _http_get(url: str, timeout: int, accept: str = "*/*") -> bytes:
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise PaperSearchError("该数据源当前请求过多（被限流），请稍后再试或换一个数据源")
        raise PaperSearchError(f"数据源返回错误（HTTP {e.code}）")
    except urllib.error.URLError as e:
        raise PaperSearchError(f"无法连接数据源（请检查网络）：{e.reason}")
    except TimeoutError:
        raise PaperSearchError("连接数据源超时，请稍后再试")
    except PaperSearchError:
        raise
    except Exception as e:  # 兜底，避免原始异常穿透到执行层
        raise PaperSearchError(f"检索失败：{e}")


def _clean_ws(text: Optional[str]) -> str:
    """把标题/摘要里的换行与连续空白压成单个空格。"""
    return re.sub(r"\s+", " ", (text or "")).strip()


def _paper_year(paper: Dict) -> int:
    try:
        return int(paper.get("year") or 0)
    except (TypeError, ValueError):
        return 0


def _make_paper(*, paper_id: str, title: str, authors: List[str], year,
                venue: str, abstract: str, url: str, pdf_url: str,
                cited_by: int, source: str) -> Dict:
    return {
        "paper_id": str(paper_id),
        "title": _clean_ws(title),
        "authors": [a for a in authors if a],
        "year": year or "",
        "venue": venue or "",
        "abstract": _clean_ws(abstract),
        "url": url or "",
        "pdf_url": pdf_url or "",
        "cited_by": int(cited_by or 0),
        "source": source,
    }


# ================= arXiv =================

def _search_arxiv(kws: List[str], limit: int, timeout: int) -> List[Dict]:
    query = " AND ".join(f'all:"{k}"' for k in kws)
    params = urllib.parse.urlencode({
        "search_query": query,
        "start": 0,
        "max_results": limit,
        "sortBy": "relevance",
        "sortOrder": "descending",
    })
    url = "http://export.arxiv.org/api/query?" + params
    data = _http_get(url, timeout, accept="application/atom+xml")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise PaperSearchError("arXiv 返回内容无法解析")

    papers: List[Dict] = []
    for entry in root.findall("a:entry", _ARXIV_NS):
        raw_id = entry.findtext("a:id", default="", namespaces=_ARXIV_NS).strip()
        title = entry.findtext("a:title", default="", namespaces=_ARXIV_NS)
        summary = entry.findtext("a:summary", default="", namespaces=_ARXIV_NS)
        published = entry.findtext("a:published", default="", namespaces=_ARXIV_NS)
        authors = [n.text.strip() for n in entry.findall(".//a:author/a:name", _ARXIV_NS)
                   if n.text]
        pdf_url = ""
        for link in entry.findall("a:link", _ARXIV_NS):
            if link.get("title") == "pdf":
                pdf_url = link.get("href", "")
        paper_id = raw_id.rsplit("/", 1)[-1] if raw_id else ""
        year = int(published[:4]) if published[:4].isdigit() else ""
        papers.append(_make_paper(
            paper_id=paper_id, title=title, authors=authors, year=year,
            venue="arXiv", abstract=summary, url=raw_id, pdf_url=pdf_url,
            cited_by=0, source="arxiv"))
    return papers


# ================= OpenAlex =================

def _rebuild_abstract(inverted: Optional[Dict]) -> str:
    """OpenAlex 的摘要是倒排索引 {词: [位置]}，这里还原为正常句子。"""
    if not inverted:
        return ""
    positions = []
    for word, idxs in inverted.items():
        for i in idxs:
            positions.append((i, word))
    positions.sort()
    return " ".join(w for _, w in positions)


def _search_openalex(kws: List[str], limit: int, timeout: int) -> List[Dict]:
    params = urllib.parse.urlencode({
        "search": " ".join(kws),
        "per-page": limit,
        "mailto": "workingpet@example.com",
    })
    url = "https://api.openalex.org/works?" + params
    data = _http_get(url, timeout, accept="application/json")
    try:
        payload = json.loads(data.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise PaperSearchError("OpenAlex 返回内容无法解析")

    papers: List[Dict] = []
    for work in payload.get("results", []) or []:
        loc = work.get("primary_location") or {}
        source_meta = loc.get("source") or {}
        oa = work.get("open_access") or {}
        authors = [a.get("author", {}).get("display_name", "")
                   for a in work.get("authorships", []) or []]
        full_id = work.get("id", "")
        papers.append(_make_paper(
            paper_id=full_id.rsplit("/", 1)[-1] if full_id else "",
            title=work.get("display_name", ""),
            authors=authors,
            year=work.get("publication_year"),
            venue=source_meta.get("display_name", ""),
            abstract=_rebuild_abstract(work.get("abstract_inverted_index")),
            url=loc.get("landing_page_url") or full_id,
            pdf_url=loc.get("pdf_url") or oa.get("oa_url", ""),
            cited_by=work.get("cited_by_count", 0),
            source="openalex"))
    return papers


# ================= Semantic Scholar（可选，容错） =================

def _search_semantic_scholar(kws: List[str], limit: int, timeout: int) -> List[Dict]:
    fields = "title,authors,year,abstract,url,venue,citationCount,externalIds,openAccessPdf"
    params = urllib.parse.urlencode({
        "query": " ".join(kws),
        "limit": limit,
        "fields": fields,
    })
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + params
    data = _http_get(url, timeout, accept="application/json")
    try:
        payload = json.loads(data.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise PaperSearchError("Semantic Scholar 返回内容无法解析")

    papers: List[Dict] = []
    for work in payload.get("data", []) or []:
        ext = work.get("externalIds") or {}
        pdf = work.get("openAccessPdf") or {}
        authors = [a.get("name", "") for a in work.get("authors", []) or []]
        papers.append(_make_paper(
            paper_id=work.get("paperId") or ext.get("DOI", ""),
            title=work.get("title", ""),
            authors=authors,
            year=work.get("year"),
            venue=work.get("venue", ""),
            abstract=work.get("abstract", ""),
            url=work.get("url", ""),
            pdf_url=pdf.get("url", ""),
            cited_by=work.get("citationCount", 0),
            source="semantic_scholar"))
    return papers


def format_paper_list(papers: List[Dict]) -> str:
    """把候选论文格式化为带编号的可读文本（结果框/气泡用）。"""
    if not papers:
        return "没有检索到相关论文，建议换几个更通用的关键词。"
    lines = []
    for i, p in enumerate(papers, start=1):
        authors = "、".join(p["authors"][:3])
        if len(p["authors"]) > 3:
            authors += " 等"
        year = p.get("year") or "年份未知"
        cite = f"，被引 {p['cited_by']}" if p.get("cited_by") else ""
        lines.append(f"{i}. {p['title']}（{authors}，{year}，{SOURCE_LABELS.get(p['source'], p['source'])}{cite}）")
    lines.append("\n回复「分析第 N 篇」（如「分析第 2 篇」），我就对该论文做详细分析。")
    return "\n".join(lines)
