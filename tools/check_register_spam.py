"""檢查擋機器人註冊（accounts.py，2026-12 使用者反映常有亂碼名字、Gmail 插點的怪註冊）。

用法：python tools/check_register_spam.py

- 先把 instance/quiz.db 複製到暫存資料夾，整個檢查都在複本上跑，不會動到真的學生資料
- 檢查：隱藏欄位、太快送出被擋（假裝成功、不存資料）；亂碼名字／學號、Gmail 插很多點擋下並說明；
  Gmail 加點、加 +xxx 算同一個信箱；真實學生（中文名字、一般信箱、有一兩個點的 Gmail）照樣能註冊；
  後台「等待審核」標出疑似垃圾註冊、一次刪除、勾選刪除，已開通的學生刪不掉；唯讀人員不能刪
全部通過會印出「全部通過」，有錯會列出哪一項失敗。
"""
import os
import re
import secrets
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='spam_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True
admin.log_action = lambda *a, **k: None   # 不寫進正式的操作紀錄
tag = secrets.token_hex(3)

print('判斷規則')
sr = accounts.spam_reasons
check(sr('vuMICvDbJRlxDCJvKiaaQ', 'ggEJSicyBSszEFKIJcXik', 'imu.t.al.a.n338@gmail.com') ==
      ['名字是亂碼', '學號是亂碼', 'Gmail 中間插了很多點'], '截圖裡的垃圾註冊三項都抓到')
check(sr('ijgPExRtpbjMepZiGkr', 'HLLoLurUepTpjGhVDyJS', 'f.amu.m.u.n.od.o0.7@gmail.com') != [], '第三筆也抓到')
for name, no, mail in [('王小明', 'A12345', 'wang.xm@gmail.com'), ('陳 Amy', '1130021', 'amy.chen.tw@gmail.com'),
                       ('Kevin Lin', 'TLC2024001', 'kevin@yahoo.com.tw'), ('McDonald', 'S001', 'a.b@hotmail.com'),
                       ('JohnSmith', 'abc123', 'j.o.h.n.s@example.com')]:
    check(sr(name, no, mail) == [], f'真實學生不會被誤判：{name} {mail}')
check(accounts.canonical_email('F.Amu.M+x@GoogleMail.com') == 'famum@gmail.com', 'Gmail 去點、去 +xxx 比對')
check(accounts.canonical_email('a.b@yahoo.com') == 'a.b@yahoo.com', '其他信箱不動')


def csrf_of(client, path):
    html = client.get(path).get_data(as_text=True)
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    return m.group(1) if m else ''


def count():
    with app.app_context():
        return Student.query.count()


base = dict(student_no=f'R{tag}', name='林小華', phone='0911222333', campus='台北', courses='toeic',
            password='abcdef1', password2='abcdef1', email=f'lin.{tag}@gmail.com')

print('註冊頁擋機器人')
c = app.test_client()
token = csrf_of(c, '/register')
check('name="website"' in c.get('/register').get_data(as_text=True), '註冊頁有隱藏欄位')
n0 = count()
r = c.post('/register', data=dict(base, csrf=token))
check(r.status_code == 200 and '申請已送出' in r.get_data(as_text=True) and count() == n0,
      '打開頁面馬上送出：假裝成功、不存資料')
accounts.MIN_FILL_SECONDS = 0
r = c.post('/register', data=dict(base, csrf=token, website='http://x'))
check('申請已送出' in r.get_data(as_text=True) and count() == n0, '隱藏欄位有填：假裝成功、不存資料')
r = c.post('/register', data=dict(base, csrf=token, name='cszYwwMaKpHFoulKbujfG'))
check('資料看起來不像真的' in r.get_data(as_text=True) and count() == n0, '亂碼名字擋下並說明')
r = c.post('/register', data=dict(base, csrf=token, email=f'q.t.{tag}.sv.1owe@gmail.com'))
check('資料看起來不像真的' in r.get_data(as_text=True) and count() == n0, 'Gmail 插很多點擋下並說明')
r = c.post('/register', data=dict(base, csrf=token))
check(r.status_code == 302 and count() == n0 + 1, '真實學生（中文名字、一個點的 Gmail）可以註冊')

