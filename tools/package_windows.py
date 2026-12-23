"""Reproducible Windows x64 single-file release builder for solosub.

Strictly whitelists runtime components, compiles product .py files into
path-scrubbed sourceless .pyc files using the bundled Python 3.12 runtime,
blocks model weights / secrets / personal paths, and builds a standalone
WinForms .NET Framework 4 single-file installer EXE + SHA256SUMS.txt.

Does NOT touch Git state, Premiere Pro, user settings, keys, media, or
real %LOCALAPPDATA%\\solosub.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

if __package__:
    from . import media_profile, release_source
    from .verify_release import verify
else:
    import media_profile, release_source
    from verify_release import verify

ROOT = Path(__file__).resolve().parents[1]

PAIRED_CTC_REVISION = "c126e6418c70507a3ddefbda32eb2d7ab157df22"
PAIRED_CTC_FILES = (
    "solosub_pair.exe",
    "worker.json",
    "LICENSE-CTC",
    "LICENSE-OneAsr",
    "THIRD-PARTY-NOTICES.txt",
    "source.txt",
)
ZXP_EXPECTED_FILES = {
    "CSXS/manifest.xml",
    "host.jsx",
    "index.html",
    "panel.css",
    "panel.js",
    "mimetype",
    "META-INF/signatures.xml",
}
ZXP_BUNDLE_ID = "studio.solosub.premiere"

PAYLOAD_HEADER_MAGIC = b"SOLOSUBPKG01\x00\x00\x00\x00"  # 16 bytes
PAYLOAD_HEADER_SIZE = 128
ZIP_FIXED_TIME = (2026, 12, 19, 0, 0, 0)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Strict allowlist of site-packages entries from cache/packages312
WHITELIST_PACKAGES312_DIRS = (
    "av",
    "av.libs",
    "certifi",
    "cffi",
    "charset_normalizer",
    "idna",
    "imageio_ffmpeg",
    "numpy",
    "numpy.libs",
    "pycparser",
    "pypinyin",
    "rapidfuzz",
    "requests",
    "sherpa_onnx",
    "urllib3",
    "_sounddevice_data",
)
WHITELIST_PACKAGES312_FILES = (
    "_cffi_backend.cp312-win_amd64.pyd",
    "socks.py",
    "sockshandler.py",
    "sounddevice.py",
    "_sounddevice.py",
)
WHITELIST_DIST_INFOS = (
    "av-17.1.0.dist-info",
    "certifi-2026.11.20.dist-info",
    "cffi-2.1.1.dist-info",
    "charset_normalizer-3.5.3.dist-info",
    "idna-3.22.dist-info",
    "imageio_ffmpeg-0.8.2.dist-info",
    "numpy-1.26.4.dist-info",
    "pycparser-3.12.dist-info",
    "pypinyin-0.55.0.dist-info",
    "pyside6_essentials-6.12.1.dist-info",
    "rapidfuzz-3.14.5.dist-info",
    "requests-2.34.2.dist-info",
    "PySocks-1.7.1.dist-info",
    "sherpa_onnx-2.0.4.dist-info",
    "sherpa_onnx_core-2.0.4.dist-info",
    "shiboken6-6.12.1.dist-info",
    "sounddevice-0.5.6.dist-info",
    "urllib3-2.8.1.dist-info",
)
WHITELIST_VENV_PKGS = (
    ("jieba", "jieba-0.42.1.dist-info"),
    ("opencc", "opencc_python_reimplemented-0.1.7.dist-info"),
)

# Strict allowlist inside PySide6 and shiboken6 (LGPL dynamic libraries preserved intact & replaceable)
PYSIDE6_ROOT_FILES = (
    "__init__.py",
    "_config.py",
    "_git_pyside_version.py",
    "QtCore.pyd",
    "QtGui.pyd",
    "QtWidgets.pyd",
    "QtSvg.pyd",
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "Qt6Svg.dll",
    "pyside6.abi3.dll",
)
PYSIDE6_SUPPORT_FILES = (
    "__init__.py",
    "auto_property_helper.py",
    "deprecated.py",
)
PYSIDE6_PLUGINS = {
    "platforms": ("qwindows.dll", "qoffscreen.dll", "qminimal.dll", "qdirect2d.dll"),
    "styles": ("qmodernwindowsstyle.dll",),
    "iconengines": ("qsvgicon.dll",),
    "imageformats": (
        "qsvg.dll",
        "qico.dll",
        "qjpeg.dll",
        "qgif.dll",
        "qwebp.dll",
        "qtiff.dll",
        "qwbmp.dll",
        "qtga.dll",
    ),
}
PYSIDE6_TRANSLATIONS = (
    "qtbase_zh_CN.qm",
    "qt_zh_CN.qm",
    "qtbase_en.qm",
)
SHIBOKEN6_ROOT_FILES = (
    "__init__.py",
    "_config.py",
    "_git_shiboken_module_version.py",
    "Shiboken.pyd",
    "shiboken6.abi3.dll",
)

# Forbidden model weight, secret, media, and non-release formats
FORBIDDEN_EXTENSIONS = {
    # Model weights & checkpoints
    ".safetensors",
    ".onnx",
    ".pt",
    ".pth",
    ".gguf",
    ".ckpt",
    ".pb",
    ".tflite",
    ".mlmodel",
    ".h5",
    ".hdf5",
    ".bin",
    ".model",
    ".weights",
    ".npy",
    ".npz",
    # Private keys / keystores / secrets
    ".p12",
    ".pfx",
    ".key",
    ".pem",
    ".crt",
    ".cer",
    ".der",
    ".jks",
    ".keystore",
    ".kdbx",
    ".env",
    ".secret",
    ".token",
    # Media / voiceprints / transcripts / databases / logs / debug / archives
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".wav",
    ".mp3",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".srt",
    ".ass",
    ".vtt",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".log",
    ".pdb",
    ".whl",
    ".lib",
    ".a",
}
# Exact relative POSIX paths allowed despite matching an otherwise-guarded extension
ALLOWED_SPECIAL_PATHS = {
    "runtime/Lib/site-packages/certifi/cacert.pem",  # Public Mozilla Root CA bundle
}
FORBIDDEN_DIR_NAMES = {
    "__pycache__",
    ".git",
    ".venv",
    "sensevoice",
    "omniasr-ctc-300m-v2-hf",
    "lac_small",
    "node_modules",
    "benchmarks",
    "docs",
    "qml",
    "tests",
    "test",
}
PLAYER_ASSET_EXTENSIONS = {".html", ".css", ".js"}

EMPTY_SERIES_TERMS = release_source.EMPTY_TERMS


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_app_version() -> str:
    text = (ROOT / "solosub" / "__init__.py").read_text("utf-8")
    m = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', text)
    if not m:
        raise RuntimeError("Cannot read __version__ from solosub/__init__.py")
    return m.group(1)


def clean_dir(path: Path) -> None:
    # Only the disposable package staging directories belong to this build.
    path = path.absolute()
    suffixes = {
        ("staging", "app", name)
        for name in ("solosub", "runtime", "licenses", "bin", "tools")
    }
    if (
        path.resolve() != path
        or path.is_symlink()
        or (path.parts[-3:] not in suffixes
            and path.parts[-4:] != ("staging", "app", ".tools", "paired-ctc"))
    ):
        raise ValueError("暂存目录无效，已停止清理。")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def find_csc() -> Path:
    csc = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "Microsoft.NET"
        / "Framework64"
        / "v4.0.30319"
        / "csc.exe"
    )
    if not csc.is_file():
        raise FileNotFoundError(f".NET Framework 4 x64 csc.exe not found: {csc}")
    return csc


def copy_dist_info(src_dir: Path, dst_dir: Path) -> None:
    """Copy clean package metadata & license files only (drop CI path artifacts)."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    keep_exact = {"METADATA", "WHEEL", "top_level.txt", "entry_points.txt"}
    for item in sorted(src_dir.iterdir()):
        name = item.name
        upper = name.upper()
        if item.is_file():
            if name in keep_exact or any(
                tok in upper for tok in ("LICENSE", "LICENCE", "NOTICE", "COPYING", "AUTHOR")
            ):
                copy_file(item, dst_dir / name)
        elif item.is_dir() and name.lower() in ("licenses", "license"):
            for f in sorted(item.rglob("*")):
                if f.is_file():
                    copy_file(f, dst_dir / f.relative_to(src_dir))


