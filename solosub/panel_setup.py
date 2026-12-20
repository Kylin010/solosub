"""User-managed CEP installation. This never writes Adobe's debug settings."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from . import __version__
from .distribution import PORTABLE, ROOT, USER, python, IS_MAC, UNIX_BUNDLE, current, registered_base
from .updates import UpdateError, digest, version

ID = "studio.solosub.premiere"
PANEL = (
    (Path.home()/"Library"/"Application Support" if IS_MAC else Path(os.environ.get("APPDATA", str(Path.home()))))
    / "Adobe"
    / "CEP"
    / "extensions"
    / ID
)
STATE = USER / "premiere.json"
PACKAGE = ROOT / "bin" / "solosub.zxp"
FILES = {
    "CSXS/manifest.xml",
    "host.jsx",
    "index.html",
    "panel.css",
    "panel.js",
    "mimetype",
    "META-INF/signatures.xml",
}
WHERE = (
    "重启 PR 后，打开「窗口 → 扩展（旧版）→ solosub 字幕」。部分版本显示为「扩展」。"
)


def hosts():
    if IS_MAC:
        return sorted((p for p in Path("/Applications").glob("Adobe Premiere Pro*/Adobe Premiere Pro*.app") if p.is_dir()), reverse=True)
    program = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Adobe"
    found = list(program.glob("Adobe Premiere Pro */Adobe Premiere Pro.exe"))
    if os.name == "nt":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                    hive,
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Adobe Premiere Pro.exe",
                ) as key:
                    found.append(Path(winreg.QueryValue(key, None).strip('"')))
            except OSError:
                pass
    return sorted({p.parent.resolve() for p in found if p.is_file()}, reverse=True)


def running():
    if IS_MAC:
        proc=subprocess.run(["/usr/bin/pgrep","-x","Adobe Premiere Pro.*"],capture_output=True,timeout=6)
        return proc.returncode!=1
    if os.name != "nt":
        return False
    tool = (
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"
    )
    probe = subprocess.run(
        [str(tool), "/FI", "IMAGENAME eq Adobe Premiere Pro.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        timeout=9,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return b"adobe premiere pro.exe" in probe.stdout.lower()


def state(path=None):
    path = path or STATE
    try:
        record = json.loads(path.read_text("utf8"))
        if record["id"] == ID and record.get("opted_in") is True:
            return record
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return {}


def _contents(archive, sha):
    if not archive.is_file() or digest(archive) != sha:
        raise ValueError("插件包不存在或校验失败，请重新安装应用。")
    with ZipFile(archive) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        if (
            set(names) != FILES
            or len(names) != len(FILES)
            or sum(i.file_size for i in z.infolist()) > 4_000_000
        ):
            raise ValueError("插件包内容异常。")
        data = {name: z.read(name) for name in names}
    manifest = ElementTree.fromstring(data["CSXS/manifest.xml"])
    if (
        manifest.get("ExtensionBundleId") != ID
        or manifest.get("ExtensionBundleVersion") != __version__
    ):
        raise ValueError("插件和工作台版本不匹配。")
    return data


def _check_target(target, link):
    if (
        target.is_symlink()
        or target.resolve() != target
        or link.is_symlink()
        or link.resolve() != link
    ):
        raise ValueError("插件目录存在重定向，已停止操作。")
    if target.exists():
        manifest = ElementTree.parse(target / "CSXS/manifest.xml").getroot()
        if manifest.get("ExtensionBundleId") != ID:
            raise ValueError("此目录属于其他插件，不会覆盖。")
        extra = (
            {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
            - FILES
            - {"local.json"}
        )
        if extra:
            raise ValueError("现有插件目录含有额外文件，已保留原目录。")
        if any(p.is_symlink() or p.resolve() != p for p in target.rglob("*")):
            raise ValueError("插件目录含有外部链接，没有做改动。")


def enabled(target=None, link=None):
    target = target or PANEL
    if not target.is_dir():
        return False
    if (target / "local.json").exists():
        if PORTABLE or UNIX_BUNDLE:
            return False
        try:
            return (
                Path(
                    json.loads((target / "local.json").read_text("utf8"))["home"]
                ).resolve()
                == ROOT
            )
        except (KeyError, OSError, ValueError, TypeError):
            return False
    return bool(state(link))


@dataclass(frozen=True)
class PanelStatus:
    state: str
    installed: str = ""

    @property
    def can_sync(self):
        return self.state in ("upgrade", "moved", "another_copy")

    @property
    def automatic(self):
        return self.state in ("upgrade", "moved")


def _unchanged(target, record):
    files = record.get("files")
    return (
        isinstance(files, dict)
        and set(files) == FILES
        and all(
            (target / name).is_file()
            and not (target / name).is_symlink()
            and (target / name).resolve() == target / name
            and digest(target / name) == expected
            for name, expected in files.items()
        )
    )


def status():
    """Compare the installed manifest and its opt-in record with this particular build."""
    if not PANEL.is_dir():
        return PanelStatus("off")
    installed = ""
    try:
        if PANEL.is_symlink() or PANEL.resolve() != PANEL:
            return PanelStatus("modified")
        path = PANEL / "CSXS/manifest.xml"
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            return PanelStatus("modified")
        manifest = ElementTree.parse(path).getroot()
        if manifest.get("ExtensionBundleId") != ID:
            return PanelStatus("modified")
        value = manifest.get("ExtensionBundleVersion")
        have = version(value)
        installed = value
        if (PANEL / "local.json").exists():
            return PanelStatus("development", installed)
        record = state()
        if not record:
            return PanelStatus("unmanaged", installed)
        if not (PORTABLE or (IS_MAC and UNIX_BUNDLE)):
            return PanelStatus("other", installed)
        if record.get("version") != value or not _unchanged(PANEL, record):
            return PanelStatus("modified", installed)
        if PORTABLE and current(registered_base()) != ROOT:
            return PanelStatus("other", installed)
        if IS_MAC and "AppTranslocation" in ROOT.parts:
            return PanelStatus("temporary", installed)
        if have > version(__version__):
            return PanelStatus("newer", installed)
        if have < version(__version__):
            return PanelStatus("upgrade", installed)
        home = Path(record.get("home", ""))
        if not home.is_absolute():
            return PanelStatus("modified", installed)
        if home != ROOT:
            return PanelStatus("another_copy" if home.is_dir() else "moved", installed)
        return PanelStatus("current", installed)
    except (OSError, ValueError, TypeError, UpdateError, ElementTree.ParseError):
        return PanelStatus("modified", installed)


@contextmanager
def _panel_lock(link):
    """Serialize desktop launch, explicit user changes and installer activation."""
    from PySide6.QtCore import QLockFile

    if link.is_symlink() or link.resolve() != link:
        raise ValueError("插件配置路径异常。")
    link.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(link.with_suffix(".panel.lock")))
    if not lock.tryLock(0):
        raise ValueError("另一窗口正在更新 PR 插件，请稍后重试。")
    try:
        yield
    finally:
        lock.unlock()


def sync_existing(*, manual=False):
    """Only follow an already managed panel. A second app copy cannot take it over silently."""
    if not (PORTABLE or (IS_MAC and UNIX_BUNDLE)) or not PANEL.is_dir() or not state():
        return PanelStatus("off")
    with _panel_lock(STATE):
        info = status()
        if not (info.automatic or (manual and info.can_sync)):
            return info
        if running():
            return PanelStatus("waiting", info.installed)
        try:
            changed = _install(update_existing=True)
        except (BadZipFile, ElementTree.ParseError, KeyError, TypeError) as exc:
            raise ValueError("随附的 PR 插件校验失败，已保留原版。") from exc
        return PanelStatus("updated", __version__) if changed else status()


def disable(target=None, link=None):
    target = target or PANEL
    link = link or STATE
    with _panel_lock(link):
        return _disable(target, link)


def _disable(target, link):
    if not enabled(target, link):
        return False
    if running():
        raise ValueError("请先保存工程并退出 Premiere Pro，再关闭插件。")
    _check_target(target, link)
    # Move just this panel outside CEP. Retain its settings and any prior
    # developer configuration. Do not delete projects or other extensions.
    backup = target.parent.parent / "solosub-paused"
    if backup.resolve() != backup or backup.is_symlink():
        raise ValueError("插件备份目录异常。")
    backup.mkdir(parents=True, exist_ok=True)
    prior = Path(tempfile.mkdtemp(prefix="panel-", dir=backup)) / "panel"
    managed = not (target / "local.json").exists()
    target.rename(prior)
    try:
        if managed:
            link.unlink(missing_ok=True)
    except OSError:
        prior.rename(target)
        raise
    return True


def _replace(target, link, data, record):
    _check_target(target, link)
    target.parent.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".panel-", dir=target.parent) as td:
        new = Path(td) / "new"
        old = Path(td) / "previous"
        for name, content in data.items():
            p = new / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        if any((new / name).read_bytes() != v for name, v in data.items()):
            raise ValueError("安装文件校验失败。")
        staged_link = link.with_suffix(".json.new")
        if staged_link.is_symlink() or staged_link.resolve() != staged_link:
            raise ValueError("插件配置路径异常。")
        staged_link.write_text(json.dumps(record, ensure_ascii=False), "utf8")
        try:
            if target.exists():
                target.rename(old)
            try:
                new.rename(target)
                staged_link.replace(link)
            except OSError:
                if target.exists():
                    target.rename(new)
                if old.exists():
                    old.rename(target)
                raise
        finally:
            staged_link.unlink(missing_ok=True)


def install(
    *,
    update_existing=False,
    target=None,
    link=None,
    archive=None,
    home=None,
    expected=None,
):
    """An update may replace a managed copy only; finding PR is never consent."""
    with _panel_lock(link or STATE):
        return _install(
            update_existing=update_existing, target=target, link=link,
            archive=archive, home=home, expected=expected,
        )


def _install(*, update_existing=False, target=None, link=None, archive=None, home=None, expected=None):
    target = target or PANEL
    link = link or STATE
    archive = archive or PACKAGE
    home = home or ROOT
    prev = state(link)
    if update_existing:
        if not prev or not target.is_dir() or (target / "local.json").exists():
            return False
        if not _unchanged(target, prev):
            raise ValueError("现有 PR 插件已修改，保留现有文件。请在「设置 → PR 插件与更新」中手动更新。")
    if running():
        raise ValueError("请保存工程并完全退出 Premiere Pro，再点击安装。")
    if not python(home).is_file():
        raise ValueError("没有找到配套的本机运行环境。")
    if not expected:
        if not (PORTABLE or (UNIX_BUNDLE and IS_MAC)):
            raise ValueError(
                "请在 Windows 安装版中安装签名插件。源码内测请使用 Install-Premiere.cmd。"
            )
        manifest = "solosub-desktop.json" if IS_MAC else "solosub-bundle.json"
        expected = json.loads((home / manifest).read_text("utf8"))[
            "panel_sha256"
        ]
    files = _contents(archive, expected)
    paths = hosts()
    record = {
        "id": ID,
        "opted_in": True,
        "home": str(home),
        "host": str(paths[0]) if paths else "",
        "version": __version__,
        "files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
    }
    _replace(target, link, files, record)
    return True
