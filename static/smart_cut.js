/* 雲端課程剪輯頁的「智慧剪輯」（2026-12-23 使用者要求「偵測錄影開始跟結尾還有中間休息的空白，自動剪輯」）
 * 影片在 YouTube 上讀不到聲音，所以由工作人員選電腦裡的原始影片檔，瀏覽器在本機讀出音量（不會上傳）；
 * 上傳到系統的影片檔直接讀。解析影片用 Mediabunny（MPL-2.0，static/vendor/mediabunny/，按了才載入）。
 *   SmartCut.analyze(來源, 進度, 檢查長度, 是否取消) → {step, db, dur}：每 0.1 秒一個音量（dB）
 *   SmartCut.detect(db, step, dur, 最短空白秒數) → {cuts: [[起, 訖]], head, tail, gaps, short} 或 null（分不出人聲與安靜）
 *     short：30 秒以上、但不到設定長度的空白，不自動剪，只列給剪輯人員確認
 * 改完跑 node tools/check_smart_cut.js */
(function (root) {
    var STEP = 0.1, FLOOR = -90, SHORT = 30;
    var LIB = root.document && root.document.currentScript ? new URL('vendor/mediabunny/mediabunny.min.js', root.document.currentScript.src).href : '';

    function pct(sorted, p) { return sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * p))]; }

    function detect(db, step, dur, minGap) {
        // 完全沒有訊號的地方（錄影軟體靜音）不列入，免得拉低環境音的基準
        var on = Array.prototype.filter.call(db, function (x) { return x > -65; }).sort(function (a, b) { return a - b; });
        if (on.length * step < 5) return null;
        var lo = pct(on, 0.1), hi = pct(on, 0.95), quiet = 1 - on.length / db.length;
        if (hi - lo < 10) {
            if (quiet < 0.01) return null;      // 整支音量都差不多，又沒有靜音的地方：分不出來
            lo = -65;
        }
        var thr = lo + (hi - lo) * 0.45, per = Math.round(1 / step), voiced = [];
        for (var i = 0; i < Math.ceil(db.length / per); i++) {
            for (var n = 0, k = i * per; k < Math.min(db.length, (i + 1) * per); k++) if (db[k] > thr) n++;
            if (n >= per * 0.3) voiced.push(i);
        }
        // 有聲音的秒數接成一段一段（停頓 8 秒以內算同一段）
        var seg = [];
        voiced.forEach(function (s) {
            var g = seg[seg.length - 1];
            if (g && s - g.e <= 8) { g.e = s + 1; g.n++; } else seg.push({s: s, e: s + 1, n: 1});
        });
        // 咳嗽、關門（不到 4 秒）不算上課；前後都安靜 30 秒以上的零星說話（不到 20 秒）也不算
        seg = seg.filter(function (g) { return g.n >= 4; });
        seg = seg.filter(function (g, i) {
            var before = i ? g.s - seg[i - 1].e : Infinity, after = i < seg.length - 1 ? seg[i + 1].s - g.e : Infinity;
            return g.n >= 20 || before < 30 || after < 30;
        });
        if (!seg.length) return null;
        var PAD = 2, out = {cuts: [], head: 0, tail: 0, gaps: [], short: []};      // 前後各多留 2 秒，不會切到第一個字
        var h = Math.floor(seg[0].s - PAD), t = Math.ceil(seg[seg.length - 1].e + PAD);
        if (h >= 3) { out.cuts.push([0, h]); out.head = h; }
        for (var j = 1; j < seg.length; j++) {
            var len = seg[j].s - seg[j - 1].e, c = [Math.ceil(seg[j - 1].e + PAD), Math.floor(seg[j].s - PAD)];
            if (len < Math.min(SHORT, minGap) || c[1] <= c[0]) continue;
            if (len < minGap) { out.short.push(c); continue; }
            out.cuts.push(c); out.gaps.push(c);
        }
        if (dur - t >= 3) { out.cuts.push([t, dur]); out.tail = dur - t; }
        return out;
    }

    function fail(code) { var e = new Error(code); e.code = code; return e; }

    async function analyze(src, onProgress, checkDur, cancelled) {
        if (!root.AudioDecoder) throw fail('browser');
        var M = await import(LIB);
        var input = new M.Input({formats: M.ALL_FORMATS, source: typeof src === 'string' ? new M.UrlSource(src) : new M.BlobSource(src)});
        try {
            var dur, track;
            try { dur = await input.computeDuration(); track = await input.getPrimaryAudioTrack(); } catch (e) { throw fail('file'); }
            if (checkDur) checkDur(dur);
            if (!track) throw fail('noaudio');
            if (!await track.canDecode()) throw fail('codec');
            var n = Math.ceil(dur / STEP), sum = new Float64Array(n), cnt = new Uint32Array(n), last = 0;
            var lpY = 0;
            for await (var w of new M.AudioBufferSink(track).buffers()) {
                if (cancelled && cancelled()) throw fail('cancel');
                var d = w.buffer.getChannelData(0), d2 = w.buffer.numberOfChannels > 1 ? w.buffer.getChannelData(1) : null, sr = w.buffer.sampleRate;
                var a = 1 - Math.exp(-2 * Math.PI * 150 / sr);      // 濾掉 150Hz 以下的冷氣、電流聲
                for (var i = 0; i < d.length; i++) {
                    var x = d2 ? (d[i] + d2[i]) / 2 : d[i];
                    lpY += a * (x - lpY); x -= lpY;
                    var k = Math.floor((w.timestamp + i / sr) / STEP);
                    if (k >= 0 && k < n) { sum[k] += x * x; cnt[k]++; }
                }
                if (onProgress && Date.now() - last > 200) { last = Date.now(); onProgress(Math.min(1, w.timestamp / dur)); await new Promise(function (r) { setTimeout(r, 0); }); }
            }
            var db = new Float32Array(n);
            for (var j = 0; j < n; j++) db[j] = cnt[j] ? Math.max(FLOOR, 10 * Math.log10(sum[j] / cnt[j] + 1e-12)) : FLOOR;
            return {step: STEP, db: db, dur: dur};
        } finally { if (input.dispose) input.dispose(); }
    }

    var api = {detect: detect, analyze: analyze};
    if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.SmartCut = api;
})(typeof window !== 'undefined' ? window : globalThis);
