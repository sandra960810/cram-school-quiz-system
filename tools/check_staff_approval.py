"""檢查工作人員／教師帳號的申請與開通審核（2026-12-15 使用者要求：註冊不管是學生、工作人員還是老師都要審核開通，
開通介面要簡潔、跟 AI學習系統的學生審核相似）。

用法：python tools/check_staff_approval.py

- 工作人員帳號檔（admin.json）用暫存的，不會動到真的資料
- 檢查：申請要選身分（工作人員／教師）、校區、電話；送出後是等待開通、不能登入；
  管理者在開通審核頁看得到申請資料、預設勾申請的身分；沒勾「已確認」不能核准；核准後身分正確、可以登入；
  退回會刪掉申請並記下原因；工作人員（非管理者）不能審核；後台首頁待辦有這一項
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

tmp = tempfile.mkdtemp(prefix='staff_approval_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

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
logged = []
admin.log_action = lambda action, target='': logged.append((action, target))


def user(role):
    return dict(name=role, role=role, password_hash=generate_password_hash('x' * 10), active=True,
                version='v-' + role, must_change=False, created_at='', last_login='')


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': dict(user('admin'), owner=True), 'amy': user('staff')}}, f)


def users():
    with open(admin_file, encoding='utf-8') as f:
        return json.load(f)['users']


def client_as(username):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = users()[username]['version'], username, time.time(), 'tok'
    return c


def apply(username, **kw):
    c = app.test_client()
    c.get('/admin/register')
    with c.session_transaction() as s:
        s['staff_reg_csrf'] = 'reg'
    admin._register_hits.clear()
    data = dict(csrf='reg', username=username, name=username + '老師', apply_role='teacher', campus=admin.lead_campus_names()[0],
                phone='0912-345-678', note='多益', password='pass123456', password2='pass123456')
    data.update(kw)
    return c.post('/admin/register', data=data).get_data(as_text=True)


print('申請帳號')
html = app.test_client().get('/admin/register').get_data(as_text=True)
check('name="apply_role"' in html and 'name="campus"' in html and 'name="phone"' in html, '申請頁有身分、校區、電話')
check('請選擇申請身分' in apply('nobody', apply_role=''), '沒選身分不能送出')
check('請選擇任職校區' in apply('nobody', campus=''), '沒選校區不能送出')
check('請填寫聯絡電話' in apply('nobody', phone=''), '沒填電話不能送出')
check('nobody' not in users(), '填錯的申請沒有存')
check('已送出教師帳號申請' in apply('mary'), '教師申請送出成功')
apply('tom', apply_role='staff')
u = users().get('mary', {})
check(u.get('status') == 'pending' and not u.get('active') and u.get('apply_role') == 'teacher' and u.get('phone'), '申請是等待開通、記下申請身分與電話')
c = app.test_client()
c.get('/admin/login')
r = c.post('/admin/login', data={'username': 'mary', 'password': 'pass123456', 'csrf': ''})
check('/admin/staff' not in (r.headers.get('Location') or '') and 'admin_user' not in dict(c.session_transaction().__enter__()), '還沒開通不能登入')

print('開通審核')
boss = client_as('boss')
home = boss.get('/admin/').get_data(as_text=True)
check('工作人員／教師帳號待開通' in home and '/admin/staff/review/' in home, '後台首頁待辦有人員待開通、點了直接進審核')
html = boss.get('/admin/staff').get_data(as_text=True)
check('/admin/staff/review/mary' in html and 'approve_staff' not in html, '帳號頁只列申請與「審核」按鈕，不再擠一排開通按鈕')
page = boss.get('/admin/staff/review/mary').get_data(as_text=True)
check('Mary' in page or 'mary老師' in page, '審核頁顯示申請人')
check('value="teacher" checked' in page and '申請身分' in page, '預設勾選申請的身分')
check('0912-345-678' in page and '多益' in page, '審核頁顯示電話與備註')
r = boss.post('/admin/staff/mary', data={'csrf': 'tok', 'action': 'approve', 'role': 'teacher'}, follow_redirects=True)
check(users()['mary'].get('status') == 'pending' and '請先勾選' in r.get_data(as_text=True), '沒勾「已確認」不能核准')
amy = client_as('amy')
check(amy.post('/admin/staff/mary', data={'csrf': 'tok', 'action': 'approve', 'role': 'teacher', 'confirm': '1'}).status_code in (302, 403)
      and users()['mary'].get('status') == 'pending', '工作人員（非管理者）不能審核')
check(amy.get('/admin/staff/review/mary').status_code != 200, '工作人員打不開審核頁')
r = boss.post('/admin/staff/mary', data={'csrf': 'tok', 'action': 'approve', 'role': 'teacher', 'confirm': '1'})
u = users()['mary']
check(u.get('role') == 'teacher' and u.get('active') and 'status' not in u and u.get('approved_by') == 'boss', '核准後是教師、可以使用')
check('/admin/staff/review/tom' in (r.headers.get('Location') or ''), '核准後直接跳到下一筆申請')
check(any(a == '開通為教師' and t == 'mary' for a, t in logged), '核准記操作紀錄')
r = boss.post('/admin/staff/tom', data={'csrf': 'tok', 'action': 'reject', 'reason': '非本班人員'})
check('tom' not in users() and any('非本班人員' in a for a, t in logged), '退回刪掉申請並記下原因')
check((r.headers.get('Location') or '').endswith('/admin/staff'), '沒有申請了回到帳號頁')
check(boss.get('/admin/staff/review/tom').status_code == 302, '處理過的申請再開導回帳號頁')
r = boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'make_teacher'})
check(r.status_code == 302 and users()['amy']['role'] == 'teacher', '變更為教師不會出錯')

print('擁有者切換視角')
boss = client_as('boss')
html = boss.get('/admin/').get_data(as_text=True)
check('class="sd-view"' in html, '擁有者左下角有視角切換')
check('class="sd-view"' not in client_as('mary').get('/admin/').get_data(as_text=True), '其他人沒有視角切換')
check(client_as('mary').post('/admin/view-as', data={'csrf': 'tok', 'role': 'admin'}).status_code == 403, '其他人不能切換視角')
boss.post('/admin/view-as', data={'csrf': 'tok', 'role': 'teacher'})
check(boss.get('/admin/students').status_code == 302 and boss.get('/admin/staff').status_code in (302, 403), '老師視角只能用老師的功能')
boss.post('/admin/view-as', data={'csrf': 'tok', 'role': 'staff'})
check(boss.get('/admin/students').status_code == 200 and boss.get('/admin/staff').status_code == 403, '工作人員視角可以審核學生、不能管理帳號')
boss.post('/admin/view-as', data={'csrf': 'tok', 'role': 'admin'})
check(boss.get('/admin/staff').status_code == 200, '切回管理者恢復全部功能')
check(users()['boss']['role'] == 'admin', '切換視角不會改到帳號本身的身分')

print('刪除與復原帳號')
act = lambda who, name, a: who.post(f'/admin/staff/{name}', data={'csrf': 'tok', 'action': a}, follow_redirects=True).get_data(as_text=True)
mary = client_as('mary')
check(mary.post('/admin/staff/boss', data={'csrf': 'tok', 'action': 'delete'}).status_code in (302, 403) and 'boss' in users(), '不是管理者不能刪除帳號')
check('不得刪除本人' in act(boss, 'boss', 'delete') and 'boss' in users(), '不能刪除自己')
before = users()['mary']
html = act(boss, 'mary', 'delete')
check('mary' not in users() and '已刪除的帳號（1）' in html and any(a == '刪除帳號' and t == 'mary' for a, t in logged), '刪除後不在帳號清單、列在已刪除、記操作紀錄')
check(mary.get('/admin/').status_code == 302, '被刪除的帳號立即登出')
act(boss, 'amy', 'make_staff')
check('mary' in admin.deleted_users(), '之後修改別的帳號，已刪除的資料仍保留')
r = boss.post('/admin/staff', data=dict(csrf='tok', username='mary', name='別人', role='staff', password='abcd123456'))
check('mary' not in users(), '已刪除的帳號名稱不能給別人用（避免接到原本的打卡資料）')
html = act(boss, 'mary', 'undelete')
check(users()['mary']['password_hash'] == before['password_hash'] and not users()['mary']['active'] and 'deleted_at' not in users()['mary']
      and not admin.deleted_users() and '已刪除的帳號' not in html, '復原後資料照舊，先為停用狀態')

print()
if failures:
    print(f'有 {len(failures)} 項失敗：')
    for f in failures:
        print('  - ' + f)
    sys.exit(1)
print('全部通過')
