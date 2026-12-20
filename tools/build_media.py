"""Build the audio/video components from the unmodified sources in a dedicated work folder."""
import os,sys,subprocess,shutil,json,re
from pathlib import Path
here=Path(__file__).resolve().parent
base=Path.cwd().resolve()
logs=base/"logs"
logs.mkdir(exist_ok=True)
vc=Path(os.environ.get('VCVARS',r'C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat'))
if not vc.is_file():raise Exception('Set VCVARS to the location of vcvars64.bat')
msys=Path(os.environ.get('MSYS_ROOT',r'C:\msys64'))
py=base/'py312/python.exe'
static_cli = "ff9" in sys.argv
prefix=base/("native-mt" if static_cli else "native-md")
runtime_flag="-MT" if static_cli else "-MD"
ninja=base/'py312/Lib/site-packages/bin'
cmdwin=Path(os.environ['SYSTEMROOT'])/'System32/cmd.exe'
def build_env():
 env={k:v for k,v in os.environ.items() if k.upper() in ('HOME','TEMP','TMP','SYSTEMROOT','WINDIR','PROGRAMFILES','PROGRAMFILES(X86)','PROGRAMW6432','PROGRAMDATA','PATH','PATHEXT','COMSPEC','LOCALAPPDATA','USERPROFILE','APPDATA','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE','COMMONPROGRAMFILES','COMMONPROGRAMFILES(X86)','SYSTEMDRIVE','VSINSTALLDIR')}
 raw=subprocess.check_output([str(cmdwin),'/d','/u','/c','call',str(vc),'>nul','&&','set'],env=env,creationflags=subprocess.CREATE_NO_WINDOW,cwd=base)
 for row in raw.decode('utf-16-le','replace').splitlines():
  k,_,v=row.partition('=')
  if k:env[k.upper()]=v
 env.update(PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="0",VSLANG="1033",NINJA=str(ninja/'ninja.exe'),CC='cl',CXX='cl',SOURCE_DATE_EPOCH="1798760000",DISTUTILS_USE_SDK='1',MSSdk='1',VSCMD_SKIP_SENDTELEMETRY='1')
 env["PATH"]=os.pathsep.join(map(str,[base/'bin',ninja,base/'py312',Path(env['VCTOOLSINSTALLDIR'])/'bin/Hostx64/x64',msys/'usr/bin',msys/'ucrt64/bin',env["PATH"]]))
 # Remap MSVC's absolute __FILE__ strings in assert paths without altering binaries.
 env['CL'] = '-experimental:deterministic "-pathmap:' + str(base) + '=src"'
 env['INCLUDE']=str(prefix/'include')+';'+env['INCLUDE']
 env['LIB']=str(prefix/'lib')+';'+env['LIB']
 return env
def run(cmd,log,env,cwd=base):
 path=logs/(log+'.log')
 print('start',log,flush=True)
 with path.open('wb')as f:
  p=subprocess.run([str(c)for c in cmd],cwd=cwd,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW,env=env)
 if p.returncode:
  err=path.read_text('utf-8','replace').splitlines()
  for line in [line for line in err if 'error 'in line.lower() or 'fail:'in line.lower()][:4]+err[-6:]:
   print(line[-211:])
  raise SystemExit(p.returncode)
 print('done',log,flush=True)
def deps(env):
 tag="-mt" if static_cli else "-md"
 if not (prefix/'lib/libdav1d.a').exists():
  conf=[py,'-m','mesonbuild.mesonmain','setup','build-dav1d'+tag,'dav1d-1.5.3','--prefix',prefix,'--libdir','lib','--buildtype','release','--default-library','static','-Db_vscrt='+tag[1:],'-Denable_tests=false','-Denable_tools=false']
  if (base/('build-dav1d'+tag)/'build.ninja').exists():conf+=['--reconfigure']
  run(conf,'dav-setup'+tag,env)
  run([env['NINJA'],'-C','build-dav1d'+tag,'-j','6','install'],'dav1d'+tag,env)
 for name,version,args in [('zlib','1.4',['-DZLIB_BUILD_TESTING=OFF','-DZLIB_BUILD_SHARED=OFF','-DZLIB_BUILD_STATIC=ON']),('opus','1.6.1',['-DOPUS_STATIC_RUNTIME='+('ON' if static_cli else 'OFF'),'-DOPUS_BUILD_PROGRAMS=OFF','-DOPUS_BUILD_TESTING=OFF','-DOPUS_BUILD_SHARED_LIBRARY=OFF','-DOPUS_INSTALL_PKG_CONFIG_MODULE=ON'])]:
  cmake=shutil.which('cmake.exe')
  run([cmake,'-S',name+'-'+version,'-B','build-'+name+tag,'-G','Ninja','-DCMAKE_C_COMPILER=cl','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_POLICY_VERSION_MINIMUM=3.5','-DCMAKE_INSTALL_PREFIX='+str(prefix),'-DBUILD_SHARED_LIBS=OFF','-DCMAKE_POLICY_DEFAULT_CMP0091=NEW','-DCMAKE_MSVC_RUNTIME_LIBRARY='+('MultiThreaded' if static_cli else 'MultiThreadedDLL'),*args],name+'-setup'+tag,env)
  run([env['NINJA'],'-C','build-'+name+tag,'-j','6','install'],name+tag,env)
 print([f.name for f in (prefix/'lib').iterdir()])

