"""檢查多益模擬考題庫（toeic_mock/P1-1.txt…P7-5.txt）：改完題目必跑，必過才能上線。

檢查：
- 格式讀得進來、@test 寫的 Part／回數和檔名一致
- 題數、題組比照正式多益：Part 1 6 題、Part 2 25 題、Part 3 13 組×3、Part 4 10 組×3、Part 5 30 題、
  Part 6 4 篇×4、Part 7 54 題（單篇 29、雙篇 2 組×5、三篇 3 組×5）
- 每題選項數（Part 2 三個、其他四個）、剛好一個正解、有中文解析；解析裡寫的「正解 (B)」要和正解一致
- 聽力：Part 1 有照片檔與語音、Part 2 有問句且問與答是不同的人、Part 3 至少兩人對話、Part 4 只有一個人說話、
  有圖表的題組（# 的第二欄）一定要有 ~ 圖表；說話者代號都要有對應的語音
- Part 6 文章裡要有每一題的空格 {131}…
- 正解位置不能太集中（每回 16 題以上時，每個字母 12%～40%）
- **各回之間不能重複**：台詞、文章句子、題幹、整組選項、Part 2 問句、Part 1 敘述，出現在兩個不同的檔就擋下
"""
import collections
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import toeic_mock  # noqa: E402

IMG_DIR = ROOT / 'static' / 'images' / 'toeic_mock'
problems = []
seen = {}


def norm(text):
    text = toeic_mock.plain(text).lower()
    return re.sub(r'[^a-z0-9]+', '', text)


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+', toeic_mock.plain(text)) if s]


def remember(kind, text, where, min_len=28):
    key = norm(text)
    if len(key) < min_len:
        return
    first = seen.setdefault((kind, key), where)
    if first.split(' ')[0] != where.split(' ')[0]:
        problems.append(f'{where}：和 {first} 重複（{kind}：{toeic_mock.plain(text)[:40]}）')


