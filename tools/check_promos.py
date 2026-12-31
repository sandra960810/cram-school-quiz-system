"""檢查業務專區「優惠活動」（promos.py，2026-12-31 使用者要求）。

用法：python tools/check_promos.py

資料庫、帳號檔都用暫存資料夾，不會動到真的資料。真正的優惠內容禁止外傳，這裡只用示範文字。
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
tmp = tempfile.mkdtemp(prefix='pm_check_')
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
import promos as pm  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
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


boss, amy, ro, tea, anon = [staff(n) for n in ('boss', 'amy', 'ro', 'tea')] + [app.test_client()]
P = '/admin/classes/promos'
row = lambda pid=1: dict(classes.q1('SELECT * FROM promos WHERE id=?', (pid,)))


def post(cl, act, **kw):
    return cl.post(P, data=dict(dict(csrf='tok', action=act, id=1), **kw))


def save(cl, rev, **kw):
    d = dict(title='示範活動', period='1/1–1/31', note='禁止外傳', secs=[dict(t='折扣', h='<p>九折</p>')])
    return post(cl, 'save', rev=rev, data=json.dumps(dict(d, **kw)))


print('新增、修改')
check('尚無優惠活動' in amy.get(P).get_data(as_text=True) and '新增優惠活動' not in amy.get(P).get_data(as_text=True), '沒有活動時工作人員看到空白狀態')
r = post(boss, 'new')
check(r.status_code == 302 and 'edit=1' in r.location and 'id="pm-save"' in boss.get(r.location).get_data(as_text=True), '管理者新增後直接進修改畫面')
r = save(boss, 1)
h = amy.get(P).get_data(as_text=True)
check(r.get_json()['ok'] and '示範活動' in h and '<p>九折</p>' in h, '儲存後工作人員看得到新內容')
r = save(boss, 1, title='舊畫面')
check(r.status_code == 400 and '已先修改' in r.get_json()['msg'] and row()['title'] == '示範活動', '別人先改過時不會蓋掉')
check(save(boss, 2, title=' ').status_code == 400 and post(boss, 'save', rev=2, data='x').status_code == 400 and post(boss, 'save', rev=2, data='[]').status_code == 400, '沒有名稱、格式不對擋下')
bad = '<p onclick="x()">甲<script>alert(1)</script><img src=x onerror=y><a href="javascript:z">乙</a><strong>丙</strong><em>丁</em></p><table class="q"><tr><td colspan="9">戊'
check(pm.clean(bad) == '<p>甲乙<b>丙</b><i>丁</i></p><table><tr><td>戊</td></tr></table>', '內文只留允許的標籤，標籤一定成對')
save(boss, 2, title='<b>x</b>', secs=[dict(t='<i>y</i>', h=bad)])
h = amy.get(P).get_data(as_text=True)
check('<b>x</b>' not in h and '<i>y</i>' not in h and 'alert(1)' not in h and 'onclick="x()"' not in h, '名稱、標題、內文的程式碼不會執行')

print('還原、複製、刪除')
v = classes.q('SELECT * FROM promo_history WHERE promo_id=1 ORDER BY id')
post(boss, 'restore', ver=v[1]['id'])
check(len(v) == 2 and row()['title'] == '示範活動' and len(classes.q('SELECT 1 FROM promo_history')) == 3, '可以還原舊版本，還原前的也留著')
post(boss, 'copy')
check(row(2)['title'] == '示範活動（複本）' and row(2)['secs'] == row(1)['secs'], '可以複製成新活動')
check(post(boss, 'restore', id=2, ver=v[0]['id']).status_code == 404, '不能還原別的活動的版本')
h = amy.get(P).get_data(as_text=True)
check('?id=1' in h and '?id=2' in h, '有兩個活動時可以切換')
post(boss, 'delete', id=2)
check(amy.get(P + '?id=2').status_code == 404 and row(2)['deleted_at'] and '示範活動' in amy.get(P).get_data(as_text=True), '刪除後不列，資料庫仍留著')

print('權限')
for cl, n in ((amy, '工作人員'), (ro, '唯讀人員')):
    h = cl.get(P + '?edit=1').get_data(as_text=True)
    check('示範活動' in h and 'pm-save' not in h and '修改內文' not in h and save(cl, row()['rev']).status_code == 403 and post(cl, 'delete').status_code == 403, n + '只能看')
check(tea.get(P).status_code == 302 and anon.get(P).status_code == 302, '教師與未登入的看不到')
check(boss.post(P, data=dict(action='new')).status_code == 400, '沒有 csrf 擋下')
check('no-store' in amy.get(P).headers['Cache-Control'], '頁面不留快取')
h = amy.get(P).get_data(as_text=True)
a, b = h.index('業務專區<'), h.index('排課選課')
check(f'sd-link on" href="{P}">優惠活動' in h[a:b], '側邊選單「業務專區」有優惠活動')

shutil.rmtree(tmp, ignore_errors=True)
print('\n' + ('全部通過' if not fails else f'{len(fails)} 項沒過：' + '、'.join(fails)))
sys.exit(1 if fails else 0)
