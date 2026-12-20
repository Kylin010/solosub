const aside=document.querySelector('aside'),oc=$('list'),sf=$('search');
const tag=(type,body,cl='')=>{let e=document.createElement(type);e.className=cl;e.textContent=body;return e};
const bar=tag('nav',''),detail=tag('div',''),summary=tag('div','','summary'),help=tag('span','','hint');
bar.id='modes';detail.id='detail';detail.hidden=true;summary.id='summary';
const revision=tag('details','','metrics'),topHome=document.querySelector('header');
topHome.insertBefore(document.querySelector('h1'),topHome.querySelector('nav'));
revision.append(tag('summary','字幕信息'),summary,$('about'));
$('original').before(revision);
sf.before(bar,help);aside.prepend(detail);
// User-facing triage is based on a named issue in the published text.
// The much larger set of diagnostic comparisons stays available in the log.
const watch=[];
const compactText=s=>String(s||'').replace(/\s/g,'').toLowerCase();
for(const d of (data.suggestions||[])){
 if(watch.length>=3)break;
 if(!d.raw||!Number.isFinite(d.start)||!Number.isFinite(d.end)||d.end<=d.start)continue;
 const relevant=data.flags.filter(row=>row.end>d.start-.2&&row.start<d.end+.2&&compactText(row.clips.a).includes(compactText(d.raw)));
 const q=relevant.sort((x,y)=>Math.abs(x.start-d.start)-Math.abs(y.start-d.start))[0];
 if(q&&!watch.some(w=>w.i===q.i&&w.doubt.raw===d.raw))watch.push({...q,doubt:d});
}
watch.sort((x,y)=>x.doubt.start-y.doubt.start);
const hasTriage=!!(data.hasChecks||watch.length||data.finalReview);
const checkLog=data.flags.filter(q=>q.review.a?.state==='check');
const diagnostics=tag('button','机器检查记录 · '+checkLog.length,'auditLog');
diagnostics.id='openAudit';diagnostics.hidden=!checkLog.length;
diagnostics.onclick=()=>{revision.open=false;if(k!=='a')setPair('a',k,false);changeMode('audit')};
revision.append(diagnostics);
let mode=data.referenceTrack||names.length===1?'all':hasTriage?'check':'diff',active=null,endAt=null,items=[],pinPlayback=false;
// Spoken-content keys are display-only. Neither the scored readings nor notes are changed.
const contentKeys=new Map();
function keyOf(text){
 if(!contentKeys.has(text))contentKeys.set(text,reviewParticles.extract(text));
 return contentKeys.get(text)
}
const equivalent=(a,b)=>reviewParticles.equal(keyOf(a),keyOf(b));
const withNames=text=>text;
const pairQuiet=q=>equivalent(q.clips[k],q.clips[other]);
const onlyParticles=q=>keyOf(q.clips[k]).text!==keyOf(q.clips[other]).text&&pairQuiet(q);
// Precompute over the whole unfiltered transcript. A search must not
// reserve the same word twice or create a second copy of a review task.
const pairPlans=new Map(),sourcePlans=new Map();
const referenceCues=data.flags.map(q=>[q.start,q.end,q.word]);
function comparisonPlan(){
 const [a,b]=[k,other].sort(),key=a+'/'+b;
 if(!pairPlans.has(key)){
   const rows=data.flags.filter(q=>!equivalent(q.clips[a],q.clips[b]));
   pairPlans.set(key,reviewAlignment.reviewPlan(data.tracks[a].cues,data.tracks[b].cues,rows,q=>q.clips[a],q=>q.clips[b]))
 }
 return pairPlans.get(key)
}
function shiftedAgainstSource(q,arm){
 if(!sourcePlans.has(arm)){
  const src=data.flags.filter(t=>!t.states[arm]||t.review[arm]);
  sourcePlans.set(arm,reviewAlignment.equivalentRows(data.tracks[arm].cues,referenceCues,src,t=>t.clips[arm],t=>t.word,{normalize:withNames}))
 }
 return sourcePlans.get(arm).has(q.i)
}
function reviewWindow(q){
 if(mode==='check'&&q.doubt)return q.doubt;
 if(mode==='diff')return comparisonPlan().ranges.get(q.i)||q;
 return q
}
function quietAgainstSource(q,arm){
 const r=q.review[arm];
 if(r?.extra)return !keyOf(r.extra).core;
 if(shiftedAgainstSource(q,arm))return true;
 const a=keyOf(withNames(q.clips[arm])),b=keyOf(withNames(q.word));
 if(reviewParticles.equal(a,b))return a.text!==b.text||!a.core||r?.state==='retain';
 if(r?.one?.code==='P'&&r?.two?.code!=='F'&&!r?.alerts?.length)return true;
 return false
}
function skipForReview(q,view){
 if(view==='check')return !q.doubt;
 if(view==='audit')return q.review[k]?.state!=='check';
 if(view==='diff'){
   if(pairQuiet(q))return true;
   const plan=comparisonPlan();return plan.quiet.has(q.i)||plan.folded.has(q.i)
 }
 if(view==='all'||view==='notes')return false;
 if(view==='name')return (q.states[k]||quietAgainstSource(q,k))&&(q.states[other]||quietAgainstSource(q,other));
 return quietAgainstSource(q,k)
}
const id0=()=>data.tracks[k].grade,rev=q=>q.review[k],tagFor=q=>rev(q)?.state||(q.states[k]?'matched':'none');
const problem=q=>['fix','timing','uncertain'].includes(tagFor(q));
const both=q=>tagFor(q)==='fix'&&rev(q)?.two?.code==='F';
const splitDecision=q=>tagFor(q)==='fix'&&rev(q)?.two?.code==='A';
const stateName=q=>q.doubt?'疑难词':tagFor(q)==='check'?(mode==='audit'?'机器检查':''):both(q)?'两轮都报错':splitDecision(q)?'两轮有分歧':data.status[tagFor(q)];
function changeMode(name){mode=name;sf.value='';draw();oc.scrollTop=0;if(!items.some(q=>q.i===active?.i)&&items.length)focusCase(items[0],false);else if(active)locateLine(active)}
for(const [key,title]of [['check','疑难词'],['diff','两轨分歧'],['both','两轮都报错'],['fix','建议改字'],['maybe','待确认'],['name','专名与按键'],['risk','A 与原片'],['notes','已备注'],['all','全部台词']]){
 let b=tag('button',title);b.id='mode-'+key;b.onclick=()=>changeMode(key);bar.append(b)
}
function showSummary(){
 $('mode-check').hidden=!hasTriage||k!=='a';
 $('mode-check').textContent='疑难词 '+watch.length;
 if((mode==='check'||mode==='audit')&&$('mode-check').hidden)mode='diff';
 const t=data.tracks[k],r=id0(),m=t.measure;
 const namebox=document.querySelector('.modelLabel');
 if(namebox)namebox.replaceChildren(tag('span','A  '+t.name,'lineA'),tag('span','B  '+pairName(other),'lineB'));
 summary.replaceChildren();
 summary.append(tag('strong',t.name),tag('span',t.cues.length+' 条字幕'));
 if(r){
  if(r.final)summary.append(tag('b','估计可保留 '+(r.all.usable_rate*100).toFixed(1)+'%'),tag('span','改字 '+r.all.status.fix+'　查时机 '+r.all.status.timing+'　待确认 '+r.all.status.uncertain));
  else summary.append(tag('span','字幕核对 '+r.first+' / '+r.total1+'　独立复听 '+r.second+' / '+r.total2),tag('span','目前建议改字 '+r.all.status.fix+' 处','mark'));
 }else summary.append(tag('span','仅做文字对照'));
 summary.append(tag('span',Object.entries(m?.terms||{}).map(([s,v])=>s+' '+v.join('/')).join('　'),'termlist'));
 for(const p of ['both','fix','maybe'])$('mode-'+p).hidden=!r;
 $('mode-risk').hidden=!data.hasReference;$('mode-name').hidden=!data.hasTerms;
 if(!r && ['both','fix','maybe'].includes(mode))mode='diff';
 if(r)$('mode-both').textContent='两轮都报错 '+data.flags.filter(q=>both(q)&&!skipForReview(q,'both')).length;
}
// A native button swallows text selection in Chromium. Keep the time button
// and the copy controls independent from the subtitle text.
function selectingCaption(){
 const sel=window.getSelection();
 return !!(sel&&!sel.isCollapsed&&(oc.contains(sel.anchorNode)||detail.contains(sel.anchorNode)));
}
function cueCard(){
 const card=tag('div','','line');
 card.setAttribute('role','group');
 card.addEventListener('click',e=>{
  if(!e.target.closest('.copyCue,.timeCue')&&selectingCaption()){
   e.stopImmediatePropagation();
  }
 },true);
 return card;
}
function timeButton(seconds){
 const t=tag('button',fmt(seconds),'timeCue');
 t.type='button';t.title='从这里复听';
 t.setAttribute('aria-label','复听 '+fmt(seconds));
 return t;
}
async function copyCaption(value,element,button){
 let copied=false;
 try{
  if(navigator.clipboard?.writeText){
   await navigator.clipboard.writeText(value);
   copied=true;
  }
 }catch{}
 if(!copied){
  const temp=document.createElement('textarea'),focused=document.activeElement;
  temp.value=value;temp.readOnly=true;
  temp.style.cssText='position:fixed;left:-9999px;top:0;opacity:0';
  document.body.append(temp);
  try{temp.focus({preventScroll:true});temp.select();copied=!!document.execCommand('copy')}catch{}
  finally{temp.remove();focused?.focus({preventScroll:true})}
 }
 if(!copied){
  const range=document.createRange(),selection=window.getSelection();
  range.selectNodeContents(element);selection.removeAllRanges();selection.addRange(range);
 }
 button.dataset.state=copied?'已复制':'Ctrl+C';
 clearTimeout(button.resetCopy);
 button.resetCopy=setTimeout(()=>{delete button.dataset.state},1500);
}
function captionText(side,value,style,display=value){
 const row=tag('div','','copyRow '+style);
 const label=tag('span',side,'cueLabel'),body=tag('div',display,'cueText');
 row.append(label,body);
 if(value&&value!=='这时没有字幕'){
  const button=tag('button','','copyCue');
  button.type='button';button.title='复制'+side+'轨整句';
  button.setAttribute('aria-label',button.title);
  button.addEventListener('click',e=>{e.stopPropagation();copyCaption(value,body,button)});
  row.append(button)
 }
 return row;
}
function focusCase(q,go){
 active=q;detail.hidden=false;detail.replaceChildren();
 let title=tag('div','','title'),tools=tag('nav',''),replay=tag('button','复听'),continueBtn=tag('button','连续播放');
 const next=tag('button','下一处'),before=tag('button','上一处');
 next.id='nextCase';before.id='previousCase';replay.id='replayCase';continueBtn.id='continuous';
 const ix=items.indexOf(q);
 const left=ix>=0?items[ix-1]:items.filter(x=>x.start<q.start).at(-1),right=ix>=0?items[ix+1]:items.find(x=>x.start>q.start);
 before.disabled=!left;next.disabled=!right;
 before.onclick=()=>{if(left)focusCase(left,true)};next.onclick=()=>{if(right)focusCase(right,true)};
 tools.append(before,replay,next,continueBtn);
 title.append(tag('b',fmt(q.doubt?.start??q.start)),tag('span',stateName(q)||'文字对照','stamp'),tools);
 detail.append(title);
 if(q.doubt){
   const d=q.doubt,btn=tag('button','','focusDoubt');
   btn.append(tag('b',d.raw,'doubtRaw'),tag('span','→'),tag('b',d.guess?d.guess+'？':'待听','doubtGuess'),tag('span','▶  听原声','listenNow'));
   btn.onclick=()=>playCase(q);detail.append(btn)
 }
 function line(a,b,cl=''){return captionText(a,b,'pair '+cl)}
 const copy=tag('div','','pairs');
 if(q.doubt&&q.clips[k]===q.clips[other])copy.append(line('A/B',q.clips[k],'lineA'));
 else copy.append(line('A',q.clips[k],'lineA'),line('B',q.clips[other],'lineB'));
 detail.append(copy);
 const duration=reviewWindow(q);
 if(duration.ids?.length>1)replay.title='整句复听 '+fmt(duration.start)+' – '+fmt(duration.end);
 feedbackPanel(q);
 const more=tag('details','','expanded'),info=tag('summary','原片与复核依据');
 more.append(info);
 if(q.word)more.append(line('原片',q.word));else more.hidden=true;
 const result=rev(q);
 if(mode==='audit'&&result?.state==='check'){
    more.hidden=false;
    info.textContent=result.alerts[0];
 }
 if(result){
   if(result.extra&&result.extraTime){
     const [from,until]=result.extraTime;
     const gap=tag('button',fmt(from)+'  另有“'+result.extra+'” · 复听','extraClip');
     gap.title='单独复听这段疑似多出的文字';
     gap.onclick=()=>{pinPlayback=true;v.currentTime=Math.max(0,from-1.34);endAt=until+1.12;v.play().catch(()=>{})};
     copy.append(gap);
   }else if(result.extra)more.append(tag('p','匹配之间多出的文字　'+result.extra,'warn'));
   if(result.one){info.textContent='复核　'+result.one.note;more.append(tag('p','字幕对照　'+(data.causes[result.one.code]||'')+' · '+result.one.note,result.state==='fix'?'warn':'note'))}
   if(result.two)more.append(tag('p','独立复听　'+result.two.note,'note'));
   if(result.alerts?.length)more.append(tag('span',result.alerts.join(' · '),'hint'));
 }
 if(splitDecision(q))more.append(tag('span','两轮有分歧，这句暂不计入可保留。','hint'));
 if(q.history)more.append(tag('span','这十分钟在早期实验中出现过，本轮训练已排除。','hint'));
 detail.append(more);
 if(!replay.title)replay.title='回放本句和前后文';replay.onclick=()=>playCase(q);
 continueBtn.onclick=()=>{pinPlayback=false;endAt=null;v.play().catch(()=>{})};
 if(go)playCase(q);
 for(let el of oc.querySelectorAll('[data-case].active'))el.classList.remove('active');
 oc.querySelector('[data-case="'+q.i+'"]')?.classList.add('active');
 if(go)locateLine(q)
}
function locateLine(q){
 const el=oc.querySelector('[data-case="'+q.i+'"]');if(!el)return;
 const rect=el.getBoundingClientRect(),region=oc.getBoundingClientRect();
 if(rect.top<region.top||rect.bottom>region.bottom)oc.scrollTop+=rect.top-region.top-8
}
function playCase(q){
  pinPlayback=true;
  const bounds=reviewWindow(q);
  v.currentTime=Math.max(0,bounds.start-(q.doubt?1.6:2.1));endAt=bounds.end+(q.doubt?1.0:1.45);v.play().catch(()=>{});
  rememberPair(q);
}
function draw(){
 showSummary();
 if(mode==='check')active=watch.find(row=>row===active)||watch.find(row=>row.i===active?.i)||watch[0]||null;
 else if(active?.doubt)active=data.flags.find(row=>row.i===active.i)||null;
 for(let b of bar.children)b.classList.toggle('active',b.id==='mode-'+mode);
 if(mode==='all'){
  drawTimeline();items=[];endAt=null;
  for(const el of oc.querySelectorAll('.line')){
   const t=data.tracks[k].cues[+el.id.slice(4)],row=nearestRow(.5*(t[0]+t[1]));
   if(!items.includes(row))items.push(row);
   el.dataset.case=row.i;el.onclick=()=>{focusCase(row,false);pinPlayback=true;v.currentTime=Math.max(0,t[0]-.25);endAt=t[1]+.6;v.play().catch(()=>{})};
  }
  if(active)focusCase(active,false);return
 }
 const query=sf.value.trim().toLowerCase().replace('：',':');
 items=(mode==='check'?watch:data.flags).filter(q=>{
   const state=tagFor(q);
   if(skipForReview(q,mode))return false;
   if(mode==='notes'&&!noteFor(q))return false;
   if(mode==='both'&&!both(q))return false;
   if(mode==='fix'&&state!=='fix')return false;
   if(mode==='maybe'&&!['uncertain','timing'].includes(state))return false;
   if(mode==='name'&&((q.states[k]&&q.states[other])||!(q.tags.some(t=>t==='专名'||t==='按键')||rev(q)?.alerts?.some(t=>/按键|称呼/.test(t)))))return false;
   if(mode==='risk'&&q.states[k]&&(!rev(q)||state==='retain'))return false;
   const linked=mode==='diff'?comparisonPlan().ranges.get(q.i)?.ids||[]:[];
   const search=[q.word,noteFor(q),fmt(q.start),q.clips[k],q.clips[other],rev(q)?.one?.note,rev(q)?.two?.note,rev(q)?.extra,rev(q)?.extraTime&&fmt(rev(q).extraTime[0]),...q.tags,...linked.flatMap(i=>[data.flags[i-1].word,fmt(data.flags[i-1].start),noteFor(data.flags[i-1])])].join(' ').toLowerCase();
   return !query||search.includes(query)||(!!q.doubt&&[q.doubt.raw,q.doubt.guess,fmt(q.doubt.start)].join(' ').toLowerCase().includes(query));
 });
 help.textContent=({both:'两轮都认为有实质问题。第二轮只听原声，没看原片文字。点选可回听。',fix:'含错词、漏听和多写。',maybe:'听不清或需检查时机。',risk:'已跳过单纯的语气差异。',name:'核对称呼、专名和按键。',diff:'只显示实质文字分歧。',notes:'已备注的条目均保留。'})[mode];
 $('count').textContent=items.length+' 处';oc.replaceChildren();const fragment=document.createDocumentFragment();
 aside.querySelector(':scope > p').firstChild.textContent=mode==='check'?'疑难词':mode==='audit'?'机器检查记录':'对照列表';
 if(mode==='check'&&!items.includes(active))active=items[0]||null;
 if(mode==='check'&&!active){detail.hidden=true;detail.replaceChildren()}
 for(let q of items){
  let e=cueCard(),s=rev(q),st=tagFor(q);e.dataset.case=q.i;
  if(mode==='check'){
    const d=q.doubt;
    e.classList.add('shortDoubt');e.append(timeButton(d.start),tag('span',d.raw,'doubtRaw'),tag('span','→'),tag('b',d.guess?d.guess+'？':'待听','doubtGuess'),tag('span','▶','listenNow'));
    if(noteFor(q))e.append(tag('span','备注　'+noteFor(q),'noteLine'));
    e.onclick=()=>focusCase(q,true);fragment.append(e);continue
  }
  e.append(timeButton(q.start),tag('span',[mode==='diff'?'':stateName(q),...q.tags].filter(Boolean).join(' · ')||'两轨分歧',problem(q)?'mark':'hinttext'));
  e.append(captionText('A',q.clips[k],'lineA'),captionText('B',q.clips[other],'lineB'));
  if(mode==='audit'&&s?.alerts?.length)e.append(tag('span',s.alerts.join(' · '),'sample warn'));
  if(mode!=='diff'&&s?.one)e.append(tag('span','对照　'+s.one.note,'sample'+(st==='fix'?' warn':'')));
  if(noteFor(q)){e.classList.add('annotated');e.append(tag('span','备注　'+noteFor(q),'noteLine'))}
  e.onclick=()=>focusCase(q,true);fragment.append(e)
 }
 oc.append(fragment);
 if(!items.length)oc.append(tag('p',mode==='check'&&!query?'暂无需要优先复听的词。':mode==='fix'&&id0()&&!id0().final?'这一批尚未发现符合条件的改字项。':'没有符合条件的项目。','hint'));
 if(active)focusCase(active,false)
}

