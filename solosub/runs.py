"""Per-run controls and anonymous usage accounting, including worker threads."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextvars
import functools
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import dialogue

_active = contextvars.ContextVar("solosub_run", default=None)
_stage = contextvars.ContextVar("solosub_stage", default=None)
_vendor = contextvars.ContextVar("solosub_vendor", default=None)
_operation = contextvars.ContextVar("solosub_operation", default=("", ""))
_receipt = contextvars.ContextVar("solosub_receipt", default=None)
PRICE_DATE = "2026-12-18"
QWEN_SEARCH_CNY = 0.004
# Direct mainland MiMo, regular on-demand chat, CNY per million tokens.
# https://mimo.mi.com/platform/docs/zh-CN/price/pay-as-you-go
MIMO_RATES = {
    "mimo-v2.6-flash": (1.0, 0.02, 2.0),
    "mimo-v2.6-pro": (3.0, 0.025, 6.0),
}


def current_operation():
    """Call-local identifiers only. A different worker may be using the same ledger."""
    role, model = _operation.get()
    return _stage.get(), role, _vendor.get(), model


@contextmanager
def receipt(checkpoint, key):
    """Bind the real transport to its enclosing receipt, including nested recovery calls."""
    token = _receipt.set((checkpoint, key, None) if checkpoint is not None else None)
    try:
        yield
    except Exception as exc:
        # Nested, concurrent calls cannot rely on a shared last transport.
        request = _receipt.get()
        problem = exc if isinstance(exc, BrokenPipeError) else exc.__cause__
        if (request and request[2] and isinstance(problem, BrokenPipeError)
                and not hasattr(problem, "solosub_transport")):
            problem.solosub_transport = request[2]
        raise
    finally:
        _receipt.reset(token)


def issuing(transport):
    pending = _receipt.get()
    if pending:
        _receipt.set((pending[0], pending[1], transport))
        pending[0].issue(pending[1], transport)


def transport_failure(transport, kind):
    pending = _receipt.get()
    if pending:
        pending[0].event(transport, kind)


@contextmanager
def model_call(role, model, vendor=None):
    """Report the actual inference lifetime, including error exits, to this run only."""
    callback = getattr(current(), "model_activity", None)
    token = _vendor.set(vendor)
    operation = _operation.set((role, model))
    try:
        if callback:
            callback(role, model, 1)
        yield
    finally:
        _operation.reset(operation)
        _vendor.reset(token)
        if callback:
            callback(role, model, -1)


@contextmanager
def stage(name):
    """Record only a fixed pipeline step, never the user prompt or request body."""
    token = _stage.set(name)
    try:
        yield
    finally:
        _stage.reset(token)


def switches(parser, *, benchmark=False):
    parser.add_argument(
        "--web-search",
        "--web",
        action=argparse.BooleanOptionalAction,
        default=True if benchmark else None,
        help="联网核对作品专名，额外收费。真实对照默认开启，日常制作默认关闭。",
    )
    parser.add_argument(
        "--reasoning",
        action=argparse.BooleanOptionalAction,
        default=True if benchmark else None,
        help="启用推理。关闭后千问和 Flash 不推理，Astra 使用支持的最低档 low。",
    )
    parser.add_argument(
        "--search-domain",
        action="append",
        default=[],
        metavar="HOST",
        help="指定资料站域名，可重复。千问使用检索指令和返回域名核验。",
    )


def choose(prompt, default):
    raw = input(prompt + (" [Y/n] " if default else " [y/N] ")).strip().casefold()
    if not raw:
        return default
    if raw in ("y", "yes", "1", "是", "开", "开启"):
        return True
    if raw in ("n", "no", "0", "否", "关", "关闭"):
        return False
    raise ValueError("请输入 y 或 n，或回车使用默认值。")


class Pool(concurrent.futures.ThreadPoolExecutor):
    """Explicit context propagation. Parallel videos cannot see each other's switches."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)


def current():
    return _active.get()