c = app.test_client()
token = csrf_of(c, '/register')
r = c.post('/register', data=dict(base, csrf=token, student_no=f'X{tag}', email=f'l.in{tag}+abc@gmail.com'))
check('這個電子郵件已經註冊過了' in r.get_data(as_text=True), 'Gmail 換點、加 +abc 算重複')

print('同一個網路一小時的申請上限')
accounts._reg_hits.clear()
accounts._reg_hits['127.0.0.1'] = [time.time()] * accounts.REG_PER_IP
r = c.post('/register', data=dict(base, csrf=token, student_no=f'Y{tag}', email=f'y{tag}@example.com'))
check('一小時內的申請太多了' in r.get_data(as_text=True), '超過上限擋下')
accounts._reg_hits.clear()

print('後台刪除垃圾註冊')
with app.app_context():
    junk = [Student(token=secrets.token_urlsafe(24), name=n, student_no=no, email=m, phone='0912345678',
                    campus='台北', courses='["toeic"]', password_hash='x', status='pending')
            for n, no, m in [('vuMICvDbJRlxDCJvKiaaQ', 'ggEJSicyBSszEFKIJcXik', f'imu.t.al.a.n{tag}@gmail.com'),
                             ('cszYwwMaKpHFoulKbujfG', 'mjQpTljQDzrWniyxdfZkmbR', f'qt6.6sv.1owe.ns.{tag}@gmail.com')]]
    real = Student(token=secrets.token_urlsafe(24), name='等審核真人', student_no=f'P{tag}', email=f'p{tag}@example.com',
                   phone='0912345678', campus='台北', courses='["toeic"]', password_hash='x', status='pending')
    act = Student(token=secrets.token_urlsafe(24), name='已開通的人', student_no=f'A{tag}', email=f'a{tag}@example.com',
                  phone='0912345678', campus='台北', courses='["toeic"]', password_hash='x', status='active')
    db.session.add_all(junk + [real, act])
    db.session.commit()
    junk_ids, real_id, act_id = [j.id for j in junk], real.id, act.id

FAKE = {'username': 'checker', 'name': '檢查', 'role': 'staff', 'active': True, 'version': 'v1'}
orig = admin._load_users
try:
    admin._load_users = lambda: {'checker': dict(FAKE, role='viewer')}
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v1', 'checker', time.time(), 'x'
    html = c.get('/admin/students?tab=pending').get_data(as_text=True)
    check('一次刪除' not in html, '唯讀人員看不到刪除按鈕')
    c.post('/admin/students/purge', data={'csrf': 'x', 'mode': 'spam'})
    with app.app_context():
        check(all(db.session.get(Student, i) for i in junk_ids), '唯讀人員送不了刪除')

    admin._load_users = lambda: {'checker': dict(FAKE)}
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v1', 'checker', time.time(), 'x'
    html = c.get('/admin/students?tab=pending').get_data(as_text=True)
    open('/tmp/out.html','w').write(html)
    check('疑似垃圾註冊' in html and '一次刪除這' in html, '等待審核標出疑似垃圾註冊、有一次刪除按鈕')
    r = c.post('/admin/students/purge', data={'csrf': 'x', 'mode': 'spam'})
    with app.app_context():
        check(r.status_code == 302 and not any(db.session.get(Student, i) for i in junk_ids), '一次刪除疑似垃圾註冊')
        check(db.session.get(Student, real_id) is not None, '正常的等待審核沒被刪')
    c.post('/admin/students/purge', data={'csrf': 'x', 'ids': [str(real_id), str(act_id)]})
    with app.app_context():
        check(db.session.get(Student, real_id) is None, '勾選的等待審核申請刪掉')
        check(db.session.get(Student, act_id) is not None, '已開通的學生勾了也刪不掉')
finally:
    admin._load_users = orig

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'有 {len(failures)} 項失敗：\n- ' + '\n- '.join(failures))
sys.exit(1 if failures else 0)
