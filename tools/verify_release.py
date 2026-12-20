"""Offline, read-only check of a Windows release tree before making an installer."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from zipfile import ZipFile

if __package__:
    from .release_source import EMPTY_TERMS, check_legal
else:
    from release_source import EMPTY_TERMS, check_legal

WEIGHTS = {
    ".safetensors",
    ".ckpt",
    ".onnx",
    ".pth",
    ".pt",
    ".gguf",
    ".h5",
    ".mlmodel",
    ".tflite",
    ".ggml",
    ".caffemodel",
    ".pb",
    ".model",
    ".weights",
    ".npz",
    ".npy",
    ".onnx_data",
}
PERSONAL = {
    ".wav",
    ".srt",
    ".ass",
    ".m4a",
    ".mp3",
    ".mp4",
    ".mkv",
    ".flac",
    ".mov",
    ".m4v",
    ".vtt",
    ".dpapi",
    ".pem",
    ".pfx",
    ".p12",
    ".key",
    ".env",
    ".sqlite",
    ".db",
    ".log",
}
DENIED = {
    "recordings",
    "tests",
    "benchmarks",
    "outputs",
    "dist",
    "profiles",
    "node_modules",
    ".git",
    ".venv",
    "__pycache__",
    "data-private",
    "credentials",
    "lac_small",
}


def check_name(name):
    name = name.replace("\\", "/").lower()
    if name in {"solosub/_development.pyc", "solosub/_development.py"}:
        raise ValueError("内部更新配置不可随发行包分发。")
    component = name.rsplit("/", 1)[-1]
    if (component in {"oneasr-cli.exe", "oneasr-cli"}
        or component.endswith("-asio.dll")
        or re.fullmatch(r"(?:vcruntime|msvcp|concrt|mfc|vcomp)\d+[^/]*\.dll", component)
        or re.match(r"(?:lib)?x26[45](?:[-.]|$)", component)):
        raise ValueError("公开构建不应包含此外部组件：" + name)
    if name == "runtime/lib/site-packages/certifi/cacert.pem":
        return
    if (
        name.startswith(("resources/", ".tools/oneasr/", ".tools/sensevoice/"))
        or any(part in DENIED for part in name.split("/"))
        or Path(name).suffix in WEIGHTS | PERSONAL
        or re.search(
            r"(?i)(?:model[-.]\d+.*\.bin|pytorch_model\.bin|\.safetensors\.|\.onnx\.|\.speaker\.json|\.labels\.json|\.env($|\.)|^local\.json|^\./|^\.\./|/local\.json)",
            name,
        )
    ):
        raise ValueError("检测到模型、私有数据或测试目录，停止打包。")
    if name.startswith("solosub/") and name.endswith((".py", ".pyw")):
        raise ValueError("不应将开发源码混入用户安装包。")


def verify(root):
    root = Path(root).resolve()
    marker = root / "solosub-bundle.json"
    if not marker.is_file():
        raise ValueError("缺少版本说明。")
    report = {
        "version": json.loads(marker.read_text("utf-8-sig"))["version"],
        "files": 0,
        "bytes": 0,
    }
    for f in root.rglob("*"):
        if f.is_symlink() or f.resolve() != f:
            raise ValueError("不允许目录重定向。")
        if not f.is_file():
            continue
        name = f.relative_to(root).as_posix()
        check_name(name)
        report["files"] += 1
        report["bytes"] += f.stat().st_size
        if f.stat().st_size > 150 * 1024 * 1024:
            raise ValueError("文件明显超过运行组件尺寸上限。")
        with f.open("rb") as stream:
            head = stream.read(1024)
        if (
            head.startswith(b"GGUF")
            or head[8:9] == b"{"
            and b'"dtype"' in head
            and b'"shape"' in head
        ):
            raise ValueError("不允许在安装包中包含模型参数。")
        if f.suffix.lower() in (".zip", ".zxp"):
            with ZipFile(f) as archive:
                for k in archive.namelist():
                    check_name(k)
        if name.startswith(("solosub/", "tools/")) or name == "solosub.exe":
            body = f.read_bytes()
            if name == "solosub.exe":
                for codec in ("utf-8", "utf-16le"):
                    body = body.replace(
                        "Copyright (C) 2026 Kylin010".encode(codec), b""
                    )
            for phrase in (str(Path.home()), os.environ.get("USERNAME", "")):
                if len(phrase) >= 4 and any(
                    phrase.encode(e) in body for e in ("utf-8", "utf-16le")
                ):
                    raise ValueError("发布文件带有本机账号或用户目录。")
            if re.search(rb"(?i)(?:sk-|ghp_|github_pat_|hf_)[A-Za-z0-9_-]{25,}", body):
                raise ValueError("发现疑似服务密钥。")
    if (
        json.loads((root / "solosub/series_terms.json").read_text("utf-8-sig"))
        != EMPTY_TERMS
    ):
        raise ValueError("不分发作者或作品专属词条。")
    check_legal(root)
    return report


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    print(json.dumps(verify(p.parse_args().directory)))
