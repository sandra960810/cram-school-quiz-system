"""清掉「全部開放」連按時重複建立的 AI學習系統開通申請（2026-12-26，使用者同意後在主機上跑一次）。

用法：python tools/dedupe_applications.py           只列出筆數，不刪
      python tools/dedupe_applications.py --apply   先備份 quiz.db 到 /opt/quiz-backups 再刪

只刪同時符合全部條件的：自動建立的申請、待校區設定、沒有密碼、從沒開通過、沒有連到任何學員、沒有任何其他資料表用到它，
而且同一個電子郵件另有一筆已連到學員的帳號。
"""
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUIZ = os.path.join(ROOT, 'instance', 'quiz.db')
CLASSES = os.path.join(ROOT, 'instance', 'classes.db')


def refs(c, skip):
    """所有 student_id 欄位用到的編號。"""
    out = set()
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if t != skip and 'student_id' in {r[1] for r in c.execute(f'PRAGMA table_info("{t}")')}:
            out |= {r[0] for r in c.execute(f'SELECT DISTINCT student_id FROM "{t}" WHERE student_id IS NOT NULL')}
    return out


def main(apply):
    qz, cl = sqlite3.connect(QUIZ, timeout=30), sqlite3.connect(CLASSES, timeout=30)
    if apply:
        d = '/opt/quiz-backups' if os.path.isdir('/opt/quiz-backups') else os.path.dirname(QUIZ)
        path = os.path.join(d, f'quiz_before_dedupe_{datetime.now():%Y%m%d_%H%M%S}.db')
        b = sqlite3.connect(path)
        qz.backup(b)
        b.close()
        print('已備份：' + path)
        qz.execute('BEGIN IMMEDIATE')
    linked = {r[0] for r in cl.execute('SELECT student_id FROM learners WHERE student_id IS NOT NULL')}
    keep = {r[1] for r in qz.execute("SELECT id, lower(trim(email)) FROM student WHERE email IS NOT NULL") if r[0] in linked}
    used = refs(qz, 'student') | refs(cl, '')
    rows = [r[0] for r in qz.execute(
        "SELECT id, lower(trim(email)) FROM student WHERE status='pending' AND password_hash IS NULL AND approved_at IS NULL AND staff_ok_at IS NULL "
        "AND cls_ok_at IS NULL AND staff_note LIKE '由排課選課系統依購課自動送出開通申請%'") if r[1] in keep and r[0] not in used]
    print(f'重複的申請：{len(rows)} 筆')
    if apply:
        qz.executemany('DELETE FROM student WHERE id=?', [(i,) for i in rows])
        qz.commit()
        print(f'已刪除 {len(rows)} 筆')
    dup = qz.execute("SELECT COUNT(*) FROM (SELECT 1 FROM student WHERE status<>'rejected' AND email<>'' GROUP BY lower(trim(email)) HAVING COUNT(*)>1)").fetchone()[0]
    print(f'仍有重複電子郵件的信箱：{dup} 個')


if __name__ == '__main__':
    main('--apply' in sys.argv)
