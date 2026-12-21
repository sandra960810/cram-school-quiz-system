"""替某個學生帳號加上「全科測試方案」，用來測試選課、雲端課程與扣課（2026-12-21 使用者要求
「我的學生帳號要可以看所有影片，直接幫我的學生帳號購買每一科課程方案，可以測試扣課」）。

用法（在主機上）：
  /opt/quiz-system/venv/bin/python tools/give_test_plans.py 電子郵件            試算，只列出會做什麼
  /opt/quiz-system/venv/bin/python tools/give_test_plans.py 電子郵件 --apply    真的加上方案
  /opt/quiz-system/venv/bin/python tools/give_test_plans.py 電子郵件 --remove   停用這支程式加的測試方案

做法：建立（或沿用）一個停用中的方案「測試用全科方案」（停用＝工作人員加方案時選不到），
含所有使用中的科目、每科 QUOTA 堂、可看雲端課程、期限一年；加給學員後照一般規則依語言自動拆成英文、日文、韓文各一張。
學員資料不存在時依學生帳號建立並連結。重複執行時，已經有使用中的測試方案就不再加。
"""
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app  # noqa: E402
import classes  # noqa: E402

PLAN_NAME = '測試用全科方案'
QUOTA = 20
BY = '測試方案（tools/give_test_plans.py）'


def ensure_plan(c):
    p = c.execute('SELECT id FROM plans WHERE name=?', (PLAN_NAME,)).fetchone()
    if p:
        pid = p['id']
    else:
        pid = c.execute("INSERT INTO plans (name, grp, note, months, days, can_cloud, can_leave, active) VALUES (?,?,?,?,?,?,?,0)",
                        (PLAN_NAME, '贈課', '測試用：所有科目，給擁有者的學生帳號測試扣課', 12, 0, 1, 1)).lastrowid
    c.execute('UPDATE plans SET can_cloud=1, active=0 WHERE id=?', (pid,))
    have = {r['subject_id'] for r in c.execute('SELECT subject_id FROM plan_subjects WHERE plan_id=?', (pid,))}
    for s in c.execute('SELECT id FROM subjects WHERE active=1').fetchall():
        if s['id'] not in have:
            c.execute('INSERT INTO plan_subjects (plan_id, subject_id, quota) VALUES (?,?,?)', (pid, s['id'], QUOTA))
    return pid


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        print(__doc__)
        sys.exit(1)
    email, apply, remove = args[0].strip().lower(), '--apply' in sys.argv, '--remove' in sys.argv
    with app.app.app_context():
        st = app.Student.query.filter(app.db.func.lower(app.Student.email) == email).order_by(app.Student.id).all()
        if not st:
            print(f'找不到電子郵件 {email} 的學生帳號')
            sys.exit(1)
        student = next((s for s in st if s.status == 'active'), st[0])
        print(f'學生帳號：#{student.id} {student.name}（{student.status}）校區 {student.campus or "未填"}')
        lr = classes.learner_of_student(student)
        print(f"排課學員：{'#%s %s' % (lr['id'], lr['name']) if lr else '尚無，會新建並連結'}")
        subs = classes.q('SELECT name, grp FROM subjects WHERE active=1 ORDER BY grp, sort')
        print(f'科目 {len(subs)} 個：' + '、'.join(f"{s['name']}（{s['grp']}）" for s in subs))
        mine = classes.q("SELECT id, plan_name, active FROM cards WHERE learner_id=? AND created_by=?", (lr['id'], BY)) if lr else []
        if remove:
            with classes.Tx() as c:
                for r in mine:
                    c.execute('UPDATE cards SET active=0 WHERE id=?', (r['id'],))
                if mine:
                    classes.log(c, lr['id'], '方案', '停用測試用全科方案', by=BY)
            print(f'已停用 {len(mine)} 張測試方案')
            return
        if any(r['active'] for r in mine):
            print('已經有使用中的測試方案，不再加：' + '、'.join(r['plan_name'] for r in mine if r['active']))
            return
        if not apply:
            print(f'試算完畢：會加上「{PLAN_NAME}」（每科 {QUOTA} 堂、可看雲端課程、一年），依語言自動拆開。加 --apply 才會真的寫入。')
            return
        with classes.Tx() as c:
            if not lr:
                branch = classes.BRANCH_OF_CAMPUS.get(student.campus or '', student.campus or '')
                lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, student_id, created_at, created_by) '
                                'VALUES (?,?,?,?,?,?,?,?)', (student.student_no or '', student.name, student.email or '', student.phone or '',
                                                             branch, student.id, classes.now_str(), BY)).lastrowid
            else:
                lid = lr['id']
            pid = ensure_plan(c)
            classes.give_plan(c, lid, pid, classes.today(), by=BY)
            c.execute("UPDATE cards SET created_by=? WHERE learner_id=? AND plan_id=? AND active=1", (BY, lid, pid))
        for r in classes.q('SELECT plan_name, end_date FROM cards WHERE learner_id=? AND created_by=? AND active=1', (lid, BY)):
            print(f"已加上方案：{r['plan_name']}（至 {r['end_date']}）")


if __name__ == '__main__':
    main()
