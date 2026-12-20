/* A local working copy in integral milliseconds. No request ever leaves this page. */
;(()=>{
 const shell=$('timingShell'),box=$('box'),screen=$('screen'),ruler=$('tmRuler');
 const enter=tag('button','调轴与导出');enter.id='editTiming';
 $('ass').before(enter);revision.append($('srt'),$('ass'));
 const sub=tag('div','');sub.id='tmSub';sub.hidden=true;screen.append(sub);
 const place=captionPlacement(sub,serialize);
 window.soloFlow=installTypeset(serialize);
 window.soloFlow.refresh();
 const pad=(n,l=2)=>String(n).padStart(l,'0');
 function stamp(n,sep='.'){
  n=Math.round(n);
  return pad(Math.floor(n/3600000))+':'+pad(Math.floor(n/60000)%60)+':'+pad(Math.floor(n/1000)%60)+sep+pad(n%1000,3)
 }
 function parse(t){
  const m=t.trim().match(/^(?:(\d{1,4}):)?(\d{1,2}):([0-5]?\d)(?:[.,](\d{1,3}))?$/);
  return m&&+m[2]<60?((+(m[1]||0)*60+ +m[2])*60+ +m[3])*1000+ +(m[4]||'0').padEnd(3,'0'):NaN
 }
 function cs(n){return Math.floor(n/360000)+':'+pad(Math.floor(n/6000)%60)+':'+pad(Math.floor(n/100)%60)+'.'+pad(n%100)}
 const esc=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
 const delim='\r\n';
 function serialize(rows,format){
  let suffix=format,body;
  if(format==='ttml'){
   suffix='xml';
   body=['<?xml version="1.0" encoding="UTF-8"?>','<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="zh-CN"><body><div>',
   ...rows.map(([a,b,t],i)=>'<p xml:id="c'+(i+1)+'" begin="'+stamp(a)+'" end="'+stamp(b)+'">'+esc(t).replace(/\n/g,'<br/>')+'</p>'),'</div></body></tt>'].join(delim)
  }else if(format==='ass'){
   let previous=0;
   body=place.header().replace(/\r?\n/g,delim)+rows.map(([a,b,t])=>{
    const lo=Math.max(previous,Math.round(a/10)),hi=Math.max(lo+1,Math.round(b/10));previous=hi;
    const clean=t.replace(/\{/g,'｛').replace(/\}/g,'｝').replace(/\\(?=[Nnh])/g,'＼').replace(/\n/g,'\\N');
    return 'Dialogue: 0,'+cs(lo)+','+cs(hi)+',Commentary,,0,0,0,,'+place.assTag(t)+clean
   }).join(delim)
  }else if(format==='txt'){
   body=rows.map(r=>r[2].replace(/\n/g,' ')).join(delim)
  }else{
   const vtt=format==='vtt',sep=vtt?'.':',';
   body=(vtt?'WEBVTT'+delim+delim:'')+rows.map(([a,b,t],i)=>
    (i+1)+delim+stamp(a,sep)+' --> '+stamp(b,sep)+delim+(vtt?esc(t):t).replace(/\n/g,delim)).join(delim+delim)
  }
  return {suffix,body:(['srt','txt','ass'].includes(format)?'\ufeff':'')+body+delim}
 }
 function valid(list){
  if(!Array.isArray(list)||!list.length)return false;
  let end=0;
  for(const row of list){
   if(!Array.isArray(row)||row.length!==3)return false;
   const [a,b,s]=row;
   if(!Number.isSafeInteger(a)||!Number.isSafeInteger(b)||a<end||b<=a||typeof s!=='string'||!s.trim()||/\r|\n\s*\n/.test(s))return false;
   end=b
  }
  return true
 }
 const copy=list=>list.map(x=>x.slice()),storage=()=> 'SoloSub-edit/'+data.source+'/'+track+(data.textRevision?'/'+data.textRevision:'');
 const original=()=>window.soloFlow.exportRows(track,true);
 window.soloEditedCues=()=>[rows.map(([a,b,t])=>[a/1000,b/1000,t])];
 let track,rows=[],i=0,history=[],redo=[],editing=null,drag=null,oldParent,oldNext;
 let from=0,span=14000,offset=0,beforeOpen=false,autoFollow=true;
 const trackSelect=$('tmTrack'),area=$('tmText');
 names.forEach(name=>trackSelect.add(new Option(trackName(name),name)));
 const ms=()=>Math.max(0,Math.round(v.currentTime*1000))||0;
 const duration=()=>Number.isFinite(v.duration)&&v.duration>0?Math.round(1000*v.duration):Infinity;
 const now=()=>startIndex(rows,ms());
 const clamp=(x,a,b)=>Math.max(a,Math.min(x,b));
 const say=(s='')=>{$('tmNotice').textContent=s};
 function save(){
   $('tmUndo').disabled=!history.length;$('tmRedo').disabled=!redo.length;
   try{
     localStorage.setItem(storage(),JSON.stringify(rows));$('tmSaved').textContent='草稿已保存 · 原稿保留'
   }catch{$('tmSaved').textContent='仅本页有效，请及时导出'}
 }
 const keep=()=>({rows:copy(rows),i});
 function remember(old){
   history.push(old);if(history.length>60)history.shift();redo=[];save()
 }
 function repaint(){
   if(shell.hidden||!rows.length)return;
   const t=ms(),active=startIndex(rows,t);
   sub.textContent=active<0?'':rows[active][2];
   $('tmClock').textContent=stamp(t);
   $('tmPlay').textContent=v.paused?'播放':'暂停';
   if(!drag&&autoFollow&&(t>from+span*.94||t<from)){
    center(t);chart()
   }
   if(!drag&&active>=0&&active!==i&&!v.paused&&autoFollow&&document.activeElement!==area){
    i=active;fill();chart()
   }
   $('tmHead').style.left=(100*(t-from)/span)+'%';
 }
 function center(t){
   from=clamp(Math.round(t-span*.38),0,Math.max(0,duration()-span));
   autoFollow=true
 }
 function fill(){
   const [a,b,s]=rows[i];
   $('tmCount').textContent='字幕 '+(i+1)+' / '+rows.length;
   $('tmIn').value=stamp(a);$('tmOut').value=stamp(b);area.value=s;
   $('tmPrev').disabled=i===0;$('tmNext').disabled=$('tmMerge').disabled=i+1===rows.length;
   $('tmUndo').disabled=!history.length;$('tmRedo').disabled=!redo.length;
   offset=Math.min(s.length,Math.max(1,Math.round(s.length/2)))
 }
 function chart(){
   const ticks=$('tmScale'),clips=$('tmClips'),wave=$('tmWave');
   const pct=n=>100*(n-from)/span+'%';
   ticks.replaceChildren();clips.replaceChildren();
   const step=span<7000?500:span<=18000?2000:span<=36000?5000:10000;
   for(let t=Math.ceil(from/step)*step;t<from+span;t+=step){
    const node=tag('span',fmt(t/1000)+(t%1000?'.5':''));node.style.left=pct(t);ticks.append(node)
   }
   const env=data.envelope,raw=env?.bars||'',hz=env?.rate||25,width=Math.max(300,ruler.clientWidth||0);
   const commands=[];
   if(raw){
    const unit=1000/hz;
    for(let j=Math.max(0,Math.floor(from/unit));j<=Math.min(raw.length-1,Math.ceil((from+span)/unit));j++){
      const x=Math.round((j*unit-from)/span*width),level=Number.parseInt(raw[j],16)*1.24+0.6;
      commands.push('M'+x+' '+(21-level).toFixed(1)+'v'+(2*level).toFixed(1))
    }
   }
   wave.setAttribute('viewBox','0 0 '+width+' 42');wave.firstElementChild.setAttribute('d',commands.join(' '));
   for(let j=0;j<rows.length;j++){
    const [a,b,s]=rows[j];if(a>from+span)break;if(b<from)continue;
    const node=tag('div','','tmClip'+(j===i?' chosen':''));
    node.dataset.index=j;node.style.left=pct(a);node.style.width=(b-a)*100/span+'%';
    const l=tag('i',''),r=tag('i','');l.dataset.edge='in';r.dataset.edge='out';
    node.append(l,tag('span',s.replace(/\n/g,' ')),r);clips.append(node)
   }
 }
 function refresh(){fill();chart();repaint()}
 function locate(index,seek=true){
   if(index<0||index>=rows.length)return;
   v.pause();endAt=null;i=index;say();
   if(seek)v.currentTime=rows[i][0]/1000;
   center(seek?rows[i][0]:ms());refresh()
 }
 function load(name){
   track=name;trackSelect.value=name;rows=original();history=[];redo=[];editing=null;
   let restored=false;say();
   try{const saved=JSON.parse(localStorage.getItem(storage())||'null');if(valid(saved)){rows=saved;restored=true}}catch{}
   $('tmSaved').textContent=restored?'已载入本地草稿':'原稿保留 · 编辑另存';
   const t=ms();const first=rows.findIndex(z=>z[1]>t);locate(first<0?rows.length-1:first,false)
 }
 function change(next,index=i,seek=false){
   if(!valid(next)){say('请检查时间重叠、空字幕或倒置的入点和出点。');fill();return false}
   if(next.at(-1)[1]>Math.max(duration()+25,rows.at(-1)[1])){
     say('字幕超出视频结尾，请缩小偏移量。');fill();return false
   }
   say();if(JSON.stringify(rows)===JSON.stringify(next))return true;
   const snapshot=keep();rows=next;i=clamp(index,0,rows.length-1);remember(snapshot);
   if(seek)locate(i);else refresh();return true
 }
 function single(a,b,seek=false){
   const next=copy(rows);next[i][0]=a;next[i][1]=b;return change(next,i,seek)
 }
 function undo(back){
   const src=back?history:redo,dst=back?redo:history;
   if(!src.length)return;
   dst.push(keep());const prev=src.pop();i=prev.i;rows=prev.rows;save();locate(i)
 }
 function frame(d){
   const fps=+ $('tmFps').value;
   const rational=({'23.976':24000,'29.97':30000,'59.94':60000})[fps];
   const unit=rational?1001000/rational:1000/fps;
   const [a,b]=rows[i];let delta=Math.round(unit*d);
   // Consecutive clicks use one rational origin rather than accumulating millisecond drift.
   if(frame.last?.rows===rows&&frame.last.i===i&&frame.last.unit===unit){
    delta=Math.round((frame.last.n+d)*unit)-Math.round(frame.last.n*unit)
   }else frame.last={i,unit,n:0};
   if(single(a+delta,b+delta,true)){frame.last.n+=d;frame.last.rows=rows}
 }
 function finishText(){
   if(!editing)return true;
   const value=area.value.trim().replace(/\r/g,'').replace(/\n[ \t]*\n+/g,'\n');
   const n=editing.i;editing=null;
   if(!value){say('字幕不能为空，已保留原句。');area.value=rows[n][2];return false}
   if(value!==rows[n][2]){
    const old=keep();rows=copy(rows);rows[n][2]=value;
    remember(old);say();chart();repaint()
   }
   return true
 }
 area.addEventListener('focus',()=>{v.pause();editing={i}});
 area.addEventListener('input',()=>{if(!editing)editing={i};offset=area.selectionStart;sub.textContent=area.value});
 for(const event of ['keyup','select','click'])area.addEventListener(event,()=>offset=area.selectionStart);
 area.addEventListener('blur',finishText);
 function dragTime(event){
   const r=ruler.getBoundingClientRect();return Math.round(from+span*(event.clientX-r.left)/Math.max(1,r.width))
 }
 ruler.onpointerdown=e=>{
   if(e.button!==0||drag)return;
   v.pause();endAt=null;say();const node=e.target.closest('.tmClip');
   const t=dragTime(e);
   if(!node){
     v.currentTime=clamp(t,0,duration())/1000;
     const h=startIndex(rows,t);
     if(h>=0){i=h;fill();chart()}
     repaint();return
   }
   i=+node.dataset.index;
   drag={point:t,edge:e.target.dataset.edge||'move',old:keep(),id:e.pointerId};
   ruler.setPointerCapture?.(e.pointerId);fill();chart();autoFollow=false
 };
 ruler.onpointermove=e=>{
   if(!drag||e.pointerId!==drag.id)return;
   const delta=dragTime(e)-drag.point,[a,b]=drag.old.rows[i],lo=i?rows[i-1][1]:0;
   const hi=i+1<rows.length?rows[i+1][0]:Math.max(duration(),b),min=Math.min(60,b-a);
   if(drag.edge==='in')rows[i][0]=clamp(a+delta,lo,b-min);
   else if(drag.edge==='out')rows[i][1]=clamp(b+delta,a+min,hi);
   else{
    const move=clamp(delta,lo-a,hi-b);
    rows[i][0]=a+move;rows[i][1]=b+move
   }
   v.currentTime=rows[i][drag.edge==='out'?1:0]/1000;
   refresh()
 };
 function stopDrag(revert){
   if(!drag)return;
   const {old,id}=drag;drag=null;
   if(ruler.hasPointerCapture?.(id))ruler.releasePointerCapture(id);
   if(revert||!valid(rows)){rows=old.rows}
   else if(rows[i][0]!==old.rows[i][0]||rows[i][1]!==old.rows[i][1])remember(old);
   else v.currentTime=rows[i][0]/1000;
   refresh()
 }
 ruler.onpointerup=()=>stopDrag(false);ruler.onpointercancel=()=>stopDrag(true);
 ruler.onlostpointercapture=()=>stopDrag(true);
 ruler.addEventListener('wheel',e=>{
   e.preventDefault();
   if(e.ctrlKey){zoom(e.deltaY>0?1.5:1/1.5);return}
   autoFollow=false;from=clamp(from+Math.round((e.deltaX||e.deltaY)*span/1100),0,Math.max(0,duration()-span));chart();repaint()
 },{passive:false});
 function zoom(factor){span=clamp(Math.round(span*factor),3000,60000);center(ms());chart();repaint()}
 $('tmMore').onclick=()=>zoom(1/1.5);$('tmLess').onclick=()=>zoom(1.5);
 $('tmCenter').onclick=()=>{center(ms());chart();repaint()};
 $('tmPrev').onclick=()=>locate(i-1);$('tmNext').onclick=()=>locate(i+1);
 $('tmPlay').onclick=()=>{endAt=null;autoFollow=true;if(v.paused)v.play().catch(()=>say('未能播放，请检查原片路径。'));else v.pause()};
 $('tmReplay').onclick=()=>{
    v.pause();autoFollow=false;const t=Math.max(0,rows[i][0]-550);
    v.currentTime=t/1000;endAt=rows[i][1]/1000+.5;center(t);autoFollow=false;
    chart();repaint();v.play().catch(()=>say('未能播放，请检查原片路径。'))
 };
 $('tmUndo').onclick=()=>undo(true);$('tmRedo').onclick=()=>undo(false);
 $('tmEarlier').onclick=()=>frame(-1);$('tmLater').onclick=()=>frame(1);
 $('tmInNow').onclick=()=>single(ms(),rows[i][1]);$('tmOutNow').onclick=()=>single(rows[i][0],ms());
 for(const id of ['tmIn','tmOut']){
   $(id).onchange=()=>single(parse($('tmIn').value),parse($('tmOut').value));
   $(id).onkeydown=e=>{if(e.key==='Enter')e.target.blur()}
 }
 $('tmApply').onclick=()=>{
   const dx=+$('tmDelta').value;
   if(!Number.isSafeInteger(dx)||!dx){say('请输入非零的整数毫秒数。');return}
   if(rows[0][0]+dx<0){say('首句会早于 00:00，最多可提前 '+rows[0][0]+' 毫秒。');return}
   if(change(rows.map(([a,b,s])=>[a+dx,b+dx,s]),i,true))$('tmDelta').value='0'
 };
 $('tmReset').onclick=()=>{if(change(original(),i,true))say('已恢复原稿，可撤销。')};
 $('tmSplit').onclick=()=>{
   const [a,b,s]=rows[i],t=ms(),l=s.slice(0,offset).trim(),r=s.slice(offset).trim();
   if(t<=a||t>=b||!l||!r||/[\uD800-\uDBFF]$/.test(l)){say('把播放头放在句内，再在文字中点击分割位置。');return}
   const next=copy(rows);next.splice(i,1,[a,t,l],[t,b,r]);change(next,i+1)
 };
 $('tmMerge').onclick=()=>{
  if(i+1>=rows.length)return;
  const [a,,s]=rows[i],[,b,t]=rows[i+1],next=copy(rows);
  next.splice(i,2,[a,b,s.replace(/\n/g,' ')+'\n'+t.replace(/\n/g,' ')]);change(next)
 };
 $('tmSave').onclick=()=>{
   if(!finishText()||!valid(rows))return;
   const {body,suffix}=serialize(rows,$('tmFormat').value);
   const link=document.createElement('a'),url=URL.createObjectURL(new Blob([body],{type:'application/octet-stream'}));
   link.download=(trackName(track)+'-校时').replace(/[\\/:*?"<>|]/g,'_')+'.'+suffix;
   link.href=url;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
   say('已请求下载 '+link.download+'，原稿保留。')
 };
 trackSelect.onchange=()=>{finishText();load(trackSelect.value)};
 function moveBox(parent,before){
   if(typeof parent.moveBefore==='function'){
     parent.moveBefore(box,before);return
   }
   const resume=v.currentTime,prior=v.onloadedmetadata;
   v.onloadedmetadata=()=>{v.onloadedmetadata=prior;v.currentTime=resume;resizeScreen();repaint()};
   parent.insertBefore(box,before);
   if(v.readyState){v.onloadedmetadata=prior;v.currentTime=resume}
 }
 function open(){
   place.close();
   if(!shell.hidden)return;
   beforeOpen=!v.paused;v.pause();pinPlayback=true;endAt=null;
   oldParent=box.parentNode;oldNext=box.nextSibling;
   shell.hidden=false;document.body.classList.add('timing');
   moveBox($('tmPlayer'),null);sub.hidden=false;load(window.soloFlow.chosen());resizeScreen();$('tmBack').focus()
 }
 function close(){
   place.close();
   if(shell.hidden)return;
   finishText();stopDrag(true);v.pause();endAt=null;
   moveBox(oldParent,oldNext);sub.hidden=true;
   shell.hidden=true;document.body.classList.remove('timing');pinPlayback=false;resizeScreen();update();
   enter.focus();if(beforeOpen)v.play().catch(()=>{})
 }
 enter.onclick=open;$('tmBack').onclick=close;
 window.addEventListener('pagehide',()=>{if(!shell.hidden)finishText()});
 if(v.requestVideoFrameCallback){
   function showFrame(){if(!shell.hidden)repaint();v.requestVideoFrameCallback(showFrame)}
   v.requestVideoFrameCallback(showFrame)
 }
 for(const e of ['timeupdate','seeked','pause','play','loadedmetadata'])v.addEventListener(e,repaint);
 if(window.ResizeObserver)new ResizeObserver(()=>{if(!shell.hidden)chart()}).observe(ruler);
 document.addEventListener('keydown',e=>{
   if(shell.hidden||e.isComposing)return;
   e.stopImmediatePropagation();
   if(e.key==='Escape'){e.preventDefault();close();return}
   if(['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName))return;
   if(e.ctrlKey||e.metaKey){
      if(['z','y'].includes(e.key.toLowerCase())){e.preventDefault();undo(e.key.toLowerCase()==='z'&&!e.shiftKey)}
   }else if(e.code==='Space'){e.preventDefault();$('tmPlay').click()}
   else if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
       e.preventDefault();frame(e.key==='ArrowLeft'?-1:1)
   }
 },true);
 if(location.hash==='#timing'){
   if(v.readyState)open();else v.addEventListener('loadedmetadata',open,{once:true})
 }
})();
