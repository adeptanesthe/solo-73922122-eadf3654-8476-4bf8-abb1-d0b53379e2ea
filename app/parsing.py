"""宽松的输入解析与规范化。

需求里的核心嵌套结构是：
    展品 -> 1..12 段 -> 每段 1..4 种读法 -> 每种读法 1..4 个音节

为了方便不同调用方，本模块同时接受多种常见 JSON 形状（对象/数组、
字符串写法、常见别名字段）。解析结果统一为：

    Segments = tuple[tuple[tuple[str, ...], ...], ...]
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

MAX_EXHIBITS = 40
MAX_SEGMENTS = 12
MAX_VARIANTS = 4
MAX_SYLLABLES = 4

_ID_KEYS = (
    "id",
    "exhibit_id",
    "exhibitId",
    "exhibit_code",
    "code",
    "number",
    "no",
    "编号",
    "展品编号",
)
_NAME_KEYS = ("name", "title", "label", "appellation", "称呼", "名称")
_SEGMENT_KEYS = (
    "segments",
    "parts",
    "sections",
    "groups",
    "segment",
    "segment_readings",
    "appellations",
    "names",
    "段",
    "分段",
)
# 顶层“读法”键：其值通常是“一组完整读法”（二维），需要特殊推断
_READING_KEYS = (
    "readings",
    "variants",
    "options",
    "pronunciations",
    "forms",
    "pronunciation_readings",
    "读法",
    "称呼读法",
)
_VARIANT_KEYS = (
    "readings",
    "variants",
    "options",
    "alternatives",
    "choices",
    "candidates",
    "candidate_readings",
    "pronunciations",
    "alts",
    "alt",
    "reads",
    "names",
    "forms",
    "读法",
)
_SYLLABLE_KEYS = (
    "syllables",
    "syllable",
    "syl",
    "pinyin",
    "sounds",
    "tokens",
    "音节",
)

_SPLIT_RE = re.compile(r"[\s,，、;；]+")
_ALT_SPLIT_RE = re.compile(r"\s*[|/]\s*")


class InputError(ValueError):
    """输入不符合需求约束或无法解析。"""


@dataclass(frozen=True)
class ParsedExhibit:
    raw_id: Any
    name: str | None
    segments: tuple[tuple[tuple[str, ...], ...], ...]

    @property
    def key(self) -> str:
        return id_to_key(self.raw_id)


# --------------------------------------------------------------------------- #
# 基础标量处理
# --------------------------------------------------------------------------- #


def normalize_syllable(value: Any) -> str:
    if isinstance(value, bool):
        raise InputError("音节必须是非空字符串，不能是布尔值")
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise InputError(f"音节必须是字符串，收到 {type(value).__name__}")
    syl = unicodedata.normalize("NFC", value).strip()
    if not syl:
        raise InputError("音节不能为空")
    return syl


def split_syllable_string(text: str) -> list[str]:
    """把 'qing tong' / 'qing,tong' 之类的字符串拆成音节。"""
    return [part for part in _SPLIT_RE.split(text.strip()) if part]


def parse_id(value: Any) -> str | int:
    if isinstance(value, bool):
        raise InputError("展品编号不能是布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise InputError("展品编号必须是整数或非空字符串")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise InputError("展品编号不能为空")
        # 路径参数里的 "01" 保留字符串，"1" 还原成整数 1
        if re.fullmatch(r"-?\d+", text) and str(int(text)) == text:
            return int(text)
        return text
    raise InputError(f"展品编号必须是字符串或整数，收到 {type(value).__name__}")


def coerce_path_id(path_value: str) -> str | int:
    return parse_id(path_value)


def id_to_key(raw_id: Any) -> str:
    return str(raw_id)


def opt_name(raw: dict[str, Any]) -> str | None:
    for key in _NAME_KEYS:
        if key in raw and raw[key] is not None:
            name = raw[key]
            if isinstance(name, str) and name.strip():
                return name.strip()
            return str(name)
    return None


# --------------------------------------------------------------------------- #
# 嵌套结构解析
# --------------------------------------------------------------------------- #


def parse_variant(value: Any) -> tuple[str, ...]:
    """一种读法 -> 1..4 个音节。"""
    if isinstance(value, dict):
        for key in _SYLLABLE_KEYS:
            if key in value:
                return parse_variant(value[key])
        # 也可能直接给了 {"reading": "qing tong"}
        for key in ("reading", "pronunciation", "text", "value", "读法"):
            if key in value:
                return parse_variant(value[key])
        raise InputError(f"读法对象缺少音节字段（可使用 {_SYLLABLE_KEYS} 之一）")

    if isinstance(value, str):
        syllables = tuple(normalize_syllable(s) for s in split_syllable_string(value))
    elif isinstance(value, (list, tuple)):
        collected: list[str] = []
        for item in value:
            if isinstance(item, str):
                collected.extend(split_syllable_string(item))
            else:
                collected.append(normalize_syllable(item))
        syllables = tuple(collected)
    else:
        raise InputError("读法必须是音节数组或空格分隔音节的字符串")

    if not syllables:
        raise InputError("每种读法至少包含 1 个音节")
    if len(syllables) > MAX_SYLLABLES:
        raise InputError(f"每种读法至多 {MAX_SYLLABLES} 个音节，当前 {len(syllables)} 个")
    return syllables


def _parse_segment_dict(seg: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    variants_value: Any = None
    for key in _VARIANT_KEYS:
        if key in seg:
            variants_value = seg[key]
            break
    if variants_value is None:
        # 对象本身可能就是一种读法，例如 {"syllables": ["qing"]}
        return (parse_variant(seg),)
    if not isinstance(variants_value, (list, tuple)):
        # 单个读法（字符串或 {"syllables": ...}）
        return (parse_variant(variants_value),)
    variants = tuple(parse_variant(item) for item in variants_value)
    if not variants:
        raise InputError("每段至少需要 1 种读法")
    if len(variants) > MAX_VARIANTS:
        raise InputError(f"每段至多 {MAX_VARIANTS} 种读法，当前 {len(variants)} 种")
    return variants


def parse_segment(value: Any) -> tuple[tuple[str, ...], ...]:
    """一段 -> 1..4 种读法。"""
    if isinstance(value, dict):
        return _parse_segment_dict(value)

    if isinstance(value, str):
        pieces = [p.strip() for p in _ALT_SPLIT_RE.split(value) if p.strip()]
        if not pieces:
            raise InputError("段内容不能为空")
        variants = tuple(parse_variant(p) for p in pieces)
    elif isinstance(value, (list, tuple)):
        if not value:
            raise InputError("每段至少需要 1 种读法")
        # 若元素是数组/对象，每个元素明确是一种读法
        if any(isinstance(item, (list, tuple, dict)) for item in value):
            variants = tuple(parse_variant(item) for item in value)
        elif any(isinstance(item, str) and _SPLIT_RE.search(item) for item in value):
            # 全标量但至少一个元素是“qing tong”这样的短语串：
            # 更可能是“多个字符串读法”，如 ["qing tong", "qing"]
            variants = tuple(parse_variant(item) for item in value)
        else:
            # 全是单词标量：按最直观的二维写法处理 —— 整个列表是“一种读法”的音节
            # 例如 ["qing", "tong"] => 一种读法 qing tong
            variants = (parse_variant(value),)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        variants = (parse_variant(value),)
    else:
        raise InputError("段必须是读法数组、对象或字符串")

    if not variants:
        raise InputError("每段至少需要 1 种读法")
    if len(variants) > MAX_VARIANTS:
        raise InputError(f"每段至多 {MAX_VARIANTS} 种读法，当前 {len(variants)} 种")
    return variants


def _looks_variant_like(value: Any) -> bool:
    if isinstance(value, str):
        return True
    if isinstance(value, dict):
        return any(k in value for k in _SYLLABLE_KEYS) or any(k in value for k in ("reading", "text"))
    if isinstance(value, (list, tuple)):
        return all(not isinstance(x, (list, tuple, dict)) for x in value)
    return False


def parse_segments(value: Any, *, reading_key_style: bool = False) -> tuple[
    tuple[tuple[str, ...], ...], ...
]:
    if isinstance(value, dict):
        # 允许 {"segments": [...]} 再包一层
        for key in _SEGMENT_KEYS:
            if key in value:
                return parse_segments(value[key])
        raise InputError("找不到 segments 段列表")

    if not isinstance(value, (list, tuple)):
        raise InputError("segments 必须是数组")
    if not value:
        raise InputError("每件展品至少需要 1 段称呼")

    # readings 风格的二维数组：[读法1, 读法2, ...]，整体只有一段、多个变体
    if reading_key_style and all(_looks_variant_like(item) for item in value):
        segment = tuple(parse_variant(item) for item in value)
        if len(segment) > MAX_VARIANTS:
            raise InputError(f"每段至多 {MAX_VARIANTS} 种读法，当前 {len(segment)} 种")
        segments = (segment,)
    elif all(isinstance(item, (str, int, float)) and not isinstance(item, bool) for item in value):
        # 一维标量 segments：每个标量是一个紧凑字符串段，
        # 例如 ["qing tong / qing", "ding"] => 两段，第一段两种读法。
        segments = tuple(parse_segment(item) for item in value)
    else:
        segments = tuple(parse_segment(item) for item in value)

    if not segments:
        raise InputError("每件展品至少需要 1 段称呼")
    if len(segments) > MAX_SEGMENTS:
        raise InputError(f"每件展品至多 {MAX_SEGMENTS} 段，当前 {len(segments)} 段")
    return segments


def extract_segments_raw(raw: dict[str, Any]) -> tuple[Any, bool]:
    for key in _SEGMENT_KEYS:
        if key in raw:
            return raw[key], False
    for key in _READING_KEYS:
        if key in raw:
            return raw[key], True
    raise InputError(
        "请求中缺少 segments（1~12 段）；也可使用 parts/sections 或顶层 readings 字段"
    )


def parse_exhibit(raw: Any, *, fallback_id: Any = None) -> ParsedExhibit:
    if not isinstance(raw, dict):
        raise InputError("展品必须是 JSON 对象，包含编号和 segments 读法")

    # 兼容 {"data": {...}} / {"exhibit": {...}} / {"item": {...}} 外层信封
    has_id = any(k in raw for k in _ID_KEYS)
    has_body = any(k in raw for k in _SEGMENT_KEYS) or any(k in raw for k in _READING_KEYS)
    if not (has_id or has_body):
        for envelope_key in ("exhibit", "item", "data", "payload"):
            inner = raw.get(envelope_key)
            if isinstance(inner, dict):
                return parse_exhibit(inner, fallback_id=fallback_id)

    raw_id: Any = None
    for key in _ID_KEYS:
        if key in raw and raw[key] is not None:
            raw_id = parse_id(raw[key])
            break
    if raw_id is None and fallback_id is not None:
        raw_id = parse_id(fallback_id)
    if raw_id is None:
        raise InputError("缺少展品编号 id")

    segments_raw, reading_style = extract_segments_raw(raw)
    segments = parse_segments(segments_raw, reading_key_style=reading_style)
    name = opt_name(raw)
    return ParsedExhibit(raw_id=raw_id, name=name, segments=segments)


# --------------------------------------------------------------------------- #
# 转写查询解析
# --------------------------------------------------------------------------- #


def parse_transcription(value: Any) -> tuple[str, ...]:
    if value is None:
        raise InputError("转写内容为空")
    if isinstance(value, str):
        tokens = tuple(normalize_syllable(s) for s in split_syllable_string(value))
    elif isinstance(value, (list, tuple)):
        collected: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts = split_syllable_string(item)
                if parts:
                    collected.extend(normalize_syllable(p) for p in parts)
            elif isinstance(item, (list, tuple)):
                # 容忍多包一层
                collected.extend(parse_transcription(item))
            else:
                collected.append(normalize_syllable(item))
        tokens = tuple(collected)
    else:
        raise InputError("转写必须是非空音节数组或空格分隔的拼音字符串")

    if not tokens:
        raise InputError("转写必须包含至少 1 个非空音节")
    return tokens


def extract_query_payload(raw: Any) -> tuple[list[Any] | None, Any]:
    """返回 (批量条目, 单条原始值)。

    批量时第一项非 None；单条时第二项是可交给 parse_transcription 的值。
    """
    # 裸数组：全是标量 => 单条转写；元素全是数组/对象 => 批量
    if isinstance(raw, (list, tuple)):
        if raw and all(isinstance(item, (list, tuple, dict)) for item in raw):
            return list(raw), None
        return None, raw

    if not isinstance(raw, dict):
        # 标量字符串等
        return None, raw

    for batch_key in (
        "queries",
        "transcriptions",
        "transcripts",
        "items",
        "batch",
        "data",
    ):
        if batch_key in raw and isinstance(raw[batch_key], (list, tuple)):
            return list(raw[batch_key]), None

    for key in (
        "transcription",
        "transcript",
        "syllables",
        "query",
        "text",
        "q",
        "input",
        "tokens",
        "sequence",
        "heard",
        "asr",
        "转写",
        "音节",
    ):
        if key in raw and raw[key] is not None:
            return None, raw[key]

    # {"query": ["qing", ...]} 已在上面覆盖；最后尝试整个对象里的数组值
    raise InputError("缺少 transcription/syllables 查询音节")


def query_item_to_raw(item: Any) -> Any:
    """批量条目可能是字符串/数组，或 {"transcription": ...} 对象。"""
    if isinstance(item, dict):
        for key in (
            "transcription",
            "transcript",
            "syllables",
            "query",
            "text",
            "q",
            "input",
            "tokens",
        ):
            if key in item and item[key] is not None:
                return item[key]
        raise InputError("批量查询条目缺少 transcription 字段")
    return item
