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
    return cl.post(P, data=dict(dict(csrf='tok', action='add', no=no, branch=BR[campus], name=name, day=day, then='stop', phone='0912345678'), **kw), follow_redirects=True).get_data(as_text=True)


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
h = add(amy, 'd21311512041 ', '中壢', '測試甲', hours='189小時', pay_m=['momo', '現金', '現金'], pay_a=['36,100', '313', ''], specialist='amy')
check(last()['no'] == 'D21311512041' and last()['seq'] == 41, f"照專員填的學號登記，小寫、空白自動整理：{last()['no']}")
check('D21311512041 測試甲 189小時 momo 36100 現金313' in h and 'name="course"' not in h, '複製的那一行格式照使用者的例子；沒有「方案簡稱」欄位，沒選班別時省略')
with classes.Tx() as c:
    c.execute("UPDATE student_numbers SET course='kor' WHERE no='D21311512041'")      # 以前填過的方案簡稱
check('id="sn-no"' in h and 'data-self' in h and '"11512": 41' in h, '頁面是自己填學號，並提示目前編到第幾號')
for no, cp in (('A21311512042', '台北'), ('C21311512043', '桃園'), ('E21311512044', '新竹'), ('G21311512045', '南崁')):
    add(amy, no, cp, '測試' + cp)
