"""Local, bounded-memory playback and microphone capture. No API imports."""
from __future__ import annotations
from pathlib import Path
import re
import time
import wave
from queue import Empty,Full,Queue
from threading import Event,Thread
from datetime import datetime
import av
import numpy as np

def sound():
    import sounddevice as sd
    return sd

def devices():
    sd=sound()
    default=int(sd.default.device[0])
    inputs=[]
    for i,d in enumerate(sd.query_devices()):
        if d['max_input_channels']<1:continue
        host=sd.query_hostapis(d['hostapi'])['name']
        inputs.append((i, str(d['name'])+'  ·  '+str(host),int(d['default_samplerate'])))
    inputs.sort(key=lambda row:(row[0]!=default,'WASAPI'not in row[1]))
    return inputs

class Capture:
    """Stream PCM directly into a seekable WAV. Keep a readable header between writes."""
    def __init__(self,folder,*,source):
        self.folder=Path(folder)
        self.source=source
        self.audio=None
        self.rate=0
        self.frames=0
        self.dropped=0
        self.paused=False
        self.recording=False
        self.level=0.
        self.queue=Queue(maxsize=240)
        self.error=None
        self.finish=Event()
        self.worker=None
        self.path=None

    def start(self,index=None,rate=48000):
        if self.recording or self.path is not None:raise ValueError("这段录音已开始。")
        self.folder.mkdir(parents=True,exist_ok=True)
        self.rate=int(rate)
        path=self.folder/("口播-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".wav")
        stream=self.source(samplerate=self.rate,device=index,channels=1,dtype="int16",
                           blocksize=max(128,self.rate//40),callback=self._received)
        try:
            raw=path.open("xb")
            self.path=path
            self.audio=stream
            self.recording=True
            self.worker=Thread(target=self._write,args=(raw,),daemon=True,name="SoloSub-WAV")
            self.worker.start()
            stream.start()
        except Exception:
            if self.recording:self.stop()
            else:stream.close()
            if self.path and self.path.stat().st_size<=44:self.path.unlink(missing_ok=True)
            raise

    def _received(self,data,frames,info,status):
        if self.paused or not self.recording or self.error:return
        if status:self.dropped+=1
        try:self.queue.put_nowait(bytes(data))
        except Full:self.dropped+=1

    def _write(self,dest):
        try:
            with dest,wave.open(dest,"wb") as w:
                w.setparams((1,2,self.rate,0,"NONE","not compressed"))
                w.writeframes(b"")
                flush_at=self.rate
                while not self.finish.is_set() or not self.queue.empty():
                    try:b=self.queue.get(timeout=.05)
                    except Empty:continue
                    if self.frames*2+len(b)>0xfffffe00:
                        self.error="单段录音达到 WAV 容量上限，已保留之前的录音。";break
                    samples=np.frombuffer(b,dtype='<i2')
                    if not len(samples):continue
                    self.level=min(1.,float(np.max(np.abs(samples.astype(np.int32))))/32768)
                    w.writeframes(b)
                    self.frames+=len(samples)
                    if self.frames>=flush_at:
                        dest.flush();flush_at=self.frames+self.rate
        except Exception:
            self.error="写入录音失败，请检查磁盘空间及目录权限。"

    def stop(self):
        self.recording=False
        try:
            if self.audio:
                try:self.audio.stop()
                finally:self.audio.close()
        except Exception:self.error=self.error or "设备已断开，已保存收到的录音。"
        finally:
            self.audio=None
            self.finish.set()
            if self.worker:self.worker.join(timeout=6)
        if self.worker and self.worker.is_alive():raise OSError("文件尚未写完，请稍后检查录音目录。")
        if self.path and self.path.exists() and self.frames:
            with wave.open(str(self.path))as check:
                if check.getnframes()!=self.frames:raise OSError("录音长度校验失败。")
            return self.path
        if self.path and self.path.exists() and self.path.stat().st_size<=44:self.path.unlink()
        return None

def media_zero(container):
    return float((container.start_time or 0)/av.time_base)

def _seek(c,point):
    if point>.01:
        try:c.seek(max(0,int((point+media_zero(c))*av.time_base)),backward=True)
        except (av.error.FFmpegError,ValueError):pass

def _video(c,desired,limit):
    v=c.streams.video[0]
    zero=media_zero(c)
    _seek(c,desired)
    rate=float(v.average_rate or 25)
    t=desired
    for frame in c.decode(v):
        if limit.is_set():return
        t=frame.time-zero if frame.time is not None else t+1/rate
        if t+1/rate>=desired:yield max(0,t),frame
    return

def frame_pixels(frame,max_width=1600,max_height=1000):
    scale=min(max_width/frame.width,max_height/frame.height,1.)
    w,h=max(1,round(frame.width*scale)),max(1,round(frame.height*scale))
    array=frame.reformat(width=w,height=h,format="rgb24").to_ndarray()
    rotation=int(getattr(frame,"rotation",0) or 0)
    if rotation%90==0 and rotation%360:
        array=np.rot90(array,rotation//90)
    return np.ascontiguousarray(array)

class Pictures:
    """A decoder thread with a one-frame mailbox; seek instead of queuing stale frames."""
    def __init__(self,path):
        self.path=Path(path);self.error=""
        self.last=None;self.requested=0.
        self.stop=Event();self.changed=Event()
        self.thread=Thread(target=self.run,daemon=True,name="SoloSub-frames")
        self.thread.start();self.changed.set()

    def request(self,t):
        self.requested=max(0,t);self.changed.set()

    def run(self):
        try:
            with av.open(str(self.path))as c:
                if not c.streams.video:return
                c.streams.video[0].thread_count=2
                current=None;future=None;buffer=None;published=None
                while not self.stop.is_set():
                    if not self.changed.wait(.15):continue
                    self.changed.clear()
                    if self.stop.is_set():return
                    t=self.requested
                    if buffer is None or (current and (current[0]>t+.045 or t-current[0]>1.4)):
                        buffer=_video(c,t,self.stop);future=next(buffer,None);current=None
                        if future is None and t>.3:
                            buffer=_video(c,max(0.,t-.45),self.stop);future=next(buffer,None)
                    while future and (not current or future[0]<=t+.001) and not self.stop.is_set():
                        current=future;future=next(buffer,None)
                    if current and current[0]!=published and abs(t-self.requested)<.28:
                        self.last=(current[0],frame_pixels(current[1]))
                        published=current[0]
        except Exception as exc:
            self.error="视频解码失败，仍可尝试打开原文件。"
            self.cause=type(exc).__name__

    def close(self):
        self.stop.set();self.changed.set();self.thread.join(timeout=1.5)
        self.last=None

def decoded_audio(path,track,start,rate,cancel):
    """Emit stereo PCM in original timeline order, preserving offset(s) and real gaps."""
    with av.open(str(path))as c:
        audio=c.streams.audio[track-1]
        zero=media_zero(c);_seek(c,start)
        resample=av.AudioResampler(format="s16",layout="stereo",rate=rate)
        cursor=round(start*rate)
        def take(frame):
            nonlocal cursor
            point=round((float(frame.time)-zero)*rate) if frame.time is not None else cursor
            if point+frame.samples<=cursor:return
            gap=point-cursor
            while gap>rate//1000:
                if cancel.is_set():return
                n=min(rate//20,gap)
                yield bytes(4*n)
                gap-=n;cursor+=n
            skip=max(0,cursor-point)
            data=bytes(frame.planes[0])[skip*4:frame.samples*4]
            if data:
                cursor+=len(data)//4;yield data
        for source in c.decode(audio):
            if cancel.is_set():return
            for x in resample.resample(source):yield from take(x)
        for x in resample.resample(None):yield from take(x)

class Playback:
    def __init__(self,path,track,start,*,muted=False,output=None):
        self.path=Path(path);self.track=track;self.start=start
        self.muted=muted;self.output=output
        self.rate=48000
        self.cancel=Event();self.anchor=None
        self.played=0.;self.error=""
        self.thread=Thread(target=self._run,daemon=True,name="SoloSub-sound")
        self.thread.start()

    @property
    def now(self):
        if self.anchor is not None:return self.start+max(0,time.monotonic()-self.anchor)
        return self.start+self.played

    def _run(self):
        try:
            maker=self.output or sound().RawOutputStream
            with maker(samplerate=self.rate,channels=2,dtype="int16",latency=.07)as stream:
                frames=0
                for payload in decoded_audio(self.path,self.track,self.start,self.rate,self.cancel):
                    for lo in range(0,len(payload),4096):
                        if self.cancel.is_set():
                            if hasattr(stream,"abort"):stream.abort()
                            return
                        block=payload[lo:lo+4096]
                        stream.write(bytes(len(block))if self.muted else block)
                        frames+=len(block)//4
                        self.played=max(0.,frames/self.rate-float(stream.latency))
            self.played=frames/self.rate
        except Exception as exc:
            self.cause=type(exc).__name__
            self.error="当前声音设备无法播放，已切换为静音预览。"
        self.anchor=time.monotonic()-self.played

    def close(self):
        self.cancel.set();self.thread.join(timeout=.4)

def cues(path):
    from ..interchange import read_track
    return read_track(path) if path else []

def script_text(seq):
    """Use only recognised words, newlines and punctuation. No LLM rewriting."""
    from ..captions import dialogue_punctuation

    paragraphs=[];part="";end=0
    for a,b,text in seq:
        line=re.sub(r"(?<=[a-zA-Z0-9])\s*\n\s*(?=[a-zA-Z0-9])"," ",text.strip())
        line=re.sub(r"\s*\n\s*","",line)
        if not line:continue
        if part and (a-end>=1.25 or len(part)>=120):
            paragraphs.append(part if part[-1]in "。！？?!…." else part+"。");part=""
        if part and part[-1]not in "。，、！？?!…：,；：.;:":
            part+=("。" if a-end>.45 else "，")
        if part and part[-1] in ".,;!?:" and line[0].isascii() and line[0].isalnum():
            part+=" "
        part+=line;end=b
    if part:paragraphs.append(part if part[-1]in "。！？?!…." else part+"。")
    return "\n\n".join(dialogue_punctuation(p) for p in paragraphs)+"\n"
