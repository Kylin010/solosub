# SPDX-License-Identifier: AGPL-3.0-only
"""Build the redistributable project sources from an explicit list, without Git history."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
LIST = "tools/source-files.txt"
TERMS = "solosub/series_terms.json"
APPRECIATION = "solosub/wechat-appreciation.png"
EMPTY_TERMS = {"version": 1, "series": [], "creators": []}
AGPL_SHA = "8486a10c4393cee1c25392769ddd3b2d6c242d6ec7928e1414efff7dfb2f07ef"
NOTICES = (
    "CPU-DEPENDENCIES.txt",
    "dav1d-1.5.3.txt",
    "FFmpeg-license.txt",
    "LGPL-2.1.txt",
    "libffi-3.4.4.txt",
    "MPL-2.0.txt",
    "OpenSSL-3.0.16.txt",
    "opus-1.6.1.txt",
    "Qt-6.12.1-THIRD-PARTY.txt",
    "zlib-1.4.txt",
    "LAME-3.100-COPYING.txt",
    "LAME-3.100-NOTICE.txt",
    "GPL-3.0.txt",
    "LGPL-3.0.txt",
    "jieba-0.42.1-MIT.txt",
    "PortAudio.txt",
    "onnxruntime-1.28.2-MIT.txt",
    "onnxruntime-1.28.2-NOTICES.txt",
    "ctc-forced-aligner-Apache-2.0.txt",
    "OneAsr-2.1.3-MIT.txt",
)
LEGAL = (
    "LICENSE",
    "NOTICE.md",
    "THIRD_PARTY.md",
    *("third_party/licenses/" + n for n in NOTICES),
)
TOP = {
    "LICENSE",
    "NOTICE.md",
    "THIRD_PARTY.md",
    "README.md",
    "requirements.txt",
    "Setup.cmd",
    "SoloSub.cmd",
    "Install-Premiere.cmd",
    ".gitignore",
    ".gitattributes",
}
ALLOWED = {".py", ".rs", ".cs", ".html", ".css", ".js", ".jsx", ".xml", ".txt", ".md", ".c"}
JSON_FILES = {TERMS, "tools/desktop-runtime.lock.json", "tools/models.json", "integrations/premiere/uxp/manifest.json"}


def check_legal(root: Path) -> None:
    for name in LEGAL:
        path = root / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size < 300:
            raise ValueError("缺少完整许可或声明：" + name)
    if (
        hashlib.sha256(
            (root / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        != AGPL_SHA
    ):
        raise ValueError("根目录 LICENSE 应为完整的 GNU Affero GPL v3 正文。")
    notice = (root / "NOTICE.md").read_text("utf8")
    if not re.search(r"(?m)^SPDX-License-Identifier: AGPL-3\.0-only$", notice):
        raise ValueError("请明确指定 AGPL-3.0-only。")


def source_names(root: Path) -> list[str]:
    index = root / LIST
    if not index.is_file() or index.resolve() != index:
        raise ValueError("未找到可信的源码文件清单。")
    names = index.read_text("utf8").splitlines()
    if len({n.casefold() for n in names}) != len(names):
        raise ValueError("源码文件重复。")
    if not (
        TOP
        | set(LEGAL)
        | {LIST, TERMS, "solosub/__init__.py", "tools/release_source.py"}
    ).issubset(names):
        raise ValueError("源码清单缺少必需文件。")
    for name in names:
        path = PurePosixPath(name)
        if name in TOP or name in JSON_FILES or name in LEGAL or name == APPRECIATION:
            continue
        if (
            not re.fullmatch(r"[a-zA-Z0-9_./-]+", name)
            or path.as_posix() != name
            or path.is_absolute()
            or any(s.startswith(".") for s in path.parts)
            or not name.startswith(("solosub/", "integrations/premiere/", "tools/"))
            or name == "solosub/_development.py"
            or path.suffix not in ALLOWED
        ):
            raise ValueError("非发行文件不能进入源码包：" + name)
    return names


def read_source(root: Path, name: str) -> bytes:
    if name == TERMS:
        return (json.dumps(EMPTY_TERMS, separators=(",", ":")) + "\n").encode()
    # The internal README links to evaluation documents. Only include the standalone guide.
    src = root / ("tools/README.source.md" if name == "README.md" else name)
    if src.resolve() != src or not src.is_file() or src.stat().st_size > 1024 * 1024:
        raise ValueError("源码缺失、过大或路径不符：" + name)
    content = src.read_bytes()
    if name == APPRECIATION:
        # Only the reviewed card is a binary source asset. Keep its PNG bytes intact.
        module = read_source(root, "solosub/support.py")
        pin = re.search(rb'(?m)^CARD_SHA256 = "([a-f0-9]{64})"$', module)
        if not pin or hashlib.sha256(content).hexdigest() != pin[1].decode("ascii"):
            raise ValueError("赞赏码与已核对的图片不一致，停止打包。")
        return content
    if name == "README.md":
        # The public guide is also available at its original location under tools/.
        content = content.replace(b"](../", b"](")
        content = content.replace(b'src="../solosub/', b'src="solosub/')
    # Match .gitattributes on a new checkout, including Windows batch files.
    content = content.replace(b"\r\n", b"\n")
    if name.endswith(".cmd"):
        content = content.replace(b"\n", b"\r\n")
    text = content.decode("utf-8-sig")
    if "\0" in text or re.search(
        r"(?i)\b(?:sk-|ghp_|github_pat_|hf_)[a-z0-9_-]{25,}|"
        r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|[a-z]:[\\/]+Users[\\/]+|"
        r"\bBV1[a-zA-Z0-9]{9}\b",
        text,
    ):
        raise ValueError("源码疑似包含本机路径、密钥或素材编号：" + name)
    if name.endswith(".py"):
        compile(content, name, "exec", dont_inherit=True)
    return content


def payload_fingerprint(archive: Path) -> str:
    """Allow a stub-only rebuild only if the rest of the source is unchanged."""
    digest = hashlib.sha256()
    with zipfile.ZipFile(archive) as z:
        for member in sorted(z.namelist()):
            name = member.split("/", 1)[1]
            if name != "tools/SetupInstaller.cs":
                digest.update(
                    name.encode() + b"\0" + hashlib.sha256(z.read(member)).digest()
                )
    return digest.hexdigest()


def build(folder: Path, *, root: Path = ROOT) -> Path:
    root = root.resolve()
    check_legal(root)
    names = source_names(root)
    meta = (root / "solosub/__init__.py").read_text("utf8")
    version = re.search(r'(?m)^__version__ = "(\d+\.\d+\.\d+)"$', meta)[1]
    prefix = f"solosub-v{version}-source"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (prefix + ".zip")
    with tempfile.TemporaryDirectory(dir=folder) as work:
        stage = Path(work) / target.name
        with zipfile.ZipFile(stage, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name in sorted(names):
                info = zipfile.ZipInfo(prefix + "/" + name, (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, read_source(root, name))
        with zipfile.ZipFile(stage) as z:
            if z.testzip() is not None or len(z.namelist()) != len(names):
                raise ValueError("源码包校验失败。")
        stage.replace(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="打包无私有数据的 solosub 源码。")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    print(build(parser.parse_args().out))
