/* 雲端課程播放器（2026-12-21 使用者要求「讓學生沒辦法複製影片連結」，選「播放器加遮罩＋浮水印」）
 * YouTube 影片：用 IFrame API 播放、不顯示 YouTube 自己的控制列（controls=0），整個畫面蓋一層透明遮罩，
 * 學生點不到 YouTube 標誌、標題、「在 YouTube 上觀看」與片尾推薦，右鍵也關掉；播放、進度、速度、音量、全螢幕改用系統自己的按鈕。
 * 影片上飄著學生姓名與學號的浮水印，每隔一段時間換位置，轉傳或錄影查得到是誰。
 * 網頁原始碼不放影片代碼，按下播放才向系統索取（2027-01-02 使用者要求）；懂電腦的人播放時仍查得到，這只擋一般學生。
 * 裁切（2026-12-23）：data-t0／data-t1 是只播的那一段（秒，0＝不限）；YouTube 的時間、進度、試看都從 t0 當 0:00 算，播到 t1 就結束。
 * 剪掉的中間段落：data-cuts（[[起, 訖], …] 影片秒數），播到就跳過，時間與長度都不算進去。
 * 頁面元素：.cp（data-play 索取影片代碼的網址、data-key 頁面代碼），裡面 .cp-yt、.cp-shield、.cp-wm、.cp-bar。 */