def measured(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        ledger = Ledger()
        token = _active.set(ledger)
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:
            ledger.finish("failed", type(exc).__name__)
            raise
        else:
            ledger.finish("completed")
            return result
        finally:
            _active.reset(token)

    return wrapped


def searches(response):
    reported = ((response.get("tool_usage") or {}).get("web_search") or {}).get(
        "num_requests"
    )
    if type(reported) is int and reported >= 0:
        return reported
    # Qwen can report several billed searches in a single Responses tool step.
    tools = (response.get("usage") or {}).get("x_tools")
    search = tools.get("web_search") if isinstance(tools, dict) else None
    count = search.get("count") if isinstance(search, dict) else None
    if type(count) is int and count >= 0:
        return count
    return sum(
        x.get("type") == "web_search_call"
        and x.get("status") in (None, "completed")
        and (x.get("action") or {}).get("type", "search") == "search"
        for x in response.get("output", [])
        if isinstance(x, dict)
    )


def _input_details(usage):
    # Chat and Responses report the same counters under different names.
    # A missing field may be supplied by the other format. Never add them.
    return {
        **(usage.get("prompt_tokens_details") or {}),
        **(usage.get("input_tokens_details") or {}),
    }


def estimate(model, usage, search_count=0, *, vendor=None):
    from . import api, qwen, text_review
    from .domestic.providers import SEED_MODEL, price

    if model == SEED_MODEL and vendor in (None, "Doubao"):
        return "CNY", price(usage)

    if model == text_review.MODEL and vendor in (None, "DeepSeek"):
        return "CNY", text_review.estimate(usage)
    if vendor == "MiMo" and model in MIMO_RATES and not search_count:
        prompt = usage.get("prompt_tokens")
        output = usage.get("completion_tokens")
        cached = _input_details(usage).get("cached_tokens", 0)
        if (
            all(type(n) is int and n >= 0 for n in (prompt, output, cached))
            and cached <= prompt
        ):
            regular, hit, generated = MIMO_RATES[model]
            return "CNY", (
                (prompt - cached) * regular + cached * hit + output * generated
            ) / 1_000_000
    if model in (dialogue.QWEN_MODEL, qwen.ASR_MODEL) and vendor in (None, "Qwen"):
        return "CNY", qwen.estimate(usage) + QWEN_SEARCH_CNY * search_count
    if model in (api.MODEL, "gpt-transcribe") and vendor in (None, "Astra"):
        return "USD", api.estimate(usage) + 0.01 * search_count
    return "unpriced", 0


class Ledger:
    def __init__(self):
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.path = None
        self.calls = []
        self.effect = {}
        self.settings = {}
        self.reasoning = None
        self.web_search = False

    def configure(self, folder, *, reasoning, web_search, **options):
        self.reasoning = reasoning
        self.web_search = bool(web_search)
        self.settings = dict(reasoning=reasoning, web_search=self.web_search, **options)
        folder = Path(folder)
        folder.mkdir(exist_ok=True, parents=True)
        now = datetime.now(timezone.utc)  # noqa: UP017 - supports Python 3.10
        self.path = folder / (
            "用量-" + now.strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8] + ".json"
        )
        self.started_at = now.isoformat()
        self.finish("started")

    def capture(self, packet, response, status, seconds):
        # Whitelist numeric counters; never log content, audio, keys, API IDs or the search query.
        body = packet.get("json") or packet.get("data") or {}
        model = body.get("model", "")
        usage = response.get("usage") or {}
        details = _input_details(usage)
        output = (
            usage.get("output_tokens_details")
            or usage.get("completion_tokens_details")
            or {}
        )
        count = searches(response)
        vendor = _vendor.get()
        unit, price = estimate(model, usage, count, vendor=vendor)
        effort = (body.get("reasoning") or {}).get("effort") or body.get(
            "reasoning_effort"
        )
        if (body.get("thinking") or {}).get("type") == "disabled":
            effort = "none"
        state = response.get("status") if status == "ok" else str(status).split(" ")[0]
        choices = response.get("choices") or []
        if choices:
            state = choices[0].get("finish_reason") or state
        is_web = any(t.get("type") == "web_search" for t in body.get("tools", []))
        # Some Responses endpoints report audio only inside their per-step detail array.
        # These are a subset of the input total, never additional billable tokens.
        audio_tokens = details.get("audio_tokens")
        if audio_tokens is None:
            audio_tokens = sum(
                (step.get("input_tokens_details") or {}).get("audio_tokens", 0)
                for step in usage.get("x_details") or []
                if isinstance(step, dict)
            )
        from .live import reported
        record = {
            "stage": _stage.get(),
            "response_model": reported(response.get("model")) or None,
            "usage_reported": bool(usage),
            "vendor": vendor,
            "model": model,
            "effort": effort,
            "status": state or "ok",
            "web_enabled": is_web,
            "elapsed_seconds": round(seconds, 3),
            "web_requests": count,
            "audio_seconds": usage.get(
                "seconds",
                usage.get("duration", 0) if model == "qwen-audio-3.1-asr-flash" else 0,
            ),
            "input": usage.get("input_tokens", usage.get("prompt_tokens", 0)),
            "cached": details.get(
                "cached_tokens", usage.get("prompt_cache_hit_tokens", 0)
            ),
            "audio_input": audio_tokens,
            "audio_cached": details.get("audio_cached_tokens", 0),
            "cache_writes": details.get("cache_write_tokens", 0),
            "output": usage.get("output_tokens", usage.get("completion_tokens", 0)),
            "reasoning_tokens": output.get("reasoning_tokens", 0),
            "currency": unit,
            "estimated": round(price, 9),
            "metered": bool(usage) and unit != "unpriced",
        }
        with self.lock:
            self.calls.append(record)
            self.finish("running")

    def totals(self):
        return {
            "requests": len(self.calls),
            "unmetered": sum(not r["metered"] for r in self.calls),
            "failed": sum(
                r["status"] not in ("completed", "ok", "stop") for r in self.calls
            ),
            "web_requests": sum(r["web_requests"] for r in self.calls),
            "reasoning_tokens": sum(r["reasoning_tokens"] for r in self.calls),
            "current_usd": round(
                sum(r["estimated"] for r in self.calls if r["currency"] == "USD"), 7
            ),
            "current_cny": round(
                sum(r["estimated"] for r in self.calls if r["currency"] == "CNY"), 7
            ),
        }

    def finish(self, status, error=None):
        if not self.path:
            return
        doc = {
            "schema": 1,
            "status": status,
            "error_type": error,
            "started_utc": self.started_at,
            "elapsed_seconds": round(time.monotonic() - self.started, 3),
            "price_date": PRICE_DATE,
            "options": self.settings,
            "totals": self.totals(),
            "effect": self.effect,
            "requests": self.calls,
        }
        dialogue.save(self.path, doc)
