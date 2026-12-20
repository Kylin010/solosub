"""Build a tiny Windows GUI entrypoint. It always uses this checkout's Python environment."""

import os
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"


def build():
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication

    from solosub.domestic.hoist import logo

    compiler = (
        Path(os.environ["SystemRoot"])
        / "Microsoft.NET"
        / "Framework64"
        / "v4.0.30319"
        / "csc.exe"
    )
    if not compiler.is_file():
        raise FileNotFoundError("Windows .NET Framework 4 C# compiler missing")
    app = QApplication.instance() or QApplication([])
    sizes = (16, 24, 32, 48, 64, 128, 256)
    entries = []
    payload = bytearray()
    for size in sizes:
        b = QBuffer()
        b.open(QIODevice.OpenModeFlag.WriteOnly)
        if not logo(size // 2).toImage().save(b, "PNG"):
            raise ValueError("无法写入工作台图标。")
        image = bytes(b.data())
        entries.append(
            struct.pack(
                "<BBBBHHII",
                size % 256,
                size % 256,
                0,
                0,
                1,
                32,
                len(image),
                6 + 16 * len(sizes) + len(payload),
            )
        )
        payload.extend(image)
    with TemporaryDirectory(dir=ROOT, prefix=".gui-") as d:
        icon = Path(d) / "SoloSub.ico"
        exe = Path(d) / "SoloSub.exe"
        icon.write_bytes(
            struct.pack("<HHH", 0, 1, len(entries)) + b"".join(entries) + payload
        )
        subprocess.run(
            [
                str(compiler),
                "/nologo",
                "/target:winexe",
                "/optimize+",
                "/codepage:65001",
                "/reference:System.Windows.Forms.dll",
                "/win32icon:" + str(icon),
                "/out:" + str(exe),
                str(ROOT / "tools" / "StudioLauncher.cs"),
            ],
            cwd=ROOT,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        exe.replace(ROOT / "SoloSub.exe")
    app.quit()
    print("GUI launcher ready: SoloSub.exe")


if __name__ == "__main__":
    build()
