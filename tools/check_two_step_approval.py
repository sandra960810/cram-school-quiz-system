"""檢查學生帳號「兩階段核准」與諮詢表單校區必填（2026-12 使用者要求）。

用法：python tools/check_two_step_approval.py

- 資料庫、工作人員帳號檔（admin.json）、諮詢名單（leads.db）都用暫存的，不會動到真的資料
- 兩階段核准：①校區工作人員設定好開通內容 →「送交管理者核准」（status=review），學生仍不能用
  ②管理者看得到學生報名的方案和開通內容的核對表，沒勾「已核對」不能核准；勾了才變 active；
  工作人員不能自己核准、未經校區設定的申請管理者也不能直接核准；管理者可以退回校區重新設定
- 諮詢表單（首頁、/contact）沒選校區送不出去，選了才存進名單；迷你模考解鎖也一樣
全部通過會印出「全部通過」，有錯會列出哪一項失敗。
"""
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='two_step_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import admin  # noqa: E402
import school_site  # noqa: E402
import lead_mail  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True

admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
logged = []
admin.log_action = lambda action, target='': logged.append((action, target))
school_site.db_path = lambda: os.path.join(tmp, 'leads.db')
lead_mail.notify_lead = lambda *a, **k: None      # 不寄信


def user(role, name):
    return dict(name=name, role=role, password_hash=generate_password_hash('x' * 10), active=True,
                version='v-' + role, must_change=False, created_at='', last_login='')


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': dict(user('admin', '主管'), owner=True), 'amy': user('staff', '桃園Amy'),
                         'bella': dict(user('staff', '新竹Bella'), campus='新竹')}}, f)

with app.app_context():
    tag = str(int(time.time()))
    st = Student(name='兩階段檢查', student_no='TS' + tag, token='ts' + tag, email=f'ts{tag}@example.com',
                 phone='0912345678', campus='桃園', courses=json.dumps(['toeic']), status='pending',
                 password_hash=generate_password_hash('abcdef1'))
    db.session.add(st)
    db.session.commit()
    sid = st.id


def client_as(username):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v-' + ('admin' if username == 'boss' else 'staff'), username, time.time(), 'tok'
        s['admin_csrf'] = 'tok'
    return c


def student():
    with app.app_context():
        s = db.session.get(Student, sid)
        db.session.expunge(s)
        return s


def form(action, **extra):
    d = {'csrf': 'tok', 'action': action, 'student_no': 'TS' + tag, 'name': '兩階段檢查', 'email': f'ts{tag}@example.com',
         'phone': '0912345678', 'campus': '桃園', 'courses': 'toeic',
         'toeic__on': '1', 'toeic__opt__learn': '1', 'toeic__opt__vocab_quiz': '1', 'toeic__course_end': '2027-06-30'}
    d.update(extra)
    return d


amy, boss = client_as('amy'), client_as('boss')

print('第一階段：校區工作人員設定')
html = amy.get(f'/admin/students/{sid}').get_data(as_text=True)
check('value="submit"' in html and '送交管理者核准' in html, '待校區設定的申請有「設定完成，送交管理者核准」按鈕')
check('value="approve"' not in html, '這時沒有直接開通的按鈕')
r = amy.post(f'/admin/students/{sid}', data=form('approve'))
check(r.status_code == 403 and student().status == 'pending', '工作人員直接送「核准」被擋下（403）')
r = boss.post(f'/admin/students/{sid}', data=form('approve', plan_checked='1'))
check(student().status == 'pending' and '須先由校區工作人員完成開通設定' in r.get_data(as_text=True),
      '管理者也不能跳過校區設定直接核准')
r = amy.post(f'/admin/students/{sid}', data=form('submit'))
s = student()
check(r.status_code == 302 and s.status == 'review', '送交後狀態變成「待管理者核准」')
check(s.staff_ok_at is not None and 'amy' in (s.staff_ok_by or ''), '記下是誰、什麼時候送出')
check(any('送交管理者核准' in a for a, _t in logged), '寫進操作紀錄')
import accounts  # noqa: E402
lg = app.test_client()
with app.app_context():
    pw = accounts.pw_tag(db.session.get(Student, sid))
with lg.session_transaction() as ss:
    ss['student_id'], ss['student_pw'] = sid, pw
r = lg.get(f'/dashboard/{sid}')
check(r.status_code in (302, 303) and 'status' in r.headers.get('Location', ''), '學生這時還不能用（導到帳號狀態頁）')
html = lg.get('/account/status').get_data(as_text=True)
check('等待核准' in html, '學生的帳號狀態頁顯示「校區已完成設定，等待核准」')

print('列表分頁')
html = amy.get('/admin/students?tab=review').get_data(as_text=True)
check('兩階段檢查' in html and '待管理者核准' in html, '「待管理者核准」分頁列出這位學生')
html = amy.get('/admin/students?tab=pending').get_data(as_text=True)
check('兩階段檢查' not in html, '不再出現在「待校區設定」')
html = amy.get('/admin/').get_data(as_text=True)
check('學生待管理者核准' in html, '後台首頁顯示待管理者核准人數')

print('第二階段：管理者核對方案')
html = amy.get(f'/admin/students/{sid}').get_data(as_text=True)
check('value="approve"' not in html and '已送交管理者核准' in html, '工作人員看不到核准按鈕')
html = boss.get(f'/admin/students/{sid}').get_data(as_text=True)
check('核對報名方案' in html and '學生報名的方案' in html and '多益全方位' in html, '管理者看到學生報名的方案')
check('校區設定的開通內容' in html and '與報名相符' in html and '2027-06-30' in html, '並列出校區設定的開通內容與日期')
check('name="plan_checked"' in html and 'value="approve"' in html, '有「已核對」勾選與核准按鈕')
r = boss.post(f'/admin/students/{sid}', data=form('approve'))
check(student().status == 'review' and '請先核對學生報名的方案' in r.get_data(as_text=True), '沒勾「已核對」不能核准')

