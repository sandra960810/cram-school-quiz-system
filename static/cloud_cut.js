/* 雲端課程影片剪輯頁（2026-12-23 使用者要求「做一個類剪輯系統在後台」）
 * 整支影片用切點 B 分成一段一段（B[0]=0、最後一個＝影片長度，單位秒），每段記 keep（保留或刪除）與 title。
 * 只記時間，不會更動影片本身；儲存時把保留的段落送回伺服器（classes.cloud_cut）。 */
(function () {
    var root = document.getElementById('ec');
    if (!root) return;
    function $(id) { return document.getElementById(id); }
    var dur = 0, B = [], S = [], sel = 0, undo = [], dirty = false;
    var pos = 0, want = false, preview = false, seekAt = 0, stopAt = 0;
    var inKeep = false;      // 正在播保留的段落：播到刪除的段落就跳過，和學生看到的一樣（游標自己移進刪除的段落則照常播放，方便檢查）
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
    var pl = null, fv = $('ec-file');
    if (fv) {
        pl = {now: function () { return fv.currentTime; }, seek: function (t) { fv.currentTime = t; }, play: function () { var p = fv.play(); if (p && p.catch) p.catch(function () { want = false; }); }, pause: function () { fv.pause(); }};
        fv.addEventListener('loadedmetadata', function () { begin(fv.duration); });
        if (fv.readyState >= 1) begin(fv.duration);
        fv.addEventListener('play', function () { want = true; });
        fv.addEventListener('pause', function () { want = false; });
        fv.addEventListener('seeking', function () { if (dur) inKeep = S[at(fv.currentTime)].keep; });
        fv.addEventListener('seeked', function () { pos = fv.currentTime; head(); });
        fv.addEventListener('error', function () { say('影片檔無法播放，請確認檔案。'); });
    } else {
        window.onYouTubeIframeAPIReady = function () {
            var p = new YT.Player('ec-yt', {
                host: 'https://www.youtube-nocookie.com', videoId: root.dataset.yt, width: '100%', height: '100%',
                playerVars: {controls: 0, disablekb: 1, fs: 0, rel: 0, iv_load_policy: 3, playsinline: 1, origin: location.origin},
                events: {
                    onReady: function () {
                        pl = {now: function () { return p.getCurrentTime() || 0; }, seek: function (t) { p.seekTo(t, true); }, play: function () { p.playVideo(); }, pause: function () { p.pauseVideo(); }};
                        var n = 0, tm = setInterval(function () {
                            var d = p.getDuration();
                            if (d) { clearInterval(tm); begin(d); } else if (++n === 12) say('請點一下影片播放，載入影片長度後即可剪輯。');
                        }, 250);
                    },
                    // 還沒播放過時移動時間，YouTube 會自己開始播：不是按播放的就停住
                    onStateChange: function (e) {
                        if (!dur) return;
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
    function seek(t) { pos = clamp(t, 0, dur); seekAt = Date.now(); inKeep = S[at(pos)].keep; if (pl) pl.seek(Math.min(pos, dur - 0.1)); head(true); }
    function play(on) { if (!pl || !dur) return; want = on; if (on) { seekAt = 0; pl.play(); } else { stopAt = 0; pl.pause(); } head(); }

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
        if (root.dataset.view) $('ec-prev').click();      // 從單元清單按「預覽」進來：直接播剪輯結果
    }

    function tick() {
        if (!want || Date.now() - seekAt < 700) return;
        pos = clamp(pl.now(), 0, dur);
        if (stopAt && pos >= stopAt) { var t = stopAt; play(false); seek(t); return; }
        var i = at(pos);
        if (S[i].keep) inKeep = true;
        else if (!stopAt && (preview || inKeep)) {
            var j = i; while (j < S.length && !S[j].keep) j++;
            if (j === S.length) { preview = false; play(false); seek(B[S.findIndex(function (x) { return x.keep; })]); return; }      // 播完回到開頭
            seek(B[j]);
        }
        if (pos >= dur - 0.2) { preview = false; play(false); }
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
        save(); split(t); sel = at(t); say(''); draw();
    }
    function trim(before) {       // 刪掉目前位置之前（或之後）的全部
        var t = Math.round(pos);
        if (before ? t <= 0 : t >= dur) return;
        if (before ? t >= dur : t <= 0) { say('這樣會刪掉整支影片，請先移到正確的位置。'); return; }
        save(); split(t);
        S.forEach(function (x, i) { if (before ? B[i + 1] <= t : B[i] >= t) x.keep = false; });
        var i = before ? at(t) : at(t - 0.5);
        S[i].keep = true; sel = i; say(''); draw();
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
    function pct(t) { return t / dur * 100 + '%'; }
    function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
    function btn(text, fn, cls) { var b = el('button', 'cx-btn sm ' + (cls || ''), text); b.type = 'button'; b.addEventListener('click', function (e) { e.stopPropagation(); fn(); }); return b; }
    var found = [];      // 智慧剪輯找到的空白：{a, b, name}
    var ph = null, wave = null;      // wave：智慧剪輯讀出來的音量圖
    function drawLine() {
        var w = scroll.clientWidth - 24, z = Math.pow(2, Number($('ec-zoom').value));
        line.textContent = ''; line.style.width = w * z + 'px';
        var step = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].filter(function (x) { return x / dur * w * z >= 64; })[0] || 3600;
        for (var t = 0; t < dur; t += step) { var k = el('span', 'ec-tick', fmt(t)); k.style.left = pct(t); line.appendChild(k); }
        var n = 0;
        S.forEach(function (x, i) {
            if (x.keep) n++;
            var g = el('div', 'ec-seg' + (x.keep ? '' : ' off') + (i === sel ? ' on' : ''), x.keep ? '第 ' + n + ' 段' : '刪除');
            g.style.left = pct(B[i]); g.style.width = pct(B[i + 1] - B[i]); line.appendChild(g);
            if (i) { var h = el('div', 'ec-h'); h.style.left = pct(B[i]); h.dataset.k = i; h.title = '拖曳調整 ' + fmt(B[i]); line.appendChild(h); }
        });
        if (wave) line.appendChild(wave);
        found.forEach(function (f, i) {      // 偵測到的空白在時間軸上標編號
            var k = el('div', 'ec-spot' + (isCut(f) ? '' : ' keep'), i + 1); k.style.left = pct(f.a); k.style.width = pct(f.b - f.a); line.appendChild(k);
        });
        ph = el('div', 'ec-ph'); line.appendChild(ph); head();
    }
    function drawList() {
        var box = $('ec-list'), n = 0, many = form.mode.value === 'many', kept = S.filter(function (x) { return x.keep; });
        box.textContent = '';
        S.forEach(function (x, i) {
            if (x.keep) n++;
            var r = el('div', 'ec-row' + (x.keep ? '' : ' off') + (i === sel ? ' on' : ''));
            r.appendChild(el('span', 'no', x.keep ? '第 ' + n + ' 段' : '已刪除'));
            [i, i + 1].forEach(function (k, j) {
                var w = el('span', 'tm'), f = el('input'); f.type = 'text'; f.value = fmt(B[k]);
                f.setAttribute('aria-label', j ? '結束時間' : '開始時間');
                function set(t) { if (t == null || !move(k, t)) { say('時間請寫成 5:23 這種格式，且不可超過相鄰的段落。'); f.value = fmt(B[k]); return; } say(''); draw(); seek(t); }
                f.addEventListener('change', function () { var t = parse(f.value); if (t !== B[k]) set(t); });
                w.appendChild(btn('−', function () { set(B[k] - 1); })); w.appendChild(f); w.appendChild(btn('＋', function () { set(B[k] + 1); }));
                if (j) r.appendChild(el('span', '', '到'));
                r.appendChild(w);
            });
            r.appendChild(el('span', 'cx-muted', '長度 ' + fmt(B[i + 1] - B[i])));
            var a = el('span', 'acts');
            a.appendChild(btn('播放這段', function () { sel = i; preview = false; seek(B[i]); play(true); stopAt = B[i + 1]; seekAt = Date.now(); draw(); }));
            if (i < S.length - 1) a.appendChild(btn('與下一段合併', function () { save(); B.splice(i + 1, 1); S[i].keep = S[i].keep || S[i + 1].keep; S[i].title = S[i].title || S[i + 1].title; S.splice(i + 1, 1); sel = i; draw(); }));
            a.appendChild(x.keep ? btn('刪除這段', function () {
                if (kept.length < 2) { say('至少要保留一段。'); return; }
                save(); x.keep = false; sel = i; say(''); draw();
            }, 'danger') : btn('還原這段', function () { save(); x.keep = true; sel = i; draw(); }));
            r.appendChild(a);
            if (many && x.keep && kept.length > 1) {
                var t = el('input', 'ttl'); t.type = 'text'; t.maxLength = 100; t.value = x.title;
                t.placeholder = '單元標題（留空則為：' + root.dataset.title + '（' + n + '））';
                t.addEventListener('input', function () { x.title = t.value; dirty = true; });
                r.appendChild(t);
            }
            r.addEventListener('click', function (e) { if (e.target.closest('button,input') || sel === i) return; sel = i; seek(B[i]); draw(); });
            box.appendChild(r);
        });
        var sum = 0; S.forEach(function (x, i) { if (x.keep) sum += B[i + 1] - B[i]; });
        $('ec-sum').textContent = '保留 ' + kept.length + ' 段，共 ' + fmt(sum) + '（原片 ' + fmt(dur) + '）';
        $('ec-undo').disabled = !undo.length;
    }
    function draw() { sel = clamp(sel, 0, S.length - 1); drawLine(); drawList(); drawFound(); }
    function head(follow) {
        if (!ph) return;
        ph.style.left = pct(pos);
        if (document.activeElement !== nowBox) nowBox.value = fmt(pos);
        $('ec-play').textContent = want && !preview ? '暫停' : '播放';
        $('ec-prev').textContent = want && preview ? '停止預覽' : '預覽剪輯結果';
        if (follow && !drag) {      // 放大時間軸時跟著播放位置捲動
            var x = pos / dur * line.offsetWidth;
            if (x < scroll.scrollLeft || x > scroll.scrollLeft + scroll.clientWidth - 24) scroll.scrollLeft = x - scroll.clientWidth / 3;
        }
    }

    // ---- 時間軸：點一下跳到那裡；拖曳切點調整 ----
    var drag = null;
    function tOf(e) { var r = line.getBoundingClientRect(); return (e.clientX - r.left) / r.width * dur; }
    line.addEventListener('pointerdown', function (e) {
        var h = e.target.closest('.ec-h');
        if (!h || !dur) return;
        e.preventDefault();
        if (want) play(false);
        drag = {k: Number(h.dataset.k), id: e.pointerId, moved: false, last: 0, old: JSON.stringify([B, S])};
        line.setPointerCapture(e.pointerId);
    });
    line.addEventListener('pointermove', function (e) {
        if (!drag || e.pointerId !== drag.id) return;
        var t = clamp(Math.round(tOf(e)), B[drag.k - 1] + 1, B[drag.k + 1] - 1);
        if (t === B[drag.k]) return;
        B[drag.k] = t; drag.moved = true; pos = t; drawLine(); nowBox.value = fmt(t);
        if (Date.now() - drag.last > 250) { drag.last = Date.now(); seek(t); }
    });
    function drop(e) {
        if (!drag || e.pointerId !== drag.id) return;
        var d = drag; drag = null; clicked = Date.now();
        if (d.moved) { undo.push(d.old); dirty = true; seek(B[d.k]); draw(); }
    }
    var clicked = 0;
    line.addEventListener('pointerup', drop);
    line.addEventListener('pointercancel', drop);
    line.addEventListener('click', function (e) {
        if (!dur || Date.now() - clicked < 300) return;
        preview = false; stopAt = 0;
        var t = clamp(tOf(e), 0, dur); sel = at(t); seek(t); draw();
    });

    // ---- 按鈕與鍵盤 ----
    [].forEach.call(root.querySelectorAll('[data-step]'), function (b) { b.addEventListener('click', function () { if (dur) { stopAt = 0; seek(Math.round(pos) + Number(b.dataset.step)); } }); });
    $('ec-play').addEventListener('click', function () { var on = !(want && !preview); preview = false; stopAt = 0; if (on && pos >= dur - 0.5) seek(0); play(on); });
    $('ec-prev').addEventListener('click', function () {
        if (!dur) return;
        if (want && preview) { preview = false; play(false); return; }
        stopAt = 0;
        var last = S.length - 1; while (last > 0 && !S[last].keep) last--;
        var i = at(pos);
        if (i > last || pos >= B[last + 1] - 1) i = 0;      // 已經在最後面：從頭預覽
        while (!S[i].keep) i++;
        if (!(pos >= B[i] && pos < B[i + 1])) seek(B[i]);
        preview = true; play(true);
    });
    $('ec-cut').addEventListener('click', function () { if (dur) cutHere(); });
    $('ec-head').addEventListener('click', function () { if (dur) trim(true); });
    $('ec-tail').addEventListener('click', function () { if (dur) trim(false); });
    function back() { if (!undo.length) return; var o = JSON.parse(undo.pop()); B = o[0]; S = o[1]; say(''); draw(); }
    $('ec-undo').addEventListener('click', back);
    $('ec-reset').addEventListener('click', function () { if (!dur) return; save(); B = [0, dur]; S = [{keep: true, title: ''}]; sel = 0; say(''); draw(); });
    $('ec-zoom').addEventListener('input', function () { if (dur) { drawLine(); scroll.scrollLeft = pos / dur * line.offsetWidth - scroll.clientWidth / 2; } });
    window.addEventListener('resize', function () { if (dur) drawLine(); });
    nowBox.addEventListener('focus', function () { nowBox.select(); });
    nowBox.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); nowBox.blur(); } });
    nowBox.addEventListener('change', function () { var t = parse(nowBox.value); if (t == null || t > dur) say('時間請寫成 5:23 這種格式，且不可超過影片長度。'); else { say(''); stopAt = 0; seek(t); } });
    [].forEach.call(form.mode, function (r) { r.addEventListener('change', function () { if (dur) drawList(); }); });
    document.addEventListener('keydown', function (e) {
        var tag = e.target.tagName || '';
        if (!dur || /INPUT|SELECT|TEXTAREA|VIDEO/.test(tag) || (e.key === ' ' && /^(BUTTON|A)$/.test(tag))) return;
        if ((e.ctrlKey || e.metaKey) && e.key === 'z') { e.preventDefault(); back(); return; }
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.key === ' ') { e.preventDefault(); $('ec-play').click(); }
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); seek(Math.round(pos) + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 10 : 1)); }
        else if (e.key.toLowerCase() === 's') cutHere();
    });

    // ---- 智慧剪輯：依聲音找開頭、結尾、中間休息的空白，直接剪好（可復原、可再手動調整，儲存前都不影響學生）----
    var smart = null, stop = false, sm = $('ec-smart-m'), gapSel = $('ec-gap'), src = $('ec-src'), auto = $('ec-auto'), stopBtn = $('ec-stop');
    function tell(t, bad) { sm.textContent = t; sm.classList.toggle('bad', !!bad); }
    var ERR = {
        browser: '這個瀏覽器不支援智慧剪輯，請改用最新版的 Edge 或 Chrome。', file: '無法讀取這個檔案，請確認是影片檔（mp4、mov、mkv、webm）。',
        noaudio: '這個檔案沒有聲音，無法偵測。', codec: '這個瀏覽器無法讀取這種聲音格式，請改用最新版的 Edge 或 Chrome。', cancel: '已取消偵測。'
    };
    function busy(on) {
        stopBtn.hidden = !on; if (auto) auto.disabled = on;
        if (src) { src.disabled = on; $('ec-pick').hidden = on; }
    }
    function drawWave() {
        var n = Math.min(1500, smart.db.length), per = smart.db.length / n, c = document.createElement('canvas'), g = c.getContext('2d');
        c.className = 'ec-wave'; c.width = n; c.height = 52; g.fillStyle = getComputedStyle(root).color;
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
        sel = at(f.a); say(''); draw(); seek(f.a);
    }
    function look(a, b) {      // 播放交界處前後幾秒
        if (!pl || !dur) return;
        preview = false; a = clamp(a, 0, dur); sel = at(a); seek(a); play(true); stopAt = Math.min(b, dur); seekAt = Date.now();
        draw(); $('ec-msg').scrollIntoView({block: 'nearest'});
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
        r.short.forEach(function (c) { found.push({a: c[0], b: c[1], name: '較短的空白'}); });
        if (r.tail) found.push({a: dur - r.tail, b: dur, name: '結尾'});
        found.sort(function (a, b) { return a.a - b.a; });
        var more = r.short.length ? '另有 ' + r.short.length + ' 處較短的空白未剪，請在下方確認是否需要剪。' : '';
        if (!r.cuts.length) { tell(more ? '沒有找到開頭、結尾或超過 ' + gapSel.value / 60 + ' 分鐘的空白。' + more : '沒有找到需要剪掉的空白。'); draw(); return; }
        play(false); preview = false; save();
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
    if (src) src.addEventListener('change', function () { if (src.files.length) smartRun(src.files[0]); });
    if (auto) auto.addEventListener('click', function () { smartRun(root.dataset.file); });
    stopBtn.addEventListener('click', function () { stop = true; });
    gapSel.addEventListener('change', function () { if (smart && stopBtn.hidden) applySmart(); });      // 已讀過聲音：換長度直接重算

    form.addEventListener('submit', function (e) {
        var out = [];
        S.forEach(function (x, i) { if (x.keep) out.push({s: B[i], e: B[i + 1], title: x.title}); });
        if (form.mode.value === 'many' && out.length < 2) { e.preventDefault(); say('要分成多個單元，請先切開並保留兩段以上。'); msg.scrollIntoView({block: 'center'}); return; }
        if (out.length > Number(root.dataset.max)) { e.preventDefault(); say('一次最多 ' + root.dataset.max + ' 段。'); msg.scrollIntoView({block: 'center'}); return; }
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
