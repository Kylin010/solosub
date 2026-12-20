"""Continue a saved subtitle review without resending audio or other segments."""

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import api, dialogue


def timecode(value):
    if not re.fullmatch(r"(?:\d+:){0,2}\d+(?:\.\d+)?", value):
        raise ValueError("时间格式应为秒数、分:秒或时:分:秒。")
    t = 0
    for field in value.split(":"):
        t = t * 60 + float(field)
    return t


def locate(folder, at):
    candidates = [folder] if folder.is_file() else sorted(folder.glob("*.session.json"))
    for path in candidates:
        data = json.loads(path.read_text("utf8"))
        if data["from"] <= at < data["to"]:
            return path, data
    raise ValueError("这个时间点没有可用的会话记录。")


def send(path, state, question, stage="final"):
    if not dialogue.enabled():
        raise ValueError("SOLOSUB_STORE 已关闭。")
    if not question.strip() or re.search(
        r"sk-[\w-]{18,}|data:audio/|Bearer\s+\S{16,}", question, re.IGNORECASE
    ):
        raise ValueError("请输入不含密钥或媒体数据的问题。")
    saved = state["stages"].get(stage, {})
    log = path.with_name(path.name.replace(".session.json", ".dialogue.json"))
    if log == path:
        raise ValueError("文件名须以 .session.json 结尾。")
    threads = json.loads(log.read_text("utf8")) if log.exists() else {}
    anchor = saved.get("usage", {}).get("history", {})
    root = anchor.get("id")
    if not root:
        raise ValueError("这一段没有保存云端会话，可查看本地文字记录。")
    messages = threads.setdefault(root, [])
    previous = dialogue.response_id(messages[-1]) if messages else root
    if not previous:
        raise ValueError("无法续接上一轮消息。")
    model = anchor.get("model")
    prompt = "请直接回答剪辑师关于这一段的问题，不要修改原文件。" + question
    if model == dialogue.QWEN_MODEL:
        result = dialogue.qwen_ask(
            os.getenv("QWEN_API_KEY"), [dialogue.text(prompt)], previous
        )
    elif model == api.MODEL:
        if not os.getenv("OPENAI_API_KEY"):
            raise ValueError("需要 OPENAI_API_KEY。")
        output, usage = api.ask(
            dict(
                model=model,
                store=True,
                previous_response_id=previous,
                input=prompt,
                reasoning={"effort": api.ASTRA_EFFORT},
                max_output_tokens=api.ASTRA_OUTPUT_LIMIT,
            )
        )
        result = {"text": output, "usage": usage}
    else:
        raise ValueError("不支持保存记录中的模型。")
    messages.append(
        {
            **result,
            "question": question,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
    dialogue.save(log, threads)
    return result


def main():
    parser = argparse.ArgumentParser(description="指定时间点，继续问这一段的校对模型。")
    parser.add_argument("sessions", type=Path, help="单个对话目录或 .session.json 文件")
    parser.add_argument("at", help="秒数或 分:秒")
    parser.add_argument(
        "question", nargs="?", help="留空时仅查看本地结果，发问会使用 API。"
    )
    parser.add_argument(
        "--stage", choices=("initial", "second", "final", "audit"), default="final"
    )
    args = parser.parse_args()
    try:
        path, state = locate(args.sessions, timecode(args.at))
        if not args.question:
            print(state["stages"][args.stage].get("text", "本轮只包含核对标记。"))
            return
        print(send(path, state, args.question, args.stage)["text"])
    except dialogue.MissingParent:
        parser.error("服务端记录已失效。本地稿件仍可读取，不会自动重新上传音频。")
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
