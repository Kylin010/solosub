"""One release version and source snapshot for every built desktop target.

Run from a prepared Windows build machine, or call --target macos from a
prepared macOS/Unix runner. This tool builds locally and never publishes.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import release_source

ROOT = Path(__file__).resolve().parents[1]


def stamp():
    """Only solosub/__init__.py owns the version; sync generated host metadata."""
    version = re.search(
        r'^__version__ = "(\d+\.\d+\.\d+)"',
        (ROOT / "solosub/__init__.py").read_text("utf8"),
        re.M,
    )[1]
    for filename, regex, expected in (
        ("tools/StudioLauncher.cs", r'(AssemblyVersion\(")\d+\.\d+\.\d+(?=\.0"\))', 1),
        (
            "integrations/premiere/cep/CSXS/manifest.xml",
            r'((?:ExtensionBundleVersion| Version)=")\d+\.\d+\.\d+(?=")',
            2,
        ),
    ):
        file = ROOT / filename
        old = file.read_text("utf8")
        new, n = re.subn(regex, lambda m: m[1] + version, old)
        if n != expected:
            raise ValueError(f"版本标记数量异常 {filename}")
        if new != old:
            file.write_text(new, "utf8", newline="\n")
    return version


def artwork(folder):
    """Render the existing desktop identity at native app icon sizes."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtWidgets import QApplication

    from solosub.domestic.hoist import logo

    app = QApplication.instance() or QApplication([])
    folder.mkdir(parents=True, exist_ok=True)
    for size in (16, 32, 64, 128, 256, 512, 1024):
        image = logo(size).toImage()
        if image.width() != size:
            image = image.scaled(size, size)
        if not image.save(str(folder / f"{size}.png")):
            raise RuntimeError("应用图标创建失败")
    return app


def run(*cmd):
    subprocess.run(list(map(str, cmd)), cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description="SoloSub 多平台打包")
    parser.add_argument(
        "--target",
        choices=("all", "windows", "macos", "macos-arm64", "macos-x86_64"),
        default="all" if os.name == "nt" else "macos",
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="本次发布目录，不能与数据或源代码混用"
    )
    parser.add_argument(
        "--win-cache", type=Path, help="Windows 构建依赖，含 ZXPSignCmd.exe"
    )
    parser.add_argument(
        "--mac-work",
        default="",
        help="macOS 构建机的本地缓存路径，跨编译时是 WSL 内路径",
    )
    parser.add_argument(
        "--mac-env", default="", help="可选的构建环境脚本，用于 WSL 交叉编译"
    )
    parser.add_argument("--distro", default="Ubuntu")
    parser.add_argument("--panel", type=Path, help="已签名且与源码匹配的 CEP 文件")
    parser.add_argument(
        "--prepare", action="store_true", help="只生成源码、图标和可用的签名面板"
    )
    args = parser.parse_args()
    v = stamp()
    target = args.out.resolve()
    dest = target / "dist"
    source = release_source.build(dest, root=ROOT)
    art = target / "icons"
    artwork(art)
    panel = args.panel.resolve() if args.panel else None
    if args.win_cache:
        cache = args.win_cache.resolve()
        panel = cache / "solosub.zxp"
        run(sys.executable, "tools/sign_panel.py", cache / "ZXPSignCmd.exe", panel)
    if panel:
        with zipfile.ZipFile(panel) as z:
            for name in (
                "CSXS/manifest.xml",
                "panel.js",
                "panel.css",
                "index.html",
                "host.jsx",
            ):
                if z.read(name).replace(b"\r\n", b"\n") != (
                    ROOT / "integrations/premiere/cep" / name
                ).read_bytes().replace(b"\r\n", b"\n"):
                    raise ValueError("CEP 面板与本次源码不一致")
        if panel != target / "solosub.zxp":
            shutil.copy2(panel, target / "solosub.zxp")
    if args.prepare:
        print("已生成本地构建输入", v)
        return
    if args.target in ("windows", "all"):
        if os.name != "nt" or not args.win_cache:
            parser.error("Windows 需要 Windows 构建机及 --win-cache")
        run(sys.executable, "tools/build_studio.py")
        run(
            sys.executable,
            "tools/package_windows.py",
            "--out-root",
            target / "win",
            "--cache-dir",
            cache,
        )
        for f in (target / "win/dist").glob("*.exe"):
            shutil.copy2(f, dest / f.name)
        if source.read_bytes() != (target / "win/dist" / source.name).read_bytes():
            raise ValueError("Windows 源码快照不一致")
    if args.target != "windows":
        mac = "macos" if args.target == "all" else args.target
        extra = ["--work", args.mac_work] if args.mac_work else []
        if os.name == "nt":
            wsl = ["wsl.exe", "-d", args.distro, "--exec"]

            def translate(p):
                return subprocess.check_output(
                    [*wsl, "wslpath", "-a", str(p)], text=True, encoding="utf8"
                ).strip()

            start = ["python3"]
            if args.mac_env:
                start = [
                    "bash",
                    "-c",
                    'source "$1"; shift; exec python3 "$@"',
                    "solosub-mac",
                    args.mac_env,
                ]
            run(
                *wsl,
                *start,
                translate(ROOT / "tools/package_mac.py"),
                "--out",
                translate(target),
                "--target",
                mac,
                *extra,
            )
        else:
            run(
                sys.executable,
                ROOT / "tools/package_mac.py",
                "--out",
                target,
                "--target",
                mac,
                *extra,
            )
    checks = []
    for f in sorted(dest.glob(f"solosub*-v{v}-*")):
        if f.is_file():
            checks.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n")
    (dest / "SHA256SUMS.txt").write_text("".join(checks), "utf8", newline="\n")
    print(v, "已生成", len(checks), "个本地文件", dest)


if __name__ == "__main__":
    main()
