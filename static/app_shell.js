/* 手機版 APP 外殼（app_shell.py 插入，樣式 app_shell.css）。是不是手機在 <head> 就判斷好（html.as-m），這裡處理之後的事。 */
(function () {
    var mq = window.matchMedia('(max-width: 760px)');
    var root = document.documentElement;

    // 寬表格包進 .as-scroll：表格自己左右滑，整頁不跟著動
    function wrapTables() {
        if (!mq.matches) return;
        document.querySelectorAll('table').forEach(function (tb) {
            if (tb.closest('.as-scroll') || !tb.offsetParent) return;
            var p = tb.parentElement;
            for (var el = p; el && el !== document.body; el = el.parentElement) {
                var ox = getComputedStyle(el).overflowX;
                if (ox === 'auto' || ox === 'scroll' || ox === 'hidden') return;   // 外層本來就會左右滑
            }
            if (tb.scrollWidth <= p.clientWidth + 2) return;
            var w = document.createElement('div');
            w.className = 'as-scroll';
            p.insertBefore(w, tb);
            w.appendChild(tb);
        });
    }
    function apply() {
        root.classList.toggle('as-m', mq.matches);
        wrapTables();
    }
    apply();
    if (mq.addEventListener) mq.addEventListener('change', apply); else if (mq.addListener) mq.addListener(apply);
    window.addEventListener('load', wrapTables);

    // 雙指縮放（iPhone 不理會 maximum-scale 時）擋下；連點兩下放大由 CSS 的 touch-action: manipulation 擋
    document.addEventListener('gesturestart', function (e) { if (mq.matches) e.preventDefault(); }, { passive: false });
    // 讓 iPhone 的 :active 按下回饋生效
    document.addEventListener('touchstart', function () {}, { passive: true });
})();
