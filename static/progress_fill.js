/* 月課表進度像 Excel 一樣自動往後填（2026-12-24 使用者要求「假設第一格填 1」，後面自動 2、3、4）。
   這裡只算「後面的格子要填什麼」，讀寫畫面與存檔在 templates/classes/month.html。檢查：node tools/check_progress_fill.js */
(function (root) {
    var ZH = '一二三四五六七八九', UNIT = '課|章|回|堂|單元|單位|節|篇|週|周|部分|冊|級|集|話|天|關';
    function zhNum(t) {                                            /* 一～九十九 */
        var m = /^([二三四五六七八九]?)(十?)([一二三四五六七八九]?)$/.exec(t);
        if (!m || (m[1] && !m[2] && m[3])) return 0;
        if (!m[2]) return ZH.indexOf(m[1] || m[3]) + 1;
        return (m[1] ? ZH.indexOf(m[1]) + 1 : 1) * 10 + ZH.indexOf(m[3] || ' ') + 1;
    }
    function zhText(n) { var a = Math.floor(n / 10), b = n % 10; return (a ? (a > 1 ? ZH[a - 1] : '') + '十' : '') + (b ? ZH[b - 1] : ''); }
    /* 中文數字只認「第三課」「第三單元」「單元三」「三」這幾種寫法，免得把一般文字裡的數字也加上去 */
    function nextZh(v) {
        var m = new RegExp('^(.*第\\s*|)([一二三四五六七八九十]{1,3})(\\s*(?:' + UNIT + '))$').exec(v) ||
                new RegExp('^(.*(?:第|' + UNIT + ')\\s*|)([一二三四五六七八九十]{1,3})()$').exec(v);
        var n = m && zhNum(m[2]);
        return n && n < 99 ? m[1] + zhText(n + 1) + m[3] : null;
    }
    /* 下一堂的進度：3→4、5-1→5-2、Unit 3→Unit 4、單元3→單元4、第3課→第4課、第三課→第四課；一次上兩段的「6-3,6-4」接 6-5。
       不是序號（請假、頁數、日期、範圍）回 null */
    function next(v) {
        var segs = String(v || '').trim().split(/\s*[,，、]\s*/), re = new RegExp('^(.*?)(\\d{1,3})(\\s*(?:' + UNIT + ')?)$');
        var a = re.exec(segs[0]), m = re.exec(segs[segs.length - 1]);
        if (!m) return nextZh(segs[segs.length - 1]);
        var pre = segs.length > 1 && !m[1] && a ? a[1] : m[1];     /* Unit 3,4 → Unit 5 */
        if (/\d$|[\/~～.]$|[~～]/.test(pre) || /(^|[^a-z])(p|pp|pg|page)\.?\s*[\d\-]*$/i.test(pre)) return null;
        var n = String(+m[2] + 1);
        while (n.length < m[2].length) n = '0' + n;
        return pre + n + m[3];
    }
    /* was、now：這一格改之前與之後；later：同一門課本月後面各格目前的內容。回傳要改的 [{i, v}]。
       空白的格子接著填；原本就接著舊進度的格子跟著改；請假這類文字跳過不動；遇到自己另外填的進度就停。
       把某一格改成「請假」時，後面接著的進度往後順延一堂 */
    function plan(was, now, later) {
        was = String(was || '').trim(); now = String(now || '').trim();
        if (!now || was === now) return [];
        var out = [], seq = next(now), val = seq || (next(was) && was);
        var exp = next(was) || (was && seq ? now : null);
        if (!val) return out;
        for (var i = 0; i < later.length; i++) {
            var v = String(later[i] || '').trim();
            if (v && v === exp) exp = next(exp);
            else if (!v) { if (!seq) continue; }
            else if (!next(v)) continue;
            else if (v !== val) break;
            if (v !== val) out.push({i: i, v: val});
            val = next(val);
        }
        return out;
    }
    /* 貼上一整串進度時分格（2026-12-24 使用者要求「一整個字串貼上要自動分格」）。回傳 [[第一門課的各格], [下一門課的各格]…]，不用分格回 null。
       Excel 複製的：Tab 是下一堂，有 Tab 時換行是下一門課；只有換行時每行一堂。
       一般文字：用空格分（「6-1 6-2 請假 6-3,6-4」的逗號留在同一格），沒有空格才用逗號、頓號分；
       「6-3,6-4」只有兩段時是一堂上兩個進度，不分。大部分要是進度序號才分，一般句子照原樣貼上 */
    function split(text) {
        var t = String(text || '').replace(/\r\n?/g, '\n').replace(/^\n+|\s+$/g, '');
        var trim = function (x) { return x.trim(); };
        if (t.indexOf('\t') >= 0) return t.split('\n').map(function (r) { return r.split('\t').map(trim); });
        if (t.indexOf('\n') >= 0) return [t.split('\n').map(trim).filter(Boolean)];
        t = t.trim().replace(/\s*([,，、;；])\s*/g, '$1').replace(/第\s+/g, '第')
            .replace(new RegExp('(第[^\\s,，、;；]+)\\s+(' + UNIT + ')(?=[\\s,，、;；]|$)', 'g'), '$1$2');
        var words = t.split(/\s+/), items = [], head = new RegExp('^(?:unit|lesson|chapter|ch|part|day|week|book|test|' + UNIT + ')\\.?$', 'i');
        for (var i = 0; i < words.length; i++) {                   /* Unit 1、單元 1 中間的空格不分 */
            if (head.test(words[i]) && i + 1 < words.length && /^[\d一二三四五六七八九十]/.test(words[i + 1])) { items.push(words[i] + ' ' + words[i + 1]); i++; }
            else items.push(words[i]);
        }
        if (items.length < 2) {
            items = t.split(/[,，、;；]/).map(trim).filter(Boolean);
            if (items.length < 3) return null;
        }
        var n = items.filter(function (x) { return next(x) !== null; }).length;
        return n >= 2 && n * 2 >= items.length ? [items] : null;
    }
    var api = {next: next, plan: plan, split: split};
    if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.ProgressFill = api;
})(this);
