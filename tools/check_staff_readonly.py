"""檢查「唯讀人員」身分（2026-12 使用者要求：只能瀏覽學生資料，不能開通任何權限）。

用法：python tools/check_staff_readonly.py

- 資料庫複製到暫存資料夾、工作人員帳號檔（admin.json）也用暫存的，不會動到真的資料
- 檢查：唯讀人員看得到學生列表與學生資料、不能開通／修改／停用學生（直接送表單也被伺服器擋下）、
  看不到諮詢名單（管理者可另外開放，開了也只能看）、不能進工作人員帳號管理、預覽學生畫面時不能替學生送出資料；
  管理者可以把申請開通成唯讀人員、把現有帳號改成唯讀或改回來
全部通過會印出「全部通過」，有錯會列出哪一項失敗。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='readonly_check_')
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


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True

# 帳號檔與操作紀錄都改用暫存的
admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
logged = []
admin.log_action = lambda action, target='': logged.append((action, target))


def user(role, **kw):
    return dict(name=role, role=role, password_hash=generate_password_hash('x' * 10), active=True,
                version='v-' + role, must_change=False, created_at='', last_login='', **kw)


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': user('admin'), 'amy': user('staff'), 'ro': user('viewer'),
                         'newbie': dict(user('staff'), status='pending', active=False)}}, f)

with app.app_context():
    tag = str(int(time.time()))
    st = Student(name='唯讀檢查', student_no='RO' + tag, token='ro' + tag, email=f'ro{tag}@example.com', status='pending',
                 password_hash=generate_password_hash('abcdef1'))
    db.session.add(st)
    db.session.commit()
    sid = st.id


def client_as(username):
    c = app.test_client()
    with c.session_transaction() as s:
        with open(admin_file, encoding='utf-8') as f:
            version = json.load(f)['users'][username]['version']   # 改身分後 version 會換，照檔案裡的
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = version, username, time.time(), 'tok'
    return c


def student_status():
    with app.app_context():
        return db.session.get(Student, sid).status


def role_of(name):
    with open(admin_file, encoding='utf-8') as f:
        return json.load(f)['users'].get(name, {}).get('role')


print('唯讀人員：可以瀏覽')
ro = client_as('ro')
r = ro.get('/admin/students?tab=pending')
html = r.get_data(as_text=True)
check(r.status_code == 200 and '唯讀檢查' in html, '看得到學生列表')
check('唯讀人員' in html and '查看' in html, '頁面上方提示是唯讀帳號、按鈕寫「查看」')
check('官網諮詢名單' not in html and '工作人員帳號' not in html, '選單沒有諮詢名單與帳號管理')
r = ro.get(f'/admin/students/{sid}')
html = r.get_data(as_text=True)
check(r.status_code == 200 and f'ro{tag}@example.com' in html, '看得到學生資料')
check('<fieldset disabled' in html and 'value="approve"' not in html, '學生資料欄位鎖住、沒有開通按鈕')

print('唯讀人員：伺服器擋下所有修改')
for action in ('approve', 'save', 'reject', 'disable'):
    r = ro.post(f'/admin/students/{sid}', data={'csrf': 'tok', 'action': action, 'name': '改名',
                                                 'staff_note': 'x', 'toeic_on': '1'})
    check(r.status_code == 403 and student_status() == 'pending', f'直接送出「{action}」被擋（403），學生沒變')
check(ro.get('/admin/leads').status_code == 403, '諮詢名單頁 403')
check(ro.get('/admin/leads.csv').status_code == 403, '諮詢名單 CSV 403')
check(ro.post('/admin/leads/1', data={'csrf': 'tok', 'status': 'done'}).status_code == 403, '改諮詢名單 403')
check(ro.get('/admin/staff').status_code == 403, '帳號管理頁 403')
check(ro.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'disable'}).status_code == 403
      and role_of('amy') == 'staff', '停用別人帳號 403')
check(ro.post('/admin/staff/ro', data={'csrf': 'tok', 'action': 'make_admin'}).status_code == 403
      and role_of('ro') == 'viewer', '不能把自己升成管理者')
check(ro.get('/admin/password').status_code == 200, '自己的改密碼頁照樣能用')

print('唯讀人員：預覽學生畫面不能替學生送資料')
with app.app_context():
    active = Student.query.filter(Student.status == 'active').first()
    if not active:
        active = Student(name='已開通', student_no='A' + tag, token='a' + tag, email=f'a{tag}@example.com', status='active',
                         password_hash=generate_password_hash('abcdef1'))
        db.session.add(active)
        db.session.commit()
    aid = active.id
r = ro.post('/api/update_progress', json={'student_id': aid, 'vocab_id': 1, 'status': 'familiar'})
check(r.status_code == 403 and '唯讀' in (r.get_json() or {}).get('error', ''), '標熟／不熟的 API 被擋（403）')
r = ro.post('/api/favorite', json={'student_id': aid, 'vocab_id': 1})
check(r.status_code == 403, '收藏的 API 被擋（403）')
r = ro.get(f'/dashboard/{aid}')
check(r.status_code in (200, 302) and r.status_code != 403, '預覽學生畫面（GET）可以看')

print('一般工作人員不受影響')
amy = client_as('amy')
check(amy.get('/admin/leads').status_code == 200, '工作人員照樣看諮詢名單')
r = amy.post(f'/admin/students/{sid}', data={'csrf': 'tok', 'action': 'reject'})
check(r.status_code == 302 and student_status() == 'rejected', '工作人員照樣能退回學生')
r = amy.post('/api/update_progress', json={'student_id': aid, 'vocab_id': 999999999, 'status': 'familiar'})
check(r.status_code == 400, '工作人員預覽時送 API 不會被唯讀規則擋（回 400 是因為資料不對）')

print('管理者設定唯讀身分')
boss = client_as('boss')
html = boss.get('/admin/staff').get_data(as_text=True)
check('/admin/staff/review/newbie' in html and '變更為唯讀人員' in html, '帳號頁有申請的「審核」與「改成唯讀」')
check('value="viewer"' in boss.get('/admin/staff/review/newbie').get_data(as_text=True), '開通審核頁可以選唯讀人員')
check('<option value="viewer"' in html, '直接新增帳號可以選唯讀人員')
boss.post('/admin/staff/newbie', data={'csrf': 'tok', 'action': 'approve', 'role': 'viewer', 'confirm': '1'})
check(role_of('newbie') == 'viewer', '申請開通成唯讀人員')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'make_viewer'})
check(role_of('amy') == 'viewer', '現有工作人員改成唯讀')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'make_staff'})
check(role_of('amy') == 'staff', '唯讀改回工作人員')
r = boss.post('/admin/staff/boss', data={'csrf': 'tok', 'action': 'make_viewer'}, follow_redirects=True)
check(role_of('boss') == 'admin' and '不得停用或降級本人帳號' in r.get_data(as_text=True), '管理者不能把自己降成唯讀')
html = boss.get('/admin/staff').get_data(as_text=True)
check(re.search(r'tag viewer">唯讀人員', html) is not None, '帳號列表標示「唯讀人員」')

print('官網諮詢名單權限另外開（管理者設定）')
check('開放諮詢名單' in html and '不可查看諮詢名單' in html, '帳號頁有「開放諮詢名單」開關與標示')
boss.post('/admin/staff/ro', data={'csrf': 'tok', 'action': 'leads_on'})
ro = client_as('ro')
r = ro.get('/admin/leads')
page = r.get_data(as_text=True)
check(r.status_code == 200 and 'lead_update' not in page and 'name="staff_note"' not in page,
      '唯讀人員開了權限後看得到名單，但沒有修改表單')
check(ro.get('/admin/leads.csv').status_code == 200, '唯讀人員開了權限可以下載 CSV')
check(ro.post('/admin/leads/1', data={'csrf': 'tok', 'status': 'done'}).status_code == 403, '唯讀人員照樣不能改名單')
check('官網諮詢名單' in ro.get('/admin/students').get_data(as_text=True), '唯讀人員選單出現諮詢名單')
check(role_of('ro') == 'viewer', '開權限不會改到身分')
boss.post('/admin/staff/ro', data={'csrf': 'tok', 'action': 'leads_off'})
check(ro.get('/admin/leads').status_code == 403, '關掉後唯讀人員又看不到')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_off'})
amy = client_as('amy')
check(amy.get('/admin/leads').status_code == 403 and amy.get('/admin/leads.csv').status_code == 403
      and amy.post('/admin/leads/1', data={'csrf': 'tok', 'status': 'done'}).status_code == 403,
      '工作人員也能被關掉諮詢名單（看、下載、修改都不行）')
check(amy.post(f'/admin/students/{sid}', data={'csrf': 'tok', 'action': 'reopen'}).status_code == 302,
      '關掉名單不影響工作人員審核學生')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_on'})
check(amy.get('/admin/leads').status_code == 200, '工作人員重新開放後看得到')
r = boss.post('/admin/staff/boss', data={'csrf': 'tok', 'action': 'leads_off'}, follow_redirects=True)
check('擁有者固定可查看諮詢名單' in r.get_data(as_text=True) and boss.get('/admin/leads').status_code == 200,
      '擁有者關不掉自己的諮詢名單')

print('管理者的諮詢名單權限也能設定')
with open(admin_file, encoding='utf-8') as f:
    data = json.load(f)
data['users']['boss2'] = user('admin')
with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump(data, f)
boss2 = client_as('boss2')
check(boss2.get('/admin/leads').status_code == 200, '管理者沒設定過時預設看得到')
boss.post('/admin/staff/boss2', data={'csrf': 'tok', 'action': 'leads_off'})
check(boss2.get('/admin/leads').status_code == 403 and boss2.get('/admin/leads.csv').status_code == 403,
      '另一位管理者可以關掉管理者的諮詢名單')
check(role_of('boss2') == 'admin' and boss2.get('/admin/staff').status_code == 200, '關掉名單不影響管理者管帳號')
check('官網諮詢名單' not in boss2.get('/admin/students').get_data(as_text=True), '關掉後選單沒有諮詢名單')
boss.post('/admin/staff/boss2', data={'csrf': 'tok', 'action': 'leads_on'})
check(boss2.get('/admin/leads').status_code == 200, '重新開放後看得到')
html = boss.get('/admin/staff').get_data(as_text=True)
check(html.count('可查看諮詢名單') >= 2, '管理者帳號也標示能不能看諮詢名單')

print('只有擁有者能設定諮詢名單（2026-12 使用者要求「只有我能設置」）')
check(admin.owner_of(json.load(open(admin_file, encoding='utf-8'))['users']) == 'boss', '最早建立的管理者是擁有者')
check('擁有者' in html, '帳號頁標示擁有者')
html2 = boss2.get('/admin/staff').get_data(as_text=True)
check('開放諮詢名單' not in html2 and '關閉諮詢名單' not in html2, '其他管理者看不到開放／關閉諮詢名單按鈕')
boss2.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_off'})
check(amy.get('/admin/leads').status_code == 200, '其他管理者直接送表單也關不掉別人的名單（伺服器擋）')
boss2.post('/admin/staff/boss2', data={'csrf': 'tok', 'action': 'leads_on'})
for act in ('disable', 'make_staff', 'make_viewer'):
    boss2.post('/admin/staff/boss', data={'csrf': 'tok', 'action': act})
boss2.post('/admin/staff/boss', data={'csrf': 'tok', 'action': 'reset', 'password': 'newpass1234'})
d = json.load(open(admin_file, encoding='utf-8'))['users']['boss']
check(d['role'] == 'admin' and d['active'] and not d.get('must_change'), '其他管理者不能停用、降級、重設擁有者的密碼')
check('擁有者帳號僅限本人管理' in html2, '其他管理者看到擁有者那列沒有操作按鈕')
boss.post('/admin/staff/boss2', data={'csrf': 'tok', 'action': 'leads_off'})
check(boss2.get('/admin/leads').status_code == 403, '擁有者照樣能關掉其他管理者的名單')
check(boss.get('/admin/leads').status_code == 200, '擁有者一定看得到名單')

print('諮詢名單限定校區')
import school_site
with app.app_context():
    with school_site.conn() as c_:
        ids = {}
        for nm, camp in (('新竹甲', '新竹'), ('台北乙', '台北'), ('沒選丙', '')):
            ids[nm] = c_.execute("INSERT INTO leads (created_at, name, phone, campus, status, consent) VALUES ('2026-12-09 10:00', ?, '0912000000', ?, 'new', 1)",
                                 (nm, camp)).lastrowid
check(amy.get('/admin/leads').status_code == 200 and '台北乙' in amy.get('/admin/leads?status=all').get_data(as_text=True), '沒限定校區時全部看得到')
boss2.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_scope', 'campus': ['新竹']})
check(not json.load(open(admin_file, encoding='utf-8'))['users']['amy'].get('leads_campuses'), '其他管理者不能設定別人看哪些校區')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_scope', 'campus': ['新竹', '火星']})
check(json.load(open(admin_file, encoding='utf-8'))['users']['amy'].get('leads_campuses') == ['新竹'], '擁有者設定只看新竹（亂填的校區不收）')
h_ = amy.get('/admin/leads?status=all').get_data(as_text=True)
check('新竹甲' in h_ and '台北乙' not in h_ and '沒選丙' not in h_ and '僅可查看 新竹' in h_, '只看得到新竹的名單（沒選校區的也看不到）')
csv_ = amy.get('/admin/leads.csv').get_data(as_text=True)
check('新竹甲' in csv_ and '台北乙' not in csv_, '下載的 CSV 也只有新竹')
check(amy.post(f"/admin/leads/{ids['台北乙']}", data={'csrf': 'tok', 'status': 'done'}).status_code == 404, '不能改別的校區的名單')
check(amy.post(f"/admin/leads/{ids['新竹甲']}", data={'csrf': 'tok', 'status': 'done'}).status_code == 302, '可以改自己校區的名單')
h_ = boss.get('/admin/leads?status=all').get_data(as_text=True)
check('台北乙' in h_ and '沒選丙' in h_, '擁有者照樣全部看得到')
check('僅限新竹' in boss.get('/admin/staff').get_data(as_text=True), '帳號管理頁標出只看新竹')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'leads_scope'})
check('台北乙' in amy.get('/admin/leads?status=all').get_data(as_text=True), '都不勾＝恢復全部校區')

# 改身分不把對方登出（建檔填到一半被改身分，按確認跳回登入頁），但新身分馬上生效；重設密碼、停用才登出
r0 = role_of('amy')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'make_viewer' if r0 != 'viewer' else 'make_staff'})
check(amy.get('/admin/students').status_code == 200, '被改身分後不用重新登入')
check(role_of('amy') != r0, '新身分馬上生效')
# 修改名稱：只改顯示的名字，登入帳號不變、不登出
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'rename', 'name': '  Amy   E. '})
check(json.load(open(admin_file, encoding='utf-8'))['users']['amy']['name'] == 'Amy E.', '管理者可以修改帳號的顯示名稱')
check(amy.get('/admin/students').status_code == 200, '被改名稱後不用重新登入')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'rename', 'name': '   '})
check(json.load(open(admin_file, encoding='utf-8'))['users']['amy']['name'] == 'Amy E.', '名稱不能改成空白')
boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'reset', 'password': 'newpass123'})
check(amy.get('/admin/students').status_code == 302, '被重設密碼後要重新登入')

data = json.load(open(admin_file, encoding='utf-8'))
data['users']['boss2']['owner'] = True
json.dump(data, open(admin_file, 'w', encoding='utf-8'))
check(admin.owner_of(data['users']) == 'boss2', '帳號有 owner 標記時以標記為準')

print('諮詢名單權限管理者 FELICITY（2026-12-21 使用者要求「FELICITY 也要可以更改各校區工作人員可以看諮詢名單的地區跟權限」）')
data = json.load(open(admin_file, encoding='utf-8'))
data['users']['felicity E.'] = user('staff')
data['users']['bella'] = user('staff', campus='新竹')
json.dump(data, open(admin_file, 'w', encoding='utf-8'))
fel, bella, owner2 = client_as('felicity E.'), client_as('bella'), client_as('boss2')
users_now = lambda: json.load(open(admin_file, encoding='utf-8'))['users']
check(admin.can_manage_leads(dict(users_now()['felicity E.'], username='felicity E.')), '改名後的 felicity E. 預設是諮詢名單權限管理者')
h_ = fel.get('/admin/staff').get_data(as_text=True)
check(fel.get('/admin/staff').status_code == 200 and '設定諮詢名單' in h_, 'FELICITY（工作人員身分）可開人員管理頁')
check('直接新增帳號' not in h_ and 'value="reset"' not in h_ and 'value="disable"' not in h_ and 'value="make_admin"' not in h_, 'FELICITY 只看到諮詢名單的設定，看不到其他帳號管理')
check('諮詢名單權限' in fel.get('/admin/students').get_data(as_text=True), '側邊選單有「諮詢名單權限」')
side = lambda c, u: c.get(u).get_data(as_text=True).split('<aside', 1)[1].split('</aside>', 1)[0]
h_ = side(owner2, '/admin/leads')
check(h_.index('打卡區') < h_.index('工作人員帳號') < h_.index('業務專區') < h_.index('官網諮詢名單') and '官網資訊' not in h_ and '學員系統' not in h_.replace('AI學習系統', ''),
      '側邊選單：工作人員帳號在打卡區、諮詢名單在業務專區')
check('工作人員帳號' not in side(fel, '/admin/students'), '不是管理者的打卡區沒有「工作人員帳號」')
check(fel.get('/admin/leads').status_code == 200 and '台北乙' in fel.get('/admin/leads?status=all').get_data(as_text=True), 'FELICITY 自己看得到全部校區的名單')
fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'leads_scope', 'campus': ['新竹']})
check(users_now()['bella'].get('leads_campuses') == ['新竹'], 'FELICITY 可設定工作人員只看新竹')
h_ = bella.get('/admin/leads?status=all').get_data(as_text=True)
check('新竹甲' in h_ and '台北乙' not in h_, '設定後 bella 只看得到新竹')
fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'leads_scope'})
check('leads_campuses' not in users_now()['bella'], 'FELICITY 可改回全部校區')
fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'leads_off'})
check(bella.get('/admin/leads').status_code == 403, 'FELICITY 可關閉工作人員的諮詢名單')
fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'leads_on'})
check(bella.get('/admin/leads').status_code == 200, 'FELICITY 可重新開放')
check(fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'disable'}).status_code == 403
      and fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'reset', 'password': 'zzzzzzzz12'}).status_code == 403
      and fel.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'make_admin'}).status_code == 403
      and users_now()['bella']['active'] and users_now()['bella']['role'] == 'staff', '非管理者的 FELICITY 不能停用、重設密碼、改身分')
check(fel.post('/admin/staff', data={'csrf': 'tok', 'username': 'hack', 'name': 'x', 'password': 'zzzzzzzz12'}).status_code == 403
      and 'hack' not in users_now(), 'FELICITY 不能新增帳號')
fel.post('/admin/staff/boss2', data={'csrf': 'tok', 'action': 'leads_scope', 'campus': ['新竹']})
check(not users_now()['boss2'].get('leads_campuses'), 'FELICITY 不能限定擁有者')
fel.post('/admin/staff/felicity E.', data={'csrf': 'tok', 'action': 'leads_admin_off'})
check(admin.can_manage_leads(dict(users_now()['felicity E.'], username='felicity E.')), 'FELICITY 不能自己取消／指定管理者身分')
check(bella.get('/admin/staff').status_code == 403, '一般工作人員照樣不能進人員管理頁')
owner2.post('/admin/staff/felicity E.', data={'csrf': 'tok', 'action': 'leads_scope', 'campus': ['新竹']})
check(not users_now()['felicity E.'].get('leads_campuses'), '諮詢名單權限管理者固定看全部校區（不能被限定）')
owner2.post('/admin/staff/felicity E.', data={'csrf': 'tok', 'action': 'leads_admin_off'})
check(fel.get('/admin/staff').status_code == 403, '擁有者可取消 FELICITY 的諮詢名單權限管理者身分')
owner2.post('/admin/staff/bella', data={'csrf': 'tok', 'action': 'leads_admin_on'})
check(client_as('bella').get('/admin/staff').status_code == 200, '擁有者也可指定別人為諮詢名單權限管理者')

shutil.rmtree(tmp, ignore_errors=True)
print()
if failures:
    print(f'有 {len(failures)} 項失敗：')
    for f in failures:
        print('  - ' + f)
    sys.exit(1)
print('全部通過')