print('方案不符的提醒與退回')
r = boss.post(f'/admin/students/{sid}', data=form('save', toeic__on='', ielts__on='1', ielts__opt__learn='1'))
html = boss.get(f'/admin/students/{sid}').get_data(as_text=True)
check('學生報名了 <b>多益</b>，但未開通' in html, '報名多益卻沒開多益：顯示提醒')
check('開通了學生未報名的 <b>雅思</b>' in html, '開了沒報名的雅思：顯示提醒')
r = boss.post(f'/admin/students/{sid}', data=form('send_back', back_reason='報名的是多益'))
s = student()
check(s.status == 'pending' and '報名的是多益' in (s.staff_note or ''), '管理者退回校區：回到待校區設定、原因寫進備註')
r = amy.post(f'/admin/students/{sid}', data=form('send_back'))
check(r.status_code == 403, '工作人員不能用「退回校區」')
amy.post(f'/admin/students/{sid}', data=form('submit'))
check(student().status == 'review', '校區重新設定後再送出')
r = boss.post(f'/admin/students/{sid}', data=form('approve', plan_checked='1'))
s = student()
check(s.status == 'active' and s.approved_at is not None, '勾「已核對」後核准：學生開通')
check(any('核准開通' in a for a, _t in logged), '核准寫進操作紀錄')
r = lg.get(f'/dashboard/{sid}')
check(r.status_code == 200, '學生可以進選擇考試頁')

print('諮詢表單：校區必填')


def contact_post(campus):
    c = app.test_client()
    with c.session_transaction() as ss:
        ss['site_csrf'] = 'sc'
    school_site._hits.clear()
    return c.post('/contact', data={'csrf': 'sc', 'name': '校區檢查' + campus, 'phone': '0912345678', 'courses': 'toeic',
                                    'campus': campus, 'consent': 'yes', 'source': '首頁表單'})


def lead_count():
    with school_site.conn() as c:
        return c.execute("SELECT COUNT(*) FROM leads WHERE name LIKE '校區檢查%'").fetchone()[0]


home = app.test_client().get('/').get_data(as_text=True)
check('name="campus" required' in home and '還不確定' not in home, '首頁表單的校區欄是必填、沒有「還不確定」')
page = app.test_client().get('/contact').get_data(as_text=True)
check('name="campus" required' in page and '還不確定' not in page, '諮詢頁的校區欄是必填')
before = lead_count()
r = contact_post('')
check(r.status_code == 200 and '請選擇想上課的校區' in r.get_data(as_text=True) and lead_count() == before, '沒選校區：送不出去、顯示提醒')
r = contact_post('火星')
check(lead_count() == before, '亂填校區也送不出去')
campus = school_site.info()['campuses'][0]['name']
r = contact_post(campus)
check(r.status_code == 302 and lead_count() == before + 1, f'選了校區（{campus}）才存進名單')

print('各校區工作人員只看得到該校區的學生')
bella = client_as('bella')
h = bella.get('/admin/students?tab=pending&q=TS' + tag).get_data(as_text=True)
check('兩階段檢查' not in h and '僅顯示新竹校區' in h, '新竹的工作人員在審核開通列表看不到桃園的學生')
check(bella.get(f'/admin/students/{sid}').status_code == 404, '新竹的工作人員打開桃園學生的審核頁回 404')
check(bella.get(f'/dashboard/{sid}').status_code in (302, 403), '新竹的工作人員不能預覽桃園學生的畫面')
check('兩階段檢查' in client_as('amy').get('/admin/students?tab=active&q=TS' + tag).get_data(as_text=True)
      or '兩階段檢查' in client_as('amy').get('/admin/students?tab=pending&q=TS' + tag).get_data(as_text=True)
      or '兩階段檢查' in client_as('amy').get('/admin/students?tab=review&q=TS' + tag).get_data(as_text=True),
      '沒填任職校區的工作人員照舊看得到全部校區')
boss = client_as('boss')
boss.post('/admin/staff/bella', data=dict(csrf='tok', action='student_scope', campus=''))
check(admin._load_users()['bella'].get('student_campuses') == [], '管理者可以把新竹的工作人員改成可看全部校區')
check(bella.get(f'/admin/students/{sid}').status_code == 200, '改成全部校區後看得到桃園的學生')
boss.post('/admin/staff/bella', data=dict(csrf='tok', action='student_scope', campus='桃園'))
check(admin._load_users()['bella'].get('student_campuses') == ['桃園'] and bella.get(f'/admin/students/{sid}').status_code == 200,
      '管理者可以指定只看桃園')
check(boss.get(f'/admin/students/{sid}').status_code == 200, '管理者看得到全部校區')

import school_mock  # noqa: E402
with app.test_request_context():
    _v, errs = school_mock.validate_unlock({'name': 'a', 'phone': '0912345678', 'email': 'a@b.co', 'consent': 'yes', 'campus': ''})
    check(any('校區' in e for e in errs), '迷你模考解鎖沒選校區也不行')
    _v, errs = school_mock.validate_unlock({'name': 'a', 'phone': '0912345678', 'email': 'a@b.co', 'consent': 'yes', 'campus': campus})
    check(not errs, '迷你模考解鎖選了校區就可以')

shutil.rmtree(tmp, ignore_errors=True)
print()
if failures:
    print(f'有 {len(failures)} 項失敗：')
    for f in failures:
        print('  - ' + f)
    sys.exit(1)
print('全部通過')
