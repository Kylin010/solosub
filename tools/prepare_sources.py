"""Extract the fixed Windows media sources only. Run in a new working directory."""
from pathlib import Path,PurePosixPath
import hashlib,json,shutil,tarfile,sys
FILES={
 "zlib-1.4.tar.gz":"zlib-1.4",
 "opus-1.6.1.tar.gz":"opus-1.6.1",
 "dav1d-1.5.3.tar.bz2":"dav1d-1.5.3",
 "lame-3.100.tar.gz":"lame-3.100",
 "av-17.1.0.tar.gz":"av-17.1.0",
 "ffmpeg-8.1.1.tar.xz":"ffmpeg-8.1.1",
 "ffmpeg-9.0.2.tar.xz":"standalone/ffmpeg-9.0.2",
}
def prepare(source,work):
 hashes=json.loads((source.parent/"source-hashes.json").read_bytes())
 for n,folder in FILES.items():
  path=source/n
  if (work/folder).exists() or hashlib.sha256(path.read_bytes()).hexdigest()!=hashes[n]:
   raise ValueError("Existing destination or source checksum mismatch: "+n)
 for n,folder in FILES.items():
  target=work/folder
  if target.resolve()!=target or not target.is_relative_to(work):raise ValueError("Invalid target")
  with tarfile.open(source/n) as t:
   tag=None
   for member in t:
    if member.isdir():continue
    rel=PurePosixPath(member.name)
    if tag is None:tag=rel.parts[0]
    if (not member.isfile() or rel.is_absolute() or ":" in member.name or "\\" in member.name
        or len(rel.parts)<2 or tag!=rel.parts[0] or ".." in rel.parts):
     raise ValueError("Unexpected archive member in "+n)
    path=target.joinpath(*rel.parts[1:])
    if path.resolve()!=path or not path.is_relative_to(target):raise ValueError("Invalid extraction path")
    path.parent.mkdir(parents=True,exist_ok=True)
    with t.extractfile(member) as reader,path.open("xb") as writer:shutil.copyfileobj(reader,writer)
  print("Prepared",n,flush=True)
if __name__=="__main__":
 archive=Path(sys.argv[1]).resolve()if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'sources'
 prepare(archive,Path.cwd().resolve())