def should_skip_pkg_file(pkg_name: str, rel_parts: tuple[str, ...]) -> bool:
    low_parts = tuple(p.lower() for p in rel_parts)
    if "__pycache__" in low_parts:
        return True
    if any(p in ("tests", "test") for p in low_parts[:-1]):
        return True
    name = low_parts[-1]
    if name.endswith((".pyc", ".pyo", ".pyi", ".pxd", ".c", ".h", ".hpp", ".lib", ".a", ".cmake", ".pdb", ".whl")):
        return True
    # Package-specific safe pruning
    if pkg_name == "numpy":
        if low_parts[0] in ("doc", "f2py"):
            return True
        if len(low_parts) >= 2 and (low_parts[0], low_parts[1]) in (
            ("core", "include"),
            ("core", "lib"),
            ("random", "lib"),
        ):
            return True
    elif pkg_name == "sherpa_onnx":
        if "include" in low_parts[:-1]:
            return True
    elif pkg_name == "jieba":
        if "lac_small" in low_parts or name.endswith(".p"):
            return True
    elif pkg_name == "_sounddevice_data" and (
        name.endswith((".dylib", ".yml", "-asio.dll")) or "32bit" in name or "arm64" in name
    ):
        return True
    return False


def stage_runtime(cache_dir: Path, app_dir: Path) -> None:
    embedded_src = cache_dir / "embedded"
    pkg_src = cache_dir / "packages312"
    media_src = cache_dir / "media"
    venv_sp = ROOT / ".venv" / "Lib" / "site-packages"

    if not (embedded_src / "python.exe").is_file():
        raise FileNotFoundError(f"Embedded Python 3.12 missing: {embedded_src}")
    if not pkg_src.is_dir():
        raise FileNotFoundError(f"packages312 missing: {pkg_src}")

    runtime_dir = app_dir / "runtime"
    clean_dir(runtime_dir)

    # 1. Copy embedded Python 3.12.10 x64 runtime
    for item in sorted(embedded_src.iterdir()):
        if item.is_file() and not item.name.casefold().startswith(("vcruntime", "msvcp", "concrt")):
            copy_file(item, runtime_dir / item.name)

    # Write strict isolated ._pth pointing to embedded stdlib, runtime, site-packages, and app root
    (runtime_dir / "python312._pth").write_text(
        "python312.zip\n.\nLib/site-packages\n..\nimport site\n",
        encoding="utf-8",
        newline="\n",
    )

    sp_dst = runtime_dir / "Lib" / "site-packages"
    sp_dst.mkdir(parents=True, exist_ok=True)

    # 2. Copy whitelisted files & packages from packages312
    for fname in WHITELIST_PACKAGES312_FILES:
        src = pkg_src / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing required runtime file: {src}")
        copy_file(src, sp_dst / fname)

    for pkg in WHITELIST_PACKAGES312_DIRS:
        src_pkg = (media_src if pkg in {"av", "av.libs"} else pkg_src) / pkg
        if not src_pkg.is_dir():
            raise FileNotFoundError(f"Missing required package directory: {src_pkg}")
        for f in sorted(src_pkg.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src_pkg)
            if should_skip_pkg_file(pkg, rel.parts):
                continue
            if pkg == "imageio_ffmpeg" and f.suffix.lower() == ".exe":
                continue
            copy_file(f, sp_dst / pkg / rel)
    copy_file(media_src / "ffmpeg.exe",
              sp_dst / "imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe")

    # 3. Copy pruned PySide6 (QtCore, QtGui, QtWidgets, QtSvg + plugins + zh_CN translations)
    ps_src = pkg_src / "PySide6"
    ps_dst = sp_dst / "PySide6"
    ps_dst.mkdir(parents=True, exist_ok=True)
    for fname in PYSIDE6_ROOT_FILES:
        src = ps_src / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing required PySide6 file: {src}")
        copy_file(src, ps_dst / fname)
    for fname in PYSIDE6_SUPPORT_FILES:
        src = ps_src / "support" / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing required PySide6/support file: {src}")
        copy_file(src, ps_dst / "support" / fname)
    for group, names in PYSIDE6_PLUGINS.items():
        for fname in names:
            src = ps_src / "plugins" / group / fname
            if not src.is_file():
                raise FileNotFoundError(f"Missing required Qt plugin: {src}")
            copy_file(src, ps_dst / "plugins" / group / fname)
    for fname in PYSIDE6_TRANSLATIONS:
        src = ps_src / "translations" / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing required Qt translation: {src}")
        copy_file(src, ps_dst / "translations" / fname)

    # 4. Copy pruned shiboken6
    sb_src = pkg_src / "shiboken6"
    sb_dst = sp_dst / "shiboken6"
    sb_dst.mkdir(parents=True, exist_ok=True)
    for fname in SHIBOKEN6_ROOT_FILES:
        src = sb_src / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing required shiboken6 file: {src}")
        copy_file(src, sb_dst / fname)

    # 5. Copy whitelisted .dist-info metadata & licenses from packages312
    for di in WHITELIST_DIST_INFOS:
        src_di = (media_src if di.startswith("av-") else pkg_src) / di
        if not src_di.is_dir():
            raise FileNotFoundError(f"Missing dist-info: {src_di}")
        copy_dist_info(src_di, sp_dst / di)

    # 6. Copy pure-Python jieba 0.42.1 & opencc-python-reimplemented 0.1.7 from .venv
    for pkg, di in WHITELIST_VENV_PKGS:
        src_pkg = venv_sp / pkg
        src_di = venv_sp / di
        if not src_pkg.is_dir() or not src_di.is_dir():
            raise FileNotFoundError(f"Missing {pkg}/{di} in .venv/Lib/site-packages")
        for f in sorted(src_pkg.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src_pkg)
            if should_skip_pkg_file(pkg, rel.parts):
                continue
            copy_file(f, sp_dst / pkg / rel)
        copy_dist_info(src_di, sp_dst / di)


def compile_solosub_package(embedded_python: Path, app_dir: Path, archive: Path) -> int:
    """Compile the exact checked source bytes, even with a Windows CRLF checkout."""
    with tempfile.TemporaryDirectory(prefix="source-", dir=app_dir.parent) as directory:
        with zipfile.ZipFile(archive) as snapshot:
            return _compile_snapshot(embedded_python, app_dir, snapshot, archive.stem, Path(directory))


