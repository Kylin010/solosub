"""Short, user-facing labels for a single request. No payloads or service URLs."""

from __future__ import annotations

import re

from .. import runs
from .models import NAMES, ROLES

NOTICE = "接口提示 · "


class ReceiptError(ValueError):
    """A damaged prior result must not be treated as a successful empty lookup."""


STEPS = {
    "prep-plan": "智能备词 · 规划检索",
    "prep-web": "智能备词 · 联网查词",
    "prep-site": "智能备词 · 限定来源复查",
    "prep-filter": "智能备词 · 筛选词表",
    "glossary": "智能备词 · 联网查词",
    "seed": "听写 · 主听",
    "omni": "听写 · 对照",
    "clock": "对齐 · 字级时间",
    "audit-scan": "复核 · 全文查疑",
    "audit-web": "复核 · 联网核词",
    "audit-site": "复核 · 限定来源复查",
    "audit-spell": "复核 · 外文拼写",
    "audit-localize": "复核 · 官方中文名",
    "judge-localize": "复核 · 同音词语境",
    "judge-seed": "复核 · 主听复听",
    "judge-omni": "复核 · 对照复听",
    "judge-text": "复核 · 文字裁决",
    "final-text": "终审 · 全文核对",
    "final-frame": "终审 · 画面核对",
    "final-evidence": "终审 · 原声核对",
    "layout": "排版 · 断句",
    "local": "本地对轴 · 语音时间参考",
    "align": "本地对轴 · 字级对齐",
}


def call_label(*, model="", vendor="", role="", stage=""):
    current_stage, current_role, current_vendor, current_model = (
        runs.current_operation()
    )
    stage = stage or current_stage
    role = role or current_role
    model = model or current_model
    vendor = vendor or current_vendor
    step = STEPS.get(stage) or ROLES.get(role, ("",))[0]
    provider = NAMES.get(vendor, "").split(" · ")[0]
    # Custom model names must not be an accidental key, path or endpoint.
    if model and (
        not isinstance(model, str)
        or (
            model != "OmniASR CTC" and not re.fullmatch(r"[\w][\w./:@+-]{0,159}", model)
        )
        or re.search(r"(?i)sk-|bearer|://|token=|api_key", model)
    ):
        model = "自定义模型"
    target = " ".join(v for v in (provider, model) if v)
    return " · ".join(v for v in (step, target) if v)


def failure(reason, *, status="", seconds=None, model="", vendor=""):
    label = call_label(model=model, vendor=vendor)
    info = []
    if status and re.fullmatch(r"[A-Za-z]{1,32}|\d{3}", status):
        info.append(status)
    if seconds is not None:
        info.append(f"{seconds:.1f} 秒")
    prefix = f"{label}\n" if label else ""
    detail = f"（{'，'.join(info)}）" if info else ""
    return prefix + reason.rstrip("。") + detail + "。"
