"""随机 oracle 测试：用“暴力展开全部完整称呼”的结果核对自动机算法。

小规模结构下，暴力展开是可靠基准；随机生成大量展品对，比较：
  1. 是否存在共同命中转写；
  2. 自动机给出的见证串是否真的同时属于两边的匹配语言；
  3. 单展品查询判定是否与暴力集合一致。
"""

from __future__ import annotations

import random

from app.automaton import build_graph, find_conflict_witness, match_transcription
from app.parsing import parse_exhibit, parse_transcription


# --------------------------------------------------------------------------- #
# 暴力基准实现
# --------------------------------------------------------------------------- #


def expand_full_names(segments):
    names = {()}
    for segment in segments:
        nxt = set()
        for base in names:
            for variant in segment:
                nxt.add(base + tuple(variant))
        names = nxt
    return names


def match_language_bruteforce(segments):
    """全称 + 恰好漏一个音节；去掉空转写。"""
    words = set()
    for full in expand_full_names(segments):
        words.add(full)
        for i in range(len(full)):
            words.add(full[:i] + full[i + 1 :])
    words.discard(())
    return words


# --------------------------------------------------------------------------- #
# 随机结构生成
# --------------------------------------------------------------------------- #

SYLLABLES = ["a", "b", "c", "xy", "qing", "tong", "ding"]


def random_segments(rng, max_segments=3):
    n_seg = rng.randint(1, max_segments)
    segments = []
    for _ in range(n_seg):
        n_var = rng.randint(1, 3)
        variants = []
        for _ in range(n_var):
            n_syl = rng.randint(1, 3)
            variants.append(tuple(rng.choice(SYLLABLES) for _ in range(n_syl)))
        segments.append(tuple(variants))
    return tuple(segments)


def test_witness_matches_bruteforce_oracle():
    rng = random.Random(20261126)
    checked_pairs = 0
    conflicts = 0
    for _ in range(3000):
        s1 = random_segments(rng)
        s2 = random_segments(rng)
        lang1 = match_language_bruteforce(s1)
        lang2 = match_language_bruteforce(s2)
        expected_common = lang1 & lang2

        g1 = build_graph(s1)
        g2 = build_graph(s2)
        witness = find_conflict_witness(g1, g2)
        checked_pairs += 1

        if expected_common:
            conflicts += 1
            assert witness is not None, (
                f"漏报冲突！s1={s1} s2={s2} common={sorted(expected_common)[:3]}"
            )
            assert witness in lang1, f"见证串 {witness} 不命中展品1 {s1}"
            assert witness in lang2, f"见证串 {witness} 不命中展品2 {s2}"
        else:
            assert witness is None, f"误报冲突 {witness} for {s1} vs {s2}"

    assert checked_pairs == 3000
    assert conflicts > 100  # 随机小词表下应当出现不少冲突样本


def test_single_match_matches_bruteforce():
    rng = random.Random(424242)
    for _ in range(2000):
        segs = random_segments(rng, max_segments=4)
        lang = match_language_bruteforce(segs)
        g = build_graph(segs)

        # 语言内的串必须命中
        for word in list(lang)[:20]:
            result = match_transcription(g, word)
            assert result in ("exact", "one_syllable_omitted"), (segs, word, result)

        # 随机串与暴力结果一致
        for _ in range(10):
            length = rng.randint(1, 8)
            word = tuple(rng.choice(SYLLABLES + ["zzz", "qq"]) for _ in range(length))
            result = match_transcription(g, word)
            if word in lang:
                assert result is not None
            else:
                assert result is None, (segs, word, result)


def test_known_omission_conflict():
    # E01: qing tong ding；E04: qing ding（一种读法两个音节，单段）
    e01 = ((("qing", "tong"),), (("ding",),))
    e04 = ((("qing", "ding"),),)
    w = find_conflict_witness(build_graph(e01), build_graph(e04))
    assert w == ("qing", "ding")


def test_empty_transcription_never_witness():
    # 两边都是相同的单音节展品：非空 "a" 当然冲突
    s1 = ((("a",),),)
    s2 = ((("a",),),)
    assert find_conflict_witness(build_graph(s1), build_graph(s2)) == ("a",)

    # 读音不同的单音节展品：唯一的共同词只能是“漏掉唯一音节”后的空串，
    # 空转写不允许作为见证 -> None
    s3 = ((("a",),),)
    s4 = ((("b",),),)
    assert find_conflict_witness(build_graph(s3), build_graph(s4)) is None


def test_witness_when_root_accept_config_revisited_with_word():
    # 两边都有一个单音节变体（根 epsilon 闭包即可到 end,d=1），
    # 但单音节互不相同；共同非空见证 "x" 来自 xy / xz 漏尾音节。
    # 乘积状态用 moved 位区分“空路径”和“消费过音节的路径”，
    # 防止同一个 (end,1,end,1) 状态在 depth=0 被访问后阻断正路径。
    s1 = ((("a",), ("x", "y")),)
    s2 = ((("b",), ("x", "z")),)
    w = find_conflict_witness(build_graph(s1), build_graph(s2))
    assert w == ("x",)
    # 非空全称仍然命中查询
    assert match_transcription(build_graph(s1), ("a",)) == "exact"


def test_parse_shapes_equivalent():
    canonical = {
        "id": "X",
        "segments": [[["qing", "tong"], ["qing"]], [["ding"]]],
    }
    p1 = parse_exhibit(canonical)

    object_form = {
        "id": "X",
        "segments": [
            {"readings": [{"syllables": ["qing", "tong"]}, {"syllables": ["qing"]}]},
            {"variants": [["ding"]]},
        ],
    }
    p2 = parse_exhibit(object_form)
    assert p1.segments == p2.segments

    compact = {"id": "X", "segments": ["qing tong / qing", "ding"]}
    p3 = parse_exhibit(compact)
    assert p3.segments == p1.segments

    assert parse_transcription("qing, tong ding") == ("qing", "tong", "ding")