sf.oninput=draw;sf.placeholder='搜索这两轨、时间或备注';aside.querySelector(':scope > p').firstChild.textContent='对照列表';
const caption=tag('div','','deskHead');caption.append(tag('strong','对照与复听'),tag('span',data.tracks[k].name,'modelLabel'));detail.before(caption);
function nearestRow(t){
 const a=data.flags;let l=0,r=a.length;while(l<r){const m=(l+r)>>1;if(a[m].start<=t)l=m+1;else r=m}
 const prev=a[Math.max(0,l-1)],next=a[l];return next&&Math.abs(next.start-t)<t-prev.end?next:prev
}
v.addEventListener('timeupdate',()=>{if(endAt!==null&&v.currentTime>=endAt){v.pause();endAt=null}});
v.addEventListener('seeking',()=>{
 if(active&&endAt&&(v.currentTime>endAt+.15||v.currentTime<endAt-24))endAt=null;
 if(!endAt)pinPlayback=false;
});
function followSpeech(){
 if(selectingCaption())return;
 if(mode==='check')return;
 if(pinPlayback||endAt!==null||!v.readyState||document.activeElement===$('quickNote')||document.activeElement===sf)return;
 const q=nearestRow(v.currentTime);
 if(q!==active){focusCase(q,false);if(!oc.matches(':hover'))locateLine(q)}
}
v.addEventListener('seeked',followSpeech);
v.addEventListener('play',()=>{if(endAt===null)pinPlayback=false});
v.addEventListener('timeupdate',()=>{if(!v.paused)followSpeech()});
let anchorTime=null;
function anchor(){
 const request=location.hash.match(/^#([a-z]+)\/(\d+|t\d{1,7}(?:\.\d{1,3})?)(?:\/([a-z]+))?(?:\/(all|notes|check|audit))?$/);
 if(!request||!names.includes(request[1]))return false;
 const time=request[2].startsWith('t')?Number(request[2].slice(1)):null;
 const target=time===null?data.flags.find(t=>t.i===+request[2]):nearestRow(time);if(!target)return false;
 anchorTime=time;
 active=target;mode=request[4]||(time===null?'diff':'all');sf.value='';setPair(request[1],request[3]||other,false);
 if(mode==='check'&&!active)return false;
 if(mode==='diff'&&items.length){
   const plan=comparisonPlan();
   if(noteFor(target)&&skipForReview(target,'diff')){mode='notes';draw();rememberPair(target)}
   else if(plan.folded.has(target.i)||plan.quiet.has(target.i)||onlyParticles(target)){
    const next=items.find(q=>q.i===plan.folded.get(target.i))||items.find(q=>q.start>target.start)||items.at(-1);
    focusCase(next,false);rememberPair(next)
   }
 }
 return true;
}
function seekAnchor(){
 if(!active)return;
 const at=anchorTime??(active.doubt?Math.max(0,active.doubt.start-1.6):active.start+.12);
 v.currentTime=Number.isFinite(v.duration)?Math.min(v.duration,at):at;
 locateLine(active);update()
}
window.addEventListener('hashchange',()=>{if(anchor()){endAt=null;seekAnchor()}});
trackControls();
if(anchor())v.onloadedmetadata=seekAnchor;
else{
 setPair(k,other,false);
 const restore=()=>{let t=0;try{t=Number(localStorage.getItem(clockKey))}catch{}
  if(t>0&&t<v.duration-1)v.currentTime=t;
  const q=mode==='check'?items[0]:items.find(r=>r.end>=v.currentTime)||nearestRow(v.currentTime);
  if(q){focusCase(q,false);locateLine(q)}update()
 };
 if(v.readyState)restore();else v.onloadedmetadata=restore;
}
noteCount();
if(window.ResizeObserver)new ResizeObserver(()=>{if(active)locateLine(active)}).observe(oc);
document.fonts?.ready.then(()=>{if(active)locateLine(active)});
document.addEventListener('keydown',e=>{
 if(e.isComposing||e.ctrlKey||e.metaKey||e.altKey||['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName))return;
 if(e.code==='KeyN'){e.preventDefault();if(mode==='check'&&(!active||v.currentTime<active.start-2||v.currentTime>active.end+2)){changeMode('all');focusCase(nearestRow(v.currentTime),false)}else followSpeech();$('quickNote')?.focus({preventScroll:true})}
 if(e.code==='KeyR'&&active){e.preventDefault();playCase(active)}
});
