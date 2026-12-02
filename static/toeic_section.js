// 多益正式模考一節（toeic_mock_section.html）：倒數計時、時間到或聽力錄音播完自動交卷、作答存在 localStorage（重新整理不會不見）
(function () {
    const form = document.getElementById('examForm');
    if (!form) return;
    const key = form.dataset.save, prefix = key.replace(/:\d+$/, ':');
    let sending = false;

    // ---- 作答暫存：選了就存；重新整理後還原 ----
    try {
        Object.keys(localStorage).forEach(k => { if (k.startsWith(prefix) && k !== key) localStorage.removeItem(k); });
        const saved = JSON.parse(localStorage.getItem(key) || '{}');
        Object.entries(saved).forEach(([name, v]) => {
            const r = form.querySelector(`input[name="${name}"][value="${v}"]`);
            if (r) r.checked = true;
        });
        if (Object.keys(saved).length) form.dispatchEvent(new Event('change'));
    } catch (e) {}
    form.addEventListener('change', e => {
        if (!e.target || e.target.type !== 'radio') return;
        try {
            const saved = JSON.parse(localStorage.getItem(key) || '{}');
            saved[e.target.name] = e.target.value;
            localStorage.setItem(key, JSON.stringify(saved));
        } catch (err) {}
    });
    form.addEventListener('submit', () => { window.TOEIC_SUBMITTING = true; });

    function autoSubmit(msg) {
        if (sending) return;
        sending = true;
        window.TOEIC_SUBMITTING = true;
        const box = document.getElementById('sending');
        document.getElementById('sendingMsg').textContent = msg;
        box.hidden = false;
        HTMLFormElement.prototype.submit.call(form);
    }

    // ---- 倒數：閱讀 75 分鐘；聽力只有重新整理後（錄音不重播）才顯示 ----
    const timer = document.getElementById('secTimer');
    if (timer && !timer.hidden) {
        const end = Date.now() + parseInt(timer.dataset.left, 10) * 1000;
        const tick = () => {
            const s = Math.max(0, Math.round((end - Date.now()) / 1000));
            timer.textContent = Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2);
            timer.classList.toggle('over', s <= 300);
            if (s <= 0) { autoSubmit('時間到，交卷中…'); return; }
            setTimeout(tick, 500);
        };
        tick();
    }

    // ---- 聽力：錄音播完自動交卷 ----
    document.addEventListener('toeic:ended', () => setTimeout(() => autoSubmit('錄音播完了，交卷中…'), 1500));
    // 開始播放後離開頁面要提醒（錄音不會重播）
    const play = document.getElementById('playBtn');
    if (play) play.addEventListener('click', () => {
        window.addEventListener('beforeunload', e => { if (!window.TOEIC_SUBMITTING) { e.preventDefault(); e.returnValue = ''; } });
    });
})();
