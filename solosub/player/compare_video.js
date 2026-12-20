const $=id=>document.getElementById(id), data=JSON.parse($('data').textContent),v=$('movie'),names=Object.keys(data.tracks);
const fmt=n=>String(Math.floor(n/60)).padStart(2,'0')+':'+String(Math.floor(n%60)).padStart(2,'0');
const pairKey='SoloSub-pair/v2/'+data.source,clockKey='SoloSub-time/'+data.source;
const defaultTrack=names.includes(data.defaultTrack)?data.defaultTrack:
 names.find(id=>data.tracks[id].name==='同稿 · 单行')||names[0];
let k=defaultTrack,other=names[1],curr=-1,hide=false,lastSaved=-1;
const pairName=key=>data.tracks[key].name;
function trackName(key){
 const value=pairName(key);
 const single=data.singleTrack||(data.tracks[defaultTrack]?.name==='同稿 · 单行'?defaultTrack:null);
 if(single&&key===single&&single!=='a')return pairName('a')+' · 单行';
 if(single&&key==='a'&&single!=='a')return value+' · 双行';
 return value
}
const distinctFrom=a=>names.find(key=>key!==a&&JSON.stringify(data.tracks[key].cues)!==JSON.stringify(data.tracks[a].cues))||names.find(key=>key!==a)||a;
other=[data.preferredTrack,data.referenceTrack,names[0]].find(x=>names.includes(x)&&x!==k)||distinctFrom(k);
try{
 const [a,b]=JSON.parse(localStorage.getItem(pairKey)||'[]');
 if(names.includes(a)&&names.includes(b)&&a!==b){k=a;other=b}
}catch{}
function startIndex(arr,t){
 let lo=0,hi=arr.length;
 while(lo<hi){const m=(lo+hi)>>1;if(arr[m][0]<=t)lo=m+1;else hi=m}
 const i=lo-1;return i>=0&&t<arr[i][1]?i:-1
}
const lastText={A:null,B:null};
function paintCaption(side,key,t){
 const table=window.soloFlow?.current(side)??data.tracks[key].cues;
 const i=startIndex(table,t),s=hide||window.soloFlow?.visible(side)===false||i<0?'':table[i][2];
 if(lastText[side]!==s){
  const row=$('row'+side);$(side==='A'?'cc':'ccB').textContent=s;
  row.hidden=!s;lastText[side]=s;
 }
 return startIndex(data.tracks[key].cues,t)
}
function update(){
 const t=v.currentTime;
 const i=paintCaption('A',k,t);paintCaption('B',other,t);
 window.soloFlow?.sampleAt(t);
 if(curr!==i){
  $('line'+curr)?.classList.remove('active');curr=i;
  const e=$('line'+i);
  if(e){e.classList.add('active');if(!$('search').value&&!$('list').matches(':hover')){
    const box=$('list'),y=e.getBoundingClientRect().top-box.getBoundingClientRect().top;
    if(y>box.clientHeight-e.offsetHeight||y<0)box.scrollTop+=y-box.clientHeight*.25
  }}
 }
 if(Math.floor(t/3)!==lastSaved&&v.readyState){lastSaved=Math.floor(t/3);try{localStorage.setItem(clockKey,String(t))}catch{}}
}
function resizeScreen(){
 const b=$('box'),w=b.clientWidth,h=b.clientHeight,ar=v.videoWidth/v.videoHeight||16/9;
 if(!(w>0&&h>0&&ar>0&&Number.isFinite(ar)))return;
 const width=Math.min(w,h*ar);$('screen').style.width=width+'px';$('screen').style.height=width/ar+'px';
}
if(window.ResizeObserver)new ResizeObserver(resizeScreen).observe($('box'));
window.addEventListener('resize',resizeScreen);v.addEventListener('loadedmetadata',resizeScreen);
function bindPreviewAudio(){
 if(!data.previewAudio)return;
 const audio=new Audio(),box=$('box');
 const label=document.createElement('label'),volume=document.createElement('input');
 label.id='sourceVolume';volume.type='range';volume.min='0';volume.max='100';volume.value='100';
 volume.setAttribute('aria-label','所选音轨音量');
 label.append('音轨 '+data.audioIndex,volume);
 $('previewControls').after(label);
 // A local file cannot be assumed to expose audioTracks in every browser.
 v.defaultMuted=true;v.muted=true;
 v.addEventListener('volumechange',()=>{if(!v.muted)v.muted=true});
 volume.oninput=()=>{audio.volume=Number(volume.value)/100};
 const align=(force=false)=>{
   if(audio.readyState&&Number.isFinite(v.currentTime)&&(force||Math.abs(audio.currentTime-v.currentTime)>.10))audio.currentTime=v.currentTime;
   audio.playbackRate=v.playbackRate
 };
 const problem=()=>{$('err').hidden=false;$('err').textContent='无法播放选择的音轨，请把复听音频与网页放在一起。'};
 function play(){
   if(v.paused||v.seeking)return;
   align(true);
   audio.play().catch(e=>{if(e.name!=='AbortError')problem()})
 }
 for(const name of ['pause','waiting','seeking','ended'])v.addEventListener(name,()=>audio.pause());
 v.addEventListener('play',play);
 v.addEventListener('playing',()=>{if(audio.paused)play()});
 v.addEventListener('seeked',()=>{align(true);play()});
 v.addEventListener('timeupdate',()=>{if(!v.paused&&!v.seeking)align()});
 v.addEventListener('ratechange',()=>align());
 audio.addEventListener('loadedmetadata',()=>align(true));
 audio.addEventListener('error',problem);
 window.addEventListener('pagehide',()=>audio.pause());
 box.classList.add('separateAudio');
 audio.preload='auto';audio.src=data.previewAudio;
}
function seekPreview(delta){
 const duration=v.duration;
 if(!Number.isFinite(duration)||duration<=0)return;
 endAt=null;pinPlayback=false;
 v.currentTime=Math.max(0,Math.min(duration,v.currentTime+delta));
 update()
}
function trackControls(){
 for(const id of ['trackA','trackB']){
  const select=$(id);
  for(const key of names){
   const label=trackName(key);
   select.add(new Option(label,key));
  }
  select.addEventListener('change',()=>{
   const value=select.value;
   if((id==='trackA'&&value===other)||(id==='trackB'&&value===k))setPair(other,k);
   else if(id==='trackA')setPair(value,other);else setPair(k,value);
  })
 }
 $('swap').onclick=()=>setPair(other,k);
 $('search').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)$('list').firstChild?.click()};
 $('back').onclick=()=>seekPreview(-3);
 $('back').title='← 退 3 秒  ·  → 进 3 秒';
 v.setAttribute('aria-keyshortcuts','ArrowLeft ArrowRight');
 $('hide').onclick=()=>{hide=!hide;window.soloFlow?.syncLabels();update()};
 $('hide').textContent='隐藏双轨';
 bindFullscreen();
 v.ontimeupdate=update;v.onseeked=update;v.onerror=()=>$('err').hidden=false;
 if(v.requestVideoFrameCallback){function frame(){update();v.requestVideoFrameCallback(frame)}v.requestVideoFrameCallback(frame)}
 bindPreviewAudio();
 $('original').href=data.video;v.src=data.video;
}
function setPair(a,b,bookmark=true){
 if(!names.includes(a))return;
 if(!names.includes(b)||a===b)b=distinctFrom(a);
 const prior=k;
 k=a;other=b;$('trackA').value=k;$('trackB').value=other;
 for(const id of ['ass','srt']){
   const control=$(id);control.hidden=!data.tracks[k][id];if(control.hidden){control.removeAttribute('href');continue}control.href=data.tracks[k][id];control.title='下载 A 轨 · '+pairName(k);
   control.textContent=id==='ass'?'A 轨 ASS':'A 轨 SRT';
 }
 $('about').textContent='两轨字幕分别按原时间显示。位置可调，导出 ASS 时保留位置，SRT 由播放器定位。下载对应 A 轨。';
 if(prior!==k&&mode==='notes')mode='diff';
 window.soloFlow?.refresh();
 curr=-2;draw();update();
 try{localStorage.setItem(pairKey,JSON.stringify([k,other]))}catch{}
 if(bookmark&&active)rememberPair(active);
 if(active)locateLine(active)
}
function rememberPair(q){
 const point=mode==='all'?'t'+(q.start+Math.min(.12,(q.end-q.start)/2)).toFixed(3):q.i;
 try{history.replaceState(null,'','#'+k+'/'+point+'/'+other+(['notes','all','check','audit'].includes(mode)?'/'+mode:''))}catch{}
}
function drawTimeline(){
 const term=$('search').value.trim().toLowerCase().replace('：',':'),box=$('list'),rows=data.tracks[k].cues;
 box.replaceChildren();curr=-2;const frag=document.createDocumentFragment();
 rows.forEach(([start,end,body],idx)=>{
  const q=nearestRow((start+end)/2),a=body.replaceAll('\n',' '),b=q.clips[other];
  if(term&&![a,b,q.word,fmt(start),noteFor(q)].join(' ').toLowerCase().includes(term))return;
  const el=cueCard();el.id='line'+idx;el.dataset.case=q.i;
  el.append(timeButton(start),captionText('A',body,'lineA',a),captionText('B',b,'lineB'));
  if(noteFor(q))el.append(tag('span','备注　'+noteFor(q),'noteLine'));
  frag.append(el)
 });
 box.append(frag);$('count').textContent=box.children.length+' 条';update()
}
