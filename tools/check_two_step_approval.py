"""檢查學生帳號「校區開通、管理者事後檢查」與諮詢表單校區必填（2026-12 使用者要求）。

用法：python tools/check_two_step_approval.py

- 資料庫、工作人員帳號檔（admin.json）、諮詢名單（leads.db）都用暫存的，不會動到真的資料
- 校區工作人員設定好按「開通」→ 學生馬上可以用（status=active），同時列入「待檢查」（check_state=todo）；
  管理者看得到報名方案和開通內容的核對表，按「檢查無誤」結案；開錯可以「請校區修正」（學生仍可使用），
  校區改好存檔後回到待檢查。工作人員不能標檢查無誤；以前等核准（review）的申請啟動時改成已開通、待檢查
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

import classes  # noqa: E402
_real_register = classes.register


def _register(app, db, deps):     # 在 app 匯入時就把排課選課的資料庫換到暫存資料夾
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _real_register(app, db, deps)


classes.register = _register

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
                         'vera': user('viewer', '唯讀Vera'),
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
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v-' + {'boss': 'admin', 'vera': 'viewer'}.get(username, 'staff'), username, time.time(), 'tok'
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

print('校區工作人員開通')
html = amy.get(f'/admin/students/{sid}').get_data(as_text=True)
check('value="submit"' in html and '核准' not in html, '待校區設定的申請有「開通」按鈕，不再提到核准')
check('value="checked"' not in html, '還沒開通時沒有「檢查無誤」')
check(boss.post(f'/admin/students/{sid}', data=form('checked')).status_code == 403 and student().status == 'pending',
      '還沒開通的申請不能標檢查無誤')
import accounts  # noqa: E402
lg = app.test_client()
with app.app_context():
    pw = accounts.pw_tag(db.session.get(Student, sid))
with lg.session_transaction() as ss:
    ss['student_id'], ss['student_pw'] = sid, pw
r = lg.get(f'/dashboard/{sid}')
check(r.status_code in (302, 303) and 'status' in r.headers.get('Location', ''), '開通前學生不能用（導到帳號狀態頁）')
check('申請已送出' in lg.get('/account/status').get_data(as_text=True), '帳號狀態頁顯示申請已送出')
r = amy.post(f'/admin/students/{sid}', data=form('submit'))
s = student()
check(r.status_code == 302 and s.status == 'active' and s.approved_at is not None, '校區按「開通」後直接變成已開通')
check(s.check_state == 'todo', '同時列入待檢查')
check(s.staff_ok_at is not None and 'amy' in (s.staff_ok_by or ''), '記下是誰、什麼時候開通')
check(any('校區開通學生' in a for a, _t in logged), '寫進操作紀錄')
check(lg.get(f'/dashboard/{sid}').status_code == 200, '學生馬上可以進選擇考試頁')
check(lg.get(f'/dashboard/{sid}/toeic').status_code == 200 and lg.get(f'/vocab-quiz/{sid}').status_code == 200,
      '還沒檢查前 AI學習系統的功能就能用')

print('列表分頁')
html = boss.get('/admin/students?tab=review').get_data(as_text=True)
check('兩階段檢查' in html and '待檢查' in html and '待管理者核准' not in html, '「待檢查」分頁列出這位學生')
check('兩階段檢查' in amy.get('/admin/students?tab=active').get_data(as_text=True), '「已開通」分頁也有')
check('兩階段檢查' not in amy.get('/admin/students?tab=pending').get_data(as_text=True), '不再出現在「待校區設定」')
check('學生開通待檢查' in boss.get('/admin/').get_data(as_text=True), '管理者的後台首頁提醒待檢查')
check('學生開通待檢查' not in amy.get('/admin/').get_data(as_text=True), '工作人員首頁不顯示待檢查（不是他們要做的）')


print('只有管理者看得到待檢查')
PAGES = ('/admin/students?tab=review', '/admin/students?tab=active', '/admin/classes/approvals?tab=review', '/admin/classes/learners',
         f'/admin/students/{sid}', '/admin/')
WORDS = ('待檢查', '管理者檢查', '檢查無誤')
classes.set_staff_open(True)
for who_, c in (('工作人員', amy), ('唯讀人員', client_as('vera'))):
    for u in PAGES:
        r = c.get(u)
        h = r.get_data(as_text=True)
        check(r.status_code == 200 and not any(w in h for w in WORDS), f'{who_}開 {u.replace(str(sid), "學生")} 看不到待檢查')
    check('兩階段檢查' not in c.get('/admin/students?tab=review').get_data(as_text=True)
          and '兩階段檢查' not in c.get('/admin/classes/approvals?tab=review').get_data(as_text=True), f'{who_}直接輸入網址也看不到名單')
h = boss.get('/admin/classes/approvals?tab=review').get_data(as_text=True)
check('兩階段檢查' in h and '待檢查' in h, '管理者在學員審核開通看得到待檢查名單')
check('待檢查' in boss.get('/admin/classes/learners').get_data(as_text=True), '管理者在學員列表看得到待檢查件數')

print('管理者檢查')
html = amy.get(f'/admin/students/{sid}').get_data(as_text=True)
check('value="checked"' not in html and '核對報名方案' not in html, '工作人員看不到「檢查無誤」按鈕')
check(amy.post(f'/admin/students/{sid}', data=form('checked')).status_code == 403 and student().check_state == 'todo',
      '工作人員直接送「檢查無誤」被擋下（403）')
html = boss.get(f'/admin/students/{sid}').get_data(as_text=True)
check('核對報名方案' in html and '學生報名的方案' in html and '多益全方位' in html, '管理者看到學生報名的方案')
check('校區設定的開通內容' in html and '與報名相符' in html and '2027-06-30' in html, '並列出校區設定的開通內容與日期')
check('value="checked"' in html and 'value="ask_fix"' in html, '有「檢查無誤」與「請校區修正」按鈕')

print('方案不符的提醒與請校區修正')
boss.post(f'/admin/students/{sid}', data=form('save', toeic__on='', ielts__on='1', ielts__opt__learn='1'))
check(student().check_state == 'todo', '管理者只存修改：仍在待檢查')
html = boss.get(f'/admin/students/{sid}').get_data(as_text=True)
check('學生報名了 <b>多益</b>，但未開通' in html, '報名多益卻沒開多益：顯示提醒')
check('開通了學生未報名的 <b>雅思</b>' in html, '開了沒報名的雅思：顯示提醒')
check(amy.post(f'/admin/students/{sid}', data=form('ask_fix')).status_code == 403, '工作人員不能用「請校區修正」')
boss.post(f'/admin/students/{sid}', data=form('ask_fix', back_reason='報名的是多益'))
s = student()
check(s.status == 'active' and s.check_state == 'fix' and '報名的是多益' in (s.staff_note or ''), '請校區修正：學生仍是已開通、原因寫進備註')
check(lg.get(f'/dashboard/{sid}').status_code == 200, '等待修正時學生照樣可以用')
check('學生開通待校區修正' in amy.get('/admin/').get_data(as_text=True), '工作人員的後台首頁提醒待修正')
h = amy.get('/admin/classes/approvals?tab=review').get_data(as_text=True)
check('兩階段檢查' in h and '待校區修正' in h and '待檢查' not in h, '退給校區修正的，工作人員在「待校區修正」看得到')
check('請修正開通內容' in amy.get(f'/admin/students/{sid}').get_data(as_text=True), '審核頁提醒工作人員修正')
amy.post(f'/admin/students/{sid}', data=form('save'))
check(student().check_state == 'todo', '校區修正存檔後回到待檢查')
check('兩階段檢查' not in amy.get('/admin/classes/approvals?tab=review').get_data(as_text=True), '修正後工作人員就看不到了')
boss.post(f'/admin/students/{sid}', data=form('checked'))
s = student()
check(s.status == 'active' and s.check_state == 'ok' and 'boss' in (s.checked_by or ''), '管理者按「檢查無誤」：結案並記下是誰')
check(any('檢查無誤' in a for a, _t in logged), '檢查寫進操作紀錄')
check(f'/admin/students/{sid}"' not in boss.get('/admin/students?tab=review').get_data(as_text=True), '檢查完不再出現在「待檢查」')
amy.post(f'/admin/students/{sid}', data=form('save'))
check(student().check_state == 'ok', '檢查完之後的一般修改不會重新列入')

h = amy.get(f'/admin/students/{sid}').get_data(as_text=True)
check('檢查無誤' not in h, '檢查完之後工作人員的審核頁也不顯示檢查紀錄')
check('檢查無誤' in boss.get(f'/admin/students/{sid}').get_data(as_text=True), '管理者看得到檢查紀錄')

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
