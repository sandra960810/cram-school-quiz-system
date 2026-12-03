// 檢查韓文鍵盤的組字（改完 static/hangul_keyboard.js 必跑）：node tools/check_hangul_keyboard.js
// 英文字母照兩排式鍵位（大寫＝Shift），'<' 是刪除鍵
const path = require('path');
const K = require(path.join(__dirname, '..', 'static', 'hangul_keyboard.js'));
const CASES = [
    ['ekfr', '닭'], ['dlfrdjTek', '읽었다'], ['rhoscksgdkdy', '괜찮아요'], ['dkswdk', '앉아'],
    ['gksrmf', '한글'], ['dkssudgktpdy', '안녕하세요'], ['rkatkgkqslek', '감사합니다'], ['Rhc', '꽃'], ['Qkd', '빵'],
    ['Wkwkdaus', '짜장면'], ['EjrqhRdl', '떡볶이'], ['dlTdjdy', '있어요'], ['djqtdjdy', '없어요'], ['djqtek', '없다'],
    ['dOrl', '얘기'], ['dPdir', '예약'], ['dmltk', '의사'], ['dnjf', '월'], ['dhksthl', '완쇠'], ['rnlcksg', '귀찮'],
    ['aksgdl', '많이'], ['thfdl', '솔이'], ['tkfa', '삶'], ['wjfadms', '젊은'], ['djEjgrp', '어떻게'], ['gkrry', '학교'],
    ['dlqslek.', '입니다.'], ['2024sus 3dnjf', '2024년 3월'], ['gkr ry', '학 교'], ['rk\nsk', '가\n나'],
    ['ㄱㅏ', '가'], ['rr', 'ㄱㄱ'], ['kk', 'ㅏㅏ'], ['hk', 'ㅘ'], ['RkRdk', '깎아'], ['sjfqdms', '넓은'],
    // 刪除鍵：正在打的字一個字母一個字母退
    ['ekfr<', '달'], ['ekfr<<', '다'], ['ekfr<<<', 'ㄷ'], ['ekfr<<<<', ''], ['rhk<', '고'], ['rhks<<', '고'],
    ['dkssud<', '안녀'], ['dkssud<<', '안ㄴ'], ['dkssud<<<', '안'],
    // 打完的字（中間隔了空白再刪回來）一次刪一整個字，也不會和下一個字母黏在一起
    ['gks <<', ''], ['gks <r', '한ㄱ'], ['rk <k', '가ㅏ'], ['12<', '1'],
];
let bad = 0;
for (const [seq, want] of CASES) {
    const got = K.simulate(seq);
    if (got !== want) { bad++; console.log('✗', JSON.stringify(seq), '→', JSON.stringify(got), '應該是', JSON.stringify(want)); }
}
// 每個韓文字拆開再組回來要一樣（11,172 個字全部檢查）
for (let c = 0xAC00; c <= 0xD7A3; c++) {
    const ch = String.fromCharCode(c);
    if (K.compose(K.decompose(ch)) !== ch) { bad++; console.log('✗ 拆開再組不一樣：', ch); break; }
}
console.log(bad ? `有 ${bad} 個錯誤` : `全部通過（${CASES.length} 組打字＋11,172 個字拆組）`);
process.exit(bad ? 1 : 0);
