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
    with flask.Flask('stats').app_context():
        by = {}
        for r in classes.owed_sessions():
            by.setdefault(r['learner_id'], []).append(r)
        demo = {l['id'] for l in classes.q("SELECT id FROM learners WHERE status='demo'")}
        for lid, rows in by.items():
            if lid in demo or not any(r['counted'] and r['status'] == 'owed' and not r['future'] for r in rows):
                continue
            for g in classes.stop_records(lid, rows):
                if g['pending']:
                    n[keys[0 if g['due'] else 1 if g['past'] else 3 if g['days_left'] is None else 2]] += 1
    print('待處理的方案共 %d 張：' % sum(n.values()) + '、'.join(f'{k} {v}' for k, v in n.items()))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
