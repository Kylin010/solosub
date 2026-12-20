"""Install the per-user development panel. Never alter Adobe security preferences."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "integrations" / "premiere" / "cep"
IDENTITY = "studio.solosub.premiere"
FILES = ("CSXS/manifest.xml", "index.html", "panel.css", "panel.js", "host.jsx")
PRESET = Path("MediaIO/systempresets/3F3F3F3F_57415645/Waveform Audio 48kHz 16-bit.epr")


def host_dir():
    program = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Adobe"
    return next(
        (
            p
            for p in sorted(program.glob("Adobe Premiere Pro *"), reverse=True)
            if (p / "Adobe Premiere Pro.exe").is_file() and (p / PRESET).is_file()
        ),
        None,
    )


def verify(folder):
    manifest = ElementTree.parse(folder / "CSXS/manifest.xml").getroot()
    if manifest.attrib.get("ExtensionBundleId") != IDENTITY:
        raise ValueError("已有同名目录，但它不属于 solosub。")
    if not all((folder / x).is_file() for x in FILES):
        raise ValueError("solosub 插件文件不完整。")


def install(root, *, host=None, home=ROOT):
    home = home.resolve()
    if not all(
        (home / "solosub" / name).is_file()
        for name in ("premiere.py", "premiere_picker.py", "premiere_tools.py")
    ):
        raise ValueError("找不到工作台程序。")
    verify(SOURCE)
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    target = root / IDENTITY
    if target.is_symlink() or target.resolve() != target:
        raise ValueError("检测到重定向目录，未修改。")
    if target.exists():
        verify(target)
        if not (target / "local.json").is_file():
            raise ValueError("已有同名扩展，请先确认来源。")
        for part in (*FILES, "local.json"):
            f = target / part
            if f.resolve() != f or f.is_symlink():
                raise ValueError("检测到扩展文件重定向，未修改。")
    with tempfile.TemporaryDirectory(dir=root, prefix=".solosub-install-") as tmp:
        stage = Path(tmp) / IDENTITY
        (stage / "CSXS").mkdir(parents=True)
        for file in FILES:
            shutil.copyfile(SOURCE / file, stage / file)
        (stage / "local.json").write_text(
            json.dumps(
                {"home": str(home), "host": str(host or "")}, ensure_ascii=False
            ),
            encoding="utf8",
        )
        verify(stage)
        if target.exists():
            # Only update the panel's own fixed files, leaving other files untouched.
            for f in (*FILES, "local.json"):
                os.replace(stage / f, target / f)
        else:
            stage.rename(target)
    verify(target)
    return target


def main():
    p = argparse.ArgumentParser(description="安装当前用户的 solosub Premiere 扩展")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    if os.name != "nt":
        p.error("本安装器用于 Windows，其他系统可以导入 SRT。")
    root = Path(os.environ["APPDATA"]) / "Adobe/CEP/extensions"
    host = host_dir()
    if args.check:
        target = root / IDENTITY
        verify(target)
        cfg = json.loads((target / "local.json").read_text("utf8"))
        if Path(cfg["home"]) != ROOT or not all(
            (target / f).read_bytes() == (SOURCE / f).read_bytes() for f in FILES
        ):
            raise ValueError("solosub 已移动或升级，请重新安装面板。")
    else:
        target = install(root, host=host)
    print("solosub 面板已就绪", target)
    print("重启 Premiere，打开窗口 → 扩展 → solosub 字幕。")
    print(
        "这是本地开发版，需要宿主允许加载开发扩展。安装器不会修改注册表或降低宿主安全设置。"
    )
    if not (ROOT / ".venv/Scripts/python.exe").is_file():
        print("选取文件和生成字幕前请先运行 Setup.cmd。")
    if not host:
        print("未在标准路径发现 Premiere 的 WAV 预设，仍可测试 SRT 导入。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, ElementTree.ParseError) as e:
        print("操作失败", str(e), file=sys.stderr)
        sys.exit(1)
