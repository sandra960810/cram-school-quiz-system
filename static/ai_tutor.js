// AI 學習教練的共用前端（程式說明見 ai_tutor.py）
//
// 1. 錯題解釋：樣板用 {{ ai_slot('ielts', section=..., test_key=..., qno=...) }} 放一個 <div class="ai-slot">，
//    這裡把它變成「問 AI 老師」按鈕；動態產生的畫面（背單字神器成績頁）用 AITutor.slot() 產生 HTML，再呼叫 AITutor.mount()。
// 2. 單字記憶法：AITutor.wordHelp(容器, 學生id, 單字id)
// 不用 emoji，圖示用 UI.icon()。
(function () {
    // 和 UI.icon 一樣（模擬考作答頁沒有載入 ui.js，所以自己產生）
    const ic = (n) => /^[a-z-]+$/.test(n) ? `<svg class=ui-ic aria-hidden=true><use href=/static/icons.svg#i-${n}></use></svg>` : '';
    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const NOTE = 'AI 解釋可能有錯，以題庫解析和老師講解為準。';

    async function post(url, body) {
        let res, data;
        try {
            res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
            data = await res.json();
        } catch (e) {
            throw new Error('連不上網站，請檢查網路後再按一次。');
        }
        if (!res.ok || !data.ok) throw new Error(data && data.error || ('發生錯誤（' + res.status + '）'));
        return data;
    }

    function waiting(text) {
        return `<div class="ai-wait"><span class="ai-dots"><i></i><i></i><i></i></span>${esc(text || 'AI 老師思考中，大約 10–30 秒…')}</div>`;
    }

    // 「再練一題」：點選項馬上對答案
    function drill(p, langAttr) {
        if (!p) return '';
        return `<div class="ai-drill"><div class="ai-h">${ic('target')} 再練一題</div>
            <div class="ai-q"${langAttr}>${esc(p.question)}</div>
            <div class="ai-opts">${p.options.map((o, i) => `<button class="ai-opt" data-i="${i}" data-sound="tap"${langAttr}>${esc(o)}</button>`).join('')}</div>
            <div class="ai-drill-fb" hidden></div></div>`;
    }

    function bindDrill(box, p) {
        if (!p) return;
        const fb = box.querySelector('.ai-drill-fb');
        box.querySelectorAll('.ai-opt').forEach(b => b.addEventListener('click', () => {
            const i = +b.dataset.i;
            box.querySelectorAll('.ai-opt').forEach(x => {
                x.disabled = true;
                if (+x.dataset.i === p.answer) x.classList.add('right');
                else if (x === b) x.classList.add('wrong');
            });
            if (window.UI) UI.play(i === p.answer ? 'right' : 'error');
            fb.hidden = false;
            fb.className = 'ai-drill-fb ' + (i === p.answer ? 'ok' : 'bad');
            fb.innerHTML = (i === p.answer ? '✓ 答對了！' : '✗ 再想想，正解已標成綠色。') + (p.explain ? ' ' + esc(p.explain) : '');
        }));
    }

    // 2026-12 使用者要求簡單一點：只顯示「為什麼錯」「下次這樣判斷」，小練習按了才出現
    function renderExplain(box, r, lang) {
        const la = lang ? ` lang="${esc(lang)}"` : '';
        const row = (title, text) => text ? `<div class="ai-row"><b>${title}</b><span>${esc(text)}</span></div>` : '';
        box.innerHTML = `<div class="ai-card">
            ${row('為什麼錯', r.why)}
            ${row('下次這樣判斷', r.tip)}
            ${r.practice ? `<button class="ai-btn ai-more" data-sound="tap">${ic('target')} 再練一題</button>` : ''}
            <div class="ai-note">${NOTE}</div></div>`;
        const more = box.querySelector('.ai-more');
        if (more) more.addEventListener('click', () => {
            more.outerHTML = drill(r.practice, la);
            bindDrill(box, r.practice);
        });
    }

    function mountSlot(slot) {
        if (slot.dataset.mounted) return;
        slot.dataset.mounted = '1';
        const sid = slot.dataset.sid;
        const ref = JSON.parse(slot.dataset.ai || '{}');
        const lang = ref.kind === 'jlpt' ? 'ja' : ref.kind === 'topik' ? 'ko' : (ref.lang || '');
        slot.innerHTML = `<button class="ai-btn" data-sound="tap">${ic('bot')} 問 AI 老師：我為什麼錯？</button><div class="ai-out"></div>`;
        const btn = slot.querySelector('.ai-btn');
        const out = slot.querySelector('.ai-out');
        btn.addEventListener('click', async () => {
            btn.disabled = true;
            out.innerHTML = waiting();
            try {
                const data = await post(`/api/ai/${sid}/explain`, ref);
                btn.remove();
                renderExplain(out, data.result, lang);
            } catch (e) {
                btn.disabled = false;
                out.innerHTML = `<div class="ai-err">${ic('alert')} ${esc(e.message)}</div>`;
            }
        });
    }

    function mount(root) {
        (root || document).querySelectorAll('.ai-slot').forEach(mountSlot);
    }

    // 動態畫面用：產生和 ai_slot() 一樣的 HTML
    function slot(sid, ref) {
        return `<div class="ai-slot" data-sid="${esc(sid)}" data-ai="${esc(JSON.stringify(ref))}"></div>`;
    }

    // ---------- 單字記憶法 ----------
    // 2026-12 使用者要求簡單一點：只留一句口訣和一個例句
    function renderWord(box, r, lang) {
        const la = lang ? ` lang="${esc(lang)}"` : '';
        const ex = r.example || {};
        box.innerHTML = `<div class="ai-card">
            ${r.mnemonic ? `<div class="ai-row"><b>口訣</b><span>${esc(r.mnemonic)}</span></div>` : ''}
            ${ex.sentence ? `<div class="ai-row"><b>例句</b><span><span${la}>${esc(ex.sentence)}</span> <button class="ai-say" data-say="${esc(ex.sentence)}" data-sound="none" aria-label="播放例句">${ic('volume')}</button><br><small>${esc(ex.zh)}</small></span></div>` : ''}
            <div class="ai-note">AI 產生的內容可能有錯，以老師講解為準。</div></div>`;
        box.querySelectorAll('.ai-say').forEach(b => b.addEventListener('click', (e) => { e.stopPropagation(); if (window.UI) UI.speak(b.dataset.say); }));
    }

    async function wordHelp(box, sid, vocabId, lang) {
        box.innerHTML = waiting('AI 老師正在想記憶方法…');
        try {
            const data = await post(`/api/ai/${sid}/word/${vocabId}`);
            renderWord(box, data.result, lang);
        } catch (e) {
            box.innerHTML = `<div class="ai-err">${ic('alert')} ${esc(e.message)}</div>`;
        }
    }

    window.AITutor = { mount, slot, post, wordHelp, waiting, esc };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => mount());
    else mount();
})();
