// 檢查智慧剪輯的判斷（static/smart_cut.js 的 detect）：node tools/check_smart_cut.js
const {detect} = require('../static/smart_cut.js');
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
console.log(bad ? `\n${bad} 項沒過` : '\n全部通過');
process.exit(bad ? 1 : 0);
