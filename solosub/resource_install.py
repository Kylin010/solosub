"""User-initiated, resumable model installation. Never send media or API credentials."""

from __future__ import annotations

import json
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import requests
from urllib3.exceptions import HTTPError as StreamError

from .network import http

from . import align
from .distribution import RESOURCES, ROOT
from .updates import digest

MODEL = "omniASR-CTC-300M-v2-hf"
ENGINE = "oneasr-cli.exe"
TOOL_HASH = "aecc415912cd14066593ab0d7f32f82ed8b061fcf688632bdd19071d522e0590"
MIRROR = "https://hf-mirror.com"
ORIGIN = "https://huggingface.co"
SIZES = {
    "config.json": 1968,
    "model.safetensors": 1303988352,
    "preprocessor_config.json": 187,
    "README.md": 2106,
    "special_tokens_map.json": 93,
    "tokenizer_config.json": 233,
    "vocab.json": 152362,
}
SENSE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
SENSE_REV = "355f4d4884d8afd08aef04b9007a8556d7b463b2"
SENSE_FILES = {
    "model.int8.onnx": (
        237115547,
        "12ca1a2ae7ecf3e0019ef2822307ee0b5cadc9196569e379b4c4026f8205276d",
    ),
    "tokens.txt": (
        315894,
        "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    ),
}
CHUNK = 1024 * 1024


class ModelError(Exception):
    pass


@dataclass(frozen=True)
class Resource:
    path: Path
    size: int
    sha: str
    suffix: str

    @property
    def part(self):
        return self.path.with_suffix(self.path.suffix + ".part")


def resources(extra=False, *, root=RESOURCES):
    meta = json.loads((ROOT / "tools" / "models.json").read_text("utf-8"))
    if not extra:
        for name, total in SIZES.items():
            suffix = f"{meta['repo']}/resolve/{meta['rev']}/{name}?download=true"
            yield Resource(
                root / "oneasr" / "models" / MODEL / name,
                total,
                meta["checks"][name],
                suffix,
            )
    else:
        for name, (total, sha) in SENSE_FILES.items():
            yield Resource(
                root / "sensevoice" / name,
                total,
                sha,
                f"{SENSE_REPO}/resolve/{SENSE_REV}/{name}?download=true",
            )


def available(extra=False, *, root=RESOURCES):
    return all(
        r.path.is_file() and r.path.stat().st_size == r.size
        for r in resources(extra, root=root)
    )


def _size(path):
    try:
        return path.stat().st_size if path.is_file() else 0
    except FileNotFoundError:
        return 0


def download_progress(extra=False):
    partial = done = total = 0
    for selected in ((False, True) if extra else (False,)):
        for r in resources(selected):
            total += r.size
            if _size(r.path) == r.size:
                done += r.size
            else:
                saved = min(r.size, _size(r.part))
                done += saved
                partial += saved
    return partial, done, total


def _transfer(resource, url, tick, check):
    partial = resource.part
    size = _size(partial)
    headers = {"Accept-Encoding": "identity"}
    if size:
        headers["Range"] = f"bytes={size}-"
    with http("get",
        url, headers=headers, timeout=(4, 4), stream=True, auth=lambda r: r
    ) as res:
        check()
        res.raise_for_status()
        if not res.url.startswith("https://"):
            raise ModelError("下载地址不安全，已停止。")
        if res.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ModelError("下载服务器返回了压缩内容，无法继续下载。")
        if res.status_code == 206:
            match = re.fullmatch(
                r"bytes (\d+)-(\d+)/(\d+)", res.headers.get("Content-Range", "")
            )
            if (
                not match
                or int(match[1]) != size
                or int(match[3]) != resource.size
                or int(match[2]) >= resource.size
            ):
                raise ModelError("下载续传位置不一致。")
        elif res.status_code == 200:
            size = 0
        else:
            raise ModelError("下载服务器没有返回文件。")
        if (
            res.status_code == 200
            and res.headers.get("Content-Length")
            and res.headers.get("Content-Length") != str(resource.size)
        ):
            raise ModelError("下载内容大小不符。")
        # Older urllib3 versions only offer a bounded read.
        read = getattr(res.raw, "read1", None) or res.raw.read
        with partial.open("ab" if size else "wb") as dest:
            while True:
                check()
                # read1 returns after a network read instead of filling a whole chunk.
                piece = read(CHUNK, decode_content=False)
                if not piece:
                    break
                check()
                size += len(piece)
                if size > resource.size:
                    raise ModelError("下载长度超过模型清单。")
                dest.write(piece)
                tick(size)
    if size != resource.size:
        raise ModelError("下载暂时中断，已经保留进度。")


def _verified(r, file, check):
    return _size(file) == r.size and digest(file, check=check) == r.sha


@contextmanager
def _offline(path, extra):
    if path is None:
        yield None
        return
    path = Path(path)
    prefix = "sensevoice" if extra else "oneasr/models/" + MODEL

    def candidates(name):
        return (
            name,
            prefix + "/" + name,
            prefix.split("/")[-1] + "/" + name,
            ".tools/" + prefix + "/" + name,
        )

    if path.is_dir():

        def source(name):
            for key in candidates(name):
                f = path / key
                if f.is_file():
                    return f.open("rb")
            raise ModelError("本地文件夹中缺少 " + name)

        yield source
        return
    try:
        with ZipFile(path) as archive:

            def source(name):
                for key in candidates(name):
                    if key in archive.namelist():
                        return archive.open(key)
                raise ModelError("离线包中缺少 " + name)

            yield source
    except (BadZipFile, RuntimeError) as exc:
        raise ModelError("离线包损坏或带有密码，请选择原始模型包。") from exc


def _copy_offline(r, source, tick, check):
    temp = r.part.with_suffix(".importing")
    try:
        with source(r.path.name) as src, temp.open("wb") as dest:
            while chunk := src.read(CHUNK):
                if dest.tell() + len(chunk) > r.size:
                    raise ModelError("离线模型长度不符。")
                dest.write(chunk)
                tick(dest.tell())
        if not _verified(r, temp, check):
            raise ModelError("离线文件校验失败，请选择与当前版本匹配的模型包。")
        temp.replace(r.path)
        r.part.unlink(missing_ok=True)
    finally:
        temp.unlink(missing_ok=True)


def _fetch(r, source, report, stopped):
    def check():
        if stopped():
            raise InterruptedError(
                "已暂停导入。可以重新选择离线包或目录。" if source
                else "下载已暂停。可以继续下载。"
            )

    def tick(n):
        check()
        report(n)

    tick(0)
    if _verified(r, r.path, check):
        tick(r.size)
        return
    if _size(r.part) >= r.size:
        if _verified(r, r.part, check):
            r.part.replace(r.path)
            tick(r.size)
            return
        r.part.unlink()
    if source:
        _copy_offline(r, source, tick, check)
        return
    for host in (MIRROR, ORIGIN, MIRROR, ORIGIN):
        try:
            tick(_size(r.part))
            _transfer(r, host + "/" + r.suffix, tick, check)
            if _verified(r, r.part, check):
                r.part.replace(r.path)
                return
            r.part.unlink(missing_ok=True)
        except (requests.RequestException, StreamError, ModelError):
            check()
            if _size(r.part) >= r.size:
                r.part.unlink(missing_ok=True)
    raise ModelError("两个下载源都未完成校验。可以稍后继续，或选择离线模型包。")


def prepare_runtime(root):
    target = root / "oneasr"
    target.mkdir(parents=True, exist_ok=True)
    if align.PORTABLE or os.name != "nt":
        if not align.engine().is_file() or not align.ffmpeg().is_file():
            raise ModelError("本地对轴程序或 FFmpeg 不完整，请重新安装应用。")
        return
    engine = target / ENGINE
    if not engine.is_file() or digest(engine) != TOOL_HASH:
        raise ModelError("源码环境缺少对轴工具，请先运行 Setup.cmd。")
    ffmpeg = align.ffmpeg()
    exe = target / "bin" / "ffmpeg.exe"
    exe.parent.mkdir(exist_ok=True)
    if not exe.is_file() or digest(exe) != digest(ffmpeg):
        tmp = exe.with_suffix(".part")
        shutil.copyfile(ffmpeg, tmp)
        tmp.replace(exe)


def install(
    extra=False,
    *,
    source=None,
    root=RESOURCES,
    report=lambda *args: None,
    stopped=lambda: False,
):
    from PySide6.QtCore import QLockFile

    root = Path(root).resolve()
    root.mkdir(exist_ok=True, parents=True)
    lock = QLockFile(str(root / ".download.lock"))
    if not lock.tryLock(0):
        raise ModelError("另一个窗口正在安装模型，请等它完成。")
    try:
        group = list(resources(extra, root=root))
        for r in group:
            if any(
                p.resolve() != p or p.is_symlink()
                for p in (r.path, r.part, r.part.with_suffix(".importing"))
            ):
                raise ModelError("模型位置被重定向，请先检查安装目录。")
        total = sum(r.size for r in group)
        done = 0
        if not extra:
            report(0, total, "检查本机对轴工具")
            prepare_runtime(root)
        with _offline(source, extra) as src:
            for r in group:
                r.path.parent.mkdir(parents=True, exist_ok=True)

                def tick(amount, base=done, name=r.path.name):
                    report(base + amount, total, name)

                _fetch(r, src, tick, stopped)
                done += r.size
        report(total, total, "校验完成")
    finally:
        lock.unlock()
