// 日文五十音、韓文 40 音共用：發音按鈕、小測驗（聽音選字／看字選讀音）
// 字的資料：{ txt: 畫面上的字, roma: 念法（羅馬拼音）, say: 送給語音唸的字, src: 事先做好的音檔（日文假名才有） }
(function () {
    const esc = t => String(t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

    function say(text, btn, rate, src) {
        document.querySelectorAll('.round-btn.speaking').forEach(b => b.classList.remove('speaking'));
        if (btn) btn.classList.add('speaking');
        UI.speak(text, { rate: rate || null, src: src || null, onend: () => btn && btn.classList.remove('speaking') });
        if (btn) setTimeout(() => btn.classList.remove('speaking'), 2500);
    }

    function shuffle(a) {
        a = a.slice();
        for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
        return a;
    }

    // 從 pool 挑 3 個和答案「顯示文字不同、念法也不同」的干擾選項（ぢ／じ 這種同音字不能同時出現）
    function distractors(pool, item) {
        // sound：念起來一樣的字共用一個代號（韓文 ㅐ／ㅔ、ㅙ／ㅚ／ㅞ），不會同時當選項
        const keys = x => [x.say, x.roma, x.sound].filter(Boolean);
        const out = [], seen = new Set([item.txt]), sound = new Set(keys(item));
        for (const x of shuffle(pool)) {
            if (out.length >= 3) break;
            if (seen.has(x.txt) || keys(x).some(k => sound.has(k))) continue;
            seen.add(x.txt); keys(x).forEach(k => sound.add(k)); out.push(x);
        }
        return out;
    }

    /**
     * 開始一輪小測驗。
     * box：放題目的容器；pool：字的清單；opts：{ n 題數, types ['listen','read'], lang 'ja'|'ko',
     *        storeKey 最佳成績存哪, onExit 回設定頁 }
     */
    function run(box, pool, opts) {
        // 出哪些字：opts.only（只練答錯的）或從範圍隨機挑 n 個；選項一律從整個範圍挑
        const asks = opts.only && opts.only.length ? shuffle(opts.only) : shuffle(pool).slice(0, Math.min(opts.n || 10, pool.length));
        const n = asks.length;
        const qs = asks.map(item => {
            const type = opts.types[Math.floor(Math.random() * opts.types.length)];
            const key = type === 'listen' ? 'txt' : 'roma';
            return { item, type, key, options: shuffle([item, ...distractors(pool, item)]) };
        });
        let i = 0, right = 0;
        const miss = [];

        function render() {
            const q = qs[i];
            const head = q.type === 'listen' ? '聽聽看，是哪一個字？' : '這個字怎麼念？';
            box.innerHTML = `
                <div class="q-card">
                    <div class="q-progress"><i style="width:${i / n * 100}%"></i></div>
                    <div class="q-head">第 ${i + 1} / ${n} 題　${head}</div>
                    <div class="q-prompt">${q.type === 'listen'
                        ? `<button class="round-btn main" id="q-play" aria-label="再聽一次">${UI.icon('volume')}<small>再聽</small></button>`
                        : `<span lang="${opts.lang}">${esc(q.item.txt)}</span>`}</div>
                    <div class="opts">${q.options.map((o, k) => `<button class="opt ${q.key === 'roma' ? 'roma' : ''}" data-k="${k}" ${q.key === 'txt' ? `lang="${opts.lang}"` : ''}>${esc(o[q.key])}</button>`).join('')}</div>
                    <div class="q-fb" id="q-fb"></div>
                    <div class="nav" style="margin-top:10px"><button class="btn ghost" id="q-quit">結束</button><button class="btn cta" id="q-next" hidden>${i === n - 1 ? '看成績' : '下一題'}</button></div>
                </div>`;
            const play = box.querySelector('#q-play');
            if (play) { play.onclick = () => say(q.item.say, play, null, q.item.src); setTimeout(() => say(q.item.say, play, null, q.item.src), 200); }
            box.querySelector('#q-quit').onclick = () => opts.onExit();
            box.querySelectorAll('.opt').forEach(b => b.onclick = () => answer(+b.dataset.k));
            box.querySelector('#q-next').onclick = () => { i++; i < n ? render() : finish(); };
        }

        function answer(k) {
            const q = qs[i], picked = q.options[k], ok = picked === q.item;
            box.querySelectorAll('.opt').forEach((b, j) => {
                b.disabled = true;
                if (q.options[j] === q.item) b.classList.add('right');
                else if (j === k) b.classList.add('wrong');
            });
            const fb = box.querySelector('#q-fb');
            fb.className = 'q-fb ' + (ok ? 'ok' : 'bad');
            fb.innerHTML = ok ? '答對了！' : `答案是 <span lang="${opts.lang}">${esc(q.item.txt)}</span>（${esc(q.item.roma)}）`;
            if (ok) { right++; UI.play('right'); } else { miss.push(q.item); UI.play('left'); }
            // 看字選讀音：答完唸一次，聽音選字已經聽過了
            if (q.type === 'read') say(q.item.say, null, null, q.item.src);
            box.querySelector('#q-next').hidden = false;
            box.querySelector('#q-next').focus();
        }

        function finish() {
            const score = Math.round(right / n * 100);
            let best = 0;
            try { best = +localStorage.getItem(opts.storeKey) || 0; if (score > best) localStorage.setItem(opts.storeKey, score); } catch (e) {}
            UI.play('done');
            box.innerHTML = `
                <div class="q-card result">
                    <div class="q-head">答對 ${right} / ${n} 題</div>
                    <div class="score">${score} 分</div>
                    ${score > best ? '<div class="best">新的最佳成績！</div>' : ''}
                    ${miss.length ? `<p class="note" style="margin-top:12px">答錯的字，點選聆聽發音：</p>
                        <div class="miss">${miss.map((m, k) => `<button data-k="${k}"><span lang="${opts.lang}">${esc(m.txt)}</span><small>${esc(m.roma)}</small></button>`).join('')}</div>`
                        : '<p class="note" style="margin-top:12px">全部答對，太厲害了！</p>'}
                    <div class="nav">
                        ${miss.length ? '<button class="btn" id="r-miss">只練答錯的</button>' : ''}
                        <button class="btn cta" id="r-again">再來一輪</button>
                        <button class="btn ghost" id="r-back">換範圍</button>
                    </div>
                </div>`;
            box.querySelectorAll('.miss button').forEach(b => b.onclick = () => say(miss[+b.dataset.k].say, null, null, miss[+b.dataset.k].src));
            const again = box.querySelector('#r-miss');
            // 只練答錯的：題目只出答錯的字，選項仍從整個範圍挑
            if (again) again.onclick = () => run(box, pool, Object.assign({}, opts, { only: miss.slice() }));
            box.querySelector('#r-again').onclick = () => run(box, pool, Object.assign({}, opts, { only: null }));
            box.querySelector('#r-back').onclick = () => opts.onExit();
        }

        render();
    }

    window.Alpha = { say, run, esc, shuffle };
})();
