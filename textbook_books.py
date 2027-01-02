"""課本單字有哪幾冊、學生看得到哪幾冊（2027-01-02 使用者要求「課本單字部分在開通的時候也要可以勾選冊數，權益書也要更新」）。

- 冊的登記表 BOOKS：代號（存進 Student.access，**公開後不能改**）、後台與協議書上的短名稱、跟著哪一級。名稱不寫教材書名
- 開通內容記在 Student.access 該考試的 books，例如 {"topik": {…, "levels": [1, 2], "books": ["Y1", "Y2"]}}：
  有這個欄位＝只看得到勾的冊數，沒勾的完全不顯示，和單字等級分開設定；
  沒有這個欄位（這個功能上線前開通的學生、示範帳號）＝照原本的規則跟著級數，沒開通的顯示「尚未開通」
- 後台審核頁、協議書頁、協議書內文的勾選格子都讀這裡，某一冊公開（published）後自動出現，不用改那些程式
- 判斷學生看得到哪幾冊一律用 visible()／open_ids()，不要直接看 exams.open_levels
"""
import exams

# 考試代號 → [(代號, 短名稱, 跟著哪一級)]
BOOKS = {
    'topik': [('Y1', '第1冊', 1), ('Y2', '第2冊', 2), ('Y3', '第3冊', 3), ('Y4', '第4冊', 4)],
    'jlpt': [('J1', '初階I', 5), ('J2', '初階II', 5), ('J3', '進階I', 4), ('J4', '進階II', 4),
             ('J5', 'N3', 3), ('J6', 'N2', 2), ('J7', 'N1', 1)],
}


def published(exam_key):
    """已經給學生看的冊數代號，照順序。"""
    import textbook
    on = {f'Y{b}' for b, ok in textbook.PUBLISHED.items() if ok} if exam_key == 'topik' else set()      # 日檢：課本資料做好後接上 J1～J7
    return [i for i, _n, _lv in BOOKS.get(exam_key, ()) if i in on]


def names(exam_key, ids):
    return [n for i, n, _lv in BOOKS.get(exam_key, ()) if i in ids]


def by_levels(exam_key, levels):
    """跟著級數開通時是哪幾冊（已公開的）。"""
    on = published(exam_key)
    return [i for i, _n, lv in BOOKS.get(exam_key, ()) if i in on and lv in (levels or [])]


def of_entry(exam_key, entry):
    """一筆開通內容（Student.access 的某個考試）開了哪幾冊；沒有勾選過冊數的跟著級數。"""
    chosen = (entry or {}).get('books')
    if not isinstance(chosen, list):
        return by_levels(exam_key, (entry or {}).get('levels'))
    return [i for i in published(exam_key) if i in chosen]


def visible(student, exam):
    """學生看得到的冊數：[(代號, 是否尚未開通)]。勾選過冊數的學生只列有勾的。"""
    entry = (exams.access_of(student) or {}).get(exam['key'])
    if isinstance(entry, dict) and isinstance(entry.get('books'), list):
        return [(i, False) for i in of_entry(exam['key'], entry)]
    on = by_levels(exam['key'], exams.open_levels(student, exam))
    return [(i, i not in on) for i in published(exam['key'])]


def open_ids(student, exam):
    return [i for i, locked in visible(student, exam) if not locked]
