"""Build macOS applications from the exact same release zip as Windows.

The build host needs Python 3.10+, requests, Rust and either the Apple toolchain
or Linux with zig, cargo-zigbuild and the Darwin targets. There is no login or
repository upload here. Downloaded build inputs are pinned by SHA-256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import requests

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "tools/desktop-runtime.lock.json").read_text("utf8"))
PY = "3.12"
MACOS = "14.0"
ARCH = {
    "macos-arm64": ("aarch64-apple-darwin", "arm64", 0x100000C),
    "macos-x86_64": ("x86_64-apple-darwin", "x86_64", 0x1000007),
}
QT = {
    "QtCore",
    "QtGui",
    "QtWidgets",
    "QtNetwork",
    "QtSvg",
    "QtOpenGL",
    "QtPrintSupport",
    "QtDBus",
}
DYLIB = {12, 0x80000018, 0x8000001F, 0x80000023}
MAGIC = b"\xcf\xfa\xed\xfe"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(cache, record):
    name = record["file"]
    if Path(name).name != name or not record["url"].startswith("https://"):
        raise ValueError("Invalid distribution source")
    dest = cache / name
    if dest.is_file() and sha(dest) == record["sha256"]:
        return dest
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        f = Path(scratch) / name
        with requests.get(record["url"], stream=True, timeout=(18, 150)) as response:
            response.raise_for_status()
            with f.open("wb") as out:
                for data in response.iter_content(1024 * 1024):
                    out.write(data)
        if sha(f) != record["sha256"]:
            raise ValueError("Digest mismatch for " + name)
        f.replace(dest)
    return dest


def run(cmd, **kwargs):
    subprocess.run(list(map(str, cmd)), check=True, **kwargs)


def select_slice(data, cpu):
    """Take one native slice of a universal wheel without changing its code."""
    if data[:4] not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        return data
    fmt = ">IIQQII" if data[3] == 191 else ">IIIII"
    count = struct.unpack_from(">I", data, 4)[0]
    if not 1 <= count <= 32:
        raise ValueError("Bad universal Mach-O")
    for i in range(count):
        kind, _, offset, size, *_ = struct.unpack_from(
            fmt, data, 8 + i * struct.calcsize(fmt)
        )
        if cpu == kind and offset + size <= len(data):
            return data[offset : offset + size]
    raise ValueError("Required platform architecture missing")


def confined(root, name):
    rel = PurePosixPath(name)
    dest = root.joinpath(*rel.parts)
    if (
        rel.is_absolute()
        or ".." in rel.parts
        or not dest.resolve().is_relative_to(root.resolve())
    ):
        raise ValueError("Invalid distribution path")
    return dest


def put(root, name, raw, cpu):
    dest = confined(root, name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        blob = select_slice(raw, cpu)
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from exc
    dest.write_bytes(blob)
    if blob.startswith(MAGIC):
        dest.chmod(0o755)


def needed(name):
    p = PurePosixPath(name)
    # Jieba's optional Paddle model includes extensionless parameters such as word_emb.
    if p.parts[:2] == ("jieba", "lac_small") or (name.startswith("jieba/") and name.endswith(".p")):
        return False
    if any(
        s in p.parts for s in ("tests", "test", "__pycache__", ".git", "_CodeSignature")
    ):
        return False
    if name.endswith(
        (
            ".pyc",
            ".pyo",
            ".h",
            ".a",
            ".pyi",
            ".pdb",
            ".c",
            ".cpp",
            ".dll",
            ".exe",
            ".pyd",
        )
    ):
        return False
    if name.startswith("PySide6/Qt/lib/"):
        m = re.match("PySide6/Qt/lib/([A-Za-z0-9]+)[.]framework/Versions/A/", name)
        return bool(m and m[1] in QT)
    if name.startswith("PySide6/Qt/plugins/"):
        return (
            p.parts[3]
            in {
                "platforms",
                "styles",
                "imageformats",
                "iconengines",
                "tls",
                "networkinformation",
            }
            and "qpdf" not in name
        )
    if name.startswith("PySide6/Qt/translations/"):
        return p.name in ("qtbase_zh_CN.qm", "qt_zh_CN.qm")
    if name.startswith("PySide6/"):
        return (
            name.startswith("PySide6/support/")
            or len(p.parts) == 2
            and (
                p.name.endswith((".py", ".json"))
                or p.name.startswith("libpyside6.abi3.")
                or p.name.split(".")[0] in QT
            )
        )
    if name.startswith("shiboken6/"):
        return p.name.endswith((".py", ".so", ".dylib"))
    if name.startswith(("cryptography/", "numpy/f2py/tests", "numpy/distutils/tests")):
        return False
    return True


def runtime(resources, cache, target, tools):
    triple, _, cpu = ARCH[target]
    runtime = resources / "python"
    headers = tools / "include"
    package = fetch(cache, LOCK["assets"][triple])
    with tarfile.open(package, "r:gz") as tar:
        for m in tar:
            if not m.isfile():
                continue
            name = m.name.removeprefix("python/")
            if name.startswith("include/"):
                put(tools, name, tar.extractfile(m).read(), cpu)
                continue
            if not name.startswith(
                (
                    f"bin/python{PY}",
                    f"lib/libpython{PY}.dylib",
                    f"lib/python{PY}/",
                    "licenses/",
                    "LICENSE",
                )
            ):
                continue
            if name.startswith("bin/") and name != f"bin/python{PY}":
                continue
            if (
                not needed(name)
                or any(
                    s in PurePosixPath(name).parts
                    for s in (
                        "idlelib",
                        "ensurepip",
                        "turtledemo",
                        "tkinter",
                        "site-packages",
                        "pydoc_data",
                    )
                )
                or "/_tkinter." in name
            ):
                continue
            put(runtime, name, tar.extractfile(m).read(), cpu)
    site = runtime / "lib" / ("python" + PY) / "site-packages"
    for name in LOCK["targets"][target]:
        file = fetch(cache, dict(file=name, **LOCK["packages"][name]))
        if name.startswith("jieba-"):
            with tarfile.open(file) as tar:
                for m in tar:
                    item = m.name.partition("/")[2]
                    if m.isfile() and item.startswith("jieba/") and needed(item):
                        put(site, item, tar.extractfile(m).read(), cpu)
            continue
        with zipfile.ZipFile(file) as wheel:
            for item in wheel.infolist():
                if item.is_dir():
                    continue
                rel = item.filename
                if ".data/" in rel:
                    match = re.match(r"[^/]+\.data/(purelib|platlib)/(.+)", rel)
                    if not match:
                        continue
                    rel = match[2]
                if not needed(rel):
                    continue
                put(site, rel, wheel.read(item), cpu)
    for module in ("socks.py", "urllib3/contrib/socks.py", "PySocks-1.7.1.dist-info/LICENSE",
                   "nacl/secret.py", "keyring/backends/macOS/__init__.py"):
        if not (site / module).is_file():
            raise RuntimeError(f"{target} 缺少运行组件或许可文件 {module}")
    for folder in (site / "PySide6/Qt/lib").glob("*.framework"):
        for dest, source in [
            ("Versions/Current", "A"),
            (folder.stem, "Versions/Current/" + folder.stem),
            ("Resources", "Versions/Current/Resources"),
        ]:
            (folder / dest).symlink_to(source)
            if not (folder / dest).exists():
                raise RuntimeError("Unresolved Qt bundle link " + str(folder / dest))
    assert (headers / f"python{PY}/Python.h").is_file()
    assert (site / "PySide6/Qt/plugins/platforms/libqcocoa.dylib").is_file()
    return runtime


def launcher(app, rt, build, arch):
    binary = app / "Contents/MacOS/SoloSub"
    binary.parent.mkdir(exist_ok=True)
    target = (
        ["clang", "-arch", arch, "-mmacosx-version-min=" + MACOS]
        if sys.platform == "darwin"
        else [
            "zig",
            "cc",
            "-target",
            ("aarch64" if arch == "arm64" else arch) + "-macos." + MACOS,
        ]
    )
    run(
        [
            *target,
            "-O2",
            "-g0",
            "-ffile-prefix-map=" + str(ROOT) + "=/src",
            "-ffile-prefix-map=" + str(build) + "=/build",
            "-I" + str(build / "include" / ("python" + PY)),
            ROOT / "tools/desktop_main.c",
            "-L" + str(rt / "lib"),
            "-lpython" + PY,
            "-Wl,-headerpad,0x1000",
            "-Wl,-rpath,@executable_path/../Resources/python/lib",
            "-o",
            binary,
        ]
    )
    binary.chmod(0o755)
    binary_data=binary.read_bytes()
    if any(os.fsencode(p) in binary_data for p in (ROOT,build)):
        raise ValueError("Local build path in app launcher")


def manifest(app, artwork, version):
    info = dict(
        CFBundleIdentifier="studio.solosub.desktop",
        CFBundleExecutable="SoloSub",
        CFBundleDisplayName="SoloSub",
        CFBundleName="SoloSub",
        CFBundlePackageType="APPL",
        CFBundleShortVersionString=version,
        CFBundleVersion=version,
        CFBundleInfoDictionaryVersion="6.0",
        LSMinimumSystemVersion=MACOS,
        NSHighResolutionCapable=True,
        NSMicrophoneUsageDescription="录制口播或旁白，用于生成文字和字幕。",
        CFBundleIconFile="SoloSub.icns",
        CFBundleDevelopmentRegion="zh_CN",
        NSPrincipalClass="NSApplication",
        CFBundleDocumentTypes=[
            dict(
                CFBundleTypeName="音频与视频",
                LSHandlerRank="Alternate",
                CFBundleTypeRole="Viewer",
                LSItemContentTypes=["public.audio", "public.movie"],
            )
        ],
    )
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    data = []
    for code, n in [
        ("icp4", 16),
        ("icp5", 32),
        ("icp6", 64),
        ("ic07", 128),
        ("ic08", 256),
        ("ic09", 512),
        ("ic10", 1024),
    ]:
        png = (artwork / f"{n}.png").read_bytes()
        assert png.startswith(b"\x89PNG") and struct.unpack_from(">II", png, 16) == (
            n,
            n,
        )
        data.append(struct.pack(">4sI", code.encode(), len(png) + 8) + png)
    icon = b"".join(data)
    (app / "Contents/Resources/SoloSub.icns").write_bytes(
        b"icns" + struct.pack(">I", len(icon) + 8) + icon
    )


def binaries(app):
    result = []
    for f in app.rglob("*"):
        if f.is_symlink():
            continue
        if not f.is_file():
            continue
        with f.open("rb") as reader:
            head = reader.read(4)
        if head == MAGIC:
            result.append(f)
        elif head in (b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") or (
            head[:2] == b"MZ" and f.suffix in (".exe", ".pyd", ".dll")
        ):
            raise ValueError(f"Foreign or unprocessed executable: {f.name}")
    return sorted(result)


def load_commands(path):
    result = {"libs": [], "paths": [], "minimum": (0, 0), "signed": False}
    with path.open("rb") as f:
        magic, cpu, sub, kind, count, size, flags, reserved = struct.unpack(
            "<8I", f.read(32)
        )
        if magic != 0xFEEDFACF or size > 1 << 24:
            raise ValueError(path)
        result.update(cpu=cpu, executable=kind == 2)
        for _ in range(count):
            pos = f.tell()
            cmd, n = struct.unpack("<II", f.read(8))
            if n < 8 or n > size:
                raise ValueError(path)
            chunk = f.read(n - 8)
            if cmd in DYLIB or cmd == 0x8000001C:
                off = struct.unpack_from("<I", chunk)[0]
                value = chunk[off - 8 :].split(b"\0")[0].decode()
                if cmd in DYLIB:
                    result["libs"].append((value, cmd == 0x80000018))
                else:
                    result["paths"].append(value)
            elif cmd in (0x32, 0x24):
                v = struct.unpack_from("<I", chunk, 4 if cmd == 0x32 else 0)[0]
                result["minimum"] = (v >> 16, (v >> 8) & 255)
            elif cmd == 0x1D:
                offset, length = struct.unpack_from("<II", chunk)
                result["signed"] = bool(
                    offset and length and offset + length <= path.stat().st_size
                )
    return result


def inspect(app, arch, require_signature=True):
    files = binaries(app)
    shell = app / "Contents/MacOS/SoloSub"
    launcher = load_commands(shell)
    minimum = max(m["minimum"] for m in map(load_commands, files))
    failures = []
    for file in files:
        info = load_commands(file)
        if info["cpu"] != ARCH[arch][2]:
            failures.append(("architecture", file.name))
        if info["executable"] and not os.access(file, os.X_OK):
            failures.append(("executable", file.name))
        if require_signature and not info["signed"]:
            failures.append(("unsigned", file.name))
        base = file.parent if info["executable"] else shell.parent

        def expand(value, loader=file.parent):
            return Path(
                value.replace("@loader_path", str(loader)).replace(
                    "@executable_path", str(base)
                )
            )

        rpaths = [expand(s) for s in info["paths"]]
        if not info["executable"]:
            rpaths.extend(expand(s, shell.parent) for s in launcher["paths"])
        for name, weak in info["libs"]:
            if weak or name.startswith(("/usr/lib/", "/System/Library/")):
                continue
            options = (
                [d / name[7:] for d in rpaths]
                if name.startswith("@rpath/")
                else [expand(name)]
            )
            if not any(
                o.resolve().is_relative_to(app) and o.is_file() for o in options
            ):
                failures.append((file.name, name))
    print("Mach-O", len(files), "minimum", minimum, "issues", len(failures), flush=True)
    if failures:
        for item in failures[:14]:
            print(*item, flush=True)
        raise ValueError("Invalid bundle dependency or signature")
    if minimum > tuple(map(int, MACOS.split("."))):
        raise ValueError("Deployment target too low")
    for item in app.rglob("*"):
        if item.is_symlink() and (
            not item.exists() or not item.resolve().is_relative_to(app)
        ):
            raise ValueError(item)
    return {
        "architecture": arch,
        "executables_and_libraries": len(files),
        "minimum_system": MACOS,
        "signed": require_signature,
    }


def signing_tool(cache, work):
    if sys.platform == "darwin":
        return "codesign"
    archive = fetch(cache, LOCK["assets"]["sign"])
    with tarfile.open(archive, "r:gz") as tar:
        (member,) = [m for m in tar if m.name.endswith("/rcodesign") and m.isfile()]
        binary = work / "rcodesign"
        contents = tar.extractfile(member).read()
        if not binary.exists() or binary.read_bytes() != contents:
            binary.write_bytes(contents)
            binary.chmod(0o755)
    return str(binary)


def app_sign(app, worker, signer, log):
    # Ad-hoc signatures for internal testing. No developer certificate, no upload.
    def write_signature(obj):
        if sys.platform == "darwin":
            run(
                [signer, "--force", "--sign", "-", "--timestamp=none", obj],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        else:
            run([signer, "sign", obj], stdout=log, stderr=subprocess.STDOUT)

    if sys.platform == "darwin":
        for file in binaries(app):
            if file != app / "Contents/MacOS/SoloSub":
                write_signature(file)
        for framework in app.rglob("*.framework"):
            write_signature(framework)
    else:
        # The bundle signer signs each nested Mach-O. Recompute the worker
        # descriptor from its final bytes before sealing the outer resources.
        write_signature(app)
    update_worker(worker)
    checksum = sha(worker)
    write_signature(app)
    if sha(worker) != checksum:
        raise ValueError("Worker changed after signing")
    if sys.platform == "darwin":
        run(["codesign", "--verify", "--deep", "--strict", app])


def check_seal(app):
    """Independently verify SHA-256 page hashes, resources and the main Info.plist."""
    contents = app / "Contents"
    resource_path = contents / "_CodeSignature/CodeResources"
    stamp = plistlib.loads(resource_path.read_bytes())["files2"]
    for name, rec in stamp.items():
        child = confined(contents, name)
        if "hash2" in rec and bytes.fromhex(sha(child)) != rec["hash2"]:
            raise ValueError("Invalid resource hash: " + name)
        if "symlink" in rec and os.readlink(child) != rec["symlink"]:
            raise ValueError("Invalid symlink: " + name)
    checked = 0
    for path in binaries(app):
        data = path.read_bytes()
        pos = 32
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            cmd, n = struct.unpack_from("<II", data, pos)
            if cmd == 0x1D:
                offset, available = struct.unpack_from("<II", data, pos + 8)
                break
            pos += n
        else:
            raise ValueError("Signature missing for " + path.name)
        magic, total, num = struct.unpack_from(">III", data, offset)
        assert magic == 0xFADE0CC0 and total <= available
        entries = dict(
            struct.unpack_from(">II", data, offset + 12 + 8 * k) for k in range(num)
        )
        # A file can carry a SHA-1 compatibility directory in addition to SHA-256.
        found = False
        for slot, delta in entries.items():
            if slot and not 0x1000 <= slot < 0x1006:
                continue
            base = offset + delta
            kind, length, version, flags, h, ident, extra, pages, limit = (
                struct.unpack_from(">9I", data, base)
            )
            width, dtype, platform, power = struct.unpack_from("4B", data, base + 36)
            if dtype != 2:
                continue
            assert (
                width == 32
                and kind == 0xFADE0C02
                and limit == offset
                and power <= 20
                and pages
            )
            unit = 1 << power
            assert pages == (limit + unit - 1) // unit
            for i in range(pages):
                chunk = data[i * unit : min(limit, (i + 1) * unit)]
                start = base + h + i * width
                if hashlib.sha256(chunk).digest() != data[start : start + width]:
                    raise ValueError("CodeDirectory mismatch: " + path.name)
            if path == contents / "MacOS/SoloSub":
                assert extra >= 3
                for index, resource in (
                    (1, contents / "Info.plist"),
                    (3, resource_path),
                ):
                    start = base + h - index * width
                    if (
                        data[start : start + width]
                        != hashlib.sha256(resource.read_bytes()).digest()
                    ):
                        raise ValueError("Bundle seal mismatch: " + resource.name)
            found = True
        if not found:
            raise ValueError("No matching SHA-256 CodeDirectory: " + path.name)
        checked += 1
    return {
        "verified_code_directories": checked,
        "verified_resource_entries": len(stamp),
    }


def update_worker(exe):
    from paired_ctc import build

    cfg = dict(protocol=1, single=1, sounds=1, revision=build.REV, sha256=sha(exe))
    (exe.parent / "worker.json").write_text(json.dumps(cfg), "utf8")


def worker_for(work, cache, arch, dest):
    from paired_ctc import build

    target = ARCH[arch][0]
    folder = work / "paired-build"
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=work) as temp:
            extracted = Path(temp) / "source"
            first = fetch(cache, dict(file="ctc.tgz", url=build.URL, sha256=build.SHA))
            second = fetch(
                cache,
                dict(file="oneasr.tgz", url=build.ONEASR, sha256=build.ONEASR_SHA),
            )
            build.prepare(first, second, extracted)
            (extracted / "src/bin/solosub_pair.rs").unlink()
            # This frozen upstream is CPU-only in SoloSub. Avoid linking unused
            # Metal/Objective-C device libraries on a non-Apple build host.
            manifest = extracted / "Cargo.toml"
            toml = manifest.read_text("utf8")
            if toml.count('wgpu = "30.0.1"') != 1:
                raise ValueError("New GPU dependency needs review")
            toml = toml.replace(
                'wgpu = "30.0.1"',
                'wgpu = { version = "30.0.1", default-features = false, features = ["std", "parking_lot", "vulkan", "wgsl"] }',
            )
            manifest.write_text(toml, "utf8")
            extracted.rename(folder)
    for src, dst in (
        ("solo_pair.rs", "src/wav2vec2/solo_pair.rs"),
        ("score_sounds.rs", "src/score_sounds.rs"),
        ("solosub_pair.rs", "src/bin/solosub_pair.rs"),
    ):
        copy = folder / dst
        if not copy.is_file() or sha(copy) != sha(ROOT / "tools/paired_ctc" / src):
            shutil.copy2(ROOT / "tools/paired_ctc" / src, copy)
            os.utime(copy, None)
    output = work / "target"
    env = dict(
        os.environ,
        CARGO_TARGET_DIR=str(output),
        MACOSX_DEPLOYMENT_TARGET=MACOS,
        CARGO_PROFILE_RELEASE_LTO="off",
        CARGO_PROFILE_RELEASE_CODEGEN_UNITS="12",
        CARGO_PROFILE_RELEASE_STRIP="symbols",
    )
    env.setdefault("CARGO_BUILD_JOBS", "4")
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
        [
            "--remap-path-prefix=" + str(work) + "=/build",
            "--remap-path-prefix=" + str(Path.home()) + "=/builder",
            "-C",
            "link-arg=-Wl,-headerpad,0x1000",
        ]
    )
    env.pop("RUSTFLAGS", None)
    command = [
        "cargo",
        "build" if sys.platform == "darwin" else "zigbuild",
        "--release",
        "--bin",
        "solosub_pair",
        "--target",
        target,
    ]
    # Updating the feature selection prunes only unused entries from the upstream lock.
    run(
        ["cargo", "tree", "--target", target, "--edges", "normal"],
        cwd=folder,
        env=env,
        stdout=subprocess.DEVNULL,
    )
    run([*command, "--locked"], cwd=folder, env=env)
    dest.mkdir(parents=True, exist_ok=True)
    exe = dest / "solosub_pair"
    shutil.copy2(output / target / "release/solosub_pair", exe)
    shutil.copy2(folder / "LICENSE", dest / "LICENSE-CTC")
    shutil.copy2(folder / "LICENSE-OneAsr", dest / "LICENSE-OneAsr")
    if (folder / "NOTICE").is_file():
        shutil.copy2(folder / "NOTICE", dest / "NOTICE-CTC")
    (dest / "source.txt").write_text(
        build.URL
        + "\n"
        + build.ONEASR
        + "\nSoloSub CPU alignment interface, dual-draft cache and scoring adapter. GPU features restricted at build time.\n",
        "utf8",
    )
    update_worker(exe)
    return exe


def source_files(source, version, app, panel):
    dest = app / "Contents/Resources/app"
    with zipfile.ZipFile(source) as package:
        for name in package.namelist():
            prefix, _, rel = name.partition("/")
            if prefix != source.stem:
                raise ValueError("Invalid source prefix")
            if not (
                rel.startswith(("solosub/", "third_party/licenses/"))
                or rel
                in (
                    "tools/models.json",
                    "LICENSE",
                    "NOTICE.md",
                    "THIRD_PARTY.md",
                    "README.md",
                )
            ):
                continue
            file = confined(dest, rel)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(package.read(name))
            if rel.endswith(".py"):
                compile(file.read_bytes(), rel, "exec")
        terms = json.loads((dest / "solosub/series_terms.json").read_text("utf8"))
        if terms != dict(version=1, series=[], creators=[]):
            raise ValueError("Private data in source")
        for file in [
            "desktop",
            "network",
            "domestic/model_room",
            "domestic/launch",
            "live",
            "project_session",
            "domestic/workbench",
            "domestic/attachments",
            "domestic/keys",
            "domestic/mac_credentials",
            "resource_install",
            "paired",
        ]:
            if not (dest / "solosub" / (file + ".py")).is_file():
                raise ValueError(file)
    if not panel.is_file():
        raise ValueError("请提供同版签名 CEP，或在 Windows 运行统一打包。")
    with zipfile.ZipFile(panel) as z:
        if f'ExtensionBundleVersion="{version}"'.encode() not in z.read(
            "CSXS/manifest.xml"
        ):
            raise ValueError("Wrong panel version")
        if "META-INF/signatures.xml" not in z.namelist():
            raise ValueError("Missing CEP signature")
        for file in (
            "panel.js",
            "panel.css",
            "index.html",
            "host.jsx",
            "CSXS/manifest.xml",
        ):
            expected = (ROOT / "integrations/premiere/cep" / file).read_bytes()
            if z.read(file).replace(b"\r\n", b"\n") != expected.replace(b"\r\n", b"\n"):
                raise ValueError("Stale CEP")
    (dest / "bin").mkdir()
    shutil.copy2(panel, dest / "bin" / "solosub.zxp")
    (dest / "solosub-desktop.json").write_text(
        json.dumps(
            dict(version=version, panel_sha256=sha(panel), source_sha256=sha(source)),
            indent=2,
        ),
        "utf8",
    )
    return dest


def write_zip(app, destination):
    """Preserve POSIX executable modes and framework links for Archive Utility."""
    with zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as z:
        for path in sorted(app.rglob("*")):
            arc = path.relative_to(app.parent).as_posix()
            if path.is_symlink():
                item = zipfile.ZipInfo(arc)
                item.create_system = 3
                item.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(item, os.readlink(path).encode())
            elif path.is_file():
                if {"lac_small", "credentials"} & set(path.parts) or path.name in (
                    ".DS_Store",
                    "model.safetensors",
                    "model.int8.onnx",
                    "word_emb",
                ) or path.suffix in (
                    ".safetensors",
                    ".onnx",
                    ".ckpt",
                    ".pdparams",
                    ".pdmodel",
                    ".gguf",
                    ".wav",
                    ".mp4",
                    ".m4a",
                    ".dpapi",
                    ".key",
                    ".p12",
                    ".pfx",
                    ".pyd",
                    ".dll",
                    ".exe",
                    ".pyc",
                ):
                    raise ValueError("Unexpected asset " + arc)
                z.write(path, arc)
    with zipfile.ZipFile(destination) as z:
        if z.testzip() is not None:
            raise ValueError("Damaged archive")
        names = set()
        for info in z.infolist():
            key = info.filename.casefold()
            if key in names:
                raise ValueError("Ambiguous file name " + key)
            names.add(key)
            f = app.parent / info.filename
            if f.is_symlink():
                if stat.S_IFMT(info.external_attr >> 16) != stat.S_IFLNK or z.read(
                    info
                ) != os.fsencode(os.readlink(f)):
                    raise ValueError("Missing framework link")
            elif os.access(f, os.X_OK) and not (info.external_attr >> 16) & 0o111:
                raise ValueError("Missing executable bit")
    return len(names)


def build(target, out, work, source, version):
    triple, cpu, _ = ARCH[target]
    print("Building", target, version, flush=True)
    cache = work / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    checks = out / "checks"
    checks.mkdir(parents=True, exist_ok=True)
    signer = signing_tool(cache, work)
    with tempfile.TemporaryDirectory(dir=work, prefix=cpu + "-") as tmp:
        base = Path(tmp).resolve()
        app = base / "SoloSub.app"
        res = app / "Contents" / "Resources"
        res.mkdir(parents=True)
        rt = runtime(res, cache, target, base)
        launcher(app, rt, base, cpu)
        manifest(app, out / "icons", version)
        dest = source_files(source, version, app, out / "solosub.zxp")
        worker = worker_for(work, cache, target, dest / ".tools" / "paired-ctc")
        inspect(app, target, False)
        with (checks / (target + "-sign.log")).open("w") as log:
            app_sign(app, worker, signer, log)
        report = inspect(app, target, True)
        report.update(check_seal(app))
        if (
            sha(worker)
            != json.loads((worker.parent / "worker.json").read_bytes())["sha256"]
        ):
            raise ValueError("The packaged worker has changed")
        if sys.platform == "darwin":
            env = dict(os.environ, SOLOSUB_STUDIO_SELF_CHECK="1")
            run([app / "Contents/MacOS/SoloSub", "--workbench"], timeout=60, env=env)
        archive = out / "dist" / f"solosub-v{version}-macOS-{cpu}.zip"
        staged = base / archive.name
        count = write_zip(app, staged)
        with tempfile.TemporaryDirectory(dir=archive.parent) as near:
            ready = Path(near) / archive.name
            shutil.copyfile(staged, ready)
            if sha(ready) != sha(staged):
                raise ValueError("Copy failed")
            ready.replace(archive)
        report.update(
            version=version,
            file=archive.name,
            source=sha(source),
            files=count,
            bytes=archive.stat().st_size,
            sha256=sha(archive),
            signature="ad-hoc",
            native_smoke=sys.platform == "darwin",
            worker=sha(worker),
        )
        (checks / (target + ".json")).write_text(json.dumps(report, indent=2), "utf8")
        print(
            archive.name,
            count,
            "files",
            archive.stat().st_size // 1048576,
            "MiB",
            flush=True,
        )


def main():
    p = argparse.ArgumentParser(
        description="Build and check both architectures of the desktop app"
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--target", choices=(*ARCH, "macos"), default="macos")
    p.add_argument(
        "--work", type=Path, default=Path.home() / ".cache" / "solosub-build"
    )
    args = p.parse_args()
    if os.name == "nt":
        p.error("请在桌面统一构建脚本里选择 macos。")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    version = re.search(
        r'^__version__ = "(\d+\.\d+\.\d+)"',
        (ROOT / "solosub/__init__.py").read_text("utf8"),
        re.M,
    )[1]
    source = out / "dist" / f"solosub-v{version}-source.zip"
    for key in ARCH if args.target == "macos" else [args.target]:
        build(key, out, work, source, version)


if __name__ == "__main__":
    main()
