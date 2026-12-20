const noteKey='SoloSub-notes/'+data.source+'/1',legacyKey='SoloSub-review/'+data.source+'/1';
const remarks=new Map(); let legacy=[],safeStorage=true;
function previousNotes(key){
  try{const a=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(a)?a:[]}
  catch{safeStorage=false;return []}
}
for(const r of previousNotes(noteKey)){
 if(r?.source===data.source&&typeof r.note==='string'&&Number.isInteger(r.cue)&&names.includes(r.arm))
     remarks.set(r.arm+'/'+r.cue,r);
}
legacy=previousNotes(legacyKey).filter(r=>r?.source===data.source&&Number.isInteger(r.cue));
// Read old notes without overwriting the original store. An explicitly emptied new list stays empty.
if(data.previousNotes?.source && data.previousNotes.cues){
 const newest=data.previousNotes;
 let old=newest;
 try{
  while(old.earlier && localStorage.getItem('SoloSub-notes/'+old.source+'/1')===null)old=old.earlier;
  if(localStorage.getItem(noteKey)===null){
   for(const r of previousNotes('SoloSub-notes/'+old.source+'/1')){
    const cue=old.cues[r?.cue], flag=data.flags[cue-1];
    if(r?.source!==old.source||!Number.isInteger(cue)||!flag||flag.i!==cue||
       r.start!==flag.start||r.end!==flag.end||!names.includes(r.arm)||typeof r.note!=='string')continue;
    const revised={...r,source:data.source,cue};
    if(r.reviewSpan?.cues)revised.reviewSpan={...r.reviewSpan,cues:r.reviewSpan.cues.map(i=>old.cues[i]).filter(Number.isInteger)};
    remarks.set(r.arm+'/'+cue,revised);
   }
  }
  legacy.push(...previousNotes('SoloSub-review/'+old.source+'/1').filter(r=>r?.source===old.source&&Number.isInteger(r.cue)));
 }catch{safeStorage=false}
}
const noteId=(q,key=k)=>key+'/'+q.i;
const noteFor=(q,key=k)=>remarks.get(noteId(q,key))?.note||'';
const exportNotes=document.createElement('button');
exportNotes.id='downloadNotes';$('srt').after(exportNotes);
function noteCount(){
 exportNotes.textContent='导出备注'+(remarks.size?' '+remarks.size:'');
 exportNotes.disabled=!remarks.size&&!legacy.length;
 if($('mode-notes'))$('mode-notes').textContent='已备注 '+[...remarks.values()].filter(t=>t.arm===k).length
}
function noteBundle(){
 const records=[...remarks.values()].sort((a,b)=>a.start-b.start||a.arm.localeCompare(b.arm));
 return {version:1,source:data.source,title:document.title,review_only:true,
   instruction:'备注对应记录时的 A、B 两轨，供最终校对参考。旧备注可能只有 A 轨。请结合原声判断，不直接把备注当成台词。',
   notes:records.map(r=>{
     const q=data.flags.find(t=>t.i===r.cue),x=q?.review?.[r.arm];
     return {time:fmt(r.start),start:r.start,end:r.end,cue:r.cue,version:r.model,transcript:x?.extraTime?q.clips[r.arm]:r.heard,screen_reference:r.printed,note:r.note,arm:r.arm,
          ...(r.compare?{track_B:r.compare}:{}),...(r.reviewSpan?{review_span:r.reviewSpan}:{}),
          ...(x?.extraTime?{separate_candidate:{start:x.extraTime[0],end:x.extraTime[1],heard:x.extra}}:{})}
   }),
   ...(legacy.length?{previous_labels:legacy}:{})}
}
exportNotes.onclick=()=>{
 const file=URL.createObjectURL(new Blob([JSON.stringify(noteBundle(),null,2)],{type:'application/json;charset=utf-8'}));
 const a=document.createElement('a');a.href=file;a.download='SoloSub-复听备注.json';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(file),2000)
};
function feedbackPanel(q){
 const arm=k,uid=noteId(q,arm),box=tag('div','','feedback'),row=tag('div','','noterow');
 const input=document.createElement('textarea'),status=tag('span','','saveStatus'),label=tag('label','备注');
 label.htmlFor='quickNote';input.id='quickNote';input.rows=1;input.setAttribute('aria-label','快速备注');
 input.placeholder='写下你听到的或有疑问的地方…';input.spellcheck=false;input.value=noteFor(q,arm);
 const keystip=tag('span','Enter 下一处 · Shift + Enter 换行','keytip');
 status.setAttribute('aria-live','polite');row.append(label,status,keystip);box.append(row,input);
 function show(){
   status.textContent=safeStorage?(remarks.has(uid)?'已保存':'自动保存'):'仅此页有效 · 刷新前请导出';
   status.classList.toggle('err',!safeStorage);noteCount();
 }
 function save(){
  const value=input.value;
  if(value.trim()){
    const span=reviewWindow(q);
    remarks.set(uid,{source:data.source,arm,model:data.tracks[arm].name,cue:q.i,start:q.start,end:q.end,heard:q.clips[arm],compare:{arm:other,version:pairName(other),transcript:q.clips[other]},printed:q.word,note:value,submitted:new Date().toISOString(),
       reviewSpan:span.ids?.length>1?{start:span.start,end:span.end,cues:[...span.ids]}:remarks.get(uid)?.reviewSpan});
  }
  else remarks.delete(uid);
  try{localStorage.setItem(noteKey,JSON.stringify([...remarks.values()]));safeStorage=true}catch{safeStorage=false}
  const line=$('list').querySelector('[data-case="'+q.i+'"]');
  if(line){
    line.classList.toggle('annotated',!!value.trim());
    let badge=line.querySelector('.noteLine');
    if(!badge){badge=tag('span','','noteLine');line.append(badge)}
    badge.textContent=value.trim()?'备注　'+value:'';
  }
  show();
 }
 let composing=false;
 input.oncompositionstart=()=>{composing=true};
 input.oncompositionend=()=>{composing=false;save()};
 input.oninput=()=>{if(!composing)save()};
 input.onblur=()=>{if(input.value!==noteFor(q,arm))save()};
 input.onkeydown=e=>{
   if(e.isComposing||composing||e.keyCode===229)return;
   if(e.key==='Escape'){input.blur();return}
   if(e.key==='Enter'&&!e.shiftKey){
    e.preventDefault();save();
    if(!$('nextCase').disabled){$('nextCase').click();$('quickNote')?.focus({preventScroll:true})}
    else status.textContent=safeStorage?'已到最后一处':'已到最后一处 · 请导出';
   }
 };
 show();detail.append(box)
}
