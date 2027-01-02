"""檢查講義盤點（2027-01-02 使用者要求「有拿講義視同扣課 在月底盤點拿講義的學生那些有報到那些沒有」）。

用法：python tools/check_handouts.py

- 資料庫、工作人員帳號檔全部用暫存資料夾，不會動到真的資料
- 學生拿講義前先提示、同一堂只問一次、按確認才記錄；有報到的不重複扣、不自動扣堂
- 後台按月份分「沒報到・待核對／有報到／已處理／不用扣課」；勾選視同扣課、不扣課、改回待核對；校區、唯讀、教師權限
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

tmp = tempfile.mkdtemp(prefix='handout_check_')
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


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': dict(user('admin', 'boss'), owner=True), 'amy': user('staff', 'amy'), 'ro': user('viewer', 'ro'), 'kate': user('teacher', 'kate')}}, f)


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'] = name
        s['admin'] = 'v-' + name
        s['admin_at'] = time.time()
        s['admin_csrf'] = 'tok-' + name
    return c


def body(r):
    return r.get_data(as_text=True)


q, q1 = classes.q, classes.q1
T = classes.today()

boss, amy, ro, kate = staff('boss'), staff('amy'), staff('ro'), staff('kate')
classes.unit_dir = lambda: tmp
with open(os.path.join(tmp, 'h.pdf'), 'wb') as f:
    f.write(b'%PDF-1.4 x')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='on'))
sid = {s['name']: s['id'] for s in classes.subjects()}
D, MON = T.isoformat(), T.strftime('%Y-%m')
NOW = classes.now_str()

from accounts import pw_tag  # noqa: E402
with app.app_context():
    st = site.Student(token='handout-check', name='講義學生', email='handout@example.com', status='active', password_hash='x' * 20)
    site.db.session.add(st)
    site.db.session.commit()
    st_id, tag = st.id, pw_tag(st)

with classes.Tx() as c:
    plan = c.execute("INSERT INTO plans (name, months, active) VALUES ('講義測試方案', 3, 1)").lastrowid
    c.execute('INSERT INTO plan_subjects VALUES (?,?,10)', (plan, sid['Conversation']))
    c.execute('INSERT INTO plan_subjects VALUES (?,?,NULL)', (plan, sid['Reading']))

    def course(name, subject, deduct=2, day=T):
        return c.execute("INSERT INTO courses (name, subject_id, weekday, start, end, deduct, modes, start_date, active) VALUES (?,?,?,'00:00','00:01',?,?,?,1)",
                         (name, sid[subject], day.weekday(), deduct, json.dumps(['線上', '台北站前校'], ensure_ascii=False), (T - timedelta(days=60)).isoformat())).lastrowid

    def unit(co, day, name='h.pdf'):
        return c.execute("INSERT INTO course_units (course_id, title, file, file_name, active, day, created_at) VALUES (?,?,'h.pdf',?,1,?,?)",
                         (co, 'Unit', name, day, NOW)).lastrowid

    def learner(name, branch='台北站前校', student=None, quota=True):
        lid = c.execute("INSERT INTO learners (name, branch, status, student_id, created_at) VALUES (?,?,'active',?,?)", (name, branch, student, NOW)).lastrowid
        return lid, classes.give_plan(c, lid, plan, T - timedelta(days=30), T + timedelta(days=60)) if quota else None

    A, B, R, Z = course('講義會話', 'Conversation'), course('講義會話二', 'Conversation'), course('講義閱讀', 'Reading', 1), course('講義不扣堂', 'Conversation', 0)
    ua, ua2, ub, ur, uz = unit(A, D), unit(A, D, 'h2.pdf'), unit(B, D), unit(R, D), unit(Z, D)
    u_next, u_old = unit(A, (T + timedelta(days=7)).isoformat()), unit(A, '')
    lid, card = learner('講義學生', student=st_id)
    for x in (A, B, R, Z):
        classes.enroll(c, lid, x, '線上')
    c.execute("UPDATE enrollments SET created_at='2026-01-01 00:00'")

stu = app.test_client()
with stu.session_transaction() as s:
    s['student_id'] = st_id
    s['student_pw'] = tag
    s['cls_csrf'] = 'tok'


def url(u):
    return f'/classes/{st_id}/unit/{u}/file'


def took(co, l=None, day=D):
    return q1('SELECT * FROM handout_takes WHERE learner_id=? AND course_id=? AND day=?', (l or lid, co, day))


def left(cd=None):
    c = classes.conn()
    try:
        return classes.pool_left(c, cd or card, sid['Conversation'])
    finally:
        c.close()


def page(cl=amy, **kw):
    return body(cl.get('/admin/classes/handouts', query_string=dict(dict(month=MON), **kw)))


def act(action, *keys, cl=amy, tok='amy'):
    return body(cl.post('/admin/classes/handouts?month=' + MON, data=dict(csrf='tok-' + tok, action=action, key=list(keys)), follow_redirects=True))


def key(co, l=None, day=D):
    return f'{l or lid}-{co}-{day}'


print('學生拿講義')
r = stu.get(url(ua))
check(r.status_code == 200 and '拿講義視同扣課' in body(r) and '<b>2 堂</b>' in body(r) and not took(A), '打開前先提示會扣幾堂，這時還不算拿了')
check(stu.post(url(ua), data=dict(csrf='bad')).status_code == 400 and not took(A), '沒有 csrf 的送出擋下')
r = stu.post(url(ua), data=dict(csrf='tok'))
check(r.status_code == 303 and took(A)['files'] == 'h.pdf', '按確認後記下拿了這一堂的講義')
r = stu.get(r.headers['Location'])
check(r.data.startswith(b'%PDF') and q1("SELECT COUNT(*) n FROM logs WHERE learner_id=? AND kind='講義下載'", (lid,))['n'] == 1, '接著直接下載，學員紀錄記一次')
r = stu.get(url(ua2))
check(r.data.startswith(b'%PDF') and took(A)['files'] == 'h.pdf\nh2.pdf' and q1('SELECT COUNT(*) n FROM handout_takes')['n'] == 1, '同一堂的第二份不再問，只算一堂')
check(left() == 10 and not q1('SELECT 1 FROM attendance WHERE learner_id=?', (lid,)), '拿講義當下不自動扣堂')
b = body(stu.get(url(ur)))
check('不限堂數，不會扣堂' in b and '堂</b>' not in b, '不限堂數的方案：提示寫明不扣堂')
check(stu.get(url(uz)).data.startswith(b'%PDF') and took(Z), '本來就不扣堂的課：不提示')
check(stu.get(url(u_old)).data.startswith(b'%PDF') and q1('SELECT COUNT(*) n FROM handout_takes')['n'] == 2, '沒有上課日期的舊講義照常下載，不列入盤點')
with classes.Tx() as c:
    classes.check_in(c, lid, classes.course(B), T, '線上')
check(left() == 8 and stu.get(url(ub)).data.startswith(b'%PDF') and took(B), '已報到的課：不提示，照樣記下拿了講義')
amy.get(url(ur))
check(not took(R), '工作人員預覽學生畫面下載不算')
stu.post(url(ur), data=dict(csrf='tok'))
stu.post(url(u_next), data=dict(csrf='tok'))

print('講義盤點')
b = page()
check('講義會話</a>' in b and '扣 2 堂' in b and '不限堂數，不扣堂' in b and '講義會話二</a>' not in b, '沒報到的列在待核對，寫明扣幾堂或不扣堂')
b = page(tab='in')
check('講義會話二</a>' in b and '已報到・線上' in b and '講義會話</a>' not in b, '有報到的另外列出')
rows = {(r['course_id'], r['day']): r for r in classes.handout_rows(T, T + timedelta(days=7))}
check(rows[Z, D]['label'] == '本課程不扣堂' and rows[A, (T + timedelta(days=7)).isoformat()]['label'] == '尚未上課', '不扣堂的課、還沒上的課不用核對')
with classes.Tx() as c:
    sus = c.execute("INSERT INTO suspensions (course_id, day) VALUES (?,?)", (A, D)).lastrowid
check(classes.handout_rows(T, T)[0]['label'] == '停課' or any(r['label'] == '停課' for r in classes.handout_rows(T, T)), '停課不算沒報到')
with classes.Tx() as c:
    c.execute('DELETE FROM suspensions WHERE id=?', (sus,))
    lv = c.execute("INSERT INTO leaves (learner_id, start, end, status) VALUES (?,?,?,'approved')", (lid, D, D)).lastrowid
check({r['label'] for r in classes.handout_rows(T, T) if r['course_id'] == A} == {'已核准請假'}, '已核准請假的不算沒報到')
act('charge', key(A))
check(left() == 8, '請假的送出也不會扣')
with classes.Tx() as c:
    c.execute('DELETE FROM leaves WHERE id=?', (lv,))

print('核對後視同扣課')
check('請先勾選' in act('charge') and left() == 8, '沒勾選時不處理')
act('charge', key(A), key(B), key(R))
a = q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND cancelled_at IS NULL', (lid, A))
check(a['mode'] == '缺課' and a['handout'] == 1 and a['deducted'] == 2 and left() == 6, '沒報到的扣 2 堂')
check(q1('SELECT COUNT(*) n FROM attendance WHERE learner_id=? AND course_id=?', (lid, B))['n'] == 1, '有報到的不會再扣一次')
act('charge', key(A))
check(left() == 6, '重複送出不會重複扣')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%已拿講義，視同扣課%'", (lid,)) and '已拿講義，視同扣課' in body(stu.get(f'/classes/{st_id}/profile/hist')), '學員紀錄與學生扣課紀錄寫明原因')
check('已視同扣課' in page(tab='done'), '處理過的移到已處理')
act('undo', key(A))
check(left() == 8 and '講義會話</a>' in page(), '改回待核對：補回堂數')
act('waive', key(A))
check(left() == 8 and '講義會話</a>' not in page() and '不扣課</span>' in page(tab='done'), '不扣課：移出待核對、不扣堂')
act('undo', key(A))
check('講義會話</a>' in page(), '不扣課也可以改回')
amy.post(f'/admin/classes/roll/{A}', data=dict(csrf='tok-amy', action='absent', lid=lid, day=D))
check(left() == 6 and '已標缺課' in page(tab='done'), '點名單已標缺課的不再列待核對')
act('undo', key(A))
check(left() == 6, '點名單標的缺課不能從這裡取消')
with classes.Tx() as c:
    classes.cancel_check_in(c, q1('SELECT id FROM attendance WHERE learner_id=? AND course_id=? AND cancelled_at IS NULL', (lid, A))['id'])

print('權限與篩選')
with classes.Tx() as c:
    poor, pc = learner('堂數不足生')
    c.execute('UPDATE card_subjects SET used=10 WHERE card_id=? AND subject_id=?', (pc, sid['Conversation']))
    far, _fc = learner('桃園講義生', '桃園站前校')
    for x in (poor, far):
        c.execute('INSERT INTO handout_takes (learner_id, course_id, day, files, at) VALUES (?,?,?,?,?)', (x, A, D, 'h.pdf', NOW))
check('無法扣課：堂數不足' in page() and '未處理：堂數不足生' in act('charge', key(A, poor)) and not q1('SELECT 1 FROM attendance WHERE learner_id=?', (poor,)), '堂數不足的說明原因、不扣')
check('桃園講義生' in page() and '桃園講義生' not in page(branch='台北站前校') and '桃園講義生' in page(q='桃園講義'), '可依校區、姓名篩選')
_ok = classes.branch_ok
classes.branch_ok = lambda b: b != '桃園站前校'
check('桃園講義生' not in page() and act('charge', key(A, far)) and not q1('SELECT 1 FROM attendance WHERE learner_id=?', (far,)), '看不到別的校區的學員，直接送出也不扣')
classes.branch_ok = _ok
b = page(ro)
check('講義學生' in b and 'ho-one' not in b and ro.post('/admin/classes/handouts', data=dict(csrf='tok-ro', action='charge', key=key(A))).status_code == 403 and left() == 8, '唯讀人員只能看')
check(kate.get('/admin/classes/handouts').status_code == 302 and stu.get('/admin/classes/handouts').status_code == 302, '教師、學生進不來')
check('這個月沒有學員拿講義的紀錄' in page(month='2025-01'), '沒有紀錄的月份')

print('首頁提醒')
real = classes.today
last = T.replace(day=1) + timedelta(days=31)
last = last.replace(day=1) - timedelta(days=1)
classes.today = lambda: last
check([m for m, _n in classes.handout_due()] == [MON], '月底最後一天提醒本月的')
classes.today = lambda: last + timedelta(days=1)
check([m for m, _n in classes.handout_due()] == [MON] and '月講義盤點待核對' in body(amy.get('/admin/')), '下個月初提醒還沒核對的')
classes.today = real

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'有 {len(failures)} 項沒通過：\n  ' + '\n  '.join(failures))
sys.exit(1 if failures else 0)
