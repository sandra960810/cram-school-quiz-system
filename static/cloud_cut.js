/* 雲端課程影片剪輯頁（2026-12-23 使用者要求「做一個類剪輯系統在後台」）
 * 整支影片用切點 B 分成一段一段（B[0]=0、最後一個＝影片長度，單位秒），每段記 keep（保留或刪除）與 title。
 * 時間軸和剪輯軟體一樣（2026-12-23 使用者要求「邊剪，下面的條跟影片要同時更新」）：只畫保留的段落、前後相接，刪除後立刻接合變短，
 * 影片同時跳到接合處；畫面上的時間都是剪輯後的時間（ed()、unEd() 和原片秒數互換），下方清單才寫原片時間。
 * 只記時間，不會更動影片本身；儲存時把保留的段落送回伺服器（classes.cloud_cut）。 */
(function () {
    var root = document.getElementById('ec');
    if (!root) return;
    function $(id) { return document.getElementById(id); }
    var dur = 0, B = [], S = [], sel = 0, undo = [], dirty = false;
    var pos = 0, want = false, seekAt = 0, stopAt = 0;      // pos 是原片秒數
    var line = $('ec-line'), scroll = $('ec-scroll'), msg = $('ec-msg'), nowBox = $('ec-now'), form = $('ec-form');

    function fmt(s) {
        s = Math.max(0, Math.floor(s + 0.001));
        var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
        return (h ? h + ':' + (m < 10 ? '0' : '') : '') + m + ':' + (x < 10 ? '0' : '') + x;
    }
    function parse(t) {        // 5:23、1:05:23、323（秒）
        t = t.replace(/：/g, ':').trim();
        if (!/^\d+(:\d{1,2}){0,2}$/.test(t)) return null;
        return t.split(':').reduce(function (a, x) { return a * 60 + Number(x); }, 0);
    }
    function lock(on) { [].forEach.call(form.querySelectorAll('button'), function (b) { b.disabled = on; }); }      // 載入前、送出後不能按儲存
    function say(t) { msg.textContent = t || ''; }
    function clamp(x, a, b) { return Math.min(b, Math.max(a, x)); }

    // ---- 播放器：影片檔與 YouTube 用同一組操作 ----
    var pl = null, scan = false, fv = $('ec-file');
    if (fv) {
        pl = {now: function () { return fv.currentTime; }, seek: function (t) { fv.currentTime = t; }, play: function () { var p = fv.play(); if (p && p.catch) p.catch(function () { want = false; }); }, pause: function () { fv.pause(); }};
        fv.addEventListener('loadedmetadata', function () { begin(fv.duration); });
        if (fv.readyState >= 1) begin(fv.duration);
        fv.addEventListener('click', function () { $('ec-play').click(); });
        fv.addEventListener('play', function () { want = true; });
        fv.addEventListener('pause', function () { want = false; });
        fv.addEventListener('seeked', function () { pos = fv.currentTime; head(); });
        fv.addEventListener('error', function () { say('影片檔無法播放，請確認檔案。'); });
    } else {
        window.onYouTubeIframeAPIReady = function () {
            var p = new YT.Player('ec-yt', {
                host: 'https://www.youtube-nocookie.com', videoId: root.dataset.yt, width: '100%', height: '100%',
                playerVars: {controls: 0, disablekb: 1, fs: 0, rel: 0, iv_load_policy: 3, playsinline: 1, origin: location.origin},
                events: {
                    onReady: function () {
                        pl = {now: function () { return p.getCurrentTime() || 0; }, seek: function (t) { p.seekTo(t, true); }, play: function () { p.playVideo(); }, pause: function () { p.pauseVideo(); },
                            // 智慧剪輯偵測時用：2 倍速、音量固定，結束後還原
                            playing: function () { return p.getPlayerState() === 1; }, rate: function () { return p.getPlaybackRate() || 1; },
                            fast: function (on) { p.setPlaybackRate(on ? 2 : 1); if (on) { p.unMute(); p.setVolume(100); } }};
                        var n = 0, tm = setInterval(function () {
                            var d = p.getDuration();
                            if (d) { clearInterval(tm); begin(d); } else if (++n === 12) say('請點一下影片播放，載入影片長度後即可剪輯。');
                        }, 250);
                    },
                    // 還沒播放過時移動時間，YouTube 會自己開始播：不是按播放的就停住
                    onStateChange: function (e) {
                        if (!dur || scan) return;
                        if (e.data === 1 && !want) { if (Date.now() - seekAt < 4000) p.pauseVideo(); else want = true; }
                        else if (e.data === 0 || (e.data === 2 && Date.now() - seekAt > 700)) want = false;
                        head();
                    },
                    onError: function (e) {
                        say(e.data === 101 || e.data === 150 ? '這支影片不允許在網站播放（可能是版權封鎖或關閉了嵌入），請到 YouTube 工作室確認。' : '影片無法播放：可能已刪除或設成「私人」，請到 YouTube 改成「不公開」。');
                    }
                }
            });
        };
        var s = document.createElement('script');
        s.src = 'https://www.youtube.com/iframe_api';
        s.onerror = function () { say('無法連線到 YouTube，請重新整理頁面。'); };
        document.head.appendChild(s);
    }
    function seek(t) { if (scan) return; pos = clamp(t, 0, dur); seekAt = Date.now(); if (pl) pl.seek(Math.min(pos, dur - 0.1)); head(true); }
    function play(on) { if (!pl || !dur || scan) return; want = on; if (on) { seekAt = 0; pl.play(); } else { stopAt = 0; pl.pause(); } head(); }
    function go(t, end) { seek(t); play(true); stopAt = end || 0; seekAt = Date.now(); }

    // ---- 剪輯後的時間與原片秒數互換 ----
    function ed(t) { return S.reduce(function (n, x, i) { return x.keep ? n + clamp(t - B[i], 0, B[i + 1] - B[i]) : n; }, 0); }
    function unEd(e) {
        var last = 0;
        for (var i = 0; i < S.length; i++) if (S[i].keep) { if (e < B[i + 1] - B[i]) return B[i] + Math.max(0, e); e -= B[i + 1] - B[i]; last = B[i + 1]; }
        return last - 0.1;
    }
    function snap(t) {      // 落在刪除的段落：移到後面第一個保留的段落；後面沒有就停在最後
        for (var i = at(t); i < S.length; i++) if (S[i].keep) return Math.max(t, B[i]);
        return unEd(dur);
    }

    // ---- 初始：把已存的起訖與剪掉的段落還原成切點 ----
    function begin(d) {
        if (dur || !d || !isFinite(d)) return;
        dur = Math.max(1, Math.floor(d));
        var t0 = clamp(Number(root.dataset.t0), 0, dur), t1 = clamp(Number(root.dataset.t1) || dur, 0, dur), off = JSON.parse(root.dataset.cuts || '[]');
        if (t0) off.push([0, t0]);
        if (t1 < dur) off.push([t1, dur]);
        var pts = {0: 1}; pts[dur] = 1;
        off.forEach(function (c) { c.forEach(function (x) { pts[clamp(x, 0, dur)] = 1; }); });
        B = Object.keys(pts).map(Number).sort(function (a, b) { return a - b; });
        S = B.slice(1).map(function (e, i) { return {keep: !off.some(function (c) { return c[0] <= B[i] && c[1] >= e; }), title: ''}; });
        say(''); lock(false);
        sel = Math.max(0, S.findIndex(function (x) { return x.keep; }));
        draw(); seek(B[sel]);
        setInterval(tick, 100);
        if (root.dataset.view) go(B[sel]);      // 從單元清單按「預覽」進來：直接播剪輯結果
    }

    function tick() {
        if (!want || Date.now() - seekAt < 700) return;
        pos = clamp(pl.now(), 0, dur);
        if (stopAt) { if (pos >= stopAt) { var t = stopAt; play(false); say(''); seek(snap(t)); return; } }
        else if (!S[at(pos)].keep || pos >= dur - 0.2) {      // 播到刪除的段落：直接接到下一段；播完回到開頭
            var n = pos >= dur - 0.2 ? dur : snap(pos);
            if (n > pos && n < dur) seek(n); else { play(false); seek(snap(0)); return; }
        }
        head(true);
    }
    function at(t) { for (var i = 0; i < S.length; i++) if (t < B[i + 1]) return i; return S.length - 1; }

    // ---- 修改（每次先存一份，可以復原）----
    function save() { undo.push(JSON.stringify([B, S])); if (undo.length > 60) undo.shift(); dirty = true; }
    function split(t) {
        t = Math.round(t);
        if (B.indexOf(t) >= 0 || t <= 0 || t >= dur) return false;
        var i = at(t);
        B.splice(i + 1, 0, t); S.splice(i + 1, 0, {keep: S[i].keep, title: ''});
        return true;
    }
    function cutHere() {
        var t = Math.round(pos);
        if (t <= 0 || t >= dur || B.indexOf(t) >= 0) { say('這裡已經是段落的邊界，請先移到要切開的地方。'); return; }
        save(); split(t); sel = at(t); say(''); draw(); seek(t);
    }
    function keptN() { return S.filter(function (x) { return x.keep; }).length; }
    function del(i) {      // 刪除一段：時間軸接合，影片跳到接合處
        if (!S[i].keep) return;
        if (keptN() < 2) { say('至少要保留一段。請先切開，再刪除不要的段落。'); return; }
        save(); S[i].keep = false; say(''); show(snap(B[i]));
    }
    function show(t) { sel = at(t); draw(); seek(t); }
    function trim(before) {       // 刪掉目前位置之前（或之後）的全部
        var t = Math.round(pos), e = ed(t);
        if (before ? e <= 0 : e >= ed(dur)) return;
        if (before ? e >= ed(dur) : e <= 0) { say('這樣會刪掉整支影片，請先移到正確的位置。'); return; }
        save(); split(t);
        S.forEach(function (x, i) { if (before ? B[i + 1] <= t : B[i] >= t) x.keep = false; });
        say(''); show(before ? snap(t) : unEd(dur));
    }
    // 移動第 k 個切點（頭尾兩端改時間＝切開並刪掉外側）
    function move(k, t, quiet) {
        t = Math.round(t);
        if (k === 0) { if (t <= 0 || t >= B[1]) return false; if (!quiet) save(); split(t); S[0].keep = false; sel = 1; return true; }
        if (k === B.length - 1) { if (t >= dur || t <= B[k - 1]) return false; if (!quiet) save(); split(t); S[S.length - 1].keep = false; return true; }
        if (t <= B[k - 1] || t >= B[k + 1] || t === B[k]) return false;
        if (!quiet) save();
        B[k] = t; return true;
    }

    // ---- 畫面 ----
    function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
    function btn(text, fn, cls) { var b = el('button', 'cx-btn sm ' + (cls || ''), text); b.type = 'button'; b.addEventListener('click', function (e) { e.stopPropagation(); fn(); }); return b; }
    var found = [];      // 智慧剪輯找到的空白：{a, b, name}
    var ph = null, wave = null;      // wave：智慧剪輯讀出來的音量圖（整支原片）
    var pps = 1, rows = [];          // 時間軸一秒幾個像素（以原片長度為準，所以刪除後整條會變短）
    // 拖曳中的那一段先用新的起訖畫；縮短時留著空隙，放開才接合
    function drawLine() {
        var w = scroll.clientWidth - 24, z = Math.pow(2, Number($('ec-zoom').value)), all = ed(dur);
        pps = w * z / dur; rows = [];
        line.textContent = ''; line.style.width = w * z + 'px';
        var step = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].filter(function (x) { return x * pps >= 64; })[0] || 3600;
        for (var t = 0; t < dur; t += step) { var k = el('span', 'ec-tick' + (t > all ? ' out' : ''), fmt(t)); k.style.left = t * pps + 'px'; line.appendChild(k); }
        var n = 0, x0 = 0, last = 0;
        S.forEach(function (x, i) {
            if (!x.keep) return;
            n++;
            var a = B[i], b = B[i + 1], before = 0, after = 0;
            if (drag) {
                if (drag.k === i) { if (!drag.both) before = Math.max(0, drag.t - a); a = drag.t; }
                if (drag.k === i + 1 && (drag.both || drag.side)) { if (!drag.both) after = Math.max(0, b - drag.t); b = drag.t; }
            }
            if (drag && drag.k === i && drag.side && !drag.both) { a = B[i]; before = 0; }
            x0 += before * pps;
            var wd = (b - a) * pps, g = el('div', 'ec-seg' + (i === sel ? ' on' : ''));
            g.style.left = x0 + 'px'; g.style.width = Math.max(2, wd - 2) + 'px';
            if (wave) {
                var c = document.createElement('canvas'); c.className = 'ec-wave'; c.width = clamp(Math.round(wd), 1, 1500); c.height = 52;
                c.getContext('2d').drawImage(wave, a / dur * wave.width, 0, Math.max(1, (b - a) / dur * wave.width), 52, 0, 0, c.width, 52); g.appendChild(c);
            }
            if (wd > 46) g.appendChild(el('span', '', '第 ' + n + ' 段' + (wd > 130 ? '　' + fmt(b - a) : '')));
            line.appendChild(g);
            if (B[i] > last) joint(x0, B[i] - last);
            rows.push({i: i, x: x0, w: wd}); last = B[i + 1]; x0 += wd + after * pps;
        });
        if (last < dur) joint(x0, dur - last);
        // 段落邊緣的把手：相鄰的兩段共用一個；其他的左右各一個，往外拉可以把刪掉的部分拉回來
        rows.forEach(function (o, j) {
            var both = S[o.i + 1] && S[o.i + 1].keep;
            if (!(o.i && S[o.i - 1].keep)) handle(o.i, 0, false, o.x);
            handle(o.i + 1, 1, both, o.x + o.w);
        });
        if (!drag) found.forEach(function (f, i) {      // 偵測到的空白標編號；已剪掉的標在接合處
            var a = ed(f.a) * pps, b = ed(f.b) * pps, k = el('div', 'ec-spot' + (isCut(f) ? '' : ' keep'), i + 1); k.style.left = a + 'px'; k.style.width = b - a + 'px'; line.appendChild(k);
        });
        ph = el('div', 'ec-ph'); line.appendChild(ph); head();
    }
    function joint(x, sec) { if (found.length) return; var j = el('span', 'ec-joint', '剪掉 ' + fmt(sec)); j.style.left = x + 'px'; line.appendChild(j); if (x < 30) j.classList.add('l'); }
    function handle(k, side, both, x) {
        var h = el('div', 'ec-h' + (both ? '' : side ? ' r' : ' l')); h.style.left = x - (both ? 1 : 0) + 'px';
        h.dataset.k = k; h.dataset.side = side; h.dataset.both = both ? 1 : ''; h.title = '拖曳調整'; line.appendChild(h);
    }
    var openCut = false;
    function drawList() {
        var box = $('ec-list'), n = 0, many = form.mode.value === 'many', kept = keptN(), gone = el('details', 'ec-gone'), m = 0, lost = 0;
        box.textContent = ''; gone.open = openCut; gone.addEventListener('toggle', function () { openCut = gone.open; });
        var gs = gone.appendChild(el('summary'));
        S.forEach(function (x, i) {
            var len = B[i + 1] - B[i], r = el('div', 'ec-row' + (x.keep ? '' : ' off') + (x.keep && i === sel ? ' on' : '')), a = el('span', 'acts');
            if (!x.keep) {
                m++; lost += len;
                r.appendChild(el('span', '', '原片 ' + fmt(B[i]) + ' 到 ' + fmt(B[i + 1]))); r.appendChild(el('span', 'cx-muted', '長度 ' + fmt(len)));
                a.appendChild(btn('播放確認', function () { look(B[i], B[i + 1]); }));
                a.appendChild(btn('還原這段', function () { save(); x.keep = true; show(B[i]); }));
                r.appendChild(a); gone.appendChild(r); return;
            }
            n++;
            r.appendChild(el('span', 'no', '第 ' + n + ' 段')); r.appendChild(el('span', 'cx-muted', '原片'));
            [i, i + 1].forEach(function (k, j) {
                var w = el('span', 'tm'), f = el('input'); f.type = 'text'; f.value = fmt(B[k]);
                f.setAttribute('aria-label', j ? '結束時間' : '開始時間');
                function set(t) { if (t == null || !move(k, t)) { say('時間請寫成 5:23 這種格式，且不可超過相鄰的段落。'); f.value = fmt(B[k]); return; } say(''); show(j ? t - 0.1 : t); }
                f.addEventListener('change', function () { var t = parse(f.value); if (t !== B[k]) set(t); });
                w.appendChild(btn('−', function () { set(B[k] - 1); })); w.appendChild(f); w.appendChild(btn('＋', function () { set(B[k] + 1); }));
                if (j) r.appendChild(el('span', '', '到'));
                r.appendChild(w);
            });
            r.appendChild(el('span', 'cx-muted', '長度 ' + fmt(len)));
            a.appendChild(btn('播放這段', function () { sel = i; draw(); go(B[i], B[i + 1]); }));
            if (i < S.length - 1 && S[i + 1].keep) a.appendChild(btn('與下一段合併', function () { save(); B.splice(i + 1, 1); S[i].title = S[i].title || S[i + 1].title; S.splice(i + 1, 1); sel = i; draw(); }));
            a.appendChild(btn('刪除這段', function () { del(i); }, 'danger'));
            r.appendChild(a);
            if (many && kept > 1) {
                var t = el('input', 'ttl'); t.type = 'text'; t.maxLength = 100; t.value = x.title;
                t.placeholder = '單元標題（留空則為：' + root.dataset.title + '（' + n + '））';
                t.addEventListener('input', function () { x.title = t.value; dirty = true; });
                r.appendChild(t);
            }
            r.addEventListener('click', function (e) { if (e.target.closest('button,input') || sel === i) return; show(B[i]); });
            box.appendChild(r);
        });
        gs.textContent = '已刪除 ' + m + ' 段，共 ' + fmt(lost) + '（可還原）';
        if (m) box.appendChild(gone);
        $('ec-sum').textContent = '保留 ' + kept + ' 段，共 ' + fmt(ed(dur)) + '（原片 ' + fmt(dur) + '）';
        $('ec-total').textContent = '／ ' + fmt(ed(dur));
        $('ec-undo').disabled = !undo.length; $('ec-dirty').hidden = !dirty;
    }
    function draw() { sel = clamp(sel, 0, S.length - 1); drawLine(); drawList(); drawFound(); }
    function head(follow) {
        if (!ph) return;
        var e = ed(pos), px = e * pps;
        if (drag) rows.forEach(function (o) { if (o.i === drag.k && !drag.side) px = o.x; if (o.i === drag.k - 1 && drag.side) px = o.x + o.w; });
        if (drag) {      // 拖曳中時間也跟著變
            var sum = 0; e = 0;
            rows.forEach(function (o) { if (o.i === drag.k && !drag.side) e = sum; sum += o.w / pps; if (o.i === drag.k - 1 && drag.side) e = sum; });
            $('ec-total').textContent = '／ ' + fmt(sum + 0.01);
        }
        ph.style.left = px + 'px';
        if (document.activeElement !== nowBox) nowBox.value = fmt(e + 0.15);
        $('ec-play').textContent = want ? '暫停' : '播放';
        if (follow && !drag) {      // 放大時間軸時跟著播放位置捲動
            var x = px;
            if (x < scroll.scrollLeft || x > scroll.scrollLeft + scroll.clientWidth - 24) scroll.scrollLeft = x - scroll.clientWidth / 3;
        }
    }

    // ---- 時間軸：點一下跳到那裡；拖曳段落邊緣調整 ----
    var drag = null;
    function edge(d, x) {      // 拖曳到的原片秒數，限制在相鄰段落裡
        var k = d.k, i = d.side ? k - 1 : k;
        var lo = d.side ? B[i] + 1 : k ? B[k - 1] : 0, hi = d.side ? (k < B.length - 1 ? B[k + 1] - (d.both ? 1 : 0) : dur) : B[k + 1] - 1;
        return clamp(Math.round(B[k] + (x - d.x) / pps), lo, hi);
    }
    line.addEventListener('pointerdown', function (e) {
        var h = e.target.closest('.ec-h');
        if (!h || !dur) return;
        e.preventDefault();
        if (want) play(false);
        var k = Number(h.dataset.k), side = Number(h.dataset.side);
        drag = {k: k, side: side, both: !!h.dataset.both, t: B[k], x: e.clientX, id: e.pointerId, last: 0};
        sel = side ? k - 1 : k; line.setPointerCapture(e.pointerId); drawLine();
    });
    line.addEventListener('pointermove', function (e) {
        if (!drag || e.pointerId !== drag.id) return;
        var t = edge(drag, e.clientX);
        if (t === drag.t) return;
        drag.t = t; drawLine();
        if (Date.now() - drag.last > 200) { drag.last = Date.now(); seek(drag.side ? t - 0.1 : t); }      // 影片同步顯示邊緣的畫面
    });
    function drop(e) {
        if (!drag || e.pointerId !== drag.id) return;
        var d = drag, k = d.k, t = d.t; drag = null; clicked = Date.now();
        if (t === B[k]) { draw(); return; }
        save(); say('');
        if (k === 0) { split(t); S[0].keep = false; }
        else if (k === B.length - 1) { split(t); S[S.length - 1].keep = false; }
        else if (t === B[k - 1]) { B.splice(k, 1); S.splice(k - 1, 1); }      // 把前面刪掉的整段拉回來
        else if (t === B[k + 1]) { B.splice(k, 1); S.splice(k, 1); }          // 把後面刪掉的整段拉回來
        else B[k] = t;
        show(d.side ? t - 0.1 : t);
    }
    var clicked = 0;
    line.addEventListener('pointerup', drop);
    line.addEventListener('pointercancel', drop);
    line.addEventListener('click', function (e) {
        if (!dur || Date.now() - clicked < 300) return;
        stopAt = 0; say('');
        show(unEd((e.clientX - line.getBoundingClientRect().left) / pps));
    });

    // ---- 按鈕與鍵盤 ----
    [].forEach.call(root.querySelectorAll('[data-step]'), function (b) { b.addEventListener('click', function () { if (dur) step(Number(b.dataset.step)); }); });
    function step(n) { stopAt = 0; seek(unEd(clamp(Math.round(ed(pos)) + n, 0, ed(dur)))); }
    $('ec-play').addEventListener('click', function () {
        if (!dur) return;
        if (want) { play(false); return; }
        say(''); go(ed(pos) >= ed(dur) - 0.5 ? snap(0) : snap(pos));
    });
    $('ec-del').addEventListener('click', function () { if (dur) del(sel); });
    $('ec-cut').addEventListener('click', function () { if (dur) cutHere(); });
    $('ec-head').addEventListener('click', function () { if (dur) trim(true); });
    $('ec-tail').addEventListener('click', function () { if (dur) trim(false); });
    function back() { if (!undo.length) return; var o = JSON.parse(undo.pop()); B = o[0]; S = o[1]; say(''); show(snap(pos)); }
    $('ec-undo').addEventListener('click', back);
    $('ec-reset').addEventListener('click', function () { if (!dur) return; save(); B = [0, dur]; S = [{keep: true, title: ''}]; say(''); show(pos); });
    $('ec-zoom').addEventListener('input', function () { if (dur) { drawLine(); scroll.scrollLeft = ed(pos) * pps - scroll.clientWidth / 2; } });
    window.addEventListener('resize', function () { if (dur) drawLine(); });
    nowBox.addEventListener('focus', function () { nowBox.select(); });
    nowBox.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); nowBox.blur(); } });
    nowBox.addEventListener('change', function () { var t = parse(nowBox.value); if (t == null || t > ed(dur)) say('時間請寫成 5:23 這種格式，且不可超過剪輯後的長度。'); else { say(''); stopAt = 0; seek(unEd(t)); } });
    [].forEach.call(form.mode, function (r) { r.addEventListener('change', function () { if (dur) drawList(); }); });
    document.addEventListener('keydown', function (e) {
        var tag = e.target.tagName || '';
        if (!dur || /INPUT|SELECT|TEXTAREA|VIDEO/.test(tag) || (e.key === ' ' && /^(BUTTON|A)$/.test(tag))) return;
        if ((e.ctrlKey || e.metaKey) && e.key === 'z') { e.preventDefault(); back(); return; }
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.key === ' ') { e.preventDefault(); $('ec-play').click(); }
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); step((e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 10 : 1)); }
        else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); del(sel); }
        else if (e.key.toLowerCase() === 's') cutHere();
    });

    // ---- 智慧剪輯：依聲音找開頭、結尾、中間休息的空白，直接剪好（可復原、可再手動調整，儲存前都不影響學生）----
    var smart = null, stop = false, sm = $('ec-smart-m'), gapSel = $('ec-gap'), src = $('ec-src'), auto = $('ec-auto'), stopBtn = $('ec-stop');
    function tell(t, bad) { sm.textContent = t; sm.classList.toggle('bad', !!bad); }
    var ERR = {
        browser: '這個瀏覽器不支援智慧剪輯，請改用最新版的 Edge 或 Chrome。', file: '無法讀取這個檔案，請確認是影片檔（mp4、mov、mkv、webm）。',
        noaudio: '這個檔案沒有聲音，無法偵測。', codec: '這個瀏覽器無法讀取這種聲音格式，請改用最新版的 Edge 或 Chrome。', cancel: '已取消偵測。',
        noshare: '這個瀏覽器無法讀取分頁的聲音，請改用電腦版最新的 Edge 或 Chrome。', denied: '尚未允許分享，無法聽到影片的聲音。請再按一次「開始偵測」，並按「允許」或「分享」。',
        noaudioshare: '沒有分享到聲音。請再按一次「開始偵測」，選擇這個分頁，並開啟「同時分享分頁音訊」。', stopshare: '分享已停止，偵測中斷。請再按一次「開始偵測」，完成前不要按「停止共用」。',
        silent: '整支影片都沒有聽到聲音。請確認瀏覽器分頁沒有設成靜音、分享時有開啟分頁音訊，再試一次。',
        stall: '影片無法繼續播放，偵測中斷。請確認網路後再試一次。'
    };
    function busy(on) {
        stopBtn.hidden = !on; if (auto) auto.disabled = on;
        if (src) { src.disabled = on; $('ec-pick').hidden = on; }
        root.classList.toggle('scanning', on); lock(on);
    }
    function drawWave() {
        var n = Math.min(1500, smart.db.length), per = smart.db.length / n, c = document.createElement('canvas'), g = c.getContext('2d');
        c.width = n; c.height = 52; g.fillStyle = getComputedStyle(root).color;
        for (var i = 0; i < n; i++) {
            for (var m = -90, k = Math.floor(i * per); k < (i + 1) * per && k < smart.db.length; k++) if (smart.db[k] > m) m = smart.db[k];
            var h = clamp((m + 60) / 50, 0, 1) * 52; g.fillRect(i, 52 - h, 1, h);
        }
        wave = c;
    }
    // ---- 偵測結果清單：逐一確認每個空白，決定剪掉或保留（2026-12-23 使用者要求「讓剪輯人員能找到哪裡需要剪」）----
    function keptIn(f) {
        return S.reduce(function (n, x, i) { return x.keep ? n + Math.max(0, Math.min(B[i + 1], f.b) - Math.max(B[i], f.a)) : n; }, 0);
    }
    function isCut(f) { return keptIn(f) < (f.b - f.a) / 2; }      // 手動微調過切點也算剪掉
    function setCut(f, off) {
        if (off && !S.some(function (x, i) { return x.keep && (B[i] < f.a || B[i + 1] > f.b); })) { tell('至少要保留一段。', true); return; }
        save(); split(f.a); split(f.b);
        S.forEach(function (x, i) { if (B[i] >= f.a && B[i + 1] <= f.b) x.keep = !off; });
        // 相連、狀態相同又沒填標題的段落接回去，不留多餘的切點
        [f.b, f.a].forEach(function (t) {
            var k = B.indexOf(t);
            if (k > 0 && k < B.length - 1 && S[k - 1].keep === S[k].keep && !S[k].title) { B.splice(k, 1); S.splice(k, 1); }
        });
        say(''); show(snap(f.a));
    }
    function look(a, b) {      // 播放交界處前後幾秒
        if (!pl || !dur) return;
        go(clamp(a, 0, dur), Math.min(b, dur - 0.3)); say('正在播放原片 ' + fmt(a) + ' 到 ' + fmt(b) + ' 供您確認（包含已刪除的部分）');
        $('ec-msg').scrollIntoView({block: 'nearest'});
    }
    function drawFound() {
        var box = $('ec-found'), list = $('ec-found-l'), y = list.scrollTop;
        box.hidden = !found.length; list.textContent = '';
        found.forEach(function (f, i) {
            var off = isCut(f), r = el('div', 'ec-f' + (off ? ' cut' : ''));
            r.appendChild(el('span', 'n', i + 1)); r.appendChild(el('b', 'w', f.name));
            r.appendChild(el('span', 't', fmt(f.a) + ' － ' + fmt(f.b))); r.appendChild(el('span', 'cx-muted', '空白 ' + fmt(f.b - f.a)));
            r.appendChild(el('span', 'st', off ? '已剪掉' : '未剪'));
            var a = el('span', 'acts');
            if (f.a > 0) a.appendChild(btn('看起點', function () { look(f.a - 5, f.a + 6); }));
            if (f.b < dur) a.appendChild(btn('看終點', function () { look(f.b - 5, f.b + 6); }));
            a.appendChild(btn(off ? '保留這段' : '剪掉這段', function () { setCut(f, !off); }, off ? '' : 'danger'));
            r.appendChild(a); list.appendChild(r);
        });
        list.scrollTop = y;
    }
    function applySmart() {
        var r = window.SmartCut.detect(smart.db, smart.step, dur, Number(gapSel.value));
        found = [];
        if (!r) { tell('分不出上課與空白的聲音，請改用手動剪輯。', true); draw(); return; }
        if (r.head) found.push({a: 0, b: r.head, name: '開頭'});
        r.gaps.forEach(function (c) { found.push({a: c[0], b: c[1], name: '中間休息'}); });
        if (smart.minGap) r.short = [];      // 跳著聽的影片，較短的空白不準，不列
        r.short.forEach(function (c) { found.push({a: c[0], b: c[1], name: '較短的空白'}); });
        if (r.tail) found.push({a: dur - r.tail, b: dur, name: '結尾'});
        found.sort(function (a, b) { return a.a - b.a; });
        var more = r.short.length ? '另有 ' + r.short.length + ' 處較短的空白未剪，請在下方確認是否需要剪。' : '';
        if (!r.cuts.length) { tell(more ? '沒有找到開頭、結尾或超過 ' + gapSel.selectedOptions[0].text + '的空白。' + more : '沒有找到需要剪掉的空白。'); draw(); return; }
        play(false); save();
        var pts = [0, dur];
        r.cuts.forEach(function (c) { c.forEach(function (x) { if (pts.indexOf(x) < 0) pts.push(x); }); });
        B = pts.sort(function (a, b) { return a - b; });
        S = B.slice(1).map(function (e, i) { return {keep: !r.cuts.some(function (c) { return c[0] <= B[i] && c[1] >= e; }), title: ''}; });
        sel = Math.max(0, S.findIndex(function (x) { return x.keep; }));
        var t = [], rest = r.gaps.reduce(function (a, c) { return a + c[1] - c[0]; }, 0);
        if (r.head) t.push('開頭 ' + fmt(r.head));
        if (r.gaps.length) t.push('中間 ' + r.gaps.length + ' 段共 ' + fmt(rest));
        if (r.tail) t.push('結尾 ' + fmt(r.tail));
        tell('已剪掉' + t.join('、') + '。' + more);
        say(''); draw(); seek(B[sel]);
    }
    function smartRun(from) {
        if (!dur) { tell('影片尚未載入完成，請稍候再試。', true); return; }
        stop = false; busy(true); tell('偵測中… 0%');
        window.SmartCut.analyze(from, function (p) { tell('偵測中… ' + Math.floor(p * 100) + '%'); }, function (d) {
            if (Math.abs(d - dur) > 3) { var e = new Error('dur'); e.code = 'dur'; e.d = d; throw e; }
        }, function () { return stop; }).then(function (r) { smart = r; drawWave(); applySmart(); }).catch(function (e) {
            tell(e.code === 'dur' ? '檔案長度（' + fmt(e.d) + '）和這支影片（' + fmt(dur) + '）不同，請選擇上傳到 YouTube 的同一個檔案。' : ERR[e.code] || '偵測失敗，請再試一次或改用手動剪輯。', e.code !== 'cancel');
        }).then(function () { busy(false); if (src) src.value = ''; });
    }
    // YouTube 影片：聽這個分頁播放的聲音（分享視窗一定要在 click 裡直接叫出來）
    function smartListen() {
        if (!dur) { tell('影片尚未載入完成，請稍候再試。', true); return; }
        var gap = Number(gapSel.value);
        play(false); stop = false; busy(true); tell('請在瀏覽器詢問時按「允許」或「分享」。');
        window.SmartCut.share().then(function (st) {
            scan = true; pl.fast(true); tell('偵測中… 0%');
            return window.SmartCut.listen(st, pl, dur, gap, function (p, left) {
                tell('偵測中… ' + Math.floor(p * 100) + '%，約剩 ' + (left > 90 ? Math.ceil(left / 60) + ' 分鐘' : '1 分鐘內') + '。影片會自動跳著播放，請保持此分頁開啟。');
            }, function () { return stop; });
        }).then(function (r) { done(); smart = r; drawWave(); applySmart(); }).catch(function (e) { done(); tell(ERR[e.code] || '偵測失敗，請再試一次或改用手動剪輯。', e.code !== 'cancel'); });
        function done() { if (scan) { scan = false; pl.fast(false); pl.pause(); want = false; seek(pos); } busy(false); }
    }
    if (src) src.addEventListener('change', function () { if (src.files.length) smartRun(src.files[0]); });
    if (auto) auto.addEventListener('click', function () { if (root.dataset.yt) smartListen(); else smartRun(root.dataset.file); });
    stopBtn.addEventListener('click', function () { stop = true; });
    gapSel.addEventListener('change', function () {      // 已讀過聲音：換長度直接重算；YouTube 改成更短的空白要重新聽
        if (!smart || !stopBtn.hidden) return;
        if (smart.minGap && Number(gapSel.value) < smart.minGap) tell('要找較短的空白，請再按一次「開始偵測」。'); else applySmart();
    });

    form.addEventListener('submit', function (e) {
        var out = [];
        S.forEach(function (x, i) { if (x.keep) out.push({s: B[i], e: B[i + 1], title: x.title}); });
        if (form.mode.value === 'many' && out.length < 2) { e.preventDefault(); say('要分成多個單元，請先切開並保留兩段以上。'); msg.scrollIntoView({block: 'center'}); return; }
        var most = Number(form.mode.value === 'many' ? root.dataset.max : root.dataset.keep);
        if (out.length > most) { e.preventDefault(); say('一次最多 ' + most + ' 段。'); msg.scrollIntoView({block: 'center'}); return; }
        form.segs.value = JSON.stringify(out); form.dur.value = dur; dirty = false; lock(true);
        form.publish.value = e.submitter && e.submitter.dataset.publish || '';
    });
    window.addEventListener('beforeunload', function (e) { 
        if (!dirty) return;
        e.preventDefault(); e.returnValue = '';
        // 選「留在這頁」時，把 ui.js 換頁淡出的樣式拿掉，不然畫面是空的
        setTimeout(function () { document.body.classList.remove('ui-leaving'); }, 300);
    });
    window.addEventListener('pageshow', function (e) { if (e.persisted && dur) lock(false); });
})();
