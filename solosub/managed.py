"""Offline installation checks and activation of a verified, versioned Windows build."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __license__, __version__, panel_setup, updates
from .distribution import (
    BASE,
    LOCATION,
    PORTABLE,
    ROOT,
    USER,
    current,
    python,
    registered_base,
)


def check():
    if not PORTABLE:
        raise ValueError("需要完整的安装版。")
    if not all((ROOT / name).is_file() for name in ("LICENSE", "NOTICE.md", "THIRD_PARTY.md")):
        raise ValueError("许可文件缺失，请重新下载完整安装包。")
    if f"SPDX-License-Identifier: {__license__}" not in (ROOT / "NOTICE.md").read_text("utf8"):
        raise ValueError("程序和许可声明不匹配。")
    meta = json.loads((ROOT / "solosub-bundle.json").read_text("utf-8"))
    if meta["version"] != __version__:
        raise ValueError("程序版本核验失败。")
    panel_setup._contents(panel_setup.PACKAGE, meta["panel_sha256"])
    if not python().is_file() or not python(gui=True).is_file():
        raise ValueError("未找到随附的运行环境。")
    # Test the actual GUI/application imports without reading keys or opening any media.
    import jieba
    import opencc
    import sherpa_onnx
    import sounddevice
    import socks
    import urllib3.contrib.socks

    from . import (
        align,
        paired,
        premiere,
        premiere_picker,
        premiere_tools,
        resource_install,
        setup_center,
    )
    from .domestic import workbench

    if not (
        workbench.Workbench
        and premiere_tools.ACTIONS
        and premiere_picker.TYPES
        and setup_center.Guide
        and sherpa_onnx
        and sounddevice
        and socks.SOCKS5 and urllib3.contrib.socks.SOCKSProxyManager
        and jieba
        and opencc
        and premiere.options({}).sparse_timeline
    ):
        raise ValueError("程序组件不完整。")
    if (
        not align.ffmpeg().is_file()
        or not (paired.FOLDER / "solosub_pair.exe").is_file()
    ):
        raise ValueError("本地音频组件未就绪。")
    worker = align.read(paired.FOLDER / "worker.json")
    if worker.get("protocol") != 1 or worker.get("sha256") != updates.digest(
        paired.FOLDER / "solosub_pair.exe"
    ):
        raise ValueError("本地对轴组件校验未通过。")
    if (worker.get("single") != 1 or worker.get("sounds") != 1
            or worker.get("sha256") != meta.get("paired_ctc_sha256")
            or not paired.bundled()):
        raise ValueError("内置对轴组件版本不匹配。")
    if not list(resource_install.resources()):
        raise ValueError("资源清单缺失。")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["solosub"])
    if not app.primaryScreen():
        raise ValueError("界面组件初始化失败。")


def _write(path, text):
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf8", delete=False, dir=path.parent
    ) as f:
        f.write(text)
    p = Path(f.name)
    try:
        p.replace(path)
    finally:
        p.unlink(missing_ok=True)


def activate(base, root, *, rollback=False, location=None):
    """Only move the active pointer once the new program and any opted-in CEP pass."""
    if root.parent != base / "versions" or root.resolve() != root:
        raise ValueError("安装目录不匹配。")
    pointer = base / "current.txt"
    previous = base / "previous.txt"
    old = pointer.read_text("utf-8-sig").strip() if pointer.is_file() else ""
    if old and old != root.name:
        from .updates import version

        try:
            active = current(base)
        except ValueError:
            active = None
        if active:
            prior = active.name.split("-")[0]
            if version(prior) > version(__version__) and not rollback:
                raise ValueError("当前版本较新，请从「设置 → PR 插件与更新」回退。")
            if rollback and (
                not previous.is_file()
                or previous.read_text("utf8").strip() != root.name
            ):
                raise ValueError("回退版本不匹配。")
    launcher = base / "solosub.exe"
    candidate = root / "solosub.exe"
    if (
        not candidate.is_file()
        or launcher.is_symlink()
        or launcher.resolve() != launcher
    ):
        raise ValueError("无法安装启动器。")
    # No writes to extension folders on a fresh installation.
    opted_in = panel_setup.enabled()
    if opted_in and panel_setup.running():
        raise ValueError("请保存工程并完全退出 Premiere Pro，再继续升级。")
    for item in (pointer, previous, location):
        if item is None:
            continue
        if item.is_symlink() or item.resolve() != item:
            raise ValueError("安装指针不允许重定向。")
    if location is not None:
        location.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, prefix=".activate-") as tmpdir:
        stash = Path(tmpdir)
        touched = []

        def remember(p):
            if p.exists():
                shutil.copyfile(p, stash / p.name)
            touched.append(p)

        try:
            if not launcher.is_file() or updates.digest(launcher) != updates.digest(
                candidate
            ):
                new = stash / "new.exe"
                shutil.copyfile(candidate, new)
                remember(launcher)
                new.replace(launcher)
            if old and old != root.name:
                remember(previous)
                _write(previous, old)
            remember(pointer)
            _write(pointer, root.name)
            if location is not None:
                remember(location)
                _write(location, str(base))
            if opted_in:
                panel_setup.install(update_existing=True)
        except Exception:
            for p in reversed(touched):
                before = stash / p.name
                if before.is_file():
                    if not p.is_file() or updates.digest(before) != updates.digest(p):
                        if p == location:
                            # The user's preference file may live on another volume.
                            _write(p, before.read_text("utf8"))
                        else:
                            before.replace(p)
                else:
                    p.unlink(missing_ok=True)
            raise


def previous_build():
    from .distribution import version_root

    if not PORTABLE or not (BASE / "previous.txt").is_file():
        return None
    try:
        old = version_root(BASE, (BASE / "previous.txt").read_text("utf8").strip())
    except (OSError, ValueError):
        return None
    try:
        return old if old != ROOT and current() == ROOT else None
    except (OSError, ValueError):
        return None


def rollback():
    old = previous_build()
    if not old:
        raise ValueError("未找到可恢复的上个版本。")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1")
    proc = subprocess.run(
        [str(python(old)), "-X", "utf8", "-B", "-m", "solosub.managed", "--rollback"],
        cwd=old,
        env=env,
        capture_output=True,
        timeout=90,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if proc.returncode:
        raise ValueError("回退未完成。请关闭 PR，并确认旧版文件仍在。")
    return old.name.split("-")[0]


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    for key in ("verify", "activate", "rollback", "guide"):
        mode.add_argument("--" + key, action="store_true")
    args = parser.parse_args()
    if args.guide:
        from .domestic.launch import main as show

        os.environ["SOLOSUB_OPEN_GUIDE"] = "1"
        return show(["--interactive"])
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    check()
    if not args.verify:
        selected = os.environ.pop("SOLOSUB_INSTALL_BASE", "") if args.activate else ""
        allowed = Path(selected) if selected else registered_base()
        if not allowed.is_absolute() or allowed != BASE or allowed.resolve() != BASE:
            raise ValueError("安装位置和当前程序不一致。请从安装包选择位置。")
        from PySide6.QtCore import QLockFile

        USER.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(USER / ".activation.lock"))
        if not lock.tryLock(0):
            raise ValueError("另一项安装正在进行。")
        try:
            activate(BASE, ROOT, rollback=args.rollback, location=LOCATION)
        finally:
            lock.unlock()
    print("solosub " + __version__ + " OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - the installer displays only a compact safe message.
        print(
            str(exc)[:180]
            if isinstance(exc, ValueError)
            else "安装校验未通过 (" + type(exc).__name__ + ")"
        )
        sys.exit(1)
