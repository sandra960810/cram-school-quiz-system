/* 業務專區「優惠活動」修改內文：直接在版面上打字，儲存時整頁送出（伺服器端 promos.clean 再清一次） */
(function () {
    var pm = document.getElementById('pm'), secs = pm.querySelector('.pm-secs'), err = document.getElementById('pm-err'), save = document.getElementById('pm-save'), dirty = false;
    function $$(s, r) { return Array.prototype.slice.call((r || pm).querySelectorAll(s)); }
    function touch() { dirty = true; }
    function on(root) { $$('[data-k]', root).forEach(function (e) { e.contentEditable = 'true'; e.spellcheck = false; }); }
    function rich(n) { n = n && (n.nodeType === 1 ? n : n.parentElement); return n && n.closest('#pm .pm-b'); }
    function here(sel) {      // 游標所在的元素（只限內文）
        var n = getSelection().anchorNode;
        return rich(n) ? (n.nodeType === 1 ? n : n.parentElement).closest(sel) : null;
    }
    function say(t) { err.textContent = t; err.hidden = !t; }
    on(pm);
    try { document.execCommand('styleWithCSS', false, false); document.execCommand('defaultParagraphSeparator', false, 'p'); } catch (e) {}
    pm.addEventListener('input', touch);
    pm.addEventListener('paste', function (e) {      // 只貼文字，不帶 Word、網頁的格式
        e.preventDefault();
        var t = (e.clipboardData || window.clipboardData).getData('text/plain');
        document.execCommand('insertText', false, rich(e.target) ? t : t.replace(/\s+/g, ' '));
    });
    pm.addEventListener('drop', function (e) { e.preventDefault(); });
    pm.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' || e.isComposing) return;
        if (!rich(e.target)) e.preventDefault();      // 標題只有一行
        else if (here('td, th')) { e.preventDefault(); document.execCommand('insertLineBreak'); }
    });
    document.querySelector('.pm-bar').addEventListener('mousedown', function (e) { if (e.target.closest('button')) e.preventDefault(); });      // 按工具時不要失去選取範圍
    document.querySelector('.pm-bar').addEventListener('click', function (e) {
        var b = e.target.closest('button');
        if (!b) return;
        say('');
        if (b.dataset.cmd) {
            if (b.dataset.cmd !== 'undo' && !rich(getSelection().anchorNode)) return say('請先選取內文');
            document.execCommand(b.dataset.cmd); touch();
        } else if (b.dataset.row) {
            var tr = here('tr');
            if (!tr) return say('請先點選表格中的一列');
            if (b.dataset.row === 'add') {
                var body = tr.closest('table').tBodies[0], n = document.createElement('tr');
                Array.prototype.forEach.call(tr.cells, function () { n.appendChild(document.createElement('td')).innerHTML = '<br>'; });
                if (tr.parentElement === body) tr.after(n); else body.prepend(n);
                getSelection().collapse(n.cells[0], 0);
            } else if (tr.closest('thead') || tr.parentElement.rows.length < 2) return say('標題列與最後一列無法刪除，可改為刪除區塊');
            else tr.remove();
            touch();
        } else if (b.dataset.new) {
            var s = document.getElementById('pm-' + b.dataset.new).content.firstElementChild.cloneNode(true);
            var at = getSelection().anchorNode, cur = at && (at.nodeType === 1 ? at : at.parentElement).closest('#pm .pm-s');
            if (cur) cur.after(s); else secs.appendChild(s);
            on(s); s.scrollIntoView({block: 'center'}); getSelection().selectAllChildren(s.querySelector('h3')); touch();
        }
    });
    secs.addEventListener('click', function (e) {
        var b = e.target.closest('.pm-sb button'), s = b && b.closest('.pm-s');
        if (!b) return;
        if (b.hasAttribute('data-del')) { if (!confirm('刪除這個區塊？')) return; s.remove(); }
        else if (b.hasAttribute('data-up')) { if (s.previousElementSibling) s.previousElementSibling.before(s); }
        else if (s.nextElementSibling) s.nextElementSibling.after(s);
        if (s.isConnected) s.scrollIntoView({block: 'nearest'});
        touch();
    });
    function text(k, r) { return (r || pm).querySelector('[data-k="' + k + '"]').textContent; }
    save.addEventListener('click', function () {
        var fd = new FormData();
        fd.append('csrf', PM.csrf); fd.append('action', 'save'); fd.append('id', PM.id); fd.append('rev', PM.rev);
        fd.append('data', JSON.stringify({title: text('title'), period: text('period'), note: text('note'),
            secs: $$('.pm-s').map(function (s) { return {t: text('t', s), h: s.querySelector('.pm-b').innerHTML}; })}));
        save.disabled = true; say('');
        fetch(PM.url, {method: 'POST', body: fd}).then(function (r) { return r.json(); }).then(function (d) {
            if (!d.ok) throw d;
            dirty = false; location.href = d.url;
        }).catch(function (d) { save.disabled = false; say(d.msg || '儲存失敗，內容仍在畫面上。請確認網路與登入狀態後再按一次儲存。'); });
    });
    window.addEventListener('beforeunload', function (e) { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
})();
