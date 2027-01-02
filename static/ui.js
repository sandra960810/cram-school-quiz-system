/* 共用互動：點擊音效、按壓漣漪、換頁淡出、靜音切換。
 * 音效用 Web Audio 即時合成，不需要音檔。
 * 其他頁面可以呼叫 UI.play('tap' | 'right' | 'left' | 'star' | 'unstar' | 'done' | 'error')。
 */
(function () {
    let ctx = null;
    let soundOn = true;
    const LEAVE_MS = 80;   // 點連結到換頁的淡出時間，和 ui.css 的 body.ui-leaving 一致
    // 以前在「聲音」面板關掉的音效不再採用（面板已拿掉，學生沒地方再打開）

    function audio() {
        if (!ctx) {
            const AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return null;
            ctx = new AC();
        }
        if (ctx.state === 'suspended') ctx.resume();
        return ctx;
    }

    // 一個音：頻率、開始時間（秒，相對現在）、長度、音量、波形
    function tone(freq, start, dur, vol, type, slideTo) {
        const a = audio();
        if (!a) return;
        const t0 = a.currentTime + start;
        const osc = a.createOscillator();
        const gain = a.createGain();
        osc.type = type || 'sine';
        osc.frequency.setValueAtTime(freq, t0);
        if (slideTo) osc.frequency.exponentialRampToValueAtTime(slideTo, t0 + dur);
        gain.gain.setValueAtTime(0.0001, t0);
        gain.gain.exponentialRampToValueAtTime(vol, t0 + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
        osc.connect(gain).connect(a.destination);
        osc.start(t0);
        osc.stop(t0 + dur + 0.02);
    }

    const SOUNDS = {
        tap:    () => tone(660, 0, 0.07, 0.08, 'triangle'),
        nav:    () => { tone(520, 0, 0.06, 0.07, 'triangle'); tone(780, 0.05, 0.08, 0.07, 'triangle'); },
        right:  () => { tone(660, 0, 0.1, 0.12, 'sine'); tone(880, 0.08, 0.1, 0.12, 'sine'); tone(1320, 0.16, 0.16, 0.1, 'sine'); },
        left:   () => tone(392, 0, 0.22, 0.12, 'sine', 262),
        star:   () => { tone(988, 0, 0.08, 0.09, 'sine'); tone(1319, 0.06, 0.14, 0.09, 'sine'); },
        unstar: () => tone(700, 0, 0.12, 0.07, 'sine', 440),
        done:   () => [523, 659, 784, 1047].forEach((f, i) => tone(f, i * 0.09, 0.22, 0.11, 'triangle')),
        error:  () => { tone(220, 0, 0.12, 0.1, 'square'); tone(196, 0.12, 0.16, 0.1, 'square'); },
    };

    function play(name) {
        if (!soundOn || !SOUNDS[name]) return;
        try { SOUNDS[name](); } catch (e) { /* 音效失敗不影響操作 */ }
    }

    function ripple(el, x, y) {
        const rect = el.getBoundingClientRect();
        const r = document.createElement('span');
        const size = Math.max(rect.width, rect.height);
        r.className = 'ui-ripple';
        r.style.width = r.style.height = size + 'px';
        r.style.left = (x - rect.left - size / 2) + 'px';
        r.style.top = (y - rect.top - size / 2) + 'px';
        if (getComputedStyle(el).position === 'static') el.style.position = 'relative';
        // 水波裁在自己的一層裡，不裁按鈕本身：以前按過的日期會把圓圈外的「今天」標示切掉（2026-12-30 使用者反映）
        const box = document.createElement('span');
        box.className = 'ui-ripple-box';
        box.appendChild(r);
        el.appendChild(box);
        setTimeout(() => box.remove(), 600);
    }

    // 可以互動的元素：按鈕、連結、或標了 data-sound 的元素
    const CLICKABLE = 'a[href], button, [data-sound]';

    document.addEventListener('pointerdown', (e) => {
        const el = e.target.closest(CLICKABLE);
        if (!el || el.disabled || el.classList.contains('disabled')) return;
        if (el.dataset.ripple !== 'off') ripple(el, e.clientX, e.clientY);
    });

    document.addEventListener('click', (e) => {
        const el = e.target.closest(CLICKABLE);
        if (!el || el.disabled) return;
        if (el.classList.contains('disabled')) { play('error'); return; }
        const sound = el.dataset.sound;   // data-sound="none" 表示由頁面自己播
        if (sound !== 'none') play(sound || (el.matches('a[href]') ? 'nav' : 'tap'));

        // 站內連結：先播音效和淡出，再換頁
        if (el.matches('a[href]') && !e.defaultPrevented && e.button === 0
            && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && el.target !== '_blank') {
            const url = new URL(el.href, location.href);
            const raw = el.getAttribute('href');
            if (url.origin === location.origin && !raw.startsWith('#') && !raw.startsWith('javascript:')) {
                e.preventDefault();
                document.body.classList.add('ui-leaving');
                setTimeout(() => { location.href = url.href; }, LEAVE_MS);
            }
        }
    });

    // 從上一頁「返回」回來時，瀏覽器可能保留淡出狀態，要清掉
    window.addEventListener('pageshow', () => document.body.classList.remove('ui-leaving'));


    // ------------------------------------------------------------------
    // 發音：一律自動挑最像真人的語音（Natural / Neural 神經語音優先），不讓學生自己選語音
    // ------------------------------------------------------------------
    // 2026-11 起拿掉「口音、語音」選單：學生選到機械語音反而唸得更差，所以統一自動挑；
    // 英文固定美式發音（2026-12 使用者反映單字「太英國腔」）：Edge 挑 Jenny（咬字清楚，Ava 太口語、使用者覺得不清楚），
    // 伺服器音檔也是 en-US-JennyNeural（word_audio.py 的 EN）；單一個單字放慢到 0.9 倍。雅思口說考官（speak_test.html）呼叫時帶 accent: 'GB'，維持英國腔。
    // 韓檢頁面（<html data-exam="topik">）唸韓文、日檢（jlpt）唸日文，其他頁面唸英文；各語言的語速設定分開存
    const FOREIGN = {
        topik: { name: '韓文', re: /^ko[-_]/i, store: '-ko', bcp: 'ko-KR', accent: 'KR', test: '안녕하세요? 한국어 공부를 시작해 볼까요?' },
        jlpt: { name: '日文', re: /^ja[-_]/i, store: '-ja', bcp: 'ja-JP', accent: 'JP', test: 'こんにちは。日本語の勉強を始めましょう。' },
    }[document.documentElement.dataset.exam] || null;
    const LANG_RE = FOREIGN ? FOREIGN.re : /^en[-_]/i;
    const VOICE_KEY = 'quiz-voice-settings' + (FOREIGN ? FOREIGN.store : '');
    let voiceSettings = { accent: 'US', rate: 'normal', voiceName: '' };
    try { Object.assign(voiceSettings, JSON.parse(localStorage.getItem(VOICE_KEY) || '{}')); } catch (e) { /* ignore */ }
    // 以前存下來的語音與口音選擇一律不再採用，改成自動挑
    voiceSettings.voiceName = '';
    voiceSettings.accent = 'US';
    voiceSettings.rate = 'normal';     // 語速設定也跟著面板拿掉；需要慢速的地方由呼叫端指定 rate
    // 同樣是神經語音時，優先挑發音清楚的成人標準聲（Maisie、Ana 是兒童聲，不適合當單字示範）
    const PREFERRED = FOREIGN
        ? { KR: ['sunhi', 'injoon', 'hyunsu'], JP: ['nanami', 'keita', 'aoi'] }[FOREIGN.accent]
        : { US: ['jenny', 'guy', 'aria', 'michelle', 'christopher', 'eric', 'emma', 'andrew', 'brian', 'ava', 'samantha'],
            GB: ['sonia', 'ryan', 'libby', 'thomas'] };
    const CHILD_VOICES = /\b(maisie|ana)\b/;
    const RATES = { slow: 0.75, normal: 0.95 };

    // 分數越高越像真人；accent 是 'US'（美式，單字發音預設）或 'GB'（英國，雅思口說考官）
    function voiceScore(v, accent) {
        accent = accent === 'GB' ? 'GB' : 'US';
        if (!LANG_RE.test(v.lang)) return -1;
        const n = v.name.toLowerCase();
        let score = 10;
        if (n.includes('natural')) score += 100;
        if (n.includes('neural')) score += 90;
        if (n.includes('online')) score += 40;
        if (n.includes('google')) score += 50;
        if (n.includes('premium') || n.includes('enhanced')) score += 45;
        if (n.includes('siri')) score += 35;
        if (/(desktop|espeak|robot|compact)/.test(n)) score -= 30;
        if (CHILD_VOICES.test(n)) score -= 60;
        if (!FOREIGN && n.includes('multilingual')) score -= 15;
        // 用完整的字比對：「Ava」不能配到「AvaMultilingual」（多語版偶爾會用別的語言的腔調唸英文單字）
        const pref = (FOREIGN ? PREFERRED : PREFERRED[accent]).findIndex(p => new RegExp('\\b' + p + '\\b').test(n));
        if (pref >= 0) score += 20 - pref;          // 名單越前面越優先（只在同等級語音之間分高下）
        const lang = v.lang.replace('_', '-').toUpperCase();
        if (FOREIGN) score += 0;
        else if (lang === 'EN-' + accent) score += 60;     // 口音優先於語音名單：寧可挑同口音的其他神經語音
        else if (lang === 'EN-AU' || lang === 'EN-GB' || lang === 'EN-US') score += 5;
        if (!v.localService) score += 3;
        return score;
    }

    function englishVoices(accent) {
        if (!window.speechSynthesis) return [];
        return speechSynthesis.getVoices().filter(v => voiceScore(v, accent) >= 0);
    }

    function pickVoice(accent) {
        accent = accent || voiceSettings.accent;
        const voices = englishVoices(accent);
        return voices.sort((a, b) => voiceScore(b, accent) - voiceScore(a, accent))[0] || null;
    }

    // ---------- 發音 ----------
    // 有神經語音的瀏覽器（例如櫃台電腦的 Edge）直接用瀏覽器語音，最快；
    // 其他裝置（特別是 Android 手機：連續播放時會一直唸同一個字）改播伺服器產生的音檔
    // （/tts，見 word_audio.py），產生失敗才退回瀏覽器語音。
    const IS_ANDROID = /android/i.test(navigator.userAgent || '');
    let player = null;       // 共用的 <audio>，播下一個字前先停掉上一個
    let speakSeq = 0;        // 每次發音的編號，舊的回呼不會干擾新的發音
    let serverTtsOk = true;  // 伺服器產生失敗過一次，這個分頁就不再試

    function useServerAudio(opts) {
        if (!serverTtsOk || !window.Audio) return false;
        if (IS_ANDROID) return true;
        const v = pickVoice(opts.accent);
        if (voiceTier(v) !== 'neural') return true;
        // 英文：瀏覽器只有別的口音的神經語音（例如只有英國的 Sonia）時，改播伺服器的美式音檔，口音才會一致
        if (!FOREIGN && v.lang.replace('_', '-').toUpperCase() !== (opts.accent === 'GB' ? 'EN-GB' : 'EN-US')) return true;
        return false;
    }

    function stopSpeaking() {
        speakSeq += 1;
        if (player) { player.onended = player.onerror = null; player.pause(); }
        if (window.speechSynthesis) speechSynthesis.cancel();
    }

    function speak(text, opts) {
        opts = opts || {};
        const done = opts.onend || (() => {});
        if (!text) { done(); return; }
        // 英文單一個單字稍微放慢（0.9 倍），每個音比較聽得清楚；例句、指定速度（慢慢聽）的照原本
        if (!FOREIGN && opts.accent !== 'GB' && !opts.rate && !/\s/.test(String(text).trim())) opts = Object.assign({}, opts, { rate: 0.9 });
        stopSpeaking();
        const seq = speakSeq;
        if (opts.src && window.Audio) {             // 事先做好的音檔（日文五十音）；載不到才照一般方式唸
            speakServer(text, opts, seq).catch(() => {
                if (seq === speakSeq) speak(text, Object.assign({}, opts, { src: null }));
            });
        } else if (useServerAudio(opts)) {
            speakServer(text, opts, seq).catch(() => {
                if (seq !== speakSeq) return;       // 已經換下一個字了
                serverTtsOk = false;
                speakBrowser(text, opts, seq);
            });
        } else {
            speakBrowser(text, opts, seq);
        }
    }

    // EN＝英文單字美式（Jenny）；雅思口說考官帶 accent: 'GB'（Sonia）
    function ttsUrl(text, opts) {
        const accent = FOREIGN ? FOREIGN.accent : (opts.accent === 'GB' ? 'GB' : 'EN');
        return `/tts?accent=${accent}&text=${encodeURIComponent(text)}`;
    }

    function getPlayer() {
        if (!player) { player = new Audio(); player.preload = 'auto'; }
        return player;
    }

    // iPhone 只准「點擊當下」播過聲音的那個播放器之後自己出聲。要自動發音的頁面（聽寫題）
    // 在「開始」的 click 裡直接呼叫這個，先播一段極短的無聲檔解鎖，後面的題目才能自動播放。
    const SILENT_WAV = 'data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YRAAAAAAAAAAAAAAAAAAAAAAAAAA';
    function unlockSpeech() {
        if (!window.Audio) return;
        const el = getPlayer();
        el.src = SILENT_WAV;
        const p = el.play();
        if (p && p.catch) p.catch(() => { /* 馬上換播單字時會中斷，沒關係 */ });
    }

    // 先請伺服器把等一下要自動播放的音檔準備好（第一次產生要一兩秒），一個一個來，不佔滿主機
    async function preloadSpeech(texts) {
        for (const text of texts) {
            if (!useServerAudio({})) return;
            try {
                const res = await fetch(ttsUrl(text, {}));
                if (!res.ok) return;
                await res.blob();
            } catch (e) { return; }
        }
    }

    // opts.onblocked：瀏覽器不准自動出聲時呼叫，頁面可以等學生下一次點畫面再播
    function speakServer(text, opts, seq) {
        return new Promise((resolve, reject) => {
            getPlayer();
            player.onended = () => { if (seq === speakSeq && opts.onend) opts.onend(); };
            player.onerror = () => reject(new Error('音檔載入失敗'));
            player.src = opts.src || ttsUrl(text, opts);
            const rate = opts.rate || (voiceSettings.rate === 'slow' ? RATES.slow : 1);
            player.defaultPlaybackRate = player.playbackRate = rate;
            if ('preservesPitch' in player) player.preservesPitch = true;
            const p = player.play();
            if (p && p.then) p.then(resolve, (e) => {
                // 瀏覽器擋自動播放（使用者還沒點過頁面）不算伺服器壞掉，不改用瀏覽器語音
                if (e && e.name === 'NotAllowedError') { resolve(); if (opts.onblocked && seq === speakSeq) opts.onblocked(); if (opts.onend) setTimeout(opts.onend, 300); return; }
                reject(e);
            });
            else resolve();
        });
    }

    function speakBrowser(text, opts, seq) {
        if (!window.speechSynthesis) { if (opts.onend) opts.onend(); return; }
        const u = new SpeechSynthesisUtterance(text);
        const voice = pickVoice(opts.accent);
        // Android 的 Chrome 指定 voice 時常常出錯，只指定語言比較穩
        if (voice && !IS_ANDROID) { u.voice = voice; u.lang = voice.lang; } else { u.lang = voice ? voice.lang : (FOREIGN ? FOREIGN.bcp : (opts.accent === 'GB' ? 'en-GB' : 'en-US')); }
        voiceQualityWarning();
        // 神經語音本來就唸得自然，用正常速度；機械語音放慢一點比較聽得懂
        let rate = opts.rate || RATES[voiceSettings.rate] || 0.95;
        if (isNatural(voice) && voiceSettings.rate !== 'slow' && !opts.rate) rate = 1;   // 呼叫端指定速度（例如聽寫的慢速）時照指定
        u.rate = rate;
        u.pitch = 1;
        // 口說測驗要知道考官什麼時候唸完，才能開始錄音
        if (opts.onend) { u.onend = u.onerror = () => { if (seq === speakSeq) opts.onend(); }; }
        window.__lastUtterance = u;   // 留住參照，避免某些瀏覽器把還沒唸完的發音回收掉
        // 剛 cancel 就馬上 speak，Android／Chrome 有時會吃掉新的字或重唸舊的字，稍等一下再唸
        setTimeout(() => { if (seq === speakSeq) speechSynthesis.speak(u); }, IS_ANDROID ? 120 : 30);
    }

    // 語音分三級：
    //   neural 神經語音（Edge 的 Natural、iOS 的 Siri）— 最接近真人
    //   good   品質不錯（Chrome 的 Google 網路語音、Premium/Enhanced）— 堪用，但不如神經語音
    //   poor   機械式（Zira Desktop、eSpeak 這類舊語音）
    function voiceTier(v) {
        if (!v) return 'poor';
        const n = v.name.toLowerCase();
        if (/natural|neural|siri/.test(n)) return 'neural';
        if (/google|premium|enhanced/.test(n)) return 'good';
        return 'poor';
    }
    function isNatural(v) { return voiceTier(v) === 'neural'; }

    // 目前這個瀏覽器最好能做到什麼程度
    function voiceQuality() {
        const v = pickVoice();
        return v ? voiceTier(v) : 'none';
    }

    // 只在這個分頁提醒一次，不要一直跳
    // 線條圖示（static/icons.svg），和樣板的 {{ icon('名稱') }} 輸出一樣
    function icon(name) {
        return /^[a-z-]+$/.test(name) ? `<svg class=ui-ic aria-hidden=true><use href=/static/icons.svg#i-${name}></use></svg>` : '';
    }

    const WARN_KEY = 'quiz-voice-warned';
    function voiceQualityWarning() {
        const q = voiceQuality();
        if (q === 'neural' || q === 'good') return;
        try { if (sessionStorage.getItem(WARN_KEY)) return; sessionStorage.setItem(WARN_KEY, '1'); } catch (e) { /* ignore */ }
        const t = document.createElement('div');
        t.className = 'ui-toast';
        t.innerHTML = q === 'none'
            ? icon('alert') + ` 沒有${FOREIGN ? FOREIGN.name : '英文'}語音，請改用 <b>Edge</b> 開啟。`
            : icon('volume') + ' 語音較生硬，改用 <b>Edge</b> 發音更自然。';
        document.body.appendChild(t);
        setTimeout(() => t.remove(), 9000);
    }

    // 有些瀏覽器要先呼叫一次才會開始載入語音清單
    if (window.speechSynthesis) speechSynthesis.getVoices();

    // 右下角的「聲音」按鈕與設定面板 2026-12 使用者要求刪掉：按鈕音效固定開、語速固定正常

    // 長單字（administrative、authorization…）在手機上會被硬切成兩行。
    // fitText 讓文字維持一行、依可用寬度自動縮小字級；縮到 min 還放不下才在空白處換行（片語），
    // 再放不下（沒有空白的超長字）才允許字中斷行，總之絕不超出卡片。
    // 可用寬度＝外層寬度扣掉旁邊的按鈕；opts.avoid 是疊在上面的浮動元素（例如收藏星星），
    // 和這一行上下重疊時兩邊各讓出它佔的寬度，文字維持置中。
    // 量寬度時扣掉卡片進場動畫的縮放，而且反覆縮到真的放得下：
    // Android 手機把「字型大小」調大時，瀏覽器會再放大字級，只算一次會不夠小（2026-11 長單字跑出卡片）。
    // 視窗大小、外層寬度改變、字型載入完成時都會自動重算。
    const fitted = new Map();
    function fitText(el, opts) {
        if (!el || !el.parentElement) return;
        if (typeof opts === 'number') opts = { min: opts };
        opts = Object.assign({ min: 18, avoid: [] }, fitted.get(el), opts || {});
        fitted.set(el, opts);
        watchBox(el);
        Object.assign(el.style, { fontSize: '', whiteSpace: 'nowrap', wordBreak: 'normal', overflowWrap: 'normal', flexShrink: '0', minWidth: '', maxWidth: '' });
        const box = el.parentElement, cs = getComputedStyle(box);
        const gap = parseFloat(cs.columnGap) || 0;
        let avail = box.clientWidth - parseFloat(cs.paddingLeft || 0) - parseFloat(cs.paddingRight || 0);
        // 卡片進場動畫有縮放：量到的寬度除以外層的縮放比例，換回排版寬度
        const br = box.getBoundingClientRect();
        const k = (box.offsetWidth && br.width / box.offsetWidth) || 1;
        const widthOf = (n) => n.getBoundingClientRect().width / k;
        for (const c of box.children) {
            if (c !== el && getComputedStyle(c).position !== 'absolute') avail -= widthOf(c) + (gap || 8);
        }
        // 浮動按鈕（收藏星星）和這一行上下重疊時，兩邊各讓出它伸進來的寬度
        for (const a of opts.avoid) {
            if (!a || !a.isConnected || a.offsetParent === null) continue;
            const r = a.getBoundingClientRect();
            if (r.bottom <= br.top || r.top >= br.bottom) continue;
            const into = Math.max(0, Math.min(br.right, r.right) - Math.max(br.left, r.left));
            const fromEdge = Math.min(r.right - br.left, br.right - r.left);   // 靠哪一邊就從哪一邊算
            if (into > 0) avail -= (2 * Math.min(fromEdge, br.width / 2)) / k + 4;
        }
        if (avail <= 0) return;   // 還沒排版（隱藏中），之後再算
        let size = parseFloat(getComputedStyle(el).fontSize);
        const shrinkTo = (min) => {
            for (let i = 0; i < 8 && widthOf(el) > avail && size > min; i++) {
                size = Math.max(min, Math.floor(size * avail / widthOf(el) * 100) / 100 - 0.5);
                el.style.fontSize = size + 'px';
            }
        };
        shrinkTo(opts.min);
        // 片語到最小字級就在空白處換行；沒有空白的超長單字再縮小一點
        if (!/\s/.test(el.textContent.trim())) shrinkTo(Math.min(opts.min, 13));
        if (widthOf(el) > avail + 1) {
            // 最小字級還放不下（很長的片語）：先只在空白處換行，真的不行才讓字斷開
            Object.assign(el.style, { whiteSpace: 'normal', flexShrink: '1', minWidth: '0', maxWidth: avail + 'px' });
            if (el.scrollWidth > el.clientWidth + 1) el.style.overflowWrap = 'anywhere';
        }
    }
    function refitAll() { fitted.forEach((o, el) => el.isConnected ? fitText(el) : fitted.delete(el)); }
    // 外層寬度改變（版面晚一步排好、手機轉向、字型放大）時重算
    const ro = window.ResizeObserver ? new ResizeObserver(() => { clearTimeout(fitTimer); fitTimer = setTimeout(refitAll, 60); }) : null;
    const watched = new WeakSet();
    function watchBox(el) {
        const box = el.parentElement;
        if (ro && box && !watched.has(box)) { watched.add(box); ro.observe(box); }
    }
    let fitTimer = null;
    window.addEventListener('resize', () => { clearTimeout(fitTimer); fitTimer = setTimeout(refitAll, 100); });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(refitAll);

    window.UI = { icon, play, ripple, speak, unlockSpeech, preloadSpeech, voiceScore, voiceQuality, voiceTier, fitText };
})();
