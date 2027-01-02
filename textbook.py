"""課本單字：韓語課本、日文課本（2027-01 使用者要求「結合延世韓語教材的單字，讓學生可以進去複習課本的單字」
「日文同理 N4-N5是用大家的日本語 初階I 到進階II 剩下用TRY」）。

韓檢、日檢單字庫首頁在級數上面多一區「韓語課本」「日文課本」：先選哪一冊，再選第幾課，進去就是一般的單字主題頁
（圖鑑、滑卡、熟／不熟），背單字神器也可以勾課次。

- 課次表 lessons.csv（冊、課、單元、單字），順序照課本；來源與整理方式見 `topik/yonsei/README.md`、`jlpt/textbook/README.md`
- 單字卡用的是同一個字庫：分級字庫已經有的字直接用那張卡，學習紀錄、收藏互通；
  課本有、字庫沒有的字寫在 extra_vocab.csv，匯入時主題是 Series.theme，不列入級數、也不算進首頁進度
- **哪幾冊給學生看由 books.json 的 published 決定**：還沒整理好的冊數是 false，學生完全看不到（網址也進不去）
- 學生看得到哪幾冊由 textbook_books.py 判斷：開通時逐冊勾選；沒勾選過的學生跟著級數開通
- 冊的代號是 Y1～Y4（韓語）、J1～J7（日文），課次代號是 `冊-課`（例如 Y3-1、J1-12），
  放在原本用主題代號的地方都通（theme_key、背單字神器的 t 參數）
- 學生看得到的地方**不寫教材書名**（使用者要求「延世兩個字拿掉」），名稱用 Series.name 與 textbook_books 的短名稱
"""
import csv
import json
import os
import re
from collections import namedtuple

import exams
import textbook_books

ROOT = os.path.dirname(os.path.abspath(__file__))
# theme：extra_vocab.csv 匯入的字的主題（只存在資料庫，不顯示給學生）；name：畫面上這一區的名稱；lang：課次說明的語言
Series = namedtuple('Series', 'exam course prefix theme name lang dir')
SERIES = [Series('topik', 'TOPIK', 'Y', '延世韓語課本', '韓語課本', 'ko', os.path.join(ROOT, 'topik', 'yonsei')),
          Series('jlpt', 'JLPT', 'J', '日文課本', '日文課本', 'ja', os.path.join(ROOT, 'jlpt', 'textbook'))]
THEMES = {s.theme: s for s in SERIES}
COURSES = {s.course for s in SERIES}
ICONS = ['smile', 'home', 'briefcase', 'megaphone', 'globe', 'cap', 'star']


def _load():
    published, lessons = {}, {}
    for s in SERIES:
        with open(os.path.join(s.dir, 'books.json'), encoding='utf-8') as f:
            published.update({s.prefix + k: bool(v.get('published')) for k, v in json.load(f).items()})
        with open(os.path.join(s.dir, 'lessons.csv'), encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                words = lessons.setdefault((s.prefix + r['冊'], int(r['課'])), [])
                if r['單字'] not in words:
                    words.append(r['單字'])
    return published, lessons


PUBLISHED, LESSONS = _load()      # {冊代號: 是否給學生看}、{(冊代號, 課): [單字…]}


def series_of(key):
    """冊或課次代號屬於哪一套（'J1-3' → 日文課本）。"""
    return next((s for s in SERIES if (key or '').startswith(s.prefix)), None)


def current():
    """目前考試的課本；沒有課本的考試（雅思、多益…）回傳 None。"""
    course = exams.current_exam()['course']
    return next((s for s in SERIES if s.course == course), None)


def parse_key(key):
    """'Y3-1' → ('Y3', 1)；不是已公開的課次就回傳 None。"""
    m = re.fullmatch(r'([YJ]\d+)-(\d+)', key or '')
    at = (m[1], int(m[2])) if m else None
    return at if at in LESSONS and PUBLISHED.get(at[0]) else None


def words_of(key):
    at = parse_key(key)
    return LESSONS[at] if at else []


def book_label(book):
    """韓語 1、日文 初階I、日文 N3。"""
    if book.startswith('Y'):
        return f'韓語 {book[1:]}'
    return '日文 ' + textbook_books.names('jlpt', [book])[0]


def unit_of(book):
    """N3～N1 的教材以「章」編排，其他是「課」。"""
    return '章' if book in ('J5', 'J6', 'J7') else '課'


def label_of(key):
    book, lesson = parse_key(key)
    return f'{book_label(book)}・第 {lesson} {unit_of(book)}'


def books(student):
    """這個學生在目前的考試看得到的冊數：[(冊代號, 是否尚未開通)]。只有韓檢、日檢有。"""
    return textbook_books.visible(student, exams.current_exam()) if current() else []


def open_keys(student):
    """這個學生可以用的課次代號，照冊、課的順序。"""
    opened = {b for b, locked in books(student) if not locked}
    return [f'{b}-{n}' for b, n in sorted(LESSONS) if b in opened]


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
        cards.append(dict(_count(words, status_by_word), book=b, key=b, label=book_label(b),
                          desc=f'第 {lessons[0]}～{lessons[-1]} {unit_of(b)}課本單字', icon=ICONS[(int(b[1:]) - 1) % len(ICONS)], locked=locked))
    return cards


def lesson_cards(student, book, status_by_word):
    """某一冊的課次卡片。說明列出這課前幾個字，學生翻課本就對得起來。"""
    cards = []
    for key in open_keys(student):
        b, n = parse_key(key)
        if b == book:
            words = LESSONS[(b, n)]
            cards.append(dict(_count(words, status_by_word), key=key, label=f'第 {n} {unit_of(b)}',
                              desc='、'.join(words[:5]) + '…', icon='book-open', locked=False))
    return cards
