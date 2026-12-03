// 模擬考聽力共用播放器（多益、托福模擬考、官網迷你模考）：一句一個音檔，照順序播，中間停頓。
//
// 為什麼這樣寫（2026-12 多益模擬考「手機聽一半錄音就消失、關掉網頁還在播」）：
// - 原本每一句都 new 一個 Audio，句子之間的停頓用 setTimeout 等。電腦沒問題，但手機
//   ① iPhone 只准「按按鈕當下」那個 Audio 出聲，後面新建的會被擋；
//   ② 停頓時沒有聲音在播，螢幕會自動變暗鎖定，網頁進背景後計時器被大幅延後、新的聲音也不准開始，
//      所以播到一半就斷了；③ 沒有在離開頁面時停掉，關掉分頁後已經開始的那句還繼續唸。
// - 現在全程只用同一個 <audio>（按按鈕時就解鎖），停頓也播一段「無聲音檔」而不是 setTimeout，
//   一句播完由 ended 事件接下一句；播放時要求螢幕保持亮著（Wake Lock）。
// - 關掉或離開網頁（pagehide）立刻停。螢幕鎖定、切到別的 App 時同一個播放器通常能繼續播；
//   萬一系統不准接下一句，就停在那句，回來按「接著播放」從斷掉的地方接著聽（不會整段不見）。
window.ClipPlayer = (function () {
    const el = new Audio();
    el.preload = 'auto';
    el.setAttribute('playsinline', '');
    let active = null;          // 目前這一輪 {stop(reason)}
    let wakeLock = null;

    // 無聲 WAV（8 kHz、16 位元、單聲道，最普通的格式，每種手機都能播），依長度快取成 blob 網址
    const silent = {};
    function silence(ms) {
        if (silent[ms]) return silent[ms];
        const n = Math.max(80, Math.round(8 * ms)) * 2, buf = new ArrayBuffer(44 + n), v = new DataView(buf);
        const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
        str(0, 'RIFF'); v.setUint32(4, 36 + n, true); str(8, 'WAVE'); str(12, 'fmt ');
        v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
        v.setUint32(24, 8000, true); v.setUint32(28, 16000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
        str(36, 'data'); v.setUint32(40, n, true);          // 資料區全是 0＝無聲
        return (silent[ms] = URL.createObjectURL(new Blob([buf], { type: 'audio/wav' })));
    }

    // 播一個網址，回傳 'ok'｜'error'｜停止的原因
    function playSrc(src, job) {
        return new Promise(res => {
            if (job.stopped) return res(job.stopped);
            job.settle = res;
            el.onended = () => res('ok');
            el.onerror = () => res('error');
            el.src = src;
            const p = el.play();
            if (p && p.catch) p.catch(e => { if (!job.stopped && e && e.name !== 'AbortError') res('error'); });
        }).then(r => { job.settle = null; return job.stopped || r; });   // 不清 el 的事件：這時可能已經換下一輪在用了
    }
    const wait = (ms, job) => new Promise(r => { const t = setTimeout(r, ms); job.cancel = () => { clearTimeout(t); r(); }; });

    async function keepAwake() {
        try { if (!wakeLock && navigator.wakeLock && !document.hidden) wakeLock = await navigator.wakeLock.request('screen'); }
        catch (e) { wakeLock = null; }
        if (wakeLock) wakeLock.addEventListener('release', () => { wakeLock = null; }, { once: true });
    }
    function letSleep() { if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; } }

    function stop(reason) {
        if (!active) return;
        const job = active;
        active = null;
        job.stopped = reason || 'stopped';
        el.pause();
        if (job.cancel) job.cancel();
        if (job.settle) job.settle(job.stopped);
        letSleep();
    }

    // 依序播 steps：字串＝音檔網址，數字＝停頓毫秒。從 start 開始。
    // hooks：onStep(i) 開始播第 i 步、onRetry(i) 第 i 句載不到正在重試、after 每句播完再停幾毫秒、tries 每句試幾次。
    // 回傳 {ok: true} 或 {ok: false, at: 下次從第幾步接著播, reason: 'error'｜'hidden'｜'stopped'｜'replaced'}。
    // 一定要在按鈕的 click 裡「直接」呼叫（不要先 await），手機才會准許出聲。
    async function run(steps, start, hooks) {
        hooks = hooks || {};
        stop('replaced');
        const job = active = { stopped: null };
        el.src = silence(60);               // 在按鈕的點擊當下先解鎖這個播放器（iPhone 需要）
        const unlock = el.play();
        if (unlock && unlock.catch) unlock.catch(() => {});
        keepAwake();
        const tries = hooks.tries || 3;
        let i = start || 0;
        for (; i < steps.length; i++) {
            const s = steps[i];
            hooks.onStep && hooks.onStep(i);
            if (typeof s === 'number') {
                if (s > 0) {
                    const r = await playSrc(silence(s), job);
                    if (r === 'error') await wait(s, job);   // 萬一不能播無聲檔，退回用計時
                }
            } else {
                let r = 'error';
                // 網頁在背景時載不到多半是系統不准出聲，不用重試，直接停在這句等學生回來
                for (let t = 0; t < tries && r === 'error' && !(t && document.hidden); t++) {
                    if (t) { hooks.onRetry && hooks.onRetry(i); await wait(2000 * t, job); }
                    r = await playSrc(s + (t ? (s.includes('?') ? '&' : '?') + 'r=' + t : ''), job);
                }
                if (r === 'error') { if (active === job) stop('error'); return { ok: false, at: i, reason: 'error' }; }
                if (r === 'ok' && hooks.after && !job.stopped) {
                    if (await playSrc(silence(hooks.after), job) !== 'ok' && !job.stopped) await wait(hooks.after, job);
                    if (job.stopped) return { ok: false, at: i + 1, reason: job.stopped };
                }
            }
            if (job.stopped) return { ok: false, at: i, reason: job.stopped };
        }
        if (active === job) { active = null; letSleep(); }
        return { ok: true };
    }

    // 關掉或離開網頁就停，不要讓聲音留著繼續唸
    window.addEventListener('pagehide', () => stop('hidden'));
    // 回到網頁時螢幕恆亮會被系統收回，還在播就再要一次
    document.addEventListener('visibilitychange', () => { if (!document.hidden && active) keepAwake(); });

    return { run, stop, busy: () => !!active };
})();
