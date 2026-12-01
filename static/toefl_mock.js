// 托福模擬考：每組錄音播放（一句一個音檔，只播一次；播完才出現題目）、補字母輸入、作答計數、計時、檢討頁重聽
(function () {
    const form = document.getElementById('examForm');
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
    async function playClip(base, i, onRetry) {
        for (let t = 0; t < 3; t++) {
            if (t) { onRetry && onRetry(); await wait(2000 * t); }
            if (await playOne(base + i + (t ? `?r=${t}` : ''))) return true;
        }
        return false;
    }

    // ---- 作答頁：每一組的錄音 ----
    const base = form ? form.dataset.base : '';
    const sets = [...document.querySelectorAll('.t-set.f-locked')];
    let busy = false;
    if (sets.length) {
        // 先在背景把音檔依序抓一次（瀏覽器會快取），播放時比較不會卡
        const all = sets.flatMap(s => JSON.parse(s.dataset.clips || '[]'));
        (async () => { await wait(800); for (const i of all) { try { await fetch(base + i); } catch (e) {} } })();
    }
    sets.forEach(set => {
        const btn = set.querySelector('.f-play-btn'), msg = set.querySelector('.f-play-msg');
        const label = btn.querySelector('span');
        const list = JSON.parse(set.dataset.clips || '[]');
        let pos = 0;
        btn.addEventListener('click', async () => {
            if (busy) { msg.textContent = '另一組錄音還在播放，播完再按這裡'; return; }
            busy = true; btn.disabled = true;
            set.classList.add('playing');
            if (set.dataset.kind === 'response') set.classList.remove('f-locked');
            label.textContent = '播放中…';
            msg.textContent = '錄音播放中，請專心聽';
            for (; pos < list.length; pos++) {
                const ok = await playClip(base, list[pos], () => { msg.textContent = '錄音載入中，請稍候…'; });
                if (!ok) {
                    busy = false; btn.disabled = false;
                    label.textContent = '接著播放';
                    msg.textContent = '錄音暫時無法播放，請再按一次從中斷的地方接著聽';
                    set.classList.remove('playing');
                    return;
                }
                await wait(350);
            }
            current = null; busy = false;
            set.classList.remove('playing', 'f-locked');
            set.classList.add('f-played');
            label.textContent = '已播放';
            msg.textContent = '錄音已播完，請作答';
            const q = set.querySelector('.f-qs');
            if (q) { const r = q.getBoundingClientRect(); if (r.top > window.innerHeight * 0.7) window.scrollTo({ top: window.scrollY + r.top - 120, behavior: 'smooth' }); }
        });
    });

    // ---- 作答頁：補字母輸入（Enter 跳下一格，不送出表單）----
    const blanks = [...document.querySelectorAll('.cw-in')];
    blanks.forEach((inp, i) => {
        inp.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); (blanks[i + 1] || inp).focus(); }
        });
        inp.addEventListener('input', () => {
            inp.value = inp.value.replace(/[^A-Za-z]/g, '');
            inp.classList.toggle('filled', !!inp.value);
        });
    });

    // ---- 作答頁：計數、計時、離開提醒 ----
    const done = document.getElementById('done');
    if (done && form) {
        let sent = false;
        const answered = () => new Set([...form.querySelectorAll('input[type=radio]:checked')].map(r => r.name)).size
            + blanks.filter(b => b.value.trim()).length;
        const total = form.querySelectorAll('.t-q').length + blanks.length;
        form.addEventListener('input', () => { done.textContent = answered(); });
        form.addEventListener('change', () => { done.textContent = answered(); });
        form.addEventListener('submit', e => {
            if (sent) return;
            const left = total - answered();
            if (left > 0 && !confirm(`還有 ${left} 題沒作答，確定要交卷嗎？`)) { e.preventDefault(); return; }
            sent = true;
        });
        window.addEventListener('beforeunload', e => {
            if (!sent && answered()) { e.preventDefault(); e.returnValue = ''; }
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

    // ---- 檢討頁、錯題本：重聽某一組 ----
    let replaying = null;
    document.querySelectorAll('.t-replay').forEach(b => {
        b.addEventListener('click', async () => {
            if (replaying) { replaying.stop = true; if (current) current.pause(); }
            const job = replaying = { stop: false };
            const url = (b.closest('[data-base]') || form).dataset.base;
            b.classList.add('on');
            for (const i of JSON.parse(b.dataset.clips)) {
                if (job.stop) break;
                const ok = await playClip(url, i);
                if (!ok) break;
                await wait(300);
            }
            b.classList.remove('on');
            if (replaying === job) replaying = null;
        });
    });
})();
