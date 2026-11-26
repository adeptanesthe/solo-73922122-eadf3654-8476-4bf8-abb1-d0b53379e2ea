"""满约束规模基准：证明不展开完整称呼时核对仍然很快。

运行：
    PYTHONPATH=.pydeps:. python3 scripts/benchmark.py
"""

from __future__ import annotations

import random
import time

from app.automaton import build_graph, find_conflict, theoretical_full_readings
from app.parsing import parse_exhibit
from app.store import DictionaryStore

rng = random.Random(7)
SMALL_VOCAB = [f"s{i}" for i in range(12)]


def max_segments(vocab=SMALL_VOCAB):
    segs = []
    for _ in range(12):
        variants = []
        for _ in range(4):
            variants.append(tuple(rng.choice(vocab) for _ in range(4)))
        segs.append(tuple(variants))
    return tuple(segs)


def time_pair_checks(n=200):
    pairs_conflict = 0
    start = time.perf_counter()
    for _ in range(n):
        g1 = build_graph(max_segments())
        g2 = build_graph(max_segments())
        if find_conflict(g1, g2) is not None:
            pairs_conflict += 1
    elapsed = time.perf_counter() - start
    print(f"[pair] {n} 对满规模展品核对耗时 {elapsed:.3f}s "
          f"(平均 {elapsed / n * 1000:.2f} ms/对, 冲突 {pairs_conflict} 对)")


def time_fill_40_and_add():
    store = DictionaryStore(max_exhibits=40)
    t0 = time.perf_counter()
    for i in range(40):
        # 编号不同、随机小词表（可能产生冲突 -> 用 try 包住，只统计成功录入）
        payload = {"id": f"X{i:02d}", "segments": [
            [[f"u{i}_{a}_{b}_{c}" for c in range(1)] for a in range(1)]
            for b in range(12)
        ]}
        # 上面结构不直观，直接构造：12 段每段 1 个含 2 个唯一音节的读法
        payload = {"id": f"X{i:02d}", "segments": [
            [[f"i{i}seg{sg}a", f"i{i}seg{sg}b"]] for sg in range(12)
        ]}
        try:
            store.upsert(parse_exhibit(payload))
        except Exception:
            pass
    t1 = time.perf_counter()
    print(f"[fill] 录入 {store.count()} 件（含核对）耗时 {t1 - t0:.3f}s")

    # 替换一件已有展品（否则第 41 件会被上限拦截），与全部 40 件核对
    candidate = parse_exhibit({"id": "X00", "segments": [
        [list(v) for v in seg] for seg in max_segments()
    ]})
    t2 = time.perf_counter()
    conflict = store.dry_run(candidate)
    t3 = time.perf_counter()
    print(f"[add ] 1 件满规模替换候选 vs {store.count()} 件核对耗时 "
          f"{(t3 - t2) * 1000:.1f} ms, 冲突={conflict is not None}")


def adversarial_pair():
    # 前 11 段全是 a（制造最大乘积可达面），末段用不同终止音节，
    # 迫使搜索遍历大量状态后才给出“两边各漏一个音节”的见证。
    def segs(marker):
        return tuple(
            tuple(("a", "a", "a", "a") for _ in range(4))
            for _ in range(11)
        ) + (((marker,),),)

    g1, g2 = build_graph(segs("x")), build_graph(segs("y"))
    t0 = time.perf_counter()
    w = find_conflict(g1, g2)
    dt = time.perf_counter() - t0
    print(f"[adv ] 对抗对核对耗时 {dt * 1000:.1f} ms, 见证长度="
          f"{len(w.transcription) if w else None}, 类型={w.kind if w else None}")


def graph_stats():
    segs = max_segments()
    g = build_graph(segs)
    combos = theoretical_full_readings(segs)
    print(f"[size] 单件满规模: 完整称呼组合数={combos:,} (=4^12), "
          f"音节图节点={g.nodes}, 边={g.edges}")
    print(f"[size] 冲突乘积状态上界约 "
          f"{(2 * g.nodes) ** 2:,}（含跳过位），与 {combos:,} 次展开形成对比")


if __name__ == "__main__":
    graph_stats()
    time_pair_checks(100)
    adversarial_pair()
    time_fill_40_and_add()
