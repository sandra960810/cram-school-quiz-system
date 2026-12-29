"""檢查業務專區「新增學號」（student_numbers.py，2026-12-28 使用者要求）。

用法：python tools/check_student_numbers.py

資料庫、帳號檔都用暫存資料夾，不會動到真的資料。檢查：學號由專員自己填（格式、代號、年月、重號、同時新增）、
填過的資料直接帶入協議書（各校區範本、雙修、分期）、修改時未簽署的協議書一起改、作廢與復原、校區限制、唯讀與教師權限、csrf。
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
A = '/admin/classes/agreements'
one = lambda aid: classes.q1('SELECT * FROM agreements WHERE id=?', (aid,))


def add(cl, no, campus, name, day='2026-12-28', **kw):
    """預設只新增學號；then='' 時接著建立協議書。"""
    return cl.post(P, data=dict(dict(csrf='tok', action='add', no=no, branch=BR[campus], name=name, day=day, then='stop'), **kw), follow_redirects=True).get_data(as_text=True)


def filled(aid):
    """協議書填好的內容 {空格名稱: 內容}（同名的取第一個有值的）。"""
    a, out = one(aid), {}
    v = ag.data_of(a)['v']
    for f in ag.fields_of(a['body']):
        if v.get(f['id']) and not out.get(f['label']):
            out[f['label']] = v[f['id']]
    return out


print('學號由專員自己填')
with app.app_context(), classes.Tx() as c:
    check(sn.next_seq(c, '11512') == 39, '提示 115 年 12 月目前編到 038（LINE 記事本）')
h = add(amy, 'd21311512041 ', '中壢', '測試甲', course='kor', hours='189小時', pay_m=['momo', '現金', '現金'], pay_a=['36,100', '313', ''], specialist='amy')
check(last()['no'] == 'D21311512041' and last()['seq'] == 41, f"照專員填的學號登記，小寫、空白自動整理：{last()['no']}")
check('D21311512041 測試甲 kor 189小時 momo 36100 現金313' in h, '複製的那一行格式照使用者的例子')
check('id="sn-no"' in h and 'name="seq"' not in h and '"11512": 41' in h, '頁面是自己填學號，並提示目前編到第幾號')
for no, cp in (('A21311512042', '台北'), ('C21311512043', '桃園'), ('E21311512044', '新竹'), ('G21311512045', '南崁')):
    add(amy, no, cp, '測試' + cp)
check([r['no'] for r in rows()[1:]] == ['A21311512042', 'C21311512043', 'E21311512044', 'G21311512045'], '各校區代號都可登記')
add(amy, 'A21311601001', '台北', '一月生', day='2027-01-02')
check(last()['no'] == 'A21311601001', '隔年一月的學號')
with classes.Tx() as c:
    c.execute("INSERT INTO learners (student_no, name, status) VALUES ('d21311512050', '已有學員', 'active')")
n = len(rows())
h = add(amy, 'A21311512044', '台北', '重號', phone='0912345678', parent='家長甲')
check(len(rows()) == n and '已使用' in h and all(f'value="{x}"' in h for x in ('重號', '0912345678', '家長甲', 'A21311512044')), '重複的號碼（不分校區）擋下，填的內容保留')
check('已使用' in add(amy, 'A21311512050', '台北', '重號二') and len(rows()) == n, '學員資料裡已有的學號擋下')
ts = [threading.Thread(target=add, args=(staff('amy'), 'A21311512060', '台北', f'同時{i}')) for i in range(6)]
[t.start() for t in ts], [t.join() for t in ts]
check(sum(r['seq'] == 60 for r in rows()) == 1, '六個人同時填同一個學號只有一個成功')
n = len(rows())
good = dict(no='A21311512061', branch=BR['台北'], name='錯', day='2026-12-28', then='stop')
for kw, msg in ((dict(name=''), '姓名'), (dict(day=''), '日期'), (dict(branch='xx'), '校區'), (dict(no=''), '格式'), (dict(no='A2131151206'), '格式'), (dict(no='21311512061'), '格式'),
                (dict(no='A21311513061'), '格式'), (dict(no='A21311512000'), '格式'), (dict(no='D21311512061'), '校區不符'), (dict(no='A21311511061'), '與日期不同'),
                (dict(pay_m='現金', pay_a='abc'), '金額'), (dict(pay_m='支票', pay_a='1'), '金額'), (dict(email='abc'), '電子郵件'), (dict(cloud='十堂'), '雲端課堂數'),
                (dict(plan_id='99999'), '班別')):
    h = amy.post(P, data=dict(dict(good, csrf='tok', action='add'), **kw)).get_data(as_text=True)
    if msg not in h or len(rows()) != n:
        check(False, f'不正確的內容要擋下：{kw}')
check(len(rows()) == n, '學號格式、代號、年月、金額、電子郵件、班別不正確都擋下')

print('資料直接帶入協議書')
plans = classes.q('SELECT * FROM plans WHERE active=1')
with app.app_context():
    import agreement_plan as ap
    dual = ap.plan_langs()
    kor = next(p for p in plans if ap.plan_lang(p['id']) == '韓文' and p['id'] not in dual and any(ap.rows_of(p).values()))
    two = next(p for p in plans if p['id'] in dual)
info = dict(phone='0912-345-678', email='Stu@Example.com', company='測試公司', jobtitle='工程師', grade='大一', address='台北市測試路 1 號', parent='家長乙', parent_tel='0922000111',
            score='600', cloud='12', gift='發音課', gift_n='3', receipt='R-88', plan_id=kor['id'], start='2027-01-05', end='2027-07-04', lessons='70')
r = amy.post(P, data=dict(dict(csrf='tok', action='add', no='A21311512062', branch=BR['台北'], name='帶入生', day='2026-12-28', pay_m=['momo', '現金'], pay_a=['36000', '800'], inst_n='20'), **info))
aid = last()['agr_id']
check(r.status_code == 302 and r.location.endswith(f'{A}/{aid}?reg=1') and last()['course'] == kor['name'][:60], '按「新增並建立協議書」直接到填好的協議書')
a, v = one(aid), filled(aid)
check((a['name'], a['phone'], a['email'], a['branch'], a['plan_id']) == ('帶入生', '0912-345-678', 'stu@example.com', BR['台北'], kor['id']), '姓名、手機、電子郵件、校區、班別')
want = {'學員編號': 'A21311512062', '姓名': '帶入生', '手機': '0912-345-678', '聯絡電話': '0912-345-678', '公司/學校': '測試公司', '職稱/科系': '工程師', '年級': '大一', '地址': '台北市測試路 1 號',
        '家長姓名': '家長乙', '家長電話': '0922000111', '課程科目內容／課程名稱': kor['name'], '修業開始日': '2027-01-05', '修業結束日': '2027-07-04', '保證分數': '600', '雲端課堂數': '12',
        '贈送課程內容': '發音課', '贈送課程堂數': '3', '收據編號': 'R-88', '現金': '1', '現金金額': '800', '銀行分期': '1', '分期方式': 'MOMO分期', '分期期數': '20', '分期幾期': '20',
        '分期月付金': '1800', '月付金': '1800', '分期總金額': '36000', '完成註冊金額': '36800', '繳費總金額': '36800', '分期繳納': '1', '貸款機構名稱': 'MOMO', '第1期開始日': '2027-01-05'}
bad = {k: (x, v.get(k)) for k, x in want.items() if v.get(k) != x}
check(not bad, f'每一格都帶入協議書 {bad or ""}')
check('一次全部繳納' not in v and not v.get('刷卡'), '沒有的付款方式不勾')
with app.app_context():
    check(sum(ap.terms(ag.fields_of(a['body']), ag.data_of(a)['v'], ag._load(a['plan_opt']))['lessons'].values()) == 70, '手動填的堂數帶入')
h = amy.get(r.location).get_data(as_text=True)
check('A21311512062 帶入生' in h and 'data-line=' in h, '協議書頁上方可複製 LINE 那一行')
raw = classes.q1('SELECT info FROM student_numbers WHERE agr_id=?', (aid,))['info']
check('0912' not in raw and '測試路' not in raw, '聯絡資料加密存放')
gs = list(dual[two['id']])
r = amy.post(P, data=dict(dict(csrf='tok', action='add', no='E21311512063', branch=BR['新竹'], name='雙修生', day='2026-12-28', plan_id=two['id'], phone='0933000111', email='d@example.com',
                               pay_m='現金', pay_a='5000'), **{f'start_{gs[0]}': '2027-01-01', f'end_{gs[0]}': '2027-06-30', f'start_{gs[1]}': '2027-02-01', f'end_{gs[1]}': '2027-07-31'}))
aid2 = last()['agr_id']
a, v = one(aid2), filled(aid2)
check('新竹' in a['title'] and v.get('學員編號（甲方）') == 'E21311512063' and v.get('手機（甲方）') == '0933000111' and v.get('Mail') == 'd@example.com' and v.get('現金金額（契約）') == '5000'
      and v.get('繳費總金額') == '5000' and v.get('一次全部繳納') == '1', '新竹版自動用新竹範本，欄位名稱不同也帶得到')
with app.app_context():
    t = ap.terms(ag.fields_of(a['body']), ag.data_of(a)['v'], ag._load(a['plan_opt']))
check((t['langs'] or {}).get(gs[1], {}).get('start') == '2027-02-01', '雙修各語言期間分開帶入')
h = amy.post(P, data=dict(csrf='tok', action='add', no='E21311512064', branch=BR['新竹'], name='x', day='2026-12-28', plan_id=two['id'])).get_data(as_text=True)
check('開始日' in h and last()['name'] == '雙修生', '選了班別沒填開始日擋下')
amy.post(P, data=dict(csrf='tok', action='add', no='C21311512065', branch=BR['桃園'], name='空白生', day='2026-12-28'))
check(last()['agr_id'] and filled(last()['agr_id'])['學員編號'] == 'C21311512065', '只填學號、姓名也能建立協議書')

print('修改與作廢')
r1 = rows()[0]
ed = lambda r, **kw: amy.post(P, data=dict(dict(csrf='tok', action='edit', id=r['id'], no=r['no'], branch=r['branch'], name=r['name'], day=r['day'], course=r['course']), **kw), follow_redirects=True).get_data(as_text=True)
check('測試甲' in amy.get(f"{P}?edit={r1['id']}").get_data(as_text=True), '修改頁帶出原本內容')
ed(r1, name='測試乙', branch=BR['桃園'], no='C21311512041', phone='0900111222')
check((rows()[0]['name'], rows()[0]['no']) == ('測試乙', 'C21311512041'), '可以改學號與校區')
check('value="0900111222"' in amy.get(f"{P}?edit={r1['id']}").get_data(as_text=True), '另外填的資料修改時帶得出來')
check('已使用' in ed(rows()[0], no='C21311512043') and rows()[0]['no'] == 'C21311512041', '改成別人的學號擋下')
r2 = next(r for r in rows() if r['agr_id'] == aid)
ed(r2, no='A21311512070')
check(filled(aid)['學員編號'] == 'A21311512070' and classes.q1('SELECT no FROM student_numbers WHERE id=?', (r2['id'],))['no'] == 'A21311512070', '改學號時尚未簽署的協議書一起改')
check(sn.info_of(classes.q1('SELECT * FROM student_numbers WHERE id=?', (r2['id'],))).get('parent') == '家長乙', '已建立協議書的，修改學號不會清掉原本填的資料')
with classes.Tx() as c:
    c.execute("UPDATE agreements SET status='signed' WHERE id=?", (aid,))
r2 = classes.q1('SELECT * FROM student_numbers WHERE id=?', (r2['id'],))
check('已簽署' in ed(r2, no='A21311512071') and filled(aid)['學員編號'] == 'A21311512070', '協議書簽署後不能改學號')
add(amy, 'A21311512080', '台北', '作廢生')
v = last()
amy.post(P, data=dict(csrf='tok', action='void', id=v['id']))
check(last()['status'] == 'void' and '已作廢' in add(amy, 'A21311512080', '台北', '再用'), '作廢的號碼不能再用')
amy.post(P, data=dict(csrf='tok', action='restore', id=v['id']))
check(classes.q1('SELECT status FROM student_numbers WHERE id=?', (v['id'],))['status'] == 'ok', '可以復原')

print('之後再建立協議書')
r1 = rows()[0]
h = amy.get(f"{A}?reg={r1['id']}").get_data(as_text=True)
check(re.search(r'selected>測試乙　C21311512041', h) and 'value="測試乙"' in h and 'value="0900111222"' in h and re.search(r'<option [^>]*selected>' + BR['桃園'], h), '姓名、校區、學號、手機已帶入')
t = classes.q1("SELECT id FROM agr_templates WHERE campus='桃園'") or classes.q1("SELECT id FROM agr_templates WHERE campus=''")
aid = int(amy.post(A, data=dict(csrf='tok', template=t['id'], branch=r1['branch'], name='別人', reg=r1['id'])).location.rsplit('/', 1)[1])
a = one(aid)
check(a['name'] == '測試乙' and a['phone'] == '0900111222', '選了學員時以學號那一筆填過的資料為準')
h = amy.get(A).get_data(as_text=True)
check('C21311512041</option>' not in h and '測試台北　A21311512042' in h, '選擇學員只列還沒有協議書的學號')
m = classes.q1('SELECT COUNT(*) n FROM agreements')['n']
amy.post(A, data=dict(csrf='tok', template=t['id'], branch=r1['branch'], name='x', reg=r1['id']))
check(classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == m, '同一個學號不會重複建立協議書')
h = hsin.get(A).get_data(as_text=True)
check('測試新竹　' in h and '測試台北　' not in h, '選擇學員只列自己校區的')
other = next(r for r in rows() if r['name'] == '測試台北')
hsin.post(A, data=dict(csrf='tok', template=t['id'], branch=BR['新竹'], name='x', reg=other['id']))
check(classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == m, '不能用別校區的學號建立')
check(ag._basic(a)['student_no'] == 'C21311512041' and rows()[0]['agr_id'] == aid, '學號寫進協議書，並連回這一筆')
check(f'{A}/{aid}"' in amy.get(P).get_data(as_text=True), '清單可以打開那份協議書')
check('無法變更校區' in ed(rows()[0], branch=BR['台北'], no='A21311512041') and rows()[0]['no'] == 'C21311512041', '已建立協議書後不能改校區')

print('權限')
h = ro.get(P).get_data(as_text=True)
check('測試乙' in h and 'id="sn-f"' not in h and 'value="void"' not in h, '唯讀人員只能看')
check(ro.post(P, data=dict(csrf='tok', action='void', id=r1['id'])).status_code == 403, '唯讀人員不能送出')
check(anon.get(P).status_code == 302 and tea.get(P).status_code == 302, '沒登入、教師進不來')
check(amy.post(P, data=dict(csrf='x', action='void', id=r1['id'])).status_code == 400, '沒有 csrf 擋下')
h = hsin.get(P).get_data(as_text=True)
check('測試新竹' in h and '測試台北' not in h, '各校區只看得到自己校區的')
n = len(rows())
add(hsin, 'A21311512090', '台北', '別校')
check(len(rows()) == n and hsin.post(P, data=dict(csrf='tok', action='void', id=r1['id'])).status_code == 404, '不能登記、作廢別校區的')
h = amy.get(P).get_data(as_text=True)
check('id="sn-p" maxlength="50" value="amy"' in h and 'password_hash' not in h, '專員預設是登入的人，頁面沒有帳號資料外洩')
i, j = h.index('業務專區'), h.index('排課選課')
check(f'sd-link on" href="{P}">新增學號' in h[i:j], '側邊選單「業務專區」有新增學號')
h = add(amy, 'A21311512091', '台北', '<b>x</b>')
check('<b>x</b>' not in h, '姓名有跳脫')

shutil.rmtree(tmp, ignore_errors=True)
print(f'\n{len(fails)} 項不通過' if fails else '\n全部通過')
sys.exit(1 if fails else 0)
