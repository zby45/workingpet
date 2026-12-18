# -*- coding: utf-8 -*-
"""记忆系统测试：存储、召回排序/衰减/强化、任务后提炼去重。"""
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.memory.store import MemoryStore
from workingpet.memory.recall import RecallEngine, tokenize
from workingpet.memory.consolidate import Consolidator


class FakeMockLLM:
    use_mock = True  # 强制走规则提炼


def main():
    tmp = Path(tempfile.mkdtemp())
    store = MemoryStore(tmp / "m.db")
    rec = RecallEngine(store)

    # 1) 短期消息滚动
    for i in range(25):
        store.add_message("user", f"msg{i}")
    deleted = store.prune_messages(keep=20)
    assert deleted == 5, f"应删除5条，实际{deleted}"
    assert len(store.recent_messages(100)) == 20

    # 2) 长期事实：近期高重要性 应排在 陈旧低重要性 之前
    now = time.time()
    old_id = store.add_fact("习惯把PDF文件归类到旧文件夹", category="习惯", importance=1)
    new_id = store.add_fact("习惯把PDF论文归类到论文资料文件夹", category="路径", importance=2)
    # 把 old 的最近命中时间回退 100 天
    store.conn.execute("UPDATE facts SET last_hit_at=?, created_at=? WHERE id=?",
                       (now - 100 * 86400, now - 100 * 86400, old_id))
    store.conn.commit()

    query = "把桌面的PDF整理到论文资料文件夹"
    ranked = rec.recall(query, top_k=5, now=now)
    ids = [f["id"] for f in ranked]
    assert new_id in ids and old_id in ids, "两条相关记忆都应被召回"
    assert ids.index(new_id) < ids.index(old_id), "近期高重要性应排前面"

    # 不相关记忆不应召回
    store.add_fact("喜欢喝冰可乐", importance=0)
    ranked2 = rec.recall(query, top_k=10, now=now)
    assert all("可乐" not in f["content"] for f in ranked2), "无关记忆不应召回"

    # 3) 衰减：陈旧事实分数应明显更低
    old_fact = store.list_facts()
    old = next(f for f in old_fact if f["id"] == old_id)
    new = next(f for f in old_fact if f["id"] == new_id)
    s_old = rec.score(old, tokenize(query), now=now)
    s_new = rec.score(new, tokenize(query), now=now)
    assert s_new > s_old, f"新记忆分数应更高：{s_new} vs {s_old}"

    # 4) 任务后提炼 + 去重强化
    cons = Consolidator(FakeMockLLM(), store)
    request = "把桌面所有PDF归置到论文资料文件夹并重命名"
    plan = {"task": "整理PDF", "steps": []}
    r1 = cons.consolidate_task(request, plan, [{"status": "ok"}])
    assert r1["saved"] >= 1, f"首次应提炼出事实：{r1}"
    n_after_first = len(store.list_facts())
    r2 = cons.consolidate_task(request, plan, [{"status": "ok"}])
    assert r2["saved"] == 0, f"同类任务不应重复插入：{r2}"
    assert r2["reinforced"] >= 1, "重复习惯应被强化"
    assert len(store.list_facts()) == n_after_first, "事实条数不应增加"

    # 5) 主动遗忘：置 active=0
    target = store.list_facts()[0]
    n = store.deactivate_facts([target["id"]])
    assert n == 1
    assert all(f["id"] != target["id"] for f in store.list_facts())

    # 6) 任务记录隔离存放
    tid = cons.record_task(request, plan, [{"status": "ok"}], status="success")
    assert tid > 0 and len(store.list_tasks()) >= 1

    store.close()
    print("[PASS] test_memory：存储/召回排序/衰减/强化/去重/遗忘/任务记录 全部通过")


if __name__ == "__main__":
    main()
