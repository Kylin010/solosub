"""Only on a user click. Never attach a selected file, prompt, transcript, or reference."""

from __future__ import annotations

import tempfile
import wave
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

import requests

from ..network import http

from .. import dialogue, runs, speaker
from . import models
from .keys import Credentials
from .neon_cli import NeonError
from .providers import Domestic, ServiceError, parse_json


def _money(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite():
            raise ValueError
        return f"{n:.4f}"
    except (InvalidOperation, ValueError, ArithmeticError) as e:
        raise ValueError("未返回可靠金额。") from e


def _balance_get(url, key):
    if url not in (
        "https://api.deepseek.com/user/balance",
        "https://openrouter.ai/api/v1/key",
        "https://openrouter.ai/api/v1/credits",
    ):
        raise ValueError("未授权的余额接口。")
    try:
        r = http("get",
            url,
            headers={"Authorization": "Bearer " + key},
            allow_redirects=False,
            timeout=(7, 14),
        )
        if r.status_code != 200:
            raise ServiceError(
                "余额查询 HTTP " + str(r.status_code) + "，请检查权限或打开费用中心。"
            )
        return r.json()
    except (requests.RequestException, ValueError) as e:
        raise ServiceError("未取得余额回执，请稍后再试。") from e


def balance(vendor, key):
    if vendor == "DeepSeek":
        info = _balance_get("https://api.deepseek.com/user/balance", key)
        sums = [
            str(x["currency"]) + " " + _money(x["total_balance"])
            for x in info.get("balance_infos", [])
            if x.get("currency") in ("CNY", "USD")
            and x.get("total_balance") is not None
        ]
        if not sums:
            raise ServiceError("余额不可用，请到费用中心核对。")
        return (
            "账户余额  "
            + "  ·  ".join(sums)
            + ("  ·  暂不可用" if info.get("is_available") is False else "")
        )
    if vendor == "OpenRouter":
        state = _balance_get("https://openrouter.ai/api/v1/key", key).get("data", {})
        if state.get("is_management_key") is True:
            data = _balance_get("https://openrouter.ai/api/v1/credits", key).get(
                "data", {}
            )
            if (
                data.get("total_credits") is not None
                and data.get("total_usage") is not None
            ):
                return "账户可用额度  USD " + _money(
                    Decimal(str(data["total_credits"]))
                    - Decimal(str(data["total_usage"]))
                )
        remaining = state.get("limit_remaining")
        return (
            "当前密钥剩余额度  USD " + _money(remaining)
            if remaining is not None
            else "密钥未返回独立限额，账户余额请到费用中心查看。"
        )
    raise ServiceError("请在服务商费用中心查看余额。")


def silence():
    f = BytesIO()
    with wave.open(f, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(bytes(32000))
    return f.getvalue()


def clock_sample():
    """Synthesize two voiced syllables in memory. Silence has no timecodes."""
    import numpy as np

    rate = 16000
    t = np.arange(rate) / rate
    pitch = np.interp(t, [.06, .15, .32, .45, .61, .76, .91], [146, 130, 188, 152, 126, 109, 161])
    phase = np.cumsum(pitch) * (2 * np.pi / rate)
    # Nasal onset, a bright vowel, a short breath and an open-to-rounded glide.
    points = [.07, .12, .17, .36, .48, .67, .80, .91]
    a = np.interp(t, points, [240, 255, 305, 340, 800, 785, 535, 390])
    b = np.interp(t, points, [1150, 1550, 2250, 2320, 1340, 1240, 955, 820])
    env = np.interp(t, [0, .05, .09, .15, .21, .32, .41, .48, .56, .66, .82, .94, 1],
                   [0, 0, .24, .42, .86, .64, 0, 0, .92, .87, .52, 0, 0])
    wavelet = np.zeros_like(t)
    for n in range(1, 34):
        f = pitch * n
        gain = (np.exp(-((f - a) / 115) ** 2) + .58 * np.exp(-((f - b) / 150) ** 2)
                + .28 * np.exp(-((f - 2900) / 230) ** 2) + .2 / n)
        wavelet += gain * np.sin(n * phase)
    breath = np.random.default_rng(17).normal(size=t.shape)
    y = wavelet * env + breath * np.interp(t, [.392, .439, .50, .55], [0, .17, .11, 0])
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(np.rint(y * (24000 / np.max(np.abs(y)))).astype("<i2").tobytes())
    return buf.getvalue()


def check_one(role, r, key, folder):
    client = Domestic(
        Credentials(key, key, key), folder, {"keywords": []}, store=False, text_reason=False
    )
    client.plan[role] = r
    try:
        if role in ("seed", "omni"):
            ans = client.turn(
                role,
                [
                    dialogue.text(
                        "音频连通性测试。这是一秒本地生成的静音，仅回复 OK。"
                    ),
                    speaker.audio_part(silence(), qwen=r.vendor == "Qwen"),
                ],
            )
            if not ans["text"]:
                raise ServiceError("模型回复为空。")
            return "音频输入通过"
        if role == "clock":
            if r.vendor == "Local":
                return "使用本地时间轴"
            result = client.clock(clock_sample())
            if not result.get("text") or not result.get("words"):
                raise ServiceError("接口有响应，但未返回有效的字词时间，请重试。")
            return "语音识别和字词时间通过"
        if role == "web":
            z, _ = client.search_request(
                {
                    "store": False,
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                dialogue.text(
                                    "连通性测试。只使用一次 web_search 检索 W3C WebVTT 标准。仅答 OK。"
                                )
                            ],
                        }
                    ],
                    "tools": [{"type": "web_search"}],
                    "max_tool_calls": 1,
                    "stream": False,
                    "max_output_tokens": 600,
                    "reasoning": {"effort": "none"},
                },
                48,
            )
            if z.get("status") != "completed":
                raise ServiceError("联网测试没有完成。")
            return "联网工具通过" if runs.searches(z) > 0 else "接口可达，未证实联网"
        result, _ = client.text_request(
            role,
            {
                "messages": [{"role": "user", "content": '只返回 JSON 对象 {"ok":1}'}],
                "thinking": {"type": "disabled"},
                "response_format": {"type": "json_object"},
                "max_tokens": 700,
                "stream": False,
            },
            45,
        )
        parsed = parse_json(result["choices"][0]["message"]["content"])
        if parsed.get("ok") != 1:
            raise ServiceError("模型可达，未返回约定的 JSON。")
        return "文字输入通过"
    finally:
        client.close()


