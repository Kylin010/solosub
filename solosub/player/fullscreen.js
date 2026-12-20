/* Keep the player and its two caption layers in the same fullscreen element.
   If a platform insists on video-only playback, give its native player real cues. */
function bindFullscreen(){
 const box=$('box'),main=$('full'),inline=document.createElement('button');
 inline.type='button';inline.id='expandVideo';inline.setAttribute('aria-label','全屏显示视频和字幕');
 inline.innerHTML='<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5"/></svg>';
 box.append(inline);
 v.setAttribute('controlslist','nofullscreen');v.setAttribute('playsinline','');
 v.setAttribute('webkit-playsinline','');
 const fs=()=>document.fullscreenElement||document.webkitFullscreenElement;
 const controls=$('previewControls');
 const enlarged=()=>fs()===box||box.classList.contains('windowFull');
 let native=null,nativeKey='',nativeIOS=false;
 function nativeSubs(){
   const active=fs()===v||nativeIOS;
   if(!active){if(native)native.mode='disabled';nativeKey='';return}
   if(!v.addTextTrack||!window.VTTCue)return;
   const edit=!$('timingShell').hidden, key=edit?'edited':[k,other,hide].join('.');
   if(native&&nativeKey===key)return;
   try{
    if(!native)native=v.addTextTrack('subtitles','solosub 双轨','zh-CN');
    native.mode='hidden';nativeKey=key;
    for(const cue of Array.from(native.cues||[]))native.removeCue(cue);
    if(hide&&!edit){native.mode='disabled';return}
    const tracks=edit?(window.soloEditedCues?.()||[]):['A','B']
      .filter(side=>window.soloFlow?.visible(side)!==false)
      .map(side=>window.soloFlow?.current(side)??data.tracks[side==='A'?k:other].cues);
    const edges=[...new Set(tracks.flatMap(r=>r.flatMap(t=>[t[0],t[1]])))].sort((x,y)=>x-y);
    for(let i=0;i+1<edges.length;i++){
      const a=edges[i],b=edges[i+1];if(b<=a)continue;
      const text=tracks.map(r=>r[startIndex(r,(a+b)/2)]?.[2]||'').filter(Boolean).join('\n');
      if(!text)continue;
      const cue=new VTTCue(a,b,text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'));
      cue.snapToLines=false;cue.line=4;cue.align='center';cue.size=96;
      native.addCue(cue)
    }
    native.mode='showing';
   }catch{nativeKey=''}
 }
 window.refreshNativeCaptions=()=>{nativeKey='';nativeSubs()};
 function changed(){
   if(!box.isConnected||!window.document)return;
   const expanded=enlarged(),label=expanded?'退出全屏':'全屏';
   // Keep the track/size toolbar outside the video, even on pause or hover.
   controls.hidden=expanded||fs()===v||nativeIOS;
   main.textContent=label;main.title=label+' · F';inline.title=label+' · F';
   inline.setAttribute('aria-label',expanded?label:'全屏显示视频和字幕');
   inline.setAttribute('aria-pressed',String(expanded));
   inline.querySelector('path').setAttribute('d',expanded?'M9 4v5H4m11-5v5h5M9 20v-5H4m11 5v-5h5':'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5');
   nativeSubs();resizeScreen();update();
   if(window.requestAnimationFrame)requestAnimationFrame(()=>{if(box.isConnected&&window.document){resizeScreen();update()}})
 }
 async function toggle(){
  if(box.classList.contains('windowFull')){box.classList.remove('windowFull');changed();return}
  try{
   if(fs()){
    const exit=document.exitFullscreen||document.webkitExitFullscreen;
    if(exit)await exit.call(document)
   }else{
    const enter=box.requestFullscreen||box.webkitRequestFullscreen;
    if(enter)await enter.call(box);else box.classList.add('windowFull')
   }
  }catch{if(!fs())box.classList.add('windowFull')}
  changed()
 }
 inline.onclick=main.onclick=toggle;
 v.addEventListener('dblclick',e=>{e.preventDefault();e.stopPropagation();toggle()},true);
 document.addEventListener('fullscreenchange',changed);
 document.addEventListener('webkitfullscreenchange',changed);
 v.addEventListener('webkitbeginfullscreen',()=>{nativeIOS=true;changed()});
 v.addEventListener('webkitendfullscreen',()=>{nativeIOS=false;changed()});
 document.addEventListener('keydown',e=>{
   if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||
      e.target.closest?.('input,select,textarea,[contenteditable]:not([contenteditable=false])'))return;
   if(!e.shiftKey&&$('timingShell').hidden&&(e.key==='ArrowLeft'||e.key==='ArrowRight')){
     e.preventDefault();e.stopImmediatePropagation();
     seekPreview(e.key==='ArrowLeft'?-3:3);return
   }
   if(e.repeat)return;
   if(e.code==='KeyF'||(e.key==='Escape'&&box.classList.contains('windowFull'))){
     e.preventDefault();e.stopImmediatePropagation();toggle()
   }
 },true);
 let timer=0;
 function notifyControls(){
   box.classList.add('showFullKey');clearTimeout(timer);
   timer=setTimeout(()=>box.classList.remove('showFullKey'),1800)
 }
 box.addEventListener('pointermove',notifyControls);
 box.addEventListener('pointerdown',notifyControls);
 v.addEventListener('pause',()=>box.classList.remove('moviePlaying'));
 v.addEventListener('play',()=>box.classList.add('moviePlaying'));
 changed()
}