def _compile_snapshot(embedded_python, app_dir, snapshot, prefix, work):
    src_pkg = ROOT / "solosub"
    dst_pkg = app_dir / "solosub"
    clean_dir(dst_pkg)

    py_sources: list[tuple[str, str, str]] = []
    approved = set(release_source.source_names(ROOT))
    for f in sorted(src_pkg.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(src_pkg)
        if "__pycache__" in rel.parts or rel.as_posix() == "_development.py":
            continue
        if "solosub/" + rel.as_posix() not in approved:
            if f.suffix == ".py" or f.suffix.lower() in PLAYER_ASSET_EXTENSIONS:
                raise ValueError("发行清单未包含程序文件：" + rel.as_posix())
            continue
        if f.suffix == ".py":
            dst_pyc = dst_pkg / rel.with_suffix(".pyc")
            dst_pyc.parent.mkdir(parents=True, exist_ok=True)
            dfile = "solosub/" + rel.as_posix()
            src = work / rel
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_bytes(snapshot.read(prefix + "/" + dfile))
            py_sources.append((str(src), str(dst_pyc), dfile))
        elif (
            rel.parts[0] == "player" and f.suffix.lower() in PLAYER_ASSET_EXTENSIONS
        ) or "solosub/" + rel.as_posix() == release_source.APPRECIATION:
            dest = dst_pkg / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(snapshot.read(prefix + "/solosub/" + rel.as_posix()))
        elif rel.as_posix() == "series_terms.json":
            # Never bundle beta private terms; emit empty schema instead.
            continue

    # Write clean empty series_terms.json
    (dst_pkg / "series_terms.json").write_text(
        json.dumps(EMPTY_SERIES_TERMS, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    # Compile in one embedded Python 3.12 invocation (deterministic UNCHECKED_HASH, zero path leakage)
    compiler_code = (
        "import json, py_compile, sys\n"
        "items = json.loads(sys.stdin.read())\n"
        "for src, dst, dfile in items:\n"
        "    py_compile.compile(\n"
        "        src, cfile=dst, dfile=dfile, doraise=True,\n"
        "        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,\n"
        "        optimize=0,\n"
        "    )\n"
        "print(f'compiled {len(items)} modules')\n"
    )
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [str(embedded_python), "-X", "utf8", "-S", "-c", compiler_code],
        input=json.dumps(py_sources, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Embedded 3.12 bytecode compilation failed:\n{proc.stdout}\n{proc.stderr}"
        )
    return len(py_sources)


def validate_and_stage_zxp(cache_dir: Path, app_dir: Path, version: str) -> str:
    src_zxp = cache_dir / "solosub.zxp"
    if not src_zxp.is_file():
        raise FileNotFoundError(
            f"Missing signed Premiere panel archive: {src_zxp}"
        )
    with zipfile.ZipFile(src_zxp, "r") as zf:
        names = [info.filename for info in zf.infolist() if not info.is_dir()]
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if set(names) != ZXP_EXPECTED_FILES or len(names) != len(ZXP_EXPECTED_FILES):
            raise ValueError(
                f"solosub.zxp entries mismatch: got {sorted(names)}, expected {sorted(ZXP_EXPECTED_FILES)}"
            )
        if total_uncompressed > 4_000_000:
            raise ValueError(f"solosub.zxp uncompressed size too large: {total_uncompressed}")
        for name in ZXP_EXPECTED_FILES - {"META-INF/signatures.xml", "mimetype"}:
            if zf.read(name) != (ROOT / "integrations" / "premiere" / "cep" / name).read_bytes():
                raise ValueError(f"PR 插件有新改动，请重新签名后再打包 ({name})。")
        manifest = ElementTree.fromstring(zf.read("CSXS/manifest.xml"))
        if (
            manifest.get("ExtensionBundleId") != ZXP_BUNDLE_ID
            or manifest.get("ExtensionBundleVersion") != version
        ):
            raise ValueError(
                f"solosub.zxp manifest mismatch: id={manifest.get('ExtensionBundleId')}, "
                f"ver={manifest.get('ExtensionBundleVersion')}, expected {ZXP_BUNDLE_ID} {version}"
            )

    dst_zxp = app_dir / "bin" / "solosub.zxp"
    copy_file(src_zxp, dst_zxp)
    return sha256_file(dst_zxp)


def stage_binaries_and_metadata(
    cache_dir: Path, paired_ctc_dir: Path, app_dir: Path, version: str
) -> dict:
    # 1. Windows launcher SoloSub.exe -> lowercase solosub.exe at version root
    src_launcher = ROOT / "SoloSub.exe"
    if not src_launcher.is_file():
        raise FileNotFoundError(f"Missing compiled launcher: {src_launcher}")
    copy_file(src_launcher, app_dir / "solosub.exe")

    # 2. tools/models.json (public download URLs & hashes only, never weights)
    models_src = ROOT / "tools" / "models.json"
    models_data = json.loads(models_src.read_text("utf-8"))
    if (
        not isinstance(models_data, dict)
        or not isinstance(models_data.get("repo"), str)
        or not isinstance(models_data.get("rev"), str)
        or not isinstance(models_data.get("checks"), dict)
        or not models_data["checks"]
    ):
        raise ValueError("tools/models.json schema invalid")
    for k, v in models_data["checks"].items():
        if Path(k).name != k or not re.fullmatch(r"[a-f0-9]{64}", str(v)):
            raise ValueError(f"Invalid tools/models.json entry: {k}={v}")
    tools_dst = app_dir / "tools"
    clean_dir(tools_dst)
    (tools_dst / "models.json").write_text(
        json.dumps(models_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    # 3. Ship the signed panel. Both alignment modes use the same local worker.
    clean_dir(app_dir / "bin")
    panel_sha = validate_and_stage_zxp(cache_dir, app_dir, version)

    # 4. Local alignment worker and notices, never the speech weights.
    if not paired_ctc_dir.is_dir():
        raise FileNotFoundError(f"Verified paired-ctc directory missing: {paired_ctc_dir}")
    paired_dst = app_dir / ".tools" / "paired-ctc"
    clean_dir(paired_dst)
    for fname in PAIRED_CTC_FILES:
        src = paired_ctc_dir / fname
        if not src.is_file():
            raise FileNotFoundError(f"Missing verified paired-ctc file: {src}")
        copy_file(src, paired_dst / fname)

    worker_meta = json.loads((paired_dst / "worker.json").read_text("utf-8"))
    paired_sha = sha256_file(paired_dst / "solosub_pair.exe")
    if (
        worker_meta.get("protocol") != 1
        or worker_meta.get("single") != 1
        or worker_meta.get("sounds") != 1
        or worker_meta.get("revision") != PAIRED_CTC_REVISION
        or worker_meta.get("sha256") != paired_sha
    ):
        raise ValueError(
            f"paired-ctc verification failed: worker.json={worker_meta}, actual={paired_sha}"
        )

    # 5. solosub-bundle.json at version root
    bundle_meta = {
        "version": version,
        "panel_sha256": panel_sha,
        "paired_ctc_sha256": paired_sha,
        "alignment_engine": "omniASR-CTC-300M-v2",
        "python": "3.12.10",
        "platform": "windows-x64",
    }
    (app_dir / "solosub-bundle.json").write_text(
        json.dumps(bundle_meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return bundle_meta


def stage_docs_and_licenses(app_dir: Path, version: str) -> None:
    """Write minimal Chinese user guide, complete third-party license inventory, and license copies."""
    guide_text = f"""solosub v{version}（Windows x64）使用指引

1. 运行方式
   - 首次安装建议保留「打开 solosub」与「进入使用向导」两项勾选。只想直接进入工作台时，取消勾选向导即可。
   - 双击桌面快捷方式或所选安装位置下的 solosub.exe。下次安装会记住这个位置。
   - Windows 需要微软 Visual C++ v14 x64 运行库，缺少时安装程序会提供官方入口。\n   - 随附本地对轴程序。向导可下载模型，也可导入已有 resources 目录。\n   - 本地模型保存在安装目录的 resources 文件夹。密钥按 Windows 账户加密保存。

2. 首次配置（均可在「使用向导」中按需选择或跳过）
   - 点击「使用向导」或按 F1。推荐豆包、千问、DeepSeek 与本地模型搭配使用。
   - 在「模型接入」点「获取密钥」，填写后点「测试并继续」。第三方 API 可能收费。
   - 国产日常档转录 10 分钟约 0.6 元，含联网核词，三家合计。实际以平台账单为准。
   - 优先用免费额度。不足时三家各充 5 元，合计 15 元，通常够测试。
   - 由千问联网核词，火山方舟只需开通豆包模型，无需额外开通「豆包搜索」。
     豆包主听和复听  https://console.volcengine.com/ark/region:cn-beijing/apiKey
     千问独立听写和联网核词  https://platform.qianwenai.com/home/api-keys
     DeepSeek 文字主审  https://platform.deepseek.com/api_keys
   - 在「本地模型」点「下载并继续」，也可从已有目录或离线包导入。点「开始享受」进入工作台。
   - PR 插件默认关闭。保存工程并退出 PR，打开「设置 → PR 插件与更新 → 启用 PR 插件」。
     重启 PR 后，从「窗口 → 扩展（旧版）→ solosub 字幕」进入。部分版本显示为「扩展」。

3. 更新与回退
   - 在「设置 → PR 插件与更新 → 统一更新」检查版本，也可直接运行新版安装包。
   - 在原目录升级会保留模型和输出，仅同步你已启用的 PR 插件。更换目录时可从旧的 resources 文件夹导入模型。

4. 隐私与开源许可
   - solosub 自有代码按 AGPL-3.0-only 授权，完整条款见 LICENSE。第三方组件和模型另有许可。
   - 在「设置 → PR 插件与更新 → 统一更新」查看声明。对应的程序源码包为 solosub-v{version}-source.zip。
   - 微软运行库由系统提供，安装包不含该运行库。\n   - 本安装包仅含可执行程序、必需运行库和许可说明，不含模型权重、密钥、视频素材或私密词库。
   - 同一下载页的 solosub-v{version}-components.zip 提供适用的第三方源码和构建说明。\n   - 第三方开源组件、源码来源及 Qt/PySide6 LGPL 动态库替换说明详见同目录 THIRD-PARTY-LICENSES.txt 与 licenses\\ 目录。
"""
    (app_dir / "使用指引.txt").write_text(guide_text, encoding="utf-8", newline="\r\n")

    lic_dir = app_dir / "licenses"
    clean_dir(lic_dir)
    release_source.check_legal(ROOT)
    for name in release_source.LEGAL:
        copy_file(ROOT / name, app_dir / name)

    sp = app_dir / "runtime" / "Lib" / "site-packages"
    license_sources: list[tuple[Path, str]] = [
        (app_dir / "runtime" / "LICENSE.txt", "Python-3.12.10-PSF-LICENSE.txt"),
        (app_dir / ".tools" / "paired-ctc" / "LICENSE-CTC", "paired-ctc-LICENSE-CTC.txt"),
        (app_dir / ".tools" / "paired-ctc" / "LICENSE-OneAsr", "OneAsr-MIT-LICENSE.txt"),
        (app_dir / ".tools" / "paired-ctc" / "THIRD-PARTY-NOTICES.txt", "paired-ctc-THIRD-PARTY-NOTICES.txt"),
        (app_dir / ".tools" / "paired-ctc" / "source.txt", "paired-ctc-source.txt"),
        (sp / "av-17.1.0.dist-info" / "licenses" / "LICENSE.txt", "PyAV-17.1.0-LICENSE.txt"),
        (sp / "certifi-2026.11.20.dist-info" / "licenses" / "LICENSE", "certifi-MPL-2.0-LICENSE.txt"),
        (sp / "cffi-2.1.1.dist-info" / "licenses" / "LICENSE", "cffi-MIT-LICENSE.txt"),
        (sp / "charset_normalizer-3.5.3.dist-info" / "licenses" / "LICENSE", "charset-normalizer-MIT-LICENSE.txt"),
        (sp / "idna-3.22.dist-info" / "licenses" / "LICENSE.md", "idna-BSD-3-Clause-LICENSE.md"),
        (sp / "imageio_ffmpeg-0.8.2.dist-info" / "licenses" / "LICENSE", "imageio-ffmpeg-BSD-2-Clause-LICENSE.txt"),
        (sp / "numpy-1.26.4.dist-info" / "LICENSE.txt", "numpy-1.26.4-LICENSE.txt"),
        (sp / "opencc_python_reimplemented-0.1.7.dist-info" / "LICENSE.txt", "opencc-python-reimplemented-Apache-2.0-LICENSE.txt"),
        (sp / "opencc" / "NOTICE.txt", "opencc-NOTICE.txt"),
        (sp / "pycparser-3.12.dist-info" / "licenses" / "LICENSE", "pycparser-BSD-3-Clause-LICENSE.txt"),
        (sp / "pypinyin-0.55.0.dist-info" / "licenses" / "LICENSE.txt", "pypinyin-MIT-LICENSE.txt"),
        (sp / "rapidfuzz-3.14.5.dist-info" / "licenses" / "LICENSE", "rapidfuzz-MIT-LICENSE.txt"),
        (sp / "requests-2.34.2.dist-info" / "licenses" / "LICENSE", "requests-Apache-2.0-LICENSE.txt"),
        (sp / "requests-2.34.2.dist-info" / "licenses" / "NOTICE", "requests-NOTICE.txt"),
        (sp / "PySocks-1.7.1.dist-info" / "LICENSE", "PySocks-BSD-3-Clause-LICENSE.txt"),
        (sp / "sherpa_onnx-2.0.4.dist-info" / "licenses" / "LICENSE", "sherpa-onnx-Apache-2.0-LICENSE.txt"),
        (sp / "urllib3-2.8.1.dist-info" / "licenses" / "LICENSE.txt", "urllib3-MIT-LICENSE.txt"),
        (sp / "sounddevice-0.5.6.dist-info" / "licenses" / "LICENSE", "sounddevice-MIT-LICENSE.txt"),
        (sp / "_sounddevice_data" / "portaudio-binaries" / "README.md", "portaudio-binaries-README.md"),
    ]
    for src, dst_name in license_sources:
        if not src.is_file():
            raise FileNotFoundError("缺少依赖的许可或通知：" + dst_name)
        copy_file(src, lic_dir / dst_name)

    # Qt / PySide6 LGPLv3 notice & dynamic library replaceability statement
    (lic_dir / "Qt-PySide6-LGPL-3.0-NOTICE.txt").write_text(
        "Qt 6 / PySide6-Essentials 6.12.1 / shiboken6 6.12.1 — LGPL-3.0-only Notice\n"
        "==========================================================================\n\n"
        "solosub uses unmodified Qt 6, PySide6-Essentials 6.12.1, and shiboken6 6.12.1\n"
        "under the GNU Lesser General Public License version 3 (LGPL-3.0-only).\n\n"
        "Dynamic Library Replaceability:\n"
        "All Qt 6, PySide6, and shiboken6 components are distributed as standard\n"
        "dynamically linked libraries (.dll / .pyd) in:\n"
        "  - runtime\\Lib\\site-packages\\PySide6\\\n"
        "  - runtime\\Lib\\site-packages\\shiboken6\\\n"
        "Users may replace any of these DLLs/PYDs with compatible LGPLv3 builds of\n"
        "Qt 6 / PySide6 / shiboken6 without recompiling solosub.\n\n"
        f"Sources: solosub-v{version}-components.zip on the same release page.\n"
        "Reverse engineering to debug changes to these LGPL components is permitted.\n"
        "Third-party credits: third_party/licenses/Qt-6.12.1-THIRD-PARTY.txt\n\n"
        "Official Upstream Source Code:\n"
        "  - Qt 6: https://download.qt.io/official_releases/qt/6.12/\n"
        "  - PySide6 / shiboken6: https://code.qt.io/cgit/pyside/pyside-setup.git/\n"
        "  - GNU LGPL v3.0 full text: https://www.gnu.org/licenses/lgpl-3.0.txt\n"
        "  - GNU GPL v3.0 full text:  https://www.gnu.org/licenses/gpl-3.0.txt\n",
        encoding="utf-8",
        newline="\r\n",
    )

    # The official releases are built twice. Keep the recipe and sources beside this version.
    (lic_dir / "FFmpeg-LGPL-NOTICE.txt").write_text(
        f"""This software uses FFmpeg under the LGPL v2.1 or later.
The unmodified sources and build scripts are in solosub-v{version}-components.zip
on the same download page as this installer. See third_party/licenses/LGPL-2.1.txt.

The standalone FFmpeg 9.0.2 program is in runtime/Lib/site-packages/imageio_ffmpeg/binaries.
The FFmpeg 8.1.1 shared libraries used by PyAV 17.1.0 are in runtime/Lib/site-packages/av.libs.
Both configurations disable GPL and nonfree components. See https://ffmpeg.org/legal.html
and the notices for dav1d, Opus and zlib in third_party/licenses.
The CLI includes the unmodified LAME 3.100 MP3 encoder (https://lame.sourceforge.io/
and https://www.mp3dev.org/). Its source, build recipe and relinking instructions
are in the same components archive. See LAME-3.100-COPYING.txt and
LAME-3.100-NOTICE.txt in third_party/licenses.

To replace a library, close solosub and its Premiere panel, make a backup and copy
a compatible x64 build with matching filenames and ABI to the directory above.
You may modify or replace the libraries and reverse engineer to debug your changes.
""", encoding="utf-8", newline="\r\n",
    )

    manifest_text = f"""solosub v{version} 第三方开源组件、许可与来源清单
============================================================

本安装包包含以下第三方运行库与工具组件（不含任何神经网络模型权重或 API 密钥）。
solosub 自有代码使用 AGPL-3.0-only，见 LICENSE 和 NOTICE.md。
第三方组件各有其许可，见 THIRD_PARTY.md、third_party\\licenses\\、licenses\\ 及 *.dist-info。
媒体和 Qt 对应源码见独立的 components.zip。微软运行库由系统提供，获取地址 https://aka.ms/vc14/vc_redist.x64.exe 。

1. Python 3.12.10 (Windows Embeddable x64)
   - 许可：PSF-2.0 (Python Software Foundation License)
   - 位置：runtime\\
   - 来源：https://www.python.org/downloads/release/python-31210/
   - 许可文件：licenses\\Python-3.12.10-PSF-LICENSE.txt

2. Qt 6 / PySide6-Essentials 6.12.1 / shiboken6 6.12.1
   - 许可：LGPL-3.0-only（以未修改的动态链接库形式随附，用户可自由替换）
   - 位置：runtime\\Lib\\site-packages\\PySide6\\ 与 runtime\\Lib\\site-packages\\shiboken6\\
   - 仅保留 QtCore / QtGui / QtWidgets / QtSvg 及必需的 platforms / styles / iconengines / imageformats 插件与简体中文翻译。
   - 替换说明：所有 Qt6*.dll、pyside6.abi3.dll、shiboken6.abi3.dll 与插件 DLL 均为标准动态库，可直接替换为兼容版本。
   - 源码来源：https://download.qt.io/official_releases/qt/6.12/ 与 https://code.qt.io/cgit/pyside/pyside-setup.git/
   - 许可说明：licenses\\Qt-PySide6-LGPL-3.0-NOTICE.txt

3. FFmpeg 9.0.2 命令行版和 PyAV 17.1.0 使用的 FFmpeg 8.1.1 动态库
   两者由未修改的源码独立构建，采用 LGPL-2.1-or-later。外部库包括 dav1d、Opus 和 zlib。命令行程序另含 LAME 3.100，见 https://lame.sourceforge.io/ 。
   详见 licenses\\FFmpeg-LGPL-NOTICE.txt 与 third_party\\licenses\\。封装器 imageio-ffmpeg 和 PyAV 分别采用 BSD-2-Clause 和 BSD-3-Clause。
   在同一下载页获取 solosub-v{version}-components.zip，其中包括 FFmpeg、Qt、PySide6 和 certifi 对应源码与构建说明。

4. OneAsr 2.1.3\n   本地对轴使用原版 segmenter.rs 分词代码，见 MIT 声明。未打包 OneAsr CLI 或其内嵌日语分词权重。\n   来源：https://github.com/eclipse005/OneAsr/tree/v2.1.3

5. paired-ctc 本地双轨对齐工作器（solosub_pair.exe）
   - 许可：Apache-2.0（ctc-forced-aligner-wgpu，经 solosub 适配）与 MIT（OneAsr segmenter.rs）
   - 位置：.tools\\paired-ctc\\
   - 来源与依赖声明：.tools\\paired-ctc\\source.txt、.tools\\paired-ctc\\THIRD-PARTY-NOTICES.txt

6. sherpa-onnx 2.0.4 与 ONNX Runtime（仅推理运行库，不含模型权重）
   - 许可：Apache-2.0（sherpa-onnx）与 MIT（ONNX Runtime）
   - 位置：runtime\\Lib\\site-packages\\sherpa_onnx\\
   - 来源：https://github.com/k2-fsa/sherpa-onnx 与 https://github.com/microsoft/onnxruntime
   - 许可文件：licenses\\sherpa-onnx-Apache-2.0-LICENSE.txt 与 third_party\\licenses\\onnxruntime-1.28.2-*.txt

7. 其他 Python 运行依赖
   - NumPy 1.26.4 (BSD-3-Clause): https://numpy.org/ — licenses\\numpy-1.26.4-LICENSE.txt
   - RapidFuzz 3.14.5 (MIT): https://github.com/rapidfuzz/RapidFuzz — licenses\\rapidfuzz-MIT-LICENSE.txt
   - jieba 0.42.1 (MIT，已裁剪未使用的 paddle 模型目录): https://github.com/fxsjy/jieba — third_party\\licenses\\jieba-0.42.1-MIT.txt
   - opencc-python-reimplemented 0.1.7 (Apache-2.0): https://github.com/yichen0831/opencc-python — licenses\\opencc-python-reimplemented-Apache-2.0-LICENSE.txt
   - pypinyin 0.55.0 (MIT): https://github.com/mozillazg/python-pinyin — licenses\\pypinyin-MIT-LICENSE.txt
   - sounddevice 0.5.6 & PortAudio (MIT): https://python-sounddevice.readthedocs.io/ — licenses\\sounddevice-MIT-LICENSE.txt、third_party\\licenses\\PortAudio.txt。仅包含标准版。
   - PySocks 1.7.1 (BSD-3-Clause): https://pypi.org/project/PySocks/ — licenses\\PySocks-BSD-3-Clause-LICENSE.txt
   - requests 2.34.2 (Apache-2.0): https://requests.readthedocs.io/ — licenses\\requests-Apache-2.0-LICENSE.txt
   - urllib3 2.8.1 (MIT): https://urllib3.readthedocs.io/ — licenses\\urllib3-MIT-LICENSE.txt
   - certifi 2026.11.20 (MPL-2.0): https://github.com/certifi/python-certifi — licenses\\certifi-MPL-2.0-LICENSE.txt
   - charset-normalizer 3.5.3 (MIT): https://github.com/jawah/charset_normalizer — licenses\\charset-normalizer-MIT-LICENSE.txt
   - idna 3.22 (BSD-3-Clause): https://github.com/kjd/idna — licenses\\idna-BSD-3-Clause-LICENSE.md
   - cffi 2.1.1 (MIT): https://cffi.readthedocs.io/ — licenses\\cffi-MIT-LICENSE.txt
   - pycparser 3.12 (BSD-3-Clause): https://github.com/eliben/pycparser — licenses\\pycparser-BSD-3-Clause-LICENSE.txt
"""
    (app_dir / "THIRD-PARTY-LICENSES.txt").write_text(
        manifest_text, encoding="utf-8", newline="\r\n"
    )


def audit_staged_app(app_dir: Path, checks_dir: Path, version: str) -> dict:
    """Hard-gate security, weight, format, pyc path, and leakage audit across entire uncompressed app."""
    checks_dir.mkdir(parents=True, exist_ok=True)
    violations: list[str] = []
    warnings: list[str] = []
    stats = {
        "file_count": 0,
        "total_bytes": 0,
        "solosub_pyc_count": 0,
        "largest_files": [],
    }

    # 1. Verify required core files
    required = [
        *release_source.LEGAL,
        "solosub.exe",
        "solosub-bundle.json",
        "使用指引.txt",
        "THIRD-PARTY-LICENSES.txt",
        "runtime/python.exe",
        "runtime/pythonw.exe",
        "runtime/python312._pth",
        "tools/models.json",
        "bin/solosub.zxp",
        "solosub/premiere.pyc",
        "solosub/managed.pyc",
        "solosub/distribution.pyc",
        "solosub/series_terms.json",
        ".tools/paired-ctc/solosub_pair.exe",
        ".tools/paired-ctc/worker.json",
    ]
    for rel in required:
        if not (app_dir / rel).is_file():
            violations.append(f"MISSING_REQUIRED: {rel}")

    if not (app_dir / "licenses/PySocks-BSD-3-Clause-LICENSE.txt").is_file():
        violations.append("Missing PySocks license")
    if any(app_dir.rglob("oneasr-cli.exe")):
        violations.append("Standalone OneAsr CLI must not be shipped in this bundle.")

    # Rebuilding the worker from the pinned CTC engine avoids model-bearing CLI builds.
    for p in app_dir.rglob("*"):
        if p.is_file() and p.name.lower().endswith(("-asio.dll", ".safetensors")):
            violations.append("Unapproved distribution component: " + p.name)

    # 2. Verify series_terms.json is strictly empty schema
    st_path = app_dir / "solosub" / "series_terms.json"
    if st_path.is_file():
        try:
            st_data = json.loads(st_path.read_text("utf-8"))
            if st_data != EMPTY_SERIES_TERMS:
                violations.append("SERIES_TERMS_NOT_EMPTY")
        except (OSError, ValueError) as exc:
            violations.append(f"SERIES_TERMS_INVALID: {exc}")

    # 3. Walk EVERY file in staging/app: forbidden extensions, forbidden dirs, no .py in solosub/
    all_files: list[tuple[int, str]] = []
    username = os.environ.get("USERNAME") or Path.home().name
    repo_str = str(ROOT)

    # Known non-leak upstream / public-repo tokens that happen to contain username substring
    allowed_user_contexts = {
        "NOTICE.md": (b"Copyright (C) 2026 Kylin010",),
        "solosub.exe": tuple("Copyright (C) 2026 Kylin010".encode(codec) for codec in ("utf-8", "utf-16le")),
        "runtime/Lib/site-packages/sherpa_onnx-2.0.4.dist-info/METADATA": (b"openKylin",),
    }
    # Hash-pinned upstream / prebuilt native binaries (checked strictly for local username & real PEM keys)
    pinned_prebuilt_binaries = {
        ".tools/paired-ctc/solosub_pair.exe",
        "runtime/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe",
    }

    secret_patterns = [
        ("PRIVATE_KEY_PEM", re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/=]{24,}")),
        ("API_KEY_SK", re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}")),
        ("GITHUB_TOKEN", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}")),
        ("GOOGLE_API_KEY", re.compile(rb"\bAIza[0-9A-Za-z_-]{30,}")),
        ("AWS_KEY", re.compile(rb"\bAKIA[0-9A-Z]{16}\b")),
    ]
    local_path_patterns = [
        ("LOCAL_USERS_WIN", re.compile(rb"[A-Za-z]:\\Users\\[^\\\r\n\"'\x00]+", re.IGNORECASE)),
        ("LOCAL_USERS_POSIX", re.compile(rb"[A-Za-z]:/Users/[^/\r\n\"'\x00]+", re.IGNORECASE)),
        ("LOCAL_DRIVE_E", re.compile(rb"\bE:\\[A-Za-z0-9_-]{2,}[\\/]", re.IGNORECASE)),
        ("LOCAL_CODEX_REPO", re.compile(rb"Documents[\\/]Codex[\\/]2026-", re.IGNORECASE)),
        ("REPO_ROOT_PATH", re.compile(re.escape(repo_str.encode("utf-8")), re.IGNORECASE)),
    ]
    user_bytes = username.encode("utf-8") if username and len(username) >= 3 else b""
    user_u16 = username.encode("utf-16le") if username and len(username) >= 3 else b""
    users_u16 = b"C\x00:\x00\\\x00U\x00s\x00e\x00r\x00s\x00\\\x00"

    for p in sorted(app_dir.rglob("*")):
        rel = p.relative_to(app_dir)
        rel_posix = rel.as_posix()

        if p.is_dir():
            low_name = p.name.lower()
            if low_name in FORBIDDEN_DIR_NAMES:
                violations.append(f"FORBIDDEN_DIR: {rel_posix}")
            continue

        size = p.stat().st_size
        stats["file_count"] += 1
        stats["total_bytes"] += size
        all_files.append((size, rel_posix))

        ext = p.suffix.lower()
        if rel_posix not in ALLOWED_SPECIAL_PATHS:
            if ext in FORBIDDEN_EXTENSIONS:
                violations.append(f"FORBIDDEN_EXT ({ext}): {rel_posix}")
            if ext == ".py" and rel.parts[0] == "solosub":
                violations.append(f"RAW_PY_IN_SOLOSUB: {rel_posix}")

        if rel.parts[0] == "solosub" and ext == ".pyc":
            stats["solosub_pyc_count"] += 1

        if size > 115 * 1024 * 1024:
            violations.append(f"OVERSIZED_FILE ({size:,} B): {rel_posix}")

        data = p.read_bytes()
        is_pinned_native = rel_posix in pinned_prebuilt_binaries
        is_our_file = (
            not is_pinned_native
            and (rel.parts[0] in ("solosub", "tools", "bin", ".tools", "licenses") or len(rel.parts) == 1)
        )

        # Secret patterns across EVERY file (skip random symbol false-positives for API_KEY_SK inside pinned C/Rust exes)
        for label, pat in secret_patterns:
            if is_pinned_native and label == "API_KEY_SK":
                continue
            m = pat.search(data)
            if m:
                violations.append(f"SECRET_LEAK ({label}): {rel_posix}")

        # Local username scan (UTF-8 / ASCII & UTF-16LE) — enforced strictly on EVERY file including binaries
        if user_bytes:
            scrubbed = data
            for ok_tok in allowed_user_contexts.get(rel_posix, ()):
                scrubbed = scrubbed.replace(ok_tok, b"")
            if re.search(re.escape(user_bytes), scrubbed, re.IGNORECASE):
                violations.append(f"USERNAME_LEAK ({username}): {rel_posix}")
            if user_u16 and user_u16.lower() in scrubbed.lower():
                violations.append(f"USERNAME_UTF16_LEAK ({username}): {rel_posix}")

        # Absolute local path scan
        for label, pat in local_path_patterns:
            m = pat.search(data)
            if m:
                snippet = m.group(0).decode("utf-8", "replace")[:80]
                if username and username.lower() in snippet.lower():
                    violations.append(f"USER_PATH_LEAK ({label}): {rel_posix} -> {snippet}")
                elif is_our_file or label in ("LOCAL_CODEX_REPO", "REPO_ROOT_PATH", "LOCAL_DRIVE_E"):
                    violations.append(f"PATH_LEAK ({label}): {rel_posix} -> {snippet}")
                else:
                    warnings.append(f"UPSTREAM_PATH_NOTE ({label}): {rel_posix} -> {snippet}")

        if users_u16 in data:
            idx = data.find(users_u16)
            u16_snip = data[idx : idx + 80].decode("utf-16le", "replace").split("\x00", 1)[0]
            if username and username.lower() in u16_snip.lower():
                violations.append(f"UTF16_USER_PATH_LEAK: {rel_posix} -> {u16_snip}")
            elif is_our_file:
                violations.append(f"UTF16_PATH_LEAK: {rel_posix} -> {u16_snip}")
            else:
                warnings.append(f"UPSTREAM_UTF16_PATH_NOTE: {rel_posix} -> {u16_snip}")

    # 4. Recursive .pyc co_filename audit using embedded Python 3.12
    pyc_audit_code = (
        "import importlib.util, json, marshal, pathlib, sys, types, zipfile\n"
        "root = pathlib.Path(sys.argv[1])\n"
        "archive = pathlib.Path(sys.argv[2])\n"
        "source = zipfile.ZipFile(archive)\n"
        "modules = {n[len(archive.stem)+1:] for n in source.namelist() if n.endswith('.py') and n.startswith(archive.stem + '/solosub/')}\n"
        "bad = []\n"
        "checked = 0\n"
        "def walk_code(co, rel):\n"
        "    fn = getattr(co, 'co_filename', '')\n"
        "    if not fn.startswith('solosub/') or '\\\\' in fn or ':' in fn:\n"
        "        bad.append(f'{rel}: co_filename={fn!r}')\n"
        "    for c in co.co_consts:\n"
        "        if isinstance(c, types.CodeType):\n"
        "            walk_code(c, rel)\n"
        "for p in sorted((root / 'solosub').rglob('*.pyc')):\n"
        "    raw = p.read_bytes()\n"
        "    name = p.relative_to(root).with_suffix('.py').as_posix()\n"
        "    if name not in modules or raw[8:16] != importlib.util.source_hash(source.read(archive.stem + '/' + name)):\n"
        "        bad.append(f'{name}: source mismatch')\n"
        "    modules.discard(name)\n"
        "    co = marshal.loads(raw[16:])\n"
        "    walk_code(co, p.relative_to(root).as_posix())\n"
        "    checked += 1\n"
        "bad.extend(sorted(modules))\n"
        "source.close()\n"
        "print(json.dumps({'checked': checked, 'bad': bad}, ensure_ascii=False))\n"
    )
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [str(app_dir / "runtime" / "python.exe"), "-X", "utf8", "-B", "-c", pyc_audit_code,
         str(app_dir), str(checks_dir / f"solosub-v{version}-source.zip")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        violations.append(f"PYC_AUDIT_FAILED: {proc.stderr.strip() or proc.stdout.strip()}")
    else:
        pyc_res = json.loads(proc.stdout)
        stats["pyc_code_objects_checked"] = pyc_res["checked"]
        for item in pyc_res["bad"]:
            violations.append(f"PYC_CO_FILENAME_LEAK: {item}")

    # 5. Embedded runtime sys.path isolation check (must stay strictly inside app_dir)
    iso_code = (
        "import json, pathlib, sys\n"
        "root = pathlib.Path(sys.argv[1]).resolve()\n"
        "outside = []\n"
        "for entry in sys.path:\n"
        "    if not entry:\n"
        "        continue\n"
        "    p = pathlib.Path(entry).resolve()\n"
        "    try:\n"
        "        p.relative_to(root)\n"
        "    except ValueError:\n"
        "        outside.append(str(p))\n"
        "print(json.dumps({'sys_path': sys.path, 'outside': outside}, ensure_ascii=False))\n"
    )
    iso_proc = subprocess.run(
        [str(app_dir / "runtime" / "python.exe"), "-X", "utf8", "-B", "-c", iso_code, str(app_dir)],
        cwd=app_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if iso_proc.returncode != 0:
        violations.append(f"SYSPATH_CHECK_FAILED: {iso_proc.stderr.strip()}")
    else:
        iso_res = json.loads(iso_proc.stdout)
        if iso_res["outside"]:
            violations.append(f"SYSPATH_OUTSIDE_APP: {iso_res['outside']}")

    stats["largest_files"] = [
        {"path": rel, "bytes": sz} for sz, rel in sorted(all_files, reverse=True)[:15]
    ]
    report = {
        "ok": len(violations) == 0,
        "version": version,
        "stats": stats,
        "violations": violations,
        "warnings": warnings,
    }
    (checks_dir / "audit-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    summary_lines = [
        f"solosub v{version} Staging Audit: {'PASS' if report['ok'] else 'FAIL'}",
        f"Files: {stats['file_count']}  |  Uncompressed: {stats['total_bytes'] / (1024 * 1024):.2f} MiB",
        f"Compiled solosub .pyc modules: {stats['solosub_pyc_count']}",
        f"Violations: {len(violations)}  |  Upstream Notes: {len(warnings)}",
    ]
    if violations:
        summary_lines.append("\n[VIOLATIONS]")
        summary_lines.extend("  - " + v for v in violations)
    if warnings:
        summary_lines.append("\n[UPSTREAM NOTES (non-local)]")
        summary_lines.extend("  - " + w for w in warnings[:30])
    (checks_dir / "audit-report.txt").write_text(
        "\n".join(summary_lines) + "\n", encoding="utf-8", newline="\n"
    )

    if violations:
        raise RuntimeError(
            f"Staging audit FAILED with {len(violations)} violation(s):\n"
            + "\n".join("  - " + v for v in violations[:20])
        )
    return report


def build_payload_zip(app_dir: Path, payload_zip: Path, compression_level: int) -> tuple[int, str]:
    payload_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = payload_zip.with_suffix(".zip.tmp")
    with zipfile.ZipFile(
        tmp_zip,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=compression_level,
    ) as zf:
        for p in sorted(app_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_posix = p.relative_to(app_dir).as_posix()
            info = zipfile.ZipInfo(rel_posix, date_time=ZIP_FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, p.read_bytes())
    tmp_zip.replace(payload_zip)
    size = payload_zip.stat().st_size
    digest = sha256_file(payload_zip)
    return size, digest


def generate_setup_icon(app_dir: Path, icon_path: Path) -> None:
    """Render multi-size solosub.ico using staged runtime + PySide6 offscreen."""
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    code = (
        "import os, struct, sys\n"
        "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
        "from PySide6.QtCore import QBuffer, QIODevice\n"
        "from PySide6.QtWidgets import QApplication\n"
        "from solosub.domestic.hoist import logo\n"
        "app = QApplication.instance() or QApplication(['solosub'])\n"
        "sizes = (16, 24, 32, 48, 64, 128, 256)\n"
        "entries = []\n"
        "payload = bytearray()\n"
        "for size in sizes:\n"
        "    buf = QBuffer()\n"
        "    buf.open(QIODevice.OpenModeFlag.WriteOnly)\n"
        "    if not logo(size // 2).toImage().save(buf, 'PNG'):\n"
        "        raise RuntimeError('Failed to render logo PNG')\n"
        "    img = bytes(buf.data())\n"
        "    entries.append(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(img), 6 + 16 * len(sizes) + len(payload)))\n"
        "    payload.extend(img)\n"
        "with open(sys.argv[1], 'wb') as f:\n"
        "    f.write(struct.pack('<HHH', 0, 1, len(entries)) + b''.join(entries) + payload)\n"
        "app.quit()\n"
    )
    env = dict(os.environ, PYTHONUTF8="1", QT_QPA_PLATFORM="offscreen")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        [str(app_dir / "runtime" / "python.exe"), "-X", "utf8", "-B", "-c", code, str(icon_path)],
        cwd=app_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0 or not icon_path.is_file():
        raise RuntimeError(f"Failed to render setup icon:\n{proc.stdout}\n{proc.stderr}")


def find_pe_section_end(pe_bytes: bytes) -> int:
    if pe_bytes[:2] != b"MZ":
        raise ValueError("Invalid PE stub header")
    pe_off = struct.unpack_from("<I", pe_bytes, 0x3C)[0]
    if pe_bytes[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise ValueError("Invalid PE signature")
    num_sec = struct.unpack_from("<H", pe_bytes, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", pe_bytes, pe_off + 20)[0]
    sec_off = pe_off + 24 + opt_size
    end = 0
    for i in range(num_sec):
        s = sec_off + i * 40
        raw_size, raw_ptr = struct.unpack_from("<II", pe_bytes, s + 16)
        if raw_size > 0:
            end = max(end, raw_ptr + raw_size)
    return end


def build_installer_exe(
    build_dir: Path,
    dist_dir: Path,
    icon_path: Path,
    payload_zip: Path,
    payload_size: int,
    payload_sha: str,
    version: str,
) -> tuple[Path, str]:
    csc = find_csc()
    installer_cs = ROOT / "tools" / "SetupInstaller.cs"
    if not installer_cs.is_file():
        raise FileNotFoundError(f"Missing installer source: {installer_cs}")

    # 1. Embed asInvoker + PerMonitorV2 DPI manifest (prevents UAC Setup heuristic!)
    manifest_path = build_dir / "SetupInstaller.manifest"
    manifest_path.write_text(
        """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity version="VERSION.0" processorArchitecture="amd64" name="solosub.setup" type="win32"/>
  <description>solosub Windows x64 安装程序</description>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security>
      <requestedPrivileges>
        <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
      </requestedPrivileges>
    </security>
  </trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
    </application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, System</dpiAwareness>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
    </windowsSettings>
  </application>
</assembly>
""".replace("VERSION.0", version + ".0"),
        encoding="utf-8",
        newline="\n",
    )

    # 2. Generate BuildMeta.cs pinning exact version, payload size, and payload SHA-256
    meta_cs = build_dir / "BuildMeta.cs"
    meta_cs.write_text(
        f"""using System.Reflection;

[assembly: AssemblyTitle("solosub 安装程序")]
[assembly: AssemblyDescription("solosub 字幕工作台 Windows x64 单文件安装程序")]
[assembly: AssemblyProduct("solosub")]
[assembly: AssemblyVersion("{version}.0")]
[assembly: AssemblyFileVersion("{version}.0")]

namespace SoloSubSetup
{{
    internal static class BuildMeta
    {{
        public const string Version = "{version}";
        public const string PayloadSha256 = "{payload_sha}";
        public const long PayloadSize = {payload_size}L;
    }}
}}
""",
        encoding="utf-8",
        newline="\n",
    )

    # 3. Compile tiny WinForms stub with system .NET Framework 4 x64 csc.exe
    stub_exe = build_dir / "SetupStub.exe"
    cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/platform:x64",
        "/optimize+",
        "/debug-",
        "/codepage:65001",
        "/reference:System.Windows.Forms.dll",
        "/reference:System.Drawing.dll",
        "/reference:System.IO.Compression.dll",
        "/reference:System.IO.Compression.FileSystem.dll",
        "/win32icon:" + str(icon_path),
        "/win32manifest:" + str(manifest_path),
        "/out:" + str(stub_exe),
        str(installer_cs),
        str(meta_cs),
    ]
    proc = subprocess.run(
        cmd,
        cwd=build_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0 or not stub_exe.is_file():
        raise RuntimeError(f"csc.exe compilation failed:\n{proc.stdout}\n{proc.stderr}")

    stub_bytes = stub_exe.read_bytes()
    pe_end = find_pe_section_end(stub_bytes)
    if pe_end != len(stub_bytes):
        raise RuntimeError(
            f"Unexpected PE stub trailing bytes: len={len(stub_bytes)}, pe_end={pe_end}"
        )

    # 4. Build 128-byte binary header right at PE section end
    ver_bytes = version.encode("utf-8")
    if len(ver_bytes) > 32:
        raise ValueError("Version string too long")
    header = bytearray(PAYLOAD_HEADER_SIZE)
    header[0:16] = PAYLOAD_HEADER_MAGIC
    struct.pack_into("<q", header, 16, payload_size)
    header[24:88] = payload_sha.encode("ascii")
    header[88 : 88 + len(ver_bytes)] = ver_bytes

    # 5. Assemble single-file EXE atomically
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_exe = dist_dir / f"solosub-Setup-v{version}-Windows-x64.exe"
    tmp_exe = out_exe.with_suffix(".exe.tmp")
    with tmp_exe.open("wb") as fout:
        fout.write(stub_bytes)
        fout.write(header)
        with payload_zip.open("rb") as fin:
            shutil.copyfileobj(fin, fout, length=1024 * 1024)
    tmp_exe.replace(out_exe)

    exe_sha = sha256_file(out_exe)
    return out_exe, exe_sha


def run_isolated_verify(out_exe: Path, checks_dir: Path) -> dict:
    """Run installer --verify-only into an isolated directory with Chinese + spaces (no GUI, no real install)."""
    sandbox_parent = checks_dir / "隔离验证 目录"
    if sandbox_parent.is_symlink() or sandbox_parent.resolve() != sandbox_parent:
        raise ValueError("隔离检查目录不能重定向。")
    sandbox_parent.mkdir(parents=True, exist_ok=True)
    report_path = checks_dir / "verify-only-report.json"
    report_path.unlink(missing_ok=True)

    proc = subprocess.run(
        [
            str(out_exe),
            "--verify-only",
            "--work-dir",
            str(sandbox_parent),
            "--report",
            str(report_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        timeout=180,
        check=False,
    )
    if not report_path.is_file():
        raise RuntimeError(
            f"Installer --verify-only did not produce report (rc={proc.returncode}):\n"
            f"stdout={proc.stdout}\nstderr={proc.stderr}"
        )
    report = json.loads(report_path.read_text("utf-8"))
    # Clean up empty sandbox parent
    try:
        if sandbox_parent.is_dir() and not any(sandbox_parent.iterdir()):
            sandbox_parent.rmdir()
    except OSError:
        pass
    if proc.returncode != 0 or not report.get("ok"):
        raise RuntimeError(
            f"Installer --verify-only FAILED (rc={proc.returncode}):\n"
            + json.dumps(report, ensure_ascii=False, indent=2)
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build solosub Windows x64 single-file installer.")
    parser.add_argument("--out-root", type=Path, default=ROOT / "outputs" / f"solosub-{read_app_version()}-安装验证")
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--paired-ctc-dir", type=Path, help="Verified native aligner folder, defaults to CACHE/paired-neutral")
    parser.add_argument("--compression-level", type=int, default=6, choices=range(1, 10))
    parser.add_argument(
        "--skip-runtime",
        action="store_true",
        help="Reuse already-staged runtime/ for fast incremental rebuilds after editing solosub/*.py",
    )
    parser.add_argument(
        "--installer-only",
        action="store_true",
        help="Recompile SetupInstaller.cs and attach existing build/payload zip only",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip running --verify-only after producing the installer EXE",
    )
    args = parser.parse_args()

    t0 = time.monotonic()
    version = read_app_version()
    out_root = args.out_root.resolve()
    cache_dir = (args.cache_dir or (out_root / "cache")).resolve()
    paired_ctc_dir = (args.paired_ctc_dir or (cache_dir / "paired-neutral")).resolve()
    staging_app = out_root / "staging" / "app"
    build_dir = out_root / "build"
    dist_dir = out_root / "dist"
    checks_dir = out_root / "checks"

    build_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)
    checks_dir.mkdir(parents=True, exist_ok=True)

    checked_source = release_source.build(checks_dir)
    source_sha = sha256_file(checked_source)
    source_payload = release_source.payload_fingerprint(checked_source)
    payload_zip = build_dir / f"solosub-{version}-payload.zip"
    icon_path = build_dir / "solosub-setup.ico"

    if not args.installer_only:
        staging_app.mkdir(parents=True, exist_ok=True)
        if args.skip_runtime and (staging_app / "runtime" / "python.exe").is_file():
            print("[1/6] Reusing staged runtime/ (--skip-runtime)", flush=True)
        else:
            print("[1/6] Staging embedded Python 3.12 + pruned site-packages...", flush=True)
            stage_runtime(cache_dir, staging_app)

        embedded_py = cache_dir / "embedded" / "python.exe"
        print("[2/6] Compiling solosub/*.py to path-scrubbed .pyc + assets...", flush=True)
        compiled_count = compile_solosub_package(embedded_py, staging_app, checked_source)
        print(f"      Compiled {compiled_count} modules; wrote empty series_terms.json", flush=True)

        print("[3/6] Staging launcher, models.json, solosub.zxp, paired-ctc, licenses...", flush=True)
        bundle_meta = stage_binaries_and_metadata(cache_dir, paired_ctc_dir, staging_app, version)
        stage_docs_and_licenses(staging_app, version)
        print(f"      panel_sha256={bundle_meta['panel_sha256']}", flush=True)

        print("[4/6] Running hard-gate audit (weights, secrets, paths, pyc co_filename, sys.path)...", flush=True)
        verify(staging_app)
        profile = media_profile.verify_binaries(staging_app)
        (checks_dir / "media.json").write_text(json.dumps(profile, indent=2), "utf8")
        audit = audit_staged_app(staging_app, checks_dir, version)
        print(
            f"      PASS: {audit['stats']['file_count']} files, "
            f"{audit['stats']['total_bytes'] / (1024 * 1024):.2f} MiB uncompressed, "
            f"0 violations ({len(audit['warnings'])} upstream notes)",
            flush=True,
        )

        print(f"[5/6] Building deterministic payload zip (level={args.compression_level})...", flush=True)
        payload_size, payload_sha = build_payload_zip(staging_app, payload_zip, args.compression_level)
        print(
            f"      payload={payload_size / (1024 * 1024):.2f} MiB  "
            f"sha256={payload_sha}  version_dir={version}-{payload_sha[:12]}",
            flush=True,
        )
    else:
        if not payload_zip.is_file():
            raise FileNotFoundError(f"--installer-only requires existing payload: {payload_zip}")
        payload_size = payload_zip.stat().st_size
        payload_sha = sha256_file(payload_zip)
        last = checks_dir / "build-summary.json"
        prior = json.loads(last.read_text("utf-8")) if last.is_file() else {}
        if (prior.get("payload_sha256") != payload_sha or prior.get("version") != version
                or prior.get("source_payload") != source_payload
                or prior.get("verified") is not True):
            raise ValueError("没有此程序包的完整验证记录。请去掉 --installer-only 后重新构建。")
        print(
            f"[1-5/6] Reusing payload zip ({payload_size / (1024 * 1024):.2f} MiB, sha256={payload_sha[:12]}...)",
            flush=True,
        )

    if not icon_path.is_file() or not args.installer_only:
        generate_setup_icon(staging_app, icon_path)

    print("[6/6] Compiling single-file WinForms installer EXE + SHA256SUMS.txt...", flush=True)
    out_exe, exe_sha = build_installer_exe(
        build_dir, dist_dir, icon_path, payload_zip, payload_size, payload_sha, version
    )
    exe_size = out_exe.stat().st_size
    print(f"      EXE: {out_exe} ({exe_size / (1024 * 1024):.2f} MiB)", flush=True)
    print(f"      SHA256: {exe_sha}", flush=True)

    verify_report = None
    if not args.no_verify:
        print("[VERIFY] Running isolated --verify-only (Chinese + space path, hidden window)...", flush=True)
        verify_report = run_isolated_verify(out_exe, checks_dir)
        print(
            f"      VERIFY PASS in {verify_report['elapsed_ms']} ms | "
            f"files={verify_report['extracted_files']} | "
            f"managed_stdout={verify_report['managed_stdout']!r} | "
            f"cleaned_up={verify_report['cleaned_up']}",
            flush=True,
        )

    if sha256_file(release_source.build(checks_dir)) != source_sha:
        raise RuntimeError("构建中源码已改变，请重新打包。")
    source = dist_dir / checked_source.name
    copy_file(checked_source, source)
    (dist_dir / "SHA256SUMS.txt").write_text(
        f"{exe_sha}  {out_exe.name}\n{source_sha}  {source.name}\n", encoding="utf-8", newline="\n"
    )
    manifest_out = {
        "version": version,
        "version_dir": f"{version}-{payload_sha[:12]}",
        "payload_zip": str(payload_zip.name),
        "payload_bytes": payload_size,
        "payload_sha256": payload_sha,
        "installer_exe": str(out_exe.name),
        "installer_bytes": exe_size,
        "installer_sha256": exe_sha,
        "source_archive": source.name,
        "source_sha256": source_sha,
        "source_payload": source_payload,
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "verified": bool(verify_report and verify_report.get("ok")),
    }
    (checks_dir / "build-summary.json").write_text(
        json.dumps(manifest_out, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Done in {manifest_out['elapsed_sec']}s.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
