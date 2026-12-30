"""檢查防機器人驗證（bot_check.py）：沒通過的不能登入、註冊、寄重設密碼信，也不算輸錯密碼；同一題不能重複使用。

用法：python tools/check_bot_check.py
資料庫複製到暫存資料夾、工作人員帳號檔也用暫存的，不會動到真的資料。全部通過會印出「全部通過」。
"""
import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='bot_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
import bot_check  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

app, failures = site.app, []
app.config.update(TESTING=True, BOT_CHECK=True)
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
with open(admin._admin_file(), 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': dict(name='boss', role='admin', password_hash=generate_password_hash('good-pass-1'), active=True,
                                      version='v', must_change=False, created_at='', last_login='')}}, f)


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


def answer(c, right=True):
    q = c.get('/bot-check').get_json()
    s = next(i for i in range(10 ** 8) if bot_check.solved(q['n'], i) == right)
    return f"{q['token']}~{s}"


def text(r):
    return r.get_data(as_text=True)


c = app.test_client()
print('頁面')
for path in ('/login', '/register', '/forgot', '/admin/login', '/admin/register'):
    check('name="bot_check"' in text(c.get(path)), f'{path} 有「我不是機器人」')
check(c.get('/bot-check').headers['Cache-Control'] == 'no-store', '題目不快取')

print('工作人員登入')
login = dict(username='boss', password='good-pass-1')
for i in range(admin.MAX_FAILS + 2):
    r = c.post('/admin/login', data=dict(login, password='wrong'))
check(bot_check.MESSAGE in text(r) and not admin._fails, '沒勾選：擋下、不算輸錯密碼')
check(bot_check.MESSAGE in text(c.post('/admin/login', data=login)), '密碼正確但沒勾選也不能登入')
check(bot_check.MESSAGE in text(c.post('/admin/login', data=dict(login, bot_check=answer(c, False)))), '算錯的答案擋下')
for bad in ('x', '~', 'abc~1', '~1', 'abc~²', 'a~' + '9' * 40):
    check(bot_check.MESSAGE in text(c.post('/admin/login', data=dict(login, bot_check=bad))), f'亂填擋下：{bad[:8]}')
a = answer(c)
r = c.post('/admin/login', data=dict(login, bot_check=a))
check(r.status_code == 302 and '/admin/login' not in r.headers['Location'], '勾選後可以登入')
c2 = app.test_client()
check(bot_check.MESSAGE in text(c2.post('/admin/login', data=dict(login, bot_check=a))), '同一個答案不能用第二次')
a, old = answer(c2), bot_check.MAX_AGE
bot_check.MAX_AGE = -1
check(bot_check.MESSAGE in text(c2.post('/admin/login', data=dict(login, bot_check=a))), '過期的答案擋下')
bot_check.MAX_AGE = old

print('學生端與申請帳號')
s = app.test_client()
tok = re.search(r'name="csrf" value="(\w+)"', text(s.get('/login'))).group(1)
bad_login = dict(csrf=tok, account='nobody@example.com', password='x')
check(bot_check.MESSAGE in text(s.post('/login', data=bad_login)) and not accounts._fails, '學生登入沒勾選：擋下、不算輸錯')
check('電子郵件或密碼不正確' in text(s.post('/login', data=dict(bad_login, bot_check=answer(s)))), '勾選後才比對密碼')
check(bot_check.MESSAGE in text(s.post('/forgot', data=dict(csrf=tok, email='nobody@example.com'))), '忘記密碼沒勾選擋下')
s.get('/register')
with s.session_transaction() as ses:
    ses['reg_at'] = 1
check(bot_check.MESSAGE in text(s.post('/register', data=dict(csrf=tok, name='王小明'))), '註冊沒勾選擋下')
t = re.search(r'name="csrf" value="(\w+)"', text(s.get('/admin/register'))).group(1)
check(bot_check.MESSAGE in text(s.post('/admin/register', data=dict(csrf=t, username='amy'))), '申請工作人員帳號沒勾選擋下')

shutil.rmtree(tmp, ignore_errors=True)
print('\n' + (f'有 {len(failures)} 項沒通過' if failures else '全部通過'))
sys.exit(1 if failures else 0)
