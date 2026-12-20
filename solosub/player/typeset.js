/* Offline view of the two original SRT tracks. The same points drive desktop export. */
function installTypeset(serialize){
 const standard={solo:[1,14,18],a:[2,14,16],b:[1,18,18]};
 const storage='SoloSub-layout/'+data.source;
 function normalize(values){
  return Object.fromEntries(Object.entries(standard).map(([key,base])=>[key,base.map((value,i)=>{
   const n=values?.[key]?.[i];
   return Number.isInteger(n)&&n>=(i===0?1:i===1||key!=='solo'?10:12)&&n<=(i===0?2:key==='b'?24:22)?n:value;
  })]));
 }
 const defaultGap=data.bridgeMs??500;
 const maxGap=data.bridgeMaxMs??5000;
 let prefs={version:3,dual:false,sourceGap:defaultGap,bridge:defaultGap,doubleStops:data.doubleStops===true,original:!!data.preserveLayout,limits:normalize(data.captionLengths)};
 try{
  const old=JSON.parse(localStorage.getItem(storage));
  if(old&&old.limits){
    prefs.limits=normalize(old.limits);
    if(typeof old.doubleStops==='boolean')prefs.doubleStops=old.doubleStops;
    if(old.version===3||old.version===2){
      prefs.dual=!!old.dual;prefs.original=!!old.original;
      if(old.version===3?(old.sourceGap??500)===defaultGap:old.bridge!==200)prefs.bridge=old.bridge
    }
  }
 }catch{}
 if(names.length===1){prefs.dual=false;document.body.classList.add('singleSource')}
 const gap=tag('input',''),enabledGap=tag('input','');
 gap.id='flowGap';gap.type='number';gap.min=0;gap.max=maxGap;gap.step=1;
 gap.setAttribute('aria-label','字幕延长上限，毫秒');
 enabledGap.id='flowBridge';enabledGap.type='checkbox';
 function setGap(ms){
   prefs.bridge=Number.isInteger(ms)&&ms>=0&&ms<=maxGap?ms:defaultGap;
   gap.value=String(prefs.bridge);gap.disabled=!prefs.bridge;enabledGap.checked=!!prefs.bridge;
 }
 setGap(prefs.bridge);
 let lastGap=prefs.bridge||500;
 gap.onchange=()=>{
    const ms=gap.value===''?prefs.bridge:Math.round(Math.max(0,Math.min(+gap.value,maxGap)));
    setGap(ms);if(prefs.bridge)lastGap=prefs.bridge;save();refresh()
 };
 enabledGap.onchange=()=>{setGap(enabledGap.checked?lastGap:0);save();refresh()};
 const displayKey='SoloSub-preview/'+data.source;
 const display={A:true,B:true,size:100};
 try{
   const old=JSON.parse(localStorage.getItem(displayKey));
   if(old){
     display.A=old.A!==false;display.B=old.B!==false;
     if(!display.A&&!display.B)display.A=display.B=true;
     if(Number.isInteger(old.size)&&old.size>=60&&old.size<=180)display.size=old.size;
   }
 }catch{}
 function saveDisplay(){try{localStorage.setItem(displayKey,JSON.stringify(display))}catch{}}
 function visible(side){return !hide&&(prefs.dual?display[side]:side==='A')}
 function zoom(n){
   display.size=Math.min(180,Math.max(60,n));
   $('previewSize').value=String(display.size);
   $('sizeReset').textContent=display.size+'%';
   $('previewSize').setAttribute('aria-valuetext',display.size+'%');
   $('box').style.setProperty('--captionScale',String(display.size/100));
 }
 zoom(display.size);
 $('previewSize').oninput=e=>{zoom(Number(e.target.value));saveDisplay()};
 $('sizeReset').onclick=()=>{zoom(100);saveDisplay()};
 for(const side of ['A','B']){
   $('show'+side).onchange=e=>{
     const on=e.target.checked;
     if(!prefs.dual&&side==='B'&&on&&names.length>1){
       prefs.dual=true;display.A=!hide;display.B=true;hide=false;
       saveDisplay();save();refresh();return
     }
     if(!prefs.dual){hide=!on}
     else if(hide){
       hide=false;display.A=side==='A';display.B=side==='B';
     }else{
       display[side]=on;
       if(!display.A&&!display.B){hide=true;display[side]=true}
     }
     saveDisplay();syncLabels();update()
   }
 }
 const title=tag('button','排版');title.id='captionLayout';title.type='button';
 const panel=tag('div','','flowPanel');panel.hidden=true;panel.id='captionLayoutPanel';
 title.setAttribute('aria-controls',panel.id);title.setAttribute('aria-expanded','false');
 $('captionPosition').before(title);
 document.querySelector('.opts').after(panel);
 const head=tag('div','','flowHead'),switches=tag('div','','flowSwitch');
 const one=tag('button','单轨'),both=tag('button','双轨'),reset=tag('button','恢复建议'),close=tag('button','收起');
 one.id='flowSolo';both.id='flowDual';reset.id='flowReset';close.id='flowClose';
 both.hidden=names.length===1;
 const original=tag('button','原排版');original.id='flowOriginal';
 const fields=tag('div','','flowFields'),sample=tag('div','','flowSample'),foot=tag('div','','flowFoot');
 const status=tag('span','','flowStatus'),download=tag('button','导出排版 SRT');
 const fileTrack=tag('select','');fileTrack.id='flowSaveLane';fileTrack.setAttribute('aria-label','导出哪一轨');
 for(const key of names)fileTrack.add(new Option(trackName(key),key.toUpperCase()));
 const trackLabel=tag('label','导出轨道');trackLabel.htmlFor=fileTrack.id;
 fileTrack.hidden=trackLabel.hidden=names.length===1;
 let lastPreview;
 const visibleKey=()=>prefs.dual&&!display.A&&display.B?other:k;
 const chosen=()=>fileTrack.value.toLowerCase()||visibleKey();
 function followTrack(){
   const active=visibleKey();
   if(active!==lastPreview){lastPreview=active;fileTrack.value=active.toUpperCase()}
   for(const ext of ['srt','ass']){
     const link=$(ext),key=chosen(),src=data.tracks[key][ext];
     link.hidden=!src;
     if(src)link.href=src;else link.removeAttribute('href');
     link.title='导出 '+trackName(key);link.textContent=trackName(key)+' '+ext.toUpperCase()
   }
 }
 fileTrack.onchange=followTrack;
 const format=tag('select','');format.id='flowFormat';format.setAttribute('aria-label','排版格式');
 for(const f of ['SRT','ASS','VTT'])format.add(new Option(f,f.toLowerCase()));
 download.textContent='另存字幕';download.id='flowExport';
 switches.append(one,both);head.append(switches,original,reset,close);
 const gapRow=tag('div','','gapRow'),gapLabel=tag('label','','flowStops');
 gapLabel.append(enabledGap,'连贯 · 字幕延长');
 gapLabel.title='将前一句留到下一句出现。关闭可保留原间隙。';
 gapRow.append(gapLabel,gap,tag('span','毫秒'));
 const stops=tag('input',''),stopLabel=tag('label','','flowStops');
 stops.id='flowStops';stops.type='checkbox';stops.checked=prefs.doubleStops;
 stops.onchange=()=>{prefs.doubleStops=stops.checked;save();refresh()};
 stopLabel.append(stops,'双行保留句间句号');
 stopLabel.title='关闭时同屏两句话用空格分隔。单行和字幕末尾始终省略句号。';
 stopLabel.hidden=!names.some(key=>data.tracks[key].sentenceBreaks);
 gapRow.append(stopLabel);
 foot.append(status,trackLabel,fileTrack,format,download);panel.append(head,fields,gapRow,sample,foot);
 const controls={},demos={},views={A:[],B:[]};
 title.onclick=()=>show(panel.hidden);close.onclick=()=>show(false);
 function show(open){
   panel.hidden=!open;title.setAttribute('aria-expanded',String(open));
   if(open){if($('captionTools')?.hidden===false)$('captionPosition').click();refresh()}
   resizeScreen()
 }
 for(const [key,label] of [['solo','单轨'],['a','A 轨'],['b','B 轨']]){
   const line=tag('div','','flowControl'),form=tag('select',''),range=tag('input',''),num=tag('input','');
   line.classList.toggle('flowB',key==='b');
   form.id='flowLines-'+key;
   form.add(new Option('单行','1'));form.add(new Option('双行','2'));
   form.setAttribute('aria-label',label+'行数');
   range.type='range';num.type='number';num.step=range.step='1';range.id='flowRange-'+key;num.id='flowChars-'+key;
   range.setAttribute('aria-label',label+'目标字数');num.setAttribute('aria-label',label+'每行字数');
   const rec=tag('span','','flowRec'),demo=tag('div','','flowText '+key);
   demo.id='flowSample-'+key;
   line.append(tag('b',label),form,range,num,rec);
   fields.append(line);sample.append(demo);
   controls[key]={line,form,range,num,rec};demos[key]=demo;
   form.onchange=()=>{prefs.limits[key][0]=Number(form.value);apply()};
   const saveValue=n=>{if(!Number.isInteger(n))return;let spec=prefs.limits[key];spec[0]=+form.value;spec[spec[0]]=n;apply()};
   range.oninput=()=>saveValue(+range.value);
   num.oninput=()=>{if(num.value&&num.validity.valid)saveValue(+num.value)};
   num.onchange=()=>{if(num.value)saveValue(Math.min(+num.max,Math.max(+num.min,Math.round(+num.value))));refresh()};
 }
 function save(){try{localStorage.setItem(storage,JSON.stringify(prefs))}catch{}}
 function apply(){prefs.original=false;save();refresh()}
 one.onclick=()=>{
   const keep=visibleKey();hide=false;prefs.dual=false;
   save();if(keep!==k)setPair(keep,k);else refresh()
 };
 both.onclick=()=>{hide=false;display.A=display.B=true;saveDisplay();prefs.dual=true;save();refresh()};
 original.onclick=()=>{prefs.original=!prefs.original;save();refresh()};
 reset.onclick=()=>{for(const key of activeKeys()){
  const cfg=prefs.limits[key];cfg[cfg[0]]=standard[key][cfg[0]];
 } apply()};
 function activeKeys(){return prefs.dual?['a','b']:['solo']}
 function arrange(text,pts,config){
  // Keep one canonical implementation of allowed cuts in typeset.compile_rows.
  // The shortest path costs mirror typeset._paginate.
  const lines=config[0],target=config[lines],n=pts.length,best=[[0,0,0]],output=[];
  const chars=Array.from(text.replace(/([A-Za-z0-9])\n(?=[A-Za-z0-9])/g,'$1 ').replaceAll('\n','').trim());
  for(let j=1;j<n;j++)for(let i=j-1;i>=0;i--){
    const width=(pts[j][1]-pts[i][1])/100,ms=pts[j][2]-pts[i][2];
    if(i<j-1&&width>lines*(target+5)&&best[j])break;
    if(!best[i]||((i>0||j<n-1)&&ms<600))continue;
    let cost=Math.max(0,width-target)**2*4+Math.max(0,target*.46-width)**2*.5,split=0;
    if(lines===2&&width>target)for(let x=i+1;x<j;x++){
      const a=(pts[x][1]-pts[i][1])/100,b=width-a;
      const score=2.5+pts[x][3]+(a-b)**2*.09+Math.max(0,Math.max(a,b)-target)**2*4+Math.max(0,4-Math.min(a,b))**2*2;
      if(score<cost){cost=score;split=x}
    }
    const score=best[i][0]+16+cost+pts[j][3]+Math.max(0,1000-ms)**2/18000;
    if(!best[j]||score<best[j][0])best[j]=[score,i,split];
  }
  for(let j=n-1;j;){
    const [,i,m]=best[j],piece=(a,b)=>chars.slice(pts[a][0],pts[b][0]).join('').trim();
    let value=m?piece(i,m)+'\n'+piece(m,j):piece(i,j);
    if(j<n-1)value=value.replace(/[，,、]+$/,'');
    output.push([pts[i][2]/1000,pts[j][2]/1000,value]);j=i;
  }
  return output.reverse()
 }
 function nativeLines(key){
  if(data.singleTrack)return key===data.singleTrack?1:2;
  return data.captionLengths?.solo?.[0]||2
 }
 function layout(key,spec=null){
  const {cues,sentenceBreaks}=data.tracks[key],chart=data.layoutPlans?.[key]?.points;
  const reflow=spec&&!prefs.original&&chart?.length===cues.length;
  const dots=prefs.doubleStops&&(reflow?spec[0]:nativeLines(key))===2;
  // Only positions marked by automatic layout may change. Imported subtitles,
  // typographic spaces, decimals and saved user edits are never normalized.
  const rows=cues.flatMap((row,i)=>{
    let body=row[2];
    const positions=sentenceBreaks?.[i];
    if(positions?.length){
      const glyphs=Array.from(body);
      for(const j of positions)if(glyphs[j]==='。'||glyphs[j]==='\u3000')glyphs[j]=dots?'。':'\u3000';
      body=glyphs.join('')
    }
    if(!reflow)return [[row[0],row[1],body]];
    const parts=arrange(body,chart[i],spec);
    if(dots&&positions?.length)for(const r of parts)r[2]=r[2].replace(/。(?=\n|$)/g,'');
    return parts
  });
  return bridge(rows)
 }
 function bridge(rows){
  if(!prefs.bridge)return rows;
  return rows.map((row,i)=>{
    const next=rows[i+1]?.[0];
    const ms=Math.round(next*1000)-Math.round(row[1]*1000);
    return ms>0&&ms<=prefs.bridge?[row[0],next,row[2]]:row
  })
 }
 const current=side=>views[side];
 function sampleAt(t){
  if(panel.hidden)return;
  for(const key of activeKeys()){
   const table=current(key==='b'?'B':'A'),node=demos[key];
   let i=startIndex(table,t),nearest=i<0;
   if(nearest)i=table.reduce((p,r,j)=>Math.min(Math.abs(t-r[0]),Math.abs(t-r[1]))<
       Math.min(Math.abs(t-table[p][0]),Math.abs(t-table[p][1]))?j:p,0);
   const label=(prefs.dual?(key==='b'?'B':'A'):'')+(nearest?'  邻近句':'');
   const word=table[i]?.[2]||'';
   if(node.dataset.cue===word&&node.dataset.prefix===label)continue;
   node.dataset.cue=word;node.dataset.prefix=label;
   node.replaceChildren(tag('small',label),tag('span',word))
  }
 }
 function syncLabels(){
   const pair=prefs.dual&&display.A&&display.B;
   $('showA').checked=visible('A');$('showB').checked=visible('B');
   $('showB').parentElement.hidden=names.length===1;
   $('hide').textContent=(hide?'显示':'隐藏')+(pair?'双轨':'字幕');
   $('trackB').closest('label').hidden=!prefs.dual;$('swap').hidden=!prefs.dual;
   $('tracks').classList.toggle('oneTrack',!prefs.dual);
   $('screen').classList.toggle('oneTrack',!pair);
   followTrack();window.refreshNativeCaptions?.();
   $('about').textContent=(hide?'已隐藏字幕':pair?'双轨对照':visible('A')?'仅显示 A 轨':'仅显示 B 轨')+' · '+(prefs.original?'原始排版':'可调字数')+' · 导出默认跟随可见轨，可在「排版」中改选。'
 }
 function refresh(){
  for(const [key,c] of Object.entries(controls)){
    const spec=prefs.limits[key],id=key==='b'?other:k,enabled=activeKeys().includes(key);
    const lines=prefs.original&&data.tracks[id]?.sentenceBreaks?nativeLines(id):spec[0];
    c.line.hidden=demos[key].hidden=!enabled;
    c.form.value=String(lines);
    for(const input of [c.range,c.num]){
      input.min=lines===1||key!=='solo'?'10':'12';input.max=key==='b'?'24':'22';input.value=String(spec[lines])
    }
    c.rec.textContent='建议 '+standard[key][lines]+' 字'
  }
  one.setAttribute('aria-pressed',String(!prefs.dual));both.setAttribute('aria-pressed',String(prefs.dual));
  original.setAttribute('aria-pressed',String(prefs.original));
  views.A=layout(k,prefs.limits[prefs.dual?'a':'solo']);
  views.B=prefs.dual?layout(other,prefs.limits.b):[];
  const exact=(data.layoutPlans?.[k]?.aligned&&(!prefs.dual||data.layoutPlans?.[other]?.aligned));
  status.textContent=prefs.original?'正在显示原排版':exact?'按字时间分屏 · 仅影响当前副本':'缺少字时间的轨道按原句内估时';
  if(prefs.bridge)status.textContent+=' · 衔接 ≤ '+prefs.bridge+' 毫秒';
  syncLabels();lastText.A=lastText.B=null;update();sampleAt(v.currentTime)
 }
 function exportRows(key,editing=false){
  // Hand-authored imports keep their original line breaks in the timeline.
  const raw=editing&&!data.tracks[key].sentenceBreaks;
  const rows=raw?layout(key):key===k?current('A'):prefs.dual&&key===other?current('B'):layout(key);
  return rows.map(([a,b,t])=>[Math.round(a*1000),Math.round(b*1000),t])
 }
 function exportView(key,format){
  const rows=exportRows(key);
  if(!rows.length)return;
  const file=serialize(rows,format),link=tag('a',''),url=URL.createObjectURL(new Blob([file.body],{type:'application/octet-stream'}));
  link.href=url;link.download=trackName(key).replace(/[\\/:*?"<>|]/g,'_')+' · '+(prefs.original?'原排版':'排版副本')+'.'+file.suffix;
  link.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
 }
 download.onclick=()=>exportView(chosen(),format.value);
 $('srt').addEventListener('click',e=>{
  if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
  e.preventDefault();exportView(chosen(),'srt')
 });
 $('captionPosition').addEventListener('click',()=>show(false));
 $('editTiming').addEventListener('click',()=>show(false));
 panel.addEventListener('keydown',e=>{if(e.key==='Escape'){show(false);title.focus()}});
 return {current,refresh,sampleAt,syncLabels,exportView,visible,chosen,exportRows,bridge};
}
