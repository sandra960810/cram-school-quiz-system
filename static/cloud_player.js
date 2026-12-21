/* 雲端課程播放器（2026-12-21 使用者要求「讓學生沒辦法複製影片連結」，選「播放器加遮罩＋浮水印」）
 * YouTube 影片：用 IFrame API 播放、不顯示 YouTube 自己的控制列（controls=0），整個畫面蓋一層透明遮罩，
 * 學生點不到 YouTube 標誌、標題、「在 YouTube 上觀看」與片尾推薦，右鍵也關掉；播放、進度、速度、音量、全螢幕改用系統自己的按鈕。
 * 影片上飄著學生姓名與學號的浮水印，每隔一段時間換位置，轉傳或錄影查得到是誰。
 * 懂電腦的人仍可從網頁原始碼找到影片代碼，這只擋一般學生。
 * 頁面元素：.cp（data-yt 影片代碼、data-list 整個清單時的清單代碼），裡面 .cp-yt、.cp-shield、.cp-wm、.cp-bar。 */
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
    function showGate() {
        if (!gate || !gate.hidden) return;
        gate.hidden = false;
        if (onGate) onGate();
    }
    if (gate) {
        gate.querySelector('.cp-ok').addEventListener('click', function () {
            this.disabled = true; this.textContent = '處理中…';
            if (charge) charge.submit();
        });
        gate.querySelector('.cp-no').addEventListener('click', function () { gate.hidden = true; });
    }
    function over(t) { return preview && t >= preview; }

    // 影片檔：用瀏覽器內建播放器，播到試看時間或往後拖就停下詢問
    var fv = box.querySelector('video');
    if (fv) {
        if (startAt) fv.addEventListener('loadedmetadata', function () { fv.currentTime = startAt; }, {once: true});
        if (preview) {
            var stop = function () { if (over(fv.currentTime)) { fv.pause(); fv.currentTime = Math.max(0, preview - 1); showGate(); } };
            fv.addEventListener('timeupdate', stop);
            fv.addEventListener('seeking', stop);
            fv.addEventListener('play', function () { if (gate && !gate.hidden) fv.pause(); });
        }
    }

    var vid = box.dataset.yt, list = box.dataset.list;
    if (!vid && !list) return;

    var shield = box.querySelector('.cp-shield'), bar = box.querySelector('.cp-bar');
    var btn = bar.querySelector('.cp-play'), seek = bar.querySelector('.cp-seek'), tm = bar.querySelector('.cp-time'),
        spd = bar.querySelector('.cp-speed'), mute = bar.querySelector('.cp-mute'), full = bar.querySelector('.cp-full'),
        prev = bar.querySelector('.cp-prev'), next = bar.querySelector('.cp-next'), cover = box.querySelector('.cp-cover');
    var player = null, ready = false, dragging = false, started = false;

    function fmt(s) {
        s = Math.max(0, Math.floor(s || 0));
        var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
        return (h ? h + ':' + (m < 10 ? '0' : '') : '') + m + ':' + (x < 10 ? '0' : '') + x;
    }
    function playing() { return ready && [1, 3].indexOf(player.getPlayerState()) >= 0; }
    function toggle() {
        if (!ready) return;
        if (playing()) { player.pauseVideo(); return; }
        if (over(player.getCurrentTime() || 0)) { showGate(); return; }
        player.playVideo();
        // iPhone 有時不准網頁替影片按播放：1.5 秒還沒開始就讓學生直接點影片中間的播放鍵一次（只開放中間，標誌與標題照樣蓋住）
        setTimeout(function () { if (!playing()) box.classList.add('cp-tap'); }, 1500);
    }
    onGate = function () { if (ready) { player.pauseVideo(); player.seekTo(Math.max(0, preview - 1), true); } };
    function sync() {
        if (!ready) return;
        var st = player.getPlayerState(), d = player.getDuration() || 0, t = player.getCurrentTime() || 0;
        if (over(t) && (st === 1 || st === 3)) { showGate(); return; }
        btn.textContent = (st === 1 || st === 3) ? '❚❚' : '▶';
        btn.setAttribute('aria-label', (st === 1 || st === 3) ? '暫停' : '播放');
        if (!dragging && d) seek.value = Math.round(t / d * 1000);
        tm.textContent = fmt(t) + ' / ' + fmt(d);
        mute.textContent = player.isMuted() ? '靜音' : '音量';
    }
    function onState(e) {
        if (e.data === 1 || e.data === 3) { box.classList.remove('cp-tap'); started = true; if (cover) { cover.hidden = true; cover.style.display = 'none'; } }
        box.classList.toggle('cp-ended', e.data === 0);
        box.classList.toggle('cp-paused', started && e.data === 2);
        sync();
    }

    window.onYouTubeIframeAPIReady = function () {
        var pv = {controls: 0, disablekb: 1, fs: 0, rel: 0, modestbranding: 1, iv_load_policy: 3, playsinline: 1,
                  cc_load_policy: 0, enablejsapi: 1, origin: location.origin};
        if (list) { pv.listType = 'playlist'; pv.list = list; }
        if (startAt) pv.start = startAt;     // 試看結束確定扣堂後，從停下的地方接著播
        player = new YT.Player(box.querySelector('.cp-yt'), {
            host: 'https://www.youtube-nocookie.com', videoId: vid || undefined, playerVars: pv, width: '100%', height: '100%',
            events: {
                onReady: function () {
                    ready = true;
                    var f = player.getIframe(); f.setAttribute('tabindex', '-1'); f.setAttribute('title', box.dataset.title || '影片');
                    sync(); setInterval(sync, 500);
                },
                onStateChange: onState
            }
        });
    };
    var s = document.createElement('script');
    s.src = 'https://www.youtube.com/iframe_api';
    document.head.appendChild(s);

    shield.addEventListener('click', toggle);
    if (cover) cover.addEventListener('click', toggle);
    btn.addEventListener('click', toggle);
    seek.addEventListener('input', function () { dragging = true; if (ready) tm.textContent = fmt(seek.value / 1000 * player.getDuration()) + ' / ' + fmt(player.getDuration()); });
    seek.addEventListener('change', function () {
        dragging = false;
        if (!ready) return;
        var to = seek.value / 1000 * player.getDuration();
        if (over(to)) { showGate(); return; }
        player.seekTo(to, true);
    });
    spd.addEventListener('change', function () { if (ready) player.setPlaybackRate(parseFloat(spd.value)); });
    mute.addEventListener('click', function () { if (!ready) return; if (player.isMuted()) player.unMute(); else player.mute(); sync(); });
    if (prev) prev.addEventListener('click', function () { if (ready) player.previousVideo(); });
    if (next) next.addEventListener('click', function () { if (ready) player.nextVideo(); });
    document.addEventListener('keydown', function (e) {
        if (!ready || /INPUT|SELECT|TEXTAREA|BUTTON/.test((e.target.tagName || ''))) return;
        if (e.key === ' ' || e.key === 'k') { e.preventDefault(); toggle(); }
        else if (e.key === 'ArrowRight') { if (over(player.getCurrentTime() + 10)) showGate(); else player.seekTo(player.getCurrentTime() + 10, true); }
        else if (e.key === 'ArrowLeft') player.seekTo(Math.max(0, player.getCurrentTime() - 10), true);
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
