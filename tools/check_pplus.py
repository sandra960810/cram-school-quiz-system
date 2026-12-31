"""檢查業務專區「P+ 紀錄」（pplus.py，2026-12-29 使用者要求）。

用法：python tools/check_pplus.py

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
tmp = tempfile.mkdtemp(prefix='pp_check_')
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
import pplus as pp  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
pp.today = lambda: date(2026, 12, 29)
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
                         'tea': user('teacher', 'tea'), 'hsin': user('staff', 'hsin', student_campuses=['新竹']),
                         'tpe': user('staff', 'tpe', student_campuses=['台北']), 'tao': user('staff', 'tao', student_campuses=['桃園'])}}, f)
with classes.Tx() as c:
    for k in ('open', 'staff_open'):
        c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (k, '1'))


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'], s['admin'], s['admin_csrf'], s['admin_at'] = name, 'v-' + name, 'tok', time.time()
    return c


amy, ro, tea, hsin, anon = [staff(n) for n in ('amy', 'ro', 'tea', 'hsin')] + [app.test_client()]
P = '/admin/classes/pplus'
BR = {classes.campus_of(b['name']): b['name'] for b in classes.branches()}
with classes.Tx() as c:
    add = lambda name, no, phone, br, status='active': c.execute('INSERT INTO learners (student_no, name, phone, branch, status) VALUES (?,?,?,?,?)', (no, name, phone, br, status)).lastrowid
    A, H = add('學員甲', 'A21311512001', '0912345678', BR['台北']), add('學員新竹', 'E21311512002', '0922000111', BR['新竹'])
    N, X, D = add('內湖舊生', 'B21311001003', '0933000222', BR['台北']), add('<b>x</b>', 'A21311512004', '', BR['台北']), add('示範', 'DEMO9', '', BR['台北'], 'demo')
rows = lambda: [dict(r) for r in classes.q('SELECT * FROM pplus_records ORDER BY id')]
J = lambda s: json.dumps(s)[1:-1]      # 錯誤訊息放在頁面的 JSON 裡


def send(cl, act='add', **kw):
    d = dict(csrf='tok', action=act, learner_id=A, courses=['多益', '日文'], specialist='amy', branch=BR['台北'], note='')
    r = cl.post(P, data=dict(d, **kw), follow_redirects=True)
    return r.status_code, r.get_data(as_text=True)


def page(cl, **kw):
    """清單表格那一段（不含篩選選單）。"""
    h = cl.get(P, query_string=kw).get_data(as_text=True)
    return h[h.index('<tbody>'):h.index('</tbody>')] if '<tbody>' in h else ''


find = lambda cl, s: [x['name'] for x in cl.get(P + '/find', query_string={'q': s}).get_json()]

print('選學員')
got = amy.get(P + '/find', query_string={'q': '學員甲'}).get_json()
check(got == [dict(id=A, name='學員甲', student_no='A21311512001', phone='0912345678', branch=BR['台北'], campus=BR['台北'])], '搜尋後帶出姓名、學號、電話、校區')
check(find(amy, 'a21311512001') == ['學員甲'] and find(amy, '0912-345') == ['學員甲'] and find(amy, '') == [] and find(amy, '示範') == [], '學號、電話也找得到，示範學員不列')
check(find(hsin, '學員') == ['學員新竹'] and find(hsin, '內湖') == ['內湖舊生'], '只找得到自己校區的學員，內湖舊生每個校區都看得到')

print('新增')
send(amy)
r = rows()[0]
check((r['learner_id'], r['courses'], r['specialist'], r['day'], bool(r['created_by'])) == (A, '多益、日文', 'amy', '2026-12-29', True), '學員、課程、專員與日期存好')
check(J('今日已有相同的紀錄') in send(amy)[1] and len(rows()) == 1, '連按兩次不會多一筆')
for kw, msg in ((dict(learner_id=''), '請先搜尋並選擇學員'), (dict(learner_id=99999), '請先搜尋並選擇學員'), (dict(learner_id=D), '請先搜尋並選擇學員'),
                (dict(courses=['亂填']), '請勾選詢問的課程'), (dict(specialist=''), '請填寫服務專員'), (dict(branch=''), '請選擇校區'), (dict(branch='火星校'), '請選擇校區')):
    check(J(msg) in send(amy, **dict(dict(courses=['韓文']), **kw))[1] and len(rows()) == 1, msg + '：擋下並保留視窗')
send(amy, learner_id=X, courses=['韓文'], specialist='小華')
h = page(amy)
check(len(rows()) == 2 and '<b>x</b>' not in h and '&lt;b&gt;x' in h, '姓名的特殊字元不會變成網頁內容')

print('清單、修改、刪除')
check(all('學員甲' in page(amy, q=s) for s in ('學員甲', 'A21311512001', '0912-345')) and '學員甲' not in page(amy, q='沒有'), '可搜尋姓名、學號、電話')
check('學員甲' in page(amy, course='日文') and '學員甲' not in page(amy, course='韓文') and '學員甲' not in page(amy, specialist='小華') and '學員甲' not in page(amy, branch=BR['新竹']), '可篩選課程、專員、校區')
send(amy, 'edit', id=r['id'], learner_id=X, courses=['托福'], specialist='小華')
x = rows()[0]
check((x['learner_id'], x['courses'], x['specialist'], x['day'], x['created_by']) == (A, '托福', '小華', r['day'], r['created_by']), '可以修改，學員與紀錄日期不變')
with classes.Tx() as c:
    c.execute("UPDATE learners SET phone='0955666777' WHERE id=?", (A,))
check('0955666777' in page(amy, q='學員甲'), '學員資料修改後清單跟著更新')

print('校區與備註')
send(amy, 'edit', id=r['id'], branch=BR['桃園'], note='下週二\r\n<i>再聯絡</i>', courses=['托福'], specialist='小華')
x, h = rows()[0], page(amy, q='學員甲')
check((x['branch'], x['note']) == (BR['桃園'], '下週二\n<i>再聯絡</i>') and BR['桃園'] in h and '&lt;i&gt;再聯絡' in h and '<i>再聯絡' not in h, '可以改校區與多行備註，清單看得到')
check(classes.q1('SELECT branch FROM learners WHERE id=?', (A,))['branch'] == BR['台北'], '學員本身的校區不變')
check('學員甲' in page(amy, branch=BR['桃園']) and '學員甲' not in page(amy, branch=BR['台北']), '校區篩選看紀錄填的校區')
tpe, tao = staff('tpe'), staff('tao')
check('學員甲' in page(tpe) and '學員甲' not in page(tao), '紀錄改成別的校區，學員校區的人照樣看得到，別校區的人不會多看到')
check(J('請選擇校區') in send(amy, 'edit', id=r['id'], branch='', note='保留我', courses=['托福'])[1] and rows()[0]['note'] == x['note'], '修改時沒選校區擋下')
check(J('保留我') in send(amy, branch='', note='保留我')[1], '填錯時備註內容保留')
with classes.Tx() as c:      # 正式網站已有的舊紀錄：沒有這兩個欄位
    c.execute('CREATE TABLE keep_pp AS SELECT * FROM pplus_records')
    c.execute('ALTER TABLE pplus_records DROP COLUMN branch')
    c.execute('ALTER TABLE pplus_records DROP COLUMN note')
    pp.init_db(c)
    pp.init_db(c)
x, h = rows()[0], page(amy, q='學員甲')
check((x['courses'], x['branch'], x['note']) == ('托福', '', '') and BR['台北'] in h and '學員甲' in page(amy, branch=BR['台北']), '舊紀錄補上欄位、內容不變，校區先照學員的校區')
with classes.Tx() as c:
    c.execute('DELETE FROM pplus_records')
    c.execute('INSERT INTO pplus_records (id, day, learner_id, courses, specialist, created_at, created_by, updated_at, deleted_at, branch, note) '
              'SELECT id, day, learner_id, courses, specialist, created_at, created_by, updated_at, deleted_at, branch, note FROM keep_pp')

print('權限')
send(hsin, learner_id=H)
check('學員新竹' in page(hsin) and '學員甲' not in page(hsin), '只看得到自己校區的紀錄')
n = len(rows())
send(hsin, courses=['韓文'])
check(len(rows()) == n and send(hsin, 'edit', id=r['id'])[0] == 404 and send(hsin, 'delete', id=r['id'])[0] == 404 and not rows()[0]['deleted_at'], '不能替別校區的學員新增，也不能修改、刪除')
h = ro.get(P).get_data(as_text=True)
check('學員甲' in h and 'id="pp-new"' not in h and 'data-edit=' not in h, '唯讀人員只能看')
send(ro, courses=['韓文'])
check(len(rows()) == n, '唯讀人員送出也擋下')
check(all(cl.get(u).status_code == 302 for cl in (tea, anon) for u in (P, P + '/find?q=1')), '教師與未登入的看不到')
check(amy.post(P, data=dict(action='add', learner_id=A)).status_code == 400, '沒有 csrf 擋下')
check('no-store' in amy.get(P).headers['Cache-Control'] and 'no-store' in amy.get(P + '/find?q=1').headers['Cache-Control'], '頁面與搜尋結果不留快取')
check(f'href="{P}"' in amy.get('/admin/classes/visitors').get_data(as_text=True), '訪客建檔頁上方有 P+ 紀錄分頁')
send(amy, 'delete', id=r['id'])
check('學員甲' not in page(amy) and rows()[0]['deleted_at'], '刪除後清單不列，資料庫仍留著')
check(send(amy, 'edit', id=r['id'])[0] == 404, '已刪除的不能再修改')

h = amy.get(P).get_data(as_text=True)
m = re.search(r'<input[^>]*name="specialist"[^>]*>', h)
check(m and 'list=' not in m[0] and 'value=' not in m[0] and '<datalist' not in h, '服務專員是空白文字欄位，沒有下拉或建議名單')

shutil.rmtree(tmp, ignore_errors=True)
print('\n' + ('全部通過' if not fails else f'{len(fails)} 項沒過：' + '、'.join(fails)))
sys.exit(1 if fails else 0)
