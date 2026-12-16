"""把固定的線上教室（Zoom 會議室）與「哪一堂課用哪一間」帶進排課選課系統。

2026-12-16 使用者給了一張「zoom/星期」對照表（每列一間 Zoom 會議室、每格是校區＋老師＋時段）。
會議連結、會議號碼與密碼不放進 git（repo 是公開的），所以資料由標準輸入送進來，在主機上執行：

    python tools/import_zoom_rooms.py < zoom.json            # 只檢查、列出對應結果
    python tools/import_zoom_rooms.py --apply < zoom.json    # 寫入資料庫

zoom.json 格式：
    {"rooms": [{"name": "Zoom 1", "url": "https://…", "meeting": "會議 ID …　密碼 …"}, …],
     "cells": [{"room": "Zoom 1", "wd": 0, "start": "18:30", "end": "21:30", "teacher": "Hiroshi", "campus": "南崁"}, …]}

wd：0＝週一…6＝週日。每一格對應到「同一天、老師名稱相符、時間重疊、有開線上」的課；
同一時段有好幾門課符合時，優先選校區相符的那門；都沒有標校區時視為合班，一起對應。只改課程的線上教室（rooms 的「線上」），其他資料不動。
Zoom 帳號的登入信箱與密碼不要放進 zoom.json（學生看得到上課連結與會議號碼）。
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ONLINE = '線上'
WD = '一二三四五六日'


def mins(t):
    h, m = t.split(':')
    return int(h) * 60 + int(m)


def norm(s):
    return (s or '').lower().replace('老師', '').replace(' ', '')


def teacher_ok(cell_t, course_t):
    a, b = norm(cell_t), norm(course_t)
    return bool(a) and (a in b or b in a or any(a == p for p in b.split('/')))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--db', default=os.path.join(ROOT, 'instance', 'classes.db'))
    args = ap.parse_args()
    data = json.load(sys.stdin)
    c = sqlite3.connect(args.db)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS online_rooms (id INTEGER PRIMARY KEY, name TEXT UNIQUE, url TEXT DEFAULT '', meeting TEXT DEFAULT '',
        note TEXT DEFAULT '', sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1, updated_at TEXT, updated_by TEXT DEFAULT '')""")
    tnames = {r['id']: r['name'] for r in c.execute('SELECT id, name FROM teachers')}
    today = datetime.now().date().isoformat()
    courses = []
    for r in c.execute('SELECT * FROM courses WHERE active=1 AND (end_date IS NULL OR end_date=\'\' OR end_date>=?)', (today,)):
        modes = json.loads(r['modes'] or '[]')
        if ONLINE in modes:
            courses.append(dict(r, modes=modes, teacher=tnames.get(r['teacher_id'], '')))
    assign, miss = {}, []
    for cell in data.get('cells', []):
        cands = [co for co in courses if co['weekday'] == cell['wd'] and teacher_ok(cell['teacher'], co['teacher'])
                 and mins(co['start']) < mins(cell['end']) and mins(cell['start']) < mins(co['end'])]
        if not cands:   # 時間對不上時，同一天同一位老師只有一門線上課也算
            same = [co for co in courses if co['weekday'] == cell['wd'] and teacher_ok(cell['teacher'], co['teacher'])]
            cands = same if len(same) == 1 else []
        # 同一時段好幾門：校區相符的優先
        by_slot = {}
        for co in cands:
            by_slot.setdefault(co['start'], []).append(co)
        picked = []
        for slot, cos in by_slot.items():
            hit = [co for co in cos if cell.get('campus') and any(cell['campus'] in m for m in co['modes'] if m != ONLINE)]
            picked += hit or cos   # 同一位老師同一時段的幾門課（合班）都在同一間教室
        if not picked:
            miss.append(f"{cell['room']}｜週{WD[cell['wd']]} {cell['start']}-{cell['end']} {cell.get('campus', '')} {cell['teacher']}：系統裡找不到對應的線上課")
        for co in picked:
            if co['id'] in assign and assign[co['id']] != cell['room']:
                miss.append(f"{co['name']}（週{WD[co['weekday']]} {co['start']}）同時對應到 {assign[co['id']]} 與 {cell['room']}")
            assign[co['id']] = cell['room']
    print('== 會議室 ==')
    for r in data.get('rooms', []):
        print(f"  {r['name']}：{r.get('meeting', '')}")
    print(f'\n== 對應到的課程（{len(assign)} 門）==')
    for co in sorted((co for co in courses if co['id'] in assign), key=lambda x: (assign[x['id']], x['weekday'], x['start'])):
        print(f"  {assign[co['id']]}｜週{WD[co['weekday']]} {co['start']}-{co['end']} {co['name']}・{co['teacher']}")
    left = [co for co in courses if co['id'] not in assign]
    print(f'\n== 系統裡有開線上、表上沒有對應的課（{len(left)} 門）==')
    for co in sorted(left, key=lambda x: (x['weekday'], x['start'])):
        print(f"  週{WD[co['weekday']]} {co['start']}-{co['end']} {co['name']}・{co['teacher']}")
    print(f'\n== 表上有、系統對不到的格子（{len(miss)} 格）==')
    for m in miss:
        print('  ' + m)
    if not args.apply:
        print('\n（只檢查，未寫入；確認後加 --apply）')
        return
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for i, r in enumerate(data.get('rooms', []), 1):
        if c.execute('SELECT 1 FROM online_rooms WHERE name=?', (r['name'],)).fetchone():
            c.execute('UPDATE online_rooms SET url=?, meeting=?, updated_at=?, updated_by=? WHERE name=?',
                      (r.get('url', ''), r.get('meeting', ''), now, '匯入', r['name']))
        else:
            c.execute('INSERT INTO online_rooms (name, url, meeting, sort, updated_at, updated_by) VALUES (?,?,?,?,?,?)',
                      (r['name'], r.get('url', ''), r.get('meeting', ''), i, now, '匯入'))
    for cid, room in assign.items():
        row = c.execute('SELECT rooms FROM courses WHERE id=?', (cid,)).fetchone()
        try:
            rm = json.loads(row['rooms'] or '{}')
        except ValueError:
            rm = {}
        rm = rm if isinstance(rm, dict) else {}
        rm[ONLINE] = room
        c.execute('UPDATE courses SET rooms=? WHERE id=?', (json.dumps(rm, ensure_ascii=False), cid))
    c.commit()
    print(f'\n已寫入：{len(data.get("rooms", []))} 間線上教室、{len(assign)} 門課的線上教室')


if __name__ == '__main__':
    main()