@dataclass(frozen=True)
class Check:
    role: str
    model: str
    ok: bool
    message: str


def results(entries, key, *, cancelled=lambda: False):
    """One tiny request per distinct capability. Keep credentials out of results."""
    seen = set()
    rows = []
    with tempfile.TemporaryDirectory(prefix="solosub-check-") as folder:
        for role, r in entries:
            group = (
                r.vendor,
                r.model,
                r.url,
                "audio"
                if role in ("seed", "omni")
                else "text"
                if role in ("analysis", "text")
                else role,
            )
            if cancelled():
                break
            if group in seen:
                continue
            seen.add(group)
            ok = False
            try:
                msg = check_one(role, r, key, Path(folder))
                ok = msg != "接口可达，未证实联网"
            except (ServiceError, NeonError) as exc:
                msg = str(exc)
            except (KeyError, TypeError, IndexError, AttributeError):
                msg = "测试程序或响应格式异常，请更新 SoloSub 后重试"
            except (OSError, requests.RequestException):
                msg = "连接失败，请检查网络后重试"
            except RuntimeError as exc:
                code = str(exc).rpartition(" ")[2]
                msg = {
                    "401": "接口拒绝了密钥，请检查密钥和服务区域",
                    "403": "接口拒绝访问，请检查模型权限",
                    "429": "接口限流或额度不足，请稍后重试",
                    "ProxyError": "网络连接失败，请检查系统网络设置",
                    "ConnectTimeout": "连接接口超时，请稍后重试",
                    "ReadTimeout": "等待接口返回超时，请稍后重试",
                }.get(code, "接口请求未成功，请稍后重试")
            except ValueError:
                msg = "测试输入或返回格式不正确，请核对模型和接口协议"
            if key and key in msg:
                msg = "服务异常，已隐藏回复。"
                ok = False
            rows.append(Check(role, r.model, ok, msg))
    return rows


def probe(entries, key):
    return "    ".join(
        models.ROLES[item.role][0] + " · " + item.message
        for item in results(entries, key)
    )
