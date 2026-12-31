"""檢查各分校只看得到自己分校的學員（2026-12-31 使用者要求「一到學員管理各分校只看得到各分校資訊」）。

用法：python tools/check_branch_scope.py

- 資料庫、工作人員帳號檔、人事資料全部用暫存資料夾，不會動到真的資料
- 帳號沒有設定校區時照打卡區建檔的任職校區；負責多個校區的看得到每一個；管理者看全部
- 學員管理、出缺管理的清單、件數、下拉選單，以及直接開網址、新增、匯入都照這個範圍
全部通過會印出「全部通過」。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='branch_scope_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import classes  # noqa: E402
_real_register = classes.register


def _register(app, db, deps):     # 在 app 匯入時就把資料庫換到暫存資料夾
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _real_register(app, db, deps)


classes.register = _register

import app as site  # noqa: E402
import admin  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app = site.app
app.config['TESTING'] = True
admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
admin.log_action = lambda action, target='': None


def user(role, name):
    return dict(name=name, role=role, password_hash=generate_password_hash('x' * 10), active=True, version='v-' + name,
                must_change=False, created_at='2026-12-01', last_login='')


import staff_hr  # noqa: E402
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')

BR = {'tp': '台北站前校', 'ty': '桃園站前校', 'hc': '新竹站前校'}
users = {'boss': dict(user('admin', 'boss'), owner=True), 'mgr': user('admin', 'mgr'), 'tp': user('staff', 'tp'), 'ty': user('viewer', 'ty'),
         'two': user('staff', 'two'), 'nobody': user('staff', 'nobody'), 'every': dict(user('staff', 'every'), student_campuses=[]),
         'hc': dict(user('staff', 'hc'), campus='新竹')}
with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': users}, f)
c = staff_hr.conn()
for u, slug, extra in (('tp', 'taipei', []), ('ty', 'taoyuan', []), ('two', 'taipei', ['taoyuan']), ('mgr', 'taipei', []), ('every', 'taipei', [])):
    c.execute('INSERT INTO profiles (username, name, campus, extra_campuses) VALUES (?,?,?,?)', (u, u, slug, json.dumps(extra)))
c.commit()
c.close()


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'], s['admin'], s['admin_at'], s['admin_csrf'] = name, 'v-' + name, time.time(), 'tok'
    return c


C = {n: staff(n) for n in users}
C['boss'].post('/admin/classes/settings', data=dict(csrf='tok', kind='open', action='staff'))
q, q1, T = classes.q, classes.q1, classes.today()
L, CARD = {}, {}
with classes.Tx() as c:
    sub = c.execute('SELECT id FROM subjects LIMIT 1').fetchone()['id']
    co = c.execute("INSERT INTO courses (name, subject_id, weekday, start, end, deduct, modes, active) VALUES ('範圍課',?,?,'10:00','11:00',1,'[\"線上\"]',1)", (sub, T.weekday())).lastrowid
    pid = c.execute("INSERT INTO plans (name, grp, months, active) VALUES ('範圍方案','測試',3,1)").lastrowid
    c.execute('INSERT INTO plan_subjects (plan_id, subject_id, quota) VALUES (?,?,20)', (pid, sub))
    for k, no in (('tp', 'A9'), ('ty', 'C9'), ('hc', 'E9'), ('nh', 'B9'), ('no', 'Z9')):
        L[k] = c.execute("INSERT INTO learners (name, student_no, branch, status, email) VALUES (?,?,?,'active',?)",
                         ('甲乙' + k, no, BR.get(k, BR['tp'] if k == 'nh' else ''), k + '@x.tw')).lastrowid
        classes.give_plan(c, L[k], pid, T - timedelta(days=30), T + timedelta(days=5))
        CARD[k] = c.execute('SELECT id FROM cards WHERE learner_id=?', (L[k],)).fetchone()['id']
        c.execute("UPDATE cards SET makeup_off=1 WHERE id=?", (CARD[k],))
        c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, subject_id, deducted, by, at) VALUES (?,?,?,'線上',?,1,'x',?)", (L[k], co, T.isoformat(), sub, classes.now_str()))
        c.execute("INSERT INTO leaves (learner_id, start, end, reason, status, at) VALUES (?,?,?,'x','approved',?)", (L[k], T.isoformat(), T.isoformat(), classes.now_str()))
        c.execute("INSERT INTO leaves (learner_id, start, end, reason, status, at) VALUES (?,?,?,'x','pending',?)", (L[k], (T + timedelta(days=1)).isoformat(), (T + timedelta(days=2)).isoformat(), classes.now_str()))
        c.execute("INSERT INTO legacy_learners (name, student_no, branch, lessons_left, active) VALUES (?,?,?,3,1)", ('甲乙' + k, no, BR.get(k, '')))
# 截圖的「停課影響紀錄」：每位學員都有一筆快到期待判斷
_co = next(x for x in classes.all_courses() if x['id'] == co)
_day = (T - timedelta(days=7)).isoformat()
classes.owed_sessions = lambda *a, **k: [dict(learner_id=x, counted=True, status='owed', future=False, course=_co, day=_day, reason='老師請假', kind='單一課程停課') for x in L.values()]
classes.stop_records = lambda lid, rows=None: [dict(rows=rows or [], skipped=[], pending=rows or [], due=True, card=dict(id=1, plan_name='範圍方案', end_date=T.isoformat()), days_left=0, suggest=7,
                                                    suggest_n=0, suggest_end=T.isoformat(), suggest_until=T.isoformat())]


def text(who, url):
    r = C[who].get(url)
    return r.get_data(as_text=True) if r.status_code == 200 else f'({r.status_code})'


def seen(who, url):
    h = text(who, url)
    return {k for k in L if '甲乙' + k in h}


ALL = set(L)
SEE = {'tp': {'tp', 'nh'}, 'ty': {'ty', 'nh'}, 'hc': {'hc', 'nh'}, 'two': {'tp', 'ty', 'nh'}, 'boss': ALL, 'mgr': ALL, 'every': ALL, 'nobody': ALL}
P = '/admin/classes/'
print('清單只列自己分校')
for url, name in (('stop-records', '停課影響紀錄'), ('stop-records?tab=leave', '請假紀錄'), ('learners', '學員列表'), ('learners?q=甲乙', '學員搜尋'),
                  ('makeup-dates', '設定補課日期'), ('attendance', '出席查詢'), ('leaves', '請假專區')):
    got = {w: seen(w, P + url) for w in SEE}
    check(got == SEE, name + ('' if got == SEE else f'：{ {w: v for w, v in got.items() if v != SEE[w]} }'))
got = {w: text(w, P + 'stop-records').count('待處理 %d 位' % len(SEE[w])) for w in SEE}
check(set(got.values()) == {1}, f'停課事件的待處理人數只算看得到的學員 {got}')
got = {w: seen(w, P + 'legacy') for w in ('tp', 'ty', 'boss')}
check(got['tp'] == {'tp'} and got['ty'] == {'ty'} and got['boss'] == ALL, f'舊系統學員 {got}')
check('22px">1</b> 位' in text('tp', P + 'legacy') and '22px">5</b> 位' in text('boss', P + 'legacy'), '舊系統學員的件數只算自己分校')

print('下拉選單、直接開網址')
for url in ('learners', 'learner/new', 'stop-records?tab=old'):
    h = text('tp', P + url)
    check('台北站前校</option>' in h and '桃園站前校</option>' not in h and '桃園站前校</option>' in text('boss', P + url), url + ' 校區選單只列自己分校')
for url in ('learner/%d', 'learner/%d/edit'):
    check([C['tp'].get(P + url % L[k]).status_code for k in ('tp', 'ty', 'hc', 'nh')] == [200, 404, 404, 200] and C['two'].get(P + url % L['ty']).status_code == 200, '直接開別校學員的網址是 404：' + url)
check(C['tp'].get(P + f"learner/{L['ty']}/card/{CARD['ty']}").status_code == 404, '別校學員的方案也打不開')

print('新增與匯入')
new = lambda w, br, n: C[w].post(P + 'learner/new', data=dict(csrf='tok', name=n, branch=br)).status_code
check(new('tp', BR['ty'], '別校新增') == 200 and not q1("SELECT 1 FROM learners WHERE name='別校新增'"), '不能把學員建到別的分校')
check(new('tp', BR['tp'], '本校新增') == 302 and new('boss', BR['ty'], '主管新增') == 302, '自己分校、管理者可以新增')
csv_ = '學號,姓名,電子郵件,校區\n,改名,ty@x.tw,台北站前校\n,匯入別校,,桃園站前校\n,匯入本校,,台北\n'
C['tp'].post(P + 'learners/import', data=dict(csrf='tok', text=csv_, commit='1'))
check(q1('SELECT name FROM learners WHERE id=?', (L['ty'],))['name'] == '甲乙ty' and not q1("SELECT 1 FROM learners WHERE name='匯入別校'")
      and q1("SELECT 1 FROM learners WHERE name='匯入本校'"), '匯入不能改到、也不能新增別校學員')

print('跨校上課照樣能報到')
with classes.Tx() as c:
    for k in ('tp', 'ty'):
        classes.enroll(c, L[k], co, '線上', source='staff', by='x')
for url in (f'roll/{co}?day={T.isoformat()}', f'course/{co}?tab=students', f'course/{co}/phones'):
    h = text('tp', P + url)
    check(all('甲乙' + k in h for k in ('tp', 'ty')) and f"/learner/{L['tp']}\"" in h and f"/learner/{L['ty']}\"" not in h, '課程名單完整，別校學員不給學員頁連結：' + url.split('?')[0])
js = C['tp'].get(P + 'api/learners?q=甲乙ty').get_json()
check([x['id'] for x in js] == [L['ty']], '點名頁的搜尋不限校區')
check(C['boss'].get('/admin/staff').status_code == 200 and '僅限台北、桃園' in text('boss', '/admin/staff'), '帳號管理標出每個帳號看得到的校區')

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'有 {len(failures)} 項沒過：' + '、'.join(failures))
sys.exit(1 if failures else 0)
