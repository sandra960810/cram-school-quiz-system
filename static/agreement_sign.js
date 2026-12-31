/* 學生線上簽署協議書（templates/agreement_sign.html）：填寫、手寫簽名、逐處提示、送出。 */
(function () {
    var $ = function (i) { return document.getElementById(i); }, js = $('js'), doc = $('agr');
    // rev：學生確認過的版本（送出時帶這個）；have：畫面上的版本。兩個不同＝有更新還沒確認
    var KEY = 'agr-' + js.dataset.key, rev = +js.dataset.base, have = +js.dataset.rev;
    var fis, all, signs = {}, sent = false;
    function scan() {
        fis = [].slice.call(doc.querySelectorAll('.fi.s')); all = [].slice.call(doc.querySelectorAll('.fi.s, .fs'));
        fis.forEach(function (i) { i._srv = val(i); });      // 櫃台填好的內容；和這個不同的＝學生自己填的
    }
    // 身分證字號、地址不留在瀏覽器（可能是別人的手機或公用電腦）
    function secret(i) { return i.dataset.key === 'id_no' || i.dataset.key === 'address' || /身分證|地址/.test(i.dataset.label); }

    function val(i) { return i.type === 'checkbox' ? (i.checked ? '1' : '') : i.value.trim(); }
    function done(i) { return i.dataset.t === 'sign' ? !!signs[i.dataset.f] : !!val(i); }
    // 法定代理人（req=minor）一律選填
    function need(i) { return i.dataset.req === '1'; }
    function left() {
        var a = all.filter(function (i) { return need(i) && !done(i); });
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test($('email').value.trim())) a.unshift($('email'));
        if (!$('agree').checked) a.push($('agree'));
        return a;
    }
    function paint() {
        all.forEach(function (i) { if (i.dataset.t !== 'sign') i.classList.toggle('ok', done(i)); i.classList.toggle('off', i.dataset.req === 'minor' && !$('minor').checked); });
        var n = left().length;
        $('st').textContent = n ? '尚有 ' + n + ' 處未完成' : '已全部完成'; $('st').classList.remove('err');
        $('next').hidden = !n; $('send').hidden = !!n;
    }
    function keep() {
        var v = {}; fis.forEach(function (i) { if (!secret(i) && val(i)) v[i.dataset.f] = val(i); });
        try { localStorage.setItem(KEY, JSON.stringify({rev: rev, v: v, email: $('email').value, minor: $('minor').checked})); } catch (e) {}
    }
    // 簽名只留在這個分頁（重新整理還在，關掉分頁就清掉）
    function keepSigns() { try { sessionStorage.setItem(KEY + '-s', JSON.stringify(signs)); } catch (e) {} }
    function show(b, png) {
        var im = new Image(); im.src = png; im.alt = b.dataset.label + '（已簽名，點選可重簽）';
        b.replaceChildren(im); b.classList.add('done');
    }
    // 畫面上的簽名處放回已經簽好的名；協議書已經沒有的簽名處，那個簽名就不要了
    function putSigns() {
        var on = {};
        all.forEach(function (b) { var f = b.dataset.f; if (b.dataset.t === 'sign' && signs[f]) { on[f] = signs[f]; show(b, signs[f]); } });
        signs = on;
    }
    scan();
    try { signs = JSON.parse(sessionStorage.getItem(KEY + '-s') || '{}'); } catch (e) {}
    putSigns();
    try {
        var d = JSON.parse(localStorage.getItem(KEY) || '{}');
        fis.forEach(function (i) { var x = (d.v || {})[i.dataset.f]; if (x && !val(i)) { if (i.type === 'checkbox') i.checked = true; else i.value = x; } });
        if (d.email && !$('email').value) $('email').value = d.email;
        if (d.minor) $('minor').checked = true;
        if (d.rev && d.rev < rev) rev = d.rev;      // 上次填到一半看的是較早的版本
    } catch (e) {}

    // 手機已經填好（櫃台代填）時，立約書人的聯絡電話直接帶入
    function phones() {
        fis.forEach(function (i) {
            if (i.dataset.key !== 'phone' || !i.value) return;
            fis.forEach(function (o) { if (o.dataset.key === 'phone' && !o.value) { o.value = i.value; o._auto = true; } });
        });
    }
    phones();
    document.addEventListener('input', function (e) {
        var t = e.target, k = t.dataset && t.dataset.key;
        if (k) fis.forEach(function (o) { if (o !== t && o.dataset.key === k && (!o.value || o._auto)) { o.value = t.value; o._auto = true; } });
        t._auto = false; paint(); keep();
    });
    window.addEventListener('beforeunload', function (e) { if (!sent && Object.keys(signs).length) { e.preventDefault(); e.returnValue = ''; } });

    $('next').onclick = function () {
        var i = left()[0]; if (!i) return paint();
        i.scrollIntoView({block: 'center', behavior: 'smooth'});
        i.classList.add('hot'); setTimeout(function () { i.classList.remove('hot'); }, 1800);
        if (i.dataset.t !== 'sign') i.focus({preventScroll: true});
    };

    // ---- 簽名 ----
    var pad = $('pad'), ctx = pad.getContext('2d'), dlg = $('dlg'), cur = null, last = null, ink = 0, box, prev = {};
    all.forEach(function (b) { if (signs[b.dataset.f]) prev[group(b)] = signs[b.dataset.f]; });
    function wipe() {
        var r = pad.getBoundingClientRect(), k = Math.min(window.devicePixelRatio || 1, 2);
        pad.width = r.width * k; pad.height = r.height * k; ctx.setTransform(k, 0, 0, k, 0, 0);
        ctx.lineWidth = 3; ctx.lineCap = ctx.lineJoin = 'round'; ctx.strokeStyle = '#111';
        ink = 0; box = [1e9, 1e9, 0, 0]; $('dt').classList.remove('err');
    }
    function pos(e) { var r = pad.getBoundingClientRect(); return [e.clientX - r.left - 2, e.clientY - r.top - 2]; }
    function grow(p) { box = [Math.min(box[0], p[0]), Math.min(box[1], p[1]), Math.max(box[2], p[0]), Math.max(box[3], p[1])]; }
    pad.addEventListener('pointerdown', function (e) { e.preventDefault(); last = pos(e); grow(last); try { pad.setPointerCapture(e.pointerId); } catch (x) {} });
    pad.addEventListener('pointermove', function (e) {
        if (!last) return;
        var p = pos(e); ctx.beginPath(); ctx.moveTo(last[0], last[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
        ink += Math.abs(p[0] - last[0]) + Math.abs(p[1] - last[1]); last = p; grow(p);
    });
    ['pointerup', 'pointercancel'].forEach(function (t) { pad.addEventListener(t, function () { last = null; }); });
    ['touchstart', 'touchmove'].forEach(function (t) { pad.addEventListener(t, function (e) { if (e.cancelable) e.preventDefault(); }, {passive: false}); });
    window.addEventListener('resize', function () { if (dlg.open) wipe(); });      // 手機轉向時重新開始，避免變形

    function group(b) { return b.dataset.req === 'minor' ? 'minor' : 'me'; }      // 法定代理人與學員的簽名分開，不互相帶入
    function shut() { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
    function put(png) {
        signs[cur.dataset.f] = prev[group(cur)] = png;
        show(cur, png); keepSigns(); shut(); paint();
    }
    doc.addEventListener('click', function (e) {
        var b = e.target.closest('.fs'); if (!b) return;
        cur = b; $('dt').textContent = b.dataset.label; $('again').hidden = !prev[group(b)];
        if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
        wipe();
    });
    $('no').onclick = shut; $('clr').onclick = wipe;
    $('again').onclick = function () { put(prev[group(cur)]); };
    $('yes').onclick = function () {
        if (ink < 40) { $('dt').textContent = '請先於框內簽名'; $('dt').classList.add('err'); return; }
        // 只留有筆跡的範圍，寬度最多 480，圖才不會太大
        var k = pad.width / pad.getBoundingClientRect().width, m = 8, x = Math.max(0, box[0] - m), y = Math.max(0, box[1] - m);
        var w = box[2] - x + m, h = box[3] - y + m, s = Math.min(1, 480 / w), c = document.createElement('canvas');
        c.width = Math.max(1, w * s); c.height = Math.max(1, h * s);
        c.getContext('2d').drawImage(pad, x * k, y * k, w * k, h * k, 0, 0, c.width, c.height);
        put(c.toDataURL('image/png'));
    };

    $('send').onclick = function () {
        if (left().length) return paint();
        var v = {}, b = this; fis.forEach(function (i) { v[i.dataset.f] = val(i); });
        b.disabled = true; $('st').textContent = '送出中…'; $('st').classList.remove('err');
        fetch(location.pathname, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({rev: rev, values: v, signs: signs, email: $('email').value.trim(), minor: $('minor').checked, agree: $('agree').checked})})
            .then(function (r) { return r.json(); }).catch(function () { return {ok: false, msg: '網路中斷，尚未送出，請再按一次'}; })
            .then(function (d) {
                b.disabled = false;
                if (d.ok) { sent = true; try { localStorage.removeItem(KEY); sessionStorage.removeItem(KEY + '-s'); } catch (e) {} location.replace(location.pathname); return; }
                if (d.stale) { paint(); return live('first'); }      // 送出前櫃台剛改過：換成最新內容、列出改動
                $('st').textContent = d.msg || '送出失敗，請再試一次'; $('st').classList.add('err');
            });
    };

    // ---- 櫃台修改了內容：換成最新版，簽名與填寫的內容保留（2026-12-31 使用者要求） ----
    var upd = $('upd'), busy = false, typed = 0;
    ['input', 'focusin', 'compositionupdate'].forEach(function (t) { doc.addEventListener(t, function () { typed = Date.now(); }); });
    function hold() {      // 正在簽名、正在打字：等他停下來再換，不打斷
        var i = document.activeElement;
        return dlg.open || (i && doc.contains(i) && i.matches('input:not([type=checkbox]), textarea, select') && Date.now() - typed < (i.type === 'date' ? 15000 : 4000));
    }
    function swap(h) {
        var own = {}, i = document.activeElement, at = i && doc.contains(i) && i.dataset.f, pin = null, top = 0;
        fis.forEach(function (x) { if (val(x) !== x._srv) own[x.dataset.f] = [val(x), x._auto]; });
        all.some(function (x) { var y = x.getBoundingClientRect().top; if (y < 0) return false; pin = x.dataset.f; top = y; return true; });
        doc.innerHTML = h; scan();
        fis.forEach(function (x) {
            var o = own[x.dataset.f]; if (!o) return;
            if (x.type === 'checkbox') x.checked = !!o[0]; else x.value = o[0];
            x._auto = o[1];
        });
        phones(); putSigns(); keepSigns();
        var find = function (f) { return all.filter(function (x) { return x.dataset.f === f; })[0]; }, p = pin && find(pin);
        if (p) scrollBy(0, p.getBoundingClientRect().top - top);      // 停在原本看的地方
        if (at && find(at)) find(at).focus({preventScroll: true});
        return own;
    }
    function tell(list, own) {
        $('ul').replaceChildren.apply($('ul'), list.map(function (c) {
            var li = document.createElement('li'), el = function (t, x) { var e = document.createElement(t); e.textContent = x; li.append(e); };
            el('b', c.label);
            if (c.was) { el('del', c.was); li.append(' 改為 '); }
            el('ins', c.now);
            if (c.own && c.f.some(function (f) { return own[f]; })) li.append('（保留您填寫的內容）');
            return li;
        }));
        $('ue').hidden = true; $('ul').scrollTop = 0;
        if (!upd.open) { if (upd.showModal) upd.showModal(); else upd.setAttribute('open', ''); }
    }
    var may = false;
    function away() { may = true; if (upd.close) upd.close(); else upd.removeAttribute('open'); }
    function seen() {
        return fetch(location.pathname + '/seen', {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({from: rev, rev: have})})
            .then(function (r) { return r.json(); });
    }
    function live(now) {
        if (busy || sent) return;
        if (document.hidden || (hold() && !now)) return;
        busy = true;
        fetch(location.pathname + '/live?rev=' + rev + '&have=' + (now === 'first' ? 0 : have) + (now ? '&now=1' : ''), {credentials: 'same-origin', cache: 'no-store'})
            .then(function (r) { return r.ok ? r.json() : {same: 1}; }).then(function (d) {
                busy = false;
                if (d.state) { sent = true; location.replace(location.pathname); return; }      // 已簽署完成或作廢
                if (d.same || (hold() && !now)) return;
                var own = swap(d.doc); have = d.rev; paint();
                if (d.changes.length) { tell(d.changes, own); return; }
                if (upd.open) away();      // 改了又改回來：和學生看過的一樣，不用確認
                return seen().then(function (s) { if (s.ok) { rev = have; keep(); } });
            }).catch(function () { busy = false; });      // 斷線：下一次再問；送出時伺服器會再擋一次
    }
    upd.addEventListener('cancel', function (e) { e.preventDefault(); });
    upd.addEventListener('close', function () { if (!may) upd.showModal(); may = false; });      // 瀏覽器連按兩次 Esc 仍會關掉：再打開，一定要確認過
    $('uy').onclick = function () {
        var b = this; b.disabled = true;
        seen().then(function (s) {
            b.disabled = false;
            if (s.ok) { rev = have; keep(); away(); paint(); return; }
            live(true);      // 剛剛又改了：清單換成最新的，再看一次
        }).catch(function () { b.disabled = false; $('ue').textContent = '網路中斷，請再按一次'; $('ue').hidden = false; });
    };
    setInterval(live, 5000);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) live(); });
    window.addEventListener('pageshow', function (e) { if (e.persisted) live(); });
    paint(); keep();
    if (rev !== have) live('first');
})();
