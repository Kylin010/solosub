"""Build the optional single-process CPU aligner for two drafts of one recording."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

HERE = Path(__file__).resolve().parent
DEST = HERE.parents[1] / ".tools" / "paired-ctc"
REV = "c126e6418c70507a3ddefbda32eb2d7ab157df22"  # OneAsr v2.1.3
URL = f"https://codeload.github.com/eclipse005/ctc-forced-aligner-wgpu/tar.gz/{REV}"
SHA = "e0cb08ebeaec5cff0fed76e8a3570df2d8e7fab82760b4515e85d13b4409adcd"
EXE = "solosub_pair.exe" if os.name == "nt" else "solosub_pair"
ONEASR = "https://codeload.github.com/eclipse005/OneAsr/tar.gz/v2.1.3"
ONEASR_SHA = "d42e800708ea57ffbedfd34c8ec11d460895bb42dab23b52aed40ec2c461f82a"
FILES = {
    "crates/oneasr-core/src/subtitle/segmenter.rs": (
        "src/oneasr_segmenter.rs",
        "7dd1bb8c6881eebebcb44055cf3e3466122f830e25a02963476e05f3860e5687",
    ),
    "LICENSE": (
        "LICENSE-OneAsr",
        "8197a66bd4e069a1c47af250980d2a82cd76670244e82e1ec93b678c913bc8b4",
    ),
}


def prepare(archive, oneasr, folder):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
        raise ValueError("对齐库源码包校验失败。")
    with tarfile.open(archive, "r:gz") as package:
        for member in package:
            if not member.isfile():
                continue
            target = (folder / member.name.split("/", 1)[1]).resolve()
            if not target.is_relative_to(folder.resolve()):
                raise ValueError("源码包路径越界。")
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.extractfile(member) as source:
                target.write_bytes(source.read())
    # This copy is only used to build the private worker. The upstream CPU
    # forward path is unmodified on cache misses. No upstream sources vendored.
    code = folder / "src/wav2vec2/forward.rs"
    old = b"self.forward_inner(input, stages, scratch, Tail::Gathered(expanded))"
    raw = code.read_bytes()
    if raw.count(old) != 1:
        raise ValueError("对齐库与双稿接口不兼容。")
    code.write_bytes(
        raw.replace(
            old,
            b'/* Modified by SoloSub: reuse CPU logits for one file. */ include!("solo_pair.rs")',
        )
    )
    shutil.copyfile(HERE / "solo_pair.rs", code.with_name("solo_pair.rs"))
    shutil.copyfile(HERE / "score_sounds.rs", folder / "src/score_sounds.rs")
    shutil.copyfile(HERE / "solosub_pair.rs", folder / "src/bin/solosub_pair.rs")
    # The source companion includes exactly the two unchanged files used here.
    def selected(rel, raw):
        local, expected = FILES[rel]
        data = raw.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"OneAsr 文件校验失败 {rel}")
        (folder / local).write_bytes(data)

    if oneasr.is_dir():
        for rel in FILES:
            selected(rel, (oneasr / rel).read_bytes())
    else:
        if hashlib.sha256(oneasr.read_bytes()).hexdigest() != ONEASR_SHA:
            raise ValueError("OneAsr 源码包校验失败。")
        with tarfile.open(oneasr, "r:gz") as package:
            files = {m.name.split("/", 1)[1]: m for m in package if m.isfile()}
            for rel in FILES:
                with package.extractfile(files[rel]) as source:
                    selected(rel, source.read())
    with (folder / "Cargo.toml").open("a", encoding="utf-8") as manifest:
        manifest.write(
            '\n[[bin]]\nname="solosub_pair"\npath="src/bin/solosub_pair.rs"\nedition="2024"\n'
        )


def main():
    parser = argparse.ArgumentParser(
        description="编译可选的双稿对齐工具，使用原有本地权重。"
    )
    parser.add_argument("--archive", type=Path, help="本地固定版本源码包")
    parser.add_argument("--oneasr", type=Path, help="本地 OneAsr v2.1.3 源码包或组件源码目录")
    parser.add_argument("--dest", type=Path, default=DEST, help="安装目录")
    args = parser.parse_args()
    if not shutil.which("cargo"):
        parser.error("需要 Rust 工具链和系统链接器。未安装时仍可直接用 OneAsr。")
    with TemporaryDirectory(prefix="solosub-build-") as tmp:
        archive = args.archive or Path(tmp) / "source.tar.gz"
        oneasr = args.oneasr or Path(tmp) / "oneasr.tar.gz"
        with requests.Session() as session:
            session.mount("https://", requests.adapters.HTTPAdapter(max_retries=2))
            for supplied, path, url in (
                (args.archive, archive, URL),
                (args.oneasr, oneasr, ONEASR),
            ):
                if not supplied:
                    response = session.get(url, timeout=(20, 60))
                    response.raise_for_status()
                    path.write_bytes(response.content)
        folder = Path(tmp) / "src"
        prepare(archive, oneasr, folder)
        env = dict(os.environ)
        env.update(
            CARGO_PROFILE_RELEASE_LTO="off", CARGO_PROFILE_RELEASE_CODEGEN_UNITS="12"
        )
        env.setdefault("CARGO_BUILD_JOBS", "4")
        # Respect a user-supplied target directory without checking artifacts into Git.
        target = Path(env.get("CARGO_TARGET_DIR", Path(tmp) / "build")).resolve()
        # Avoid recording the build machine's profile and dependency cache paths
        # in an optional worker rebuilt from a clean checkout.
        flags = env.get("CARGO_ENCODED_RUSTFLAGS", "")
        inherited = flags.split("\x1f") if flags else env.get("RUSTFLAGS", "").split()
        remap = [
            (Path.home(), "/builder"), (folder.resolve(), "/src"), (target, "/build"),
            (Path(env.get("CARGO_HOME", Path.home() / ".cargo")).resolve(), "/cargo"),
            (Path(env.get("RUSTUP_HOME", Path.home() / ".rustup")).resolve(), "/rust"),
        ]
        env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
            inherited + [f"--remap-path-prefix={p}={v}" for p, v in remap]
        )
        env.setdefault("CARGO_PROFILE_RELEASE_STRIP", "symbols")
        subprocess.run(
            [
                "cargo",
                "build",
                "--release",
                "--locked",
                "--bin",
                "solosub_pair",
                "--target-dir",
                str(target),
            ],
            cwd=folder,
            env=env,
            check=True,
        )
        src = target / "release" / EXE
        signature = hashlib.sha256(src.read_bytes()).hexdigest()
        args.dest.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=args.dest) as installed:
            stage = Path(installed)
            shutil.copy2(src, stage / EXE)
            shutil.copyfile(folder / "LICENSE", stage / "LICENSE-CTC")
            shutil.copyfile(folder / "LICENSE-OneAsr", stage / "LICENSE-OneAsr")
            if (folder / "NOTICE").exists():
                shutil.copyfile(folder / "NOTICE", stage / "NOTICE-CTC")
            (stage / "source.txt").write_text(
                URL
                + "\nApache-2.0. Modified by SoloSub: CPU logits cache, single and paired alignment and phonetic scoring.\n"
                + ONEASR
                + "\nMIT. Unmodified segmenter.rs.\n",
                encoding="utf-8",
            )
            (stage / "worker.json").write_text(
                json.dumps({"protocol": 1, "single": 1, "sounds": 1, "revision": REV, "sha256": signature}),
                encoding="utf-8",
            )
            for path in sorted(stage.iterdir(), key=lambda p: p.name == "worker.json"):
                path.replace(args.dest / path.name)
    print(f"双稿对齐工具已安装到 {args.dest}")


if __name__ == "__main__":
    main()
