"""檢查日文課本單字的資料（改完 jlpt/textbook 的 lessons.csv、extra_vocab.csv、books.json 必跑；程式在 textbook.py）。

用法：python tools/make_textbook_ja.py

檢查：已公開的冊數每個字都要在 jlpt_vocab.csv 或 extra_vocab.csv 找得到；extra_vocab.csv 不能和 jlpt_vocab.csv 重複、
不能有沒用到的字、欄位要齊、例句要剛好一個 [寫法|讀音] 且讀音是假名。
"""
import csv
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, 'jlpt', 'textbook')
KANA = r'[ぁ-ゖァ-ヺー、〜・]+'


def read(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def check():
    bank = {r['單字'] for r in read(os.path.join(ROOT, 'jlpt', 'jlpt_vocab.csv'))}
    extra = read(os.path.join(DIR, 'extra_vocab.csv'))
    lessons = read(os.path.join(DIR, 'lessons.csv'))
    with open(os.path.join(DIR, 'books.json'), encoding='utf-8') as f:
        books = json.load(f)
    problems, words, used = [], [r['單字'] for r in extra], {r['單字'] for r in lessons}
    for r in extra:
        w = r['單字']
        if w in bank:
            problems.append(f'{w}：jlpt_vocab.csv 已經有了，從 extra_vocab.csv 刪掉')
        if words.count(w) > 1:
            problems.append(f'{w}：重複')
        if w not in used:
            problems.append(f'{w}：沒有任何一課用到')
        for col in ('讀音', '詞性', '中文意思', '例句', '例句中譯'):
            if not r[col]:
                problems.append(f'{w}：沒有{col}')
        if not all(re.fullmatch(KANA, y) for y in r['讀音'].split('／')):
            problems.append(f"{w}：讀音要寫假名（{r['讀音']}）")
        marks = re.findall(r'\[([^\[\]|]+)(?:\|([^\[\]|]+))?\]', r['例句'])
        if len(marks) != 1 or not re.fullmatch(KANA, marks[0][1] or marks[0][0]):
            problems.append(f'{w}：例句要剛好有一個 [寫法|讀音]，讀音寫假名')
        if r['課程'] != 'JLPT' or r['主題'] != '日文課本':
            problems.append(f'{w}：課程或主題不對')
    have = bank | set(words)
    for b, info in books.items():
        mine = [r for r in lessons if r['冊'] == b]
        miss = {r['單字'] for r in mine} - have
        print(f"J{b}：第 {'、'.join(dict.fromkeys(r['課'] for r in mine))} 課（章），{len({r['單字'] for r in mine})} 字，"
              f"{'已公開' if info['published'] else '未公開'}，還沒有單字卡 {len(miss)} 字")
        if info['published'] and (miss or not mine):
            problems.append(f'J{b} 已公開，但缺單字卡：' + '、'.join(sorted(miss)[:10]))
    for p in problems:
        print('✗', p)
    print('全部通過' if not problems else f'{len(problems)} 個問題')
    return not problems


if __name__ == '__main__':
    sys.exit(0 if check() else 1)
