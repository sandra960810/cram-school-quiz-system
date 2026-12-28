/* 雲端課程剪輯頁的「智慧剪輯」（2026-12-23 使用者要求「偵測錄影開始跟結尾還有中間休息的空白，自動剪輯」）
 * YouTube 影片（2026-12-24 使用者要求「智慧剪輯要用 YT 的影片」）：網頁讀不到 YouTube 的聲音，所以請瀏覽器分享「這個分頁」的聲音，
 * 用 2 倍速跳著播、只量音量大小（不錄音、不下載、不上傳）：先每隔一段聽 4 秒，再把疑似空白的交界前後完整聽一次。
 * 上傳到系統的影片檔、或工作人員自己選的原始檔直接讀，解析用 Mediabunny（MPL-2.0，static/vendor/mediabunny/，按了才載入）。
 *   SmartCut.share() → 分享分頁聲音（要在按鈕的 click 裡直接呼叫）；SmartCut.listen(分享, 播放器, 長度, 最短空白, 進度, 是否取消) → {step, db, dur}
 *   SmartCut.analyze(來源, 進度, 檢查長度, 是否取消) → {step, db, dur}：每 0.1 秒一個音量（dB）
 *   SmartCut.detect(db, step, dur, 最短空白秒數) → {cuts: [[起, 訖]], head, tail, gaps, short} 或 null（分不出人聲與安靜）
 *     short：30 秒以上、但不到設定長度的空白，不自動剪，只列給剪輯人員確認
 * 改完跑 node tools/check_smart_cut.js */
