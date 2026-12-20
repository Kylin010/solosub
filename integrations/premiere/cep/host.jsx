// ES3 host code. Decode data arguments only, never executable panel input.
$._soloSub = (function () {
    var sent = null, pending = null;
    function reply() {
        var fields = [], i;
        for (i = 0; i < arguments.length; i++) {
            fields.push(encodeURIComponent(String(arguments[i])));
        }
        return fields.join("|");
    }
    function fail(error) { return reply("error", error.message || error); }
    function active() {
        if (!app.project || !app.project.activeSequence) {
            throw Error("请先打开一个项目，并在时间线激活序列。");
        }
        return app.project.activeSequence;
    }
    function sequenceKey(s) {
        return [app.project.documentID || app.project.path || app.project.name, s.sequenceID || s.id].join("\n");
    }
    function identity(s) {
        return [sequenceKey(s), s.name, String(seconds(s))].join("\n");
    }
    function audioEdit(s) {
        // This snapshot never leaves the scripting engine. Moving the player
        // is harmless, but a trim with the same total duration is not.
        var tracks=s.audioTracks, items=[], i, j, track, clip;
        if (!tracks) { return ""; }
        for (i=0;i<tracks.numTracks;i++) {
            track=tracks[i]; items.push("track",i,track.clips.numItems);
            if (track.isMuted) { items.push(track.isMuted()); }
            for (j=0;j<track.clips.numItems;j++) {
                clip=track.clips[j];
                items.push(clip.nodeId,clip.start.ticks,clip.end.ticks,clip.inPoint.ticks,clip.outPoint.ticks);
            }
        }
        return items.join("|");
    }
    function seconds(s) {
        return s.end && typeof s.end.seconds!=="undefined" ? Number(s.end.seconds) : Number(s.end)/254016000000;
    }
    function mark(s,side) {
        var get=side==="in" ? "getInPoint" : "getOutPoint";
        if (s[get+"AsTime"]) {
            var value=s[get+"AsTime"]();
            if (value && typeof value.seconds!=="undefined") { return Number(value.seconds); }
        }
        if (!s[get]) { return NaN; }
        var raw=s[get]();
        return raw===undefined || raw===null || raw==="" ? NaN : Number(raw);
    }
    function region(s) {
        var a=mark(s,"in"),b=mark(s,"out");
        if (!isFinite(a) || !isFinite(b) || a<0 || b<=a || b>seconds(s)+0.1) {
            throw Error("请在时间线按 I 和 O 标出有效范围。");
        }
        return [a,b];
    }
    function muted(track) {
        if (track.isMuted) {
            var value=track.isMuted();
            if (value===true || value===1 || value==="1") { return 1; }
            if (value===false || value===0 || value==="0") { return 0; }
        }
        throw Error("本版 PR 无法确认音轨静音状态。");
    }
    function roster(s) {
        var tracks=s.audioTracks, n=tracks ? tracks.numTracks : 0, i, t, m;
        var key=["audio2",n], fields=[], available=n>0;
        for (i=0;i<n;i++) {
            t=tracks[i];
            key.push(i,t.id,encodeURIComponent(t.name || ""),t.clips.numItems);
            try { m=muted(t); } catch (ignore) { m=""; }
            if (!t.setMute || m==="") { available=false; }
            // The export guard includes the clip count. Keep track identity
            // separate so recording another clip need not reset a selection.
            fields.push(t.name || "",m,t.clips.numItems,t.id==null ? "" : t.id);
        }
        return {key:key.join("|"),fields:fields,available:available};
    }
    function intersects(track,bounds) {
        var j,clip;
        for (j=0;j<track.clips.numItems;j++) {
            clip=track.clips[j];
            if (!clip.disabled && Number(clip.start.seconds)<bounds[1] && Number(clip.end.seconds)>bounds[0]) {
                return true;
            }
        }
        return false;
    }
    function restore(tracks,before) {
        var i,failed=[];
        for (i=before.length-1;i>=0;i--) {
            try {
                if (muted(tracks[i])===before[i]) { continue; }
            } catch (unreadable) {}
            try { tracks[i].setMute(before[i]); } catch (ignored) {}
        }
        for (i=0;i<before.length;i++) {
            try { if (muted(tracks[i])===before[i]) { continue; } } catch (ignoredAgain) {}
            failed.push("A"+(i+1)+(before[i] ? " 原静音" : " 原开启"));
        }
        if (failed.length) {
            throw Error("未提交音频。请在 PR 检查静音状态，"+failed.join("、")+"。");
        }
    }
    function render(s,output,preset,partial,bounds,source,expected) {
        var tracks=s.audioTracks, info=roster(s), before=[], wanted=[], i, ids, k, hasClip=false;
        if (source==="mix") {
            return s.exportAsMediaDirect(output.fsName,preset.fsName,partial ? 1 : 0);
        }
        if (!info.available || info.key!==expected) {
            throw Error("导出前音轨发生变化，未提交音频。请确认音轨后再试。");
        }
        if (!/^(0|[1-9]\d*)(,(0|[1-9]\d*))*$/.test(source)) { throw Error("请重新选择音轨。"); }
        ids=source.split(",");
        for (i=0;i<tracks.numTracks;i++) {
            before[i]=muted(tracks[i]);
            wanted[i]=1;
        }
        for (i=0;i<ids.length;i++) {
            k=Number(ids[i]);
            if (k>=before.length || wanted[k]===0) { throw Error("音轨选择无效，请重新选择。"); }
            if (intersects(tracks[k],bounds)) { hasClip=true; }
            wanted[k]=0;
        }
        if (!hasClip) { throw Error("所选音轨在此范围内没有可用片段，请检查音轨或入出点。"); }
        try {
            // Silence excluded tracks first. Verify the actual mute flags
            // before rendering, regardless of setMute's host return value.
            for (k=1;k>=0;k--) {
                for (i=0;i<before.length;i++) {
                    if (wanted[i]===k && before[i]!==k) { tracks[i].setMute(k); }
                }
            }
            for (i=0;i<before.length;i++) {
                if (muted(tracks[i])!==wanted[i]) {
                    throw Error("无法切换 A"+(i+1)+" 的静音状态，已停止导出。");
                }
            }
            return s.exportAsMediaDirect(output.fsName,preset.fsName,partial ? 1 : 0);
        } finally {
            restore(tracks,before);
        }
    }
    function current() {
        try {
            if (!app.project || !app.project.activeSequence) { return reply("idle",app.version); }
            var s=active();
            var span=["",""];
            try { span=region(s); } catch (ignored) {}
            var info=roster(s);
            var fields=["sequence",identity(s),s.name,seconds(s),app.version,s.createCaptionTrack ? "track" : "bin",
                span[0],span[1],sequenceKey(s),info.key,info.available ? "1" : "0"];
            return reply.apply(null,fields.concat(info.fields));
        } catch (e) { return fail(e); }
    }
    function checked(key) {
        var s = active();
        if (identity(s) !== decodeURIComponent(key)) {
            throw Error("序列已切换或时长有变化。未自动导入，请回到原序列后再操作。");
        }
        return s;
    }
    function mixdown(key, dest, preset, portion, expectedStart, expectedEnd, encodedSource, encodedRoster, mediaKind) {
        sent=null;
        try {
            var s = checked(key), output = new File(decodeURIComponent(dest));
            var p = new File(decodeURIComponent(preset));
            var video=mediaKind==="video";
            if (output.exists || !(video?/\.mp4$/i:/\.wav$/i).test(output.fsName) || !p.exists || !/\.epr$/i.test(p.fsName)) {
                throw Error("请检查可写输出目录和 Premiere 的导出预设。");
            }
            if (!s.exportAsMediaDirect) { throw Error("本版 PR 不支持直接导出序列声音。可在 SoloSub 制作 SRT 后导入。"); }
            var partial=portion==="range", bounds=partial ? region(s) : [0,seconds(s)];
            if (partial && (bounds[0]!==Number(expectedStart) || bounds[1]!==Number(expectedEnd))) {
                throw Error("导出前入出点发生变化，未提交音频。请确认范围后再生成。");
            }
            var snapshot=audioEdit(s);
            var source=encodedSource===undefined ? "mix" : decodeURIComponent(encodedSource);
            var ok=render(s,output,p,partial,bounds,source,decodeURIComponent(encodedRoster || ""));
            if (identity(active())!==decodeURIComponent(key) || audioEdit(s)!==snapshot) {
                throw Error("导出期间序列或音轨已变化。未提交音频，请确认后再试。");
            }
            output=new File(output.fsName);
            if (ok===false || !output.exists || output.length < 44) {
                throw Error("序列声音没有成功导出。请检查音轨、预设和磁盘空间。");
            }
            sent={key:key,edit:snapshot};
            return reply(video?"video":"wav",output.fsName,bounds[0],bounds[1],source);
        } catch (e) { return fail(e); }
    }
    function samePath(a, b) {
        if (!a || !b) { return false; }
        var x=new File(a).fsName, y=new File(b).fsName;
        return Folder.fs==="Windows" ? x.toLowerCase()===y.toLowerCase() : x===y;
    }
    function findSource(root, src) {
        var hits;
        try {
            hits=root.findItemsMatchingMediaPath(src,true);
            if (hits && hits[0]) { return hits[0]; }
        } catch (e) {}
        return null;
    }
    function place(key, encoded, where, expectedStart, expectedEnd, retry) {
        var imported=false;
        try {
            var s=checked(key), f=new File(decodeURIComponent(encoded));
            if (retry==="wait") {
                if (!pending || pending.key!==key || pending.file!==encoded || pending.where!==where) {
                    throw Error("字幕导入状态已改变，请检查项目面板。");
                }
            } else { pending=null; }
            if ((where==="range" || where==="all") &&
                (!sent || sent.key!==key || sent.edit!==audioEdit(s))) {
                throw Error("音频剪辑已发生变化。已保留字幕，未自动导入。");
            }
            if (!/\.srt$/i.test(f.fsName) || !f.exists || !f.length) {
                throw Error("所选 SRT 不存在或内容为空。");
            }
            var position = where==="playhead" ? Number(s.getPlayerPosition().seconds) : 0;
            if (where==="in") {
                position=mark(s,"in");
            } else if (where==="range") {
                var span=region(s);
                if (span[0]!==Number(expectedStart) || span[1]!==Number(expectedEnd)) {
                    throw Error("生成期间入出点已改变。已保留字幕，未自动导入。");
                }
                position=span[0];
            }
            if (!isFinite(position) || position < 0 || (seconds(s)>0 && position>=seconds(s) && where!=="bin")) {
                throw Error("请将播放头放在序列范围内。");
            }
            var root=app.project.rootItem, bin=app.project.getInsertionBin ? app.project.getInsertionBin() || root : root;
            var item=findSource(root,f.fsName), count=bin.children.numItems;
            if (pending) {
                bin=pending.bin;
                count=pending.count;
                position=pending.at;
                imported=true;
            } else if (!item) {
                if (!app.project.importFiles([f.fsName],true,bin,false)) {
                    throw Error("PR 未接受这份字幕，请确认文件编码和时间码。");
                }
                imported=true;
                item=findSource(root,f.fsName);
            }
            if (!item) {
                for (var i=count; !item && i<bin.children.numItems; i++) {
                    var added=bin.children[i];
                    try {
                        if (samePath(added.getMediaPath(),f.fsName)) { item=added; }
                    } catch (ignore) {}
                    if (!item && bin.children.numItems===count+1 && added.name===f.displayName) { item=added; }
                }
            }
            imported=true;
            if (where==="bin") { return reply("bin","字幕已在项目面板中，可拖到时间线。"); }
            if (!s.createCaptionTrack) {
                return reply("bin","字幕已在项目面板中，本次未自动建轨。请拖到序列中的素材起点。");
            }
            if (!item) {
                pending={key:key,file:encoded,where:where,bin:bin,at:position,count:count};
                return reply("pending","PR 正在载入 SRT…");
            }
            pending=null;
            checked(key);
            var created=s.createCaptionTrack(item, position);
            if (created===true || created===1) {
                return reply("track","已在当前序列新建字幕轨。",position);
            }
            return reply("bin","PR 未确认建轨。请先查看时间线，若没有新轨，从项目面板拖入 SRT。");
        } catch (e) {
            if (imported) { return reply("bin","字幕已导入，建轨结果未确认。请检查时间线和项目面板。"); }
            return fail(e);
        }
    }
    var fontJob=null, fontSerial=0;
    function frameSpec(s) {
        var cfg=s.getSettings ? s.getSettings() : {};
        var w=Number(cfg.videoFrameWidth||s.frameSizeHorizontal);
        var h=Number(cfg.videoFrameHeight||s.frameSizeVertical);
        var ticks=Number(s.timebase||(cfg.videoFrameRate&&cfg.videoFrameRate.ticks));
        if(!(w>0&&h>0&&ticks>0)) throw Error("请先确认当前序列的分辨率和帧率。");
        return [w,h,ticks];
    }
    function fontFrame(key,where,offset) {
        try {
            var s=checked(key), dims=frameSpec(s);
            var pos=where==="job"?Number(offset):0;
            if(where==="playhead") pos=Number(s.getPlayerPosition().seconds);
            if(where==="in") pos=mark(s,"in");
            if(!isFinite(pos)||pos<0) throw Error("请先确认字幕的起始位置。");
            fontJob={key:key,ticket:String(++fontSerial),dims:dims.join("|"),edit:audioEdit(s),
                pos:pos,ticks:dims[2],bin:where==="bin"};
            return reply("frame",dims[0],dims[1],dims[2],fontJob.ticket);
        }catch(e) {return fail(e);}
    }
    function insertOverlay(key,ticket,encoded,frames,origin) {
        var imported=false;
        try {
            var job=fontJob, s=checked(key);
            if(!job||job.key!==key||job.ticket!==ticket||job.dims!==frameSpec(s).join("|")||job.edit!==audioEdit(s))
                throw Error("序列已改变。透明字幕层保存在输出目录，未自动导入。");
            fontJob=null;
            var f=new File(decodeURIComponent(encoded)), n=Number(frames);
            if(!/\.mov$/i.test(f.fsName)||!f.exists||!f.length||!(n>0)||!isFinite(n))
                throw Error("未找到有效的透明字幕层。");
            var root=app.project.rootItem, bin=app.project.getInsertionBin ? app.project.getInsertionBin()||root : root;
            if(!app.project.importFiles([f.fsName],true,bin,false))
                throw Error("PR 未接受此 MOV。可改用 ProRes 4444，或从透明字幕目录手动导入。");
            imported=true;
            var fallback="透明字幕已导入项目面板。请拖到空视频轨，隐藏原字幕轨以免重叠。";
            var tracks=s.videoTracks, top=tracks?tracks.numTracks-1:-1;
            var item=findSource(root,f.fsName);
            var start=origin==="same"?job.pos:0;
            if(job.bin||!item||top<0||!s.overwriteClip||start+n*job.ticks/254016000000>seconds(s)+.05)
                return reply("bin",fallback);
            s=checked(key);
            var track=s.videoTracks[top];
            if(!track||!track.clips||track.clips.numItems!==0||
               (track.isLocked&&track.isLocked())||(track.isMuted&&track.isMuted()))
                return reply("bin",fallback);
            // MOV contains video only. Never place over any existing video clip.
            s.overwriteClip(item,String(start),top,0);
            if(track.clips.numItems===1){
                var added=track.clips[0];
                if(added&&added.projectItem&&samePath(added.projectItem.getMediaPath(),f.fsName))
                    return reply("layer","透明字幕已放到 V"+(top+1)+"。如有重影，请隐藏原字幕轨。");
            }
            return reply("bin","透明字幕已导入。请先检查时间线，避免重复放置。");
        }catch(e) {
            if(imported) return reply("bin","透明字幕已导入项目。请检查时间线，必要时拖到空视频轨。");
            return fail(e);
        }
    }
    return {current:current,mixdown:mixdown,place:place,fontFrame:fontFrame,insertOverlay:insertOverlay};
}());