def lame(env):
 src=base/'lame-3.100'
 flags=['MSVCVER=Win64','ASM=NO','MACHINE=/machine:X64','ADDL_OBJ=',
        'CC_OPTS=/nologo /DWin64 /O2 /MT /GS /Zp8 /D_CRT_SECURE_NO_WARNINGS /D_CRT_NONSTDC_NO_WARNINGS']
 run(['nmake.exe','/NOLOGO','/f','Makefile.MSVC',*flags,'config.h','libmp3lame-static.lib'],'lame',env,src)
 (prefix/'include/lame').mkdir(parents=True,exist_ok=True)
 shutil.copyfile(src/'include/lame.h',prefix/'include/lame/lame.h')
 shutil.copyfile(src/'output/libmp3lame-static.lib',prefix/'lib/mp3lame.lib')

def prepare_libs(env):
 libs=prefix/'lib'
 for origin,new in [('libdav1d.a','dav1d.lib'),('libzs.lib','zlib.lib')]:
  shutil.copyfile(libs/origin, libs/new)
 if not (libs/'opus.lib').exists():
  shutil.copyfile(libs/'opus_static.lib',libs/'opus.lib')
 env.pop('CC',None);env.pop('CXX',None)
 env.update(PKG_CONFIG_PATH=str(libs/'pkgconfig'),PKG_CONFIG_LIBDIR=str(libs/'pkgconfig'),LC_ALL='C',MSYS2_PATH_TYPE="inherit",MSYSTEM='MSYS',SHELL='/usr/bin/bash',CHERE_INVOKING='1',MAKEFLAGS='')
 env['CL'] += ' -utf-8 -nologo'
 env['LIB']=str(libs)+';'+env['LIB'];env['INCLUDE']=str(prefix/'include/opus')+';'+env['INCLUDE']
def ff(env,version):
 prepare_libs(env)
 shared=version.startswith('8')
 src=(base if shared else base/'standalone')/('ffmpeg-'+version)
 suffix='ff8'if shared else 'ff9-cli'
 flags=['--toolchain=msvc','--extra-cflags='+runtime_flag,'--extra-cxxflags='+runtime_flag,'--arch=x86_64','--target-os=win64','--prefix=./solosub-out','--disable-filter=gfxcapture','--disable-doc','--disable-debug','--disable-gpl','--disable-version3','--disable-nonfree','--disable-autodetect','--enable-zlib','--enable-libdav1d','--enable-libopus','--enable-d3d11va','--enable-dxva2','--enable-mediafoundation','--disable-ffplay','--disable-ffprobe']
 if shared: flags+=['--enable-shared','--disable-static','--disable-programs']
 else:flags+=['--disable-shared','--enable-static','--enable-libmp3lame']
 bash=[msys/'usr/bin/bash.exe','--noprofile','--norc','-c']
 if not (src/'ffbuild/config.mak').exists() or 'reconfigure'in sys.argv:
  run([*bash,'bash ./configure '+' '.join(flags)],suffix+'-configure',env,src)
 if 'configure-only'in sys.argv:return
 run([*bash,'make -j5'],suffix+'-make',env,src)
 run([*bash,'make prefix=./solosub-out install'],suffix+'-install',env,src)
if __name__=='__main__':
 if 'ff8' in sys.argv and 'ff9' in sys.argv: raise ValueError('Use a separate invocation for each FFmpeg runtime.')
 env=build_env()
 if 'deps' in sys.argv:deps(env)
 if static_cli and ('deps'in sys.argv or 'lame-only'in sys.argv):lame(env)
 if 'lame-only'in sys.argv:sys.exit(0)
 if 'deps-only' in sys.argv:sys.exit(0)
 if 'ff8' in sys.argv:ff(env,'8.1.1')
 if 'ff9'in sys.argv:ff(env,'9.0.2')