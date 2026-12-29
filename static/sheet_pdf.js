/* 課表直接下載成 PDF（2026-12-24 使用者要求「課表要可以匯出成檔案供儲存」）：把列印頁上的 A4 內容畫成圖、組成 PDF 下載。
   全部在瀏覽器裡完成，和列印的版面一樣；PDF 的組法沿用 writing_export.js（要先載入）。
   瀏覽器不支援時請使用者改按「列印」，印表機選「另存為 PDF」。 */
window.SheetPdf = (function () {
    var MM = 96 / 25.4, SCALE = 3;

    // 頁面上所有樣式抄進圖裡（圖是獨立的文件，讀不到外部樣式檔）
    function cssText() {
        return [].map.call(document.styleSheets, function (s) {
            return [].map.call(s.cssRules, function (r) { return r.cssText; }).join('\n');
        }).join('\n');
    }

    // 內容超過一頁時整頁等比例縮小（版面先放寬，縮小後仍佔滿紙寬）
    function fit(el, w, h) {
        var old = el.style.cssText, z = 1;
        function over(k) { el.style.width = (w / k) + 'px'; return el.offsetHeight * k > h; }
        el.style.margin = '0';
        if (over(1)) {
            var lo = 0.15, hi = 1;
            for (var i = 0; i < 18; i++) { var m = (lo + hi) / 2; if (over(m)) hi = m; else lo = m; }
            z = lo;
        }
        el.style.cssText = old;
        return z;
    }

    function draw(el, css, o) {
        var pw = Math.round((o.landscape ? 297 : 210) * MM), ph = Math.round((o.landscape ? 210 : 297) * MM), m = o.margin * MM;
        var w = pw - m * 2, h = ph - m * 2, z = fit(el, w, h), body = getComputedStyle(document.body);
        var box = document.createElement('div'), style = document.createElement('style'), copy = el.cloneNode(true);
        box.className = document.body.className;
        box.lang = document.documentElement.lang;
        box.style.cssText = 'margin:0;background:#fff;width:' + (w / z) + 'px;transform-origin:0 0;transform:scale(' + z + ')';
        box.style.color = body.color; box.style.fontFamily = body.fontFamily; box.style.fontSize = body.fontSize; box.style.lineHeight = body.lineHeight;
        copy.style.margin = '0';
        style.textContent = css;
        box.appendChild(style); box.appendChild(copy);
        var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + pw * SCALE + '" height="' + ph * SCALE + '" viewBox="0 0 ' + pw + ' ' + ph + '">' +
            '<foreignObject x="' + m + '" y="' + m + '" width="' + w + '" height="' + h + '">' + new XMLSerializer().serializeToString(box) + '</foreignObject></svg>';
        return new Promise(function (ok, bad) {
            var img = new Image();
            img.onload = function () {
                var c = document.createElement('canvas'), x = c.getContext('2d');
                c.width = pw * SCALE; c.height = ph * SCALE;
                x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height);
                x.drawImage(img, 0, 0, c.width, c.height);
                ok(c);
            };
            img.onerror = function () { bad(new Error('draw')); };
            img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
        });
    }

    // 把一頁做成一整張 A4 直式的圖（SVG，文字是向量），列印用：圖裡的版面不受列印視窗的縮放影響。
    // 四周的留白也在圖裡（左右置中、上面 8mm），列印頁的紙張邊界才能設 0
    function picture(el) {
        var w = el.offsetWidth, h = el.offsetHeight, body = getComputedStyle(document.body), box = document.createElement('div'), style = document.createElement('style'), copy = el.cloneNode(true);
        box.className = document.body.className;
        box.lang = document.documentElement.lang;
        box.style.cssText = 'margin:0;background:#fff;width:' + w + 'px';
        box.style.color = body.color; box.style.fontFamily = body.fontFamily; box.style.fontSize = body.fontSize; box.style.lineHeight = body.lineHeight;
        copy.style.margin = '0';
        style.textContent = cssText();
        box.appendChild(style); box.appendChild(copy);
        var img = new Image(), pw = Math.round(210 * MM), ph = Math.round(297 * MM), y = Math.round(8 * MM);
        img.width = pw; img.height = ph;
        img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="' + pw + '" height="' + ph + '" viewBox="0 0 ' + pw + ' ' + ph + '"><foreignObject x="' + (pw - w) / 2 + '" y="' + y + '" width="' + w + '" height="' + h + '">' +
            new XMLSerializer().serializeToString(box) + '</foreignObject></svg>');
        return img.decode().then(function () { return img; });
    }

    function init(o) {
        var btn = document.getElementById(o.button);
        if (!btn) return;
        var msg = document.createElement('b');
        msg.setAttribute('role', 'status');
        btn.parentNode.appendChild(msg);
        function run() {
            btn.disabled = true; msg.textContent = 'PDF 產生中…';
            var pages = [];
            Promise.resolve().then(function () {
                var css = cssText();
                return [].reduce.call(document.querySelectorAll(o.pages), function (p, el) {
                    return p.then(function () { return draw(el, css, o); }).then(function (c) { pages.push(c); });
                }, Promise.resolve());
            }).then(function () {
                WritingExport.download(WritingExport.buildPdf(pages), o.name);
                msg.textContent = '已下載「' + o.name + '」，請至瀏覽器的「下載」資料夾查看。';
            }).catch(function () {
                msg.textContent = '此瀏覽器無法直接下載 PDF，請點選「列印」，印表機選擇「另存為 PDF」。';
            }).then(function () { btn.disabled = false; });
        }
        btn.addEventListener('click', run);
        if (o.auto) window.addEventListener('load', function () { setTimeout(run, 200); });
    }

    return { init: init, picture: picture };
})();
