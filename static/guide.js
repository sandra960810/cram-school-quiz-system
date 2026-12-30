/* 第一次操作的使用引導（內容在 guide.py，由 app_shell.py 插入；樣式 guide.css）。
   第一次打開功能時一步一步圈出按鈕說明；看完或略過就不再自動出現，「使用引導」按鈕可以重看。 */
(function () {
    var G = window.APP_GUIDE;
    if (!G || document.documentElement.classList.contains('as-pop')) return;      // 主頁小視窗裡的頁面不放引導
    var STORE = 'guide-seen-' + G.sid;
    var box, hole, card, steps, at = 0, startY = 0, lastFocus = null, raf = 0, lastPos = '', nothing = false;

    function local() {
        try { return JSON.parse(localStorage.getItem(STORE) || '[]'); } catch (e) { return []; }
    }
    // 本人的紀錄以伺服器為準；瀏覽器也記一份，按「上一頁」回到舊畫面時才不會又跳出來
    function isSeen() {
        var l = local();
        return G.seen || l.indexOf(G.key) >= 0 || l.indexOf('*') >= 0;
    }
    function remember(key) {
        var l = local();
        if (l.indexOf(key) < 0) {
            l.push(key);
            try { localStorage.setItem(STORE, JSON.stringify(l)); } catch (e) { /* 無痕模式：這次不記 */ }
        }
        if (G.save) {
            fetch('/api/guide/seen', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ student_id: G.sid, key: key }) }).catch(function () {});
        }
    }

    function visible(el) {
        var r = el.getBoundingClientRect();
        return r.width > 4 && r.height > 4 && getComputedStyle(el).visibility !== 'hidden';
    }
    function find(sel) {
        return Array.prototype.find.call(document.querySelectorAll(sel), visible) || null;
    }
    function usable() {
        return G.steps.filter(function (s) { return !s.sel || find(s.sel); });
    }

    function build() {
        box = document.createElement('div');
        box.className = 'gd';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        box.setAttribute('aria-labelledby', 'gd-title');
        box.setAttribute('aria-describedby', 'gd-text');
        box.innerHTML = '<div class="gd-hole"></div><div class="gd-card" tabindex="-1">' +
            '<div class="gd-top"><span class="gd-n"></span><button type="button" class="gd-skip">略過</button></div>' +
            '<h2 id="gd-title"></h2><p id="gd-text"></p>' +
            '<div class="gd-act"><button type="button" class="gd-off">關閉所有引導</button>' +
            '<button type="button" class="gd-prev">上一步</button><button type="button" class="gd-next"></button></div></div>';
        hole = box.querySelector('.gd-hole');
        card = box.querySelector('.gd-card');
        box.querySelector('.gd-skip').addEventListener('click', function () { close(G.key); });
        box.querySelector('.gd-off').addEventListener('click', function () { close('*'); });
        box.querySelector('.gd-prev').addEventListener('click', function () { show(at - 1); });
        box.querySelector('.gd-next').addEventListener('click', next);
        // 引導開著時，後面的頁面不跟著捲
        box.addEventListener('wheel', function (e) { e.preventDefault(); }, { passive: false });
        box.addEventListener('touchmove', function (e) { if (!e.target.closest('.gd-card')) e.preventDefault(); }, { passive: false });
    }

    function open(auto) {
        if (box && box.isConnected) return;
        steps = usable();
        nothing = !steps.length;
        if (nothing) {
            if (auto) return;
            steps = [{ sel: '', title: '目前畫面沒有引導', text: '這個畫面沒有需要說明的項目。回到上一頁或開始使用後，可再點選「使用引導」查看。' }];
        }
        if (!box) build();
        startY = window.scrollY;
        lastFocus = document.activeElement;
        // 放在 <html> 底下：有些頁面的 body 有位移動畫，固定定位會跟著跑
        document.documentElement.appendChild(box);
        window.addEventListener('keydown', onKey, true);
        show(0);
        raf = requestAnimationFrame(track);
    }
    function close(key) {
        cancelAnimationFrame(raf);
        window.removeEventListener('keydown', onKey, true);
        box.remove();
        lastPos = '';
        window.scrollTo({ top: startY, behavior: 'instant' });
        if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
        if (!nothing) remember(key);
    }
    function next() {
        if (at >= steps.length - 1) close(G.key); else show(at + 1);
    }

    // 頁面自己的快捷鍵（滑卡的左右鍵、測驗的 Enter）在引導開著時不能動作
    function onKey(e) {
        e.stopImmediatePropagation();
        if (e.key === 'Escape') { e.preventDefault(); close(G.key); }
        else if (e.key === 'ArrowRight') { e.preventDefault(); next(); }
        else if (e.key === 'ArrowLeft') { e.preventDefault(); if (at) show(at - 1); }
        else if (e.key === 'Tab') {
            var b = Array.prototype.filter.call(card.querySelectorAll('button'), visible);
            var i = b.indexOf(document.activeElement);
            e.preventDefault();
            b[(i + (e.shiftKey ? -1 : 1) + b.length) % b.length].focus();
        } else if ((e.key === 'Enter' || e.key === ' ') && (document.activeElement === card || !card.contains(document.activeElement))) {
            e.preventDefault();
            next();
        }
    }

    // 手機上方標題列、下方分頁列蓋住的高度
    function insets() {
        var top = document.querySelector('.as-bar'), bottom = document.querySelector('.as-tabs');
        return { t: top && visible(top) ? top.getBoundingClientRect().height : 0,
                 b: bottom && visible(bottom) ? bottom.getBoundingClientRect().height : 0 };
    }
    function show(i) {
        at = i;
        var s = steps[i], last = i === steps.length - 1;
        box.querySelector('.gd-n').textContent = (i + 1) + ' / ' + steps.length;
        box.querySelector('#gd-title').textContent = s.title;
        box.querySelector('#gd-text').textContent = s.text;
        box.querySelector('.gd-prev').hidden = i === 0;
        box.querySelector('.gd-off').hidden = i !== 0 || nothing;
        box.querySelector('.gd-skip').hidden = last;
        box.querySelector('.gd-next').textContent = last ? '知道了' : '下一步';
        var el = s.sel && find(s.sel);
        if (el && !el.closest('.as-bar, .as-tabs')) {
            var r = el.getBoundingClientRect(), n = insets(), room = innerHeight - n.t - n.b;
            var h = Math.min(r.height, room * .45);
            // 圈起來的地方放在畫面偏上，下方留給說明
            if (r.top < n.t + 12 || r.top + h + card.offsetHeight + 30 > innerHeight - n.b) {
                window.scrollBy({ top: r.top - n.t - Math.max(16, (room - h - card.offsetHeight) / 3), behavior: 'instant' });
            }
        }
        lastPos = '';
        place();
        card.focus({ preventScroll: true });
    }
    function place() {
        var s = steps[at], el = s.sel && find(s.sel), vw = document.documentElement.clientWidth, vh = innerHeight;
        var r = el ? el.getBoundingClientRect() : null;
        var pos = [r && r.left, r && r.top, r && r.width, r && r.height, vw, vh, card.offsetHeight].join();
        if (pos === lastPos) return;
        lastPos = pos;
        var cw = card.offsetWidth, ch = card.offsetHeight;
        box.classList.toggle('is-center', !r);
        if (!r) {
            hole.style.cssText = '';
            card.style.left = (vw - cw) / 2 + 'px';
            card.style.top = Math.max(12, (vh - ch) / 2) + 'px';
            return;
        }
        var pad = 6, gap = 12, bar = el.closest('.as-bar, .as-tabs'), n = insets();
        var x1 = Math.max(4, r.left - pad), x2 = Math.min(vw - 4, r.right + pad);
        var y1 = Math.max(bar ? 0 : n.t + 2, r.top - pad);
        var y2 = Math.min(vh - (bar ? 0 : n.b + 2), r.bottom + pad, y1 + Math.max(vh * .5, 80));
        hole.style.cssText = 'left:' + x1 + 'px;top:' + y1 + 'px;width:' + (x2 - x1) + 'px;height:' + Math.max(0, y2 - y1) + 'px';
        var top = y2 + gap;
        if (top + ch > vh - 8) top = y1 - gap - ch;          // 下面放不下就放上面
        if (top < 8) top = vh - ch - 12;                     // 上面也放不下：靠畫面最下方
        card.style.top = top + 'px';
        card.style.left = Math.min(Math.max(12, (x1 + x2) / 2 - cw / 2), vw - cw - 12) + 'px';
    }
    function track() {   // 轉向、鍵盤收起、內容載入後位置改變時跟著移動
        place();
        raf = requestAnimationFrame(track);
    }

    // 「使用引導」按鈕：手機放在頁面最下面（2026-12-30 使用者要求標題列不要「？」），電腦放在返回鍵那一排（主頁放品牌列右邊）
    function addButtons() {
        function add(parent, before, foot) {
            if (!parent) return;
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'gd-help' + (foot ? ' is-foot' : '');
            b.setAttribute('aria-label', '使用引導');
            b.innerHTML = (foot ? '' : '<span class="q" aria-hidden="true">?</span>') + '<span class="t">使用引導</span>';
            b.addEventListener('click', function () { open(false); });
            parent.insertBefore(b, before || null);
        }
        var bar = document.querySelector('.as-bar');
        var end = document.querySelector('.admin-entry');      // 主頁：和「登出」排在一起
        if (bar && end) add(end, null, true);
        else if (bar) add(document.body, document.querySelector('.as-bottom-space') || bar, true);
        add(document.querySelector('.nav-row') || document.querySelector('.sys-brand'), null, false);
    }

    function start() {
        addButtons();
        // 等進場動畫結束再量位置
        if (!isSeen()) setTimeout(function () { if (!document.querySelector('dialog[open]')) open(true); }, 700);      // 小視窗開著時不蓋上引導，下次再出現
    }
    if (document.readyState === 'complete') start(); else window.addEventListener('load', start);
})();
