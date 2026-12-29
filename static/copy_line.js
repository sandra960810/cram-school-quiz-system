/* 複製 LINE 記事本那一行：按鈕寫 data-line="要複製的文字"（新增學號、線上協議書共用） */
(function () {
    document.querySelectorAll('[data-line]').forEach(function (b) { b.addEventListener('click', function () {
        var t = b.dataset.line, old = b.innerHTML;
        function done() { b.textContent = '已複製'; setTimeout(function () { b.innerHTML = old; }, 1500); }
        function plain() {      // 瀏覽器不准用剪貼簿 API 時的舊方法
            var a = document.createElement('textarea'); a.value = t; a.style.position = 'fixed'; a.style.opacity = 0;
            (b.closest('dialog') || document.body).appendChild(a); a.select(); var ok = document.execCommand('copy'); a.remove();
            if (ok) done(); else window.prompt('請手動複製', t);
        }
        if (navigator.clipboard) navigator.clipboard.writeText(t).then(done, plain); else plain();
    }); });
})();
