/* 從任何清單點進學員頁，左上角「‹」改成返回那個清單：篩選、頁數、捲動位置都保留（2026-12-30 使用者要求姓名要能點進個人資訊）。
   只記在這個分頁的 sessionStorage；記錄的是清單網址與位置，不記學員資料。 */
(function () {
    var KEY = 'lr_from', BACK = 'lr_scroll', PAGE = /^\/admin\/classes\/learner\/(\d+)/;
    var here = location.pathname + location.search, me = PAGE.exec(location.pathname);
    function get(k) { try { return JSON.parse(sessionStorage.getItem(k)); } catch (e) { return null; } }
    function set(k, v) { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* 存不了就照舊回學員列表 */ } }
    function path(u) { return String(u || '').split('?')[0]; }

    // 清單：點學員時記下來（整列可點的清單也算）
    document.addEventListener('click', function (e) {
        if (me || !e.target.closest) return;
        var a = e.target.closest('a[href]'), tr = a ? null : e.target.closest('tr.click');
        if (tr && !e.target.closest('button,input,select,label')) a = tr.querySelector('a.to-l');
        if (!a || a.classList.contains('cs-back')) return;
        var m = a.origin === location.origin && PAGE.exec(a.pathname);
        if (!m) return;
        var old = get(KEY), from = null;
        try { from = PAGE.exec(new URL(document.referrer).pathname); } catch (x) { /* 沒有來源 */ }
        // 從學員頁開出去的頁面（協議書等）再點回同一位學員：保留最早的清單，不要變成互相返回
        if (old && old.lid === m[1] && from && from[1] === m[1] && path(old.url) !== location.pathname) return;
        set(KEY, {lid: m[1], url: here, y: window.scrollY, title: document.title.split('｜')[0].trim()});
    }, true);

    if (me) {       // 學員頁
        var f = get(KEY), b = document.querySelector('a.cs-back[data-list]');
        if (b && f && f.lid === me[1] && /^\/admin(\/|$|\?)/.test(f.url)) {
            b.href = f.url; b.textContent = '‹ 返回' + (f.title ? ' ' + f.title : '');
            b.addEventListener('click', function () { set(BACK, f); });
        }
        return;
    }
    var s = get(BACK);      // 回到清單：捲到原本的位置
    if (!s) return;
    try { sessionStorage.removeItem(BACK); } catch (e) { /* 略 */ }
    if (s.url !== here) return;
    if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
    function go() { window.scrollTo({top: s.y, behavior: 'instant'}); }
    go();
    window.addEventListener('load', function () { go(); history.scrollRestoration = 'auto'; });
})();