check([r['no'] for r in rows()[1:]] == ['A21311512042', 'C21311512043', 'E21311512044', 'G21311512045'], '各校區代號都可登記')
print('116 年 1 月起自動跳號')
J = '2027-01-02'
add(amy, '', '台北', '一月甲', day=J)
add(amy, '', '中壢', '一月乙', day='2027-01-31')
check([r['no'] for r in rows()[-2:]] == ['A21311601001', 'D21311601002'], '一月從 001 開始，不分校區往下跳，不用填學號')
add(amy, 'A21311601077', '新竹', '一月丙', day=J, seq='2', auto='2')
check(last()['no'] == 'E21311601003', '畫面上的號碼被別人先用掉時，自動換成下一號')
add(amy, '', '台北', '一月丁', day=J, seq='10', auto='4')
check(last()['no'] == 'A21311601010', '「本月第幾位」可以自己改')
add(amy, '', '南崁', '一月戊', day=J)
check(last()['no'] == 'G21311601011', '改過之後從那一號接著編')
n = len(rows())
h = add(amy, '', '台北', '一月重號', day=J, seq='10', auto='12')
check(len(rows()) == n and '已使用' in h and 'value="10"' in h, '自己改成已使用的號碼擋下，填的內容保留')
check('1～999' in add(amy, '', '台北', 'x', day=J, seq='0') and '1～999' in add(amy, '', '台北', 'x', day=J, seq='abc') and len(rows()) == n, '第幾位不正確擋下')
check('上個月、本月或下個月' in add(amy, '', '台北', 'x', day='2027-03-01') and len(rows()) == n, '日期打錯（太遠的月份）擋下')
ts = [threading.Thread(target=add, args=(staff('amy'), '', '台北', f'一月同時{i}'), kwargs=dict(day=J, seq='12', auto='12')) for i in range(6)]
[t.start() for t in ts], [t.join() for t in ts]
check(sorted(r['seq'] for r in rows()[n:]) == list(range(12, 18)), '六個人同時新增，六個都成功且號碼不重複')
r = next(x for x in rows() if x['name'] == '一月戊')
j = lambda **kw: amy.post(P, data=dict(dict(csrf='tok', action='edit', id=r['id'], branch=r['branch'], name='一月改', day=J, phone='0912345678', seq=r['seq']), **kw), follow_redirects=True).get_data(as_text=True)
now = lambda: classes.q1('SELECT * FROM student_numbers WHERE id=?', (r['id'],))
j(branch=BR['桃園'])
check((now()['no'], now()['name']) == ('C21311601011', '一月改'), '修改校區時代號跟著換，號碼不變')
j(branch=BR['桃園'], seq='20')
check(now()['no'] == 'C21311601020', '修改時第幾位也可以改')
check('同一個月' in j(day='2026-12-28', branch=BR['桃園'], no='C21311512099') and '同一個月' in j(day='2027-02-01') and now()['no'] == 'C21311601020', '不能改成別的月份')
r = amy.post(P, data=dict(csrf='tok', action='add', branch=BR['台北'], name='一月協議', day=J, phone='0912345678'))
check(last()['no'] == 'A21311601021' and filled(last()['agr_id'])['學員編號'] == 'A21311601021', '自動編的學號帶入協議書')
sn.today = lambda: date(2027, 1, 31)
add(amy, '', '台北', '二月', day='2027-02-01')
check(last()['no'] == 'A21311602001', '二月重新從 001 開始')
sn.today = lambda: date(2026, 12, 28)
print('12 月照舊自己填')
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
good = dict(no='A21311512061', branch=BR['台北'], name='錯', day='2026-12-28', then='stop', phone='0912345678')
for kw, msg in ((dict(name=''), '姓名'), (dict(day=''), '日期'), (dict(branch='xx'), '校區'), (dict(no=''), '格式'), (dict(no='A2131151206'), '格式'), (dict(no='21311512061'), '格式'),
                (dict(no='A21311513061'), '格式'), (dict(no='A21311512000'), '格式'), (dict(no='D21311512061'), '校區不符'), (dict(no='A21311511061'), '與日期不同'),
                (dict(pay_m='現金', pay_a='abc'), '金額'), (dict(pay_m='支票', pay_a='1'), '金額'), (dict(email='abc'), '電子郵件'), (dict(phone='02-23111234'), '手機格式'), ({'f:贈品價值': '一百'}, '贈品價值'), (dict(cloud='十堂'), '雲端課堂數'),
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
h = amy.post(P, data=dict(csrf='tok', action='add', no='E21311512064', branch=BR['新竹'], name='x', day='2026-12-28', phone='0912345678', plan_id=two['id'])).get_data(as_text=True)
check('開始日' in h and last()['name'] == '雙修生', '選了班別沒填開始日擋下')
amy.post(P, data=dict(csrf='tok', action='add', no='C21311512065', branch=BR['桃園'], name='空白生', day='2026-12-28', phone='0912345678'))
check(last()['agr_id'] and filled(last()['agr_id'])['學員編號'] == 'C21311512065', '只填學號、姓名、手機也能建立協議書')
amy.post(P, data=dict(csrf='tok', action='add', no='C21311512066', branch=BR['桃園'], name='沒手機', day='2026-12-28', phone=''))
np = last()
h = amy.get(P + '#new').get_data(as_text=True)
check(np['name'] == '沒手機' and np['agr_id'] and not one(np['agr_id'])['phone'], '沒填手機也能新增並建立協議書')
inp = re.search(r'<input[^>]*id="sn-ph"[^>]*>', h).group(0)
check('required' not in inp and h.index('其他學員資料') < h.index('id="sn-ph"') < h.index('法定代理人（未滿 18 歲填寫）'), '手機在「其他學員資料」裡、不必填')
with app.app_context():
    blank = dict(name='沒手機', email='', phone='')
    check(not ag._same(blank, dict(blank)) and not ag._same(dict(blank, email='a@b.co'), dict(blank, email='c@b.co')), '兩邊手機都空白不算同一人')
    check(sn.find('沒手機', BR['桃園'], '') is None, '沒有手機時不憑姓名帶入別人的資料')

print('權益書要填的內容都在這一頁')
ks = [k for _, g in sn.COURSE_GROUPS for k in g]
check(sorted(ks) == sorted([r[0] for r in sn.COURSE + sn.MORE['course'] + sn.MORE['course_ck']]), '課程區每個欄位都在其中一個收合小組、不重複')
ks = [k for _, g in sn.MONEY_GROUPS for k in g]
check(sorted(ks) == sorted([r[0] for r in sn.MONEY + sn.MORE['money'] + sn.MORE['money_ck']]), '費用區每個欄位都在其中一個收合小組、不重複')
types = {k: t for g in sn.MORE.values() for k, _, t in g}
fill = lambda t, i: {'check': '1', 'date': f'2027-03-{i % 28 + 1:02d}', 'num': str(100 + i), 'sex': '女'}.get(t, f'內容{i}')
form = {f'f:{k}': fill(t, i) for i, (k, t) in enumerate(types.items())}
form.update({'f:堂數制每週堂數': '2', 'f:補課期限（月）': '3', 'f:第1期學費': '18,000', 'f:第1期時數': '90', 'f:第2期學費': '17000', 'f:第2期時數': '91', 'f:身分證統一編號': 'A123456789'})
base = lambda no, cp: dict(csrf='tok', action='add', no=no, branch=BR[cp], name='全填', day='2026-12-28', phone='0912345678', email='a@b.cc', pay_m=['現金', '刷卡', '轉帳', '銀行分期'], pay_a=['1', '2', '3', '4'],
                           inst_n='4', inst_pay='1', receipt='R1', plan_id=kor['id'], start='2027-01-05', end='2028-01-04', lessons='70', specialist='amy',
                           company='c', jobtitle='j', grade='g', address='d', parent='p', parent_tel='t', score='s', cloud='1', gift='x', gift_n='2')
auto = re.compile(r'^(AI學習系統|(會話課程|全方位課程|多益課程|雅思課程|托福課程|日文N|韓文\d|日文其他|英文其他|模考其他|線上口試|(多益|雅思|托福|日檢|韓檢)模考)|第[3-6]期)')
aids = {}
for no, cp in (('A21311512081', '台北'), ('E21311512082', '新竹'), ('C21311512083', '桃園'), ('D21311512084', '中壢'), ('G21311512085', '南崁')):
    amy.post(P, data=dict(base(no, cp), **form))
    a = one(last()['agr_id'])
    aids[cp], v = a, ag.data_of(a)['v']
    left = [f['label'] for f in ag.fields_of(a['body']) if f['t'] not in ('sign', 'signdate') and not v.get(f['id']) and not auto.match(f['label'])]
    left = [x for x in left if not (x in ag.LEAVE_TERMS or x == '一次全部繳納')]      # 堂數制不能勾請假；有分期就不是一次繳清
    check(not left, f'{cp}版：除了簽名、簽署日期與依班別自動帶入的課程表，沒有空白的欄位 {left}')
v, w = filled(aids['台北']['id']), filled(aids['新竹']['id'])
check((v['身分證統一編號'], v['第1期學費'], v['第2期時數'], v['補課期限（月）'], v['補課開始日'], v['補課結束日']) == ('A123456789', '18000', '91', '3', '2028-01-05', '2028-04-04'), '身分證字號、各期學費時數帶入，補課期間照填的月數算')
check(not any(v.get(x) for x in ag.LEAVE_TERMS), '堂數制的請假兩格不會被勾')
check(w['專員簽名'] == 'amy' and w['分期銀行'] == form['f:貸款機構名稱'] and w['出生年月日'] == form['f:出生年月日'], '新竹版的欄位帶入')
raw = classes.q1('SELECT info FROM student_numbers WHERE agr_id=?', (aids['台北']['id'],))['info'] + aids['台北']['data']
check('A123456789' not in raw, '身分證字號加密存放')
with app.app_context():
    a, b = sn.labels_of(BR['台北']), sn.labels_of(BR['新竹'])
check('身分證統一編號' in a and '性別' not in a and '性別' in b and '第1期學費' not in b and '貸款機構名稱' in b, '畫面依校區的協議書顯示欄位')
amy.post(P, data=dict(dict(csrf='tok', action='add', no='A21311512086', branch=BR['台北'], name='雙修全填', day='2026-12-28', plan_id=two['id'], phone='0933000111'),
                      **{f'start_{g}': '2027-01-01' for g in gs}, **{f'end_{g}': '2027-06-30' for g in gs}, **{f'f:{gs[0]}第1期學費': '9000', f'f:{gs[1]}第1期學費': '8000', f'f:{gs[1]}補課期限（月）': '2', f'f:{gs[1]}堂數制每週堂數': '4'}))
v = filled(last()['agr_id'])
check((v[gs[0] + '第1期學費'], v[gs[1] + '第1期學費'], v[gs[1] + '堂數制每週堂數'], v[gs[1] + '補課結束日']) == ('9000', '8000', '4', '2027-08-31'), '雙修各語言的學費、每週堂數、補課期限分開帶入')

print('協議書尚缺的項目')
n = len(rows())
need = lambda **kw: amy.post(P, data=dict(dict(csrf='tok', action='check', branch=BR['台北'], name='缺', day='2026-12-28', plan_id=kor['id'], start='2027-01-05', pay_m='現金', pay_a='36000', specialist='amy'), **kw)).get_json()
names = lambda **kw: {x['name'] for x in need(**kw)['need']}
b = names()
check({'f:堂數制每週堂數', 'receipt', 'f:註冊金額（計算方式）'} <= b and len(rows()) == n, f'填寫中列出尚缺的項目，不會存檔：{b}')
check('inst_n' not in b and {'inst_n', 'f:貸款機構得收取費用'} <= names(pay_m='momo') and 'f:貸款機構名稱' not in names(pay_m='momo') and 'f:貸款機構名稱' in names(pay_m='銀行分期'), '分期的欄位只在付款方式是分期時才列；MOMO 不用另填貸款機構')
check('f:第1期學費' not in names(branch=BR['新竹']) and 'f:上課教室' in names(branch=BR['新竹']), '依校區的協議書列出')
check({'plan_id', 'pay_a', 'specialist'} <= names(plan_id='', pay_a='', specialist=''), '沒選班別、沒填費用與專員會列出')
check('f:補課期限（月）' not in b and need()['hint'].get('f:補課期限（月）', '').endswith('（依班別）'), '補課期限沒填時依班別帶入，欄位先寫出幾個月')
print('各期學費、時數平均帶入')
hint = lambda **kw: {k[2:]: n for k, n in need(**kw)['hint'].items() if k.endswith(('學費', '時數'))}
three = dict(start='2027-01-01', end='2028-03-31', pay_a='100000', lessons='100')
x = hint(**three)
check([x[f'第{i}期學費'] for i in (1, 2, 3)] == ['33334', '33333', '33333'] and '第4期學費' not in x, f'學費除不盡：各期合計等於總額 {x}')
check(sum(float(x[f'第{i}期時數']) for i in (1, 2, 3)) == 150 and all(float(x[f'第{i}期時數']) % 1.5 == 0 for i in (1, 2, 3)), '時數合計等於總堂數 × 1.5 小時，每期都是整數堂')
base = sum(n for n in ap.rows_of(kor).values())
x = hint(start='2027-01-01', end='2028-03-31')
check(sum(float(x[f'第{i}期時數']) for i in (1, 2, 3)) == base * 1.5, '沒填堂數時依班別，和協議書課程表的堂數一致')
check(not {'f:第1期學費', 'f:第3期時數'} & names(**three), '自動帶入的不列為尚缺')
x = hint(**three, **{'f:第1期學費': '50000', 'f:第2期時數': '60'})
check('第1期學費' not in x and (x['第2期學費'], x['第3期學費']) == ('25000', '25000') and float(x['第1期時數']) + float(x['第3期時數']) + 60 == 150, '自己填了一期，其他期平均分剩下的')
check({'f:第2期學費'} <= names(**three, **{'f:第1期學費': '100001'}) and 'f:第1期學費' in names(pay_a=''), '超過總額或沒填費用時不分，列為尚缺')
dual_id, ds = next((i, list(d)) for i, d in ap.plan_langs().items())
d2 = {**{f'start_{g}': '2027-01-01' for g in ds}, f'end_{ds[0]}': '2027-12-31', f'end_{ds[1]}': '2027-06-30', **{f'lessons_{g}': '40' for g in ds}}
x = hint(plan_id=dual_id, pay_a='90001', **d2)
fees = [x[ds[0] + '第1期學費'], x[ds[0] + '第2期學費'], x[ds[1] + '第1期學費']]
check(sum(map(int, fees)) == 90001 and max(map(int, fees)) - min(map(int, fees)) <= 1, f'雙修：每一期相同、兩個語言合計等於總額 {fees}')
amy.post(P, data=dict(dict(csrf='tok', action='add', no='A21311512095', branch=BR['台北'], name='平均生', day='2026-12-28', plan_id=kor['id'], pay_m='現金'), **three))
av, aa = filled(last()['agr_id']), last()
check([av[f'第{i}期學費'] for i in (1, 2, 3)] == ['33334', '33333', '33333'] and not av.get('第4期學費') and sum(float(av[f'第{i}期時數']) for i in (1, 2, 3)) == 150, '建立協議書後各期學費、時數已帶入')
amy.post(P, data=dict(csrf='tok', action='edit', id=aa['id'], no=aa['no'], branch=aa['branch'], name=aa['name'], day=aa['day'], pay_m='現金', pay_a='90000'))
check([filled(aa['agr_id'])[f'第{i}期學費'] for i in (1, 2, 3)] == ['30000'] * 3, '之後改實收費用，尚未簽署的協議書各期學費跟著重算')

types_all = dict(types, **dict((k, t) for k, _, t in sn.TERM))
def complete(no, cp, **kw):
    """只填「尚缺」列出的項目，填到清單清空再建立。"""
    d = dict(dict(csrf='tok', action='check', no=no, branch=BR[cp], name='照清單填', day='2026-12-28', plan_id=kor['id'], start='2027-01-05', pay_m='現金', pay_a='36000', specialist='amy'), **kw)
    for _ in range(6):
        left = amy.post(P, data=d).get_json()['need']
        if not left:
            break
        d.update({x['name']: {'check': '1', 'date': '2027-03-01', 'num': '5'}.get(types_all.get(x['name'].split(':')[-1]), '6') for x in left})
    h = amy.post(P, data=dict(d, action='add'), follow_redirects=True).get_data(as_text=True)
    return left, h, filled(last()['agr_id'])
amy.get(P)      # 前面累積的訊息先看完
left, h, v = complete('A21311512087', '台北')
check(not left and '內容已齊全' in h and '協議書尚缺' not in h, '照清單填完，建立後顯示內容已齊全')
check(v['補課期限（月）'] and v['補課結束日'] and v['一次繳納期限'] == '2026-12-28' and v['第1期學費'] and v['收據編號'], '補課期限、一次繳納期限自動帶入')
left, h, v = complete('E21311512088', '新竹', pay_m='轉帳')
check(not left and v['轉帳（契約）'] and v['轉帳金額（契約）'] == '36000' and v['科目每週時數'] == v['每週授課時數'], '新竹版：轉帳有欄位，每週時數填一處就好')
h = amy.post(P, data=dict(csrf='tok', action='add', no='A21311512089', branch=BR['台北'], name='缺很多', day='2026-12-28', plan_id=kor['id'], start='2027-01-05'), follow_redirects=True).get_data(as_text=True)
check(last()['name'] == '缺很多' and '協議書尚缺：' in h and '收據編號' in h, '還有缺的也可以建立，建立後列出缺哪些')

print('修改與作廢')
r1 = rows()[0]
ed = lambda r, **kw: amy.post(P, data=dict(dict(csrf='tok', action='edit', id=r['id'], no=r['no'], branch=r['branch'], name=r['name'], day=r['day'], phone='0912345678'), **kw), follow_redirects=True).get_data(as_text=True)
check('測試甲' in amy.get(f"{P}?edit={r1['id']}").get_data(as_text=True), '修改頁帶出原本內容')
ed(r1, name='測試乙', branch=BR['桃園'], no='C21311512041', phone='0900111222')
check((rows()[0]['name'], rows()[0]['no'], rows()[0]['course']) == ('測試乙', 'C21311512041', 'kor'), '可以改學號與校區，以前填的方案簡稱保留')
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

print('各入口帶入的內容一致')
full = dict(info, phone='0912345678', plan_id=kor['id'], hours='189小時', note='備註甲', specialist='amy', pay_m=['momo', '現金'], pay_a=['36000', '800'], inst_n='20')
ref = {}
for i, cp in enumerate(('台北', '新竹', '桃園', '中壢', '南崁')):
    L = sn.LETTERS[cp]
    with app.app_context():
        t = sn.template_of(BR[cp])['id']
    amy.post(P, data=dict(dict(csrf='tok', action='add', no=f'{L}213115121{i}1', branch=BR[cp], name='入口生', day='2026-12-28'), **full))
    v1 = filled(last()['agr_id'])
    # 先只新增學號，再從協議書頁「選擇學員」
    add(amy, f'{L}213115121{i}2', cp, '入口生', **full)
    r = last()
    v2 = filled(int(amy.post(A, data=dict(csrf='tok', template=t, reg=r['id'])).location.rsplit('/', 1)[1]))
    # 先只新增學號，協議書頁自行填寫姓名、手機
    add(amy, f'{L}213115121{i}3', cp, '入口生', **full)
    v3 = filled(int(amy.post(A, data=dict(csrf='tok', template=t, branch=BR[cp], name='入口生', phone='0912345678')).location.rsplit('/', 1)[1]))
    # 先只新增學號，學員資料另外建，再從學員頁建立
    add(amy, f'{L}213115121{i}4', cp, '入口生', **full)
    with classes.Tx() as c:
        lid = c.execute("INSERT INTO learners (student_no, name, phone, email, branch, status) VALUES (?,'入口生','0912345678','',?,'active')", (last()['no'], BR[cp])).lastrowid
    v4 = filled(int(amy.post(A, data=dict(csrf='tok', template=t, branch=BR[cp], name='入口生', phone='0912345678', learner=lid)).location.rsplit('/', 1)[1]))
    drop = lambda v: {k: x for k, x in v.items() if not k.startswith('學員編號')}
    diff = [k for v in (v2, v3, v4) for k in set(drop(v1)) | set(drop(v)) if drop(v1).get(k) != drop(v).get(k)]
    check(len(v1) > 20 and not diff and last()['agr_id'], f'{cp}：四種建立方式帶入的內容相同 {diff or ""}')
h = amy.get(f"{A}/{last()['agr_id']}").get_data(as_text=True)
check('專員：amy' in h and '時數／堂數：189小時' in h and '備註：備註甲' in h, '協議書上沒有欄位的專員、時數、備註，協議書頁上方看得到')

print('從學員頁建立：方案、期間、堂數、贈課一起帶入')
def by_learner(plan, cp='台北', **kw):
    amy.post('/admin/classes/learner/new', data=dict(dict(csrf='tok', name='學員頁' + str(len(classes.q('SELECT id FROM learners'))), student_no='', branch=BR[cp], phone='0966000111', status='active', specialist='小美', plan_id=plan['id'], start='2027-01-05', end='2027-09-04'), **kw))
    l = classes.q1('SELECT * FROM learners ORDER BY id DESC LIMIT 1')
    with app.app_context():
        t = sn.template_of(BR[cp])['id']
    aid = int(amy.post(A, data=dict(csrf='tok', template=t, branch=l['branch'], name=l['name'], phone=l['phone'], learner=l['id'])).location.rsplit('/', 1)[1])
    return l, one(aid), filled(aid)
l, a, v = by_learner(kor, gift='6', gift_cloud='9')
with app.app_context():
    t = ap.terms(ag.fields_of(a['body']), ag.data_of(a)['v'], ag._load(a['plan_opt']))
    want = sum(x or 0 for x in ap.rows_of(kor).values())
check(a['plan_id'] == kor['id'] and (t['start'], t['end']) == ('2027-01-05', '2027-09-04') and sum(t['lessons'].values()) == want > 0, f"班別、期間、堂數帶入 {t['lessons']}")
check((v.get('雲端課堂數'), v.get('贈送課程堂數'), v.get('贈送課程內容')) == ('9', '6', '韓文課程') and v.get('第1期開始日') == '2027-01-05' and v.get('AI學習系統 韓檢') == '1', '贈課、贈送雲端課、各期期間、AI學習系統帶入')
l, a, v = by_learner(two)
check(all(v.get(g + '修業開始日') == '2027-01-05' and v.get(g + '修業結束日') == '2027-09-04' for g in gs), '雙修各語言期間分開帶入')
l, a, v = by_learner(kor, cp='新竹')
check(v.get('專員簽名') == '小美' and v.get('班別名稱') == kor['name'] and a['plan_id'] == kor['id'], '新竹版帶入專員、班別')
for p in plans:      # 每一種班別都不能出錯
    l, a, v = by_learner(p)
    if a['plan_id'] != p['id']:
        check(False, f"從學員頁建立時班別沒有帶入：{p['name']}")
l, a, v = by_learner(kor)
with app.app_context(), classes.Tx() as c:
    classes.give_plan(c, l['id'], two['id'], date(2027, 3, 1), by='amy')
with app.app_context():
    b = classes.q('SELECT id FROM agr_templates ORDER BY id')[0]['id']
aid = int(amy.post(A, data=dict(csrf='tok', template=b, branch=l['branch'], name=l['name'], phone=l['phone'], learner=l['id'])).location.rsplit('/', 1)[1])
check(one(aid)['plan_id'] == two['id'], '有兩個方案時帶入最近加入的')

print('建立協議書後才選班別')
eng = next(p for p in plans if any(k in ('全方位課程', '雅思課程') for k in ap.rows_of(p)) and p['id'] not in dual)
h = amy.post(P, data={'csrf': 'tok', 'action': 'add', 'no': 'A21311512190', 'branch': BR['台北'], 'name': '晚選', 'day': '2026-12-28', 'phone': '0912345678', 'f:程度': '中級'}, follow_redirects=True).get_data(as_text=True)
check('尚未選擇班別' in h, '沒選班別就建立協議書時提醒')
aid = last()['agr_id']
amy.post(f'{A}/{aid}', data=dict(csrf='tok', action='plan', plan_id=eng['id'], start='2027-01-05'))
check('中級' in [x for k, x in filled(aid).items() if k.endswith(' 程度')], '之後選班別時，先前填的程度補進課程表')

print('建立協議書後在新增學號修改')
amy.post(P, data=dict(dict(csrf='tok', action='add', no='A21311512191', branch=BR['台北'], name='改前', day='2026-12-28', pay_m='現金', pay_a='500', phone='0912345678')))
r = last()
aid = r['agr_id']
ed(r, name='改後', pay_m='轉帳', pay_a='900')
v = filled(aid)
check((one(aid)['name'], v['姓名'], v.get('現金'), v.get('轉帳金額'), v['繳費總金額']) == ('改後', '改後', None, '900', '900'), '姓名、費用改了，尚未簽署的協議書跟著換')
with classes.Tx() as c:
    a = one(aid)
    d = ag.data_of(a)
    for f in ag.fields_of(a['body']):
        if f['label'] == '繳費總金額':
            d['v'][f['id']] = '777'
    c.execute('UPDATE agreements SET data=? WHERE id=?', (ag.pack(d), aid))
h = ed(last(), pay_m='轉帳', pay_a='1000')
check(filled(aid)['繳費總金額'] == '777' and filled(aid)['轉帳金額'] == '1000' and '沒有變動' in h and '繳費總金額' in h, '工作人員在協議書上另外改過的不蓋掉，並提醒核對')
with classes.Tx() as c:
    c.execute("UPDATE agreements SET status='signed' WHERE id=?", (aid,))
old = one(aid)['data']
ed(last(), name='簽後改', pay_m='轉帳', pay_a='5')
check(one(aid)['data'] == old and one(aid)['name'] == '改後', '已簽署的協議書完全不動')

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
