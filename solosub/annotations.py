"""Import confirmed annotations locally, from a browser export or the user's original media."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import zipfile
from pathlib import Path

from . import feedback, speaker, voicebank
from .captions import letters

MANIFEST = "labels.json"


def media_tag(path):
    """Cheap source mismatch guard, not an authenticity or full integrity guarantee."""
    path=Path(path)
    length=path.stat().st_size
    with path.open("rb")as f:
        front=f.read(131072)
        f.seek(max(0,length-131072))
        end=f.read(131072)
    return hashlib.sha256(front+end).hexdigest()


def _selected(data):
    if not isinstance(data,dict) or data.get('version')!=1 or data.get('kind')!='solosub-confirmed':
        raise ValueError("无法识别标注文件版本。")
    if not isinstance(data.get("entries"),list):raise ValueError("缺失标注清单。")
    if not isinstance(data.get("source"),str) or not data['source'].strip():
        raise ValueError("未标明来源文件。")
    name=speaker._line(data.get("speaker"))
    chosen=[]
    for r in data["entries"]:
        if not isinstance(r,dict) or r.get("confirmed") is not True:
            continue
        if r.get("scope")=="phrase" or r.get("audio_approved") is False:
            continue
        a,b=r.get('start'),r.get('end')
        if (not all(type(x)in (int,float) and math.isfinite(x)for x in [a,b])
                or a<0 or not .1-1e-6<=b-a<=16.000001):
            raise ValueError("确认的每句话应为 0.1 至 16 秒。")
        text=speaker._line(r.get("text"))
        term=r.get("term","")
        if not isinstance(term,str)or(term and (not letters(term) or letters(term)not in letters(text))):
            raise ValueError("重点词要出现在本句正确文字里。")
        alts=r.get("confusions",[])
        if not isinstance(alts,list)or not all(isinstance(v,str)for v in alts):
            raise ValueError("易错写法应是一个列表。")
        feedback.tags(r)
        chosen.append(r)
    if not chosen:raise ValueError("尚未选定可入库的完整语音。")
    return name,chosen


def _read_file(path):
    p=Path(path)
    if p.suffix.casefold()!='.zip':
        return json.loads(p.read_text('utf-8-sig'))
    with zipfile.ZipFile(p)as z:
        names=z.namelist()
        if len(names)!=len(set(names))or MANIFEST not in names or z.getinfo(MANIFEST).file_size>4_000_000:
            raise ValueError("标注包的清单无效。")
        return json.loads(z.read(MANIFEST).decode('utf-8-sig'))


def _zip_wavs(path,rows):
    """Read named WAV members directly. Never extract user-controlled paths."""
    with zipfile.ZipFile(path)as z:
        for idx,r in enumerate(rows,1):
            expected=f"clip-{idx:04d}.wav"
            if r.get('file')!=expected or z.getinfo(expected).file_size>516096:
                raise ValueError("标注音频名称或大小不匹配。")
            raw=z.read(expected)
            if hashlib.sha256(raw).hexdigest()!=r.get("sha256"):
                raise ValueError("标注录音校验失败。")
            clean=voicebank._safe_clip(raw)
            if abs((len(clean)-44)/32000-(r["end"]-r["start"]))>.065:
                raise ValueError("标注片段长度与清单不符。")
            yield clean


def _cut_wavs(path,rows,name,track):
    with tempfile.TemporaryDirectory(prefix="solosub-labels-")as temp:
        manifest=Path(temp)/"selected.json"
        for r in rows:
            profile=speaker.add(manifest,name,path,r["start"],r["end"],r["text"],track=track)
            yield profile.examples[-1][1]


def prepare(labels,*,media=None,track=1):
    labels=Path(labels).resolve(strict=True)
    raw=_read_file(labels)
    name,rows=_selected(raw)
    if labels.suffix.casefold()=='.zip':
        clips=_zip_wavs(labels,rows)
    else:
        if media is None:raise ValueError("纯标注需要指定对应的本地原音视频文件。")
        path=Path(media).resolve(strict=True)
        sig=raw.get("fingerprint")
        if (path.stat().st_size!=raw.get("size") or (sig and media_tag(path)!=sig)
                or (not sig and path.name!=raw['source'])):
            raise ValueError("原文件与标注的大小或指纹不一致，请检查来源。")
        clips=_cut_wavs(path,rows,name,track)
    examples=[];annotations={};terms=[]
    for row,wav in zip(rows,clips,strict=True):
        key=hashlib.sha256(wav).hexdigest()
        if key in annotations:raise ValueError("同一段声音被重复标注，请合并后导入。")
        examples.append((row['text'],wav))
        annotations[key]={'term':row.get('term',''),'confusions':row.get('confusions',[])}
        if row.get("term"):terms.append(row["term"])
    return speaker.Profile(name,tuple(dict.fromkeys(terms)),'',None,tuple(examples)),annotations,raw


def import_labels(labels,library,*,media=None,track=1,source=None,rate=None):
    data,cues,meta=prepare(labels,media=media,track=track)
    profile=speaker.Profile(data.name,data.terms,data.notes,speaker._rate(rate),data.examples)
    origin=source or Path(meta['source']).stem
    return voicebank.ingest(library,profile,origin,cues)


def pack(labels,output,media,*,track=1):
    """Export only confirmed audio and its labels. Does not include the original recording."""
    profile,items,meta=prepare(labels,media=media,track=track)
    _,rows=_selected(meta)
    output=Path(output).resolve()
    if output.suffix.lower()!='.zip' or output.exists():raise ValueError("请使用一个尚未存在的 ZIP 文件名。")
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent,prefix='.export-')as td:
        tmp=Path(td)/'labels.speaker.zip'
        with zipfile.ZipFile(tmp,'x',compression=zipfile.ZIP_STORED)as z:
            result=[]
            for idx,((text,wav),row)in enumerate(zip(profile.examples,rows,strict=True),1):
                filename=f"clip-{idx:04d}.wav"
                entry={k:row[k]for k in ('start','end','term','confusions','issues','confirmed')if k in row}
                entry.update(file=filename,text=text,sha256=hashlib.sha256(wav).hexdigest())
                result.append(entry);z.writestr(filename,wav)
            short={'speaker':profile.name,'kind':'solosub-confirmed','version':1,'source':Path(meta['source']).name,'entries':result}
            z.writestr(MANIFEST,json.dumps(short,ensure_ascii=False).encode())
        prepare(tmp)
        tmp.rename(output)
    return len(items)


def main():
    p=argparse.ArgumentParser(description='从离线打标台导入，或打包已确认的短录音。不联网。')
    p.add_argument('labels',type=Path)
    target=p.add_mutually_exclusive_group(required=True)
    target.add_argument('--library',type=Path)
    target.add_argument('--pack',type=Path)
    p.add_argument('--media',type=Path)
    p.add_argument('--rate',type=float)
    p.add_argument('--source')
    p.add_argument('--track',type=int,default=1)
    a=p.parse_args()
    if a.pack:
        n=pack(a.labels,a.pack,a.media,track=a.track)
        print('已打包',n,'个选中的片段。')
    else:
        n=import_labels(a.labels,a.library,media=a.media,track=a.track,source=a.source,rate=a.rate)
        print('标注库现有',n,'条。')


if __name__=='__main__':main()
