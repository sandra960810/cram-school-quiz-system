"""檢查登入的「輸錯鎖定」不會因為同一個網路（同一個對外 IP）一起被鎖，以及走錯入口時的提示。

用法：python tools/check_login_lock.py

2026-12 員工反映登不進 AI學習系統：網站搬到雲端後，補習班裡所有電腦對外是同一個 IP，
以前輸錯次數只看 IP，一個人輸錯 5 次（學生 8 次）全部人一起被鎖 10 分鐘。現在改成看「IP＋帳號」，
同一個 IP 另外有比較寬的上限擋大量亂猜。
- 資料庫複製到暫存資料夾、工作人員帳號檔也用暫存的，不會動到真的資料
全部通過會印出「全部通過」。
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='login_lock_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import admin  # noqa: E402
import accounts  # noqa: E402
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
admin.log_action = lambda action, target='': None


def user(role):
    return dict(name=role, role=role, password_hash=generate_password_hash('good-pass-1'), active=True,
                version='v-' + role, must_change=False, created_at='', last_login='')


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': user('admin'), 'amy': user('staff'), 'bob': user('staff')}}, f)

OFFICE = {'Cf-Connecting-Ip': '203.0.113.7'}


def staff_login(c, name, pw):
    return c.post('/admin/login', data={'username': name, 'password': pw}, headers=OFFICE)


print('工作人員後台')
admin._fails.clear()
with app.test_client() as c:
    for _ in range(6):
        r = staff_login(c, 'amy', 'wrong')
    check('輸入錯誤次數過多' in r.get_data(as_text=True), 'amy 連續輸錯會被鎖')
with app.test_client() as c:
    r = staff_login(c, 'bob', 'good-pass-1')
    check(r.status_code == 302, '同一個辦公室網路的 bob 照樣登得進去（不會被 amy 連累）')
with app.test_client() as c:
    r = staff_login(c, 'amy', 'good-pass-1')
    check(r.status_code != 302, 'amy 自己還是被鎖著')
admin._fails.clear()
with app.test_client() as c:
    names = ['n%d' % i for i in range(admin.MAX_IP_FAILS)]
    for n in names:
        staff_login(c, n, 'wrong')
    r = staff_login(c, 'boss', 'good-pass-1')
    check(r.status_code != 302, f'同一個 IP 亂猜 {admin.MAX_IP_FAILS} 個帳號後整個 IP 才被鎖')
admin._fails.clear()
with app.test_client() as c:
    r = staff_login(c, 'amy@example.com', 'x')
    body = r.get_data(as_text=True)
    check('學生登入' in body and not admin._fails, '工作人員頁打電子郵件：提示學生改去學生登入頁、不算輸錯')

print('學生登入')
with app.test_client() as c:
    c.get('/login')
    def stu_login(account, pw):
        with c.session_transaction() as s:
            t = s.get('form_csrf', '')
        return c.post('/login', data={'account': account, 'password': pw, 'csrf': t}, headers=OFFICE)
    accounts._fails.clear()
    for _ in range(accounts.MAX_FAILS):
        r = stu_login('someone-a@example.com', 'wrong')
    check('輸入錯誤次數過多' in r.get_data(as_text=True), '學生 A 連續輸錯會被鎖')
    r = stu_login('someone-b@example.com', 'wrong')
    check('電子郵件或密碼不正確' in r.get_data(as_text=True), '同一間教室的學生 B 不會被 A 連累（只顯示密碼不對）')
    accounts._fails.clear()
    r = stu_login('amy', 'whatever')
    body = r.get_data(as_text=True)
    check('工作人員帳號' in body and '/admin/login' in body, '學生登入頁打工作人員帳號：提示改用工作人員登入並給連結')
    check(not accounts._fails, '走錯入口不算輸錯')
    r = stu_login('S12345', 'whatever')
    check('學號已無法登入' in r.get_data(as_text=True), '打學號照舊提示改用電子郵件')

r = app.test_client().get('/login')
check('type="email" name="account"' not in r.get_data(as_text=True), '登入欄不再用 type=email（瀏覽器會直接擋下沒有 @ 的帳號、什麼說明都沒有）')

shutil.rmtree(tmp, ignore_errors=True)
print()
if failures:
    print('有 %d 項沒通過' % len(failures))
    sys.exit(1)
print('全部通過')
