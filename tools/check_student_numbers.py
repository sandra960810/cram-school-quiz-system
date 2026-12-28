"""檢查業務專區「新增學號」（student_numbers.py，2026-12-28 使用者要求）。

用法：python tools/check_student_numbers.py

資料庫、帳號檔都用暫存資料夾，不會動到真的資料。檢查：學號格式與校區代號、全區共用流水號、每月重新編號、
接著學員資料裡已有的學號編、重號擋下、同時新增不重號、修改、作廢與復原、帶入協議書、校區限制、唯讀與教師權限、csrf。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='sn_check_')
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
import agreements as ag  # noqa: E402
import staff_hr  # noqa: E402
import student_numbers as sn  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
sn.today = lambda: date(2026, 12, 28)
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
P = '/admin/classes/student-numbers'
BR = {classes.campus_of(b['name']): b['name'] for b in classes.branches()}
rows = lambda: [dict(r) for r in classes.q('SELECT * FROM student_numbers ORDER BY id')]
last = lambda: rows()[-1]


def add(cl, campus, name, day='2026-12-28', **kw):
    return cl.post(P, data=dict(dict(csrf='tok', action='add', branch=BR[campus], name=name, day=day), **kw), follow_redirects=True).get_data(as_text=True)


print('編號')
with app.app_context(), classes.Tx() as c:
    check(sn.next_seq(c, '11512') == 39, '115 年 12 月從 039 開始（LINE 記事本已編到 038）')
sn.FLOOR = {'11512': 30}      # 以下的檢查用固定的起始號，不受實際編到幾號影響
h = add(amy, '中壢', '測試甲', course='kor', hours='189小時', pay_m=['momo', '現金', '現金'], pay_a=['36,100', '313', ''], specialist='amy')
check(last()['no'] == 'D21311512031', f"中壢接在已編到的 030 後面：{last()['no']}")
check('D21311512031 測試甲 kor 189小時 momo 36100 現金313' in h, '複製的那一行格式照使用者的例子')
check('建立新的協議書' in h and re.search(r'<option value="%d"[^>]* selected>測試甲' % last()['id'], h), '新增後自動進入協議書建立表單，學員已選好')
got = []
for cp in ('台北', '桃園', '新竹', '南崁'):
    add(amy, cp, '測試' + cp)
    got.append(last()['no'])
check(got == ['A21311512032', 'C21311512033', 'E21311512034', 'G21311512035'], f'各校區代號正確，全區共用流水號 {got}')
add(amy, '台北', '一月生', day='2027-01-02')
check(last()['no'] == 'A21311601001', f"跨年換月從 001 開始：{last()['no']}")
with classes.Tx() as c:
    c.execute("INSERT INTO learners (student_no, name, status) VALUES ('d21311512040', '已有學員', 'active')")
    c.execute("INSERT INTO learners (student_no, name, status) VALUES ('G21311512100', '跳號學員', 'active')")
add(amy, '台北', '接學員')
check(last()['seq'] == 41, '學員資料已有 040，下一號是 041（單獨一筆 100 不影響）')
n = len(rows())
h = add(amy, '台北', '重號', seq='40', auto='42')
check(len(rows()) == n and '已使用' in h and 'value="重號"' in h, '自己填到已用過的號碼會擋下，填的內容保留')
add(amy, '台北', '自填', seq='50', auto='42')
check(last()['seq'] == 50, '可以自己填第幾位')
add(amy, '台北', '舊頁面', seq='42', auto='42')
check(last()['seq'] == 51, '畫面開著時別人先編了，存檔自動改用最新的下一號')
ts = [threading.Thread(target=add, args=(staff('amy'), '台北', f'同時{i}')) for i in range(6)]
[t.start() for t in ts], [t.join() for t in ts]
seqs = [r['seq'] for r in rows() if r['name'].startswith('同時')]
check(sorted(seqs) == list(range(52, 58)), f'六個人同時按不會重號 {sorted(seqs)}')
n = len(rows())
for kw in (dict(name=''), dict(day=''), dict(day='2026-06-01'), dict(branch='xx'), dict(pay_m='現金', pay_a='abc'), dict(pay_m='支票', pay_a='1'), dict(seq='0'), dict(seq='1000')):
    amy.post(P, data=dict(dict(csrf='tok', action='add', branch=BR['台北'], name='錯', day='2026-12-28'), **kw))
check(len(rows()) == n, '姓名、日期、校區、金額、號碼不正確都擋下')

add(amy, '台北', '到九九', seq='99', auto='58')
add(amy, '台北', '避開一百')
check(last()['seq'] == 101, '學員資料單獨跳到 100 時不跟著跳，編到那裡時會避開')

print('修改與作廢')
r1 = rows()[0]
ed = lambda r, **kw: amy.post(P, data=dict(dict(csrf='tok', action='edit', id=r['id'], branch=r['branch'], name=r['name'], day=r['day'], course=r['course']), **kw), follow_redirects=True).get_data(as_text=True)
check('測試甲' in amy.get(f"{P}?edit={r1['id']}").get_data(as_text=True), '修改頁帶出原本內容')
ed(r1, name='測試乙', branch=BR['桃園'])
check((rows()[0]['name'], rows()[0]['no']) == ('測試乙', 'C21311512031'), '改校區時代號跟著變、流水號不變')
check('同一個月' in ed(rows()[0], day='2027-01-05'), '不能改到別的月份')
amy.post(P, data=dict(csrf='tok', action='void', id=last()['id']))
v = last()
add(amy, '台北', '作廢後')
check(v['status'] == 'void' and last()['seq'] == v['seq'] + 1, '作廢的號碼不會再發出去')
amy.post(P, data=dict(csrf='tok', action='restore', id=v['id']))
check(classes.q1('SELECT status FROM student_numbers WHERE id=?', (v['id'],))['status'] == 'ok', '可以復原')

print('帶入協議書')
r1 = rows()[0]
h = amy.get(f"/admin/classes/agreements?reg={r1['id']}").get_data(as_text=True)
check(re.search(r'selected>測試乙　C21311512031', h) and 'value="測試乙"' in h and re.search(r'<option [^>]*selected>' + BR['桃園'], h), '建立協議書時姓名、校區、學號已帶入')
t = classes.q1('SELECT id FROM agr_templates')
aid = int(amy.post('/admin/classes/agreements', data=dict(csrf='tok', template=t['id'], branch=r1['branch'], name='別人', reg=r1['id'])).location.rsplit('/', 1)[1])
a = classes.q1('SELECT * FROM agreements WHERE id=?', (aid,))
check(a['name'] == '測試乙', '選了學員時姓名以學號那一筆為準')
A = '/admin/classes/agreements'
h = amy.get(A).get_data(as_text=True)
check('C21311512031</option>' not in h and '測試台北　A21311512032' in h, '選擇學員只列還沒有協議書的學號')
m = classes.q1('SELECT COUNT(*) n FROM agreements')['n']
amy.post(A, data=dict(csrf='tok', template=t['id'], branch=r1['branch'], name='x', reg=r1['id']))
check(classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == m, '同一個學號不會重複建立協議書')
h = hsin.get(A).get_data(as_text=True)
check('測試新竹　' in h and '測試台北　' not in h, '選擇學員只列自己校區的')
other = next(r for r in rows() if r['name'] == '測試台北')
hsin.post(A, data=dict(csrf='tok', template=t['id'], branch=BR['新竹'], name='x', reg=other['id']))
check(classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == m, '不能用別校區的學號建立')
check(ag._basic(a)['student_no'] == 'C21311512031' and rows()[0]['agr_id'] == aid, '學號寫進協議書，並連回這一筆')
check(f'/admin/classes/agreements/{aid}"' in amy.get(P).get_data(as_text=True), '清單可以打開那份協議書')
check('無法變更校區' in ed(rows()[0], branch=BR['台北']) and rows()[0]['no'] == 'C21311512031', '已帶入協議書後不能改校區')

print('權限')
h = ro.get(P).get_data(as_text=True)
check('測試乙' in h and 'id="sn-f"' not in h and 'value="void"' not in h, '唯讀人員只能看')
check(ro.post(P, data=dict(csrf='tok', action='void', id=r1['id'])).status_code == 403, '唯讀人員不能送出')
check(anon.get(P).status_code == 302 and tea.get(P).status_code == 302, '沒登入、教師進不來')
check(amy.post(P, data=dict(csrf='x', action='void', id=r1['id'])).status_code == 400, '沒有 csrf 擋下')
h = hsin.get(P).get_data(as_text=True)
check('測試新竹' in h and '測試台北' not in h, '各校區只看得到自己校區的')
n = len(rows())
add(hsin, '台北', '別校')
check(len(rows()) == n and hsin.post(P, data=dict(csrf='tok', action='void', id=r1['id'])).status_code == 404, '不能登記、作廢別校區的')
h = amy.get(P).get_data(as_text=True)
check('id="sn-p" maxlength="50" value="amy"' in h and 'password_hash' not in h, '專員預設是登入的人，頁面沒有帳號資料外洩')
i, j = h.index('業務專區'), h.index('排課選課')
check(f'sd-link on" href="{P}">新增學號' in h[i:j], '側邊選單「業務專區」有新增學號')
h = add(amy, '台北', '<b>x</b>')
check('<b>x</b>' not in h, '姓名有跳脫')

shutil.rmtree(tmp, ignore_errors=True)
print(f'\n{len(fails)} 項不通過' if fails else '\n全部通過')
sys.exit(1 if fails else 0)
