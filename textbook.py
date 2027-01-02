"""延世韓語課本單字（2027-01 使用者要求「結合延世韓語教材的單字，讓學生可以進去複習課本的單字」）。

韓檢單字庫首頁在 K1～K6 上面多一區「韓語課本」：先選第幾冊，再選第幾課，進去就是一般的單字主題頁
（圖鑑、滑卡、熟／不熟），背單字神器也可以勾課次。

- 課次表 `topik/yonsei/lessons.csv`（冊、課、單元、單字），順序照課本；來源與整理方式見 `topik/yonsei/README.md`
- 單字卡用的是同一個字庫：K1～K6 已經有的字直接用那張卡，學習紀錄、收藏互通；
  課本有、K1～K6 沒有的字寫在 `topik/yonsei/extra_vocab.csv`，匯入時主題是 THEME，不列入 K1～K6、也不算進首頁進度
- **哪幾冊給學生看由 `topik/yonsei/books.json` 的 published 決定**：還沒對照過課本的冊數是 false，學生完全看不到（網址也進不去）
- 第 n 冊跟著韓檢第 n 級開通（exams.open_levels），沒開通的顯示「尚未開通」
- 主題代號是 `Y冊-課`（例如 Y3-1），放在原本用主題代號的地方都通（theme_key、背單字神器的 t 參數）
"""
import csv
import json
import os
import re

import exams

COURSE = 'TOPIK'
THEME = '延世韓語課本'          # extra_vocab.csv 匯入的字的主題（只存在資料庫，不顯示給學生）
NAME = '韓語課本'              # 畫面上的名稱：使用者要求「延世兩個字拿掉」，學生看得到的地方不要寫延世
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'topik', 'yonsei')
ICONS = ['smile', 'home', 'briefcase', 'megaphone', 'globe', 'cap']


def _load():
    with open(os.path.join(DIR, 'books.json'), encoding='utf-8') as f:
        published = {int(k): bool(v.get('published')) for k, v in json.load(f).items()}
    lessons = {}
    with open(os.path.join(DIR, 'lessons.csv'), encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            words = lessons.setdefault((int(r['冊']), int(r['課'])), [])
            if r['單字'] not in words:
                words.append(r['單字'])
    return published, lessons


PUBLISHED, LESSONS = _load()      # {冊: 是否給學生看}、{(冊, 課): [單字…]}


def parse_key(key):
    """'Y3-1' → (3, 1)；不是已公開的課次就回傳 None。"""
    m = re.fullmatch(r'Y(\d+)-(\d+)', key or '')
    at = (int(m[1]), int(m[2])) if m else None
    return at if at in LESSONS and PUBLISHED.get(at[0]) else None


def words_of(key):
    at = parse_key(key)
    return LESSONS[at] if at else []


def label_of(key):
    book, lesson = parse_key(key)
    return f'韓語 {book}・第 {lesson} 課'


def books(student):
    """這個學生看得到的冊數：[(冊, 是否尚未開通)]。只有韓檢有。"""
    exam = exams.current_exam()
    if exam['course'] != COURSE:
        return []
    levels = exams.open_levels(student, exam) or []
    return [(b, b not in levels) for b in sorted({b for b, _l in LESSONS}) if PUBLISHED.get(b)]


def open_keys(student):
    """這個學生可以用的課次代號，照冊、課的順序。"""
    opened = {b for b, locked in books(student) if not locked}
    return [f'Y{b}-{n}' for b, n in sorted(LESSONS) if b in opened]


def key_of_word(student, word):
    """這個字在學生可以用的哪一課（最早出現的那一課）；沒有就回傳 None。"""
    return next((k for k in open_keys(student) if word in words_of(k)), None)


def _count(words, status_by_word):
    return {"total": len(words),
            "unlocked": sum(status_by_word.get(w) == 'familiar' for w in words),
            "weak": sum(status_by_word.get(w) == 'unfamiliar' for w in words)}


def book_cards(student, status_by_word):
    """單字庫首頁的冊數卡片。"""
    cards = []
    for b, locked in books(student):
        lessons = [n for x, n in sorted(LESSONS) if x == b]
        words = {w for n in lessons for w in LESSONS[(b, n)]}
        cards.append(dict(_count(words, status_by_word), book=b, key=f'Y{b}', label=f'韓語 {b}',
                          desc=f'第 {lessons[0]}～{lessons[-1]} 課課本單字', icon=ICONS[(b - 1) % 6], locked=locked))
    return cards


def lesson_cards(student, book, status_by_word):
    """某一冊的課次卡片。說明列出這課前幾個字，學生翻課本就對得起來。"""
    cards = []
    for key in open_keys(student):
        b, n = parse_key(key)
        if b == book:
            words = LESSONS[(b, n)]
            cards.append(dict(_count(words, status_by_word), key=key, label=f'第 {n} 課',
                              desc='、'.join(words[:5]) + '…', icon='book-open', locked=False))
    return cards