(function () {
    var box = document.querySelector('.cp');
    if (!box) return;
    var wm = box.querySelector('.cp-wm');

    // 浮水印：每 12 秒換一個位置（影片檔、YouTube 都有）
    function moveWm() {
        if (!wm) return;
        var w = box.clientWidth - wm.offsetWidth - 16, h = box.clientHeight - wm.offsetHeight - 70;
        wm.style.left = Math.max(8, Math.random() * w) + 'px';
        wm.style.top = Math.max(8, Math.random() * h) + 'px';
    }
    moveWm();
    setInterval(moveWm, 12000);
    box.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    // 免費試看（2026-12-21 使用者要求）：data-preview 秒數以內不扣堂，播到那裡或往後拖就暫停並詢問；確定才送出扣堂
    var preview = parseInt(box.dataset.preview || '0', 10) || 0, startAt = parseInt(box.dataset.start || '0', 10) || 0;
    var gate = box.querySelector('.cp-gate'), charge = document.querySelector('.cp-charge'), onGate = null;
    var T0 = parseInt(box.dataset.t0 || '0', 10) || 0, T1 = parseInt(box.dataset.t1 || '0', 10) || 0;
    var CUTS = JSON.parse(box.dataset.cuts || '[]'), jumped = 0, jumpTo = -1;
    // 影片本身的秒數 → 學生看到的秒數（扣掉開頭與剪掉的段落）
    function virt(abs) {
        var t = abs - T0;
        CUTS.forEach(function (c) { if (abs > c[0]) t -= Math.min(abs, c[1]) - c[0]; });
        return Math.max(0, t);
    }
    // 學生看到的秒數 → 影片本身的秒數
    function real(t) {
        var abs = T0 + Math.max(0, t);
        CUTS.forEach(function (c) { if (abs >= c[0]) abs += c[1] - c[0]; });
        return abs;
    }
    // 現在播到剪掉的段落裡：回傳要跳到哪一秒；剛跳過、播放器還沒反應時不重複跳
    function skip(abs) {
        var hit = CUTS.filter(function (c) { return abs >= c[0] - 0.05 && abs < c[1] - 0.3; })[0];
        if (!hit || (jumpTo === hit[1] && Date.now() - jumped < 1500)) return 0;
        jumped = Date.now(); jumpTo = hit[1];
        return hit[1];
    }
    function showGate() {
        if (!gate || !gate.hidden) return;
        gate.hidden = false;
        if (onGate) onGate();
    }
    if (gate) {
        var ok = gate.querySelector('.cp-ok');      // 堂數不足時只有「關閉」
        if (ok) ok.addEventListener('click', function () {
            this.disabled = true; this.textContent = '處理中…';
            if (charge) charge.submit();
        });
        gate.querySelector('.cp-no').addEventListener('click', function () { gate.hidden = true; });
    }
    function over(t) { return preview && t >= preview; }      // t：從裁切起點算的秒數
    // 倒退／快進 10 秒（2026-12-31 使用者要求「要可以快進10秒」）：和拖進度列同一套，剪掉的段落不算、超過試看時間照樣先詢問。
    // 連按時播放器還沒跳到，從上一次要去的地方接著算
    var aim = 0, aimAt = 0;
    function jumpTime(d, cur, end) {
        var t = Math.max(0, Math.min((Date.now() - aimAt < 800 ? aim : cur) + d, end));
        aim = t; aimAt = Date.now();
        return t;
    }
    function onSkip(fn) {
        document.querySelectorAll('.cp-skip').forEach(function (b) { b.addEventListener('click', function () { fn(parseInt(b.dataset.d, 10)); }); });
    }

    // 影片檔：用瀏覽器內建播放器，播到試看時間或往後拖就停下詢問
    var fv = box.querySelector('video');
    if (fv) {
        if (T0 || startAt || CUTS.length) fv.addEventListener('loadedmetadata', function () { fv.currentTime = real(startAt); }, {once: true});
        var guard = function () {
            if (T0 && fv.currentTime < T0 - 0.5) { fv.currentTime = T0; return; }
            if (over(virt(fv.currentTime))) { fv.pause(); fv.currentTime = real(preview - 1); showGate(); return; }
            var to = skip(fv.currentTime);
            if (to) { fv.currentTime = to; return; }
            if (T1 && fv.currentTime > T1) { fv.pause(); fv.currentTime = T1; }
        };
        if (T0 || T1 || CUTS.length || preview) {
            fv.addEventListener('timeupdate', guard);
            fv.addEventListener('seeking', guard);
            fv.addEventListener('play', function () {
                if (gate && !gate.hidden) fv.pause();
                else if (T1 && fv.currentTime >= T1 - 0.3) fv.currentTime = real(0);      // 播完再按播放：回到裁切起點
            });
        }
        onSkip(function (d) {
            if (!fv.duration || (gate && !gate.hidden)) return;
            var t = jumpTime(d, virt(fv.currentTime), virt(T1 ? Math.min(T1, fv.duration) : fv.duration));
            if (over(t)) { aimAt = 0; fv.pause(); fv.currentTime = real(preview - 1); showGate(); return; }
            fv.currentTime = real(t);
        });
    }

    if (!box.dataset.play) return;

    var shield = box.querySelector('.cp-shield'), bar = box.querySelector('.cp-bar');
    var btn = bar.querySelector('.cp-play'), seek = bar.querySelector('.cp-seek'), tm = bar.querySelector('.cp-time'),
        spd = bar.querySelector('.cp-speed'), mute = bar.querySelector('.cp-mute'), full = bar.querySelector('.cp-full'),
        prev = bar.querySelector('.cp-prev'), next = bar.querySelector('.cp-next'), cover = box.querySelector('.cp-cover');
    var msg = box.querySelector('.cp-msg'), asking = false;
    var player = null, ready = false, dragging = false, started = false;

    function fmt(s) {
        s = Math.max(0, Math.floor(s || 0));
        var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
        return (h ? h + ':' + (m < 10 ? '0' : '') : '') + m + ':' + (x < 10 ? '0' : '') + x;
    }
    // 裁切後的時間：全部以 T0 當 0:00，剪掉的段落不算
    function now() { return virt(player.getCurrentTime() || 0); }
    function total() { var d = player.getDuration() || 0; return d ? virt(T1 ? Math.min(T1, d) : d) : 0; }
    function go(t) { player.seekTo(real(t), true); }
    function atEnd() { return T1 && total() && now() >= total() - 0.05; }
    function playing() { return ready && [1, 3].indexOf(player.getPlayerState()) >= 0; }
    function toggle() {
        if (!ready) { ask(); return; }
        if (playing()) { player.pauseVideo(); return; }
        if (over(now())) { showGate(); return; }
        if (atEnd() || ((T0 || CUTS.length) && player.getPlayerState() === 0)) go(0);
        player.playVideo();
        // iPhone 有時不准網頁替影片按播放：1.5 秒還沒開始就讓學生直接點影片中間的播放鍵一次（只開放中間，標誌與標題照樣蓋住）
        setTimeout(function () { if (!playing()) box.classList.add('cp-tap'); }, 1500);
    }
    function jump(d) {
        if (!ready || !total() || (gate && !gate.hidden)) return;
        var t = jumpTime(d, now(), total());
        if (over(t)) { aimAt = 0; showGate(); return; }
        go(t);
    }
    onSkip(jump);
    onGate = function () { if (ready) { player.pauseVideo(); go(preview - 1); } };
    function sync() {
        if (!ready) return;
        var st = player.getPlayerState(), d = total(), t = Math.min(now(), d || Infinity);
        if (over(t) && (st === 1 || st === 3)) { showGate(); return; }
        var to = st === 1 && !atEnd() ? skip(player.getCurrentTime() || 0) : 0;
        if (to) { player.seekTo(to, true); return; }
        if (atEnd() && st === 1) { player.pauseVideo(); box.classList.add('cp-ended'); }
        btn.textContent = (st === 1 || st === 3) ? '❚❚' : '▶';
        btn.setAttribute('aria-label', (st === 1 || st === 3) ? '暫停' : '播放');
        if (!dragging && d) seek.value = Math.round(t / d * 1000);
        tm.textContent = fmt(t) + ' / ' + fmt(d);
        mute.textContent = player.isMuted() ? '靜音' : '音量';
    }
    function onState(e) {
        if (e.data === 1 || e.data === 3) { box.classList.remove('cp-tap'); started = true; if (cover) { cover.hidden = true; cover.style.display = 'none'; } }
        box.classList.toggle('cp-ended', e.data === 0 || (e.data === 2 && !!atEnd()));
        box.classList.toggle('cp-paused', started && e.data === 2);
        sync();
    }

    // 按下播放才載入 YouTube 程式、索取影片代碼；失敗時寫明原因，再按一次會重試
    function api() {
        if (window.YT && window.YT.Player) return Promise.resolve();
        return new Promise(function (ok, no) {
            window.onYouTubeIframeAPIReady = ok;
            var s = document.createElement('script');
            s.src = 'https://www.youtube.com/iframe_api';
            s.onerror = function () { s.remove(); no(new Error('無法連上 YouTube，請檢查網路後再按一次播放')); };
            document.head.appendChild(s);
        });
    }
    var loading = api();
    loading.catch(function () {});
    function ask() {
        if (asking) return;
        asking = true;
        msg.textContent = '載入中…';
        var code = fetch(box.dataset.play, {headers: {'X-Play': box.dataset.key}, credentials: 'same-origin', cache: 'no-store'}).then(function (r) {
            if (!r.ok || r.redirected) throw new Error('無法播放，請重新整理此頁後再試');
            return r.json();
        }, function () { throw new Error('網路連線中斷，請再按一次播放'); });
        Promise.all([code, loading.catch(function () { return (loading = api()); })]).then(function (a) { build(a[0].video, a[0].list); })
            .catch(function (e) { asking = false; msg.textContent = e.message; });
    }
    function build(vid, list) {
        var pv = {controls: 0, disablekb: 1, fs: 0, rel: 0, modestbranding: 1, iv_load_policy: 3, playsinline: 1,
                  cc_load_policy: 0, enablejsapi: 1, origin: location.origin};
        if (list) { pv.listType = 'playlist'; pv.list = list; }
        if (T0 || startAt || CUTS.length) pv.start = Math.floor(real(startAt));     // 試看結束確定扣堂後，從停下的地方接著播
        player = new YT.Player(box.querySelector('.cp-yt'), {
            host: 'https://www.youtube-nocookie.com', videoId: vid || undefined, playerVars: pv, width: '100%', height: '100%',
            events: {
                onReady: function () {
                    ready = true; msg.textContent = '';
                    player.setPlaybackRate(parseFloat(spd.value));
                    var f = player.getIframe(); f.setAttribute('tabindex', '-1'); f.setAttribute('title', box.dataset.title || '影片');
                    sync(); setInterval(sync, CUTS.length ? 100 : T1 ? 200 : 500);
                    toggle();
                },
                onStateChange: onState
            }
        });
    }

    shield.addEventListener('click', toggle);
    if (cover) cover.addEventListener('click', toggle);
    btn.addEventListener('click', toggle);
    seek.addEventListener('input', function () { dragging = true; if (ready) tm.textContent = fmt(seek.value / 1000 * total()) + ' / ' + fmt(total()); });
    seek.addEventListener('change', function () {
        dragging = false; aimAt = 0;
        if (!ready) return;
        var to = seek.value / 1000 * total();
        if (over(to)) { showGate(); return; }
        go(to);
    });
    spd.addEventListener('change', function () { if (ready) player.setPlaybackRate(parseFloat(spd.value)); });
    mute.addEventListener('click', function () { if (!ready) return; if (player.isMuted()) player.unMute(); else player.mute(); sync(); });
    if (prev) prev.addEventListener('click', function () { if (ready) player.previousVideo(); });
    if (next) next.addEventListener('click', function () { if (ready) player.nextVideo(); });
    document.addEventListener('keydown', function (e) {
        if (!ready || /INPUT|SELECT|TEXTAREA|BUTTON/.test((e.target.tagName || ''))) return;
        if (e.key === ' ' || e.key === 'k') { e.preventDefault(); toggle(); }
        else if (e.key === 'ArrowRight') jump(10);
        else if (e.key === 'ArrowLeft') jump(-10);
    });

    // 全螢幕：放大整個播放器（含遮罩與浮水印）；iPhone 不支援元素全螢幕，改成撐滿畫面
    full.addEventListener('click', function () {
        var fsEl = document.fullscreenElement || document.webkitFullscreenElement;
        if (fsEl) { (document.exitFullscreen || document.webkitExitFullscreen).call(document); return; }
        if (box.classList.contains('cp-max')) { box.classList.remove('cp-max'); document.documentElement.classList.remove('cp-lock'); return; }
        var req = box.requestFullscreen || box.webkitRequestFullscreen;
        if (req) { try { var p = req.call(box); if (p && p.catch) p.catch(fallback); return; } catch (err) { /* 改用撐滿畫面 */ } }
        fallback();
        function fallback() { box.classList.add('cp-max'); document.documentElement.classList.add('cp-lock'); }
    });
    ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (ev) { document.addEventListener(ev, function () { setTimeout(moveWm, 300); }); });
})();
