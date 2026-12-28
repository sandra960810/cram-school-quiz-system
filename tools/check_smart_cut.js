// 檢查智慧剪輯的判斷（static/smart_cut.js 的 detect）：node tools/check_smart_cut.js
const {detect, points, regions, fill, quietAt, WIN} = require('../static/smart_cut.js');
let bad = 0, seed = 7;
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const ok = (c, t) => { console.log((c ? '  ✓ ' : '  ✗ ') + t); if (!c) bad++; };
// 用「狀態、秒數」排出一支錄影的音量：talk 說話（含字間停頓）、quiet 教室環境音、mute 完全沒訊號、cough 咳嗽一聲
function make(parts, noise = -50, voice = -22) {
    const db = [];
    for (const [kind, sec] of parts) for (let i = 0; i < sec * 10; i++) {
        const n = noise + rnd() * 4 - 2;
        if (kind === 'talk') db.push(rnd() < 0.65 ? voice + rnd() * 10 - 5 : n);
        else if (kind === 'mute') db.push(-90);
        else db.push(n);
    }
    return db;
}
const run = (parts, gap = 180, ...a) => { const db = make(parts, ...a); return detect(db, 0.1, db.length / 10, gap); };
const near = (cuts, want) => cuts.length === want.length && cuts.every((c, i) => Math.abs(c[0] - want[i][0]) <= 4 && Math.abs(c[1] - want[i][1]) <= 4);

