/* One position for the two preview tracks, timing editor and ASS downloads.
   Positions are percentages of travel inside the actual picture (not the window). */
function captionPlacement(sub, serialize){
 const screen=$('screen'),overlay=$('overlay'),tools=tag('div','','captionTools');
 const open=tag('button','位置'),edit=tag('button','字幕位置');
 tools.id='captionTools';tools.hidden=true;open.id='captionPosition';open.title='调整字幕位置';
 $('hide').before(open);$('tmBack').after(edit);
 const storage='SoloSub-position/'+data.source+'/'+(data.positionRevision||0);
 const valid=p=>Array.isArray(p)&&p.length===2&&p.every(n=>Number.isInteger(n)&&n>=0&&n<=100);
 let pos=valid(data.captionPosition)?data.captionPosition:[50,4];
 try{const prev=JSON.parse(localStorage.getItem(storage));if(valid(prev))pos=prev}catch{}
 const sliders=['横向','纵向'].map((name,i)=>{
    const line=tag('label',name),input=tag('input',''),val=tag('output','');
    input.type='range';input.min='0';input.max='100';input.step='1';input.id='caption'+(i?'Y':'X');
    input.oninput=()=>{pos[i]=+input.value;apply(true)};
    line.append(input,val);tools.append(line);return [input,val]
 });
 function apply(save){
   const [x,y]=pos;
   for(const el of [overlay,sub]){
     el.style.left=(2+0.96*x)+'%';el.style.right='auto';el.style.top=(1+0.98*y)+'%';
     el.style.transform='translate(-'+x+'%,-'+y+'%)';
   }
   sliders.forEach(([input,label],i)=>{input.value=pos[i];label.textContent=pos[i]+'%'});
   if(save)try{localStorage.setItem(storage,JSON.stringify(pos))}catch{}
 }
 const presets=tag('div','','positionPresets');
 for(const [name,y] of [['上方',4],['居中',50],['下方',96]]){
   const b=tag('button',name);b.onclick=()=>{pos=[50,y];apply(true)};presets.append(b)
 }
 const close=tag('button','收起');close.onclick=()=>show(false);presets.append(close);tools.prepend(presets);
 function show(on){
   tools.hidden=!on;screen.classList.toggle('placing',on);
   for(const b of [open,edit])b.setAttribute('aria-expanded',String(on));
   if(!on)return;
   if($('timingShell').hidden)document.querySelector('.opts').after(tools);
   else document.querySelector('.tmBar').after(tools);
   resizeScreen()
 }
 open.onclick=edit.onclick=()=>show(tools.hidden);
 apply(false);
 function assTag(t){
   const [x,y]=pos;if(x===50&&y===4)return '';
   const lines=t.split('\n'),width=Math.min(1264,Math.max(...lines.map(line=>
     Array.from(line).reduce((n,c)=>n+(c.codePointAt(0)<128?26:44),0)))),
     height=Math.min(704,lines.length*54);
   return '{\\an8\\pos('+Math.round(8+width/2+(1264-width)*x/100)+','+Math.round(8+(704-height)*y/100)+')}'
 }
 $('ass').addEventListener('click',e=>{
   if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
   e.preventDefault();
   if(window.soloFlow){window.soloFlow.exportView(window.soloFlow.chosen(),'ass');return}
   const rows=data.tracks[k].cues.map(([a,b,t])=>[Math.round(a*1000),Math.round(b*1000),t]);
   const {body}=serialize(rows,'ass'),url=URL.createObjectURL(new Blob([body],{type:'application/octet-stream'}));
   const link=tag('a','');link.href=url;link.download=pairName(k).replace(/[\\/:*?"<>|]/g,'_')+'.ass';link.click();
   setTimeout(()=>URL.revokeObjectURL(url),2000)
 });
 return {assTag,close:()=>show(false),header:()=>pos[0]===50&&pos[1]===4?data.assHeader:
      data.assHeader.replace('[Script Info]\n','[Script Info]\n; SoloSub-position: '+pos.join(',')+'\n')}
}