(function (root) {
    var STEP = 0.1, FLOOR = -90, SHORT = 30;
    var LIB = root.document && root.document.currentScript ? new URL('vendor/mediabunny/mediabunny.min.js', root.document.currentScript.src).href : '';

    function pct(sorted, p) { return sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * p))]; }

    // 哪些秒有人聲；分不出人聲與安靜時回 null
    function voicedSecs(db, step) {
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
        return voiced;
    }

    function detect(db, step, dur, minGap) {
        var voiced = voicedSecs(db, step);
        if (!voiced) return null;
        // 有聲音的秒數接成一段一段（停頓 8 秒以內算同一段）
        var seg = [];
        voiced.forEach(function (s) {
            var g = seg[seg.length - 1];
            if (g && s - g.e <= 8) { g.e = s + 1; g.n++; } else seg.push({s: s, e: s + 1, n: 1});
        });
        // 咳嗽、關門（不到 4 秒）不算上課；前後都安靜 30 秒以上的零星說話（不到 20 秒）也不算
        // 找 30 秒的空白時，課堂中間的要前後都安靜 1 分鐘以上才不算：兩次練習之間老師講的一句話不能一起剪掉
        var lone = minGap < 60 ? 60 : 30;
        seg = seg.filter(function (g) { return g.n >= 4; });
        seg = seg.filter(function (g, i) {
            var before = i ? g.s - seg[i - 1].e : Infinity, after = i < seg.length - 1 ? seg[i + 1].s - g.e : Infinity;
            var need = i && i < seg.length - 1 ? lone : 30;
            return g.n >= 20 || before < need || after < need;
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

    // ---- 聽 YouTube 影片 ----
    var WIN = 4;      // 每個取樣點聽幾秒（影片時間）
    function points(dur, minGap) {      // 取樣點：間隔依要找的空白長度，10～30 秒一個，最後幾秒一定聽
        var g = Math.min(30, Math.max(10, Math.round(minGap / 6))), out = [], end = Math.max(0, Math.floor(dur - WIN - 1));
        for (var t = 0; t < end; t += g) out.push(t);
        if (!out.length || end - out[out.length - 1] > WIN) out.push(end);
        return out;
    }
    // 依取樣結果（安靜＝true）決定哪些範圍要完整聽：空白的前後交界，以及空白中間單獨有聲音的點（可能只是咳嗽）
    // half＝true：先回傳疑似空白裡每兩個取樣點的中間點，再多聽一次，免得剛好都取到上課中的停頓
    function regions(pts, quiet, dur, minGap, half) {
        var out = [], more = [], i = 0, n = pts.length;
        function add(a, b) { a = Math.max(0, a); b = Math.min(dur, b); if (b > a) out.push([a, b]); }
        while (i < n) {
            if (!quiet[i]) { i++; continue; }
            var j = i, mid = [];
            while (j + 1 < n && (quiet[j + 1] || (j + 2 < n && quiet[j + 2]))) { j++; if (!quiet[j]) mid.push(j); }
            var a = i ? pts[i - 1] : 0, b = j + 1 < n ? pts[j + 1] : dur;
            if (!i || j === n - 1 || b - a >= minGap) {
                for (var h = Math.max(0, i - 1); h < Math.min(n - 1, j + 1); h++) if (pts[h + 1] - pts[h] > 2 * WIN) more.push(Math.round((pts[h] + pts[h + 1]) / 2));
                if (i) add(a, pts[i] + WIN);
                if (j + 1 < n) add(pts[j], b + WIN);
                mid.forEach(function (m) { add(pts[m - 1], pts[m + 1] + WIN); });
            }
            i = j + 1;
        }
        if (half) return more;
        // 開頭、結尾一分鐘內有安靜的地方就完整聽，才分得出是開錄試音還是已經開始上課
        if (pts.some(function (t, k) { return t < 60 && quiet[k]; })) add(0, 60 + WIN);
        if (pts.some(function (t, k) { return t > dur - 60 - WIN && quiet[k]; })) add(dur - 60 - WIN, dur);
        out.sort(function (x, y) { return x[0] - y[0]; });
        return out.reduce(function (r, x) { var l = r[r.length - 1]; if (l && x[0] <= l[1]) l[1] = Math.max(l[1], x[1]); else r.push(x); return r; }, []);
    }
    // 沒聽的地方用最近聽過的那幾秒補滿（db 是 NaN 的格子）
    function fill(db) {
        var n = db.length, L = new Int32Array(n), R = new Int32Array(n), w = WIN / STEP, out = new Float32Array(n), k, last = -1;
        for (k = 0; k < n; k++) { if (db[k] === db[k]) last = k; L[k] = last; }
        for (last = -1, k = n - 1; k >= 0; k--) { if (db[k] === db[k]) last = k; R[k] = last; }
        for (k = 0; k < n; k++) {
            if (L[k] === k) { out[k] = db[k]; continue; }
            var left = L[k] >= 0 && (R[k] < 0 || k - L[k] <= R[k] - k), e = left ? L[k] : R[k];
            if (e < 0) { out[k] = FLOOR; continue; }
            var m = left ? e - (k - e - 1) % w : e + (e - k - 1) % w;
            out[k] = m >= 0 && m < n && db[m] === db[m] ? db[m] : db[e];
        }
        return out;
    }
    function quietAt(db, pts) {
        var v = voicedSecs(fill(db), STEP);
        if (!v) return null;
        var on = {}; v.forEach(function (x) { on[x] = 1; });
        return pts.map(function (t) { for (var x = t; x < t + WIN; x++) if (on[x]) return false; return true; });
    }

    async function share() {
        var md = root.navigator.mediaDevices;
        if (!md || !md.getDisplayMedia || !root.AudioWorkletNode) throw fail('noshare');
        var st;
        try {
            st = await md.getDisplayMedia({
                video: {frameRate: 1, width: 320}, preferCurrentTab: true, selfBrowserSurface: 'include', surfaceSwitching: 'exclude',
                audio: {suppressLocalAudioPlayback: true, echoCancellation: false, noiseSuppression: false, autoGainControl: false}
            });
        } catch (e) { throw fail(e.name === 'NotAllowedError' ? 'denied' : 'noshare'); }
        var v = st.getVideoTracks()[0], kind = v && v.getSettings().displaySurface;
        if (!st.getAudioTracks().length || (kind && kind !== 'browser')) { st.getTracks().forEach(function (t) { t.stop(); }); throw fail('noaudioshare'); }
        return st;
    }

    // player：{now, seek, play, playing}，已經是 2 倍速（rate）
    async function listen(st, player, dur, minGap, onProgress, cancelled) {
        var ctx = new AudioContext(), n = Math.ceil(dur / STEP), db = new Float32Array(n).fill(NaN), onLevel = null, ended = false, watch;
        try {
            await ctx.audioWorklet.addModule(LIB.replace(/vendor\/.*$/, 'smart_cut_meter.js'));
            await ctx.resume();
            var node = new AudioWorkletNode(ctx, 'smart-meter'), hp = ctx.createBiquadFilter(), mute = ctx.createGain();
            hp.type = 'highpass'; hp.frequency.value = 150; mute.gain.value = 0;      // 濾掉冷氣、電流聲；不再放出聲音
            ctx.createMediaStreamSource(new MediaStream(st.getAudioTracks())).connect(hp).connect(node).connect(mute).connect(ctx.destination);
            // 由音量計推動，不用計時器：切到別的分頁時計時器會變慢
            node.port.onmessage = function (e) { if (onLevel) onLevel(e.data); };
            st.getTracks().forEach(function (t) { t.addEventListener('ended', function () { ended = true; }); });

            var hear = function (a, b, step) {      // 從 a 秒聽到 b 秒
                return new Promise(function (done, no) {
                    var t0 = performance.now(), lastT = null, lastAt = 0, ok = false, tried = t0, prev = -1;
                    function finish(err) { onLevel = null; clearInterval(watch); if (err) no(err); else done(); }
                    // 停止分享或音量計沒有回報時也要能結束
                    clearInterval(watch); watch = setInterval(function () { if (cancelled()) finish(fail('cancel')); else if (ended) finish(fail('stopshare')); else if (performance.now() - t0 > 60000) finish(fail('stall')); }, 500);
                    player.seek(a); player.play();
                    onLevel = function (p) {
                        if (cancelled()) return finish(fail('cancel'));
                        if (ended) return finish(fail('stopshare'));
                        var now = performance.now(), t = player.now();
                        if (t !== lastT) { ok = lastT !== null && t > lastT && t - lastT < 3 && t >= a - 1; lastT = t; lastAt = now; if (ok) t0 = now; }
                        if (ok && t >= b) return finish();
                        if (!player.playing() || !ok || now - lastAt > 1000) {      // 緩衝、廣告、被暫停：這段不算，8 秒沒動就再試一次
                            prev = -1;
                            if (t >= dur - 1.5 && t >= a && !player.playing() && now - t0 > 500) return finish();
                            if (now - lastAt > 8000 && now - tried > 8000) { tried = now; player.seek(lastT >= a && lastT < b ? lastT : a); player.play(); }
                            return;
                        }
                        var k = Math.floor((t + (now - lastAt) / 1000 * player.rate()) / STEP), v = Math.max(FLOOR, 10 * Math.log10(p + 1e-12));
                        if (k < 0 || k >= n || k >= b / STEP) return;
                        for (var i = prev >= 0 && k > prev && k - prev < 10 ? prev + 1 : k; i <= k; i++) db[i] = v;
                        prev = k; step(Math.min(b, k * STEP) - a);
                    };
                });
            };
            var pts = points(dur, minGap), started = performance.now(), i;
            for (i = 0; i < pts.length; i++) {
                await hear(pts[i], pts[i] + WIN, function () {});
                onProgress((i + 1) / pts.length * 0.7, (performance.now() - started) / (i + 1) * (pts.length - i - 1) / 1000 + 75);      // 後面仔細聽交界約再 75 秒
            }
            if (!db.some(function (x) { return x > -75; })) throw fail('silent');
            var each = (performance.now() - started) / pts.length / 1000, q = quietAt(db, pts), more = q ? regions(pts, q, dur, minGap, true) : [];
            for (i = 0; i < more.length; i++) {
                await hear(more[i], more[i] + WIN, function () {});
                onProgress(0.7 + (i + 1) / more.length * 0.1, each * (more.length - i - 1) + 75);
            }
            pts = pts.concat(more).sort(function (a, b) { return a - b; }); q = quietAt(db, pts);
            var todo = q ? regions(pts, q, dur, minGap) : [], all = todo.reduce(function (s, x) { return s + x[1] - x[0]; }, 0), got = 0;
            for (i = 0; i < todo.length; i++) {
                var part = 0;
                await hear(todo[i][0], todo[i][1], function (s) { part = s; onProgress(0.8 + 0.2 * (got + part) / all, (all - got - part) / player.rate()); });
                got += todo[i][1] - todo[i][0];
            }
            return {step: STEP, db: fill(db), dur: dur, minGap: minGap};      // minGap：比這個更短的空白沒有仔細聽
        } finally {
            onLevel = null; clearInterval(watch);
            st.getTracks().forEach(function (t) { t.stop(); });
            ctx.close();
        }
    }

    var api = {detect: detect, analyze: analyze, share: share, listen: listen, points: points, regions: regions, fill: fill, quietAt: quietAt, WIN: WIN};
    if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.SmartCut = api;
})(typeof window !== 'undefined' ? window : globalThis);
