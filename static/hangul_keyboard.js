// 韓文輸入：給沒有安裝韓文輸入法的電腦或手機用，韓檢的單字測驗打字題、模擬考寫作會用到。
//
// - 鍵位是標準兩排式（두벌식），和實體韓文鍵盤一樣。「韓文鍵盤」打開時，電腦鍵盤用英文輸入法直接打
//   就會變成韓文：r=ㄱ、k=ㅏ 自動組成 가；Shift+r=ㄲ（大寫鎖定開著也沒關係）
// - 電腦或手機自己的韓文輸入法照樣能用（輸入法送來的字不攔），也可以按「用自己的輸入法」關掉螢幕鍵盤
// - 組字照一般韓文輸入法：只有「正在打的那個字」會和下一個字母合起來；刪除鍵先一個字母一個字母退
//   （닭→달→다→ㄷ），已經打完的字一次刪一整個字
// - 螢幕鍵盤有「123」數字與標點、空白、換行（作文用）；手指按住刪除鍵會連續刪
// - 用法：HangulKeyboard.attach(input)，每一題換新的輸入框時再 attach 一次；
//   一頁有好幾個輸入框時用 HangulKeyboard.attachAll([框…], 放鍵盤的元素)
// - 樣式在 static/hangul_keyboard.css（class 都是 hkb- 開頭，和日文鍵盤的 hk- 分開）
(function () {
    const CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';
    const JUNG = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ';
    const JONG = ' ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ';
    const VOWEL_PAIR = { 'ㅗㅏ': 'ㅘ', 'ㅗㅐ': 'ㅙ', 'ㅗㅣ': 'ㅚ', 'ㅜㅓ': 'ㅝ', 'ㅜㅔ': 'ㅞ', 'ㅜㅣ': 'ㅟ', 'ㅡㅣ': 'ㅢ' };
    const FINAL_PAIR = { 'ㄱㅅ': 'ㄳ', 'ㄴㅈ': 'ㄵ', 'ㄴㅎ': 'ㄶ', 'ㄹㄱ': 'ㄺ', 'ㄹㅁ': 'ㄻ', 'ㄹㅂ': 'ㄼ', 'ㄹㅅ': 'ㄽ',
                         'ㄹㅌ': 'ㄾ', 'ㄹㅍ': 'ㄿ', 'ㄹㅎ': 'ㅀ', 'ㅂㅅ': 'ㅄ' };
    const SPLIT = {};
    Object.entries(VOWEL_PAIR).forEach(([k, v]) => { SPLIT[v] = [k[0], k[1]]; });
    Object.entries(FINAL_PAIR).forEach(([k, v]) => { SPLIT[v] = [k[0], k[1]]; });
    // 두벌식鍵位（英文字母 → 韓文字母）；Shift 只有七個鍵不一樣
    const KEYMAP = {
        q: 'ㅂ', w: 'ㅈ', e: 'ㄷ', r: 'ㄱ', t: 'ㅅ', y: 'ㅛ', u: 'ㅕ', i: 'ㅑ', o: 'ㅐ', p: 'ㅔ',
        a: 'ㅁ', s: 'ㄴ', d: 'ㅇ', f: 'ㄹ', g: 'ㅎ', h: 'ㅗ', j: 'ㅓ', k: 'ㅏ', l: 'ㅣ',
        z: 'ㅋ', x: 'ㅌ', c: 'ㅊ', v: 'ㅍ', b: 'ㅠ', n: 'ㅜ', m: 'ㅡ'
    };
    const SHIFTED = { 'ㅂ': 'ㅃ', 'ㅈ': 'ㅉ', 'ㄷ': 'ㄸ', 'ㄱ': 'ㄲ', 'ㅅ': 'ㅆ', 'ㅐ': 'ㅒ', 'ㅔ': 'ㅖ' };
    const LATIN = {};
    Object.entries(KEYMAP).forEach(([k, v]) => { LATIN[v] = k; });
    const ROWS = ['ㅂㅈㄷㄱㅅㅛㅕㅑㅐㅔ', 'ㅁㄴㅇㄹㅎㅗㅓㅏㅣ', 'ㅋㅌㅊㅍㅠㅜㅡ'];
    const SYM_ROWS = ['1234567890', '-/:;()%~"\'', '.,?!·+='];
    const isVowel = (j) => JUNG.includes(j);
    const isCons = (j) => CHO.includes(j);
    const isJamo = (j) => j.length === 1 && (isVowel(j) || isCons(j));

    // 英文字母 → 韓文字母（shift：有沒有按著 Shift）；不是鍵位上的字回傳 null
    function jamoOf(letter, shift) {
        const j = KEYMAP[String(letter).toLowerCase()];
        if (!j) return null;
        return shift && SHIFTED[j] ? SHIFTED[j] : j;
    }

    // 一串字母（ㄱ、ㅏ…）組成韓文字：ㄱㅏㅇ → 강、ㄱㅏㄴㅏ → 가나、ㄷㅏㄹㄱ → 닭、ㅇㅣㄹㄱㅓ → 일거
    function compose(keys) {
        let out = '', cho = null, jung = null, jong = null;
        const flush = () => {
            if (cho && jung) out += String.fromCharCode(0xAC00 + (CHO.indexOf(cho) * 21 + JUNG.indexOf(jung)) * 28 + (jong ? JONG.indexOf(jong) : 0));
            else out += (cho || '') + (jung || '');
            cho = jung = jong = null;
        };
        for (const k of keys) {
            if (isCons(k)) {
                if (cho && jung && !jong && JONG.includes(k)) jong = k;
                else if (cho && jung && jong && FINAL_PAIR[jong + k]) jong = FINAL_PAIR[jong + k];
                else { flush(); cho = k; }
            } else if (isVowel(k)) {
                if (jong) {
                    // 收尾音移去當下一個字的初聲（간＋ㅏ → 가나）；複合收尾音只移後半（읽＋ㅓ → 일거）
                    let carry;
                    if (SPLIT[jong]) { carry = SPLIT[jong][1]; jong = SPLIT[jong][0]; } else { carry = jong; jong = null; }
                    flush(); cho = carry; jung = k;
                } else if (jung && VOWEL_PAIR[jung + k]) jung = VOWEL_PAIR[jung + k];
                else if (cho && !jung) jung = k;
                else { flush(); jung = k; }
            } else { flush(); out += k; }
        }
        flush();
        return out;
    }
    // 韓文字拆回打字時按的字母（괜 → ㄱㅗㅐㄴ、닭 → ㄷㅏㄹㄱ）
    function decompose(text) {
        const keys = [];
        for (const ch of text) {
            const o = ch.charCodeAt(0) - 0xAC00;
            if (o < 0 || o >= 11172) { (SPLIT[ch] || [ch]).forEach(k => keys.push(k)); continue; }
            keys.push(CHO[Math.floor(o / 588)]);
            const v = JUNG[Math.floor((o % 588) / 28)];
            (SPLIT[v] || [v]).forEach(k => keys.push(k));
            const f = o % 28;
            if (f) (SPLIT[JONG[f]] || [JONG[f]]).forEach(k => keys.push(k));
        }
        return keys;
    }

    // 按一個鍵之後的結果（不碰畫面，方便測試）。
    // st = { value, start, end, composing }：composing 表示游標前面那個字還在組字中。
    // k 是韓文字母、'back'（刪除），或其他要直接打進去的字（空白、數字、標點、換行）
    function press(st, k) {
        let before = st.value.slice(0, st.start);
        const after = st.value.slice(st.end);
        const collapsed = st.start === st.end;
        let ks = [];
        if (collapsed && st.composing && /[ㄱ-ㅣ가-힣]$/.test(before)) { ks = decompose(before.slice(-1)); before = before.slice(0, -1); }
        let mid = '', composing = false;
        if (k === 'back') {
            if (ks.length) { ks.pop(); mid = compose(ks); composing = ks.length > 0; }
            else if (collapsed) before = Array.from(before).slice(0, -1).join('');
        } else if (isJamo(k)) {
            ks.push(k); mid = compose(ks); composing = true;
        } else {
            mid = compose(ks) + k;
        }
        const pos = before.length + mid.length;
        return { value: before + mid + after, start: pos, end: pos, composing };
    }

    // 測試用：依序按一串鍵，回傳打出來的字。英文字母照鍵位換成韓文（大寫＝按著 Shift），'<' 是刪除
    function simulate(seq) {
        let st = { value: '', start: 0, end: 0, composing: false };
        for (const c of seq) {
            const k = c === '<' ? 'back' : (/[a-zA-Z]/.test(c) ? jamoOf(c, c !== c.toLowerCase()) : c);
            st = press(st, k);
        }
        return st.value;
    }

    if (typeof document === 'undefined') {          // node 跑測試（tools/check_hangul_keyboard.js）
        module.exports = { compose, decompose, press, simulate, jamoOf };
        return;
    }

    const STORE = 'quiz-hangul-keyboard', STORE_FOLD = 'quiz-hangul-keyboard-fold';
    let on = true, fold = false;
    try { on = localStorage.getItem(STORE) !== '0'; fold = localStorage.getItem(STORE_FOLD) === '1'; } catch (e) { /* ignore */ }
    let input = null, panel = null, shift = false, layer = 'ko';
    let comp = null;            // 正在組字的那個字：{ el, pos, ch }（游標離開或內容被別的方式改掉就不算了）
    let writing = false;

    function composingNow(el) {
        return !!(comp && comp.el === el && el.selectionStart === el.selectionEnd &&
                  el.selectionStart === comp.pos && el.value.charAt(comp.pos - 1) === comp.ch);
    }

    // 游標在畫面上的高度（輸入框多行時用一個看不見的複本量），讓游標不會被螢幕鍵盤蓋住
    function caretBottom(el) {
        const r = el.getBoundingClientRect();
        if (el.tagName !== 'TEXTAREA') return r.bottom;
        const cs = getComputedStyle(el), m = document.createElement('div');
        ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'paddingTop', 'paddingRight', 'paddingBottom',
         'paddingLeft', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth', 'boxSizing', 'wordBreak']
            .forEach(p => { m.style[p] = cs[p]; });
        m.style.cssText += ';position:absolute;visibility:hidden;left:-9999px;top:0;white-space:pre-wrap;overflow-wrap:break-word;width:' + r.width + 'px';
        m.textContent = el.value.slice(0, el.selectionStart);
        const mark = document.createElement('span');
        mark.textContent = '​';
        m.appendChild(mark);
        document.body.appendChild(m);
        const y = mark.offsetTop + mark.offsetHeight;
        m.remove();
        return r.top + y - el.scrollTop;
    }
    function keepCaretVisible() {
        if (!input || !panel || !on || fold) return;
        const top = panel.getBoundingClientRect().top;
        const over = caretBottom(input) + 12 - Math.min(top, window.innerHeight);
        if (over > 0) window.scrollBy(0, over);
    }

    function type(k) {
        if (!input || input.readOnly || input.disabled) return;
        const v = input.value;
        const s = input.selectionStart == null ? v.length : input.selectionStart;
        const e = input.selectionEnd == null ? s : input.selectionEnd;
        const r = press({ value: v, start: s, end: e, composing: composingNow(input) }, k);
        writing = true;
        input.value = r.value;
        try { input.setSelectionRange(r.start, r.start); } catch (err) { /* ignore */ }
        comp = r.composing ? { el: input, pos: r.start, ch: r.value.charAt(r.start - 1) } : null;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        writing = false;
        keepCaretVisible();
    }

    // 實體鍵盤打的鍵，螢幕上對應的按鍵閃一下（看得到自己按了哪個）
    function flash(j) {
        if (!panel) return;
        const b = panel.querySelector('.hkb-key[data-k="' + j + '"]');
        if (!b) return;
        b.classList.add('hit');
        setTimeout(() => b.classList.remove('hit'), 140);
    }

    function onKey(e) {
        input = e.target;
        if (!on) return;
        // 電腦或手機自己的輸入法正在處理（韓文輸入法、注音…）：不攔
        if (e.isComposing || e.keyCode === 229 || e.key === 'Process' || e.key === 'Unidentified') { comp = null; return; }
        if (e.key === 'Shift' || e.key === 'CapsLock') return;
        if (e.ctrlKey || e.metaKey || e.altKey) { comp = null; return; }
        if (e.key === 'Backspace') {
            if (composingNow(input)) { e.preventDefault(); type('back'); }
            else comp = null;
            return;
        }
        // 只認英文字母鍵（大寫鎖定不影響，看有沒有按著 Shift）；其他鍵照原樣，並結束組字
        const j = /^[a-zA-Z]$/.test(e.key) ? jamoOf(e.key, e.shiftKey) : null;
        if (j) { e.preventDefault(); type(j); flash(j); return; }
        comp = null;
    }

    function keyHtml(j) {
        const s = shift && SHIFTED[j] ? SHIFTED[j] : j;
        const alt = !shift && SHIFTED[j] ? `<i class="hkb-alt">${SHIFTED[j]}</i>` : '';
        const lat = LATIN[j] ? `<i class="hkb-lat">${shift && SHIFTED[j] ? LATIN[j].toUpperCase() : LATIN[j]}</i>` : '';
        return `<button type="button" class="hkb-key" data-k="${s}" lang="ko">${s}${alt}${lat}</button>`;
    }
    function symHtml(c) {
        return `<button type="button" class="hkb-key" data-k="${c === '"' ? '&quot;' : c}">${c}</button>`;
    }

    function render() {
        if (!panel) return;
        // 用螢幕鍵盤時不要再跳出手機自己的鍵盤（擋住題目）；關掉就恢復用手機或電腦的輸入法
        if (input) { if (on && window.matchMedia('(pointer: coarse)').matches) input.setAttribute('inputmode', 'none'); else input.removeAttribute('inputmode'); }
        const multi = input && input.tagName === 'TEXTAREA';
        const enter = multi ? '<button type="button" class="hkb-key fn" data-k="enter">換行</button>' : '';
        const back = '<button type="button" class="hkb-key fn" data-k="back" aria-label="刪除">刪除</button>';
        let keys = '';
        if (on && !fold && layer === 'ko') {
            keys = `<div class="hkb-keys">
                <div class="hkb-row">${Array.from(ROWS[0]).map(keyHtml).join('')}</div>
                <div class="hkb-row half">${Array.from(ROWS[1]).map(keyHtml).join('')}</div>
                <div class="hkb-row"><button type="button" class="hkb-key fn ${shift ? 'on' : ''}" data-k="shift" aria-label="Shift 雙子音">⇧ 雙子音</button>${Array.from(ROWS[2]).map(keyHtml).join('')}${back}</div>
                <div class="hkb-row"><button type="button" class="hkb-key fn" data-k="layer">123</button>${symHtml(',')}<button type="button" class="hkb-key space" data-k=" ">空白</button>${symHtml('.')}${enter}</div></div>`;
        } else if (on && !fold) {
            keys = `<div class="hkb-keys">
                <div class="hkb-row">${Array.from(SYM_ROWS[0]).map(symHtml).join('')}</div>
                <div class="hkb-row">${Array.from(SYM_ROWS[1]).map(symHtml).join('')}</div>
                <div class="hkb-row">${Array.from(SYM_ROWS[2]).map(symHtml).join('')}${back}</div>
                <div class="hkb-row"><button type="button" class="hkb-key fn" data-k="layer" lang="ko">한글</button><button type="button" class="hkb-key space" data-k=" ">空白</button>${enter}</div></div>`;
        }
        panel.classList.toggle('is-off', !on);
        panel.innerHTML = `
            <div class="hkb-head">
                <div class="hkb-mode" role="group" aria-label="輸入方式">
                    <button type="button" class="hkb-mode-btn ${on ? 'on' : ''}" data-mode="1">韓文鍵盤</button>
                    <button type="button" class="hkb-mode-btn ${on ? '' : 'on'}" data-mode="0">用自己的輸入法</button>
                </div>
                <span class="hkb-note">${on ? '<span class="hkb-pc">電腦鍵盤直接打也會變韓文：r＝ㄱ、k＝ㅏ，Shift＋r＝ㄲ</span><span class="hkb-touch">點按鍵打字，雙子音（ㄲㄸㅃㅆㅉ）先按 ⇧</span>'
                                          : '螢幕鍵盤已關閉，請切換到手機或電腦自己的韓文輸入法'}</span>
                ${on ? `<button type="button" class="hkb-fold" data-fold="1">${fold ? '顯示按鍵' : '收起按鍵'}</button>` : ''}
            </div>${keys}`;
        panel.querySelectorAll('.hkb-mode-btn').forEach(b => b.addEventListener('click', () => {
            on = b.dataset.mode === '1';
            comp = null;
            try { localStorage.setItem(STORE, on ? '1' : '0'); } catch (err) { /* ignore */ }
            render();
            if (input) input.focus();
        }));
        const f = panel.querySelector('.hkb-fold');
        if (f) f.addEventListener('click', () => {
            fold = !fold;
            try { localStorage.setItem(STORE_FOLD, fold ? '1' : '0'); } catch (err) { /* ignore */ }
            render();
            if (input) input.focus();
        });
    }

    // 按鍵：手指或滑鼠一碰就打（不等放開，連打才不會漏字）；按住刪除鍵連續刪
    let repeat = null;
    function stopRepeat() { clearTimeout(repeat); repeat = null; }
    function hit(b) {
        const k = b.dataset.k;
        if (k === 'shift') { shift = !shift; render(); return; }
        if (k === 'layer') { layer = layer === 'ko' ? 'sym' : 'ko'; shift = false; render(); return; }
        type(k === 'enter' ? '\n' : k);
        if (shift) { shift = false; render(); }
    }
    function onPanelDown(e) {
        const b = e.target.closest('.hkb-key');
        if (!b || !panel.contains(b)) return;
        e.preventDefault();                     // 不要讓輸入框失去焦點
        if (e.type === 'pointerdown' && e.button) return;
        hit(b);
        stopRepeat();
        // 按住刪除鍵：0.4 秒後開始連續刪，按越久刪越快（每秒約 12 個字 → 25 → 50）
        if (b.dataset.k === 'back') {
            let n = 0;
            const again = () => { type('back'); n++; repeat = setTimeout(again, n < 12 ? 80 : n < 40 ? 40 : 20); };
            repeat = setTimeout(again, 400);
        }
    }

    function makePanel() {
        const p = document.createElement('div');
        p.className = 'hkb-panel';
        p.addEventListener('pointerdown', onPanelDown);
        p.addEventListener('mousedown', (e) => { if (e.target.closest('.hkb-key')) e.preventDefault(); });
        ['pointerup', 'pointercancel', 'pointerleave'].forEach(t => p.addEventListener(t, stopRepeat));
        // 手指按住時不要跳出長按選單，放開（不管放在哪裡）、切到別的視窗就停
        p.addEventListener('contextmenu', (e) => { if (e.target.closest('.hkb-key')) e.preventDefault(); });
        if (!window.__hkbStop) {
            window.__hkbStop = true;
            ['pointerup', 'pointercancel', 'blur'].forEach(t => window.addEventListener(t, stopRepeat));
        }
        // 鍵盤操作（Tab 到按鍵上按 Enter／空白鍵）
        p.addEventListener('click', (e) => { const b = e.target.closest('.hkb-key'); if (b && e.detail === 0) hit(b); });
        return p;
    }

    function listen(el) {
        el.setAttribute('lang', 'ko');
        el.setAttribute('autocapitalize', 'off');
        el.setAttribute('autocomplete', 'off');
        el.addEventListener('keydown', onKey);
        el.addEventListener('focus', () => { const changed = input !== el; input = el; if (changed) comp = null; render(); });
        // 內容被別的方式改掉（自己的輸入法、貼上）或游標被點到別處：結束組字
        el.addEventListener('input', () => { if (!writing) comp = null; });
        el.addEventListener('pointerdown', () => { comp = null; });
        el.addEventListener('blur', () => { stopRepeat(); });
    }

    function attach(el) {
        input = el; comp = null;
        listen(el);
        panel = makePanel();
        el.closest('.answer-row').after(panel);
        render();
    }

    // 一頁好幾個輸入框共用一個螢幕鍵盤（韓檢寫作）：按鍵打進目前游標所在的框
    function attachAll(els, holder) {
        els.forEach(listen);
        input = els[0] || null; comp = null;
        panel = makePanel();
        holder.appendChild(panel);
        render();
    }

    window.HangulKeyboard = { attach, attachAll, compose, decompose, press, simulate };
})();
