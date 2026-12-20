"""Build the untouched PyAV 17.1.0 sdist against the local FFmpeg 8.1.1 DLLs."""
from build_media import *
import zipfile
env=build_env()
env.update(PYTHONUTF8="1",CL=env["CL"]+" -utf-8 -nologo",CYTHON_NTHREADS="4",MAX_JOBS='4',PIP_DISABLE_PIP_VERSION_CHECK="1",PIP_NO_INDEX="1",VSLANG="1033")
src=base/'av-17.1.0'
ff=base/'ffmpeg-8.1.1/solosub-out'
if 'prepare' in sys.argv:
 (ff/'include').mkdir(parents=True,exist_ok=True)
 (ff/'lib').mkdir(parents=True,exist_ok=True)
 run([py,'setup.py','--ffmpeg-dir='+str(ff),'--name'],'pyav-prepare',env,src)
else:
 for path in sorted((ff/'bin').glob('*.lib')):shutil.copyfile(path,ff/'lib'/path.name)
 assert (ff/'lib/avcodec.lib').is_file() and (ff/'include/libavcodec/avcodec.h').is_file()
 run([py,'setup.py','--ffmpeg-dir='+str(ff),'build_ext','--parallel','5','bdist_wheel'],'pyav-build',env,src)
 built=next((src/'dist').glob('av-17.1.0-*.whl'))
 # Keep these dynamically replaceable (no random hash suffix in the DLL names).
 env['PATH']=os.pathsep.join(map(str,[ff/'bin',base/'py312',Path(env['SYSTEMROOT'])/'System32',env['SYSTEMROOT']]))
 run([py,'-m','delvewheel','repair','--add-path',ff/'bin','--no-mangle-all','-w',base/'media-wheels',built],'pyav-bundle',env)
 wheel=next((base/'media-wheels').glob('av-17.1.0-*.whl'))
 with zipfile.ZipFile(wheel)as wheeldata:
  dlls=[n for n in wheeldata.namelist() if n.lower().endswith('.dll')]
  print('built',wheel.name,'dlls',dlls)
  if len(dlls)!=7 or any('.libs/'not in n for n in dlls):raise ValueError('unexpected DLL list')