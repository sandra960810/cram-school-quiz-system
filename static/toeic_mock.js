// 多益模擬考：聽力錄音播放（一句一個音檔，照伺服器給的順序與停頓播放）、作答計數、計時、檢討頁重聽
(function () {
    const form = document.getElementById('examForm');
    const base = form ? form.dataset.base : '';          // …/audio/P3-1/  後面接第幾段
    const plan = window.TOEIC_PLAN || [];
    const wait = ms => new Promise(r => setTimeout(r, ms));

    // 播一段錄音。正在播的 Audio 留著參照，避免播到一半被瀏覽器回收
    let current = null;
    const playOne = url => new Promise(res => {
        const a = current = new Audio(url);
        a.preload = 'auto';
        a.onended = () => res(true);
        a.onerror = () => res(false);
        a.play().catch(() => res(false));
    });
    // 某一段暫時載不到（伺服器第一次產生要幾秒）就等一下再試，最多三次
    async function playClip(i, onRetry) {
        for (let t = 0; t < 3; t++) {
            if (t) { onRetry && onRetry(); await wait(2000 * t); }
            if (await playOne(base + i + (t ? `?r=${t}` : ''))) return true;
        }
        return false;
    }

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
        btn.addEventListener('click', async () => {
            if (running) return;
            running = true; btn.disabled = true; warm();
            for (; pos < plan.length; pos++) {
                const c = plan[pos];
                if (c.pause !== undefined) { await wait(c.pause * 1000); continue; }
                if (c.q) mark(c); else now.textContent = '播放說明中…';
                const ok = await playClip(pos, () => { now.textContent = '錄音載入中，請稍候…'; });
                if (!ok) {
                    running = false; btn.disabled = false;
                    btn.lastChild.textContent = ' 接著播放';
                    now.textContent = '錄音暫時無法播放，請再按一次從中斷的地方接著聽';
                    return;
                }
                await wait(250);
            }
            current = null; running = false;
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

    // ---- 檢討頁、錯題本：重聽某一題 ----
    let replaying = null;
    document.querySelectorAll('.t-replay').forEach(b => {
        b.addEventListener('click', async () => {
            if (replaying) { replaying.stop = true; if (current) current.pause(); }
            const job = replaying = { stop: false };
            const url = (b.closest('[data-base]') || form).dataset.base;
            b.classList.add('on');
            for (const i of JSON.parse(b.dataset.clips)) {
                if (job.stop) break;
                const ok = await playOne(url + i);
                if (!ok) break;
                await wait(300);
            }
            b.classList.remove('on');
            if (replaying === job) replaying = null;
        });
    });
})();
