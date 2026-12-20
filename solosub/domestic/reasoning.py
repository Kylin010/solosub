"""Resolve stage-specific reasoning without silently raising a provider's level."""

STAGES = {
    "seed": "主听",
    "omni": "对照听写",
    "review_seed": "主听复核",
    "review_omni": "对照复核",
    "web": "联网检索",
    "analysis": "备词和疑词检查",
    "text": "文字裁决与排版",
}
NAMES = {
    "none": "关闭",
    "low": "低",
    "medium": "中",
    "high": "高",
    "xhigh": "超高",
    "max": "最高",
    "enabled": "开启",
    "provider": "跟随服务",
    "auto": "疑词无结果再深查",
}
LEVELS = {
    "Doubao": ("none", "low", "high", "max"),
    "Qwen": ("none", "low", "medium", "xhigh"),
    "DeepSeek": ("none", "low", "high", "max"),
    "Astra": ("low", "high"),
    "Neon": ("low", "medium", "high", "xhigh"),
    "MiMo": ("none", "enabled"),
    "Responses": ("provider", "low", "medium", "high"),
}


def route(plan, stage):
    return plan[stage.removeprefix("review_")]


def choices(plan, stage):
    vendor = route(plan, stage).vendor
    options = LEVELS.get(vendor, ("provider",))
    if stage == "web" and vendor in ("Qwen", "Astra"):
        options += ("auto",)
    return options


def defaults(plan, opts=None):
    """Normal desktop launch mirrors the low-cost domestic configuration."""
    out = {}
    for stage in STAGES:
        service = route(plan, stage)
        vendor = service.vendor
        levels = choices(plan, stage)
        if vendor == "Neon":
            out[stage] = service.model.rsplit("-", 1)[-1]
            continue
        daily = not opts or (opts.production and opts.model_editor is not False)
        if daily and stage == "analysis":
            # Preparation and evidence selection are lightweight. The deciding
            # model has its own reasoning control, independent of reachability.
            out[stage] = levels[0]
            continue
        if daily and stage == "text" and vendor == "DeepSeek" and (not opts or opts.text_reason):
            out[stage] = "low"
            continue
        if stage in ("analysis", "text"):
            active = opts.text_reason if opts else True
        elif stage == "web":
            active = opts.search_reason if opts else False
        elif stage.startswith("review_"):
            active = (
                opts.review_reason
                if opts and opts.production
                else bool(opts and opts.audio_reason)
            )
        else:
            active = bool(opts and opts.audio_reason)
        if active is None and "auto" in levels:
            value = "auto"
        elif active or (vendor == "Astra" and stage not in ("web", "text", "analysis")):
            value = next(
                (v for v in ("high", "xhigh", "enabled") if v in levels), levels[0]
            )
        else:
            value = levels[0]
        out[stage] = value
    return out


def resolve(plan, opts):
    result = defaults(plan, opts)
    for stage, level in opts.efforts.items():
        if stage not in STAGES:
            raise ValueError(f"推理阶段无效，可选 {', '.join(STAGES)}")
        allowed = choices(plan, stage)
        if level not in allowed:
            raise ValueError(f"{STAGES[stage]}推理档位无效，可选 {', '.join(allowed)}")
        result[stage] = level
    return result


def parse(options):
    result = {}
    for option in options:
        stage, sep, level = option.partition("=")
        if not sep or stage not in STAGES or stage in result:
            raise ValueError("每个推理阶段只能指定一次，请使用 --effort 阶段=档位")
        result[stage] = level
    return result
