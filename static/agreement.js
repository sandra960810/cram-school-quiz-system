/* 後台協議書：填寫櫃台空格、修改內文（範本與單一份共用）。#agr 上的 data-mode 是 fill 或 edit。 */
(function () {
    var doc = document.getElementById('agr'); if (!doc) return;
    var mode = doc.dataset.mode, TYPES = JSON.parse(doc.dataset.types || '{}'), rev = JSON.parse(doc.dataset.rev || 'null');
    var msg = document.getElementById('agr-msg'), save = document.getElementById('agr-save'), dirty = false, saving = null;

    function say(t, bad) { if (msg) { msg.textContent = t; msg.classList.toggle('bad', !!bad); } }
    // 填寫尚未簽署的協議書：停下來幾秒就自動儲存（使用者要求）；修改內文要自己按儲存（已簽署的不能改）
    var AUTO = doc.dataset.auto === '1', timer = null;
    function auto() { if (saving) return saving.then(function () { if (dirty) auto(); }); if (dirty) store(); }
    function touch() { var s = document.getElementById('agr-saved'); if (s) s.textContent = ''; dirty = true; say(AUTO ? '尚未儲存，稍後自動儲存' : '尚未儲存'); if (AUTO) { clearTimeout(timer); timer = setTimeout(auto, 2500); } }
    // 還沒存就離開頁面：送出最後一次（頁面關掉也送得出去）
    window.addEventListener('pagehide', function () {
        if (!AUTO || !dirty || !navigator.sendBeacon) return;
        var fd = new FormData(); fd.append('csrf', doc.dataset.csrf); fd.append('payload', JSON.stringify(payload()));
        if (navigator.sendBeacon(doc.dataset.save, fd)) dirty = false;
    });
    window.addEventListener('beforeunload', function (e) { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

    function shown() {
        var v = {};
        doc.querySelectorAll('.fi').forEach(function (i) { v[i.dataset.f] = i.type === 'checkbox' ? (i.checked ? '1' : '') : i.value; });
        return v;
    }
    var base = mode === 'fill' ? shown() : {}, sent = null;      // base：伺服器上已有的內容（載入時與每次存好後）
    function payload() {
        if (mode === 'fill') {
            // 只送這個頁面改過的空格：頁面開著時系統更新或別人改過的其他空格，不會被畫面上的舊內容蓋回去
            var v = {}, now = shown();
            Object.keys(now).forEach(function (k) { if (now[k] !== (base[k] || '')) v[k] = now[k]; });
            sent = now;
            return {rev: rev, values: v, changed: 1};
        }
        doc.querySelectorAll('table').forEach(function (tb) {      // 內容刪光的整欄：儲存時一起拿掉（伺服器也會）
            var by = {};
            cols(tb).forEach(function (q) { var full = q.el.colSpan > 1 || q.el.rowSpan > 1 || q.el.textContent.replace(/\u200b/g, '').trim() || q.el.querySelector('span.f'); for (var i = 0; i < q.el.colSpan; i++) { var b = by[q.x + i] = by[q.x + i] || {els: []}; b.els.push(q.el); if (full) b.full = true; } });
            Object.keys(by).forEach(function (k) { if (!by[k].full) by[k].els.forEach(function (el) { el.remove(); }); });
        });
        var c = doc.cloneNode(true);
        c.querySelectorAll('span.f').forEach(function (f) { f.textContent = ''; });
        var nm = document.getElementById('agr-name'), p = {rev: rev, body: c.innerHTML};
        if (nm) p.name = nm.value;
        var cam = document.getElementById('agr-campus'); if (cam) p.campus = cam.value;
        return p;
    }
    // 儲存成功回傳 true；同時按兩次只送一次
    function store() {
        if (saving) return saving;
        if (!dirty) { say('內容沒有變動'); return Promise.resolve(true); }
        var fd = new FormData(); fd.append('csrf', doc.dataset.csrf); fd.append('payload', JSON.stringify(payload()));
        dirty = false; say('儲存中…');
        saving = fetch(doc.dataset.save, {method: 'POST', body: fd, credentials: 'same-origin'}).then(function (r) {
            // 網站正在更新重啟（502、503）當成暫時連不上：不要叫使用者重新整理，自動儲存會再試
            if (r.status >= 502 && r.status <= 504) return {ok: false, net: true, msg: AUTO ? '網站更新中，尚未儲存，稍後會自動再存一次' : '網站更新中，尚未儲存，請稍候一分鐘再按儲存，不要重新整理'};
            return r.json().catch(function () { return {ok: false, msg: '儲存失敗，請重新整理頁面（登入可能已過期）'}; });
        }).catch(function () { return {ok: false, net: true, msg: AUTO ? '網路中斷，尚未儲存，連上後會自動再存一次' : '網路中斷，尚未儲存，請再試一次'}; }).then(function (d) {
            saving = null;
            if (!d.ok) {
                dirty = true; say(d.msg, true);
                if (AUTO && d.net) { clearTimeout(timer); timer = setTimeout(auto, 5000); }     // 斷線或網站正在更新：過幾秒自動再試
                return false;
            }
            rev = d.rev; if (sent) { base = sent; sent = null; } if (!dirty) say(d.msg || (AUTO ? '已自動儲存 ' + new Date().toTimeString().slice(0, 5) : '已儲存'));
            doc.querySelectorAll('.lvx').forEach(function (s) { s.classList.toggle('xo', !!d.leave_x); });      // 堂數制：請假那兩格打叉
            // 伺服器跟著期間重新帶入的空格（補課期間）：畫面一起更新，下次儲存才不會把舊的送回去
            Object.keys(d.set || {}).forEach(function (k) { doc.querySelectorAll('.fi').forEach(function (i) { if (i.dataset.f === k) { if (i.type === 'checkbox') i.checked = !!d.set[k]; else i.value = d.set[k]; base[k] = d.set[k]; } }); });
            refresh(); return true;
        });
        return saving;
    }
    // 自己按「儲存」存好後：跳到最上面的簽署連結，可以直接複製（使用者要求）。自動儲存不跳，才不會打斷填寫；存不進去時留在原處看訊息
    if (save) save.addEventListener('click', function () {
        var link = AUTO && document.getElementById('agr-link');
        store().then(function (ok) { return ok && dirty ? store() : ok; }).then(function (ok) {
            if (!ok || !link) return;
            document.getElementById('agr-saved').textContent = '已儲存，可以複製連結傳給學生';
            link.scrollIntoView({block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
            document.getElementById('agr-copy').focus({preventScroll: true});
        });
    });
    // 「將錄入的內容」跟著剛存的協議書更新
    function refresh() {
        var old = document.querySelector('#plan table');
        if (!old) return;
        fetch(location.pathname, {credentials: 'same-origin'}).then(function (r) { return r.text(); }).then(function (h) {
            var n = new DOMParser().parseFromString(h, 'text/html').querySelector('#plan table');
            if (n) old.replaceWith(document.importNode(n, true));
        }).catch(function () {});
    }
    var pf = document.getElementById('plan-f');      // 換班別時結束日重新依班別計算
    if (pf) {
        // 雙修（班別含兩種以上語言）：各語言分開填開始日、結束日
        var pick = pf.elements.plan_id, langs = function () {
            var o = pick.selectedOptions[0], names = JSON.parse(o && o.dataset.langs || '{}'), dual = false;
            pf.querySelectorAll('.agr-lang').forEach(function (b) {
                var n = names[b.dataset.lang], on = !!n;
                b.hidden = b.disabled = !on; dual = dual || on;
                b.querySelector('legend span').textContent = on && n.indexOf(b.dataset.lang) < 0 ? '・' + n : '';
            });
            pf.querySelectorAll('.one').forEach(function (l) { l.hidden = dual; l.querySelector('input').disabled = dual; });
        };
        pick.addEventListener('change', function () { pf.querySelectorAll('[name^="end"], [name^="lessons"]').forEach(function (i) { i.value = ''; }); langs(); });
        langs();
    }
    // 換頁、列印、複製連結之前先存檔，學生看到的才是最新內容
    document.querySelectorAll('form[data-save-first]').forEach(function (f) {      // 選班別會整頁重新載入：先存好填到一半的內容
        f.addEventListener('submit', function (e) {
            if (!dirty) return;
            e.preventDefault();
            var b = e.submitter;
            store().then(function (ok) { if (ok) f.requestSubmit(b); });
        });
    });
    document.querySelectorAll('a[data-save-first]').forEach(function (a) {
        a.addEventListener('click', function (e) {
            if (!dirty) return;
            e.preventDefault();
            store().then(function (ok) { if (ok) location.href = a.href; });
        });
    });
    var cp = document.getElementById('agr-copy');
    if (cp) cp.addEventListener('click', function () {
        var i = document.getElementById('agr-url'), t = cp.lastChild;
        function done(ok) { t.textContent = ok ? ' 已複製' : ' 請手動複製'; setTimeout(function () { t.textContent = ' 複製連結'; }, 2500); }
        var all = cp.dataset.text + '\n' + i.value;      // 姓名＋說明文字＋連結一起複製，貼到 LINE 就看得到
        function old() {
            var x = document.createElement('textarea'); x.value = all; x.style.cssText = 'position:fixed;top:0;opacity:0';
            document.body.appendChild(x); x.select(); var ok = document.execCommand('copy'); x.remove(); i.select(); done(ok);
        }
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(all).then(function () { done(true); }, old);
        else old();
        if (dirty) store();
    });

    if (mode === 'fill') {
        // 重新開啟時：同一項資料的幾格內容相同＝還是帶入的，之後改其中一格另一格照樣跟著變
        var same = {};
        doc.querySelectorAll('.fi[data-key]').forEach(function (i) { if (i.dataset.key && i.type !== 'checkbox') (same[i.dataset.key] = same[i.dataset.key] || []).push(i); });
        Object.keys(same).forEach(function (k) {
            var g = same[k];
            if (g.length > 1 && g[0].value && g.every(function (i) { return i.value === g[0].value; })) g.forEach(function (i) { i._auto = true; });
        });
        var instalTotal = function () {
            var num = function (key) { var i = doc.querySelector('.fi[data-key="' + key + '"]'); return i ? parseFloat(String(i.value).replace(/[,，\s]/g, '')) : NaN; };
            var t = Math.round(num('instalpay') * num('instaln'));
            return t > 0 ? String(t) : '';
        };
        doc.querySelectorAll('.fi[data-key="instalamt"]').forEach(function (i) { if (i.value && i.value.replace(/[,，\s]/g, '') === instalTotal()) i._auto = true; });
        doc.addEventListener('input', function (e) {
            touch();
            var k = e.target.dataset.key;      // 同一項資料（姓名、手機…）出現在好幾處時一起帶入
            // 清空時不帶到其他格（改日期的途中欄位會暫時變空白，否則其他幾格跟著被清掉、又被自動儲存存起來）
            if (k && e.target.type === 'checkbox') doc.querySelectorAll('.fi[data-key="' + k + '"]').forEach(function (o) { o.checked = e.target.checked; });
            else if (k && e.target.value) doc.querySelectorAll('.fi[data-key="' + k + '"]').forEach(function (o) { if (o !== e.target && (!o.value || o._auto)) { o.value = e.target.value; o._auto = true; } });
            e.target._auto = false;
            if (e.target.dataset.label === '分期方式') {      // 前面選 MOMO 分期：貸款機構名稱帶入 MOMO（自己填過的不動；改選別的就清掉帶入的）
                doc.querySelectorAll('.fi[data-label="貸款機構名稱"]').forEach(function (o) {
                    if (e.target.value === 'MOMO分期') { if (!o.value || o._auto) { o.value = 'MOMO'; o._auto = true; } }
                    else if (o._auto || o.value === 'MOMO') { o.value = ''; o._auto = true; }
                });
            }
            if (['現金', '刷卡', '轉帳', '銀行分期'].indexOf(e.target.dataset.label.replace('（契約）', '')) >= 0) {      // 收費手續的「一次全部繳納／分期繳納」跟著繳費方式勾選
                var on = function (l) { return !!doc.querySelector('.fi[data-label="' + l + '"]:checked, .fi[data-label="' + l + '（契約）"]:checked'); };
                var inst = on('銀行分期'), once = !inst && (on('現金') || on('刷卡') || on('轉帳'));
                [['分期繳納', inst], ['一次全部繳納', once]].forEach(function (p) {
                    doc.querySelectorAll('.fi[data-label="' + p[0] + '"]').forEach(function (o) { if (!o._own) o.checked = p[1]; });
                });
            }
            if (e.target.dataset.label === '分期繳納' || e.target.dataset.label === '一次全部繳納') e.target._own = true;      // 自己勾過的不再自動改
            var loan = doc.querySelector('.loan');      // 沒有辦理分期：消費貸款那一段畫叉
            if (loan) {
                var any = function (sel) { return [].some.call(doc.querySelectorAll(sel), function (i) { return i.checked; }); };
                loan.classList.toggle('xo', !any('.fi[data-label^="銀行分期"], .fi[data-label="分期繳納"]') && any('.fi[data-label="現金"], .fi[data-label="現金（契約）"], .fi[data-label="刷卡"], .fi[data-label="刷卡（契約）"], .fi[data-label="轉帳"], .fi[data-label="一次全部繳納"]'));
            }
            if (k === 'instalpay' || k === 'instaln') {      // 分期總金額＝月付金×期數（自己改過的不動；填到一半算不出來時先不動）
                var t = instalTotal();
                if (t) doc.querySelectorAll('.fi[data-key="instalamt"]').forEach(function (o) { if (!o.value || o._auto) { o.value = t; o._auto = true; } });
            }
        });
        return;
    }
    if (mode !== 'edit') return;

    // ---- 修改內文 ----
    var prop = document.getElementById('agr-prop'), cur = null, last = null;
    function paint(f) {
        f.contentEditable = 'false';
        f.title = (f.dataset.who === 's' ? '學生填寫：' : '櫃台填寫：') + f.dataset.label;
        if (f.closest('table.wd')) { f.textContent = f.dataset.t === 'check' ? '☐' : '填空'; return; }      // 欄位很多的大表只放短標籤，表格才不會撐破
        f.textContent = (f.dataset.who === 's' ? '學生・' : '櫃台・') + f.dataset.label + (f.dataset.t === 'text' ? '' : '（' + TYPES[f.dataset.t].replace('（自動）', '') + '）') + (f.dataset.req === '1' ? ' ＊' : '');
    }
    doc.querySelectorAll('span.f').forEach(paint);
    try { document.execCommand('defaultParagraphSeparator', false, 'p'); } catch (e) {}
    document.addEventListener('selectionchange', function () {
        var s = getSelection(); if (s.rangeCount && doc.contains(s.anchorNode)) last = s.getRangeAt(0).cloneRange();
    });
    doc.addEventListener('input', touch);
    doc.addEventListener('paste', function (e) {      // 只貼文字，不帶 Word、網頁的格式
        e.preventDefault();
        document.execCommand('insertText', false, (e.clipboardData || window.clipboardData).getData('text/plain'));
    });
    doc.addEventListener('drop', function (e) { e.preventDefault(); });

    function pick(f) {
        if (cur) cur.classList.remove('on');
        cur = f; prop.hidden = !f;
        if (!f) return;
        f.classList.add('on');
        prop.querySelectorAll('[data-p]').forEach(function (i) { i.value = f.dataset[i.dataset.p]; });
        lock();
    }
    function lock() {      // 簽名與簽署日期一定是學生
        var t = cur.dataset.t, s = t === 'sign' || t === 'signdate', who = prop.querySelector('[data-p=who]');
        if (s) { cur.dataset.who = 's'; who.value = 's'; }
        who.disabled = s;
        prop.querySelector('[data-p=req]').disabled = cur.dataset.who === 'o' || t === 'signdate';
        prop.querySelector('[data-p=w]').parentNode.style.display = t === 'text' ? '' : 'none';
    }
    doc.addEventListener('click', function (e) { pick(e.target.closest('span.f')); });
    prop.addEventListener('input', function (e) {
        var p = e.target.dataset.p; if (!cur || !p) return;
        cur.dataset[p] = p === 'label' ? (e.target.value || TYPES[cur.dataset.t]) : e.target.value;
        if (cur.dataset.who === 'o') { cur.dataset.req = ''; prop.querySelector('[data-p=req]').value = ''; }
        lock(); paint(cur); touch();
    });
    prop.querySelector('[data-del]').addEventListener('click', function () { if (cur) { cur.remove(); pick(null); touch(); } });

    function here() { return last && doc.contains(last.startContainer) ? last : null; }
    document.querySelectorAll('[data-ins]').forEach(function (b) {
        b.addEventListener('mousedown', function (e) { e.preventDefault(); });
        b.addEventListener('click', function () {
            var r = here(), box = r && (r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentNode);
            if (!r || !box.closest('.pg')) return say('請先在內文點選要插入的位置', true);
            var host = box.closest('span.f'), f = document.createElement('span'), t = b.dataset.ins;
            f.className = 'f';
            Object.assign(f.dataset, {f: '', t: t, who: t === 'sign' ? 's' : 'o', req: t === 'sign' ? '1' : '', key: '', w: '6', label: TYPES[t]});
            if (host) host.after(f); else { r.collapse(false); r.insertNode(f); }
            paint(f);
            pick(f); touch(); say('已插入，請設定名稱與由誰填寫');
        });
    });
    var colUndo = null;      // 剛刪掉的那一欄（直接改結構，瀏覽器自己的復原救不回來）
    doc.addEventListener('input', function () { colUndo = null; });
    function cols(tb) {      // 每個儲存格在第幾欄（把合併儲存格算進去）
        var busy = {}, out = [];
        [].forEach.call(tb.rows, function (r, y) {
            var x = 0;
            [].forEach.call(r.cells, function (el) {
                while (busy[y + ',' + x]) x++;
                out.push({x: x, el: el});
                for (var j = 0; j < el.rowSpan; j++) for (var i = 0; i < el.colSpan; i++) busy[(y + j) + ',' + (x + i)] = 1;
                x += el.colSpan;
            });
        });
        return out;
    }
    document.querySelectorAll('[data-cmd]').forEach(function (b) {
        b.addEventListener('mousedown', function (e) { e.preventDefault(); });
        b.addEventListener('click', function () {
            var c = b.dataset.cmd, r = here(), n = r && (r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentNode);
            if (c === 'undo' && colUndo && doc.contains(colUndo[0])) { pick(null); colUndo[0].innerHTML = colUndo[1]; colUndo = null; last = null; touch(); return say('已還原刪除的欄'); }
            colUndo = null;
            if (c === 'undo' || c === 'bold') { document.execCommand(c); return touch(); }
            var tr = n && n.closest('tr');
            if (!tr || !doc.contains(tr)) return say('請先點選表格中的某一列', true);
            if (c === 'col-') {
                var cell = n.closest('td,th');
                if (!cell || !tr.contains(cell)) return say('請先點選要刪除的那一欄', true);
                var tb = tr.closest('table'), g = cols(tb), me = g.filter(function (q) { return q.el === cell; })[0];
                if (g.some(function (q) { return q.x <= me.x && me.x < q.x + q.el.colSpan && (q.el.colSpan > 1 || q.el.rowSpan > 1); })) return say('這一欄有合併儲存格，不能刪除', true);
                if (g.every(function (q) { return q.x === me.x; })) return say('表格只剩這一欄，不能刪除', true);
                colUndo = [tb, tb.innerHTML];
                pick(null);
                g.forEach(function (q) { if (q.x === me.x) q.el.remove(); });
                touch(); return say('已刪除此欄，按「復原」可還原');
            }
            if (tr.querySelector('[rowspan]')) return say('這一列有合併儲存格，不能增刪，請選下一列', true);
            var joined = tr.closest('table').querySelector('[rowspan]');
            if (c === 'row+') {
                var x = tr.cloneNode(true);
                x.querySelectorAll('span.f').forEach(function (f) { f.dataset.f = ''; f.classList.remove('on'); });
                tr.after(x); if (joined) joined.rowSpan++;
            } else { if (cur && tr.contains(cur)) pick(null); tr.remove(); if (joined) joined.rowSpan--; }
            touch();
        });
    });
    var nm = document.getElementById('agr-name'); if (nm) nm.addEventListener('input', touch);
    var cam = document.getElementById('agr-campus'); if (cam) cam.addEventListener('change', touch);
})();
