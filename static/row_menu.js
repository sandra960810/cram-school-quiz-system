/* 清單列右邊的「⋯」選單（templates/_row_menu.html）。
   選單用 position: fixed 依按鈕位置擺放，才不會被卡片或左右滑動的表格切掉；下面放不下就往上開。
   點外面、按 Esc 會關閉，捲動時跟著按鈕走、按鈕捲出畫面才關閉；要「再按一次確認」的按鈕（confirm_btn.js）第一次按不關。 */
(function () {
    var GAP = 6, EDGE = 8;
    function opened() { return document.querySelectorAll('details.rm[open]'); }
    function closeAll(except) { opened().forEach(function (d) { if (d !== except) d.open = false; }); }
    function place(d) {
        var b = d.querySelector('summary').getBoundingClientRect(), l = d.querySelector('.rm-list');
        l.style.maxHeight = (window.innerHeight - EDGE * 2) + 'px';
        var w = l.offsetWidth, h = l.offsetHeight, top = b.bottom + GAP;
        if (top + h > window.innerHeight - EDGE) top = Math.max(EDGE, b.top - GAP - h);
        l.style.left = Math.max(EDGE, Math.min(b.right - w, window.innerWidth - w - EDGE)) + 'px';
        l.style.top = top + 'px';
    }
    document.addEventListener('toggle', function (e) {      // toggle 不會冒泡，用擷取階段接
        var d = e.target;
        if (!d.matches || !d.matches('details.rm') || !d.open) return;
        closeAll(d);
        place(d);
    }, true);
    document.addEventListener('click', function (e) {
        var d = e.target.closest && e.target.closest('details.rm');
        closeAll(d);
        if (!d || e.target.closest('summary')) return;
        var it = e.target.closest('a, button, label');
        if (it && !it.classList.contains('is-armed')) d.open = false;
    });
    // 「修改」：展開或收起這一列下面的修改表單
    document.addEventListener('click', function (e) {
        var b = e.target.closest && e.target.closest('[data-edit-row]');
        var f = b && b.closest('.cl-row').querySelector('details.row-edit');
        if (!f) return;
        f.open = !f.open;
        if (f.open) f.scrollIntoView({block: 'nearest'});
    });
    document.addEventListener('keydown', function (e) {
        var d = opened()[0];
        if (!d) return;
        if (e.key === 'Escape') { d.open = false; d.querySelector('summary').focus(); return; }
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
        var its = Array.prototype.filter.call(d.querySelectorAll('.rm-list a, .rm-list button'), function (x) { return !x.disabled; });
        if (!its.length) return;
        e.preventDefault();
        var i = its.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
        its[(i + its.length) % its.length].focus();
    });
    window.addEventListener('scroll', function (e) {
        if (e.target.closest && e.target.closest('.rm-list')) return;
        opened().forEach(function (d) {
            var b = d.querySelector('summary').getBoundingClientRect();
            if (b.bottom < 0 || b.top > window.innerHeight) d.open = false; else place(d);
        });
    }, true);
    window.addEventListener('resize', function () { closeAll(); });
})();
