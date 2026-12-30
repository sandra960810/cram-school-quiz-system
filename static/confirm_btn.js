/* 確認按鈕改成「再按一次確認」，不用瀏覽器的 confirm() 對話框。
   原因：LINE 等內建瀏覽器、Claude 內建瀏覽器，或曾勾選「不要讓此頁面再顯示對話方塊」的瀏覽器，
   confirm() 會直接回傳 false，按鈕按了沒反應（2026-12-17 取消停課按不下去）。
   樣板照舊寫 onclick="return confirm('…')"／onsubmit="return confirm('…')"：
   第一次按，按鈕變成「再按一次確認」並在畫面上方顯示原本的提示文字；6 秒內再按同一顆才送出。 */
(function () {
    var WAIT = 6000;
    var toast;
    function show(msg) {
        if (!toast) {
            toast = document.createElement('div');
            toast.setAttribute('role', 'alert');
            toast.style.cssText = 'position:fixed;left:50%;top:14px;transform:translateX(-50%);z-index:99999;max-width:min(92vw,520px);' +
                'padding:12px 18px;border-radius:12px;background:#1f1d1a;color:#fff;font-size:15px;line-height:1.55;box-shadow:0 6px 24px rgba(0,0,0,.25);';
        }
        // 視窗（dialog）開著時要放在視窗裡，否則會被蓋住
        var dlg = document.querySelectorAll('dialog[open]');
        (dlg[dlg.length - 1] || document.body).appendChild(toast);
        toast.textContent = msg + '（請再按一次確認）';
        toast.style.display = 'block';
        clearTimeout(toast._t);
        toast._t = setTimeout(function () { toast.style.display = 'none'; }, WAIT);
    }
    function target(e) {
        if (!e) return null;
        var el = e.submitter || e.target || e.currentTarget;
        if (el && el.tagName === 'FORM') el = el.querySelector('button[type=submit],button:not([type]),input[type=submit]') || el;
        return el && el.closest ? (el.closest('button,a,input,form') || el) : el;
    }
    function reset(el) {
        delete el.dataset.armed;
        el.classList.remove('is-armed');
        if (el._label != null) { if ('value' in el && el.tagName === 'INPUT') el.value = el._label; else el.textContent = el._label; el._label = null; }
    }
    window.confirm = function (msg) {
        var el = target(window.event);
        if (!el) return true;
        var t = +el.dataset.armed || 0;
        if (t && Date.now() - t < WAIT) {
            reset(el);
            if (toast) toast.style.display = 'none';
            return true;
        }
        el.dataset.armed = Date.now();
        el.classList.add('is-armed');
        if (el.tagName === 'BUTTON' || el.tagName === 'A') { el._label = el.textContent; el.textContent = '再按一次確認'; }
        else if (el.tagName === 'INPUT') { el._label = el.value; el.value = '再按一次確認'; }
        show(msg || '確定執行？');
        clearTimeout(el._rt);
        el._rt = setTimeout(function () { reset(el); }, WAIT);
        return false;
    };
})();
