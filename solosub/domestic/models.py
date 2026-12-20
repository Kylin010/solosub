"""Explicit provider and protocol selection. Saved plans contain no credentials."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .. import api, dialogue, qwen, text_review
from .keys import STORE

SETTINGS = STORE / "studio-models-v1.json"
SEED = "doubao-seed-2-2-turbo-261215"
ARK = "https://ark.cn-beijing.volces.com/api/v3"
ASTRA = "https://api.openai.com/v1/responses"
MIMO = "https://api.xiaomimimo.com/v1/chat/completions"
ROUTER = "https://openrouter.ai/api/v1/chat/completions"
NEON = "gemini-4-neon-xhigh"
ROLES = {
    "seed": ("主听", "听原声，生成主稿并复听疑点"),
    "omni": ("对照听写", "独立听写，发现漏句和错词"),
    "clock": ("字级时间", "提供识别结果和时间戳，辅助本地对齐"),
    "web": ("联网核词", "检索作品资料，核实专名和疑词"),
    "analysis": ("全文检查", "规划查词，筛词并找出可疑表达"),
    "text": ("最终裁决", "根据听稿和上下文选词，检查全文、标点和断句"),
}
NAMES = {
    "Doubao": "豆包 · 火山方舟",
    "Qwen": "千问 · AI 平台",
    "DeepSeek": "DeepSeek",
    "MiMo": "小米 MiMo",
    "OpenRouter": "OpenRouter",
    "Astra": "OpenAI · Astra",
    "Neon": "Neon · agy CLI",
    "Local": "本地对齐",
    "Responses": "自定义 Responses",
    "Chat": "自定义 Chat",
}
CHOICES = {
    "seed": (
        "Doubao",
        "Qwen",
        "MiMo",
        "Astra",
        "Neon",
        "OpenRouter",
        "Responses",
        "Chat",
    ),
    "omni": (
        "Qwen",
        "Doubao",
        "MiMo",
        "Astra",
        "Neon",
        "OpenRouter",
        "Responses",
        "Chat",
    ),
    "clock": ("Qwen", "Local"),
    "web": ("Qwen", "Astra", "Responses"),
    "analysis": (
        "DeepSeek",
        "Qwen",
        "Doubao",
        "MiMo",
        "Astra",
        "OpenRouter",
        "Chat",
        "Responses",
    ),
    "text": (
        "DeepSeek",
        "Qwen",
        "Doubao",
        "MiMo",
        "Astra",
        "OpenRouter",
        "Chat",
        "Responses",
    ),
}
CUSTOM = {"Chat", "Responses"}
# Only provisioning/help URLs. Inference and billing calls use separate fixed origins.
LINKS = {
    "Doubao": (
        "https://console.volcengine.com/ark/region:cn-beijing/apiKey",
        "https://console.volcengine.com/finance/overview",
        "https://console.volcengine.com/ark/region%3Acn-beijing/docs/activation-management",
    ),
    "Qwen": (
        "https://platform.qianwenai.com/home/api-keys",
        "https://usercenter2.aliyun.com/",
        "https://platform.qianwenai.com/docs/api-reference/preparation/api-key",
    ),
    "DeepSeek": (
        "https://platform.deepseek.com/api_keys",
        "https://platform.deepseek.com/usage",
        "https://api-docs.deepseek.com/zh-cn/",
    ),
    "MiMo": (
        "https://platform.xiaomimimo.com/",
        "https://platform.xiaomimimo.com/",
        "https://platform.xiaomimimo.com/docs/",
    ),
    "OpenRouter": (
        "https://openrouter.ai/settings/keys",
        "https://openrouter.ai/settings/credits",
        "https://openrouter.ai/docs",
    ),
    "Astra": (
        "https://platform.openai.com/api-keys",
        "https://platform.openai.com/settings/organization/billing/overview",
        "https://developers.openai.com/api/docs/models/gpt-6.3-astra",
    ),
    "Neon": (
        "https://antigravity.google/docs/install/?tab=cli",
        "https://antigravity.google/",
        "https://antigravity.google/docs/cli/headless/",
    ),
}


def choices(role, vendor):
    if vendor == "Qwen":
        return [qwen.ASR_MODEL] if role == "clock" else [dialogue.QWEN_MODEL]
    return {
        "Doubao": [SEED],
        "DeepSeek": [text_review.MODEL],
        "MiMo": ["mimo-v2.6-flash", "mimo-v2.6-pro"],
        "OpenRouter": ["xiaomi/mimo-v2.6-flash", "xiaomi/mimo-v2.6-pro"],
        "Astra": [api.MODEL],
        "Neon": [NEON, "gemini-4-neon-high", "gemini-4-neon-medium"],
        "Local": ["OneASR"],
        "Responses": [""],
        "Chat": [""],
    }[vendor]


def agy_path():
    found = shutil.which("agy.exe") or shutil.which("agy")
    if found:
        return found
    p = Path(os.environ.get("LOCALAPPDATA", ".")) / "agy/bin/agy.exe"
    return str(p) if p.is_file() else None


@dataclass(frozen=True)
class Route:
    vendor: str
    model: str
    endpoint: str = ""

    @property
    def name(self):
        return (
            NAMES[self.vendor].split(" · ")[0]
            if self.vendor not in CUSTOM
            else self.model
        )

    @property
    def secret(self):
        if self.vendor in ("Neon", "Local"):
            return ""
        if self.vendor in CUSTOM:
            return (
                "Custom-"
                + hashlib.sha256(
                    (self.vendor + "|" + self.endpoint).encode()
                ).hexdigest()[:20]
            )
        return self.vendor

    @property
    def chat(self):
        return self.vendor in ("DeepSeek", "MiMo", "OpenRouter", "Chat")

    @property
    def url(self):
        if self.vendor in CUSTOM:
            tail = "/chat/completions" if self.chat else "/responses"
            return (
                self.endpoint if self.endpoint.endswith(tail) else self.endpoint + tail
            )
        return {
            "Qwen": dialogue.QWEN_URL,
            "Doubao": ARK + "/responses",
            "Astra": ASTRA,
            "DeepSeek": text_review.ENDPOINT,
            "MiMo": MIMO,
            "OpenRouter": ROUTER,
        }.get(self.vendor, "")


def route(role, vendor, model=None, endpoint=""):
    if role not in ROLES or vendor not in CHOICES[role]:
        raise ValueError("服务与任务不匹配。")
    model = choices(role, vendor)[0] if model is None else model.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,155}", model) or re.search(
        "sk-|Bearer|https?:", model, re.I
    ):
        raise ValueError(ROLES[role][0] + "需要有效模型 ID，不能填密钥或网址。")
    if vendor == "Neon" and not re.fullmatch(
        r"gemini-[0-9.]+-neon-(?:xhigh|high|medium|low)", model
    ):
        raise ValueError("Neon 只允许 agy CLI 的 Neon 模型 ID。")
    if vendor == "Local" and model != "OneASR":
        raise ValueError("本地时间轴使用 OneASR。")
    endpoint = endpoint.strip().rstrip("/")
    if vendor in CUSTOM:
        parsed = urlsplit(endpoint)
        if (
            not parsed.hostname
            or parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or re.search(r"[\s\\]|(?:sk-|Bearer|%40)", endpoint, re.I)
        ):
            raise ValueError(
                "自定义 API 地址请用 HTTPS，不带密钥、查询参数或身份信息。"
            )
        try:
            parsed.port
        except ValueError as e:
            raise ValueError("自定义接口端口无效。") from e
        if (
            vendor == "Chat"
            and endpoint.endswith("/responses")
            or vendor == "Responses"
            and endpoint.endswith("/chat/completions")
        ):
            raise ValueError("自定义 URL 与所选协议不符。")
    elif endpoint:
        raise ValueError("内置服务不允许修改域名，请使用自定义接口和单独的密钥。")
    if role in ("seed", "omni", "clock") and (
        "deepseek" in model.lower() or "deepseek" in endpoint.lower()
    ):
        raise ValueError("DeepSeek 只用于文字任务。")
    return Route(vendor, model, endpoint)


def preset(name="domestic"):
    if name not in ("premium", "domestic"):
        raise ValueError("方案无效。")
    vendors = (
        ("Astra", "Neon", "Local", "Astra", "Astra", "Astra")
        if name == "premium"
        else ("Doubao", "Qwen", "Qwen", "Qwen", "DeepSeek", "DeepSeek")
    )
    return {k: route(k, v) for k, v in zip(ROLES, vendors, strict=True)}


def listening_plan(plan):
    """Share only unchanged primary drafts when the auxiliary clock is disabled."""
    if plan["clock"].vendor == "Local":
        default = preset()
        if {**plan, "clock": default["clock"]} == default:
            return default
    return plan


def resolve(routes=None):
    if routes is None:
        return preset()
    if not isinstance(routes, dict) or set(routes) != set(ROLES):
        raise ValueError("请配置完整的六项任务。")
    result = {}
    for k, r in routes.items():
        if isinstance(r, Route):
            r = asdict(r)
        if not isinstance(r, dict) or set(r) - {"vendor", "model", "endpoint"}:
            raise ValueError("模型文件只允许服务名、模型 ID 和接口地址。")
        result[k] = route(k, r.get("vendor", ""), r.get("model"), r.get("endpoint", ""))
    if result["seed"] == result["omni"]:
        raise ValueError(
            "两路听写使用了同一个模型。请为对照听写另选模型，避免重复计票。"
        )
    return result


def roles_in_use(plan, web=True, auto=True):
    return {
        k: r
        for k, r in plan.items()
        if k not in ("web", "analysis") or (web if k == "web" else auto)
    }


def is_local_plan(plan):
    return all(
        r.vendor in ("Doubao", "Qwen", "MiMo", "DeepSeek", "Local")
        for r in plan.values()
    )


def plan_name(plan):
    if plan == preset("premium"):
        return "Astra + Neon"
    return "国产联合" if is_local_plan(plan) else "自定义联合"


def export(plan):
    return {k: asdict(r) for k, r in resolve(plan).items()}


def load(path=None):
    target = Path(path) if path is not None else SETTINGS
    if path is None and not target.is_file():
        return preset()
    try:
        return resolve(json.loads(target.read_text("utf-8-sig")))
    except (TypeError, ValueError, AttributeError, OSError) as e:
        raise ValueError("读取模型方案失败，请检查配置文件。") from e


def save(plan, path=None):
    file = Path(path) if path is not None else SETTINGS
    dialogue.save(file, export(plan))
