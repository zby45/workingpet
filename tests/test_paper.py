# -*- coding: utf-8 -*-
"""论文检索与分析模块测试：网络全部 mock，不依赖真实联网。"""

# 测试已归档到 tests/，先把项目根加入 sys.path，保证可直接 python 运行。
import sys as _wp_sys
from pathlib import Path as _WpPath
_wp_sys.path.insert(0, str(_WpPath(__file__).resolve().parents[1]))
import unittest.mock as mock

import workingpet.execution.actions as actions
import workingpet.integrations.paper_sources as ps
from workingpet.integrations.paper_session import PaperSession, session
from workingpet.execution.runner import run_steps

_ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2101.00001v1</id>
    <title>Sample  Paper One</title>
    <summary>This is abstract one with newline
and extra spaces.</summary>
    <published>2021-01-01T00:00:00Z</published>
    <author><name>Alice A</name></author>
    <author><name>Bob B</name></author>
    <link title="pdf" rel="related" type="application/pdf" href="http://arxiv.org/pdf/2101.00001v1"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/1902.00002v1</id>
    <title>Sample Paper Two</title>
    <summary>Abstract two.</summary>
    <published>2019-02-01T00:00:00Z</published>
    <author><name>Carol C</name></author>
  </entry>
</feed>"""

_OPENALEX_JSON = b"""{
  "results": [
    {
      "id": "https://openalex.org/W123",
      "display_name": "OpenAlex Work",
      "publication_year": 2020,
      "authorships": [{"author": {"display_name": "Dan D"}}],
      "primary_location": {"source": {"display_name": "Conf X"},
                           "pdf_url": "http://x/p.pdf",
                           "landing_page_url": "http://x/landing"},
      "abstract_inverted_index": {"hello": [0], "world": [1]},
      "cited_by_count": 42,
      "open_access": {"oa_url": "http://oa"}
    }
  ]
}"""

# ---- 1. 关键词规范化 ----
assert ps.normalize_keywords("a, b， a;c") == ["a", "b", "c"]
assert ps.normalize_keywords(["x", "x", "y"]) == ["x", "y"]

# ---- 2. arXiv 解析与标准化 ----
with mock.patch("workingpet.integrations.paper_sources._http_get", return_value=_ARXIV_XML):
    arx = ps.search_papers("sample", source="arxiv", limit=10)
assert len(arx) == 2
p0 = arx[0]
assert p0["title"] == "Sample Paper One", p0["title"]          # 空白被规范化
assert p0["authors"] == ["Alice A", "Bob B"]
assert p0["year"] == 2021 and p0["source"] == "arxiv"
assert p0["pdf_url"] == "http://arxiv.org/pdf/2101.00001v1"
assert p0["url"].endswith("2101.00001v1")
assert "newline and extra" in p0["abstract"]                  # 摘要换行被压平

# ---- 3. 年份过滤 ----
with mock.patch("workingpet.integrations.paper_sources._http_get", return_value=_ARXIV_XML):
    recent = ps.search_papers("sample", source="arxiv", year=2020)
assert len(recent) == 1 and recent[0]["year"] == 2021

# ---- 4. OpenAlex 解析与倒排摘要重建 ----
with mock.patch("workingpet.integrations.paper_sources._http_get", return_value=_OPENALEX_JSON):
    oa = ps.search_papers("ow", source="openalex")
assert len(oa) == 1
w = oa[0]
assert w["title"] == "OpenAlex Work" and w["year"] == 2020
assert w["authors"] == ["Dan D"] and w["venue"] == "Conf X"
assert w["abstract"] == "hello world"                          # 倒排索引重建
assert w["cited_by"] == 42 and w["pdf_url"] == "http://x/p.pdf"

# ---- 5. 网络错误被封装并传播 ----
with mock.patch("workingpet.integrations.paper_sources._http_get",
                side_effect=ps.PaperSearchError("被限流")):
    try:
        ps.search_papers("x", source="arxiv")
        raise AssertionError("应抛出 PaperSearchError")
    except ps.PaperSearchError as e:
        assert "限流" in str(e)

# ---- 6. search_papers 动作：成功存会话；失败返回 ok=False ----
with mock.patch("workingpet.integrations.paper_sources._http_get", return_value=_ARXIV_XML):
    r1 = actions.exec_search_papers({"keywords": "sample", "source": "arxiv"})
assert r1["ok"] and len(r1["papers"]) == 2
assert actions.verify_search_papers({}, r1)[0] is True
assert session.count == 2 and session.get_by_index(1)["title"] == "Sample Paper One"
listing = ps.format_paper_list(session.papers)
assert "1." in listing and "分析第 N 篇" in listing

with mock.patch("workingpet.integrations.paper_sources._http_get",
                side_effect=ps.PaperSearchError("被限流")):
    r_bad = actions.exec_search_papers({"keywords": "x"})
assert r_bad["ok"] is False and "限流" in r_bad["detail"]

# ---- 7. analyze_paper 动作：离线模板 + 真实模型两条路径 ----
class _FakeLLM:
    def __init__(self, use_mock=True):
        self.use_mock = use_mock
    def chat(self, *a, **k):
        return "真实模型结构化分析结果"

with mock.patch("workingpet.brain.llm_client.LLMClient",
                lambda *a, **k: _FakeLLM(use_mock=True)):
    r2 = actions.exec_analyze_paper({"index": 1})
assert r2["ok"] and "离线模式" in r2["analysis"]
assert actions.verify_analyze_paper({}, r2)[0] is True

with mock.patch("workingpet.brain.llm_client.LLMClient",
                lambda *a, **k: _FakeLLM(use_mock=False)):
    r3 = actions.exec_analyze_paper({"index": 1, "focus": "创新点"})
assert r3["analysis"] == "真实模型结构化分析结果"

# 无效/缺会话 -> skipped
solo = PaperSession()
with mock.patch("workingpet.execution.actions._locate_target_paper", lambda p: None):
    r4 = actions.exec_analyze_paper({"index": 99})
assert r4.get("skipped") is True and "先检索" in r4["detail"]

# ---- 8. 经 runner 端到端：检索 -> 分析，状态均 ok ----
with mock.patch("workingpet.integrations.paper_sources._http_get", return_value=_ARXIV_XML), \
     mock.patch("workingpet.brain.llm_client.LLMClient",
                lambda *a, **k: _FakeLLM(use_mock=True)):
    rr = run_steps([
        {"action": "search_papers", "params": {"keywords": "sample"}},
        {"action": "analyze_paper", "params": {"index": 1}},
    ])
assert [x["status"] for x in rr] == ["ok", "ok"], [x["status"] for x in rr]
# runner 应把候选 papers 与分析报告 analysis 透传到结果条目，供前端点选/导出
assert rr[0].get("papers") and rr[0]["papers"][0]["title"] == "Sample Paper One"
assert rr[1].get("analysis")

session.clear()
print("test_paper 全部断言通过")
