"""依紙本課表把課程的「程度」「教材」補回來（2026-12-23 使用者說程度之前不小心刪掉，附上館前 12 月紙本課表）。

用法：python tools/fill_course_info.py            只列出會補哪些課，不寫入
      python tools/fill_course_info.py --apply    寫入（先備份 classes.db）

- 資料在 classes_seed/course_info_台北站前校_2026-12.json（照紙本抄的）
- 用「校區＋星期＋開始時間＋老師」找課，課名相符的優先；找不到或對到兩門以上的列出來，不猜
- **只補空白的欄位**，已經有內容的不動；內容和紙本不同的列出來給人核對
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRANCH = '台北站前校'
WD = '一二三四五六日'


def norm(s):
    return re.sub(r'老師|\s|[()（）]', '', s or '').lower()


def named(row, c):
    a, b = norm(row['name']), norm(c['name'])
    return a in b or b in a


def match_all(rows, courses):
    """每一列對應的課程清單。課名相符的先認走，剩下的列只能對還沒被認走的課（課名改過、但同時段同老師只剩一門）。"""
    cand = [[c for c in courses if c['weekday'] == r['wd'] and c['start'] == r['start']
             and r.get('branch', BRANCH) in json.loads(c['modes'] or '[]') and norm(c['teacher']).startswith(norm(r['teacher']))] for r in rows]
    out = [[c for c in cs if named(r, c)] for r, cs in zip(rows, cand)]
    taken = {c['id'] for hit in out for c in hit}
    out = [hit or [c for c in cs if c['id'] not in taken] for hit, cs in zip(out, cand)]
    # 兩列對到同一門課：都不補，列出來給人核對
    ids = [c['id'] for hit in out for c in hit]
    return [hit if all(ids.count(c['id']) == 1 for c in hit) else hit * 2 for hit in out]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--db', default=os.path.join(ROOT, 'instance', 'classes.db'))
    a = ap.parse_args()
    if not os.path.exists(a.db):
        sys.exit('找不到資料庫：' + a.db)
    with open(os.path.join(ROOT, 'classes_seed', f'course_info_{BRANCH}_2026-12.json'), encoding='utf-8') as f:
        rows = json.load(f)
    db = sqlite3.connect(a.db, timeout=30)
    db.row_factory = sqlite3.Row
    courses = db.execute('SELECT c.*, t.name AS teacher FROM courses c LEFT JOIN teachers t ON t.id=c.teacher_id WHERE c.active=1 '
                         "AND (c.end_date IS NULL OR c.end_date='' OR c.end_date>=?)", (date.today().isoformat(),)).fetchall()
    todo, bad, diff, same = [], [], [], 0
    for r, hit in zip(rows, match_all(rows, courses)):
        head = f"週{WD[r['wd']]} {r['start']} {r['teacher']} {r['name']}"
        if len(hit) != 1:
            bad.append(head + ('：找不到課程' if not hit else '：無法確定是哪一門 ' + '、'.join(c['name'] for c in hit)))
            continue
        c = hit[0]
        for k, label in (('level', '程度'), ('book', '教材')):
            cur = (c[k] or '').strip()
            if not cur:
                todo.append((c['id'], k, r[k], f"{head} → {c['name']}：{label} {r[k]}"))
            elif cur == r[k]:
                same += 1
            else:
                diff.append(f"{c['name']}（{head}）{label}：系統「{cur}」、紙本「{r[k]}」")
    for title, items in ((f'可補 {len(todo)} 格', [t[3] for t in todo]), (f'對不到 {len(bad)} 列', bad), (f'和紙本不同（不改）{len(diff)} 格', diff)):
        print('== ' + title)
        for x in items:
            print('  ' + x)
    print(f'== 已經一致 {same} 格')
    if not a.apply:
        print('（只檢查，沒有寫入；加 --apply 才會寫入）')
        return
    bak = a.db + '.before-course-info-' + datetime.now().strftime('%Y%m%d%H%M%S')
    with sqlite3.connect(bak) as b:
        db.backup(b)
    with db:
        n = sum(db.execute(f"UPDATE courses SET {k}=? WHERE id=? AND COALESCE({k}, '')=''", (v, cid)).rowcount for cid, k, v, _ in todo)
    print(f'已補 {n} 格，備份：{bak}')


if __name__ == '__main__':
    main()
