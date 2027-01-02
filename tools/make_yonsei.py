"""延世韓語課本單字：產生課次表、檢查每一課的字都有單字卡（程式在 textbook.py）。

用法：
    python tools/make_yonsei.py                 # 只檢查（改完 lessons.csv、extra_vocab.csv、books.json 必跑）
    python tools/make_yonsei.py <data/csv 資料夾> # 從 open-yonsei-korean-vocabulary 重新產生 lessons.csv（第 1～4 冊）再檢查

檢查：books.json 標成 published 的冊數，每個字都要在 topik_vocab.csv 或 extra_vocab.csv 找得到；
extra_vocab.csv 不能和 topik_vocab.csv 重複、欄位要齊、例句要用 [ ] 標出填空處。還沒公開的冊數只列出缺幾個字。
"""
import csv
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, 'topik', 'yonsei')
BOOKS = (1, 2, 3, 4)          # 補習班用第 1～4 冊（2027-01 使用者說明）
# 助詞、語尾或單獨背沒有意義的活用形，不做單字卡
SKIP = {'의', '을/를', '과/와', '에 따르면', '때문에', '중에서', '쯤', '짜리', '끼리', '~박~일', '말이다', '말 못할',
        '하십니까?', '왔습니다', '그렇습니까', '이야기할 거예요', '저건', '더러', '란', '따름이다', '햇', '맏'}
KEEP_GRAMMAR = {'씨', '제'}
# 來源的錯字、縮寫改成課本該有的寫法
FIX = {'탈출 동아리': '탈춤 동아리', '배탈이 나가': '배탈이 나다', '여해 경비': '여행 경비', '빼놓지': '빼놓다',
       '넷/네': '넷', 'KTX(케이티엑스)': 'KTX', '사증(비자)': '비자', '엄살(을) 부리다': '엄살을 부리다',
       '(전화를)바꿔 주다': '바꿔 주다', '전학가다': '전학 가다', '고장나다': '고장 나다', '싶어하다': '싶어 하다'}


def read(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def clean(word):
    word = word.strip()
    if word in FIX:
        return FIX[word]
    m = re.fullmatch(r'[월화수목금토일]\((.요일)\)', word)
    if m:
        return m[1]
    return re.sub(r'\s+', ' ', re.sub(r'\([^)]*\)', '', word)).strip().rstrip('.?!')


def build(src):
    out, seen = [], set()
    for b in BOOKS:
        for r in read(os.path.join(src, f'vol-{b:02d}.csv')):
            raw = r['korean'].strip()
            if raw in SKIP or (r['entry_kind'] == 'grammar' and raw not in KEEP_GRAMMAR):
                continue
            key = (b, int(r['chapter']), clean(raw))
            if key not in seen:
                seen.add(key)
                out.append((b, int(r['chapter']), int(r['unit']), key[2]))
    with open(os.path.join(DIR, 'lessons.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['冊', '課', '單元', '單字'])
        w.writerows(out)
    print(f'已產生 lessons.csv：{len(out)} 列')


def check():
    bank = {r['單字'] for r in read(os.path.join(ROOT, 'topik', 'topik_vocab.csv'))}
    extra = read(os.path.join(DIR, 'extra_vocab.csv'))
    with open(os.path.join(DIR, 'books.json'), encoding='utf-8') as f:
        books = json.load(f)
    problems = []
    words = [r['單字'] for r in extra]
    for r in extra:
        w = r['單字']
        if w in bank:
            problems.append(f'{w}：topik_vocab.csv 已經有了，從 extra_vocab.csv 刪掉')
        if words.count(w) > 1:
            problems.append(f'{w}：重複')
        for col in ('詞性', '中文意思', '例句', '例句中譯'):
            if not r[col]:
                problems.append(f'{w}：沒有{col}')
        if len(re.findall(r'\[[^\[\]]+\]', r['例句'])) != 1:
            problems.append(f'{w}：例句要剛好有一個 [ ]')
        if r['課程'] != 'TOPIK' or r['主題'] != '延世韓語課本':
            problems.append(f'{w}：課程或主題不對')
    have = bank | set(words)
    lessons = read(os.path.join(DIR, 'lessons.csv'))
    for b, info in sorted(books.items()):
        mine = {r['單字'] for r in lessons if r['冊'] == b}
        miss = [r['單字'] for r in lessons if r['冊'] == b and r['單字'] not in have]
        print(f"第 {b} 冊：{len(mine)} 字，{'已公開' if info['published'] else '未公開'}，還沒有單字卡 {len(set(miss))} 字")
        if info['published'] and (miss or not mine):
            problems.append(f'第 {b} 冊已公開，但缺單字卡：' + '、'.join(miss[:10]))
    for p in problems:
        print('✗', p)
    print('全部通過' if not problems else f'{len(problems)} 個問題')
    return not problems


if __name__ == '__main__':
    if len(sys.argv) > 1:
        build(sys.argv[1])
    sys.exit(0 if check() else 1)
