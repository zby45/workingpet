# -*- coding: utf-8 -*-
"""本地网页管理后台（只读，标准库，离线可用）。

通过内置 http.server 在本机起一个端口，浏览器查看长期记忆、最近召回、
情绪快照、任务历史与当前连接/配置状态。只读，不跨线程写 SQLite，避免并发风险。
"""
import json
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import workingpet.core.config as config
_server = None
_lock = threading.Lock()
_agent = None


def _fmt_ts(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return str(ts or "")


def _collect() -> dict:
    agent = _agent
    facts = agent.list_memory() if agent else []
    recalled = getattr(agent, "last_recalled", []) or []
    raw_emotions = agent.list_emotion_logs(30) if agent else []
    raw_tasks = agent.list_task_history(30) if agent else []
    emotions = [{
        "source": e.get("source", ""),
        "kind": e.get("user_kind", ""),
        "label": e.get("user_label", ""),
        "pet_emotion": e.get("pet_emotion", ""),
        "snapshot": e.get("snapshot", ""),
        "tone": e.get("tone", ""),
        "created_at": _fmt_ts(e.get("created_at")),
    } for e in raw_emotions]
    tasks = [{
        "request": t.get("request", ""),
        "status": t.get("status", ""),
        "summary": t.get("summary", ""),
        "created_at": _fmt_ts(t.get("created_at")),
    } for t in raw_tasks]
    cfg = config.load_llm_config()
    llm = getattr(agent, "llm", None)
    mock = bool(getattr(llm, "use_mock", True))
    return {
        "version": config.VERSION,
        "config": {
            "mock": mock,
            "base_url": config.LLM_BASE_URL,
            "model": config.LLM_MODEL,
            "has_key": bool(config.LLM_API_KEY),
            "wake_enabled": config.WAKE_ENABLED,
            "wake_word": config.WAKE_WORD,
            "tts_enabled": bool(cfg.get("tts_enabled", False)),
            "asr_language": cfg.get("asr_language", "zh-CN"),
            "vision_model": cfg.get("vision_model", ""),
        },
        "facts": facts,
        "recalled": recalled,
        "emotions": emotions,
        "tasks": tasks,
    }


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默访问日志
        pass

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/data":
            body = json.dumps(_collect(), ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", body)
        elif path == "/":
            self._send(200, "text/html; charset=utf-8", _PAGE.encode("utf-8"))
        else:
            self._send(404, "text/plain; charset=utf-8", b"Not Found")

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_dashboard(agent=None, port: int = 8765,
                    open_browser: bool = True) -> str:
    """启动（或复用）本地后台服务，返回访问 URL。

    首次启动在 port 起线程；端口被占用时自动顺延 6 个端口。
    """
    global _server, _agent
    with _lock:
        _agent = agent
        if _server is None:
            srv = None
            chosen = None
            for p in range(port, port + 6):
                try:
                    srv = ThreadingHTTPServer(("127.0.0.1", p), _Handler)
                    chosen = p
                    break
                except OSError:
                    continue
            if srv is None:
                raise RuntimeError("本地后台端口均被占用，无法启动管理后台。")
            srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            _server = srv
            url = f"http://127.0.0.1:{chosen}/"
        else:
            url = f"http://127.0.0.1:{_server.server_address[1]}/"
    if open_browser:
        webbrowser.open(url)
    return url


_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WorkingPet 管理后台</title>
<style>
  :root{--line:#e5e1d8;--bg:#f7f6f2;--card:#fff;--ink:#2d2d2d;--sub:#6b675f;--accent:#002fa7;}
  *{box-sizing:border-box;}
  body{margin:0;font-family:"Microsoft YaHei",system-ui,sans-serif;background:var(--bg);color:var(--ink);}
  header{padding:18px 24px;background:var(--card);border-bottom:1px solid var(--line);}
  header h1{margin:0 0 4px;font-size:18px;}
  header .meta{font-size:12px;color:var(--sub);}
  .wrap{max-width:1080px;margin:0 auto;padding:20px 24px;}
  .grid{display:grid;grid-template-columns:repeat(2,1fr);gap:16px;}
  @media(max-width:820px){.grid{grid-template-columns:1fr;}}
  section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;}
  section h2{margin:0 0 12px;font-size:14px;}
  .tags{display:flex;flex-wrap:wrap;gap:8px 16px;font-size:12.5px;color:var(--sub);}
  .tags b{color:var(--ink);}
  ul{list-style:none;margin:0;padding:0;}
  li{padding:9px 0;border-top:1px solid var(--line);font-size:12.5px;}
  li:first-child{border-top:none;}
  .content{line-height:1.55;}
  .sub{margin-top:3px;font-size:11.5px;color:var(--sub);}
  .badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin-right:6px;}
  .b-on{background:#e6f4ea;color:#1e7a3c;}
  .b-off{background:#f0eee9;color:#8a867c;}
  .empty{color:var(--sub);font-size:12px;padding:8px 0;}
  .pill{font-size:11px;border:1px solid var(--line);border-radius:8px;padding:1px 7px;color:var(--sub);}
  footer{max-width:1080px;margin:0 auto;padding:0 24px 24px;font-size:11px;color:var(--sub);}
</style>
</head>
<body>
<header>
  <h1>WorkingPet 管理后台</h1>
  <div class="meta" id="meta">正在加载…</div>
</header>
<div class="wrap">
  <div class="grid">
    <section>
      <h2>连接与配置</h2>
      <div class="tags" id="config"></div>
    </section>
    <section>
      <h2>最近召回</h2>
      <ul id="recalled"></ul>
    </section>
    <section>
      <h2>长期记忆</h2>
      <ul id="facts"></ul>
    </section>
    <section>
      <h2>情绪快照</h2>
      <ul id="emotions"></ul>
    </section>
    <section style="grid-column:1/-1;">
      <h2>任务历史</h2>
      <ul id="tasks"></ul>
    </section>
  </div>
</div>
<footer>只读视图 · 数据来自本机记忆库，页面每 5 秒自动刷新；不回传 API Key。</footer>
<script>
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function badge(on){return on?'<span class="badge b-on">开</span>':'<span class="badge b-off">关</span>';}
function row(el, items){const ul=document.getElementById(el);ul.innerHTML=items.length?items.map(esc):'<li class="empty">暂无记录</li>';}

async function load(){
  let d;
  try{const r=await fetch('/api/data');d=await r.json();}catch(e){document.getElementById('meta').textContent='后台数据读取失败：'+e;return;}
  const c=d.config;
  document.getElementById('meta').textContent='版本 v'+d.version+' · '+(c.mock?'离线演示模式':'已连接大模型');
  document.getElementById('config').innerHTML=[
    '<span>模式：'+(c.mock?'离线':'在线')+'</span>',
    '<span>模型：<b>'+esc(c.model||'—')+'</b></span>',
    '<span>Key：'+(c.has_key?'已配置':'未配置')+'</span>',
    '<span>唤醒：'+badge(c.wake_enabled)+(c.wake_enabled?' <span class="pill">'+esc(c.wake_word)+'</span>':'')+'</span>',
    '<span>语音播报：'+badge(c.tts_enabled)+'</span>',
    '<span>识别语言：<b>'+esc(c.asr_language)+'</b></span>',
    '<span>视觉模型：<b>'+esc(c.vision_model||'默认')+'</b></span>',
  ].map(x=>'<span>'+x+'</span>').join('');

  row('recalled', d.recalled.map(f=>'<li><div class="content">'+esc(f.content||'')+'</div><div class="sub">'+esc(f.category||'')+' · 来源：'+esc(f.source||'—')+' · 命中 '+esc(f.hits||0)+' 次</div></li>'));
  row('facts', d.facts.map(f=>'<li><div class="content">'+esc(f.content||'')+'</div><div class="sub">'+esc(f.category||'')+' · 来源：'+esc(f.source||'—')+' · 命中 '+esc(f.hits||0)+' 次</div></li>'));
  row('emotions', d.emotions.map(e=>'<li><div class="content">'+esc(e.label||e.kind||'')+' <span class="pill">用户情绪</span> 桌宠心情：'+esc(e.pet_emotion||'—')+'</div><div class="sub">来源：'+esc(e.source||'—')+' · 语气：'+esc(e.tone||'—')+' · 快照：'+esc(e.snapshot||'')+'</div></li>'));
  row('tasks', d.tasks.map(t=>'<li><div class="content">'+esc(t.request||'')+'</div><div class="sub">状态：<span class="pill">'+esc(t.status||'—')+'</span> · '+esc(t.created_at||'')+'</div></li>'));
}
load();
setInterval(load, 5000);
</script>
</body>
</html>"""
