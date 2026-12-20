"""One source tree. Packaged resources are immutable; each OS owns its user data."""

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORTABLE = (ROOT / "solosub-bundle.json").is_file()
BASE = ROOT.parent.parent if PORTABLE else ROOT
UNIX_BUNDLE = os.name == "posix" and (ROOT / "solosub-desktop.json").is_file()
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
OS_LABEL = "macOS" if IS_MAC else "Linux" if IS_LINUX else "Windows"
if IS_MAC:
    USER = Path.home() / "Library" / "Application Support" / "SoloSub"
elif IS_LINUX:
    USER = Path(os.getenv("XDG_DATA_HOME") or Path.home()/".local"/"share") / "solosub"
else:
    USER = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "solosub"
RESOURCES = (USER / "resources" if UNIX_BUNDLE else
             BASE / "resources" if PORTABLE else ROOT / ".tools")
OUTPUT = ((Path.home() / "Movies" / "SoloSub" if IS_MAC else Path.home() / "Videos" / "SoloSub")
          if UNIX_BUNDLE else BASE / "我的字幕" if PORTABLE else ROOT / "outputs" / "国产内测")
LOCATION = USER / "install-location.txt"


def registered_base(location=LOCATION):
    """The installer records the chosen folder only after offline verification."""
    try:
        if location.stat().st_size <= 32768 and location.resolve() == location:
            path = Path(location.read_text("utf-8-sig").strip())
            if path.is_absolute() and path.parent != path:
                return path
    except (OSError, ValueError):
        pass
    return location.parent


def python(root=ROOT, *, gui=False):
    if (root / "solosub-desktop.json").is_file():
        return root.parent / "python" / "bin" / "python3.12"
    if os.name!="nt" and not (root/"solosub-bundle.json").is_file():
        return root / ".venv" / "bin" / "python3"
    folder = (
        root / "runtime"
        if (root / "solosub-bundle.json").is_file()
        else root / ".venv" / "Scripts"
    )
    return folder / ("pythonw.exe" if gui else "python.exe")


def current(base=BASE):
    """Read the stable launcher pointer. Never interpret the pointer as a path."""
    name = (base / "current.txt").read_text("utf-8-sig").strip()
    return version_root(base, name)


def version_root(base, name):
    if not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}-[a-f0-9]{12}", name):
        raise ValueError("安装记录不完整，请重新运行安装包。")
    root = base / "versions" / name
    if (
        root.resolve() != root
        or not (root / "solosub-bundle.json").is_file()
        or not python(root).is_file()
    ):
        raise ValueError("找不到已安装的版本。")
    return root
