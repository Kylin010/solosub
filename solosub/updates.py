"""Choose the release for the current OS. Keep credentials and user paths local."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .network import http

from . import __version__
from .distribution import BASE, PORTABLE, IS_MAC, UNIX_BUNDLE, USER

ROOT = Path(__file__).resolve().parents[1]
# Set the public feed here once its owner and publication address are confirmed.
REPOSITORY = ""
if not PORTABLE and (Path(__file__).parent / "_development.py").is_file():
    from ._development import REPOSITORY

WEB = f"https://github.com/{REPOSITORY}/releases"
API = f"/repos/{REPOSITORY}/releases"
MAX_ASSET = 512 * 1024 * 1024
MAX_META = 2 * 1024 * 1024
GITHUB = "https://api.github.com"


class UpdateError(Exception):
    """Safe text for both the CLI and the updater window."""


def version(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", value
    ):
        raise UpdateError("版本号格式不正确。")
    return tuple(int(n) for n in value.split("."))


def digest(path, *, check=lambda: None):
    sha = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            check()
            sha.update(chunk)
    check()
    return sha.hexdigest()


def download_folder():
    if UNIX_BUNDLE:
        return USER / 'updates'
    if PORTABLE:
        return BASE / "updates"
    return (
        Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
        / "solosub"
        / "updates"
    )


@dataclass(frozen=True)
class Asset:
    name: str
    number: int
    size: int
    sha: str

    def check(self, path):
        if path.stat().st_size != self.size or digest(path) != self.sha:
            raise UpdateError("更新文件校验失败。当前版本未改动，请重新下载。")


@dataclass(frozen=True)
class Release:
    number: str
    notes: str
    archive: Asset
    checksums: Asset

    @property
    def url(self):
        return f"{WEB}/tag/v{self.number}"

    @property
    def newer(self):
        return version(self.number) > version(__version__)


def parse_release(data):
    if (
        not isinstance(data, dict)
        or data.get("draft") is not False
        or data.get("prerelease") is not False
    ):
        raise UpdateError("没有找到可用的正式版。")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise UpdateError("无法识别发布标签。")
    version(tag[1:])
    if str(data.get("html_url", "")).lower() != f"{WEB}/tag/{tag}".lower():
        raise UpdateError("发布来源与官方仓库不符。")
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise UpdateError("未找到发布附件。")

    def get(name, limit):
        found = [
            a
            for a in assets
            if isinstance(a, dict) and str(a.get("name", "")).lower() == name.lower()
        ]
        if len(found) != 1:
            raise UpdateError("发布附件缺失或重复，稍后再试。")
        a = found[0]
        n, size = a.get("id"), a.get("size")
        if (
            a.get("state") != "uploaded"
            or type(n) is not int
            or n < 1
            or type(size) is not int
            or not 0 < size <= limit
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", str(a.get("digest", "")))
        ):
            raise UpdateError("发布附件缺少有效的大小或 SHA-256 校验信息。")
        return Asset(a["name"], n, size, a["digest"][7:])

    installer = f"solosub-Setup-{tag}-Windows-x64.exe"
    has_installer = any(
        isinstance(a, dict) and str(a.get("name", "")).lower() == installer.lower()
        for a in assets
    )
    expected=installer if has_installer else f"solosub-{tag}-Windows-x64.zip"
    if IS_MAC:
        arch=platform.machine()
        if arch not in ("x86_64","arm64"):
            raise UpdateError("未找到适合这台 Mac 的版本。")
        expected=f"solosub-{tag}-macOS-{arch}.zip"
    return Release(
        tag[1:],
        str(data.get("body") or "")[:8000],
        get(expected, MAX_ASSET),
        get("SHA256SUMS.txt", 65536),
    )


def _gh(path, binary, output=None):
    """Let an already authenticated GitHub CLI access private releases."""
    exe = shutil.which("gh")
    if (
        not exe
        or not Path(exe).is_absolute()
        or Path(exe).resolve().parent == Path.cwd().resolve()
    ):
        raise UpdateError(
            "无法读取发布页。私有版需要有仓库读取权限的 GitHub CLI 登录。"
        )
    args = [exe, "api", "--hostname", "github.com", path]
    if binary:
        args.extend(["-H", "Accept: application/octet-stream"])
    allowed = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "GH_CONFIG_DIR",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
        GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
    )
    try:
        result = subprocess.run(
            args,
            env=env,
            cwd=Path.home(),
            stdin=subprocess.DEVNULL,
            stdout=output if output is not None else subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=100 if binary else 18,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("连接 GitHub 失败，请检查网络后重试。") from exc
    if result.returncode:
        raise UpdateError("无法读取 GitHub 发布。请检查网络和私有仓库的访问权限。")
    return output.tell() if output is not None else result.stdout


def _asset_url(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        return (
            parsed.scheme == "https"
            and not parsed.username
            and not parsed.password
            and parsed.port in (None, 443)
            and host
            in {
                "release-assets.githubusercontent.com",
                "objects.githubusercontent.com",
                "github.com",
                "api.github.com",
            }
        )
    except ValueError:
        return False


def _http(path, binary, limit, progress, output=None):
    url = GITHUB + path
    headers = {
        "Accept": "application/octet-stream"
        if binary
        else "application/vnd.github+json",
        "User-Agent": f"solosub/{__version__}",
    }
    for _ in range(4):
        # No ambient .netrc credentials, including on signed asset redirects.
        with http("get",
            url,
            headers=headers,
            auth=lambda req: req,
            stream=True,
            allow_redirects=False,
            timeout=(6, 35 if binary else 12),
        ) as reply:
            if reply.status_code in (401, 403, 404, 429) and url == GITHUB + path:
                return None
            if reply.is_redirect and binary:
                url = reply.headers.get("Location", "")
                if not _asset_url(url):
                    raise UpdateError("GitHub 下载地址异常，已停止更新。")
                continue
            if reply.status_code != 200:
                raise UpdateError(f"GitHub 返回 HTTP {reply.status_code}，请稍后再试。")
            result = bytearray()
            size = 0
            for piece in reply.iter_content(128 * 1024):
                size += len(piece)
                if size > limit:
                    raise UpdateError("下载大小超过发布记录，已停止更新。")
                if output is None:
                    result.extend(piece)
                else:
                    output.write(piece)
                if progress:
                    progress(size, limit)
            return bytes(result) if output is None else size
    raise UpdateError("下载重定向次数过多。")


class Client:
    def __init__(self):
        self.private = False

    def _read(self, asset=None, progress=None, output=None):
        if not REPOSITORY:
            raise UpdateError("尚未配置公开更新源，请使用新版安装包更新。")
        path = API + ("/latest" if asset is None else f"/assets/{asset.number}")
        limit = MAX_META if asset is None else asset.size
        data = None
        if not self.private:
            try:
                data = _http(path, asset is not None, limit, progress, output)
            except requests.RequestException as exc:
                if not shutil.which("gh"):
                    raise UpdateError("无法连接 GitHub。请检查网络后重试。") from exc
        if data is None:
            if output is not None:
                output.seek(0)
                output.truncate()
            data = _gh(path, asset is not None, output)
            self.private = True
        if not data or (data if output is not None else len(data)) > limit:
            raise UpdateError("GitHub 返回的内容大小异常。")
        return data

    def latest(self):
        try:
            return parse_release(json.loads(self._read().decode("utf-8-sig")))
        except (ValueError, TypeError) as exc:
            raise UpdateError("GitHub 版本信息不完整，请稍后重试。") from exc

    def download(self, release, folder=None, progress=None):
        folder = Path(folder or download_folder()).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / release.archive.name
        if target.is_symlink():
            raise UpdateError("更新目录包含重定向文件，已停止。")
        with tempfile.TemporaryDirectory(prefix="incoming-", dir=folder) as temp:
            sums = Path(temp) / "SHA256SUMS.txt"
            sums.write_bytes(self._read(release.checksums))
            release.checksums.check(sums)
            matches = []
            for line in sums.read_text("utf-8-sig", errors="replace").splitlines():
                fields = line.split(maxsplit=1)
                if (
                    len(fields) == 2
                    and fields[1].removeprefix("*") == release.archive.name
                ):
                    matches.append(fields[0])
            if matches != [release.archive.sha]:
                raise UpdateError("版本校验单与安装包不一致，已停止。")
            if target.is_file() and digest(target) == release.archive.sha:
                return target
            pending = Path(temp) / "package.part"
            with pending.open("wb", buffering=0) as out:
                self._read(release.archive, progress, out)
            release.archive.check(pending)
            os.replace(pending, target)
        return target