def check(part, rnd):
    name = toeic_mock.tid(part, rnd)
    try:
        test = toeic_mock.load(part, rnd)
    except Exception as e:
        problems.append(f'{name}：讀不進來：{e}')
        return None
    info = toeic_mock.PARTS[part]
    if test.get('part') != part or test.get('round') != rnd:
        problems.append(f'{name}：@test 寫的是 Part {test.get("part")} 第 {test.get("round")} 回，和檔名不符')
    if test['total'] != info['count']:
        problems.append(f'{name}：{test["total"]} 題，正式考試 Part {part} 是 {info["count"]} 題')
    sizes = [len(g['items']) for g in test['groups']]
    if part in (3, 4) and sizes != [3] * info['sets']:
        problems.append(f'{name}：題組題數 {sizes}，應該是 {info["sets"]} 組、每組 3 題')
    if part == 6 and sizes != [4] * 4:
        problems.append(f'{name}：題組題數 {sizes}，應該是 4 篇、每篇 4 題')
    if part == 7:
        docs = [len(g['docs']) for g in test['groups']]
        single = sum(s for s, d in zip(sizes, docs) if d == 1)
        multi = [(d, s) for s, d in zip(sizes, docs) if d > 1]
        if single != 29 or multi != [(2, 5), (2, 5), (3, 5), (3, 5), (3, 5)]:
            problems.append(f'{name}：單篇 {single} 題（應 29）、多篇題組 {multi}（應雙篇 2 組、三篇 3 組，各 5 題）')
        if any(s not in (2, 3, 4) for s, d in zip(sizes, docs) if d == 1):
            problems.append(f'{name}：單篇題組要 2～4 題')
    letters = collections.Counter()
    for gi, g in enumerate(test['groups']):
        where = f'{name} 第 {g["first"]} 題起'
        if part in (3, 4):
            speakers = {c['v'] for c in g['cues'] if c['v'] != 'N'}
            if part == 3 and len(speakers) < 2:
                problems.append(f'{where}：Part 3 對話至少要兩個人')
            if part == 4 and len(speakers) != 1:
                problems.append(f'{where}：Part 4 獨白只能一個人說話（現在 {speakers}）')
            words = sum(len(c['t'].split()) for c in g['cues'])
            if (part == 3 and len(g['cues']) < 4) or words < 60:
                problems.append(f'{where}：錄音太短（{len(g["cues"])} 句、{words} 字）')
            if 'three speakers' in g['kind'] and len(speakers) != 3:
                problems.append(f'{where}：寫了 three speakers，但有 {len(speakers)} 個人說話')
            if g['graphic'] and not g['graphics']:
                problems.append(f'{where}：題組寫了圖表（{g["graphic"]}），但沒有 ~ 圖表')
            if g['graphics'] and not g['graphic']:
                problems.append(f'{where}：有 ~ 圖表，# 的第二欄要寫圖表名稱（例如 price list）')
            if g['graphic'] and not any('graphic' in it['stem'].lower() for it in g['items']):
                problems.append(f'{where}：有圖表的題組要有一題「Look at the graphic.」')
            for c in g['cues']:
                for s in sentences(c['t']):
                    remember('台詞', s, where)
        if part in (6, 7):
            if not g['docs'] or not g['kind']:
                problems.append(f'{where}：要有文章（|）與種類（# e-mail…）')
            for d in g['docs']:
                for line in d['lines']:
                    for s in sentences(line):
                        remember('文章句子', s, where)
        if part == 6:
            text = ' '.join(l for d in g['docs'] for l in d['lines'])
            for it in g['items']:
                if f'{{{it["n"]}}}' not in text:
                    problems.append(f'{name} 第 {it["n"]} 題：文章裡沒有 {{{it["n"]}}} 空格')
        for it in g['items']:
            w = f'{name} 第 {it["n"]} 題'
            if len(it['options']) != info['options']:
                problems.append(f'{w}：{len(it["options"])} 個選項，Part {part} 要 {info["options"]} 個')
            if not it['answer']:
                problems.append(f'{w}：沒有標正解（*）')
            else:
                letters[toeic_mock.LETTERS[it['answer'] - 1]] += 1
            if len(set(norm(o) for o in it['options'])) != len(it['options']):
                problems.append(f'{w}：有兩個選項一樣')
            ex = ' '.join(it['explain'])
            if not ex or not re.search(r'[一-鿿]', ex):
                problems.append(f'{w}：沒有中文解析')
            m = re.search(r'正解[是為]?\s*[（(]([A-D])[)）]', ex)
            if m and it['answer'] and m.group(1) != toeic_mock.LETTERS[it['answer'] - 1]:
                problems.append(f'{w}：解析寫正解 ({m.group(1)})，但標的正解是 ({toeic_mock.LETTERS[it["answer"] - 1]})')
            if part == 1:
                if not it['img'] or not (IMG_DIR / it['img']).exists():
                    problems.append(f'{w}：找不到照片 {it["img"] or "（沒寫 @img）"}')
                if len(it['voice']) != 1:
                    problems.append(f'{w}：Part 1 要寫一個唸選項的人（V W-Am）')
                for o in it['options']:
                    remember('Part 1 敘述', o, w, 20)
            elif part == 2:
                if not it['say']:
                    problems.append(f'{w}：Part 2 沒有問句（S）')
                if len(it['voice']) != 2 or it['voice'][0] == it['voice'][1]:
                    problems.append(f'{w}：Part 2 要寫兩個不同的人（V 問的人 答的人）')
                remember('Part 2 問句', it['say'], w, 18)
                for o in it['options']:
                    remember('Part 2 回應', o, w, 30)
            else:
                if part != 6 and not it['stem']:
                    problems.append(f'{w}：沒有題目')
                if part in (3, 4) and it['stem']:
                    pass    # 題目句型（What is the purpose…）本來就會重複，不比
                elif it['stem']:
                    remember('題幹', it['stem'], w, 30)
                if part in (5, 6, 7):
                    remember('選項組', '|'.join(sorted(norm(o) for o in it['options'])), w, 40)
    total = sum(letters.values())
    if total >= 16:
        for L in toeic_mock.LETTERS[:info['options']]:
            share = letters[L] / total
            if share < 0.12 or share > 0.40:
                problems.append(f'{name}：正解 ({L}) 佔 {share:.0%}，位置太集中或太少（{dict(letters)}）')
    return test


count = 0
for part in toeic_mock.PARTS:
    rs = toeic_mock.rounds(part)
    if not rs:
        problems.append(f'Part {part}：沒有題庫')
    for rnd in rs:
        if check(part, rnd):
            count += 1
# 題庫資料夾裡看不懂的檔名
for f in sorted(os.listdir(toeic_mock.BANK_DIR)):
    if f.endswith('.txt') and not re.fullmatch(r'P[1-7]-\d+\.txt', f):
        problems.append(f'{f}：檔名要是 P<Part>-<回數>.txt')

if problems:
    print(f'多益模擬考題庫有 {len(problems)} 個問題：')
    for p in problems:
        print(' -', p)
    sys.exit(1)
print(f'多益模擬考題庫檢查通過：{count} 回')
