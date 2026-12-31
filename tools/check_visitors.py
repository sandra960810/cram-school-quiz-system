"""檢查業務專區「訪客建檔」（visitors.py，2026-12-29 使用者要求）。

用法：python tools/check_visitors.py

資料庫、帳號檔都用暫存資料夾，不會動到真的資料。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='vs_check_')
if os.path.exists('instance/quiz.db'):
    shutil.copy('instance/quiz.db', os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import classes  # noqa: E402
_real = classes.register


def _reg(a, d, deps):
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _real(a, d, deps)


classes.register = _reg

import app as site  # noqa: E402
import admin  # noqa: E402
import staff_hr  # noqa: E402
import visitors as vs  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
vs.today = lambda: date(2026, 12, 29)
app = site.app
app.config['TESTING'] = True
fails = []


def check(ok, what):
    print(('  ✓ ' if ok else '  ✗ ') + what)
    if not ok:
        fails.append(what)


def user(role, name, **kw):
    return dict(name=name, role=role, password_hash='x', active=True, version='v-' + name, must_change=False, created_at='2026-12-01', last_login='', **kw)


with open(os.path.join(tmp, 'admin.json'), 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': user('admin', 'boss', owner=True), 'amy': user('staff', 'amy', student_campuses=[]), 'ro': user('viewer', 'ro', student_campuses=[]),
                         'tea': user('teacher', 'tea'), 'hsin': user('staff', 'hsin', student_campuses=['新竹'])}}, f)
with classes.Tx() as c:
    for k in ('open', 'staff_open'):
        c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (k, '1'))


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'], s['admin'], s['admin_csrf'], s['admin_at'] = name, 'v-' + name, 'tok', time.time()
    return c


amy, ro, tea, hsin, anon = [staff(n) for n in ('amy', 'ro', 'tea', 'hsin')] + [app.test_client()]
P = '/admin/classes/visitors'
BR = {classes.campus_of(b['name']): b['name'] for b in classes.branches()}
rows = lambda: [dict(r) for r in classes.q('SELECT * FROM visitors ORDER BY id')]

J = lambda s: json.dumps(s)[1:-1]      # 錯誤訊息放在頁面的 JSON 裡


def send(cl, act='add', **kw):
    d = dict(csrf='tok', action=act, name='訪客甲', phone='0912-345-678', courses=['多益', '日文'], specialist='amy', branch=BR['台北'])
    r = cl.post(P, data=dict(d, **kw), follow_redirects=True)
    return r.status_code, r.get_data(as_text=True)


def page(cl, **kw):
    """清單表格那一段（不含篩選選單）。"""
    h = cl.get(P, query_string=kw).get_data(as_text=True)
    return h[h.index('<tbody>'):h.index('</tbody>')] if '<tbody>' in h else ''


print('建檔')
send(amy)
r = rows()[0]
check((r['name'], r['phone'], r['courses'], r['specialist'], r['branch'], r['day'], bool(r['created_by'])) == ('訪客甲', '0912345678', '多益、日文', 'amy', BR['台北'], '2026-12-29', True), '四個欄位、校區與建檔日期存好')
check(J('今日已建檔') in send(amy)[1] and len(rows()) == 1, '同一天同一人連按兩次不會多一筆')
for kw, msg in ((dict(name=' '), '請填寫姓名'), (dict(phone='123'), '電話格式不正確'), (dict(courses=[]), '請勾選詢問的課程'), (dict(courses=['亂填']), '請勾選詢問的課程'),
                (dict(specialist=''), '請填寫服務專員'), (dict(branch='火星校'), '請選擇校區')):
    h = send(amy, **dict(dict(name='填錯的人'), **kw))[1]
    check(J(msg) in h and len(rows()) == 1, msg + '：擋下並保留視窗')
send(amy, name='<b>x</b>"\'', phone='02-2345-6789', courses=['韓文'], specialist='小華')
h = page(amy)
check(len(rows()) == 2 and '<b>x</b>' not in h and '&lt;b&gt;x' in h, '市話可以填，姓名的特殊字元不會變成網頁內容')

print('搜尋、修改、刪除')
check('訪客甲' in page(amy, q='0912-345') and '0223456789' not in page(amy, q='訪客甲'), '可搜尋姓名、電話')
check('訪客甲' in page(amy, course='日文') and '訪客甲' not in page(amy, course='韓文') and '訪客甲' not in page(amy, specialist='小華'), '可篩選課程與專員')
send(amy, 'edit', id=r['id'], name='訪客乙', courses=[vs.OTHER], specialist='小華')
x = rows()[0]
check((x['name'], x['courses'], x['specialist'], x['day'], x['created_by']) == ('訪客乙', vs.OTHER, '小華', r['day'], r['created_by']), '可以修改，建檔日期與建檔人不變')

print('校區、備註、服務專員')
send(amy, 'edit', id=r['id'], name='訪客乙', branch=BR['桃園'], note='晚上再聯絡\r\n<i>想試聽</i>', courses=[vs.OTHER], specialist='自行輸入的人')
x, h = rows()[0], page(amy, q='訪客乙')
check((x['branch'], x['note'], x['specialist']) == (BR['桃園'], '晚上再聯絡\n<i>想試聽</i>', '自行輸入的人') and '&lt;i&gt;想試聽' in h and '<i>想試聽' not in h, '校區、多行備註、服務專員都能改，清單看得到')
h = amy.get(P).get_data(as_text=True)
with app.test_request_context():
    B = [b['name'] for b in classes.branches()]
    was, wc = admin.current_user, staff_hr.work_campuses
    admin.current_user, staff_hr.work_campuses = lambda: dict(username='amy'), lambda u: ['桃園']
    a = vs.my_branch(B)
    admin.current_user = lambda: dict(username='amy', campus='新竹')
    b = vs.my_branch(B)
    staff_hr.work_campuses, admin.current_user = lambda u: [], lambda: dict(username='amy')
    check((a, b, vs.my_branch(B), vs.my_branch([BR['新竹']])) == (BR['桃園'], BR['新竹'], '', BR['新竹']), '校區預設是登入者的任職校區，沒有就請他選')
    admin.current_user, staff_hr.work_campuses = was, wc
with classes.Tx() as c:      # 正式網站已有的舊紀錄：沒有備註欄
    c.execute('ALTER TABLE visitors DROP COLUMN note')
    vs.init_db(c)
    vs.init_db(c)
check(rows()[0] == dict(x, note=''), '舊紀錄補上備註欄，其他內容不變')

print('權限')
send(hsin, name='新竹訪客')
check(rows()[-1]['branch'] == BR['新竹'], '只有一個校區的帳號自動帶入校區，不能建到別校區')
check('新竹訪客' in page(hsin) and '訪客乙' not in page(hsin), '只看得到自己校區的訪客')
check(send(hsin, 'edit', id=r['id'])[0] == 404 and send(hsin, 'delete', id=r['id'])[0] == 404 and rows()[0]['name'] == '訪客乙' and not rows()[0]['deleted_at'], '不能修改、刪除別校區的')
h = ro.get(P).get_data(as_text=True)
n = len(rows())
check('訪客乙' in h and 'id="vs-new"' not in h and 'data-edit=' not in h, '唯讀人員只能看')
send(ro, name='唯讀新增')
check(len(rows()) == n, '唯讀人員送出也擋下')
check(tea.get(P).status_code == 302 and anon.get(P).status_code == 302, '教師與未登入的看不到')
check(amy.post(P, data=dict(action='add', name='無 csrf')).status_code == 400, '沒有 csrf 擋下')
check('no-store' in amy.get(P).headers['Cache-Control'], '頁面不留快取')
def side(html):
    return re.findall(r'<a class="sd-link ([^"]*)" href="(/admin/classes/(?:visitors|pplus))">([^<]*)</a>', html)


for u, cls_on in (('/admin/classes/student-numbers', ''), (P, 'on'), ('/admin/classes/pplus', 'on')):
    check(side(amy.get(u).get_data(as_text=True)) == [(cls_on, P, '訪客建檔・P+ 紀錄')], f'側邊選單合併成一項：{u}')
for who_, c in (('工作人員', amy), ('唯讀人員', ro)):
    for u, other in ((P, '/admin/classes/pplus'), ('/admin/classes/pplus', P)):
        t = re.search(r'aria-label="紀錄種類">(.*?)</nav>', c.get(u).get_data(as_text=True), re.S)
        check(t and f'href="{other}"' in t[1] and re.findall(r'href="([^"]+)" class="on" aria-current="page"', t[1]) == [u], f'{who_}可用分頁切換：{u}')
for u in (P, '/admin/classes/pplus'):
    h = amy.get(u).get_data(as_text=True)
    d = re.search(r'<dialog[^>]*id="vn-dlg".*?</dialog>', h, re.S)
    links = re.findall(r'<a href="([^"]+)"( data-here)?', d[0]) if d else []
    check(h.count('id="vn-open"') == 1 and [x[0] for x in links] == [P + '#new', '/admin/classes/pplus#new']
          and [x[0] for x in links if x[1]] == [u + '#new'] and 'window.visitNew =' in h, f'「新增」先選訪客或 P+ 紀錄：{u}')
    check('id="vn-' not in ro.get(u).get_data(as_text=True), f'唯讀人員沒有新增按鈕：{u}')
send(amy, 'delete', id=r['id'])
check('訪客乙' not in page(amy) and rows()[0]['deleted_at'], '刪除後清單不列，資料庫仍留著')
check(send(amy, 'edit', id=r['id'])[0] == 404, '已刪除的不能再修改')

h = amy.get(P).get_data(as_text=True)
m = re.search(r'<input[^>]*name="specialist"[^>]*>', h)
check(m and 'list=' not in m[0] and 'value=' not in m[0] and '<datalist' not in h, '服務專員是空白文字欄位，沒有下拉或建議名單')

shutil.rmtree(tmp, ignore_errors=True)
print('\n' + ('全部通過' if not fails else f'{len(fails)} 項沒過：' + '、'.join(fails)))
sys.exit(1 if fails else 0)
