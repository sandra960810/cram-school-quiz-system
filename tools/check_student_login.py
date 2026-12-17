"""檢查學生用電子郵件登入（accounts.py，2026-12 起不能再用學號登入）。

用法：python tools/check_student_login.py

- 先把 instance/quiz.db 複製到暫存資料夾，整個檢查都在複本上跑，不會動到真的學生資料
- 檢查：忘記密碼自己收信重設（寄信換成假的，不會真的寄）、電子郵件（不分大小寫）可以登入、學號不能登入且有提示、密碼錯誤、同信箱多筆舊資料、
  註冊時電子郵件必填且不能重複、後台「沒有電子郵件／重複」的提醒與名單、工作人員後台登入不受影響
- 最後印出真實資料庫裡沒有電子郵件、電子郵件重複的學生人數（只讀，不改）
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

tmp = tempfile.mkdtemp(prefix='login_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

accounts.MIN_FILL_SECONDS = 0   # 註冊防機器人的等待秒數，測試時不用等

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True

# 真實資料庫（複本）裡的狀況：先算，後面加測試資料前
with app.app_context():
    missing, dupes = accounts.email_problems()
    real_missing = [(s.id, s.name, s.status) for s in missing]
    real_dupes = {e: [(s.id, s.name, s.status) for s in v] for e, v in dupes.items()}


def csrf_of(client, path):
    html = client.get(path).get_data(as_text=True)
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    return m.group(1) if m else ''


def login(client, account, password):
    token = csrf_of(client, '/login')
    return client.post('/login', data={'csrf': token, 'account': account, 'password': password})


tag = secrets.token_hex(3)
EMAIL = f'login.{tag}@example.com'
with app.app_context():
    st = Student(token=secrets.token_urlsafe(24), name='測試登入', student_no=f'T{tag}', email=EMAIL,
                 phone='0912345678', campus='台北', courses='["toeic"]',
                 password_hash=generate_password_hash('secret123'), status='active', access='{}')
    # 同一個信箱的舊資料（退回的申請，密碼不同）
    old = Student(token=secrets.token_urlsafe(24), name='舊申請', student_no=f'O{tag}', email=EMAIL.upper(),
                  phone='0912345678', campus='台北', courses='["toeic"]',
                  password_hash=generate_password_hash('oldpass99'), status='rejected')
    # 沒有電子郵件的舊學生（有密碼）
    noem = Student(token=secrets.token_urlsafe(24), name='沒信箱', student_no=f'N{tag}', email='',
                   phone='0912345678', campus='台北', courses='["toeic"]',
                   password_hash=generate_password_hash('secret123'), status='active')
    db.session.add_all([st, old, noem])
    db.session.commit()
    sid, noem_id = st.id, noem.id

print('登入頁')
c = app.test_client()
html = c.get('/login').get_data(as_text=True)
check('name="account"' in html and 'inputmode="email"' in html and '電子郵件' in html,
      '登入欄位是電子郵件（type=text＋email 鍵盤，工作人員走錯入口才看得到提示）')
check('學號或電子郵件' not in html, '登入頁不再寫「學號或電子郵件」')

print('電子郵件登入')
r = login(c, EMAIL, 'secret123')
check(r.status_code == 302 and '/login' not in r.headers.get('Location', ''), '電子郵件＋正確密碼可以登入')
with c.session_transaction() as s:
    check(s.get('student_id') == sid, '登入的是正確的學生')
c = app.test_client()
r = login(c, '  ' + EMAIL.upper() + ' ', 'secret123')
with c.session_transaction() as s:
    check(s.get('student_id') == sid, '大寫、前後空白也能登入')
c = app.test_client()
r = login(c, EMAIL, 'oldpass99')
with c.session_transaction() as s:
    check(s.get('student_id') not in (sid,), '同信箱的退回申請：舊密碼不會登入到已開通的帳號')

print('學號不能登入')
accounts._fails.clear()
c = app.test_client()
r = login(c, f'T{tag}', 'secret123')
body = r.get_data(as_text=True)
with c.session_transaction() as s:
    check(not s.get('student_id'), '用學號＋正確密碼不能登入')
check('請改以註冊時填寫的電子郵件登入' in body, '打學號時提示改用電子郵件')
check(not accounts._fails, '打學號不算輸錯次數')

print('密碼錯誤')
c = app.test_client()
r = login(c, EMAIL, 'wrong-pass')
check('電子郵件或密碼不正確' in r.get_data(as_text=True), '密碼錯顯示「電子郵件或密碼不對」')
accounts._fails.clear()

print('註冊：電子郵件必填、不能重複')
c = app.test_client()
base = dict(student_no=f'R{tag}', name='新同學', phone='0911222333', campus='台北', courses='toeic',
            password='abcdef1', password2='abcdef1')
token = csrf_of(c, '/register')
r = c.post('/register', data=dict(base, csrf=token, email=''))
check('電子郵件格式不正確' in r.get_data(as_text=True), '沒填電子郵件擋下來')
r = c.post('/register', data=dict(base, csrf=token, email=EMAIL.upper()))
check('此電子郵件已註冊' in r.get_data(as_text=True), '和別人一樣的電子郵件（不分大小寫）擋下來')
check('日後亦以此電子郵件登入' in c.get('/register').get_data(as_text=True), '註冊頁提醒之後用電子郵件登入')
new_email = f'new.{tag}@example.com'
r = c.post('/register', data=dict(base, csrf=token, email=new_email))
check(r.status_code == 302, '新的電子郵件可以註冊')
c = app.test_client()
login(c, new_email, 'abcdef1')
with c.session_transaction() as s:
    check(bool(s.get('student_id')), '剛註冊的學生用電子郵件登入（看到等待開通）')

print('後台提醒與名單')
FAKE = {'username': 'checker', 'name': '檢查', 'role': 'staff', 'active': True, 'version': 'v1'}
orig = admin._load_users
admin._load_users = lambda: {'checker': dict(FAKE)}
try:
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v1', 'checker', time.time(), 'x'
    html = c.get('/admin/students?tab=active').get_data(as_text=True)
    check('尚無電子郵件，無法登入' in html, '學生列表上方提醒沒有電子郵件的人數')
    check('無電子郵件，無法登入' in html, '沒信箱的學生列上有標示')
    html = c.get('/admin/students?tab=fix').get_data(as_text=True)
    check('沒信箱' in html and '測試登入' not in html, '「補上」名單只列有問題的學生')
    html = c.get(f'/admin/students/{noem_id}').get_data(as_text=True)
    check('學生以此登入' in html, '審核頁電子郵件欄說明是登入用')

    print('工作人員後台登入頁不受影響')
    html = app.test_client().get('/admin/login').get_data(as_text=True)
    check('name="username"' in html, '後台登入頁照樣是帳號密碼')
finally:
    admin._load_users = orig

print('忘記密碼：自己收信重設')
import lead_mail  # noqa: E402
sent_mail = []
orig_cfg, orig_send, orig_log = lead_mail.load_config, lead_mail.send, lead_mail.log
lead_mail.log = lambda msg: None   # 不寫進正式的 instance/mail_log.txt
lead_mail.load_config = lambda: {'user': 'x@example.com', 'password': 'x'}
lead_mail.send = lambda cfg, to, subject, body: sent_mail.append((to, subject, body))
orig_thread = accounts.threading.Thread


class NowThread:
    def __init__(self, target, args=(), daemon=None):
        self.t, self.a = target, args

    def start(self):
        self.t(*self.a)


accounts.threading.Thread = NowThread
try:
    c = app.test_client()
    html = c.get('/login').get_data(as_text=True)
    check('忘記密碼？' in html and '請洽櫃台' not in html, '登入頁有「忘記密碼？」、拿掉「請洽櫃台」')
    token = csrf_of(c, '/forgot')
    r = c.post('/forgot', data={'csrf': token, 'email': EMAIL.upper()})
    check('重設密碼信件已寄出' in r.get_data(as_text=True), '填電子郵件後顯示已寄出')
    check(len(sent_mail) == 1 and sent_mail[0][0] == [EMAIL], '重設信寄到學生自己的信箱')
    link = re.search(r'(http\S+/reset/\S+)', sent_mail[0][2]).group(1) if sent_mail else ''
    path = '/reset/' + link.split('/reset/', 1)[1] if link else '/reset/x'
    r = c.post('/forgot', data={'csrf': token, 'email': 'nobody.' + tag + '@example.com'})
    check('重設密碼信件已寄出' in r.get_data(as_text=True) and len(sent_mail) == 1,
          '沒註冊的信箱：顯示一樣的訊息但不寄信（查不出誰有註冊）')
    c2 = app.test_client()
    html = c2.get(path).get_data(as_text=True)
    check('設定新密碼' in html and EMAIL in html, '點信裡的連結看到設新密碼頁')
    token2 = csrf_of(c2, path)
    r = c2.post(path, data={'csrf': token2, 'password': 'newpass77', 'password2': 'newpass77'})
    check(r.status_code == 302, '設好新密碼')
    c3 = app.test_client()
    login(c3, EMAIL, 'newpass77')
    with c3.session_transaction() as s:
        check(s.get('student_id') == sid, '用新密碼可以登入')
    accounts._fails.clear()
    c3 = app.test_client()
    login(c3, EMAIL, 'secret123')
    with c3.session_transaction() as s:
        check(not s.get('student_id'), '舊密碼不能登入')
    accounts._fails.clear()
    check('已使用或已失效' in app.test_client().get(path).get_data(as_text=True), '同一個連結用過就失效')
    check('不正確' in app.test_client().get('/reset/abc').get_data(as_text=True), '亂打的連結不能用')
    # 補習班建立、尚未設定密碼的帳號（櫃台建檔、舊系統移植）：登入提示用忘記密碼，收信設定後可登入
    PH = f'placeholder.{tag}@example.com'
    with app.app_context():
        ph = Student(token=secrets.token_urlsafe(24), name='移植學員', student_no=f'P{tag}', email=PH,
                     phone='0912345678', campus='台北', courses='["toeic"]', status='pending')
        db.session.add(ph)
        db.session.commit()
        ph_id = ph.id
    accounts._fails.clear()
    r = login(app.test_client(), PH, 'whatever1')
    check('尚未設定密碼' in r.get_data(as_text=True) and '忘記密碼' in r.get_data(as_text=True),
          '尚未設定密碼的帳號登入時提示以「忘記密碼」收信設定')
    n0 = len(sent_mail)
    c5 = app.test_client()
    t5 = csrf_of(c5, '/forgot')
    c5.post('/forgot', data={'csrf': t5, 'email': PH})
    check(len(sent_mail) == n0 + 1 and sent_mail[-1][0] == [PH], '尚未設定密碼的帳號也寄得出設定密碼信')
    link = re.search(r'(http\S+/reset/\S+)', sent_mail[-1][2]).group(1) if len(sent_mail) > n0 else ''
    p5 = '/reset/' + link.split('/reset/', 1)[1] if link else '/reset/x'
    c6 = app.test_client()
    t6 = csrf_of(c6, p5)
    r = c6.post(p5, data={'csrf': t6, 'password': 'firstpw88', 'password2': 'firstpw88'})
    check(r.status_code == 302, '收信後設定密碼')
    accounts._fails.clear()
    c7 = app.test_client()
    login(c7, PH, 'firstpw88')
    with c7.session_transaction() as s:
        check(s.get('student_id') == ph_id, '設定好的密碼可以登入（帳號狀態照舊，未開通前看到審核狀態）')
    lead_mail.load_config = lambda: None
    c4 = app.test_client()
    t4 = csrf_of(c4, '/forgot')
    r = c4.post('/forgot', data={'csrf': t4, 'email': EMAIL})
    check('請洽櫃台' in r.get_data(as_text=True), '還沒設定寄件帳號時請學生洽櫃台')
finally:
    lead_mail.load_config, lead_mail.send, lead_mail.log = orig_cfg, orig_send, orig_log
    accounts.threading.Thread = orig_thread

print()
print(f'真實資料庫：有密碼卻沒有電子郵件的學生 {len(real_missing)} 位')
for row in real_missing:
    print('   ', row)
print(f'真實資料庫：電子郵件重複 {len(real_dupes)} 組')
for e, rows in real_dupes.items():
    print('   ', e, rows)

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'失敗 {len(failures)} 項：' + '；'.join(failures))
sys.exit(1 if failures else 0)
