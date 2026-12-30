/* 直接拖曳排序：滑鼠、手機、平板共用（pointer events）。
   DragSort(容器, {whole: 滑鼠按住整塊都能拖, done: 順序有變時呼叫(編號陣列)})
   容器的每個子元素要有 data-id；.ds-h 是把手（手機只有按把手才拖，其他地方照常捲動），把手也能用方向鍵移動。
   被搜尋、篩選藏起來的項目照樣算在順序裡。按 Esc 取消。 */
window.DragSort = function (box, opt) {
    'use strict';
    var skipClick = false;
    function items() { return [].slice.call(box.children); }
    function ids() { return items().map(function (e) { return e.dataset.id; }); }
    function shown(e) { return e.offsetParent !== null && !e.hidden; }
    // 搬的是旁邊的項目，拖著的那個不離開畫面（離開的話手機會中斷拖曳）
    function put(el, to, after) {
        if (after) while (el.previousElementSibling !== to) box.insertBefore(el.nextElementSibling, el);
        else while (el.nextElementSibling !== to) box.insertBefore(el.previousElementSibling, el.nextElementSibling);
    }
    function start(e) {
        if (e.button || !e.isPrimary) return;
        var h = e.target.closest('.ds-h'), el = e.target;
        if (!h && !(opt.whole && e.pointerType === 'mouse')) return;
        while (el && el.parentNode !== box) el = el.parentNode;
        if (!el) return;
        var x = e.clientX, y = e.clientY, x0 = x, y0 = y, on = false, before = ids(), offX, offY, raf, pid = e.pointerId;
        function home() {       // 沒有位移時，這個項目現在該在的位置
            el.style.transform = '';
            return el.getBoundingClientRect();
        }
        function follow() {
            var r = home();
            el.style.transform = 'translate(' + (x - offX - r.left) + 'px,' + (y - offY - r.top) + 'px)';
        }
        function place() {
            var list = items().filter(shown), at = list.indexOf(el);
            var col = list.every(function (o) { return o === el || Math.abs(o.offsetLeft - list[0].offsetLeft) < 4; });
            // 直向清單看拖著那一塊的中間（高的卡片不用拖一整張的距離），好幾欄時看滑鼠在哪一張上
            var cy = y - offY + el.offsetHeight / 2;
            for (var i = 0; i < list.length; i++) {
                if (i === at) continue;
                var r = list[i].getBoundingClientRect(), hit;
                if (col) hit = i < at ? cy < mid(list[i]) : cy > mid(list[i]);
                else hit = x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
                if (!hit) continue;
                if (col && i > at) while (i + 1 < list.length && cy > mid(list[i + 1])) i++;
                put(el, list[i], i > at);
                break;
            }
            follow();
        }
        function mid(o) { var r = o.getBoundingClientRect(); return r.top + r.height / 2; }
        function edge() {       // 拖到畫面上下緣時自動捲動
            var v = window.innerHeight, d = y < 70 ? y - 70 : y > v - 70 ? y - v + 70 : 0, was = window.scrollY;
            if (d) { window.scrollBy(0, Math.max(-16, Math.min(16, d / 4))); if (window.scrollY !== was) place(); }
            raf = requestAnimationFrame(edge);
        }
        function move(ev) {
            if (ev.pointerId !== pid) return;
            x = ev.clientX; y = ev.clientY;
            if (!on) {
                if (Math.abs(x - x0) + Math.abs(y - y0) < 6) return;
                on = true;
                var r = el.getBoundingClientRect(); offX = x0 - r.left; offY = y0 - r.top;
                el.classList.add('ds-on'); document.documentElement.classList.add('ds-drag');
                raf = requestAnimationFrame(edge);
            }
            ev.preventDefault(); place();
        }
        function end(cancel) {
            document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up);
            document.removeEventListener('pointercancel', stop); document.removeEventListener('keydown', key);
            if (!on) return;
            cancelAnimationFrame(raf);
            el.style.transform = ''; el.classList.remove('ds-on'); document.documentElement.classList.remove('ds-drag');
            skipClick = true; setTimeout(function () { skipClick = false; }, 60);      // 放開後不要點進課程
            if (cancel) before.forEach(function (i) { box.appendChild(items().filter(function (o) { return o.dataset.id === i; })[0]); });
            else if (ids().join() !== before.join()) opt.done(ids());
        }
        function up(ev) { if (ev.pointerId === pid) end(false); }
        function stop(ev) { if (ev.pointerId === pid) end(true); }
        function key(ev) { if (ev.key === 'Escape') end(true); }
        document.addEventListener('pointermove', move, {passive: false}); document.addEventListener('pointerup', up);
        document.addEventListener('pointercancel', stop); document.addEventListener('keydown', key);
    }
    box.addEventListener('pointerdown', start);
    box.addEventListener('dragstart', function (e) { e.preventDefault(); });        // 卡片是連結，不要變成拖連結
    box.addEventListener('click', function (e) {
        if (skipClick || e.target.closest('.ds-h')) { e.preventDefault(); e.stopPropagation(); }
    }, true);
    box.addEventListener('keydown', function (e) {
        var h = e.target.closest('.ds-h'); if (!h) return;
        var d = {ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1}[e.key];
        if (e.key === 'Enter') e.preventDefault();
        if (!d) return;
        e.preventDefault();
        var el = h; while (el.parentNode !== box) el = el.parentNode;
        var list = items().filter(shown), to = list[list.indexOf(el) + d];
        if (!to) return;
        put(el, to, d > 0); h.focus(); el.scrollIntoView({block: 'nearest'});
        opt.done(ids());
    });
};
