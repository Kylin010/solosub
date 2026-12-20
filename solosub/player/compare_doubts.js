/* A short read-only watchlist. It never changes a transcript or a review note. */
if(data.suggestions?.length||data.disputes?.length){
 const group=tag('div','','doubts'),toggle=tag('button',''),menu=tag('div','','doubtMenu');
 menu.hidden=true;menu.id='doubtList';toggle.id='doubtToggle';
 toggle.setAttribute('aria-controls',menu.id);toggle.setAttribute('aria-expanded','false');
 toggle.title=(data.reviewer||'主审')+' 根据全文发现的疑点，只作提示';
 const close=()=>{menu.hidden=true;toggle.setAttribute('aria-expanded','false')};
 const show=()=>{menu.hidden=false;toggle.setAttribute('aria-expanded','true')};
 toggle.onclick=()=>{if(menu.hidden)show();else close()};
 const featured=data.suggestions||[],more=(data.disputes||[]).filter(d=>!d.featured);
 const extra=tag('div','','moreDisputes');
 extra.hidden=true;
 for(const it of [...featured,...more.map(d=>({...d,more:true,raw:d.after,guess:d.before}))]){
   if(!Number.isFinite(it.start)||!it.raw)continue;
   const q=nearestRow(it.start+.01);
   if(!q)continue;
   const btn=tag('button','','doubtLine');
   const edit=it.more||it.why;
   btn.append(tag('time',fmt(it.start)),tag('span',edit?(it.guess||'其他听法'):it.raw,'doubtRaw'),tag('span','→'),
     tag('span',edit?it.raw:(it.guess?it.guess+'？':'待听'),'doubtGuess'));
   if(it.why)btn.append(tag('small',it.why));
   btn.title='复听这句话';btn.onclick=()=>{
     close();mode='all';sf.value='';draw();focusCase(q,false);locateLine(q);
     pinPlayback=true;v.currentTime=Math.max(0,it.start-1.6);endAt=it.end+1.0;
     v.play().catch(()=>{});rememberPair(q);
   };
   (it.more?extra:menu).append(btn);
 }
 const preferred=menu.childElementCount;
 if(extra.childElementCount){
   const expand=tag('button','查看更多争议和改字 · '+extra.childElementCount,'showMoreDisputes');
   expand.setAttribute('aria-expanded','false');
   expand.onclick=()=>{extra.hidden=!extra.hidden;expand.textContent=extra.hidden?'查看更多争议和改字 · '+extra.childElementCount:'收起更多';
     expand.setAttribute('aria-expanded',String(!extra.hidden))};
   menu.append(expand,extra)
 }
 if(menu.childElementCount){
    toggle.textContent=preferred?(data.reviewer||'主审')+' 疑点 · '+preferred:'查看主审改动';
    group.append(toggle,menu);topHome.querySelector('nav').prepend(group);
    const requested=()=>{if(location.hash==='#doubts')show()};
    window.addEventListener('hashchange',requested);
    requested();
    document.addEventListener('click',e=>{if(!group.contains(e.target))close()});
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!menu.hidden){close();toggle.focus()}});
 }
}
