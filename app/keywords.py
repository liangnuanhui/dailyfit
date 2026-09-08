"""Extract training keywords from YouTube titles."""

from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.request import Request, urlopen


def clean_title(title: str) -> str:
    t = title
    t = re.sub(r"\(LEVEL UP 2\.0 CHALLENGE\)", "", t, flags=re.I)
    t = re.sub(r"\(Level Up 2\.0 Challenge\)", "", t, flags=re.I)
    t = re.sub(r"\| Build Muscle at Home \| FORGE - Day \d+", "", t, flags=re.I)
    t = re.sub(r"\| Build Strength at Home \| FORGE - Day \d+", "", t, flags=re.I)
    t = re.sub(r"\| At Home Muscle Build \| FORGE - Day \d+", "", t, flags=re.I)
    t = re.sub(r"\(HIIT IT HARD[^)]*\)", "", t, flags=re.I)
    t = re.sub(r"HIIT IT HARD[^\n|)]*", "", t, flags=re.I)
    t = re.sub(r"FORGE\s*-\s*Day\s*\d+", "", t, flags=re.I)
    return t


def has_word(t: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(word)}\b", t) is not None


def extract_keywords(title: str, limit: int = 5) -> list[str]:
    t = clean_title(title).lower()
    tags: list[str] = []

    def add(k: str) -> None:
        if k not in tags:
            tags.append(k)

    if "hiit" in t:
        add("hiit")
    if "hyrox" in t:
        add("hyrox")
    if "tabata" in t:
        add("tabata")
    if "dropset" in t:
        add("dropset")
    if "cardio" in t:
        add("有氧")
    if "unilateral" in t:
        add("单侧")
    if "no repeat" in t:
        add("无重复")
    if "no jumping" in t:
        add("无跳跃")
    if "mobility" in t:
        add("活动度")
    if "stretch" in t:
        add("拉伸")
    if "flexibility" in t:
        add("柔韧")
    if "recover" in t or "rest day" in t:
        add("恢复")
    if "combo" in t:
        add("组合")
    if "high intensity" in t or has_word(t, "intense") or has_word(t, "killer"):
        add("高强度")
    if "low impact" in t:
        add("低冲击")
    if "sweaty" in t:
        add("有氧")
    if "full body" in t:
        add("全身")
    if "lower body" in t or "leg day" in t or has_word(t, "legs") or has_word(t, "leg"):
        add("下肢")
    if "upper body" in t:
        add("上肢")
    if "glute" in t:
        add("臀")
    if "hamstring" in t:
        add("腘绳肌")
    if "quad" in t:
        add("股四头")
    if has_word(t, "calf") or has_word(t, "calves"):
        add("小腿")
    if has_word(t, "back"):
        add("背")
    if "bicep" in t:
        add("二头")
    if has_word(t, "push"):
        add("推类")
    if has_word(t, "arms") or has_word(t, "arm"):
        add("手臂")
    if "shoulder" in t:
        add("肩膀")
    if "chest" in t:
        add("胸部")
    if "deep core" in t:
        add("深层核心")
    elif has_word(t, "core"):
        add("核心")
    if has_word(t, "abs"):
        add("腹肌")
    if "no equipment" in t or "bodyweight" in t:
        add("徒手")
    if (
        "dumbbell" in t
        or "with weights" in t
        or "weighted" in t
        or "heavy weights" in t
    ):
        add("负重")
    if "mini band" in t or "booty band" in t:
        add("弹力带")
    if (
        "strength" in t
        or "build muscle" in t
        or "build strength" in t
        or "stronger" in t
        or has_word(t, "strong")
        or "toned" in t
    ):
        add("力量")
    if ("burn" in t or "burning" in t) and "力量" not in tags:
        add("燃脂")
    return tags[:limit]


MODELSCOPE_URL = "https://api-inference.modelscope.cn/v1/chat/completions"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4-Flash-0731"


def _clean_tag(tag: str) -> str:
    t = re.sub(r"\s+", " ", str(tag or "")).strip().strip("\"'`")
    if not t or len(t) > 24:
        return ""
    if t.startswith("http://") or t.startswith("https://"):
        return ""
    return t


def parse_keyword_payload(text: str, limit: int = 8) -> list[str]:
    """Pull a JSON string array out of model output. Tags are free-form."""
    raw = (text or "").strip()
    if not raw:
        return []
    start = raw.find("[")
    end = raw.rfind("]")
    blob = raw[start : end + 1] if start != -1 and end > start else raw
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        parts = re.findall(r"[\"']([^\"']+)[\"']", raw)
        data = parts
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        tag = _clean_tag(item)
        if tag and tag not in out:
            out.append(tag)
        if len(out) >= limit:
            break
    return out


def _message_text(data: dict[str, Any]) -> str:
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    return (msg.get("content") or msg.get("reasoning_content") or "") or ""


def _modelscope_chat(title: str) -> dict[str, Any]:
    token = os.environ.get("MODELSCOPE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("MODELSCOPE_TOKEN missing")
    model = os.environ.get("MODELSCOPE_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    body = {
        "model": model,
        "stream": False,
        "temperature": 0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是健身视频标签器。只根据标题提取 3 到 8 个简短关键词，中英文均可。"
                    "不要使用固定词表，按部位、器械、风格、训练类型如实概括。"
                    "只输出 JSON 字符串数组，不要解释、不要 markdown。"
                ),
            },
            {"role": "user", "content": (title or "")[:300]},
        ],
    }
    req = Request(
        MODELSCOPE_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            # 唯一一处曾经发默认 UA 的出站请求。默认 UA 里带 Python 版本号
            # （`Python-urllib/3.x`），运行时一升级它就跟着变——而这个项目已经
            # 被 UA 敏感性咬过一次（见 providers/bilibili.py 顶部注释）。钉死它，
            # 换 Python 版本对出站行为就是零影响。
            "User-Agent": "ForgeBoard/1.0 (+https://workout.251125.xyz)",
        },
        method="POST",
    )
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def refine_keywords(title: str, limit: int = 8) -> list[str]:
    """Prefer ModelScope tags from the title; fall back to local title rules."""
    fallback = extract_keywords(title, limit=limit)
    if not os.environ.get("MODELSCOPE_TOKEN", "").strip():
        return fallback
    try:
        data = _modelscope_chat(title)
        tags = parse_keyword_payload(_message_text(data), limit=limit)
        if tags:
            return tags
    except Exception:
        return fallback
    return fallback


def extract_day_label(title: str) -> int | None:
    m = re.search(r"\bday\s*(\d+)\b", title, flags=re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"\bDAY\s*(\d+)\b", title)
    if m:
        return int(m.group(1))
    return None


def duration_from_title(title: str) -> int | None:
    """Fallback minutes from title like '35 MIN' → seconds."""
    m = re.search(r"(\d+)\s*min\b", title, flags=re.I)
    if m:
        return int(m.group(1)) * 60
    return None
