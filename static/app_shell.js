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

    // 手機標題列已經寫了頁名：頁面裡一模一樣的大標題收起來，不重複
    function hideSameTitle() {
        var bar = document.querySelector('.as-title');
        if (!bar) return;
        var name = bar.textContent.replace(/\s+/g, '');
        document.querySelectorAll('h1').forEach(function (h) {
            if (h.textContent.replace(/\s+/g, '') !== name) return;
            h.classList.add('as-same');
            var box = h.parentElement;   // 標題區只剩這個大標題：整塊收起來，不留空白
            if (box.children.length !== 1) return;
            if (box.matches('.banner, .summary, .welcome-banner')) box.classList.add('as-same');
            else if (box.matches('.lh > .in')) box.parentElement.classList.add('as-same');
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', hideSameTitle); else hideSameTitle();

    // 左上角漢堡選單
    document.addEventListener('click', function (e) {
        var menu = document.getElementById('as-menu');
        if (!menu) return;
        if (e.target.closest('[data-as-menu]')) {
            var help = document.querySelector('.gd-help');
            menu.querySelector('[data-guide]').hidden = !help;      // 這一頁有引導才列出
            menu.showModal();
        } else if (e.target === menu || e.target.closest('.as-menu-x')) menu.close();
        else if (e.target.closest('.as-menu [data-guide]')) { menu.close(); document.querySelector('.gd-help').click(); }
    });
    window.addEventListener('pageshow', function (e) { var m = document.getElementById('as-menu'); if (e.persisted && m && m.open) m.close(); });

    // 雙指縮放（iPhone 不理會 maximum-scale 時）擋下；連點兩下放大由 CSS 的 touch-action: manipulation 擋
    document.addEventListener('gesturestart', function (e) { if (mq.matches) e.preventDefault(); }, { passive: false });
    // 讓 iPhone 的 :active 按下回饋生效
    document.addEventListener('touchstart', function () {}, { passive: true });
})();

/* 開在主頁小視窗裡的頁面：連到別頁的連結整頁打開；送出表單時告訴伺服器是在小視窗裡（classes.pop_redirect） */
(function () {
    if (!document.documentElement.classList.contains('as-pop')) return;
    document.addEventListener('click', function (e) {
        var a = e.target.closest('a[href]'); if (a && !a.target && a.pathname !== location.pathname) a.target = '_top';
    }, true);
    document.addEventListener('submit', function (e) {
        var f = e.target; if (f.method !== 'post' || f.elements.pop) return;
        var i = document.createElement('input'); i.type = 'hidden'; i.name = 'pop'; i.value = '1'; f.appendChild(i);
    }, true);
})();
