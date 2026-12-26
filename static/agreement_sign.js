/* 學生線上簽署協議書（templates/agreement_sign.html）：填寫、手寫簽名、逐處提示、送出。 */
(function () {
    var $ = function (i) { return document.getElementById(i); }, js = $('js'), doc = $('agr');
    var KEY = 'agr-' + js.dataset.key, rev = +js.dataset.rev;
    var fis = [].slice.call(doc.querySelectorAll('.fi.s')), fss = [].slice.call(doc.querySelectorAll('.fs'));
    var all = [].slice.call(doc.querySelectorAll('.fi.s, .fs')), signs = {}, sent = false;
    // 身分證字號、地址不留在瀏覽器（可能是別人的手機或公用電腦）
    function secret(i) { return i.dataset.key === 'id_no' || i.dataset.key === 'address' || /身分證|地址/.test(i.dataset.label); }

    function val(i) { return i.type === 'checkbox' ? (i.checked ? '1' : '') : i.value.trim(); }
    function done(i) { return i.dataset.t === 'sign' ? !!signs[i.dataset.f] : !!val(i); }
    function need(i) { return i.dataset.req === '1' || (i.dataset.req === 'minor' && $('minor').checked); }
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
        try { localStorage.setItem(KEY, JSON.stringify({v: v, email: $('email').value, minor: $('minor').checked})); } catch (e) {}
    }
    try {
        var d = JSON.parse(localStorage.getItem(KEY) || '{}');
        fis.forEach(function (i) { var x = (d.v || {})[i.dataset.f]; if (x && !val(i)) { if (i.type === 'checkbox') i.checked = true; else i.value = x; } });
        if (d.email && !$('email').value) $('email').value = d.email;
        if (d.minor) $('minor').checked = true;
    } catch (e) {}

    // 手機已經填好（櫃台代填）時，立約書人的聯絡電話直接帶入
    fis.forEach(function (i) {
        if (i.dataset.key !== 'phone' || !i.value) return;
        fis.forEach(function (o) { if (o.dataset.key === 'phone' && !o.value) { o.value = i.value; o._auto = true; } });
    });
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
        var im = new Image(); im.src = png; im.alt = cur.dataset.label + '（已簽名，點選可重簽）';
        cur.replaceChildren(im); cur.classList.add('done'); shut(); paint();
    }
    fss.forEach(function (b) { b.addEventListener('click', function () {
        cur = b; $('dt').textContent = b.dataset.label; $('again').hidden = !prev[group(b)];
        if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
        wipe();
    }); });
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
                if (d.ok) { sent = true; try { localStorage.removeItem(KEY); } catch (e) {} location.replace(location.pathname); return; }
                $('st').textContent = d.msg || '送出失敗，請再試一次'; $('st').classList.add('err');
            });
    };
    paint();
})();
