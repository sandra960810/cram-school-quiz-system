"""檢查業務專區「課表匯出列印」（classes.sales_timetable，2026-12-29 使用者要求）。

用法：python tools/check_sales_timetable.py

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
tmp = tempfile.mkdtemp(prefix='st_check_')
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
from cryptography.fernet import Fernet  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
staff_hr.db_path = lambda: os.path.join(tmp, 'hr.db')
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
logs = []
admin.log_action = lambda action, target='': logs.append((action, target))
classes.today = lambda: date(2026, 12, 29)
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
P = '/admin/classes/sales-timetable'
names = [b['name'] for b in classes.branches()]
BR = {classes.campus_of(n): n for n in names}
SECRET, LINK = '987 6543 2100 密碼 zz9', 'https://zoom.example/j/9876'
with classes.Tx() as c:
    base = c.execute('SELECT * FROM courses LIMIT 1').fetchone()
    for n, modes in (('台北限定課', [BR['台北'], classes.ONLINE]), ('新竹限定課', [BR['新竹']])):
        row = dict(base, name=n, modes=json.dumps(modes, ensure_ascii=False), weekday=0, start='19:00', end='20:30', start_date='2026-12-07', end_date=None, active=1, meeting=SECRET, live_url=LINK)
        row.pop('id')
        cid = c.execute(f"INSERT INTO courses ({', '.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid
        c.execute("INSERT INTO session_notes (course_id, day, text, by, at) VALUES (?, '2026-12-14', '進度七之三', 'x', 'x')", (cid,))


def get(cl, **kw):
    r = cl.get(P, query_string=kw)
    return r.status_code, r.get_data(as_text=True)


print('畫面')
st, h = get(amy)
check(st == 200 and all(f'data-k="branch" value="{n}"' in h for n in names) and 'data-t="線上課"' in h and 'id="st-tabs"' not in h and '2026 年 12 月' in h, '校區是篩選條件，列出每個校區與線上課，預設本月')
check('action="add"' not in h and 'class="ms-note"' not in h and 'print=1&amp;pdf=1' in h and '/admin/classes/month/export?' in h and 'preview=1' in h, '有列印、PDF、Excel 與預覽，沒有可以修改的格子')
a, b = h.index('業務專區'), h.index('排課選課')
check(f'sd-link on" href="{P}">課表匯出列印' in h[a:b], '側邊選單「業務專區」有課表匯出列印')
check('2027 年 1 月' in get(amy, month='2027-01')[1] and get(amy, branch='火星校')[0] == 404, '可切換月份，不存在的校區回 404')
ticked = lambda x: re.findall(r'data-k="branch" value="([^"]+)"[^>]* checked', x)
check(ticked(get(hsin)[1]) == [BR['新竹']] and ticked(h) == [] and ticked(get(hsin, month='2026-12')[1]) == [], '帳號限定校區時先選那個校區，取消後就是全部')

print('進度有「/」就換行、列印不會被切')
check(classes.progress_lines('Unit 7-2/15-4') == ['Unit 7-2', '15-4'] and classes.progress_lines('單元8') == ['單元8'] and classes.progress_lines('/') == ['/'] and classes.progress_lines('') == [], '「/」分成兩行，沒有「/」的照舊')
_h = str(classes.progress_html('<b>1-2,1-3/2-15'))
check('<br>' in _h and '<b>' not in _h and '/' not in _h.replace('</span>', ''), '換行顯示，內容仍有跳脫')
_p = get(amy, branch=BR['台北'], month='2026-12', print=1)[1]
check('MonthPrint.lock(p)' in _p and 'MonthPrint.ready(' in _p and _p.index('sheet_pdf.js') < _p.index('var MonthPrint'), '列印版固定斷行、改印做好的圖（縮放不是 100% 也印得完整）')
check('@page { size: A4 portrait; margin: 0; }' in _p and 'border: calc(2px / var(--z, 1)) solid #000; }' in _p, '紙張邊界是 0（不會印出網址與頁碼），表格外框完整')

print('列印與匯出')
p = get(amy, branch=BR['台北'], month='2026-12', print=1)[1]
check('台北限定課' in p and '新竹限定課' not in p and '進度七之三' in p and 'window.print(); }, 300)' in p, '列印只有該校區的課、含進度，開啟後跳出列印')
check(P + '?branch=' in p[p.index('class="bar"'):p.index('class="a4"')], '返回鍵回到業務專區的課表')
m = amy.get('/admin/classes/month', query_string=dict(branch=BR['台北'], month='2026-12', print=1)).get_data(as_text=True)
cut = lambda x: x[x.index('<div class="a4">'):x.index('<script>')]
check(cut(m) == cut(p), '內容和課表管理的列印月課表完全相同')
v = get(amy, branch=BR['台北'], month='2026-12', print=1, preview=1)[1]
check('}, 300)' not in v and cut(v) == cut(p), '預覽不會跳出列印，內容和列印相同')
check('auto: true' in get(amy, branch=BR['台北'], print=1, pdf=1)[1], 'PDF 直接下載')
on = get(amy, branch=classes.ONLINE, month='2026-12', print=1)[1]
check('台北限定課' in on and '新竹限定課' not in on, '線上課表只列有開線上的課')
check(not any(x in y for x in (SECRET, '987 6543', LINK) for y in (h, p, v, on, get(amy, branch=classes.ONLINE)[1])), '會議號碼、密碼、上課連結都不出現')
x = amy.get('/admin/classes/month/export', query_string=dict(branch=BR['新竹'], month='2026-12'))
check(x.status_code == 200 and x.data[:2] == b'PK' and logs[-1] == ('排課系統：匯出月課表', f"{BR['新竹']} 2026-12"), 'Excel 可以下載、記操作紀錄')

print('篩選')
import io  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
BASE = dict(branch=BR['台北'], month='2027-03')
other = classes.q1("SELECT id FROM subjects WHERE id<>? AND grp<>'' LIMIT 1", (row['subject_id'],))['id']
with classes.Tx() as c:
    ids = {}
    for n, sid, lv, wd, st_ in (('甲課', row['subject_id'], '測試A', 0, '09:00'), ('乙課', row['subject_id'], '測試B', 2, '14:00'), ('丙課', other, '測試A', 2, '19:00'), ('丁課', other, '', 5, '18:00')):
        d = dict(row, name=n, subject_id=sid, level=lv, weekday=wd, start=st_, end='21:00', modes=json.dumps([BR['台北']], ensure_ascii=False), start_date='2027-03-01')
        ids[n] = c.execute(f"INSERT INTO courses ({', '.join(d)}) VALUES ({','.join('?' * len(d))})", tuple(d.values())).lastrowid
ALL = list(ids)


def seen(**kw):
    """列印與 Excel 出現的測試課，兩邊要一致。"""
    kw = dict(BASE, **kw)
    a = [n for n in ALL if f'class="nm">{n}</td>' in cut(get(amy, print=1, **kw)[1])]
    ws = load_workbook(io.BytesIO(amy.get('/admin/classes/month/export', query_string=kw).data)).active
    b = [n for n in ALL if any(x.value == n for r in ws.iter_rows() for x in r)]
    return a if a == b else ('不一致', a, b)


check(seen() == ALL, '沒選＝全部')
check(seen(c=[ids['甲課'], ids['丁課']]) == ['甲課', '丁課'], '只印、只匯出指定的課程')
check(seen(c=[ids['甲課'], ids['乙課'], ids['丁課']], lv='測試A', wd='2') == ['甲課', '乙課', '丁課'], '勾選的課不會被程度、星期等篩選擋掉')
check(seen(s=other) == ['丙課', '丁課'], '依科目')
check(seen(lv=['測試A']) == ['甲課', '丙課'] and seen(lv=['測試A', '測試B']) == ['甲課', '乙課', '丙課'] and '丁課' in seen(lv='-'), '依程度，可複選，未填的也能選')
check(seen(wd=['2', '5']) == ['乙課', '丙課', '丁課'], '依星期')
check((seen(tp='am'), seen(tp='pm'), seen(tp='eve')) == (['甲課'], ['乙課'], ['丙課', '丁課']), '依時段：上午、下午、晚上（18:00 起算晚上）')
check(seen(wd='2', lv='測試A', s=other) == ['丙課'] and seen(wd='0', tp='eve', lv='測試B') == [], '各項條件同時符合')
check(logs[-1][1].endswith('（部分課程）'), '部分匯出記在操作紀錄')
h = get(amy, c=ids['甲課'], lv='測試A', **BASE)[1]
back = get(amy, c=ids['甲課'], lv='測試A', print=1, **BASE)[1]
check(f'value="{ids["甲課"]}" data-t="甲課" checked' in h and f'value="{ids["乙課"]}" data-t="乙課" checked' not in h and f'c={ids["甲課"]}' in back[back.index('class="bar"'):back.index('class="a4"')], '勾選的條件重新開啟、從列印頁返回都還在')
h = get(amy, c=ids['甲課'], branch=BR['新竹'], month='2026-12')[1]
check('這個月沒有這門課' in h, '換到沒有這門課的月份時仍列出，可以取消')
check(get(amy, s='abc', wd='x', c='²', **BASE)[0] == 200, '亂填的條件不會出錯')

print('校區篩選')
row_id = lambda n: classes.q1('SELECT id FROM courses WHERE name=?', (n,))['id']
MANY = dict(branch=[BR['新竹'], BR['台北']], month='2026-12')
sheets_of = lambda x: re.findall(r'<h1>驅勢英日韓｜(\S+) 2026 年', x)
p = get(amy, print=1, **MANY)[1]
check(sheets_of(p) == [n for n in names if n in MANY['branch']] and p.count('<div class="a4">') == 2 and '台北限定課' in p and '新竹限定課' in p, '選兩校：一校一張 A4、各自標明校區')
wb = load_workbook(io.BytesIO(amy.get('/admin/classes/month/export', query_string=MANY).data))
check(wb.sheetnames == sheets_of(p) and all(ws['A1'].value.startswith('驅勢英日韓｜' + ws.title) for ws in wb), 'Excel 一校一張工作表')
check(all(n in logs[-1][1] for n in MANY['branch']), '操作紀錄寫出匯出的校區')
p = get(amy, print=1, month='2026-12')[1]
check(BR['台北'] in sheets_of(p) and sheets_of(p)[-1] == classes.ONLINE and SECRET not in p and LINK not in p, '沒選校區＝全部校區與線上課，不含會議號碼密碼')
only = [ids['甲課']]
p = get(amy, print=1, month='2027-03', c=only)[1]
check(p.count('<div class="a4">') == 1 and BR['台北'] in p and '甲課' in p, '沒有符合課程的校區不印空白的一張')
mix = dict(branch=[BR['台北'], BR['新竹'], classes.ONLINE], month='2026-12', c=[row_id(n) for n in ('台北限定課', '新竹限定課')])
p = cut(get(amy, print=1, **mix)[1])
check(p.count('<div class="a4">') == 1 and all(p.count(f'class="nm">{n}</td>') == 1 for n in ('台北限定課', '新竹限定課')) and '台北站前' in p and '新竹站前' in p, '勾了不同校區的課：合成一張、每門課只列一次並寫出校區')
check(SECRET not in p and LINK not in p, '合成一張時同樣不含會議號碼密碼')
wb = load_workbook(io.BytesIO(amy.get('/admin/classes/month/export', query_string=mix).data))
vals = [str(x.value) for r in wb.active.iter_rows() for x in r if x.value]
check(len(wb.sheetnames) == 1 and vals.count('台北限定課') == vals.count('新竹限定課') == 1 and all(n in logs[-1][1] for n in mix['branch']), 'Excel 也是一張工作表，操作紀錄仍寫出每個校區')
old_max, classes.MERGE_MAX = classes.MERGE_MAX, 3
every = dict(month='2026-12', wd=[str(i) for i in range(7)])
p = cut(get(amy, print=1, **every)[1])
total = len({row['co']['id'] for n in names + [classes.ONLINE] for sec in classes.month_sheet(n, (2026, 12)) for row in sec['rows']})
check(total > 3 and p.count('<div class="a4">') == -(-total // 3) and p.count('<tr class="cr">') == total and '第 1／' in p, f'合併後放不下：接續下一張、{total} 門課都在而且不重複')
check(len(load_workbook(io.BytesIO(amy.get('/admin/classes/month/export', query_string=every).data)).sheetnames) == 1, 'Excel 仍是一張工作表')
classes.MERGE_MAX = old_max
for n in names + [classes.ONLINE]:
    one, two = [get(amy, print=1, month='2026-12', branch=b)[1] for b in ([n], [n, classes.ONLINE])]
    want = [co['name'] for sec in classes.month_sheet(n, (2026, 12)) for co in [r['co'] for r in sec['rows']]]
    check(want and cut(one).count('<tr class="cr">') == len(want) and all(f'class="nm">{x}</td>' in two for x in want if '&' not in x), f'{n}：單獨選、和線上課一起選都列出全部 {len(want)} 門課')
check(get(amy, branch=[BR['台北'], '火星校'])[0] == 404 and amy.get('/admin/classes/month/export', query_string=dict(branch='火星校')).status_code == 404, '不存在的校區擋下')
back = get(amy, print=1, **MANY)[1]
check(back[back.index('class="bar"'):back.index('class="a4"')].count('branch=') == 2, '返回時校區都還在')

print('權限與互不影響')
amy.get('/admin/classes/month', query_string=dict(branch=BR['新竹'], month='2026-11'))
get(amy, branch=BR['台北'], month='2027-02')
m = amy.get('/admin/classes/month').get_data(as_text=True)
check('2026 年 11 月' in m and f'value="{BR["新竹"]}" selected' in m, '在這裡切換不影響課表管理記住的校區與月份')
check(get(ro)[0] == 200 and get(ro, print=1)[0] == 200, '唯讀人員可以看與列印')
check(get(tea)[0] == 302 and get(anon)[0] == 302 and get(tea, print=1)[0] == 302 and get(anon, print=1)[0] == 302, '教師與未登入的看不到')
check(amy.post(P, data=dict(csrf='tok')).status_code == 405, '沒有可以送出修改的入口')

shutil.rmtree(tmp, ignore_errors=True)
print('\n' + ('全部通過' if not fails else f'{len(fails)} 項沒過：' + '、'.join(fails)))
sys.exit(1 if fails else 0)