let r = run([['quiet', 130], ['talk', 3000], ['quiet', 600], ['talk', 2700], ['quiet', 200]]);
ok(near(r.cuts, [[0, 128], [3132, 3728], [6432, 6630]]) && r.gaps.length === 1, '開頭、中間休息 10 分鐘、結尾都找到');
r = run([['mute', 60], ['talk', 1200], ['mute', 400], ['talk', 1200], ['mute', 60]]);
ok(near(r.cuts, [[0, 58], [1262, 1658], [2862, 2920]]), '錄影軟體靜音（完全沒訊號）也找得到');
r = run([['quiet', 60], ['talk', 1200], ['quiet', 600], ['talk', 1200]], 180, -36, -20);
ok(near(r.cuts, [[0, 58], [1262, 1858]]), '冷氣聲較大、老師聲音較小也分得出來');
r = run([['talk', 900], ['quiet', 90], ['talk', 900]]);
ok(r.cuts.length === 0 && near(r.short, [[902, 988]]), '學生寫練習安靜 90 秒：不到設定的長度，不剪，但列出來供確認');
r = run([['talk', 900], ['quiet', 20], ['talk', 900]]);
ok(!r.cuts.length && !r.short.length, '安靜 20 秒：不列');
r = run([['talk', 900], ['quiet', 90], ['talk', 900]], 60);
ok(near(r.cuts, [[902, 988]]), '改成超過 1 分鐘就剪：找得到');
r = run([['talk', 900], ['quiet', 200], ['talk', 2], ['quiet', 200], ['talk', 900]]);
ok(near(r.cuts, [[902, 1300]]), '休息中咳嗽、關門：仍算同一段休息');
r = run([['talk', 8], ['quiet', 120], ['talk', 900], ['quiet', 100], ['talk', 10], ['quiet', 60]]);
ok(near(r.cuts, [[0, 126], [1030, 1198]]), '開錄試音、下課後零星說話：一起剪掉');
r = run([['talk', 1800]]);
ok(r.cuts.length === 0, '從頭到尾都在上課：不剪');
ok(run([['quiet', 1800]]) === null, '整支都沒有人聲：不判斷');
ok(run([['mute', 1800]]) === null, '整支沒有聲音：不判斷');
// YouTube：只聽取樣點與交界（static/smart_cut.js 的 points、regions、fill），結果要和整支聽完差不多，而且聽得少很多
function sampled(parts, gap = 180, ...a) {
    const full = make(parts, ...a), dur = full.length / 10, db = new Float32Array(full.length).fill(NaN);
    let heard = 0;
    const hear = (x, y) => { for (let k = Math.round(x * 10); k < Math.min(full.length, y * 10); k++) db[k] = full[k]; heard += y - x; };
    let pts = points(dur, gap); pts.forEach(t => hear(t, t + WIN));
    let q = quietAt(db, pts);
    const more = q ? regions(pts, q, dur, gap, true) : []; more.forEach(t => hear(t, t + WIN));
    pts = pts.concat(more).sort((m, n) => m - n); q = quietAt(db, pts);
    if (q) regions(pts, q, dur, gap).forEach(x => hear(...x));
    const d = detect(fill(db), 0.1, dur, gap);
    return {cuts: d ? d.cuts : null, part: heard / dur};
}
let y = sampled([['quiet', 130], ['talk', 3000], ['quiet', 600], ['talk', 2700], ['quiet', 200]]);
ok(near(y.cuts, [[0, 128], [3132, 3728], [6432, 6630]]) && y.part < 0.25, `YouTube 跳著聽：開頭、休息、結尾都準（只聽 ${Math.round(y.part * 100)}%）`);
y = sampled([['mute', 47], ['talk', 1213], ['mute', 187], ['talk', 1200], ['mute', 13]]);
ok(near(y.cuts, [[0, 45], [1262, 1445], [2649, 2660]]), 'YouTube：剛好超過 3 分鐘的休息、很短的開頭結尾也準');
y = sampled([['talk', 900], ['quiet', 200], ['cough', 0], ['talk', 2], ['quiet', 200], ['talk', 900]]);
ok(near(y.cuts, [[902, 1300]]), 'YouTube：休息中咳嗽、關門仍算同一段');
y = sampled([['talk', 903], ['quiet', 75], ['talk', 900]], 60);
ok(near(y.cuts, [[905, 976]]), 'YouTube：改成找超過 1 分鐘的空白也找得到');
// 找 30 秒的空白（2026-12-28 使用者要求最短可以偵測 30 秒）
r = run([['talk', 900], ['quiet', 35], ['talk', 900], ['quiet', 24], ['talk', 900]], 30);
ok(near(r.cuts, [[902, 933]]) && !r.short.length, '超過 30 秒就剪：35 秒的剪掉，24 秒的不動');
r = run([['talk', 900], ['quiet', 35], ['talk', 12], ['quiet', 35], ['talk', 900]], 30);
ok(near(r.cuts, [[902, 933], [949, 980]]), '超過 30 秒就剪：兩次練習之間老師講的一句話要留著');
let far = 0;
for (let i = 0; i < 40; i++) {
    const a = 600 + i * 1.3, g = 32 + i % 20;
    if (!near(sampled([['talk', a], ['quiet', g], ['talk', 900]], 30).cuts, [[a + 2, a + g - 2]])) far++;
}
ok(far === 0, `YouTube：32～51 秒的空白落在 40 種位置都找得到（${far} 種不準）`);
let miss = 0;
for (let i = 0; i < 60; i++) {      // 休息落在不同位置都要找得到
    const a = 600 + i * 7, g = 185 + (i * 13) % 300;
    if (!near(sampled([['talk', a], ['quiet', g], ['talk', 900]]).cuts, [[a + 2, a + g - 2]])) miss++;
}
ok(miss === 0, `YouTube：60 種休息位置都準（${miss} 種不準）`);
miss = 0;
for (let i = 0; i < 80; i++) {      // 上課中常有 20～40 秒的安靜練習，不能剪
    const parts = []; for (let j = 0; j < 40; j++) parts.push(['talk', 25 + (i * 7 + j * 11) % 50], ['quiet', 15 + (i * 5 + j * 3) % 25]);
    parts.push(['talk', 60]);
    if (sampled(parts).cuts.length) miss++;
}
ok(miss === 0, `YouTube：上課中反覆安靜練習不會誤剪（${miss} 種誤剪）`);
console.log(bad ? `\n${bad} 項沒過` : '\n全部通過');
process.exit(bad ? 1 : 0);
