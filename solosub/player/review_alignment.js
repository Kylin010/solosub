/* Compare ordered subtitle streams without changing any cue or any grade.
   One matching character can be spent once. Unmatched words, including
   extra repetitions, must have a surviving review location. */
(function(root) {
  'use strict';
  const particle = typeof module==='object' && module.exports
    ? require('./review_particles.js') : root.reviewParticles;
  const cached = new Map();
  function keys(text) {
    if(!cached.has(text))cached.set(text,particle.extract(text));
    return cached.get(text);
  }
  function index(cues,kind,normalize){
    const chars=[],spans=[],byText=new Map();
    for(let i=0;i<cues.length;i++){
      const [start,end,original]=cues[i];
      if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start||i&&start<cues[i-1][0])
        throw new Error('字幕时间顺序异常');
      const x=keys(normalize(original)),glyphs=Array.from(x[kind]),lo=chars.length;
      for(let n=0;n<glyphs.length;n++){
        chars.push({letter:glyphs[n],time:start+(n+.5)*(end-start)/glyphs.length,cue:i});
      }
      const span={start,end,lo,hi:chars.length,text:x.text};
      spans.push(span);
      if(!byText.has(x.text))byText.set(x.text,[]);
      byText.get(x.text).push(i);
    }
    return {chars,spans,byText,normalize};
  }
  // Maximum-cardinality ordered matching. For equal lengths favour the
  // closest time stamps. Only local candidates are enumerated.
  function pair(a,b,maxShift){
    const tree=new Array(b.length+1).fill(null), buckets=new Map();
    b.forEach((atom,j)=>{
      if(!buckets.has(atom.letter))buckets.set(atom.letter,[]);
      buckets.get(atom.letter).push(j)
    });
    const better=(x,y)=>!x?y:!y?x:x.n>y.n||(x.n===y.n&&x.d<=y.d)?x:y;
    function prefix(j){
      let node=null;
      for(;j>0;j-=j&-j)node=better(node,tree[j]);
      return node
    }
    for(let i=0;i<a.length;i++){
      const x=a[i],indices=buckets.get(x.letter);
      if(!indices)continue;
      let lo=0,hi=indices.length;
      while(lo<hi){const mid=(lo+hi)>>1;if(b[indices[mid]].time<=x.time+maxShift)lo=mid+1;else hi=mid}
      // Descending order prevents two target characters from using the same source.
      for(let p=lo-1;p>=0;p--){
        const j=indices[p],dt=x.time-b[j].time;
        if(dt>maxShift)break;
        const prev=prefix(j);
        const node={i,j,prev,n:(prev?.n||0)+1,d:(prev?.d||0)+Math.abs(dt)};
        for(let u=j+1;u<tree.length;u+=u&-u)tree[u]=better(tree[u],node)
      }
    }
    const ia=new Int32Array(a.length).fill(-1),ib=new Int32Array(b.length).fill(-1);
    for(let it=prefix(b.length);it;it=it.prev){ia[it.i]=it.j;ib[it.j]=it.i}
    return [ia,ib]
  }
  // Recover the actual cue(s) used in the comparison card. Some cards show a
  // joined phrase from two or more screens. Never assume a matching substring
  // alone is the whole utterance.
  function locate(stream,caseInfo,line,maxShift){
    const term=keys(stream.normalize(line)).text;
    if(!term)return {lo:0,hi:0};
    const {spans,byText}=stream,mid=(caseInfo.start+caseInfo.end)*.5;
    let best=null,cost=Infinity;
    function offer(i,j){
      const x=spans[i],y=spans[j],gap=Math.max(x.start-caseInfo.end,caseInfo.start-y.end,0);
      if(gap>maxShift)return;
      const d=gap*4+Math.abs((x.start+y.end)*.5-mid);
      if(d<cost){best={lo:x.lo,hi:y.hi,i,j,start:x.start,end:y.end};cost=d}
    }
    for(const i of byText.get(term)||[])offer(i,i);
    if(best&&cost<2.5)return best;
    let l=0,r=spans.length;
    while(l<r){const j=(l+r)>>1;if(spans[j].end<caseInfo.start-maxShift)l=j+1;else r=j}
    for(let i=l;i<spans.length&&spans[i].start<=caseInfo.end+maxShift;i++){
      let txt='';
      for(let j=i;j<spans.length&&j<i+5;j++){
        txt+=spans[j].text;
        if(!term.startsWith(txt))break;
        if(term===txt){offer(i,j);break}
      }
    }
    return best
  }
  // A review card for a brief pause can contain the next caption rather
  // than a visible cue. Resolve such a card only across a genuine gap.
  // Its words still have to align with the other SRT at their real times.
  function position(stream,q,line,limit){
    let span=locate(stream,q,line,limit);
    if(span)return span;
    span=locate(stream,q,line,8);
    if(!span)return null;
    const lo=Math.min(q.start,span.end),hi=Math.max(q.end,span.start);
    for(const s of stream.spans){
      if(s.start>=hi)break;
      if(s.end>lo&&s.lo<s.hi)return null;
    }
    return span;
  }
  function rangeInfo(span,links){
    const missing=[];
    let count=0,first=-1,last=-1;
    for(let i=span.lo;i<span.hi;i++){
      const target=links[i];
      if(target<0)missing.push(i);
      else {if(first<0)first=target;last=target;count++}
    }
    return {missing,count,first,last,full:!missing.length&&(!count||last-first+1===count)}
  }
  function screenMatches(a,b,rows,getA,getB,kind,maxShift,normalize){
    const x=index(a,kind,normalize),y=index(b,kind,normalize);
    const [ab,ba]=pair(x.chars,y.chars,maxShift);
    const results=new Set(),pending=[];
    const occupied=[new Map(),new Map()];
    for(const q of rows){
      const l=position(x,q,getA(q),maxShift),r=position(y,q,getB(q),maxShift);
      if(!l||!r)continue;
      const u=rangeInfo(l,ab),v=rangeInfo(r,ba);
      if(u.full&&v.full){
        // Both readings must lie in one contiguous, ordered run. Allow one
        // empty/filler-only side if its counterpart is accounted for nearby.
        if(!u.count||!v.count){results.add(q.i);continue}
        const lo=Math.min(l.lo,v.first),hi=Math.max(l.hi,v.last+1);
        if(rangeInfo({lo,hi},ab).full)results.add(q.i);
        continue
      }
      if(!u.missing.length&&!v.missing.length)continue;
      const p={id:q.i,from:q.start,to:q.end,u,v,l,r};
      pending.push(p);
      for(const [side,part,stream]of [[0,u,x],[1,v,y]]){
        for(const idx of part.missing){
          const t=stream.chars[idx].time;
          const dist=Math.max(q.start-t,t-q.end,0);
          const d=dist*5+Math.abs(t-(q.start+q.end)*.5);
          const old=occupied[side].get(idx);
          if(!old||d<old.d)occupied[side].set(idx,{id:q.i,d,dist})
        }
      }
    }
    // An edit in a long cue may show up on multiple adjacent reference
    // cards. Keep a card at the edit itself; hide an identical neighbouring
    // fragment only when its entire counterpart is independently matched.
    const owners=new Set();
    for(const map of occupied)for(const item of map.values())owners.add(item.id);
    for(const p of pending){
      if(owners.has(p.id))continue;
      const embedded=(u,r)=>u.full&&u.count>=2&&u.first>=r.lo&&u.last<r.hi;
      if(!embedded(p.u,p.r)&&!embedded(p.v,p.l))continue;
      const accounted=(part,which)=>part.missing.every(i=>{
        const owner=occupied[which].get(i);
        return owner&&owner.id!==p.id&&owner.dist<=.6
      });
      if(accounted(p.u,0)&&accounted(p.v,1))results.add(p.id)
    }
    return results
  }
  function equivalentRows(a,b,rows,getA,getB,{maxShift=3.2,normalize=s=>s}={}){
    if(!Number.isFinite(maxShift)||maxShift<0)throw new RangeError('Invalid time tolerance');
    const clean=screenMatches(a,b,rows,getA,getB,'core',maxShift,normalize);
    const literal=screenMatches(a,b,rows,getA,getB,'text',maxShift,normalize);
    return new Set([...clean,...literal])
  }
  // A single pair of SRT entries can overlap two or more reference cards.
  // Deduplicate by actual cue identity. Repetitions in new cues are distinct.
  function reviewPlan(a,b,rows,getA,getB,options={}){
    const quiet=equivalentRows(a,b,rows,getA,getB,options);
    const normalize=options.normalize||((s)=>s),limit=options.maxShift??3.2;
    const x=index(a,'text',normalize),y=index(b,'text',normalize);
    const groups=new Map(),folded=new Map(),ranges=new Map();
    for(const q of rows){
      if(quiet.has(q.i))continue;
      const l=locate(x,q,getA(q),limit),r=locate(y,q,getB(q),limit);
      if(!l||!r||l.i===undefined||r.i===undefined)continue;
      const key=[l.i,l.j,r.i,r.j].join('/');
      const left=Math.min(q.start,l.start,r.start),right=Math.max(q.end,l.end,r.end);
      if(right-left>9)continue;
      const prior=groups.get(key);
      if(prior&&Math.max(prior.end,right)-Math.min(prior.start,left)<=9){
        prior.start=Math.min(prior.start,left);prior.end=Math.max(prior.end,right);
        prior.ids.push(q.i);folded.set(q.i,prior.ids[0]);
      }else{
        const scope={start:left,end:right,ids:[q.i]};
        ranges.set(q.i,scope);groups.set(key,scope)
      }
    }
    return {quiet,folded,ranges}
  }
  const api={equivalentRows,reviewPlan};
  if(typeof module==='object'&&module.exports)module.exports=api;else root.reviewAlignment=api;
})(globalThis);
