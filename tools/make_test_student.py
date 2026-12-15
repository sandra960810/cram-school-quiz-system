"""把一個 AI學習系統的學生帳號設成排課選課的測試帳號，並替他選課（2026-12-15 使用者要求「幫這個學生帳號選課，這個帳號之後就拿來測試」）。

用法（主機上）：/opt/quiz-system/venv/bin/python tools/make_test_student.py 電子郵件 [--dry]

- 用電子郵件找學生帳號；還沒有對應的學員就建立一位（標成測試學員，學員列表顯示「測試」，
  「老師・校區・系統開放」的一鍵刪除測試學員也會一起刪）
- 沒有有效方案時配一個有限堂數的英文方案（至少用到三個月後）
- 選 3 門方案內、不同天的課（線上與實體交錯），用「學生自己選的」來源，所以學生之後可以自己改選或退選
- 可以重複執行：已經有的學員、方案、選課不會重複建立
- 不會送 AI學習系統開通申請、不會動學生帳號本身
"""
import json
import os
import sys
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app as site  # noqa: E402
import classes  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry' in sys.argv
    if not args:
        print(__doc__)
        return 1
    email = args[0].strip().lower()
    with site.app.app_context():
        st = site.Student.query.filter(site.db.func.lower(site.Student.email) == email).order_by(site.Student.id).all()
        if not st:
            print(f'找不到電子郵件 {email} 的學生帳號')
            return 1
        s = next((x for x in st if x.status == 'active'), st[0])
        print(f'學生帳號：#{s.id} {s.name}（{s.status}）學號 {s.student_no or "—"}')
        l = classes.learner_of_student(s)
        t = classes.today()
        with classes.Tx() as c:
            if not l:
                if dry:
                    print('（試跑）會建立測試學員')
                    return 0
                br = c.execute('SELECT name FROM branches WHERE active=1 ORDER BY sort, id').fetchone()
                lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, status, note, created_at, created_by, student_id) '
                                'VALUES (?,?,?,?,?,?,?,?,?,?)',
                                (s.student_no or '', s.name, email, s.phone or '', br['name'] if br else '台北站前校', 'active',
                                 '測試帳號（使用者指定），可在「老師・校區・系統開放」一鍵刪除測試學員', classes.now_str(), classes.TEST_BY, s.id)).lastrowid
                print(f'已建立測試學員 #{lid}')
            else:
                lid = l['id']
                print(f'已有學員 #{lid} {l["name"]}')
            cards = c.execute('SELECT id FROM cards WHERE learner_id=? AND active=1 AND (end_date IS NULL OR end_date>=?) '
                              'AND (start_date IS NULL OR start_date<=?)', (lid, t.isoformat(), t.isoformat())).fetchall()
            if not cards:
                plan = None
                for p in c.execute("SELECT * FROM plans WHERE active=1 ORDER BY (grp='英文') DESC, name").fetchall():
                    subs = c.execute('SELECT quota FROM plan_subjects WHERE plan_id=?', (p['id'],)).fetchall()
                    if subs and all(x['quota'] for x in subs):
                        plan = p
                        break
                if not plan:
                    print('找不到有限堂數的方案')
                    return 1
                if dry:
                    print(f'（試跑）會配方案「{plan["name"]}」')
                    return 0
                cid = classes.give_plan(c, lid, plan['id'], t - timedelta(days=7), by=classes.TEST_BY)
                end = c.execute('SELECT end_date FROM cards WHERE id=?', (cid,)).fetchone()['end_date']
                if end and end < (t + timedelta(days=90)).isoformat():
                    c.execute('UPDATE cards SET end_date=? WHERE id=?', ((t + timedelta(days=90)).isoformat(), cid))
                print(f'已配方案「{plan["name"]}」')
            subs = {r['subject_id'] for r in c.execute(
                'SELECT cs.subject_id FROM card_subjects cs JOIN cards k ON k.id=cs.card_id WHERE k.learner_id=? AND k.active=1 '
                'AND COALESCE(cs.lent,0)=0 AND (k.end_date IS NULL OR k.end_date>=?)', (lid, t.isoformat()))}
            have = {r['course_id']: r for r in c.execute('SELECT * FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (lid,))}
            days = {c.execute('SELECT weekday FROM courses WHERE id=?', (cid,)).fetchone()['weekday'] for cid in have}
            br = c.execute('SELECT branch FROM learners WHERE id=?', (lid,)).fetchone()['branch']
            picked = []
            for co in c.execute('SELECT * FROM courses WHERE active=1 AND (end_date IS NULL OR end_date>=?) ORDER BY weekday, start',
                                (t.isoformat(),)).fetchall():
                if len(have) + len(picked) >= 3:
                    break
                if co['id'] in have or co['subject_id'] not in subs or co['weekday'] in days or (co['start_date'] and co['start_date'] > t.isoformat()):
                    continue
                modes = json.loads(co['modes'] or '[]')
                if not modes:
                    continue
                want = classes.ONLINE if len(picked) % 2 == 0 else br
                mode = want if want in modes else modes[0]
                if not dry:
                    classes.enroll(c, lid, co['id'], mode, 'student', by=classes.TEST_BY)
                days.add(co['weekday'])
                picked.append(f"週{'一二三四五六日'[co['weekday']]} {co['start']} {co['name']}（{mode}）")
            if picked and not dry:
                classes.log(c, lid, '選課', '測試帳號選課：' + '、'.join(picked), by=classes.TEST_BY)
        print('已有選課：' + str(len(have)) + ' 門')
        print(('（試跑）會選課：' if dry else '新選課：') + ('、'.join(picked) or '無'))
        left = [x for x in classes.cards_of(lid) if x['state'] == 'on']
        print('有效方案：' + '、'.join(f"{x['plan_name']}（剩 {x['total_left']}／{x['total_quota']} 堂，到 {x['end_date'] or '不限'}）" for x in left))
        print(f'學生端網址：/classes/{s.id}（排課選課開關關閉時只有擁有者預覽看得到）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
