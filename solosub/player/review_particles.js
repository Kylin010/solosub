/* Review-queue comparison only. Never write this text to a caption or use it for grading. */
(function (root) {
  'use strict';
  // In the comparison key only, distinguish measured bits from bytes
  // before folding ordinary brand names. Never alter the displayed words.
  const plain = s => String(s || '').normalize('NFKC')
    .replace(/([0-9零〇一二两三四五六七八九十百千万亿])\s*([kKmMgGtTpP]i?)?([bB])(ps|\/s)?(?![a-zA-Z0-9])/gu,
      (_,n,prefix,unit,rate)=>n+(prefix||'')+(unit==='B'?'字节':'比特')+(rate?'每秒':''))
    .toLowerCase()
    .replace(/(\d)\.(?=\d)/gu,'$1点').replace(/(\d):(?=\d)/gu,'$1时')
    .replace(/(\d)%(?!\d)/gu,'$1百分比');
  const compact = s => plain(s).replace(/[\s\p{P}]/gu, '');
  const edges = /[\s\p{P}]/u;
  const soft = new Set('啊呀哇哟唷噢哦喔嗷哎唉欸诶嗯呃唔咦嘿哈呵哼嘻呜啦呐喵嘞喽咯嗨耶诶嘛哒');
  const endings = new Set('呢吗吧嘛了呗噻咧吖哩');
  const head = new Set('嗯呃唔哦噢喔啊哎唉诶欸咦哇呀哟嗷喔呜');
  const lexical = /了解|了不起|了结|了断|了然|了得|为了|除了|罢了|不了|得了|网吧|酒吧|贴吧|吧台|吧唧|吧嗒|喵星人|喵喵拳|哈利|哈士奇|哈哈镜|哈欠|哈气|哈密|哈佛|哈尔|嘻哈|哼歌|哼唱|呵护|呵斥|呵欠|呢子|呢喃|呢绒|毛呢|哇塞|哎哟喂|唔该|呃逆|嗨歌|哔哩|啦啦队|啦啦操|哆啦|耶稣|咯血|嗷嗷待哺/gu;
  const nothing = '这时没有字幕';
  function extract(value) {
    const original = plain(value);
    const raw = original === nothing ? '' : original;
    const kept = new Set();
    for (const match of raw.matchAll(lexical)) {
      for (let i = match.index; i < match.index + match[0].length; i++) kept.add(i);
    }
    // Only a clause edge can make grammatical markers optional. In particular
    // 了 in the middle of a verb phrase is retained. Bare noises may be empty.
    let acc = '', trailing = '', offset = 0, start = true;
    for (const ch of raw) {
      const at = offset;
      offset += ch.length;
      if (edges.test(ch)) {
        trailing = ''; start = true; continue;
      }
      if (!kept.has(at) && start && head.has(ch)) continue;
      start = false;
      if (!kept.has(at) && (soft.has(ch) || endings.has(ch))) {trailing += ch; continue;}
      if (trailing) {
        // Keep lexical syllables inside words. Only an audible hesitation or
        // conversational ending may sit between two joined clauses.
        const middle = trailing.replace(/[嗯呃唔啊呀哦噢喔诶欸]+/gu,'').replace(/啦/gu,'了');
        acc += middle;
        trailing = '';
      }
      acc += ch;
    }
    const text=compact(raw);
    const joined=text.replace(/^[嗯呃唔哦噢喔啊哎唉诶欸咦哇呀哟嗷呜]+/u,'').replace(/啦/gu,'了');
    return {text, core:acc, joined};
  }
  function equal(a, b) {
    if (a.text === b.text || a.core === b.core || a.joined === b.joined) return true;
    // Spoken sentence-final 的 has several colloquial variants. Do not
    // discard a possessive 的 when the other reading lacks a particle.
    const softDe = (x,y) => /[哒呐呢呀啊啦吧喵]$/u.test(x.text) && y.core === x.core+'的' && x.core.length>=2;
    return softDe(a,b) || softDe(b,a);
  }
  const api = {extract, equal, same:(a,b)=>equal(extract(a),extract(b))};
  if (typeof module === 'object' && module.exports) module.exports=api;
  else root.reviewParticles=api;
})(globalThis);
