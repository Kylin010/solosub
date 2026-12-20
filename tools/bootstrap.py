"""Install pinned OneAsr and OmniASR resources locally. No recordings or keys needed."""

import argparse
import hashlib
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

import imageio_ffmpeg
import requests

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "models.json").read_text("utf8"))
ROOT = HERE.parent / ".tools" / "oneasr"
RELEASE = "https://github.com/eclipse005/OneAsr/releases/download/v2.1.3/OneAsr_2.1.3_windows_cli.zip"
ZIP_HASH = "22d61efb5e7946125289dd72318ef57a1cab68179625b3efb4812f8052bb65fd"
EXE_HASH = "aecc415912cd14066593ab0d7f32f82ed8b061fcf688632bdd19071d522e0590"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for buf in iter(lambda: f.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


def valid(path, expected):
    return path.is_file() and sha(path) == expected


def fetch(url, out, digest):
    if valid(out, digest):
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    for attempt in range(4):
        if valid(tmp, digest):
            tmp.replace(out)
            return
        try:
            n = tmp.stat().st_size if tmp.exists() else 0
            headers = {"Range": f"bytes={n}-"} if n else {}
            with requests.get(
                url, stream=True, headers=headers, timeout=(15, 90)
            ) as res:
                if n and res.status_code == 416:
                    tmp.unlink()
                    continue
                res.raise_for_status()
                if res.status_code == 206 and not res.headers.get(
                    "Content-Range", ""
                ).startswith(f"bytes {n}-"):
                    raise ValueError("invalid range")
                mode = "ab" if res.status_code == 206 else "wb"
                with tmp.open(mode) as dest:
                    for chunk in res.iter_content(1024 * 1024):
                        dest.write(chunk)
            if valid(tmp, digest):
                tmp.replace(out)
                print(f"{out.name}  {out.stat().st_size // 1024:,} KiB  OK", flush=True)
                return
            tmp.unlink(missing_ok=True)
        except (requests.RequestException, ValueError) as exc:
            print(out.name, type(exc).__name__, f"{attempt + 1}/4", flush=True)
        time.sleep(1 + attempt)
    raise RuntimeError(f"下载或哈希验证失败 {out.name}")


def install(local=None):
    exe = ROOT / "oneasr-cli.exe"
    ROOT.mkdir(parents=True, exist_ok=True)
    if not valid(exe, EXE_HASH):
        archive = local / "one.zip" if local else ROOT.parent / "OneAsr-2.1.3.zip"
        if not local:
            fetch(RELEASE, archive, ZIP_HASH)
        if not valid(archive, ZIP_HASH):
            raise ValueError("OneAsr 版本或压缩包校验不匹配")
        with zipfile.ZipFile(archive) as z:
            for name in ["oneasr-cli.exe", "README-cli.txt"]:
                dst = ROOT / name
                tmp = dst.with_suffix(".part")
                with z.open(name) as fin, tmp.open("wb") as fout:
                    shutil.copyfileobj(fin, fout)
                if name == exe.name and not valid(tmp, EXE_HASH):
                    raise ValueError("OneAsr 校验失败")
                tmp.replace(dst)
        if not local:
            archive.unlink()
    ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
    target = ROOT / "bin" / "ffmpeg.exe"
    target.parent.mkdir(exist_ok=True)
    if not valid(target, sha(ff)):
        shutil.copyfile(ff, target)
    model = ROOT / "models" / "omniASR-CTC-300M-v2-hf"
    model.mkdir(exist_ok=True, parents=True)
    for name, digest in SPEC["checks"].items():
        if Path(name).name != name:
            raise ValueError("invalid model path")
        dst = model / name
        if valid(dst, digest):
            continue
        if local:
            src = local / model.name / name
            if not valid(src, digest):
                raise ValueError(f"资源校验不匹配 {name}")
            shutil.copyfile(src, dst)
        else:
            url = f"https://huggingface.co/{SPEC['repo']}/resolve/{SPEC['rev']}/{name}?download=true"
            fetch(url, dst, digest)
    print("本地对齐工具和模型已就绪。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--offline", type=Path, help="Directory with one.zip and omniASR-CTC-300M-v2-hf"
    )
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("此安装器提供 Windows x64 版本。")
    install(args.offline)
