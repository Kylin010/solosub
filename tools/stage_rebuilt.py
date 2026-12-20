"""Prepare only locally rebuilt media components in a new media/ cache directory."""
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

def stage(folder):
    work = Path.cwd().resolve()
    cache = Path(folder).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / "media"
    if target.exists():
        raise FileExistsError("Use a clean cache directory for this media build.")
    ff = work / "standalone/ffmpeg-9.0.2/solosub-out/bin/ffmpeg.exe"
    wheel, = (work / "media-wheels").glob("av-17.1.0-*.whl")
    with TemporaryDirectory(dir=cache) as tmp:
        data = Path(tmp) / "media"
        data.mkdir()
        with ZipFile(wheel) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                dest = (data / i.filename).resolve()
                if (not dest.is_relative_to(data) or dest.exists()
                        or dest.relative_to(data).parts[0] not in {"av","av.libs","av-17.1.0.dist-info"}):
                    raise ValueError("Unexpected wheel member " + i.filename)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
        for lib in (work / "ffmpeg-8.1.1/solosub-out/bin").glob("*.dll"):
            if lib.read_bytes() != (data / "av.libs" / lib.name).read_bytes():
                raise ValueError("Unexpected library contents " + lib.name)
        shutil.copyfile(ff, data / "ffmpeg.exe")
        data.rename(target)
    print("Rebuilt media cache ready:", target)

if __name__ == "__main__":
    stage(sys.argv[1])
