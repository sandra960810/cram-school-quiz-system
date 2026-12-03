// 多益模擬考：聽力錄音播放（一句一個音檔，照伺服器給的順序與停頓播放）、作答計數、計時、檢討頁重聽
(function () {
    const form = document.getElementById('examForm');
    const base = form ? form.dataset.base : '';          // …/audio/P3-1/  後面接第幾段
    const plan = window.TOEIC_PLAN || [];

    // 播放一律交給共用的 ClipPlayer（clip_player.js）：全程同一個播放器、停頓播無聲檔，手機才不會播到一半斷掉
    const P = window.ClipPlayer;

    // ---- 作答頁：整段錄音 ----
    const btn = document.getElementById('playBtn'), now = document.getElementById('now');
    if (btn && plan.length) {
        let pos = 0, running = false;
        // 先在背景把音檔都抓一次（瀏覽器會快取），播放時比較不會卡
        let warmed = false;
        function warm() {
            if (warmed) return;
            warmed = true;
            const list = plan.map((c, i) => c.pause === undefined ? i : null).filter(i => i !== null);
            (async () => { for (const i of list) { try { await fetch(base + i); } catch (e) {} } })();
        }
        function mark(c) {
            document.querySelectorAll('.t-q.playing, .t-set.playing').forEach(e => e.classList.remove('playing'));
            const set = c.g !== undefined && document.querySelector(`.t-set[data-g="${c.g}"]`);
            const q = c.q && document.getElementById('q' + c.q);
            const el = set || q;
            if (el) {
                el.classList.add('playing');
                const r = el.getBoundingClientRect();
                if (r.top < 90 || r.top > window.innerHeight * 0.6) window.scrollTo({ top: window.scrollY + r.top - 110, behavior: 'smooth' });
            }
            if (c.q) now.textContent = set ? `正在播放：第 ${c.q} 題起的這一組` : `正在播放：第 ${c.q} 題`;
        }
        const steps = plan.map((c, i) => c.pause !== undefined ? c.pause * 1000 : base + i);
        btn.addEventListener('click', async () => {
            if (running) return;
            running = true; btn.disabled = true;
            const job = P.run(steps, pos, {                 // 要在點擊當下直接呼叫，手機才准出聲
                after: 250,
                onStep: i => {
                    const c = plan[i];
                    if (c.pause !== undefined) return;
                    if (c.q) mark(c); else now.textContent = '播放說明中…';
                },
                onRetry: () => { now.textContent = '錄音載入中，請稍候…'; },
            });
            warm();
            const r = await job;
            running = false;
            if (!r.ok) {
                pos = r.at; btn.disabled = false;
                btn.lastChild.textContent = ' 接著播放';
                now.textContent = r.reason === 'error' ? '錄音暫時無法播放，請再按一次從中斷的地方接著聽'
                    : '錄音中斷了，按「接著播放」從剛才的地方接著聽';
                return;
            }
            pos = plan.length;
            btn.lastChild.textContent = ' 已播放完畢';
            now.textContent = '錄音播完了，檢查一下答案就可以交卷。';
            document.querySelectorAll('.playing').forEach(e => e.classList.remove('playing'));
            document.dispatchEvent(new Event('toeic:ended'));    // 正式模考聽力：播完自動交卷（toeic_section.js）
        });
    }

    // ---- 作答頁：計數、計時、離開提醒 ----
    const done = document.getElementById('done');
    if (done && form) {
        let sent = false;
        const answered = () => new Set([...form.querySelectorAll('input[type=radio]:checked')].map(r => r.name)).size;
        form.addEventListener('change', () => { done.textContent = answered(); });
        form.addEventListener('submit', e => {
            if (sent) return;
            const left = form.querySelectorAll('.t-q').length - answered();
            if (left > 0 && !confirm(`還有 ${left} 題沒作答，確定要交卷嗎？`)) { e.preventDefault(); return; }
            sent = true;
        });
        window.addEventListener('beforeunload', e => {
            if (!sent && !window.TOEIC_SUBMITTING && form.querySelector('input[type=radio]:checked')) { e.preventDefault(); e.returnValue = ''; }
        });
        const timer = document.getElementById('timer');
        if (timer) {
            const end = Date.now() + parseInt(timer.dataset.limit, 10) * 60000;
            setInterval(() => {
                const s = Math.round((end - Date.now()) / 1000), a = Math.abs(s);
                timer.textContent = (s < 0 ? '超過 ' : '') + Math.floor(a / 60) + ':' + ('0' + a % 60).slice(-2);
                timer.classList.toggle('over', s <= 60);
            }, 1000);
        }
    }

    // ---- 檢討頁、錯題本：重聽某一題（再按別題會換過去，按同一題是停）----
    let replayBtn = null;
    document.querySelectorAll('.t-replay').forEach(b => {
        b.addEventListener('click', async () => {
            if (replayBtn === b) { P.stop(); return; }
            const url = (b.closest('[data-base]') || form).dataset.base;
            const job = P.run(JSON.parse(b.dataset.clips).map(i => url + i), 0, { after: 300 });
            if (replayBtn) replayBtn.classList.remove('on');
            replayBtn = b; b.classList.add('on');
            await job;
            b.classList.remove('on');
            if (replayBtn === b) replayBtn = null;
        });
    });
})();
