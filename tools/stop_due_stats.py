"""停課影響紀錄：待處理的方案各有幾張列出、幾張不列出（只印數字，不含學員資料）。

用法：python tools/stop_due_stats.py [classes.db 的路徑]

- 先把資料庫複製到暫存資料夾再算，不會動到真的資料
- 2026-12-31 使用者要求待處理只留快到期、而且建議日期還沒過去的方案，用這支看少列了多少
"""
import os
import shutil
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
src = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'instance', 'classes.db'))
tmp = tempfile.mkdtemp(prefix='stop_stats_')
try:
    db = os.path.join(tmp, 'classes.db')
    a, b = sqlite3.connect('file:' + src.replace('\\', '/') + '?mode=ro', uri=True), sqlite3.connect(db)
    a.backup(b)
    a.close()
    b.close()
    import flask
    import classes
    classes.db_path = lambda: db
    n = dict.fromkeys(('列出', '建議日期已過', '離到期超過 %d 天' % classes.STOP_DUE_DAYS, '沒有結束日或找不到方案'), 0)
    keys = list(n)
    stuck, stuck_who = 0, set()      # 學生端「停課補課」寫「確認中」、但建議日期已過而不在待處理名單的
    with flask.Flask('stats').app_context():
        by = {}
        for r in classes.owed_sessions():
            by.setdefault(r['learner_id'], []).append(r)
        demo = {l['id'] for l in classes.q("SELECT id FROM learners WHERE status='demo'")}
        for lid, rows in by.items():
            if lid in demo or not any(r['counted'] and r['status'] == 'owed' and not r['future'] for r in rows):
                continue
            for g in classes.stop_records(lid, rows):
                if g['pending'] and g['past']:
                    stuck += sum(classes.stop_chip(r) == '確認中' for r in g['pending'])
                    stuck_who.add(lid)
                if g['pending']:
                    n[keys[0 if g['due'] else 1 if g['past'] else 3 if g['days_left'] is None else 2]] += 1
    print('待處理的方案共 %d 張：' % sum(n.values()) + '、'.join(f'{k} {v}' for k, v in n.items()))
    print('學生端一直寫「確認中」的停課（建議日期已過、不在待處理名單）：%d 筆、%d 位學員' % (stuck, len(stuck_who)))
    con = sqlite3.connect(db)
    old = con.execute("SELECT COUNT(*), COUNT(DISTINCT x.learner_id) FROM old_extends x JOIN cards c ON c.id=x.card_id JOIN learners l ON l.id=x.learner_id "
                      "WHERE x.kind='auto' AND x.status='pending' AND c.deleted_at IS NULL AND l.status<>'demo' AND c.end_date<?", (classes.today().isoformat(),)).fetchone()
    con.close()
    print('舊系統延長待判斷、方案已過期的：%d 筆、%d 位學員' % old)
finally:
    shutil.rmtree(tmp, ignore_errors=True)
