/* Local CEP adapter. Fixed host operations and local Python entry points. */
(function () {
 "use strict";
 var el=function(id){return document.getElementById(id);};
 var host=window.__adobe_cep__, node=window.cep_node;
 var req=node && node.require ? function(n){return node.require(n);} : window.require;
 var fs,path,child,config,extension,sequence,source,result,jobDir,audioFolder,busy=false;
 var forms=Object.create(null),editing='';
 var alignDraft=null,aligned=null;
 var meter=document.querySelector("progress");
 function status(message,tone){
   el('status').dataset.tone=tone||'';el('status').textContent=message;
   if((tone==='fail'||tone==='warning')&&el('status').scrollIntoView)el('status').scrollIntoView({block:'nearest'});
 }
 function activeModels(labels){
   el('models').textContent=(labels||[]).join('\n');
   el('models').hidden=!el('models').textContent;
 }
 function time(t){return Math.floor(t/60)+':'+('0'+Math.floor(t%60)).slice(-2);}
 function elapsed(t){
   var s=Math.floor(t),m=Math.floor(s/60),h=Math.floor(m/60);
   if(m<1)return s+'s';
   return (h?h+'h '+('0'+m%60).slice(-2):m)+'m '+('0'+s%60).slice(-2)+'s';
 }
 function applyTheme(){
   var skin;
   try{
     var info=host.getHostEnvironment();
     skin=(typeof info==='string'?JSON.parse(info):info).appSkinInfo;
   }catch(ignore){return;}
   if(!skin)return;
   function rgb(value){
     var c=value&&(value.color||value);
     if(!c)return null;
     var a=[c.red,c.green,c.blue];
     return a.every(function(v){return Number.isFinite(v)&&v>=0&&v<=255;})?a.map(Math.round):null;
   }
   function blend(a,b,p){return a.map(function(v,i){return Math.round(v+(b[i]-v)*p);});}
   function light(a){
     var x=a.map(function(v){v/=255;return v<=.04045?v/12.92:Math.pow((v+.055)/1.055,2.4);});
     return .2126*x[0]+.7152*x[1]+.0722*x[2];
   }
   var root=document.documentElement.style;
   function set(name,color){root.setProperty('--'+name,'rgb('+color.join(', ')+')');}
   var base=rgb(skin.panelBackgroundColorSRGB)||rgb(skin.panelBackgroundColor);
   if(!base)return;
   var bright=[255,255,255],black=[0,0,0],dark=light(base)<.18,fg=dark?bright:black;
   var accent=rgb(skin.systemHighlightColor)||(dark?[74,162,255]:[0,85,190]);
   set('panel',base);
   set('bar',rgb(skin.appBarBackgroundColorSRGB)||rgb(skin.appBarBackgroundColor)||base);
   set('control',blend(base,black,dark ? .25:.06));
   set('hover',blend(base,fg,.13));
   set('line',blend(base,fg,.21));
   set('ink',blend(base,fg,.9));set('dim',blend(base,fg,.69));
   set('active',accent);
   set('on-active',light(accent)>.18?black:bright);
   set('accent-text',blend(accent,fg,dark ? .46:.34));
   set('warning',dark?[255,169,146]:[158,39,11]);
   root.setProperty('color-scheme',dark?'dark':'light');
   if(typeof skin.baseFontFamily==='string'&&skin.baseFontFamily.trim()){
     root.setProperty('--family',JSON.stringify(skin.baseFontFamily));
   }
   if(skin.baseFontSize>0)root.setProperty('--size',Math.max(12,Math.min(16,skin.baseFontSize))+'px');
 }
 var shared={},settings={},notices=true;
 var flags={autoTerms:'auto_terms',library:'game_library',proper:'name_review',semantic:'semantic',
   final:'final_audit',frames:'frame_reference',doubleStops:'double_stops'};
 function preferences(){
   var data=Object.assign({},settings);
   Object.keys(flags).forEach(function(k){data[flags[k]]=el(k).checked;});
   data.extended_search=el('depth').value==='extended';
   data.single_line=el('lane').value==='single';
   data.gap_ms=el('bridgeGap').checked?Math.max(1,Math.min(5000,Math.round(+el('gapMs').value||500))):0;
   data.speech=el('clean').checked?'clean':'keep';
   data.strong=el('strong').value.split(/[，,、;；\n]/).map(function(s){return s.trim();}).filter(Boolean);
   return data;
 }
 function readDefaults(){
   try{
     notices=localStorage.getItem('solosub.chime')!=='off';
     shared=JSON.parse(localStorage.getItem('solosub.pr.options')||'{}')||{};
   }catch(ignore){shared={};}
   el('sound').setAttribute('aria-pressed',String(notices));
 }
 function saveDefaults(data){
   // Never persist per-project prompts, voice files or consent to send frames.
   shared=Object.assign({},data);
   ['strong','profile_path','voice_examples','frame_reference'].forEach(function(k){delete shared[k];});
   try{localStorage.setItem('solosub.pr.options',JSON.stringify(shared));}catch(ignore){}
 }
 function restorePrefs(value){
   settings=Object.assign({},value||shared);
   Object.keys(flags).forEach(function(k){
     var v=settings[flags[k]];
     el(k).checked=v==null?['library','proper','autoTerms'].indexOf(k)>=0:!!v;
   });
   el('clean').checked=settings.speech==='clean';el('strong').value=(settings.strong||[]).join('，');
   el('depth').value=settings.extended_search?'extended':'normal';
   el('lane').value=settings.single_line===false?'dual':'single';
   el('bridgeGap').checked=settings.gap_ms!==0;
   el('gapMs').value=settings.gap_ms||500;
   el('cloudClock').checked=!!(settings.routes&&settings.routes.clock.vendor==='Qwen');
   updateOptions();
 }
 function updateOptions(){
   var frames=el('frames').checked;
   if(frames){el('final').checked=true;el('videoProxy').checked=true;}
   var routes=settings.routes;
   var name='国产联合';
   if(routes){
     name=routes.seed.vendor==='Astra'&&routes.omni.vendor==='Neon'?'高成本精校':
       routes.seed.vendor==='Doubao'&&routes.omni.vendor==='Qwen'&&routes.text.vendor==='DeepSeek'?'国产联合':'自定义方案';
   }
   var label=name+' · '+(el('cloudClock').checked?'ASR 辅助':'本地对轴');
   el('scheme').textContent=label;el('modeName').textContent=label;
   el('profileStatus').textContent=(settings.profile_path?'已载入发音档案 · '+(settings.voice_examples?'包含示范音频':'仅文字'):'');
   el('privacy').hidden=!el('videoProxy').checked;
   el('privacy').textContent=frames?'将导出参考视频，疑点处的画面和短音频会发送给复核模型。':'将在本机导出带画面的预览视频，耗时可能增加。画面不送给模型。';
   el('targetPath').textContent=settings.folder||'默认保存到文档 / SoloSub / Premiere';
   el('depth').disabled=busy||!el('web').checked||!el('autoTerms').checked;
   el('final').disabled=busy||frames;
   el('videoProxy').disabled=busy||frames;
   el('gapMs').disabled=busy||!el('bridgeGap').checked;
 }
 function outputRoot(){
   return settings.folder&&path.isAbsolute(settings.folder)?settings.folder:path.join(locationPath('myDocuments'),'SoloSub','Premiere');
 }
 var promptInput=el('prompt'),promptLimit=Number(promptInput.dataset.limit);
 function updatePrompt(){
   // Match Python's Unicode code point count. A native maxlength would silently trim a paste.
   var size=Array.from(promptInput.value).length,over=size-promptLimit;
   var counter=el('promptCount'),warning=el('promptWarning');
   counter.textContent=size.toLocaleString('en-US')+' / '+promptLimit.toLocaleString('en-US');
   if(over>0)counter.setAttribute('data-over','');else counter.removeAttribute('data-over');
   promptInput.setAttribute('aria-invalid',String(over>0));
   warning.textContent=over>0?'提示词超出 '+over.toLocaleString('en-US')+' 个字符。请精简内容，或把长稿放进「参考全文稿」。':'';
   warning.hidden=over<=0;
   return over>0;
 }
 function checkPrompt(){
   if(updatePrompt()){
     show('make');
     throw Error(el('promptWarning').textContent);
   }
 }
 function payload(){
   return {title:el('title').value,kind:el('kind').value,project:el('project').value,
     prompt:el('prompt').value,manuscript:el('draft').value,web:el('web').checked,
     cloud_clock:el('cloudClock').checked,settings:preferences()};
 }
 function price(msg){
   var parts=[];
   if(Number.isFinite(msg.cost))parts.push('¥'+msg.cost.toFixed(3));
   if(msg.usd)parts.push('$'+Number(msg.usd).toFixed(3));
   if(msg.unmetered)parts.push('部分待核');
   return parts.length?'估算 '+parts.join(' + '):'';
 }
 function chime(){
   if(!notices||!window.AudioContext)return;
   try{
     var audio=new AudioContext();
     [660,880,1109].forEach(function(hz,n){
       var note=audio.createOscillator(),gain=audio.createGain(),at=audio.currentTime+n*.12;
       note.type='sine';note.frequency.value=hz;
       gain.gain.setValueAtTime(.001,at);gain.gain.linearRampToValueAtTime(.065,at+.02);
       gain.gain.exponentialRampToValueAtTime(.001,at+.28);note.connect(gain);gain.connect(audio.destination);
       note.start(at);note.stop(at+.3);
       if(n===2)note.onended=function(){audio.close();};
     });
   }catch(ignore){}
 }
 el('sound').onclick=function(){
   notices=!notices;this.setAttribute('aria-pressed',String(notices));this.title=notices?'关闭完成提示音':'开启完成提示音';
   try{localStorage.setItem('solosub.chime',notices?'on':'off');}catch(ignore){}
 };
 el('gapMs').onchange=function(){this.value=Math.max(1,Math.min(5000,Math.round(+this.value||500)));};
 ['frames','videoProxy','autoTerms','web','cloudClock','bridgeGap'].forEach(function(id){el(id).onchange=updateOptions;});
 function renderResult(){
   el('resultDeck').hidden=!result;
   if(!result)return;
   var lane=result.lane||'single';
   if(!result.tracks[lane])lane=result.tracks.single?'single':'dual';
   result.lane=lane;
   var entry=result.tracks[lane];
   el('resultLane').value=lane;
   el('resultLane').options[1].disabled=!result.tracks.single;
   el('madeTitle').textContent=result.title||sequence.name;
   el('madeMeta').textContent=entry.count+' 条 · 结束于 '+time(entry.end||0)+(result.elapsed?' · 用时 '+elapsed(result.elapsed):'');
   el('resultPrice').textContent=price({cost:result.amount,usd:result.usd,unmetered:result.unmetered});
   el('preview').textContent=/\.mp4$/i.test(result.media||'')?'预览视频':'试听字幕';
   el('script').hidden=!result.script;
   var issues=el('issues');issues.textContent='';issues.hidden=!(result.problems&&result.problems.length);
   if(!issues.hidden){
     var label=document.createElement('b');label.textContent='优先复听';issues.appendChild(label);
     result.problems.forEach(function(item,index){
       var btn=document.createElement('button');
       btn.textContent=time((result.start||0)+item.start)+'   '+item.raw+(item.guess?'  →  '+item.guess:'');
       btn.title='定位并复听这句话';btn.onclick=action(function(){return openTool('preview',{problem:index});});
       issues.appendChild(btn);
     });
   }
 }
 async function openTool(name,extra){
   if(!config)throw Error('请在 solosub 的「设置 → PR 插件与更新」检查开关。');
   var usesPrompt=['full','files','queue','record'].indexOf(name)>=0;
   if(usesPrompt)checkPrompt();
   var clip;
   if(name==='full')clip=await exportAudio(false);
   var req=Object.assign(payload(),{output_root:outputRoot()},extra||{});
   if(!usesPrompt&&updatePrompt())delete req.prompt;
   if(clip)req.sequence_media=clip.wav;
   if(name==='export'&&source)req.source=source;
   var fontKey='',fontTicket='';
   if(name==='lettering'){
     var selectedVariant=result&&result.tracks&&result.tracks[el('resultLane').value];
     req.source=source||(selectedVariant&&selectedVariant.path)||'';
     if(sequence){
       fontKey=sequence.key;
       var fromJob=!!(result&&result.tracks&&Object.keys(result.tracks).some(function(k){
         return result.tracks[k]&&result.tracks[k].path===req.source;
       }));
       var spec=await call('fontFrame',[fontKey,fromJob?'job':el('placement').value,fromJob?result.start||0:0]);
       if(spec[0]!=='frame')throw Error('未读取到序列分辨率，请刷新面板。');
       req.frame={width:Number(spec[1]),height:Number(spec[2]),ticks:Number(spec[3])};
       fontTicket=spec[4];
     }
   }
   if(result&&name!=='lettering'&&!(req.source&&name==='export')){
     req.result={media:result.media,folder:result.folder,title:result.title,lane:el('resultLane').value};
   }
   status('已请求打开 solosub 窗口。完成后将回到 PR 面板。');
   var linked=null,linkedPath='';
   function publish(packet){
     if(!clip||!packet.srt||linked)return;
     linkedPath=packet.srt.path;
     linked=place(clip.active.key,linkedPath,clip.active.auto?clip.section:'bin',clip.bounds)
       .then(function(message){status(message,'ok');chime();return {message:message};},
             function(error){select(packet.srt);status(error.message,'fail');return {error:error};});
   }
   var answer=await localTask([name],req,false,true,publish);
   if(name==='lettering'&&answer.overlay){
     if(!fontKey||!fontTicket)throw Error('透明字幕层已保存，请手动导入项目。');
     var layer=answer.overlay;
     var sameInput=!!req.source&&path.resolve(req.source).toLowerCase()===path.resolve(layer.source).toLowerCase();
     var imported=await call('insertOverlay',[fontKey,fontTicket,layer.path,layer.frames,sameInput?'same':'new']);
     if(imported[0]!=='layer'&&imported[0]!=='bin')throw Error('请在项目面板检查透明字幕层。');
     status(imported[1]+(layer.changed?' · 行数变多了，共 '+layer.changed+' 处':''),layer.changed?'warning':'ok');
     return;
   }
   if(linked){
     var sent=await linked;
     if(sent.error)throw sent.error;
     if(!answer.srt||answer.srt.path===linkedPath){status(sent.message,'ok');return;}
   }
   if(answer.settings){
     restorePrefs(answer.settings);saveDefaults(answer.settings);
     status('设置已保存，将用于下一次生成。','ok');
   }else if(answer.srt){
     show('import');select(answer.srt);
     if(answer.sequence_result&&clip){
       var message=await place(clip.active.key,answer.srt.path,clip.active.auto?clip.section:'bin',clip.bounds);
       source=null;el('filename').textContent='选择其他字幕文件';el('meta').textContent='';
       status(message,'ok');chime();
     }else status('已带回成稿，选择位置后即可导入。','ok');
   }else if(answer.saved)status('已导出 '+answer.saved,'ok');
   else status(answer.opened?'已打开本地复听页面。':'已返回 PR。');
 }
 document.querySelectorAll('[data-tool]').forEach(function(b){
   b.onclick=action(function(){return openTool(b.dataset.tool,{focus:b.dataset.focus||''});});
 });
 function preventDrop(e){e.preventDefault();}
 window.addEventListener('dragover',preventDrop);
 window.addEventListener('drop',function(e){
   e.preventDefault();if(busy||!config)return;
   var files=Array.from(e.dataTransfer.files||[],function(f){return f.path;}).filter(function(f){return f&&path.isAbsolute(f);});
   if(files.length===1&&/\.(srt|txt)$/i.test(files[0])){
     show('align');action(function(){return chooseAlignment(files[0]);})();return;
   }
   if(files.length)action(function(){return openTool('files',{files:files});})();
   else status('请从「工作台 → 添加本地素材」选择本机文件。');
 });
 el('toResult').onclick=function(){show('import');};
 el('resultLane').onchange=function(){if(result){result.lane=this.value;renderResult();}};
 function ui(){
   document.querySelector('footer').classList.toggle('running',busy);
   document.querySelectorAll('button,input,select,textarea').forEach(function(control){
     if(['cancelPick','cancel','sound'].indexOf(control.id)<0)control.disabled=busy;
   });
   el('trackList').querySelectorAll('input').forEach(function(box){box.disabled=busy||(!box.checked&&box.dataset.empty==='1');});
   var noAudio=busy||!sequence||!config||!sequence.roster||(selected!==null&&selected.length===0);
   var over=updatePrompt();
   el('run').disabled=noAudio||over;
   el('audioOnly').disabled=noAudio;
   document.querySelectorAll('[data-tool]').forEach(function(b){b.disabled=busy||!config;});
   el('full').disabled=noAudio;
   el('alignPick').disabled=busy||!config||!sequence;
   el('alignRun').disabled=noAudio||!alignDraft;
   el('alignSelected').hidden=!source;
   el('alignSelected').disabled=busy||!config||!sequence;
   el('alignUse').hidden=!availableDraft();
   el('alignUse').textContent=source?'使用已选字幕':'使用当前成稿';
   el('alignUse').disabled=busy||!config||!sequence;
   el('openAudio').hidden=!audioFolder;
   el('pick').disabled=busy||!config;
   el('draftFile').disabled=busy||!config;
   el('add').disabled=busy||!sequence||!source;
   el('outputs').hidden=!result||!el('import').hidden||busy;
   el('review').disabled=el('timing').disabled=busy||!result||!result.review;
   updateOptions();
 }
 function show(key){
   var aligning=key==='align';
   el('make').hidden=key!=='make'&&!aligning;
   el('generateOptions').hidden=aligning;
   el('alignment').hidden=!aligning;
   el('lane').hidden=aligning;
   el('rangeRow').classList.toggle('align',aligning);
   el('import').hidden=key!=='import';el('tools').hidden=key!=='tools';
   [['make','tabMake'],['align','tabAlign'],['import','tabImport'],['tools','tabTools']].forEach(function(row){
     el(row[1]).setAttribute('aria-pressed',String(key===row[0]));
   });
   renderResult();renderAlignment();ui();
   if(key==='tools')displayVersion();
   status(!config?'请先打开新版 SoloSub，再到「设置 → PR 插件与更新」检查连接。':key==='import'&&!result?'导入已有 SRT 不会调用模型。':'');
 }
 function action(fn){
   return async function(){
     if(busy)return;
     generation++;busy=true;ui();
     try{await fn();}catch(error){
       if(error.resumable){
         el('run').textContent='继续生成';
         status(error.message+'\n确认重试时请保持音轨、范围和提示词不变。','fail');
       }else status(error.message||String(error),error.emptyTrack?'empty':'fail');
     }
     finally{busy=false;el('cancel').hidden=true;meter.hidden=true;activeModels([]);ui();}
   };
 }
 function call(op,args){
   var methods=['current','mixdown','place','fontFrame','insertOverlay'];
   if(!host||methods.indexOf(op)<0)return Promise.reject(Error('请从 Premiere 的扩展菜单打开面板。'));
   var params=(args||[]).map(function(value){
     return '"'+encodeURIComponent(String(value)).replace(/'/g,'%27')+'"';
   });
   return new Promise(function(resolve,reject){
     host.evalScript('$._soloSub.'+op+'('+params.join(',')+')',function(out){
       try{
         var fields=String(out||'').split('|').map(decodeURIComponent);
         if(!fields[0]||fields[0]==='undefined'||/EvalScript error/i.test(fields[0]))throw Error('PR 未加载脚本。请重启 PR 后打开面板。');
         if(fields[0]==='error')throw Error(fields[1]);
         resolve(fields);
       }catch(error){reject(error);}
     });
   });
 }
 function locationPath(key){
   var value=host.getSystemPath(key);
   if(/^file:/i.test(value)){
     var url=req('url');
     if(url.fileURLToPath)return url.fileURLToPath(value);
     value=decodeURI(value).replace(/^file:\/\/\//,(req('process')||{}).platform==='darwin'?'/':'');
   }
   return path.normalize(value);
 }
 function displayVersion(){
   var label=el('panelVersion');
   if(!label||!extension)return;
   var valid=/^\d{1,6}\.\d{1,6}\.\d{1,6}$/;
   try{
     var xml=fs.readFileSync(path.join(extension,'CSXS','manifest.xml'),'utf8');
     var manifest=new DOMParser().parseFromString(xml,'application/xml').documentElement;
     var own=manifest.getAttribute('ExtensionBundleVersion');
     if(manifest.getAttribute('ExtensionBundleId')!=='studio.solosub.premiere'||!valid.test(own))return;
     label.textContent='v'+own;
     label.removeAttribute('data-update');
     if(!config||!config.managed)return;
     var descriptor=config.mac?'solosub-desktop.json':'solosub-bundle.json';
     var app=JSON.parse(fs.readFileSync(path.join(config.home,descriptor),'utf8').replace(/^\uFEFF/,''));
     if(valid.test(app.version)&&app.version!==own){
       label.textContent='v'+own+' · 待同步';
       label.setAttribute('data-update','');
     }
   }catch(ignore){/* The installed manifest is the only authority for the panel version. */}
 }
 function loadConfig(){
   fs=req('fs');path=req('path');child=req('child_process');
   extension=locationPath('extension');
   var pointer=path.join(extension,'local.json');
   var managed=!fs.existsSync(pointer);
   var mac=(req('process')||{}).platform==='darwin';
   if(managed)pointer=mac?path.join(req('os').homedir(),'Library','Application Support','SoloSub','premiere.json'):path.join(req('process').env.LOCALAPPDATA,'solosub','premiere.json');
   var value=JSON.parse(fs.readFileSync(pointer,'utf8').replace(/^\uFEFF/,''));
   if(managed&&(!value.opted_in||value.id!=='studio.solosub.premiere'))throw Error('请在 solosub 的「设置 → PR 插件与更新」启用 PR 插件。');
   value.managed=managed;value.mac=mac;
   if(!path.isAbsolute(value.home)||!fs.existsSync(path.join(value.home,'solosub',managed&&!mac?'premiere.pyc':'premiere.py')))throw Error('请重新安装 solosub 面板。');
   return value;
 }
 function pythonPath(){
   if(config.mac)return config.managed?path.resolve(config.home,'../python/bin/python3.12'):path.join(config.home,'.venv','bin','python3');
   return config.managed?path.join(config.home,'runtime','python.exe'):path.join(config.home,'.venv','Scripts','python.exe');
 }
 // null = respect the current Premiere mix. [] = choose again, never fall back to the mix.
 var selected=null;
 function audioLabel(){
   if(selected===null)return '当前混音';
   return selected.length?selected.map(function(n){return 'A'+(n+1);}).join(' + '):'请选择音轨';
 }
 function updateAudio(){
   var label=audioLabel();
   el('audioLabel').textContent=el('audioLabel').title=label;
   el('mix').setAttribute('aria-pressed',String(selected===null));
   el('audioHint').textContent=!sequence?'激活序列后会自动连接。':
    !sequence.canPick?'当前序列无法单独选轨，可使用 PR 当前混音。':
    selected===null?'沿用 PR 静音与独奏设置。勾选音轨可单独处理。':
    !selected.length?'请勾选音轨或点「使用当前混音」。':
    selected.every(function(i){return sequence.tracks[i].empty;})?'选中的音轨暂无片段，录音完成后会自动更新。':
    '请先关闭独奏 S。导出时仅开启所选音轨，随后恢复原静音状态。';
   el('trackList').querySelectorAll('input').forEach(function(box){
     box.checked=selected!==null && selected.indexOf(Number(box.value))!==-1;
   });
   ui();
 }
 function parseTracks(data){
   var tracks=[],step=(data[9]||'').indexOf('audio2|')===0?4:3;
   for(var k=11;k+step<=data.length;k+=step){
     var name=data[k],id=step===4?data[k+3]:'';
     // Never assume that the item at the old index is still the chosen track.
     var ref=id!==''?['id',id]:['slot',tracks.length,data.length];
     tracks.push({ref:JSON.stringify([ref,name]),name:name,muted:data[k+1]==='1',empty:Number(data[k+2])===0});
   }
   return tracks;
 }
 function selectedTracks(){
   return selected===null?null:selected.map(function(i){return sequence.tracks[i].ref;});
 }
 function renderAudio(wanted){
   var list=el('trackList'),scroll=list.scrollTop,tracks=sequence.tracks;
   list.textContent='';
   selected=null;
   if(wanted!==null){
     var refs=tracks.map(function(t){return t.ref;});
     selected=wanted.map(function(key){return refs.indexOf(key);});
     if(!sequence.canPick||selected.some(function(i){return i<0||refs.lastIndexOf(refs[i])!==i;}))selected=[];
   }
   el('audioOptions').hidden=!sequence.canPick && selected===null;
   if(sequence.canPick){
     tracks.forEach(function(track,i){
       var row=document.createElement('label'),box=document.createElement('input');
       box.type='checkbox';box.value=String(i);box.dataset.empty=track.empty?'1':'0';
       var index=document.createElement('b'),title=document.createElement('span'),state=document.createElement('small');
       index.textContent='A'+(i+1);
       title.textContent=title.title=track.name||'音频 '+(i+1);
       state.textContent=track.empty?'空轨':track.muted?'已静音':'';
       row.append(box,index,title,state);list.appendChild(row);
     });
   }
   list.scrollTop=scroll;
   updateAudio();
   if(selected!==null&&!selected.length)el('audio').open=true;
 }
 el('mix').onclick=function(){selected=null;updateAudio();};
 el('range').onchange=function(){
   renderAlignment();
   el('audioOnly').textContent='仅导出 WAV · '+(el('range').value==='range'?'入点到出点':'整条序列');
 };
 el('trackList').onchange=function(){
   selected=Array.from(el('trackList').querySelectorAll('input:checked'),function(box){return Number(box.value);});
   updateAudio();
 };
 // Keep input, chosen files and generated results scoped to the project + sequence.
 function saveForm(){
   if(!sequence)return;
   forms[editing]={
     settings:preferences(),kind:el('kind').value,project:el('project').value,video:el('videoProxy').checked,
     name:sequence.name,title:el('title').value,prompt:el('prompt').value,draft:el('draft').value,
     lane:el('lane').value,range:el('range').value,web:el('web').checked,clock:el('cloudClock').checked,
     wanted:selectedTracks(),placement:el('placement').value,
     alignDraft:alignDraft,aligned:aligned,
      source:source,filename:el('filename').textContent,meta:el('meta').textContent,
     result:result,audioFolder:audioFolder,audioButton:el('openAudio').textContent,
     resume:el('run').textContent==='继续生成'
   };
 }
 function loadForm(saved){
   var name=sequence?sequence.name:'';
   restorePrefs(saved.settings);
   el('kind').value=saved.kind||'自动判断';el('project').value=saved.project||'';
   el('videoProxy').checked=!!saved.video;
   el('title').value=saved.title===undefined||saved.title===saved.name?name:saved.title;
   el('prompt').value=saved.prompt||'';el('draft').value=saved.draft||'';count();
   el('lane').value=saved.lane||el('lane').value;el('range').value=saved.range||'all';el('range').onchange();
   el('web').checked=saved.web!==false;if(saved.clock!==undefined)el('cloudClock').checked=!!saved.clock;
   el('placement').value=sequence&&!sequence.auto?'bin':saved.placement||'start';
   el('placement').onchange();
   source=saved.source;result=saved.result;audioFolder=saved.audioFolder;
   alignDraft=saved.alignDraft||null;aligned=saved.aligned||null;renderAlignment();
   el('filename').textContent=saved.filename||'选择字幕文件';el('filename').title=source||'';
   el('meta').textContent=saved.meta||'支持 solosub 导出的 UTF-8 单行或双行 SRT。';
   renderResult();updateOptions();
   el('openAudio').textContent=saved.audioButton||'打开音频目录';el('openAudio').title=audioFolder||'';
   el('run').textContent=saved.resume?'继续生成':sequence&&!sequence.auto?'生成并导入项目面板':'生成并新建字幕轨';
 }
 function syncSequence(data,manual){
   if(data[0]==='idle'){
     if(!sequence&&el('seq').dataset.idle&&!manual)return;
     saveForm();editing='';sequence=null;selected=null;loadForm({});
     el('host').textContent='PR '+data[1];
     el('dot').classList.remove('ready');el('duration').textContent='';
     el('seq').dataset.idle='1';el('seq').textContent='请打开或激活一个序列';el('seq').title='';
     el('trackList').textContent='';el('audioOptions').hidden=true;updateAudio();
     el('range').options[1].textContent='仅入点到出点';
     status('激活时间线后会自动连接。');
     return;
   }
   if(data[0]!=='sequence')throw Error('读取当前序列失败。');
   var signature=JSON.stringify(data),id=data[8]||data[1];
   if(sequence&&sequence.signature===signature){
     if(manual)status('当前序列已同步。');
     return;
   }
   var switching=editing!==id,prev=sequence;
   if(switching)saveForm();
   var saved=forms[id]||{};
   var wanted=switching?(saved.wanted||null):selectedTracks();
   var tracks=parseTracks(data);
   sequence={key:data[1],name:data[2],seconds:Number(data[3]),auto:data[5]==='track',
     roster:data[9],canPick:data[10]==='1',tracks:tracks,signature:signature};
   if(data[6]&&data[7])sequence.range=[Number(data[6]),Number(data[7])];
   editing=id;
   if(switching)loadForm(saved);
   else if(prev.name!==sequence.name&&el('title').value===prev.name)el('title').value=sequence.name;
   el('range').options[1].textContent=sequence.range?'仅入点到出点 · '+time(sequence.range[0])+' – '+time(sequence.range[1]):'仅入点到出点 · 请标记 I、O';
   el('host').textContent='PR '+data[4];
   delete el('seq').dataset.idle;
   el('seq').textContent=el('seq').title=sequence.name;
   el('duration').textContent=Number.isFinite(sequence.seconds)?time(sequence.seconds):'';
   el('dot').classList.add('ready');
   if(switching||prev.canPick!==sequence.canPick||JSON.stringify(prev.tracks)!==JSON.stringify(tracks)){
     renderAudio(wanted);
   }
   if(!sequence.roster){status('请保存工程并重启 PR，以加载新版选轨脚本。','fail');return;}
   if(wanted&&wanted.length&&!selected.length){
     status('选中的音轨已更改或移除，请重新选择。不会自动改用混音。','warning');return;
   }
   if(!switching&&el('status').dataset.tone==='empty'&&!waitingForClip()){
     status('音频片段已就绪，可以生成字幕。','ok');return;
   }
   if(switching||manual){
     status(!el('make').hidden?'已同步序列。当前音频来源为'+audioLabel()+'。':
       sequence.auto?'序列已连接。选择 SRT 即可测试导入。':'此版本请先导入项目，再把 SRT 拖到时间线。');
   }
 }
 var syncing=false,generation=0,disposed=false;
 async function watchSequence(){
   // Poll only lightweight header/track metadata. A slow host must never
   // accumulate callbacks or overwrite a later explicit read.
   if(disposed||busy||syncing||!host||document.visibilityState==='hidden')return;
   var stamp=generation;
   syncing=true;
   try{
     var data=await call('current');
     if(!disposed&&!busy&&generation===stamp)syncSequence(data,false);
   }catch(ignore){
     // Premiere can be temporarily unavailable while switching projects.
     // Keep the form intact. All writes require a successful fresh read.
   }finally{syncing=false;}
 }
 async function refresh(){syncSequence(await call('current'),true);}
 function waitingForClip(){
   if(!sequence.seconds)return true;
   if(selected!==null)return selected.length>0&&selected.every(function(i){return sequence.tracks[i].empty;});
   return sequence.tracks.length>0&&sequence.tracks.every(function(t){return t.empty;});
 }
 async function beforeWrite(audio){
   var expected=editing;
   for(var i=0;i<=5;i++){
     if(i){
       status('等待 PR 把录音放入时间线…');
       await new Promise(function(resolve){setTimeout(resolve,300);});
     }
     syncSequence(await call('current'),false);
     if(!sequence)throw Error('请先打开并激活序列，面板会自动连接。');
     if(expected!==editing)throw Error('已切换到新序列，请确认当前素材后重新点击。');
     if(!audio||!waitingForClip())return;
   }
   var empty=Error('当前音轨还没有片段。录音放入时间线后会自动更新。');
   empty.emptyTrack=true;throw empty;
 }
 function select(info){
   var filename=info.path;
   if(!/\.srt$/i.test(filename)||!(info.count>0))throw Error('请重新选择有效的 SRT。');
   source=filename;el('filename').textContent=filename.split(/[\\/]/).pop();
   el('filename').title=filename;el('meta').textContent=info.count+' 条字幕'+(info.end?'  ·  结束于 '+time(info.end):'');ui();
 }
 async function place(key,file,mode,bounds){
   var args=[key,file,mode].concat(bounds||['','']);
   var answer=await call('place',args);
   for(var n=0;answer[0]==='pending'&&n<12;n++){
     status('字幕已生成，等待 PR 完成导入…');
     await new Promise(function(resolve){setTimeout(resolve,250);});
     answer=await call('place',args.concat('wait'));
   }
   if(answer[0]==='pending')return 'PR 仍在读取 SRT，请检查项目面板，避免重复导入。';
   if(answer[0]!=='track'&&answer[0]!=='bin')throw Error('PR 未确认导入结果，请查看项目面板。');
   return answer[1];
 }
 var closePicker;
 function localTask(args,request,picking,tool,publish){
   return new Promise(function(resolve,reject){
     var python=pythonPath();
     if(!fs.existsSync(python))throw Error(config.managed?'请重新运行 solosub 安装包修复本机运行环境。':'请先在 solosub 目录运行 Setup.cmd。');
     var env=Object.assign({},req('process').env,{PYTHONUTF8:'1',OPENBLAS_NUM_THREADS:'1'});
     Object.keys(env).forEach(function(key){
       if(/^PYTHON(HOME|PATH)$/i.test(key)||((picking||args[0]==='--align-only')&&/KEY|TOKEN|SECRET|PASSWORD|QT_PLUGIN_PATH|QT_QPA_PLATFORM/i.test(key)))delete env[key];
     });
     var moduleName=tool?'solosub.premiere_tools':picking?'solosub.premiere_picker':'solosub.premiere';
     if(config.mac&&config.managed)env.QT_PLUGIN_PATH=path.resolve(config.home,'../python/lib/python3.12/site-packages/PySide6/Qt/plugins');
     var worker=child.spawn(python,(config.mac?['-s','-E','-X','utf8']:config.managed?['-X','utf8']:[]).concat(['-B','-u','-m',moduleName],args),
       {cwd:config.home,env:env,shell:false,windowsHide:true,stdio:['pipe','pipe','ignore']});
     var buffer='',answer=null,finished=false,timer;
     function finish(error,value,kill){
       if(finished)return;
       finished=true;
       if(picking){
         clearTimeout(timer);closePicker=null;el('fileWait').hidden=true;
         if(kill){try{worker.kill();}catch(ignore){}}
       }
       if(error)reject(error);else resolve(value);
     }
     function waitFor(label,ms){
       clearTimeout(timer);
       el('fileProgress').textContent=label;
       timer=setTimeout(function(){finish(Error('文件选择或读取超时，请重试。'),null,true);},ms);
     }
     if(picking){
       closePicker=function(){finish(null,{event:'cancel'},true);};
       el('fileWait').hidden=false;
       waitFor('正在打开文件窗口…',15000);
     }
     worker.on('error',function(){finish(Error('无法启动本机 solosub。'));});
     worker.stdout.setEncoding('utf8');
     worker.stdout.on('data',function(chunk){
       if(finished)return;
       buffer+=chunk;var lines=buffer.split('\n');buffer=lines.pop();
       lines.forEach(function(line){
         var msg;
         try{msg=JSON.parse(line);}catch(ignore){return;}
         if(picking){
           if(msg.event==='picker')waitFor('请在 solosub 窗口选文件',180000);
           if(msg.event==='reading')waitFor('正在检查文件…',20000);
           if(msg.event===args[0]||msg.event==='error'||msg.event==='cancel')answer=msg;
         }else{
           if(msg.event==='progress'){
             var metric=price(msg);
             meter.value=msg.percent;status(msg.percent+'%  '+msg.message+(metric?'  ·  '+metric:''));
             activeModels(msg.models);
             if(msg.returned_model)el("models").title="最近返回 · "+msg.returned_model;
           }
           if(tool&&publish&&msg.event==='sequence_ready')publish(msg);
           if(msg.event===(tool?'tool':'ready')||msg.event==='error')answer=msg;
         }
       });
     });
     worker.on('close',function(code){
       if(finished)return;
       if(code!==0||!answer||answer.event==='error'){
         var reason=picking?'文件窗口未能完成，请重新选择。':args[0]==='--align-only'?'本地对轴未完成。请检查音轨和本地模型。':'本机处理未完成。请打开 solosub 检查环境与密钥。';
         var error=Error(answer&&answer.message||reason);
         error.resumable=!picking&&!!(answer&&answer.resumable);
         finish(error);
       }else finish(null,answer);
     });
     worker.stdin.on('error',function(){});
     worker.stdin.end(picking&&!request?'':JSON.stringify(request),'utf8');
   });
 }
 function cancelFile(){if(closePicker)closePicker();}
 el('cancelPick').onclick=cancelFile;
 window.addEventListener('unload',cancelFile);
 window.addEventListener('keydown',function(e){if(e.key==='Escape'&&closePicker)cancelFile();});
 async function pickFile(kind,existing){
   if(!config)throw Error('找不到本机工作台，请重新运行安装工具。');
   status('文件仅在本机读取。');
   var data=await localTask([kind],existing?{path:existing}:null,true);
   if(data.event==='cancel')status('已取消，原内容保留。');
   return data;
 }
 function count(){el('chars').textContent=el('draft').value.length ? el('draft').value.length+' 字':'选填';}
 promptInput.addEventListener('input',function(){
   var wasOver=promptInput.getAttribute('aria-invalid')==='true';
   if(updatePrompt()!==wasOver)ui();
 });
 el('draft').oninput=count;
 el('tabTools').onclick=function(){show('tools');};
 el('tabImport').onclick=function(){show('import');};
 el('tabAlign').onclick=function(){show('align');watchSequence();};
 el('tabMake').onclick=function(){show('make');watchSequence();};
 el('audio').addEventListener('toggle',function(){if(this.open)watchSequence();});
 el('refresh').onclick=action(refresh);
 el('pick').onclick=action(async function(){
   var data;
   try{data=await pickFile('srt');}
   catch(e){source=null;el('filename').textContent='选择字幕文件';el('filename').title='';el('meta').textContent='';throw e;}
   if(data.event==='srt'){select(data);status('文件检查通过。点击下方按钮导入。');}
 });
 el('draftFile').onclick=action(async function(){
   var data=await pickFile('draft');
   if(data.event==='draft'){el('draft').value=data.text;count();status('已载入本片参考稿。','ok');}
 });
 el('placement').onchange=function(){el('add').textContent=el('placement').value==='bin'?'导入项目面板':'导入当前序列';};
 el('add').onclick=action(async function(){
   if(!source||!sequence)return;
   await beforeWrite();
   var msg=await place(sequence.key,source,el('placement').value);
   source=null;el('filename').textContent='选择其他字幕文件';el('meta').textContent='再次导入请重新选择。';status(msg,'ok');
 });
 async function mixAudio(args,only,section,aligning){
   var video=args[8]==='video';
   var button=el(aligning?'alignRun':only?'audioOnly':'run'),original=button.textContent,begin=Date.now();
   var range=section==='range'?'入出点范围':'整条序列';
   function update(){
     var t=Math.floor((Date.now()-begin)/1000);
     button.textContent=(video?'PR 正在导出参考视频 · ':'PR 正在导出音频 · ')+elapsed(t);
     status(audioLabel()+' · '+range+' · 等待 PR 完成导出，尚未调用模型。');
   }
   meter.removeAttribute('value');meter.hidden=false;update();
   var timer=window.setInterval(update,1000);
   try{
     // Let CEP paint before the synchronous export occupies the host.
     if(window.requestAnimationFrame){
       await new Promise(function(resolve){
         var fallback=setTimeout(resolve,180);
         window.requestAnimationFrame(function(){window.requestAnimationFrame(function(){
           clearTimeout(fallback);resolve();
         });});
       });
     }
     return await call('mixdown',args);
   }finally{
     window.clearInterval(timer);
     button.textContent=original;meter.value=3;
   }
 }
 async function exportAudio(only,aligning){
   await beforeWrite(true);
   var active=sequence;
   if(!active||!config||!active.roster)throw Error('请确认 PR 已载入新版面板。');
   if(selected!==null && (!selected.length||!active.canPick))throw Error('请重新选择音轨。');
   var sourceId=selected===null?'mix':selected.join(',');
   var section=el('range').value;
   if(section==='range'&&!active.range)throw Error('请先在时间线上标出入点 I 和出点 O，面板会自动同步。');
   if(section==='range'&&active.range[0]===0&&Math.abs(active.range[1]-active.seconds)<0.1)
     throw Error('入出点覆盖整条序列。需要全片请选整条序列，需要片段请重新标记。');
   if(!(active.seconds>0))throw Error('尚未读到有效的序列时长，未提交音频。');
   var python=pythonPath();
   if(!only&&!fs.existsSync(python))throw Error(config.managed?'请重新运行 solosub 安装包修复本机运行环境。':'请先运行 Setup.cmd 安装 solosub。');
   var hostDir=locationPath('hostApplication');
   var video=!only&&!aligning&&el('videoProxy').checked;
   var choices=video?['02 - Match Source - Low bitrate.epr','YouTube 720p HD.epr']:['Waveform Audio 48kHz 16-bit.epr'];
   var preset;
   choices.some(function(name){
     var roots=[hostDir,path.dirname(hostDir),config.host||''];
     if(config.mac){
       var appDir=hostDir.split('.app/')[0];
       if(appDir!==hostDir)appDir+='.app';
       [appDir,config.host].filter(Boolean).forEach(function(bundle){
         roots.push(path.join(bundle,'Contents'),path.join(bundle,'Contents','Resources'),path.join(bundle,'Contents','MacOS'));
       });
     }
     preset=roots.map(function(root){
       return path.join(root,'MediaIO','systempresets',video?'4E49434B_48323634':'3F3F3F3F_57415645',name);
     }).find(function(p){return path.isAbsolute(p)&&fs.existsSync(p);});
     return !!preset;
   });
   if(!preset)throw Error(video?'未找到 H.264 预设。可关闭参考画面与视频预览，或在工作台打开视频素材。':'没有找到 WAV 预设。可在工作台直接添加素材。');
   var root=outputRoot();
   fs.mkdirSync(root,{recursive:true});
   var folder=fs.mkdtempSync(path.join(root,aligning?'align-':only?'audio-':'job-'));
   var wav=path.join(folder,video?'sequence.mp4':'sequence.wav');
   var span=active.range||['',''];
   var exported=await mixAudio([active.key,wav,preset,section,span[0],span[1],sourceId,active.roster,video?'video':'wav'],only,section,aligning);
   if(exported[0]!== (video?'video':'wav')||exported[4]!==sourceId)throw Error('无法确认导出音轨，已停止提交。请保存工程并重启 PR。');
   var bounds=[Number(exported[2]),Number(exported[3])];
   if(!(bounds[1]>bounds[0])||bounds[0]<0||!Number.isFinite(bounds[0])||!Number.isFinite(bounds[1]))throw Error('未取得导出范围，请检查时间线。');
   return {folder:folder,wav:wav,bounds:bounds,section:section,active:active};
 }
 function availableDraft(){
   var track=result&&result.tracks&&result.tracks[el('resultLane').value];
   return source||(track&&track.path);
 }
 function renderAlignment(){
   el('alignName').textContent=alignDraft?alignDraft.path.split(/[\\/]/).pop():'选择或拖入 SRT / TXT';
   el('alignName').title=alignDraft?alignDraft.path:'';
   el('alignMeta').textContent=alignDraft?alignDraft.count+' 条 · 点击可更换稿件':'SRT 保留原文和分行，TXT 每个非空行生成一条字幕。';
   el('alignRun').textContent=sequence&&!sequence.auto?'开始对轴并导入项目':'开始对轴并新建字幕轨';
   el('alignHint').textContent=el('range').value==='range'?
     '请选择只对应入出点的稿件。新字幕从入点放置，原字幕轨保留。':
     '忽略旧时间，按所选音轨对轴。另存 SRT，保留原字幕轨。';
   el('alignDone').hidden=!aligned;
   el('alignSummary').textContent=aligned?aligned.count+' 条 · '+path.basename(aligned.path):'';
   el('alignSummary').title=aligned?aligned.path:'';
   var issues=aligned&&aligned.issues||[];
   el('alignIssues').hidden=!issues.length;
   el('alignIssues').textContent=issues.slice(0,3).map(function(issue){
     return time(aligned.bounds[0]+issue.start)+' · 第 '+issue.cue+' 条 · '+issue.reason;
   }).join('\n')+(issues.length>3?'\n共 '+issues.length+' 处建议复听。':'');
   el('alignConfirm').hidden=!(aligned&&aligned.confirm);
   el('alignConfirm').textContent=sequence&&!sequence.auto?'确认后导入项目':'确认后新建字幕轨';
 }
 async function chooseAlignment(file){
   if(!sequence)throw Error('请先激活需要对轴的序列。');
   var expected=editing,info=await pickFile('alignment',file);
   if(info.event==='cancel')return;
   await beforeWrite(false);
   if(expected!==editing)throw Error('序列发生变化，请重新选择稿件。');
   if(!(info.count>0)||!info.digest||!/\.(srt|txt)$/i.test(info.path))throw Error('未能读取原稿，请重试。');
   alignDraft=info;aligned=null;
   show('align');status('已读入稿件。确认音轨和范围，点击开始对轴。','ok');
 }
 el('alignPick').onclick=action(function(){return chooseAlignment();});
 el('alignSelected').onclick=el('alignUse').onclick=action(function(){
   var file=availableDraft();
   if(file)return chooseAlignment(file);
 });
 el('alignOpen').onclick=function(){if(aligned)openFolder(path.dirname(aligned.path));};
 el('alignConfirm').onclick=action(async function(){
   if(!aligned||!aligned.confirm)return;
   var message=await place(aligned.key,aligned.path,aligned.section,aligned.bounds);
   aligned.confirm=false;renderAlignment();status(message,'ok');chime();
 });
 el('alignExport').onclick=action(async function(){
   if(!aligned)return;
   var answer=await localTask(['export'],{source:aligned.path,output_root:outputRoot()},false,true);
   status(answer.saved?'已导出 '+answer.saved:'已返回 PR。');
 });
 el('alignRun').onclick=action(async function(){
   var original=alignDraft;
   if(!original)throw Error('请先选择 SRT 或 TXT。');
   // Always render only the chosen audio, even if the generation tab requested video.
   var clip=await exportAudio(false,true);
   jobDir=clip.folder;
   el('cancel').textContent='取消对轴';el('cancel').hidden=false;
   try{
     status('正在载入本地对轴模型…');
     var answer=await localTask(['--align-only',clip.wav],{
       script:original.path,digest:original.digest,seconds:clip.bounds[1]-clip.bounds[0]
     });
     if(answer.cancelled){status('已取消对轴，未改动原字幕。');return;}
     var sub=answer.srt;
     if(!sub||sub.count!==original.count||!/\.srt$/i.test(sub.path)||
         path.dirname(sub.path).toLowerCase()!==clip.folder.toLowerCase()){
       throw Error('对轴结果不完整，已停止导入。');
     }
     aligned=Object.assign({},sub,{key:clip.active.key,bounds:clip.bounds,
       section:clip.active.auto?clip.section:'bin'});
     renderAlignment();meter.value=100;el('cancel').hidden=true;
     if(disposed||fs.existsSync(path.join(jobDir,'cancel.request'))){
       status('对轴结果已另存，未自动上轨。');return;
     }
     if(sub.issues&&sub.issues.length){
       aligned.confirm=true;renderAlignment();
       status('已另存 SRT，有 '+sub.issues.length+' 处需要复听。确认前不会自动导入。','warning');return;
     }
     var message=await place(clip.active.key,sub.path,aligned.section,clip.bounds);
     status('本地对轴完成 · '+sub.count+' 条 · '+message,'ok');chime();
   }finally{
     jobDir=null;el('cancel').textContent='停止后续请求';
     // This unique scratch WAV was rendered for alignment, never for a saved review project.
     try{fs.unlinkSync(clip.wav);}catch(ignore){}
   }
 });
 el('audioOnly').onclick=action(async function(){
   audioFolder=null;
   var clip=await exportAudio(true);
   audioFolder=clip.folder;
   el('openAudio').title=audioFolder;
   el('openAudio').textContent='打开音频目录 · '+audioLabel();
   status(audioLabel()+' 已保存为 sequence.wav，仅本地导出，未调用模型。','ok');
 });
 el('run').onclick=action(async function(){
   checkPrompt();
   el('run').textContent=sequence&&sequence.auto?'生成并新建字幕轨':'生成并导入项目面板';
   var clip=await exportAudio(false);
   var active=clip.active,section=clip.section,bounds=clip.bounds,wav=clip.wav;
   jobDir=clip.folder;
   status('音频导出完成，正在检查音轨并载入本地进度。');
   el('cancel').hidden=false;
   var made=await localTask([wav],Object.assign(payload(),{seconds:bounds[1]-bounds[0]}));
   made.lane=made.tracks[el('lane').value]?el('lane').value:'dual';made.title=el('title').value||active.name;made.media=wav;
   result=made;result.start=bounds[0];el('cancel').hidden=true;meter.value=100;
   var variant=result.tracks[result.lane];
   if(!variant)throw Error('未能取得所选排版，请检查输出目录。');
   select(variant);renderResult();
   if(fs.existsSync(path.join(jobDir,'cancel.request'))){status('字幕已保存，未自动导入。');return;}
   var finish=await place(active.key,variant.path,active.auto?section:'bin',bounds);
   var note=made.reference?' · 稿件匹配 '+made.reference.matched+'/'+made.reference.total+' 段':'';
   if(made.resumed)note+=' · 复用 '+made.resumed+' 个已完成请求';
   if(made.alerts)note+=' · '+made.alerts+' 条提示，详见用量与验收';
   source=null;el('filename').textContent='选择字幕文件';el('meta').textContent='可从输出目录再次选择。';
   if(made.api_warning)note+='\n'+made.api_warning;
   show('import');chime();
   status(variant.count+' 条 · '+finish+note,made.api_warning?'warning':'ok');
 });
 el('cancel').onclick=function(){
   if(!busy||!jobDir)return;
   try{fs.writeFileSync(path.join(jobDir,'cancel.request'),'');status('已请求停止，等待当前步骤结束。');}
   catch(e){status('未能提交停止请求。','fail');}
 };
 el('use').onclick=action(async function(){
   var choice=result.tracks[el('resultLane').value];
   if(!choice)throw Error('当前结果没有该排版。');
   show('import');select(choice);
   el('placement').value=sequence&&!sequence.auto?'bin':result.start>0?'in':'start';el('placement').onchange();
   status('已选用上次生成的 '+choice.count+' 条字幕。'+(result.start>0?' 原入点为 '+result.start.toFixed(3)+' 秒，请确认位置。':''));
 });
 function openFolder(folder){
   if(folder&&fs.existsSync(folder)){
     var utility=config&&config.mac?'/usr/bin/open':path.join(req('process').env.SystemRoot,'explorer.exe');
     child.execFile(utility,[folder],{windowsHide:true},function(){});
   }else status('输出目录已移动或删除。','fail');
 }
 el('open').onclick=function(){if(result)openFolder(result.folder);};
 el('openAudio').onclick=function(){openFolder(audioFolder);};
 applyTheme();
 try{
   if(host&&host.addEventListener)host.addEventListener('com.adobe.csxs.events.ThemeColorChanged',applyTheme);
 }catch(unsupported){/* Earlier hosts can still use their initial theme. */}
 try{config=loadConfig();}catch(ignore){config=null;}
 displayVersion();
 readDefaults();ui();el('refresh').onclick();
 var poll=window.setInterval(watchSequence,1200);
 window.addEventListener('focus',watchSequence);
 document.addEventListener('visibilitychange',watchSequence);
 document.documentElement.addEventListener('mouseenter',watchSequence);
 window.addEventListener('unload',function(){
   disposed=true;generation++;window.clearInterval(poll);
   window.removeEventListener('focus',watchSequence);
   document.removeEventListener('visibilitychange',watchSequence);
   document.documentElement.removeEventListener('mouseenter',watchSequence);
 });
}());
