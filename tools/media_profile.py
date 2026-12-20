"""Check the actual bundled Windows media runtime. Never inspect an end user's media."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import subprocess


def verify_binaries(root: Path) -> dict:
    sp = root / "runtime" / "Lib" / "site-packages"
    dlls = sorted(p.name.lower() for p in (sp / "av.libs").glob("*.dll"))
    expected = sorted((
        "avcodec-62.dll", "avformat-62.dll", "avutil-60.dll", "avfilter-11.dll",
        "avdevice-62.dll", "swresample-6.dll", "swscale-9.dll"
    ))
    if dlls != expected:
        raise ValueError(f"未通过 FFmpeg 动态库清单核对：{dlls}")
    forbidden = ("-asio.dll", "x264", "x265")
    for binary in root.rglob("*"):
        if binary.is_file() and any(k in binary.name.lower() for k in forbidden):
            raise ValueError("检测到不属于本发行配置的文件：" + binary.name)
    if not (sp / "_sounddevice_data/portaudio-binaries/libportaudio64bit.dll").is_file():
        raise ValueError("缺少标准 PortAudio。")

    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC"}}
    home = Path(env["SYSTEMROOT"])
    env.update(PATH=os.pathsep.join(map(str,[home/"System32",home])),
               PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", QT_QPA_PLATFORM="offscreen")
    def run(cmd):
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=45,
            cwd=root, env=env, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
            check=True, encoding="utf8",errors="replace").stdout
    cli = sp / "imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe"
    absolute_source = re.compile(
        rb"(?i)(?:\b[a-z]:[\\/]|/(?:home|users|tmp)/)"
        rb"[^\0\r\n]{1,300}\.(?:c|cpp|h|asm|rs|pyx|pdb)(?:\x00|$)"
    )
    for target in [cli, *(sp / "av.libs").glob("*.dll"), *(sp / "av").rglob("*.pyd")]:
        if absolute_source.search(target.read_bytes()):
            raise ValueError("媒体程序内含构建机路径，请检查编译器路径映射：" + target.name)
    data = run([str(cli), "-version"])
    if not data.startswith("ffmpeg version 9.0.2") or "GNU Lesser General Public License" not in " ".join(run([str(cli), "-hide_banner", "-L"]).split()):
        raise ValueError("命令行版需使用指定版本的 LGPL 构建。")
    probe = r'''
import ctypes, json, os
from pathlib import Path
import av
p=Path(av.__file__).resolve().parent.parent/'av.libs'
result={'pyav':av.__version__,'shared_version':av.ffmpeg_version_info,'libs':{}}
for target in sorted(p.glob('*.dll')):
    lib=ctypes.CDLL(str(target))
    name=target.name.split('-')[0]
    row={}
    for key in ('configuration','license'):
        func=getattr(lib,name+'_'+key)
        func.restype=ctypes.c_char_p
        row[key]=func().decode()
    result['libs'][name]=row
for codec in ('h264','hevc','libdav1d','aac','mp3','libopus'):
    av.Codec(codec,'r')
for codec in ('pcm_s16le','qtrle','prores_ks','mjpeg'):
    av.Codec(codec,'w')
print(json.dumps(result))
'''
    found = json.loads(run([str(root/"runtime/python.exe"),"-B","-X","utf8","-c",probe]))
    if found["pyav"] != "17.1.0" or found["shared_version"] != "8.1.1":
        raise ValueError("PyAV 或动态链接的 FFmpeg 版本不匹配。")
    configs = [data, *(v["configuration"] for v in found["libs"].values())]
    for config in configs:
        if not all(flag in config for flag in ("--disable-gpl","--disable-nonfree","--enable-libdav1d")):
            raise ValueError("音视频构建未明确关闭 GPL 与 nonfree 选项或缺少 AV1 支持。")
        if any(flag in config for flag in ("--enable-gpl","--enable-nonfree","--enable-libx264","--enable-libx265")):
            raise ValueError("音视频构建超出已验证的配置。")
    if "--enable-libmp3lame" not in data or "--disable-version3" not in data:
        raise ValueError("独立程序不符合含 MP3 编码器的发布配置。")
    if any(not v["license"].startswith("LGPL") for v in found["libs"].values()):
        raise ValueError("FFmpeg 运行时许可报告不符合此配置。")
    found["cli"] = data
    found["dlls"] = dlls
    return found
