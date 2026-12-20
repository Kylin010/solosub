(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const videos = JSON.parse($('data').textContent);
  const audio = $('audio'), editor = $('text'), slider = $('seek');
  const keyPrefix = 'zh-subtitle-desk:v1:';
  let video, selected = -1, active = -1, rows = [], visible = [];
  let query = '', seqFilter = null, onlyPending = false, follow = true;
  let priorityOnly = false;
  let skim = null;
  let position = 0, total = 0, queued = null, bound = null;
  let playToken = 0, frame = 0, noticeTimer = 0, composing = false;
  let searchPattern = null;
  const countChars = text => Array.from(text.replace(/\s/g, '')).length;
  const two = n => String(n).padStart(2, '0');
  const clamp = (n, lo, hi) => Math.min(Math.max(n, lo), hi);
  const problem = t => !t.trim() ? '字幕不能为空' : /(^|\n)[^\S\n]*(\n|$)/.test(t) ? '请移除空白行，避免 SRT 被错误分段' : '';
  const normalized = s => s.replace(/\r\n?/g, '\n');
  const lookup = (key, value) => value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);

  function time(ms, precise = true, srt = false) {
    const n = Math.max(0, Math.round(ms));
    const hh = Math.floor(n / 3600000);
    const mm = two(Math.floor(n / 60000) % 60);
    const ss = two(Math.floor(n / 1000) % 60);
    return (hh || srt ? two(hh) + ':' : '') + mm + ':' + ss +
      (precise ? (srt ? ',' : '.') + String(n % 1000).padStart(3, '0') : '');
  }

  function parseTime(text) {
    const match = text.trim().match(/^(?:(?:(\d+):)?(\d{1,2}):)?(\d+)(?:[.,](\d{1,3}))?$/);
    if (!match) return NaN;
    const [, h, m, s, fraction = ''] = match;
    if (Number(m) >= 60 || m !== undefined && (s.length > 2 || Number(s) >= 60)) return NaN;
    return ((Number(h || 0) * 60 + Number(m || 0)) * 60 + Number(s)) * 1000 + Number(fraction.padEnd(3, '0'));
  }

  function make(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function icon(id) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    const use = document.createElementNS(ns, 'use');
    use.setAttribute('href', '#i-' + id);
    svg.setAttribute('aria-hidden', 'true');
    svg.append(use);
    return svg;
  }

  function toast(text) {
    clearTimeout(noticeTimer);
    $('notice').hidden = false;
    $('notice').textContent = text;
    noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 2800);
  }

  function warn(text) {
    $('audioError').textContent = text;
    $('audioError').hidden = !text;
  }

  function initialize(v) {
    v.saved = Boolean(v.signature);
    v.key = keyPrefix + v.signature;
    v.changes = new Map();
    let furthest = 0;
    v.cues.forEach(c => {
      c.orig = c.t;
      c.wasFlagged = c.flag;
      c.until = furthest = Math.max(furthest, c.b);
    });
    if (v.saved) {
      try {
        const data = JSON.parse(localStorage.getItem(v.key) || '[]');
        if (!Array.isArray(data)) throw Error();
        for (const [i, t, flag] of data) {
          if (!Number.isInteger(i) || !v.cues[i] || typeof t !== 'string' || typeof flag !== 'boolean') continue;
          v.cues[i].t = normalized(t);
          v.cues[i].flag = flag;
          v.changes.set(i, [i, normalized(t), flag]);
        }
      } catch { v.saved = false; }
    }
    v.pending = v.cues.filter(c => c.flag).length;
    v.changed = v.cues.filter(c => c.t !== c.orig).length;
    const button = make('button', 'video');
    v.button = button;
    const name = make('span', 'name', v.name);
    const meta = make('span', 'meta', time(v.duration, false) + ' · ' + v.cues.length + ' 句');
    v.badge = make('span');
    button.append(name, v.badge, meta);
    button.title = v.name + ' · ' + v.title;
    button.addEventListener('click', () => { if (v !== video) open(v); });
    $('sources').append(button);
    updateBadge(v);
    $('sourceCount').textContent = videos.length + ' 条';
  }

  function updateBadge(v) {
    const badge = v.badge;
    if (v.pending) {
      badge.className = 'badge';
      badge.textContent = v.pending;
    } else {
      badge.className = 'done';
      badge.replaceChildren(icon('check'));
    }
    badge.setAttribute('aria-label', v.pending + ' 句待核对');
    badge.title = v.pending ? v.pending + ' 句待核对' : '无待核对标记';
  }

  function saveState() {
    const el = $('saveStatus');
    el.classList.toggle('caution', !video.saved);
    const msg = !video.saved ? '仅本页暂存，请及时导出' : video.changes.size ? '已保存到此浏览器' : '草稿自动保存在此浏览器';
    if (el.textContent !== msg) el.replaceChildren(...(video.saved ? [icon('tick'), msg] : [msg]));
  }

  function edit(i, text, flag) {
    const c = video.cues[i];
    if (c.t === text && c.flag === flag) return;
    stopSkim();
    video.changed += Number(text !== c.orig) - Number(c.t !== c.orig);
    video.pending += Number(flag) - Number(c.flag);
    c.t = text;
    c.flag = flag;
    if (c.t === c.orig && c.flag === c.wasFlagged) video.changes.delete(i);
    else video.changes.set(i, [i, c.t, c.flag]);
    if (video.signature && video.saved) {
      try { lookup(video.key, video.changes.size ? JSON.stringify([...video.changes.values()]) : null); }
      catch { video.saved = false; }
    }
    saveState();
    updateBadge(video);
    updateRow(i);
    if (active === i) setCaption();
    if (selected === i) updateEditor();
    if (onlyPending || query) filter();
    else summary();
  }

  function highlighted(el, text) {
    if (!searchPattern || !text) { el.textContent = text; return; }
    const fragment = document.createDocumentFragment();
    let offset = 0;
    for (const m of text.matchAll(searchPattern)) {
      fragment.append(text.slice(offset, m.index), make('mark', '', m[0]));
      offset = m.index + m[0].length;
    }
    fragment.append(text.slice(offset));
    el.replaceChildren(fragment);
  }

  function updateRow(i) {
    const {root, words, flag} = rows[i];
    const c = video.cues[i];
    root.classList.toggle('edited', c.t !== c.orig);
    root.classList.toggle('invalid', Boolean(problem(c.t)));
    highlighted(words, c.t.trim() ? c.t : '空白字幕');
    flag.setAttribute('aria-pressed', c.flag);
    flag.title = c.flag ? '取消待核对标记' : '标为待核对';
    flag.setAttribute('aria-label', '第 ' + (i + 1) + ' 句，' + flag.title);
  }

  function buildRows() {
    const fragment = document.createDocumentFragment();
    rows = video.cues.map((c, i) => {
      const root = make('li', 'row');
      const cue = make('button', 'cue');
      cue.title = '回听第 ' + (i + 1) + ' 句 · ' + time(c.a) + ' 至 ' + time(c.b);
      const words = make('span', 'words');
      const flag = make('button', 'rowFlag');
      flag.append(icon('flag'));
      cue.append(make('span', 'seq', i + 1), make('span', 'stamp', time(c.a)), words);
      cue.addEventListener('click', () => {
        playCue(i);
        if (matchMedia('(max-width:820px)').matches && $('editor').getBoundingClientRect().top >= innerHeight) {
          $('editor').scrollIntoView({block:'nearest'});
        }
      });
      flag.addEventListener('click', () => toggleFlag(i));
      root.append(cue, flag);
      fragment.append(root);
      return {root, words, cue, flag};
    });
    $('rows').replaceChildren(fragment);
    rows.forEach((_, i) => updateRow(i));
  }

  function summary() {
    const filterCount = onlyPending || query ? '筛出 ' + visible.length + ' / ' : '共 ';
    $('summary').textContent = filterCount + video.cues.length + ' 句 · 已修改 ' + video.changed + ' 句';
    $('pendingCount').textContent = video.pending;
    $('pendingOnly').setAttribute('aria-pressed', onlyPending && !priorityOnly);
    const priorityCount=video.cues.filter(c => c.flag && c.priority).length;
    $('priorityOnly').hidden=!priorityOnly && priorityCount===0;
    $('priorityOnly').setAttribute('aria-pressed',priorityOnly);
    $('priorityCount').textContent=priorityCount;
    refreshSkim();
    $('empty').hidden = visible.length > 0;
    $('emptyText').textContent = priorityOnly && !priorityCount ? '优先复听已完成' : onlyPending && !video.pending ? '没有待核对的字幕' : '没有匹配的字幕';
    $('follow').setAttribute('aria-pressed', follow);
    $('prev').disabled = !visible.length || visible[0] >= selected;
    $('next').disabled = !visible.length || visible[visible.length - 1] <= selected;
    $('accept').querySelector('span').textContent = visible.some(i => i > selected || onlyPending && i !== selected) ? '确认并下一句' : '确认本句';
  }

  function filter(resetScroll = false) {
    stopSkim();
    query = $('query').value.trim();
    seqFilter = /^#\d+$/.test(query) ? Number(query.slice(1)) - 1 : null;
    searchPattern = query && seqFilter === null ? new RegExp(query.replace(/[.*+?^$()|[\]\\]/g, '\\$&'), 'giu') : null;
    visible = [];
    video.cues.forEach((c, i) => {
      const match = (!onlyPending || c.flag && (!priorityOnly || c.priority)) && (seqFilter !== null ? i === seqFilter :
        !query || c.t.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
      rows[i].root.hidden = !match;
      if (match) {
        visible.push(i);
        if (resetScroll) updateRow(i);
      }
    });
    if (resetScroll) $('scroll').scrollTop = 0;
    summary();
  }

  function clearFilter() {
    $('query').value = '';
    onlyPending = false;
    priorityOnly = false;
    filter(true);
    reveal(selected, true);
  }

  function reveal(i, center = false) {
    if (!rows[i] || rows[i].root.hidden) return;
    const panel = $('scroll');
    const row = rows[i].root.getBoundingClientRect();
    const box = panel.getBoundingClientRect();
    if (center || row.top < box.top || row.bottom > box.bottom) {
      panel.scrollTop += row.top - box.top - Math.max(0, (box.height - row.height) / 2);
    }
  }

  function updateEditor() {
    const c = video.cues[selected];
    const err = problem(c.t);
    $('problem').hidden = !err;
    $('problem').textContent = err;
    editor.setAttribute('aria-invalid', Boolean(err));
    $('size').textContent = countChars(c.t) + ' 字 · ' + c.t.split('\n').length + ' 行';
    $('restore').disabled = c.t === c.orig;
    $('flag').setAttribute('aria-pressed', c.flag);
    $('flag').querySelector('span').textContent = c.flag ? '待核对' : '标为待核对';
    $('flag').title = c.flag ? '取消待核对标记（M）' : '标为待核对（M）';
    $('reasons').hidden = !c.flag || !c.reasons.length;
    $('reasons').textContent = c.reasons.join(' · ');
    $('sourceText').hidden = c.t === c.orig;
    $('before').textContent = c.orig;
    $('reference').hidden = !c.alt.trim() || c.alt === c.orig;
    $('alt').textContent = c.alt;
    const takeAlt = $('takeAlt');
    takeAlt.disabled = c.t !== c.orig || !c.alt.trim() || c.alt === c.orig || c.alt.endsWith('…');
    takeAlt.textContent = c.t === c.alt ? '已采用' : '采用这句';
    takeAlt.title = c.t !== c.orig ? '先恢复原文再换用参考稿，避免覆盖已有修改' : '换用这句，保留待核对状态';
  }

  function select(i, scroll = false) {
    if (!video.cues[i]) return;
    if (i !== selected) {
      if (rows[selected]) {
        rows[selected].root.classList.remove('selected');
        rows[selected].cue.removeAttribute('aria-current');
      }
      selected = i;
      const c = video.cues[i];
      rows[i].root.classList.add('selected');
      rows[i].cue.setAttribute('aria-current', 'true');
      $('editingLabel').textContent = '编辑第 ' + (i + 1) + ' 句';
      $('begin').textContent = time(c.a);
      $('end').textContent = time(c.b);
      $('length').textContent = ((c.b - c.a) / 1000).toFixed(2) + ' 秒';
      editor.value = c.t;
      editor.parentElement.scrollTop = 0;
      updateEditor();
      summary();
      $('window').style.left = Math.min(100, c.a * 100 / total) + '%';
      $('window').style.width = Math.max(0, (Math.min(c.b, total) - c.a) * 100 / total) + '%';
    }
    if (scroll) reveal(i);
  }

  function toggleFlag(i) {
    const c = video.cues[i];
    edit(i, c.t, !c.flag);
    if (onlyPending && selected === i && !c.flag && visible.length) {
      focusPending();
    }
  }

  function focusPending() {
    if (!visible.length) return;
    if (rows[selected].root.hidden) {
      const j = visible.find(n => n > selected) ?? visible[0];
      pause();
      bound = null;
      select(j, false);
      seek(video.cues[j].a, false);
    }
    reveal(selected, true);
  }

  function validate(i) {
    const c = video.cues[i];
    if (!problem(c.t)) return true;
    pause();
    bound = null;
    if (rows[i].root.hidden) clearFilter();
    select(i, true);
    seek(c.a, false);
    editor.focus();
    toast('请先修正第 ' + (i + 1) + ' 句');
    return false;
  }

  function accept() {
    if (!validate(selected)) return;
    const i = selected;
    edit(i, video.cues[i].t, false);
    let next = visible.find(n => n > i);
    if (next === undefined && onlyPending) next = visible.find(n => n !== i);
    if (next !== undefined) {
      playCue(next);
      if (document.activeElement === editor) editor.select();
    } else {
      pause();
      toast(onlyPending && video.pending === 0 ? '待核对标记已清空' : '已确认，当前列表没有下一句');
    }
  }

  function exportSrt() {
    const invalid = video.cues.findIndex(c => problem(c.t));
    if (invalid !== -1) { validate(invalid); return; }
    const lines = video.cues.map((c, i) =>
      (i + 1) + '\r\n' + time(c.a, true, true) + ' --> ' + time(c.b, true, true) + '\r\n' + c.t.replace(/\n/g, '\r\n'));
    const data = new Blob(['\uFEFF', lines.join('\r\n\r\n'), '\r\n'], {type:'application/x-subrip;charset=utf-8'});
    const link = make('a');
    const url = URL.createObjectURL(data);
    link.href = url;
    link.download = video.stem + '-校对.srt';
    link.hidden = true;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    toast('已生成完整 SRT，共 ' + video.cues.length + ' 句');
  }

  // Interval ends are exclusive. While audio is playing, read the native clock
  // every frame. Never estimate progress from wall time or the playback rate.
  function activeAt(ms) {
    const cues = video.cues;
    let lo = 0, hi = cues.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (cues[mid].a <= ms) lo = mid + 1;
      else hi = mid;
    }
    for (let i = lo - 1; i >= 0 && cues[i].until > ms; i--) {
      if (ms < cues[i].b) return i;
    }
    return -1;
  }

  function setCaption() {
    $('onAir').classList.toggle('idle', active < 0);
    const idle = position === 0 && audio.paused ? '点选下方字幕，开始逐句回听' : '此处无字幕';
    $('onAir').textContent = active < 0 ? idle : video.cues[active].t;
  }

  function paint(ms, syncEditor) {
    const wasStart = position === 0;
    position = clamp(ms, 0, total);
    const t = time(position);
    if ($('clock').textContent !== t) {
      $('clock').textContent = t;
      slider.value = position;
      slider.setAttribute('aria-valuetext', t);
      $('progress').style.width = position * 100 / total + '%';
    }
    const next = activeAt(position);
    const changed = next !== active;
    if (changed) {
      if (rows[active]) rows[active].root.classList.remove('active');
      active = next;
      if (rows[active]) rows[active].root.classList.add('active');
      setCaption();
    } else if (active < 0 && wasStart !== (position === 0)) {
      setCaption();
    }
    if (syncEditor && active >= 0 && follow && !rows[active].root.hidden && document.activeElement !== editor && !composing) {
      if (active !== selected) select(active, true);
      else if (changed) reveal(active);
    }
  }

  function seek(ms, syncEditor = true) {
    const target = clamp(Math.round(ms), 0, total);
    queued = audio.readyState < 1 ? target : null;
    paint(target, syncEditor);
    try { audio.currentTime = target / 1000; }
    catch { queued = target; }
  }

  function jump(ms) {
    stopSkim();
    bound = null;
    seek(ms, false);
    if (active !== -1) select(active, true);
    if (!audio.paused && $('mode').value !== 'all') {
      const i = active !== -1 ? active : video.cues.findIndex(c => c.a > position);
      if (i >= 0) bound = i;
    }
  }

  function setPlaying(yes) {
    const play = $('play');
    play.setAttribute('aria-label', yes ? '暂停' : '播放');
    play.title = (yes ? '暂停' : '播放') + '（空格）';
    play.replaceChildren(icon(yes ? 'pause' : 'play'));
    if (skim) refreshSkim();
  }

  function pause() {
    playToken++;
    cancelAnimationFrame(frame);
    frame = 0;
    audio.pause();
    setPlaying(false);
  }

  function run() {
    const token = ++playToken;
    audio.playbackRate = Number($('rate').value);
    warn('');
    const onError = err => {
      if (token !== playToken || err.name === 'AbortError') return;
      pause();
      warn('无法播放。请确认本地音频存在，且浏览器支持此格式。仍可编辑并导出字幕。');
    };
    try {
      const pending = audio.play();
      if (pending) pending.catch(onError);
    } catch (err) { onError(err); }
  }

  function playCue(i) {
    if (!video.cues[i]) return;
    stopSkim();
    select(i, true);
    bound = $('mode').value === 'all' ? null : i;
    seek(video.cues[i].a, false);
    run();
  }

  function togglePlayback() {
    if (!audio.paused) { pause(); return; }
    if (skim) { run(); return; }
    if ($('mode').value === 'all') {
      bound = null;
      if (position >= total || audio.ended) seek(0);
    } else {
      const i = active >= 0 ? active : video.cues.findIndex(c => c.a >= position);
      if (i < 0) { playCue(selected); return; }
      if (active < 0) { playCue(i); return; }
      bound = i;
      select(i, true);
    }
    run();
  }

  function step(dir) {
    const index = dir > 0 ? visible.find(i => i > selected) : [...visible].reverse().find(i => i < selected);
    if (index !== undefined) playCue(index);
  }

  function boundary() {
    const i = bound;
    if (i === null) return;
    const loop = $('mode').value === 'loop';
    if (!loop) pause();
    const start = video.cues[i].a;
    if (start >= total) {
      bound = null;
      pause();
      warn('本句开始时间超出音频时长，请检查所选文件与字幕是否匹配。');
      return;
    }
    seek(start, false);
    if (loop && audio.paused) run();
    if (!loop) bound = null;
  }

  // The queue uses the original media clock. Playing a cue never clears its review flag.
  function skimPlan() {
    let end = 0, duration = 0;
    const parts = [];
    for (const i of visible) {
      const cue = video.cues[i];
      if (!cue.flag || cue.a >= total) continue;
      const a = Math.max(0, cue.a - (cue.review_onset ? 1450 : 450));
      end = Math.max(end, Math.min(total, cue.b + 450));
      const last = parts.at(-1);
      duration += end - Math.max(a, last?.end ?? 0);
      parts.push({i, a, end});
    }
    return {parts, duration, index:0};
  }

  function refreshSkim() {
    const button = $('skim');
    if (skim) {
      button.textContent = (audio.paused ? '继续连听 ' : '暂停连听 ') +
        (skim.index + 1) + '/' + skim.parts.length;
      return;
    }
    const plan = skimPlan();
    button.disabled = !plan.parts.length;
    button.hidden = !video.pending;
    const seconds = Math.ceil(plan.duration / (1000 * Number($('rate').value)));
    const estimate = String(Math.floor(seconds/60)).padStart(2, '0') + ':' + String(seconds%60).padStart(2,'0');
    button.textContent = '连听标记 ' + estimate;
  }

  function stopSkim() {
    if (!skim) return;
    skim = null;
    pause();
    refreshSkim();
  }

  function toggleSkim() {
    if (skim) { togglePlayback(); return; }
    const plan = skimPlan();
    if (!plan.parts.length) return;
    pause();
    bound = null;
    skim = plan;
    const first = skim.parts[0];
    select(first.i, true);
    seek(first.a, false);
    run();
  }

  function syncSkim(clock) {
    while (skim) {
      const current = skim.parts[skim.index];
      const next = skim.parts[skim.index + 1];
      const adjoining = next && next.a <= current.end;
      const boundaryAt = adjoining ? Math.min(video.cues[next.i].a, current.end) : current.end;
      if (clock < boundaryAt) break;
      if (!next) {
        stopSkim();
        seek(current.end, false);
        toast('标记句已听完，未自动确认');
        return;
      }
      skim.index++;
      select(next.i, true);
      refreshSkim();
      if (!adjoining) { seek(next.a, false); return; }
    }
    paint(clock, false);
  }

  function sync() {
    if (!video || queued !== null || audio.seeking || audio.readyState < 1) return;
    const clock = Math.floor(audio.currentTime * 1000 + 1e-6);
    if (skim) {
      if (!audio.paused) syncSkim(clock);
      return;
    }
    if (bound !== null && !audio.paused && clock >= video.cues[bound].b) {
      boundary();
      return;
    }
    paint(clock, bound === null && !audio.paused);
  }

  function tick() {
    frame = 0;
    sync();
    if (!audio.paused && !frame) frame = requestAnimationFrame(tick);
  }

  function setTotal(ms) {
    total = Math.max(ms, 1);
    slider.max = total;
    $('duration').textContent = time(total, false);
    $('duration').title = time(total);
    if (selected >= 0) {
      const c = video.cues[selected];
      $('window').style.left = Math.min(100, c.a * 100 / total) + '%';
      $('window').style.width = Math.max(0, (Math.min(c.b, total) - c.a) * 100 / total) + '%';
    }
  }

  audio.addEventListener('loadedmetadata', () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) setTotal(Math.round(audio.duration * 1000));
    const target = queued;
    queued = null;
    if (target !== null) seek(target, false);
    if (video.cues.at(-1).b > total + 500) warn('部分字幕超出音频时长，请检查文件是否匹配。');
    audio.playbackRate = Number($('rate').value);
  });
  audio.addEventListener('play', () => {
    if (audio.paused) return;
    setPlaying(true);
    if (active < 0) setCaption();
    if (!frame) frame = requestAnimationFrame(tick);
  });
  audio.addEventListener('pause', () => {
    if (!audio.paused) return;
    cancelAnimationFrame(frame);
    frame = 0;
    setPlaying(false);
  });
  audio.addEventListener('timeupdate', sync);
  audio.addEventListener('seeked', sync);
  audio.addEventListener('ended', () => {
    if (skim) { stopSkim(); paint(total,false); }
    else if (bound !== null) boundary();
    else { pause(); paint(total, false); }
  });
  audio.addEventListener('error', () => {
    pause();
    warn(video.local ? '浏览器无法解码此文件，请选择可播放的本地音频。字幕仍可编辑。' :
      '音频未能打开。请将本页与「' + decodeURIComponent(video.audio) + '」保留在原目录结构中。');
  });

  function open(v) {
    stopSkim();
    if (video) video.resume = {selected, position, query:$('query').value, onlyPending, priorityOnly};
    pause();
    warn('');
    video = v;
    active = selected = -1;
    bound = null;
    queued = v.resume?.position ?? 0;
    onlyPending = v.resume?.onlyPending ?? false;
    priorityOnly = onlyPending && Boolean(v.resume?.priorityOnly);
    $('query').value = v.resume?.query ?? '';
    query = '';
    searchPattern = null;
    for (const item of videos) item.button.setAttribute('aria-current', item === v);
    v.button.scrollIntoView({block:'nearest', inline:'nearest'});
    document.title = v.name + ' · 字幕校对台';
    $('title').textContent = $('title').title = v.title;
    $('category').textContent = v.category;
    $('category').hidden = !v.category;
    $('bv').textContent = v.bv;
    $('bv').hidden = !v.bv;
    $('original').href = v.file;
    $('original').download = v.stem + '.srt';
    audio.src = v.audio;
    audio.defaultPlaybackRate = Number($('rate').value);
    audio.load();
    setTotal(v.duration);
    buildRows();
    filter(true);
    select(v.resume?.selected ?? 0, true);
    $('clock').textContent = '';
    paint(queued ?? 0, false);
    setCaption();
    saveState();
  }

  function parseSrt(raw) {
    const text = normalized(raw).replace(/^\uFEFF/, '').trim();
    if (!text || text.includes('\0')) throw Error('未读到有效字幕，请检查文件和字符编码。');
    const blocks = text.split(/\n(?:[ \t]*\n)+/);
    const cues = [];
    for (const block of blocks) {
      const n = cues.length + 1;
      const lines = block.split('\n');
      if (/^\s*\d+\s*$/.test(lines[0])) lines.shift();
      const stamp = lines.shift().trim().match(/^(\d{1,4}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,4}:\d{2}:\d{2}[,.]\d{1,3})(?:\s+.*)?$/);
      if (!stamp) throw Error('第 ' + n + ' 块缺少有效的 SRT 时间码。');
      const a = parseTime(stamp[1]), b = parseTime(stamp[2]);
      if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a || cues.length && a < cues.at(-1).a) {
        throw Error('第 ' + n + ' 句时间码无效或顺序错误。');
      }
      const t = lines.join('\n');
      if (problem(t)) throw Error('第 ' + n + ' 句缺少正文。');
      if (/^\s*\d+:\d{2}:\d{2}[,.]\d+\s*-->/m.test(t)) throw Error('第 ' + n + ' 句后缺少分隔空行。');
      cues.push({a, b, t, alt:'', flag:false, reasons:[]});
    }
    return cues;
  }

  function decodeSrt(bytes) {
    const encoding = bytes[0] === 255 && bytes[1] === 254 ? 'utf-16le' :
      bytes[0] === 254 && bytes[1] === 255 ? 'utf-16be' : 'utf-8';
    try { return new TextDecoder(encoding, {fatal:true}).decode(bytes); }
    catch {
      try { return new TextDecoder('gb18030', {fatal:true}).decode(bytes); }
      catch { throw Error('不能识别字幕编码，请将 SRT 另存为 UTF-8。'); }
    }
  }

  async function importPair(event) {
    event.preventDefault();
    const media = $('localMedia').files[0];
    const file = $('localSrt').files[0];
    $('importError').textContent = '';
    if (!media || !file) { $('importError').textContent = '请同时选择音视频和字幕。'; return; }
    if (!/\.srt$/i.test(file.name)) { $('importError').textContent = '请使用 .srt 字幕文件。'; return; }
    $('importButton').disabled = true;
    try {
      // Only the selected subtitle is decoded. The media is handed to the local
      // browser decoder as a Blob URL, never converted to text or sent off-page.
      const bytes = new Uint8Array(await file.arrayBuffer());
      const cues = parseSrt(decodeSrt(bytes));
      let signature = null;
      if (window.crypto?.subtle) {
        const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
        signature = 'local:' + Array.from(digest, n => n.toString(16).padStart(2, '0')).join('') + ':' + file.name;
      }
      if (!$('importDialog').open) return;
      const existing = signature && videos.find(v => v.signature === signature);
      const mediaUrl = URL.createObjectURL(media);
      const v = existing || {
        signature, local:true, name:file.name.replace(/\.srt$/i, ''), category:'本地文件', bv:'',
        file:URL.createObjectURL(file), stem:file.name.replace(/\.srt$/i, ''),
        duration:cues.reduce((max, c) => Math.max(max, c.b), 0), cues,
      };
      if (existing) URL.revokeObjectURL(v.audio);
      v.audio = mediaUrl;
      v.title = media.name;
      if (!existing) { videos.push(v); initialize(v); }
      v.button.title = v.name + ' · ' + v.title;
      $('importDialog').close();
      $('importForm').reset();
      open(v);
    } catch (err) {
      $('importError').textContent = err.message || '文件读取失败，请重新选择。';
    } finally { $('importButton').disabled = false; }
  }

  function modal(id) {
    if (!audio.paused) pause();
    $(id).showModal();
  }

  function showJump() {
    $('jumpTo').value = time(position);
    $('jumpError').textContent = '';
    modal('jumpDialog');
    $('jumpTo').select();
  }

  function submitJump(event) {
    event.preventDefault();
    const ms = parseTime($('jumpTo').value);
    if (!Number.isFinite(ms) || ms > total) {
      $('jumpError').textContent = '请输入 0 至 ' + time(total) + ' 之间的有效时间。';
      return;
    }
    $('jumpDialog').close();
    jump(ms);
  }

  $('shortcuts').onclick = () => modal('help');
  $('clock').onclick = showJump;
  $('jumpForm').onsubmit = submitJump;
  $('add').onclick = () => { $('importError').textContent = ''; modal('importDialog'); };
  $('importForm').onsubmit = importPair;
  document.querySelectorAll('[data-close]').forEach(el => {
    el.onclick = () => el.closest('dialog').close();
  });
  $('query').oninput = () => filter(true);
  $('query').onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === 'Enter' && visible.length) {
      event.preventDefault();
      $('query').blur();
      playCue(visible[0]);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      $('query').value = '';
      filter(true);
      $('query').blur();
    }
  };
  $('priorityOnly').onclick = () => {
    priorityOnly = !priorityOnly;
    onlyPending = priorityOnly;
    filter(true);
    if (priorityOnly) focusPending();
    else reveal(selected,true);
  };
  $('pendingOnly').onclick = () => {
    onlyPending = !onlyPending || priorityOnly;
    priorityOnly = false;
    filter(true);
    if (onlyPending) focusPending();
    else reveal(selected, true);
  };
  $('clear').onclick = clearFilter;
  $('follow').onclick = () => {
    follow = !follow;
    if (follow && active !== -1 && !rows[active].root.hidden) select(active, true);
    summary();
  };
  $('play').onclick = togglePlayback;
  $('skim').onclick = toggleSkim;
  editor.addEventListener('focus', () => { if (skim && !audio.paused) pause(); });
  $('prev').onclick = () => step(-1);
  $('next').onclick = () => step(1);
  $('mode').onchange = () => {
    stopSkim();
    bound = null;
    if (!audio.paused && $('mode').value !== 'all') {
      const i = active >= 0 ? active : video.cues.findIndex(c => c.a >= position);
      if (i >= 0) bound = i;
      else pause();
    }
  };
  $('rate').onchange = () => { audio.playbackRate = Number($('rate').value); refreshSkim(); };
  slider.oninput = () => jump(Number(slider.value));
  slider.onkeydown = event => {
    const offset = {ArrowLeft:-2000, ArrowRight:2000, ArrowUp:2000, ArrowDown:-2000}[event.key];
    if (offset) { event.preventDefault(); jump(position + offset); }
  };

  editor.addEventListener('compositionstart', () => { composing = true; });
  editor.addEventListener('compositionend', () => { composing = false; editor.oninput(); });
  editor.oninput = event => {
    if (!composing && !event?.isComposing) edit(selected, editor.value, video.cues[selected].flag);
  };
  editor.onblur = () => {
    if (composing) { composing = false; editor.oninput(); }
  };
  $('takeAlt').onclick = () => {
    const c = video.cues[selected];
    if (!c || $('takeAlt').disabled || !c.alt.trim()) return;
    editor.value = c.alt;
    edit(selected, c.alt, c.flag);
    editor.focus();
  };
  $('restore').onclick = () => {
    const c = video.cues[selected];
    editor.value = c.orig;
    edit(selected, c.orig, c.flag);
    editor.focus();
  };
  $('flag').onclick = () => toggleFlag(selected);
  $('replay').onclick = () => playCue(selected);
  $('accept').onclick = accept;
  $('export').onclick = exportSrt;
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || composing || document.querySelector('dialog[open]')) return;
    const target = event.target;
    const key = event.key.toLowerCase();
    if ((event.ctrlKey || event.metaKey) && key === 'enter' && (target === editor || !target.matches('input,select'))) {
      event.preventDefault();
      if (!event.repeat) accept();
      return;
    }
    if (event.altKey && key === 'r') {
      event.preventDefault();
      if (!event.repeat) playCue(selected);
      return;
    }
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (target.matches('input,textarea,select,[contenteditable="true"]')) {
      if (key === 'escape' && target === editor) editor.blur();
      return;
    }
    const hotkeys = {
      ' ':togglePlayback, arrowup:() => step(-1), arrowdown:() => step(1),
      arrowleft:() => jump(position - 2000), arrowright:() => jump(position + 2000),
      '/':() => $('query').select(), g:showJump, e:() => editor.focus(),
      m:() => toggleFlag(selected), f:() => $('follow').click(), '?':() => modal('help'),
    };
    if (!Object.hasOwn(hotkeys, key)) return;
    event.preventDefault();
    if (!event.repeat || key === 'arrowleft' || key === 'arrowright') hotkeys[key]();
  });

  videos.forEach(initialize);
  open(videos[0]);
})();
