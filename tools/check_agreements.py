"""檢查線上協議書・權益書（agreements.py，2026-12-24 使用者要求）。

用法：python tools/check_agreements.py

資料庫、帳號檔、加密金鑰、上傳檔案都用暫存資料夾，不會動到真的資料。檢查：
範本內容與空格、內文清理（script、事件屬性擋掉）、建立與填寫、改內文、簽署（必填、未滿 18 歲、假簽名、內容更新過、重複送出）、
個資加密、簽署後連結不再顯示內容、自動歸入學員（姓名＋手機或電子郵件，兩位符合時不自動）、退回重簽留底、作廢、
上傳權益書（種類、加密、列印）、紙本已簽、學生端查看與開關、別的學生看不到、唯讀與教師權限、校區限制、csrf。
"""
import io
import json
import os
import shutil
import re
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='agr_check_')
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
from cryptography.fernet import Fernet  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

key = Fernet(Fernet.generate_key())
staff_hr.fernet = lambda: key
ag.file_dir = lambda: tmp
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
    return dict(name=name, role=role, password_hash=generate_password_hash('x' * 10), active=True, version='v-' + name,
                must_change=False, created_at='2026-12-01', last_login='', **kw)


with open(os.path.join(tmp, 'admin.json'), 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': user('admin', 'boss', owner=True), 'amy': user('staff', 'amy', student_campuses=[]), 'ro': user('viewer', 'ro', student_campuses=[]),
                         'tpe': user('staff', 'tpe'), 'zl': user('viewer', 'zl'), 'two': user('staff', 'two'), 'non': user('staff', 'non'), 'mgr': user('admin', 'mgr'),
                         'tea': user('teacher', 'tea'), 'hsin': user('staff', 'hsin', student_campuses=['新竹'])}}, f)
with classes.Tx() as c:
    for k in ('open', 'staff_open'):
        c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (k, '1'))


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'], s['admin'], s['admin_csrf'], s['admin_at'] = name, 'v-' + name, 'tok', time.time()
    return c


boss, amy, ro, tea, hsin, anon = [staff(n) for n in ('boss', 'amy', 'ro', 'tea', 'hsin')] + [app.test_client()]
P = '/admin/classes/agreements'
TPE = next(b['name'] for b in classes.branches() if classes.campus_of(b['name']) == '台北')
PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
row = lambda i: classes.q1('SELECT * FROM agreements WHERE id=?', (i,))

print('範本與內文')
t = classes.q1('SELECT * FROM agr_templates')
FIRST = t['body']      # 後面的檢查會改這份範本，先留原本的
fs = ag.fields_of(t['body'])
check(t['body'].count('class="pg"') == 3 and '[[' not in t['body'] and len({f['id'] for f in fs}) == len(fs), f'三頁範本已匯入，{len(fs)} 個空格代號不重複')
check(ag.clean(t['body']) == t['body'], '重複清理內容不變')
x = ag.clean('<p onclick="a()" style="x">甲<script>alert(1)</script><img src=x onerror=a()><b>乙</b><span class="f" data-t="sign" data-who="o" data-label=\'a"><i>\'>x</span><a href="javascript:1">丙</a>')
check('script' not in x and 'on' not in x.split('<span')[0] and 'href' not in x and 'data-who="s"' in x and len(ag.fields_of(x)) == 1 and x.endswith('</p>'), '內文只留允許的標籤，簽名一定是學生')
check('<i>' not in ag.render(x, {}, 'sign').replace('<i></i>', ''), '空格名稱有跳脫')

print('後台')
check(amy.get(P).status_code == 200 and ro.get(P).status_code == 200, '工作人員、唯讀人員打得開清單')
check(anon.get(P).status_code == 302 and tea.get(P).status_code == 302, '沒登入、教師看不到')
new = dict(csrf='tok', template=t['id'], branch=TPE, name='測試甲', phone='0912-345-678', email='A@example.com')
check(ro.post(P, data=new).status_code == 403 and amy.post(P, data=dict(new, csrf='x')).status_code == 400, '唯讀與沒有 csrf 不能建立')
r = amy.post(P, data=new)
aid = int(r.location.rsplit('/', 1)[1])
a = row(aid)
U, S = f'{P}/{aid}', f"/agreement/{a['token']}"
l_ = amy.get(P).get_data(as_text=True)
l_ = l_[l_.index('<div class="row-act">'):]
l_ = l_[:l_.index('</td>')]
check(l_.count('cx-btn') == 1 and '填寫・傳連結' in l_.split('<details')[0] and all(x in l_.split('rm-list')[1] for x in ('列印', 'data-copy-next', '/delete')),
      '清單每列只有一顆按鈕，列印、複製、刪除收在「⋯」')
l_ = ro.get(P).get_data(as_text=True)
check('data-copy-next data-url' not in l_ and f'{U}/delete' not in l_, '唯讀人員的「⋯」沒有複製與刪除')
html = amy.get(U).get_data(as_text=True)
check(a['email'] == 'a@example.com' and S in html and '0912-345-678' in html, '建立後有簽署連結，手機已代填')
h = hsin.get(U).get_data(as_text=True)
check('測試甲' in h and '僅供查看與列印' in h and a['token'] not in h and 'data-auto' not in h and '測試甲' in hsin.get(P).get_data(as_text=True), '別校區的帳號看得到內容，不能填寫，也不給簽署連結')
of = next(f for f in fs if f['who'] == 'o' and f['t'] == 'date')
save = lambda c, i, **kw: c.post(f'{P}/{i}/save', data=dict(csrf='tok', payload=json.dumps(kw)))
check(save(amy, aid, rev=1, values={of['id']: '2026-12-24', 'zzz': '1'}).json['ok'], '儲存櫃台欄位')
check(save(amy, aid, rev=1, body=row(aid)['body']).status_code == 409 and save(amy, aid, rev=1).status_code == 409, '別人改過就不能用舊頁面蓋掉內文')
of2 = next(f for f in fs if f['who'] == 'o' and f['t'] == 'text')
r_ = save(amy, aid, rev=1, values={of['id']: '', of2['id']: '舊頁面填的'})
check(r_.json['ok'] and r_.json['rev'] == row(aid)['rev'] and ag.data_of(row(aid))['v'].get(of['id']) == '2026-12-24' and ag.data_of(row(aid))['v'].get(of2['id']) == '舊頁面填的',
      '系統更新後，還開著的舊頁面填的內容照樣存得進去，空白不蓋掉已存的')
r_ = save(amy, aid, rev=1, changed=1, values={of2['id']: ''})
check(r_.json['ok'] and ag.data_of(row(aid))['v'].get(of['id']) == '2026-12-24' and not ag.data_of(row(aid))['v'].get(of2['id']),
      '新版頁面只送改過的空格：沒碰的不被舊畫面蓋回去，清空的照樣清空')
js_ = open(os.path.join(ROOT, 'static', 'agreement.js'), encoding='utf-8').read() if 'ROOT' in dir() else open('static/agreement.js', encoding='utf-8').read()
check('changed: 1' in js_ and 'base[k]' in js_, '填寫頁只送改過的空格')
with ag.Tx() as c_:
    c_.execute('UPDATE agreements SET rev=2 WHERE id=?', (aid,))
check('115年12月24日' in anon.get(S).get_data(as_text=True) and 'zzz' not in ag.data_of(row(aid))['v'], '學生看得到櫃台填的日期（民國年），不收不存在的欄位')
body2 = row(aid)['body'].replace('非常開心', '這份改過內文，非常開心')
check(save(amy, aid, rev=2, body=body2).json['ok'] and '這份改過內文' in anon.get(S).get_data(as_text=True)
      and '這份改過內文' not in classes.q1('SELECT body FROM agr_templates')['body'], '可以只改這一份的內文')
check(save(amy, aid, rev=3, body='<p>沒有簽名處</p>').status_code == 400, '刪光簽名處擋下')
check(ag.data_of(row(aid))['v'].get(of['id']) == '2026-12-24', '改內文後填過的欄位還在')

print('學生簽署')
fs = ag.fields_of(row(aid)['body'])
vals = {f['id']: {'text': '測試甲', 'area': 'x', 'date': '2026-12-24', 'check': '1'}.get(f['t'], '') for f in fs if f['who'] == 's' and (f['req'] == '1' or f['key'] in ('id_no', 'address'))}
for f in fs:
    if f['key'] in ('phone', 'id_no') and f['id'] in vals:
        vals[f['id']] = {'phone': '0912345678', 'id_no': 'A123456789'}[f['key']]
signs = {f['id']: PNG for f in fs if f['t'] == 'sign' and f['req'] == '1'}
good = dict(rev=3, values=dict(vals, **{of['id']: '2030-01-01'}), signs=signs, email='a@example.com', minor=False, agree=True)
stu = app.test_client()
page = stu.get(S)
check(page.headers['Cache-Control'].endswith('no-store') and 'noindex' in page.headers['X-Robots-Tag'], '簽署頁不快取、不收錄')
check(page.get_data(as_text=True).count('data-t="sign"') == sum(f['t'] == 'sign' for f in fs), '每個簽名處都有按鈕')
post = lambda **kw: stu.post(S, json=dict(good, **kw))
check(post(signs={}).status_code == 400 and post(values={f['id']: '' for f in fs if f['key'] == 'phone'}).status_code == 400 and post(agree=False).status_code == 400 and post(email='x').status_code == 400, '少簽名、少填、沒勾同意、信箱不對都擋下')
check(post(signs={k: 'data:image/png;base64,AAAA' for k in signs}).status_code == 400, '不是圖片的簽名不收')
kid_f = [f for f in fs if ag.guardian(f)]
check(len(kid_f) >= 4 and not any(ag.must(f) for f in kid_f) and not ag.missing(row(aid)['body'], {'v': good['values'], 's': signs}), '法定代理人的簽名與資料一律選填')
check(ag.missing(row(aid)['body'], {'v': good['values'], 's': {}}), '學生本人簽名仍必填')
check(post(rev=1).status_code == 409, '內容更新過要重新整理')
lid = None
with classes.Tx() as c:
    ins = lambda n, p, e, st='active': c.execute("INSERT INTO learners (name, phone, email, branch, status) VALUES (?,?,?,?,?)", (n, p, e, TPE, st)).lastrowid
    other = ins('測試乙', '0912345678', '')
check(post().json['ok'], '填齊後送出成功')
a, d = row(aid), ag.data_of(row(aid))
check(a['status'] == 'signed' and a['digest'] and d['v'][of['id']] == '2026-12-24', '狀態已簽署，學生不能改櫃台欄位')
check(any(d['v'].get(f['id']) == classes.today().isoformat() for f in fs if f['t'] == 'signdate'), '簽署日期自動帶入')
check('A123456789' not in a['data'] and 'image/png' not in a['data'], '填寫內容與簽名加密存放')
check(post().status_code == 409, '不能重複送出')
check(save(amy, aid, rev=a['rev'], values={of['id']: '2027-01-01'}).status_code == 409 and tuple(row(aid)) == tuple(a), '已簽署的不能再修改')
check('A123456789' in stu.get(S + '?print=1').get_data(as_text=True) and 'A123456789' not in anon.get(S + '?print=1').get_data(as_text=True), '簽完只有同一個瀏覽器看得到內容')
done = stu.get(S).get_data(as_text=True)
with classes.Tx() as c:      # 櫃台填的學員編號、課程名稱
    k = {f['key']: f['id'] for f in fs if f['who'] == 'o'}
    dd = ag.data_of(a)
    c.execute('UPDATE agreements SET data=? WHERE id=?', (ag.pack(dict(dd, v=dict(dd['v'], **{k['student_no']: 'T001', k['course']: 'TE全方位192堂+JPN5-N3'}))), aid))
REG = f'/register?agr={aid}'
rp = stu.get(REG).get_data(as_text=True)
check('最後一步：設定登入密碼' in done and all(f'value="{x}"' in rp for x in ('T001', '測試甲', 'a@example.com', '0912345678')) and '<option value="台北" selected>' in rp
      and all(f'value="{x}" checked' in rp for x in ('toeic', 'japanese')) and rp.count(' checked') == 2 and 'A123456789' not in rp, '簽完同一頁設定密碼；開註冊頁也會帶入協議書填過的資料')
check(all('測試甲' not in x and '已帶入' not in x for x in (anon.get(REG).get_data(as_text=True), stu.get('/register').get_data(as_text=True))), '別的瀏覽器、直接開註冊頁不帶入')
with classes.Tx() as c:
    c.execute('UPDATE agreements SET data=? WHERE id=?', (a['data'], aid))
check(a['learner_id'] is None, '只有手機相同、姓名不同不會自動歸入')
check('新收到' in amy.get(P).get_data(as_text=True) and '新簽署協議書' in amy.get('/admin/').get_data(as_text=True), '後台顯示新收到')
check('測試甲' in amy.get(U + '/print').get_data(as_text=True) and amy.get(U).status_code == 200, '後台可列印')
check(row(aid)['seen_at'], '看過後不再標新收到')

print('自動歸入學員')
with app.app_context():
    from app import Student, db
    s1 = Student(token='agr-t1', name='測試甲', email='a@example.com', phone='0912345678', status='active', campus='台北', password_hash='x')
    s2 = Student(token='agr-t2', name='別人', email='b@example.com', status='active', campus='台北', password_hash='x')
    db.session.add_all([s1, s2])
    db.session.commit()
    sid, sid2 = s1.id, s2.id
with classes.Tx() as c:
    lid = ins('測試 甲', '+886 912 345 678', 'a@example.com')
lp = f'/admin/classes/learner/{lid}'
h = amy.get(lp).get_data(as_text=True)
check(row(aid)['learner_id'] == lid and 'id="agreements"' in h and U in h, '學員資料建立後自動帶入學員資訊')
check(classes.q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='協議書'", (lid,)) is not None, '異動紀錄有記')


def student(i):
    import accounts
    c = app.test_client()
    with app.app_context():
        tag = accounts.pw_tag(db.session.get(Student, i))
    with c.session_transaction() as ss:
        ss['student_id'], ss['student_pw'] = i, tag
    return c


up = lambda name, raw=b'%PDF-1.4 x': amy.post(lp + '/agreement-file', data=dict(csrf='tok', file=(io.BytesIO(raw), name)), content_type='multipart/form-data')
up('權益書.pdf')
up('bad.html')
up('空.pdf', b'')
fl = classes.q('SELECT * FROM agr_files')
check(len(fl) == 1 and b'%PDF' not in open(os.path.join(tmp, fl[0]['file']), 'rb').read(), '上傳權益書：只收允許的種類，檔案加密')
F = f"/admin/classes/agreement-file/{fl[0]['id']}"
check(amy.get(F).data.startswith(b'%PDF') and '列印' in amy.get(F + '?print=1').get_data(as_text=True) and hsin.get(F).status_code == 200
      and hsin.post(lp + '/agreement-file', data=dict(csrf='tok', delete=fl[0]['id'])).status_code == 404, '可查看、列印（不限校區），別校區不能刪除')

FL = lambda who, **kw: who.get(P, query_string=dict(kw, tab='files')).get_data(as_text=True)
h = FL(hsin)
check(f"{F}?print=1&amp;list=1" in h and '權益書.pdf' in h and TPE in h and 'name="delete"' not in h and lp not in h, '上傳檔案：別校區看得到清單，沒有刪除、不連到學員頁')
check('權益書.pdf' in FL(hsin, q='權益書', branch=TPE) and '權益書.pdf' not in FL(hsin, q='查無此人') and '權益書.pdf' in FL(ro), '上傳檔案可搜尋、依校區篩選，唯讀人員也看得到')
check('tab=files' in hsin.get(F + '?print=1&list=1').get_data(as_text=True) and anon.get(F).status_code == 302 and tea.get(F).status_code == 302, '從清單打開後返回清單；沒登入、教師打不開')

print('學生端')
me, him = student(sid), student(sid2)
PROF, MINE, MF = f'/classes/{sid}/profile/agreements', f'/classes/{sid}/agreement/{aid}', f"/classes/{sid}/agreement-file/{fl[0]['id']}"
h = me.get(PROF).get_data(as_text=True)
check('id="agreements"' in h and MINE in h and MF in h and '權益書.pdf' in h, '個人資料有協議書分頁，列出協議書與權益書')
body = h[h.index('id="notice"'):].split('</section>')[0]
check('一般注意事項' in body and '聲明事項' in body and '酌收工本費20元' in body and '<span class="f"' not in body and '親筆簽名 ' not in body
      and '服務契約書2-1' not in body and 'A123456789' not in body and '修業期間' not in body, '學員須知：只有協議書第一張的條文，沒有簽名欄與個人資料')
seed = open(ag.SEED, encoding='utf-8').read().split('<div class="pg">')[1]
check(all(x in body for x in re.findall(r'<p class="li">(.*?)</p>', seed)), '學員須知：條文逐字與協議書第一張相同')
nh = str(ag.notice_of('新竹站前校'))
check('酌收工本費100元' in nh and '以新竹分校服務契約條文為準' in nh and str(ag.notice_of('')) == str(ag.notice_of(TPE)) != nh, '學員須知：新竹學員看新竹版，其他用一般版')
h2 = app.test_client().get('/classes/1/profile').get_data(as_text=True)
check('學員須知' in h2 and '尚無協議書' not in h2, '沒有協議書的學生也看得到學員須知')
check('A123456789' in me.get(MINE).get_data(as_text=True) and me.get(MF).data.startswith(b'%PDF'), '學生可查看、列印')
check(him.get(MINE).status_code == 302 and him.get(f'/classes/{sid2}/agreement/{aid}').status_code == 404
      and him.get(f"/classes/{sid2}/agreement-file/{fl[0]['id']}").status_code == 404 and anon.get(MINE).status_code == 302, '別的學生、沒登入看不到')
check(amy.post(P, data=dict(csrf='tok', action='hide')).status_code == 403 and ag.student_visible(), '只有管理者能切換學生端顯示')
boss.post(P, data=dict(csrf='tok', action='hide'))
h = me.get(PROF, follow_redirects=True).get_data(as_text=True)
check('id="agreements"' not in h and '我的協議書' not in h and '權益書.pdf' not in h and '一般注意事項' in h and me.get(MINE).status_code == 404 and me.get(MF).status_code == 404, '開關關閉：學生端看不到自己的協議書，網址也打不開；學員須知照常')
check(amy.get(lp).status_code == 200 and amy.get(U).status_code == 200 and '個人資料 → 學員須知' not in stu.get(S).get_data(as_text=True), '開關關閉：後台與簽署連結照常')
boss.post(P, data=dict(csrf='tok', action='show'))
check(me.get(MINE).status_code == 200, '開關開啟後恢復')
check(app.test_client().get('/dashboard/1').status_code == app.test_client().get('/dashboard/1').status_code == 200, '主管分享連結 /dashboard/1 照常')

print('退回重簽、作廢、從學員頁建立')
amy.post(U, data=dict(csrf='tok', action='reopen'))
old = classes.q1('SELECT * FROM agreements WHERE copy_of=?', (aid,))
check(row(aid)['status'] == 'open' and row(aid)['token'] == a['token'] and not ag.data_of(row(aid))['s'] and old['status'] == 'void'
      and ag.data_of(old)['s'] and old['digest'] == a['digest'], '退回重簽：同一連結重簽，原簽署版本留底')
check(anon.get(S).status_code == 200 and f'/agreement/{old["token"]}' not in amy.get(lp).get_data(as_text=True), '留底版本不混進學員資訊')
amy.post(U, data=dict(csrf='tok', action='void'))
check('已失效' in anon.get(S).get_data(as_text=True) and stu.post(S, json=good).status_code == 404 and MINE not in me.get(PROF).get_data(as_text=True), '作廢後連結失效')
r = amy.post(P, data=dict(new, learner=lid))
i2 = int(r.location.rsplit('/', 1)[1])
check(row(i2)['learner_id'] == lid and row(i2)['token'] in me.get(PROF).get_data(as_text=True), '從學員頁建立直接歸入，學生端可點選簽名')
with classes.Tx() as c:
    ins('雙胞', '0955555555', ''), ins('雙胞', '0955555555', '')
i3 = int(amy.post(P, data=dict(new, name='雙胞', phone='0955555555', email='')).location.rsplit('/', 1)[1])
amy.get(P)
check(row(i3)['learner_id'] is None and amy.get(f'{P}/{i3}').get_data(as_text=True).count('歸入 雙胞') == 2, '有兩位符合時不自動，由工作人員指定')
amy.post(f'{P}/{i3}', data=dict(csrf='tok', action='link', learner=other))
check(row(i3)['learner_id'] == other, '手動指定學員')

print('範本')
T = f"{P}/template/{t['id']}"
check(amy.get(T).status_code == 200 and ro.get(P + '/9999').status_code == 404, '範本修改頁打得開')
r = amy.post(T, data=dict(csrf='tok', payload=json.dumps(dict(rev=t['updated_at'], name='新名稱', body=t['body'].replace('非常開心', '範本改過')))))
check(r.json['ok'] and '範本改過' in classes.q1('SELECT body FROM agr_templates')['body'] and '範本改過' not in row(i3)['body'], '改範本不影響已建立的協議書')
check(amy.post(T, data=dict(csrf='tok', payload=json.dumps(dict(rev='x', name='a', body=t['body'])))).status_code == 409, '範本被別人改過會提醒')
n_t = classes.q1('SELECT COUNT(*) n FROM agr_templates')['n']
amy.post(T, data=dict(csrf='tok', action='copy'))
check(classes.q1('SELECT COUNT(*) n FROM agr_templates')['n'] == n_t + 1, '可複製成其他校區的範本')
amy.post(lp + '/agreement-file', data=dict(csrf='tok', delete=fl[0]['id']))
check(not os.path.exists(os.path.join(tmp, fl[0]['file'])) and me.get(MF).status_code == 404, '刪除權益書檔案')

ID = '　身分證字號：' + ag._field_html(dict(id='f9001', t='text', who='s', req='1', key='id_no', w=9, label='身分證字號'))
with classes.Tx() as c:
    c.execute("DELETE FROM settings WHERE key='agr_no_id_v1'")
    before = c.execute('SELECT body FROM agr_templates WHERE id=?', (t['id'],)).fetchone()[0]
    c.execute('UPDATE agr_templates SET body=? WHERE id=?', (before.replace('　填單日期：', ID + '　填單日期：'), t['id']))
    c.execute("UPDATE agreements SET body=REPLACE(body, '　填單日期：', ? || '　填單日期：'), status=CASE id WHEN ? THEN 'open' ELSE 'signed' END", (ID, i3))
ag.init_db()
check(classes.q1('SELECT body FROM agr_templates WHERE id=?', (t['id'],))['body'] == before and '身分證統一編號' in before, '範本拿掉第一頁的身分證字號，第三頁不動')
check('f9001' not in row(i3)['body'] and 'f9001' in row(i2)['body'], '尚未簽署的一起拿掉，已簽署的內容不動')

print('學員頁：已有協議書就不再新增')
with classes.Tx() as c:
    n1 = c.execute("INSERT INTO learners (name, branch, status) VALUES ('新增測試', ?, 'active')", (TPE,)).lastrowid
    c.execute("INSERT INTO agreements (token, title, body, branch, name, status, learner_id, created_at) VALUES ('nn', '約', '', ?, '新增測試', 'void', ?, '2026-12-01 10:00')", (TPE, n1))
add = lambda: [w in amy.get(f'/admin/classes/learner/{n1}').get_data(as_text=True) for w in ('建立線上協議書', '上傳其他檔案', '上傳權益書')]
got = [add()]
for st in ('open', 'signed'):
    with classes.Tx() as c:
        c.execute("UPDATE agreements SET status=? WHERE token='nn'", (st,))
    got.append(add())
check(got == [[True, False, True], [False, True, True], [False, True, True]], '沒有或已作廢時可建立；待簽署、已簽署時不顯示建立')
print('方案、堂數、期間錄入學員資料')
with classes.Tx() as c:
    c.execute('DELETE FROM agreements')
P1 = classes.q1("SELECT * FROM plans WHERE name='N5-N4'")
P2 = classes.q1("SELECT * FROM plans WHERE name='TE全方位192+KOR1-3'")
P3 = classes.q1("SELECT * FROM plans WHERE name='TE全方位12M不限'")
cards = lambda i: [x for x in classes.cards_of(i)]


def make(name, phone, email, **kw):
    return int(amy.post(P, data=dict(new, name=name, phone=phone, email=email, **kw)).location.rsplit('/', 1)[1])


def act(i, **kw):
    return amy.post(f'{P}/{i}', data=dict(dict(csrf='tok'), **kw))


def put(i, **labels):
    a = row(i)
    got = {}
    for f in ag.fields_of(a['body']):
        if f['label'] in labels:
            got[f['id']] = labels[f['label']]
    return save(amy, i, rev=a['rev'], values=got).json['ok']


def labels(i):
    a = row(i)
    v = ag.data_of(a)['v']
    out = {f['label']: v.get(f['id'], '') for f in ag.fields_of(a['body'])}
    if '修業開始日' not in out:      # 雙修：整份的那一行已拿掉，整份期間＝各語言最早開始日～最晚結束日
        t = ag.ap.terms(ag.fields_of(a['body']), v, json.loads(a['plan_opt'] or '{}'))
        out.update({'修業開始日': t['start'], '修業結束日': t['end']})
    return out


def sign(i, name, phone, email):
    a = row(i)
    fs = ag.fields_of(a['body'])
    vals = {}
    for f in fs:
        if f['who'] == 's' and f['req'] == '1':
            vals[f['id']] = {'name': name, 'phone': phone, 'id_no': 'A123456789'}.get(f['key'], {'date': '2000-01-01', 'check': '1'}.get(f['t'], 'x'))
    return app.test_client().post(f"/agreement/{a['token']}", json=dict(rev=a['rev'], values=vals, email=email, minor=False, agree=True,
                                  signs={f['id']: PNG for f in fs if f['t'] == 'sign' and f['req'] == '1'})).json['ok']


who1 = ('錄入甲', '0922000001', 'in1@example.com')
j1 = make(*who1)
check(act(j1, action='plan', plan_id=P1['id'], start='').status_code == 302 and not row(j1)['plan_id'], '沒填開始日不能帶入')
act(j1, action='plan', plan_id=P2['id'], start='2027-01-01')
x = labels(j1)
check(x['韓文1級 共幾堂'] == '80' and x['韓文3級 權限'] == '1' and x['全方位課程 共幾堂'] == '192' and x['修業結束日'] == '2027-12-31', '合併班別：英文、韓文各列都帶入')
act(j1, action='plan', plan_id=P1['id'], start='2027-01-01')
x = labels(j1)
check(x['韓文1級 共幾堂'] == x['全方位課程 權限'] == '' and x['日文N5 共幾堂'] == x['日文N4 共幾堂'] == '60' and x['課程科目內容／課程名稱'] == 'N5-N4'
      and x['修業結束日'] == '2027-07-31' and x['課程期限（月）'] == '7' and '日韓文補課結束日' not in x and '補課期間：' not in row(j1)['body'] and row(j1)['body'].index('補課期限（月）') < row(j1)['body'].index('data-label="補課開始日"')
      and (x['補課開始日'], x['補課結束日']) == ('2027-08-01', '2027-10-31'), f"換班別：舊的清掉，期間、堂數帶入；補課期間只寫在開課日後面並自動帶入 {x.get('補課開始日')} {x.get('補課結束日')}")
check(classes.q1('SELECT COUNT(*) n FROM cards WHERE learner_id<0')['n'] == 0, '試算不留下資料')
check(put(j1, **{'日文N4 共幾堂': '40', '修業結束日': '2027-08-15', '開課日': '2027-01-09', '贈送課程內容': '雲端課程', '贈送課程堂數': '6', '學員編號': 'T900'}), '帶入後仍可修改')
h = amy.get(f'{P}/{j1}').get_data(as_text=True)
check('日文 100 堂' in h and '2027-01-09' in h and '雲端課程 6 堂' in h, '簽署前看得到將錄入的內容')
check(sign(j1, *who1), '學生簽署')
L1 = classes.q1("SELECT * FROM learners WHERE email='in1@example.com'")
cs = cards(L1['id']) if L1 else []
check(L1 and (L1['student_no'], L1['name'], L1['phone'], L1['branch'], L1['class_note']) == ('T900', '錄入甲', '0922000001', TPE, 'N5-N4'), '沒有學員資料時依協議書建立')
check(len(cs) == 1 and (cs[0]['start_date'], cs[0]['end_date'], cs[0]['makeup_until']) == ('2027-01-01', '2027-08-15', '2027-11-15')
      and cs[0]['total_quota'] == 106 and cs[0]['gift_cloud'] == 6 and '開課日 2027-01-09' in cs[0]['note'], '期間、堂數（另加贈送的發音 6 堂）、贈課、開課日以協議書為準，補課期限由系統計算')
with app.app_context():
    st1 = Student.query.filter_by(email='in1@example.com').first()
    acc1 = json.loads(st1.access or '{}') if st1 else {}
    check(st1 and st1.status == 'active' and not st1.password_hash and st1.check_state == 'todo' and acc1.get('jlpt', {}).get('on')
          and acc1['jlpt']['levels'] == [5, 4] and acc1['jlpt']['course_end'] == '2027-08-15' and list(acc1) == ['jlpt'],
          f'簽署後自動開通 AI學習系統：日檢 N5、N4，期限跟著修業期間，列入待檢查 {acc1}')
check('已錄入學員資料' in amy.get(f'{P}/{j1}').get_data(as_text=True) and 'N5-N4' in amy.get(f"/admin/classes/learner/{L1['id']}").get_data(as_text=True), '協議書頁、學員頁都看得到')
for _ in range(2):
    ag.record(j1)
    ag.link_all()
check(len(cards(L1['id'])) == 1, '重複觸發不會再加一次')

print('簽署後不能修改')
o1 = row(j1)
h = amy.get(f'{P}/{j1}').get_data(as_text=True)
pages = [amy.get(f'{P}/{j1}{x}').get_data(as_text=True) for x in ('', '?mode=fill', '?mode=edit')]
check(all('id="agr-save"' not in x and 'contenteditable' not in x and '編輯內容' not in x and '>修改內文<' not in x and '退回重簽' in x for x in pages), '已簽署的只能看，沒有修改的按鈕，直接輸入網址也不行')
n4 = next(f['id'] for f in ag.fields_of(o1['body']) if f['label'] == '日文N4 共幾堂')
bad = [save(u, j1, rev=o1['rev'], **kw) for u in (amy, boss) for kw in (dict(values={n4: '99'}), dict(values={n4: '99'}, changed=[n4]), dict(body=o1['body'].replace('一般注意事項', '更正', 1)))]
check(all(r.status_code == 409 and '學生已簽署' in r.get_json()['msg'] for r in bad) and tuple(row(j1)) == tuple(o1), '工作人員、管理者都不能改空格或內文，資料原封不動')
check(save(ro, j1, rev=o1['rev'], values={n4: '1'}).status_code == 403 and save(tea, j1, rev=o1['rev'], values={n4: '1'}).status_code != 200, '唯讀、教師不能改')
with classes.Tx() as c:      # 2026-12-26 以前改過的：標示與留底照樣看得到
    ag._keep_copy(c, o1)
    c.execute("UPDATE agreements SET body=?, edited_at='2026-12-25 10:00', edited_by='amy' WHERE id=?", (o1['body'].replace('一般注意事項', '一般注意事項（更正）', 1), j1))
cp = classes.q('SELECT * FROM agreements WHERE copy_of=?', (j1,))
check(save(amy, cp[0]['id'], rev=cp[0]['rev'], values={n4: '1'}).status_code == 409, '留底版本不能改')
J = lambda x: json.dumps(x)[1:-1]      # 頁尾文字在 script 裡是 \\uXXXX
check(J('由櫃台修改') in amy.get(f'{P}/{j1}/print').get_data(as_text=True) and '簽署後已修改' in amy.get(P).get_data(as_text=True) and '留存的簽署版本' in amy.get(f'{P}/{j1}').get_data(as_text=True), '列印、清單、協議書頁都標示簽署後修改')
with app.app_context():
    st1 = Student.query.filter_by(email='in1@example.com').first()
    st1.status, st1.password_hash, s1id = 'active', 'x', st1.id
    db.session.commit()
MY = f'/classes/{s1id}/agreement/{j1}'
h, ho = student(s1id).get(MY).get_data(as_text=True), student(s1id).get(MY + '?orig=1').get_data(as_text=True)
check(J('由櫃台修改') in h and '（更正）' in h and '查看簽署時的版本' in h and '（更正）' not in ho and J('由櫃台修改') not in ho and J('驗證碼') in ho, '學生看得到修改後的內容，也能打開簽署時的版本')
act(j1, action='reopen')
check(not row(j1)['edited_at'] and len(classes.q('SELECT id FROM agreements WHERE copy_of=?', (j1,))) == 2, '退回重簽後清除標示，各版本都留著')
with classes.Tx() as c:      # 工作人員在學員頁改過補課期限，重簽時沒改的項目不能蓋掉
    c.execute("UPDATE cards SET makeup_end='2028-01-31' WHERE learner_id=?", (L1['id'],))
put(j1, **{'日文N4 共幾堂': '60'})
sign(j1, *who1)
cs = cards(L1['id'])
check(len(cs) == 1 and cs[0]['total_quota'] == 126 and cs[0]['makeup_until'] == '2028-01-31' and cs[0]['end_date'] == '2027-08-15', '退回重簽：只更新有改的堂數，不重複加方案')

with classes.Tx() as c:
    L2 = ins('錄入乙', '0922000002', 'in2@example.com')
    classes.give_plan(c, L2, P1['id'], classes.date(2027, 1, 1), by='櫃台')
who2 = ('錄入乙', '0922000002', 'in2@example.com')
j2 = make(*who2, learner=L2)
check(row(j2)['plan_id'] == P1['id'], '從學員頁建立：使用中的方案自動選好')
sign(j2, *who2)
check(len(cards(L2)) == 1 and '未重複加入' in amy.get(f'{P}/{j2}').get_data(as_text=True), '櫃台已加過相同方案時不重複加堂數')
act(j2, action='record_new')
check(len(cards(L2)) == 2, '確定是另外購買時可以加入')

who3 = ('錄入丙', '0922000003', 'in3@example.com')
j3 = make(*who3)
put(j3, **{'課程科目內容／課程名稱': '多益一年', '修業開始日': '2027-02-01', '修業結束日': '2028-01-31', '全方位課程 共幾堂': '50'})
sign(j3, *who3)
L3 = row(j3)['learner_id']
check(L3 and not cards(L3) and '方案待錄入' in amy.get(P).get_data(as_text=True), '沒選班別、名稱對不上時不猜，清單標方案待錄入')
act(j3, action='record', plan_id=P3['id'])
cs = cards(L3)
check(len(cs) == 1 and cs[0]['start_date'] == '2027-02-01' and not cs[0]['has_pool'] and '堂數未套用' in amy.get(f'{P}/{j3}').get_data(as_text=True), '簽署後補選班別即錄入，不限堂數的方案提醒堂數未套用')
who4 = ('錄入丁', '0922000004', 'in4@example.com')
j4 = make(*who4)
act(j4, action='plan', plan_id=P2['id'], start='2027-01-01')
put(j4, **{'韓文3級 共幾堂': '60', '贈送課程內容': '韓文', '贈送課程堂數': '4'})
sign(j4, *who4)
cs = cards(row(j4)['learner_id'])
t4 = sorted((x['groups'][0]['key'], x['groups'][0]['paid'], x['gift']) for x in cs)
check(t4 == [('英文', 192, 0), ('韓文', 226, 4)], f'合併班別拆成兩張，堂數（韓文 220＋贈送的發音 6）、贈課各自錄入 {t4}')
print('雙修：各語言期間分開')
who5 = ('錄入戊', '0922000005', 'in5@example.com')
j5 = make(*who5)
act(j5, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01', 'end_韓文': '2027-02-01'})
check(not row(j5)['plan_id'], '某個語言的結束日早於開始日時不能帶入')
act(j5, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
x = labels(j5)
check((x['英文修業開始日'], x['英文修業結束日'], x['韓文修業開始日'], x['韓文修業結束日'], x['韓文開課日']) == ('2027-01-12', '2027-04-11', '2027-03-01', '2028-02-29', '2027-03-01')
      and (x['修業開始日'], x['修業結束日']) == ('2027-01-12', '2028-02-29') and (x['全方位課程 月數'], x['韓文1級 月數']) == ('3', '12'), f"各語言的期間、開課日、月數分開帶入 {x['韓文修業結束日']}")
h = amy.get(f'{P}/{j5}').get_data(as_text=True)
check('英文期間' in h and '2027-03-01 ～ 2028-02-29' in h, '將錄入的內容依語言列出')
check(all(k in x for k in ('英文堂數制每週堂數', '韓文堂數制每週堂數', '英文補課期限（月）', '韓文補課期限（月）')) and '堂數制每週堂數' not in x and '韓文堂數制每週時數' not in x and '補課期限（月）' not in x,
      '雙修：堂數制課程約定每個語言各列一行')
put(j5, **{'韓文堂數制每週堂數': '3'})
b5 = row(j5)['body']
act(j5, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
check(labels(j5)['韓文堂數制每週堂數'] == '3' and ag.with_lang_clause(b5, ['英文', '韓文']) == b5, '同一個班別重新帶入：堂數制課程約定填好的內容不清掉')
mk5 = (x.get('英文補課開始日'), x.get('英文補課結束日'), x.get('韓文補課開始日'), x.get('韓文補課結束日'))
check('補課開始日' not in x and mk5[0] == '2027-04-12' and mk5[1] > mk5[0] and mk5[2] == '2028-03-01' and mk5[3] > mk5[2], f'雙修：各語言的補課期間寫在開課日後面並自動帶入 {mk5}')
who5b = ('錄入戊二', '0922000055', 'in5b@example.com')
j5b = make(*who5b)
act(j5b, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
put(j5b, **{'韓文補課結束日': '2028-12-31'})
act(j5b, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
x = labels(j5b)
check(x['韓文補課結束日'] == '2028-12-31' and x['英文補課結束日'] == mk5[1], '同一個班別重新帶入：自己改過的補課期間保留')
r5 = save(amy, j5b, rev=row(j5b)['rev'], values={f['id']: '2027-05-11' for f in ag.fields_of(row(j5b)['body']) if f['label'] == '英文修業結束日'}).json
x = labels(j5b)
check(x['英文補課開始日'] == '2027-05-12' and x['英文補課結束日'] > mk5[1] and x['韓文補課結束日'] == '2028-12-31' and len(r5.get('set', {})) >= 3 and x['英文第1期結束日'] == '2027-05-11',
      f"改修業期間：系統帶入的補課期間跟著重算、自己改過的不動 {x['英文補課開始日']} {x['英文補課結束日']}")
check(x['修業結束日'] == '2028-02-29' and (x['英文共分幾期'], x['韓文共分幾期']) == ('1', '2') and '共分幾期' not in x and 'data-label="修業開始日"' not in row(j5b)['body'] and '第1期結束日' not in x
      and (x['英文第1期開始日'], x['英文第1期結束日'], x['英文第2期開始日']) == ('2027-01-12', '2027-05-11', '')
      and (x['韓文第1期開始日'], x['韓文第1期結束日'], x['韓文第2期開始日'], x['韓文第2期結束日'], x['韓文第3期開始日']) == ('2027-03-01', '2027-08-31', '2027-09-01', '2028-02-29', ''),
      f"雙修：分期表每個語言各一列，各依自己的修業期間切 {x.get('韓文第2期結束日')}")
b6 = row(j5b)['body']
check(b6.count('6個月為1期') == 2 and '英文課程</th>' in b6 and '韓文課程</th>' in b6 and ag.with_lang_periods(b6, ['英文', '韓文']) == b6, '雙修的分期表標出語言，重複套用不變')
one = ag.clean(ag.with_lang_periods(b6, []))
fid = lambda body, lab: next(f['id'] for f in ag.fields_of(body) if f['label'] == lab)
check(one.count('6個月為1期') == 1 and fid(one, '第1期學費') == fid(b6, '英文第1期學費') and '韓文第1期學費' not in one
      and fid(ag.clean(ag.with_lang_periods(one, ['日文', '韓文'])), '日文第1期學費') == fid(one, '第1期學費'), '換回單一語言留第一列；原本那一列的空格代號不變（填好的學費留著）')
check(sign(j5b, *who5b), '雙修學生簽署')
mk = {c['groups'][0]['key']: c['makeup_until'] for c in cards(classes.q1("SELECT id FROM learners WHERE email='in5b@example.com'")['id'])}
check(mk == {'英文': x['英文補課結束日'], '韓文': '2028-12-31'}, f'錄入時補課期限以協議書填的為準 {mk}')
who5c = ('錄入戊三', '0922000056', 'in5c@example.com')
j5c = make(*who5c)
act(j5c, action='plan', plan_id=P1['id'], start='2027-01-01')
put(j5c, **{'補課開始日': '', '補課結束日': ''})
ag._fill_makeup(j5c)
x = labels(j5c)
check((x['補課開始日'], x['補課結束日']) == ('2027-08-01', '2027-10-31'), '已選班別、尚未簽署的協議書：空白的補課期間補上系統算好的')
check((x['共分幾期'], x['第1期開始日'], x['第1期結束日'], x['第2期開始日'], x['第2期結束日'], x['第3期開始日'], x['第1期學費']) == ('2', '2027-01-01', '2027-06-30', '2027-07-01', '2027-07-31', '', ''),
      f"各期課程期間依 6 個月一期帶入，學費不帶 {x['共分幾期']} {x['第2期結束日']}")
put(j5c, **{'第1期學費': '30000', '第2期結束日': '2027-07-20'})
put(j5c, **{'修業結束日': '2028-02-15'})
x = labels(j5c)
check((x['共分幾期'], x['第2期結束日'], x['第3期開始日'], x['第3期結束日'], x['第1期學費']) == ('3', '2027-07-20', '2028-01-01', '2028-02-15', '30000'), f"改修業期間：各期跟著重算，自己改過的日期與學費不動 {x['第3期結束日']}")
from datetime import date as _d
pp = ag.ap.periods(_d(2027, 8, 31), _d(2031, 1, 30))
check(len(pp) == 7 and pp[1][0] == _d(2028, 2, 29) and pp[2][0] == _d(2028, 8, 31) and pp[-1][1] == _d(2031, 1, 30) and len(ag.ap.periods(_d(2027, 1, 1), _d(2027, 6, 30))) == 1
      and ag.ap.period_labels(_d(2027, 8, 31), _d(2031, 1, 30))['共分幾期'] == '7' and not ag.ap.periods(_d(2027, 1, 1), None), '月底開始不會越算越偏；剛好 6 個月是 1 期；超過 6 期仍寫實際期數')
old_pay = ag.clean(ag._expand('<p>[[o:check:現金]]現金，金額[[o:text:現金金額:6:]]　[[o:check:刷卡]]刷卡，金額[[o:text:刷卡金額:6:]]<br>[[o:check:銀行分期]]銀行分期</p>'))
new_pay = ag.with_transfer(old_pay)
ids = lambda b: [f['id'] for f in ag.fields_of(b)]
check([f['label'] for f in ag.fields_of(new_pay)] == ['現金', '現金金額', '刷卡', '刷卡金額', '轉帳', '轉帳金額', '銀行分期'] and len(set(ids(new_pay))) == 7
      and set(ids(old_pay)) <= set(ids(new_pay)) and ag.with_transfer(new_pay) == new_pay and '轉帳金額' in labels(j5c), '繳費方式加上轉帳：原有空格代號不變、不重複加，新協議書也有')
old_ins = ag.clean(ag._expand('<p>[[o:check:銀行分期]][[o:text:分期銀行:6:]]銀行分期[[o:text:分期期數:3:]]期，金額[[o:text:分期金額:6:]]<br>[[o:check:MOMO分期]]MOMO分期[[o:text:MOMO分期期數:3:]]期，金額[[o:text:MOMO分期金額:6:]]</p>'))
new_ins = ag.with_instal(old_ins)
check([f['label'] for f in ag.fields_of(new_ins)] == ['銀行分期', '分期方式', '分期期數', '分期金額'] and ids(new_ins) == ids(old_ins)[:4] and 'MOMO' not in new_ins
      and '銀行分期' not in re.sub(r'<[^>]*>', '', new_ins) and ag.with_instal(new_ins) == new_ins, '分期改成一行下拉選單：原有空格代號不變、另外一行的 MOMO 拿掉、不重複改')
put(j5c, **{'分期方式': 'MOMO分期'})
h = amy.get(f'{P}/{j5c}?mode=fill').get_data(as_text=True)
check('<option value="MOMO分期" selected>' in h and '<option value="銀行分期">' in h and labels(j5c)['分期方式'] == 'MOMO分期' and 'MOMO分期金額' not in labels(j5c), '填寫時分期方式是下拉選單（銀行分期／MOMO分期）')
mv = ag.clean(ag._expand('<p>開課日為[[o:date:開課日::key=start]]，補課期間：[[o:date:補課開始日]]至[[o:date:補課結束日]]。</p><p class="li">3.可於補課期限[[o:text:補課期限（月）:3:]]個月內完成。</p>'))
mv2 = ag.clean(ag.with_makeup(mv))
check(ids(mv2) == [ids(mv)[0], ids(mv)[3], ids(mv)[1], ids(mv)[2]] and '補課期間：' not in mv2 and '個月內（' in mv2 and ag.clean(ag.with_makeup(mv2)) == mv2,
      '開課日後面的補課期間搬到堂數制課程約定那一條：空格代號（填好的日期）不變、不重複搬')
tt = ag.clean(ag._expand('<p>[[o:text:完成註冊金額:8:]]、[[o:text:繳費總金額:7:]]、[[o:text:現金金額:6:]]</p>'))
kk = {f['label']: f['key'] for f in ag.fields_of(row(j5c)['body'])}
check((kk['分期月付金'], kk['月付金'], kk['分期期數'], kk['分期幾期'], kk['分期總金額']) == ('instalpay', 'instalpay', 'instaln', 'instaln', 'instalamt') and '分期金額' not in kk
      and '期，月付金<span' in row(j5c)['body'], '繳費方式的分期填月付金，下面的月付金、期數帶入，總金額另外計算')
tt2 = ag.with_total(tt)
check([f['key'] for f in ag.fields_of(tt2)] == ['total', 'total', ''] and ids(tt2) == ids(tt) and ag.clean(tt2) == tt2 and ag.with_total(tt2) == tt2
      and [f['key'] for f in ag.fields_of(row(j5c)['body']) if f['label'] in ('完成註冊金額', '繳費總金額')] == ['total', 'total'], '完成註冊金額與繳費總金額是同一項資料，填一格另一格自動帶入')
j5d = make('錄入戊四', '0922000057', 'in5d@example.com')
h0 = amy.get(f'{P}/{j5d}').get_data(as_text=True)
put(j5d, **{'現金': '1'})
h = amy.get(f'{P}/{j5d}').get_data(as_text=True)
box = h[h.index('<div class="loan xo">'):] if '<div class="loan xo">' in h else ''
check('loan xo' not in h0 and '<div class="loan">' in h0 and box and box.index('分期繳納') < box.index('貸款機構名稱') < box.index('可歸責於甲方') < box.index('</div>') < box.index('甲方簽章') and '乙方收取費用應開立正式收據' not in box[:box.index('</div>')],
      '繳費方式還沒填不畫；勾現金、沒有分期：消費貸款那一段（到甲方簽章之前）畫叉，後面的收據、履約保證不畫')
put(j5d, **{'銀行分期': '1'})
h = amy.get(f'{P}/{j5d}').get_data(as_text=True)
check('<div class="loan">' in h and 'loan xo' not in h, '有勾分期就不畫叉')
put(j5d, **{'銀行分期': ''})
check(sign(j5d, '錄入戊四', '0922000057', 'in5d@example.com') and ag.data_of(row(j5d)).get('x') == 1 and 'loan xo' in amy.get(f'{P}/{j5d}/print').get_data(as_text=True)
      and 'loan xo' not in ag.render(row(j5d)['body'], {'v': {}}, 'view'), '簽署時記下有沒有畫叉；以前簽署的（沒有記）不畫')
pv = ag.clean(ag._expand('<p class="li">●應退還費用予甲方。甲方簽章：[[s:sign:甲方簽章（停辦退費與資料保護）::req]].資料保護：未經甲方書面同意。</p>'))
pv2 = ag.with_privacy_line(pv)
check('</span></p><p class="li">●資料保護：未經甲方書面同意。</p>' in pv2 and ids(pv2) == ids(pv) and ag.with_privacy_line(pv2) == pv2 and '.資料保護' not in row(j5d)['body'], '資料保護另起一行，簽名格不變')
gh = ag.clean(ag._expand('<p>課程內容：[[o:text:贈送課程內容:12:]]([[o:text:贈送課程小時:2:]]小時)/共[[o:text:贈送課程堂數:3:]]堂</p>'))
gh2 = ag.with_gift_hours(gh)
lb = [f['label'] for f in ag.fields_of(row(j5c)['body'])]
check('(1.5小時)/共' in gh2 and [f['label'] for f in ag.fields_of(gh2)] == ['贈送課程內容', '贈送課程堂數'] and ag.clean(gh2) == gh2 and ag.with_gift_hours(gh2) == gh2
      and '贈送課程小時' not in lb and '贈送課程堂數' in lb and '(1.5小時)/共' in row(j5c)['body'], '贈送課程固定寫 1.5 小時，不是空格')
gids_ = lambda b: {f['label']: f['id'] for f in ag.fields_of(b)}
# 贈送課程的「原課程結束後開啟」拿掉：新範本沒有；舊排法啟動時拿掉，前面那一項與其他空格不變
GA = '[[o:check:贈送課程直接開啟]]贈送課程直接開啟，原課程期限+[[o:text:原課程期限加幾個月:3:]]個月'
ga = ag.clean(ag._expand('<p>' + GA + '　[[o:check:原課程結束後開啟]]原課程結束後開啟(最晚需課程結束1個月內開啟)</p><p>[[o:text:後面:3:]]</p>'))
ga2 = ag.without_gift_after(ga)
check('原課程結束後開啟' not in ga2 and '個月</p>' in ga2 and {k: x for k, x in gids_(ga).items() if k != '原課程結束後開啟'} == gids_(ga2) and ag.clean(ga2) == ga2 and ag.without_gift_after(ga2) == ga2
      and '原課程結束後開啟' not in row(j5c)['body'] and '贈送課程直接開啟' in row(j5c)['body'], '「原課程結束後開啟」整句拿掉，其他空格不變')
kg = make('拿掉結束後開啟', '0933000012', 'ga12@example.com')
bg = row(kg)['body']
og = ag.clean(bg.replace('個月</td>', '個月　' + ag._expand('[[o:check:原課程結束後開啟]]') + '原課程結束後開啟(最晚需課程結束1個月內開啟)</td>', 1))
gid = gids_(og)['原課程結束後開啟']
with ag.Tx() as c_:
    dg = ag.data_of(row(kg)); dg.setdefault('v', {})[gid] = '1'
    c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (og, ag.pack(dg), kg))
    c_.execute("DELETE FROM settings WHERE key='agr_gift_after_v1'")
check(gid not in gids_(bg).values() and '原課程結束後開啟' in og, '測試用的舊排法')
ag.init_db()
check(row(kg)['body'] == bg and gid not in ag.data_of(row(kg)).get('v', {}), '啟動時未簽署的協議書拿掉這一項，連同勾選的值')
# 補課期限填幾個月：補課期間從課程結束隔天起算那幾個月；沒選班別也帶
km_ = make('補課月數', '0933000015', 'km15@example.com')
MK_ = lambda i, g='': tuple(labels(i).get(g + k_, '') for k_ in ('補課開始日', '補課結束日'))


def fill_in(i, **vals):
    """像填寫頁一樣只送改過的空格。"""
    f_ = gids_(row(i)['body'])
    return save(amy, i, rev=row(i)['rev'], changed=1, values={f_[k_]: v_ for k_, v_ in vals.items()}).json


fill_in(km_, **{'修業開始日': '2027-01-01', '修業結束日': '2027-03-31'})
r_ = fill_in(km_, **{'補課期限（月）': '3'})
check(MK_(km_) == ('2027-04-01', '2027-06-30') and len(r_.get('set', {})) == 2, f'填補課期限 3 個月：從課程結束隔天起算 3 個月，畫面一起更新 {MK_(km_)}')
fill_in(km_, **{'補課期限（月）': '6'})
check(MK_(km_) == ('2027-04-01', '2027-09-30'), '改月數跟著重算')
fill_in(km_, **{'修業結束日': '2027-04-30'})
check(MK_(km_) == ('2027-05-01', '2027-10-31'), '改課程結束日跟著重算')
fill_in(km_, **{'補課結束日': '2027-12-31'}); fill_in(km_, **{'修業結束日': '2027-05-31'})
check(MK_(km_) == ('2027-06-01', '2027-12-31'), '自己改過的補課結束日保留')
act(km_, action='plan', plan_id=P1['id'], start='2027-01-01')
fill_in(km_, **{'補課期限（月）': '2'})
check(MK_(km_) == ('2027-08-01', '2027-09-30'), f'選了班別，仍以填的月數為準 {MK_(km_)}')
act(km_, action='plan', plan_id=P1['id'], start='2027-02-01')
check(MK_(km_) == ('2027-09-01', '2027-10-31'), f'重新帶入班別也照填的月數 {MK_(km_)}')
km2 = make('補課月數雙修', '0933000016', 'km16@example.com')
act(km2, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
en_ = MK_(km2, '英文')
fill_in(km2, **{'韓文補課期限（月）': '3'})
check(MK_(km2, '韓文') == ('2028-03-01', '2028-05-31') and MK_(km2, '英文') == en_, '雙修：各語言用自己的結束日與月數，沒填月數的照班別')
with ag.Tx() as c_:      # 更新前就填好月數、日期空白的：啟動時補上
    d_ = ag.data_of(row(km_)); f_ = gids_(row(km_)['body']); d_['v'].update({f_['補課開始日']: '', f_['補課結束日']: ''})
    c_.execute('UPDATE agreements SET data=? WHERE id=?', (ag.pack(d_), km_))
    c_.execute("DELETE FROM settings WHERE key='agr_makeup_months_v1'")
ag.init_db()
check(MK_(km_) == ('2027-09-01', '2027-10-31'), '更新前已填月數、日期空白的協議書，啟動時補上')
# 課程表每一列的小時數固定 1.5：新範本沒有空格；舊排法啟動時換掉，連同填過的值，其他空格不變
kh = make('課程小時數', '0933000014', 'kh14@example.com')
bh = row(kh)['body']
oh = ag.clean(bh.replace('(1.5小時)/共<span', '(' + ag._expand('[[o:text:韓文1級 小時:1:]]') + '小時)/共<span', 2))
hid = [f['id'] for f in ag.fields_of(oh) if f['label'].endswith(' 小時')]
other = next(f['id'] for f in ag.fields_of(oh) if f['label'] == '韓文1級 共幾堂')
with ag.Tx() as c_:
    dh = ag.data_of(row(kh)); dh.setdefault('v', {}).update({i_: '3' for i_ in hid}); dh['v'][other] = '48'
    c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (oh, ag.pack(dh), kh))
    c_.execute("DELETE FROM settings WHERE key='agr_course_hours_v1'")
ag.init_db()
vh = ag.data_of(row(kh)).get('v', {})
check(len(hid) == 2 and not [l_ for l_ in gids_(bh) if l_.endswith(' 小時')] and bh.count('(1.5小時)/共') >= 15 and row(kh)['body'] == bh
      and vh.get(other) == '48' and not set(hid) & set(vh), '課程表每一列固定寫 1.5 小時，舊的空格換掉、堂數不變')
km = make('分期改月付金', '0933000013', 'km13@example.com')
bm = row(km)['body']
om = re.sub(r'期，月付金(<span[^>]*></span>)', lambda m: '期，金額' + m.group(1).replace('分期月付金', '分期金額').replace('instalpay', 'instalamt'), bm, count=1)
gm = gids_(om)


def monthly_case(**vals):
    """舊排法（分期金額）填好的內容，經過啟動時的更新後各格的值。"""
    with ag.Tx() as c_:
        dm = ag.data_of(row(km)); dm['v'] = {gm[k_]: v_ for k_, v_ in vals.items()}
        c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (om, ag.pack(dm), km))
        c_.execute("DELETE FROM settings WHERE key='agr_monthly_v1'")
    ag.init_db()
    vv, now_ = ag.data_of(row(km)).get('v', {}), gids_(row(km)['body'])
    assert row(km)['body'] == bm and now_['分期月付金'] == gm['分期金額']
    return tuple(vv.get(now_[k_], '') for k_ in ('分期月付金', '月付金', '分期總金額'))


check(om != bm and monthly_case(**{'分期金額': '36,000', '分期總金額': '36,000', '分期期數': '12', '月付金': '3000'}) == ('3000', '3000', '36,000'), '啟動時：原本填的總金額留在下面，上面換成月付金')
check(monthly_case(**{'分期金額': '10000', '分期總金額': '10000', '分期期數': '12'}) == ('', '', '10000'), '除不盡的月付金留空，總金額照留')
check(monthly_case(**{'分期金額': '3000', '分期總金額': '3000', '分期期數': '12', '月付金': '250', '完成註冊金額': '36000'}) == ('3000', '3000', '36000'), '原本就把月付金填在金額格的：照留，總金額改成乘上期數')
check(monthly_case(**{'分期金額': '2889', '分期總金額': '2889', '分期期數': '12', '完成註冊金額': '35200'}) == ('2889', '2889', '34668'), '月付金有零頭、乘上期數不等於完成註冊金額，也認得是月付金')
check(monthly_case(**{'分期金額': '19760+19760', '分期總金額': '19760+19760', '分期期數': '12', '月付金': '3293', '完成註冊金額': '39520'}) == ('3293', '3293', '19760+19760'), '總金額寫成算式的照留，上面換成月付金')
check(monthly_case(**{'分期金額': '35200', '分期總金額': '35200', '分期期數': '12', '完成註冊金額': '35200'}) == ('', '', '35200'), '填的是總金額時不會當成月付金')
check(monthly_case(**{'分期期數': '12'}) == ('', '', ''), '還沒填金額的不會多出數字')
pt = ag.clean(ag._expand('<p>[[s:sign:立約書人簽名（甲方）::req]][[s:text:身分證統一編號:9:req,key=id_no]][[s:text:聯絡電話:9:req,key=phone]][[s:text:地址:20:req,key=address]][[s:text:法定代理人地址:20:minor]]</p>'))
pt2 = ag.with_party_optional(pt)
rq = {f['label']: f['req'] for f in ag.fields_of(row(j5c)['body'])}
check([f['req'] for f in ag.fields_of(pt2)] == ['1', '', '1', '', 'minor'] and ids(pt2) == ids(pt) and ag.clean(pt2) == pt2
      and (rq['立約書人簽名（甲方）'], rq['身分證統一編號'], rq['聯絡電話'], rq['地址'], rq['手機']) == ('1', '', '1', '', '1'), '立約書人：身分證統一編號、地址不一定要填，簽名、聯絡電話、手機仍必填')
old_mk = ag.clean(ag._expand('<table class="wd"><tbody><tr><th>模擬考試</th><th>次數</th></tr><tr><td>[[o:check:韓檢高級 權限]]</td><td>韓檢高級</td><td>[[o:text:韓檢高級 次數:2:]]次</td></tr>'
                             '<tr><td>[[o:check:模考其他1 權限]]</td><td>[[o:text:模考其他1名稱:4:]]</td><td>[[o:text:模考其他1 次數:2:]]次</td></tr></tbody></table>'))
new_mk = ag.with_ai_mock(old_mk)
x = labels(j5c)
check([f['label'] for f in ag.fields_of(new_mk)] == ['日檢模考 權限', '日檢模考 次數', '韓檢模考 權限', '韓檢模考 次數'] and set(ids(new_mk)) < set(ids(old_mk)) and 'AI學習系統模考' in new_mk
      and ag.with_ai_mock(new_mk) == new_mk and not any('模考' in k or '線上口試' in k for k in x if not k.startswith('AI學習系統'))
      and '模擬考試</th>' not in row(j5c)['body'], '課程表不再有模考那四欄（舊版的改名規則照舊）')

print('課程表：刪除用不到的欄')
full = ag.clean(ag._expand(open('agreements_seed/service_contract.html', encoding='utf-8').read()))
trim = ag.without_mock_cols(full)
tbl = lambda b: next(m.group(0) for m in ag._TABLE.finditer(b) if '時數/堂數' in m.group(0))
wide = lambda b: [len(ag._CELL.findall(m.group(2))) for m in ag._TR.finditer(tbl(b))]
gone = [f['label'] for f in ag.fields_of(full) if f['id'] not in set(ids(trim))]
check(wide(full) == [18] + [17] * 7 and wide(trim) == [14] + [13] * 7 and len(gone) == 22 and all('模考' in k or '線上口試' in k for k in gone), '模考四欄整欄拿掉，英文、日文、韓文的空格都在')
check(ag.without_mock_cols(trim) == trim and trim.replace(tbl(trim), '') == full.replace(tbl(full), ''), '重複執行不變，其他表格與內文一字不動')
hollow = full.replace(tbl(full), ag._TR.sub(lambda m: m.group(1) + ''.join(c.group(0) if i < len(cs_) - 4 else f'<{c.group(1)}><br></{c.group(1)}>' for cs_ in [list(ag._CELL.finditer(m.group(2)))] for i, c in enumerate(cs_)) + m.group(3), tbl(full)))
check(wide(hollow) == wide(full) and ag.without_blank_cols(hollow) == trim, '內容刪光、只剩窄空欄的：空欄拿掉')
rows_ = [m.group(0) for m in ag._TR.finditer(tbl(trim))]
lost = trim.replace(rows_[1], '').replace('rowspan="8"', 'rowspan="7"')
back = ag.with_first_row(lost)
nof = lambda b: re.sub(r'data-f="[^"]*"', '', b)
check(nof(back) == nof(trim) and len(set(ids(back))) == len(ids(back)) and set(ids(lost)) < set(ids(back)) and ag.with_first_row(back) == back and ag.with_first_row(trim) == trim, '少了的第一列（會話課程、N5、1 級）補回，和原本相同，原有空格代號不變')
check(all(wide(r_['body']) == [14] + [13] * 7 for r_ in classes.q('SELECT body FROM agr_templates') if '時數/堂數' in r_['body']), '各校區範本都已拿掉')
tp = ag.clean(ag._expand('<p>自[[o:date:修業開始日::key=start]]至[[o:date:修業結束日::key=end]]止，開課日為[[o:date:開課日::key=start]]。</p>'))
t2 = ag.clean(ag.with_makeup(tp))
check(t2.count('補課期間：') == 1 and t2.index('data-label="開課日"') < t2.index('補課期間：') and ag.clean(ag.with_makeup(t2)) == t2, '已建立、尚未簽署的協議書：開課日後面補上補課期間，不重複加')
act(j5, action='plan', plan_id=P1['id'], start='2027-01-01')
check('韓文修業開始日' not in labels(j5) and '各語言課程' not in row(j5)['body'], '換成單一語言的班別時拿掉各語言那一段')
x = labels(j5)
check('堂數制每週堂數' in x and '補課期限（月）' in x and '韓文堂數制每週堂數' not in x and row(j5)['body'].count('堂數制課程約定') == 1 and '3.堂數制課程約定：每週堂課，一堂課1.5小時。' in re.sub(r'<span[^>]*></span>', '', row(j5)['body']),
      '換成單一語言的班別：堂數制課程約定回到一行')
act(j5, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
act(j5, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-08'})
check(row(j5)['body'].count('data-label="韓文修業開始日"') == 1 and labels(j5)['韓文修業開始日'] == '2027-03-08', '重新帶入不會重複加一段')
put(j5, **{'韓文開課日': '2027-03-10'})
check(sign(j5, *who5), '學生簽署')
L5 = row(j5)['learner_id']
span5 = lambda: {x['groups'][0]['key']: (x['start_date'], x['end_date'], '2027-03-10' in (x['note'] or ''), x['makeup_until']) for x in cards(L5)}
s5 = span5()
check(len(s5) == 2 and s5['英文'][:3] == ('2027-01-12', '2027-04-11', False) and s5['韓文'][:3] == ('2027-03-08', '2028-03-07', True), f'各語言的方案照自己的期間、開課日錄入 {s5}')
act(j5, action='reopen')
put(j5, **{'韓文修業結束日': '2028-04-07'})
sign(j5, *who5)
s6 = span5()
check(s6['英文'] == s5['英文'] and s6['韓文'][1] == '2028-04-07' and len(cards(L5)) == 2, '退回重簽只改其中一個語言，另一個不動')
who6 = ('錄入己', '0922000006', 'in6@example.com')
j6 = make(*who6)
put(j6, **{'修業開始日': '2027-01-01', '修業結束日': '2027-12-31'})
sign(j6, *who6)
check('name="start_韓文"' in amy.get(f'{P}/{j6}').get_data(as_text=True), '已簽署、協議書沒有各語言欄位時可以另外填')
act(j6, action='record', plan_id=P2['id'], **{'start_英文': '2027-01-01', 'end_英文': '2027-12-31', 'start_韓文': '2027-02-01', 'end_韓文': '2027-12-31'})
s7 = {x['groups'][0]['key']: x['start_date'] for x in cards(row(j6)['learner_id'])}
check(s7 == {'英文': '2027-01-01', '韓文': '2027-02-01'}, f'已簽署的補選雙修班別也能分開錄入 {s7}')
nm = {classes.q1('SELECT name FROM plans WHERE id=?', (i,))['name'] for i in ag.ap.plan_langs()}
check('TE全方位192+KOR1-3' in nm and 'KOR2+3級' not in nm and 'N5-N4' not in nm, '只贈送另一語言發音課的班別不算雙修')
both = ag.with_langs(row(j6)['body'], {'日文': 'N5', '韓文': '1級'})
noid = lambda b: re.sub(r' data-f="[^"]*"', '', b)
check('日文修業開始日' in both and 'data-label="補課開始日"' not in both and '補課期間：' not in both and both.index('韓文補課期限（月）') < both.index('韓文補課開始日')
      and noid(ag.with_langs(both, {})) == noid(ag.clean(row(j6)['body'])), '雙修：補課期間寫在各語言那一行、整份的不寫；拿掉各語言那一段後內文還原')
old_seed = ag.clean(ag._expand('<p class="li">2.x</p><p class="li">3.補課期間：[[o:date:日韓文補課開始日]]~[[o:date:日韓文補課結束日]]。</p><p class="li">4.堂數制方案-英文課程y</p>'
                               '<p class="li">5.補課期間：[[o:date:英文補課開始日]] 至 [[o:date:英文補課結束日]]。</p><p class="li">6.本中心提供日韓文雲端課程z</p><p class="li">9.如遇教師請假</p>'))
check(ag._drop_makeup(old_seed) == '<p class="li">2.x</p><p class="li">3.堂數制方案-英文課程y</p><p class="li">4.本中心提供日韓文雲端課程z</p><p class="li">7.如遇教師請假</p>', '已建立、尚未簽署的協議書：拿掉兩行補課期間並重新編號')
print('手動輸入堂數')
who7 = ('錄入庚', '0922000007', 'in7@example.com')
j7 = make(*who7)
check(act(j7, action='plan', plan_id=P1['id'], start='2027-01-01', lessons='abc').status_code == 302 and not row(j7)['plan_id'], '堂數不是數字時不能帶入')
act(j7, action='plan', plan_id=P1['id'], start='2027-01-01', lessons='100')
x = labels(j7)
check((x['日文N5 共幾堂'], x['日文N4 共幾堂']) == ('60', '40') and '日文 100 堂' in amy.get(f'{P}/{j7}').get_data(as_text=True), '手動輸入的堂數寫進協議書的課程表')
put(j7, **{'日文N5 共幾堂': '50', '日文N4 共幾堂': '50'})
act(j7, action='plan', plan_id=P1['id'], start='2027-01-01', lessons='100')
check(labels(j7)['日文N5 共幾堂'] == '50', '堂數沒有改時，各列改過的分配不動')
sign(j7, *who7)
cs = cards(row(j7)['learner_id'])
check(len(cs) == 1 and cs[0]['total_quota'] == 106, f"錄入學員資料（另加贈送的發音 6 堂）{cs[0]['total_quota']}")
# 發音課不重複加（2026-12-30 使用者反映韓文總堂數 126 → 132）：協議書合計已含班別的發音課時，照協議書寫的堂數
full1 = classes.q1("SELECT SUM(ps.quota) n FROM plan_subjects ps WHERE ps.plan_id=?", (P1['id'],))['n']
for n_, got_ in ((full1 - 6, full1), (full1, full1), (full1 + 6, full1 + 6), (full1 - 20, full1 - 14)):
    w_ = (f'發音{n_}', f'0922100{n_:03d}', f'snd{n_}@example.com')
    js = make(*w_)
    act(js, action='plan', plan_id=P1['id'], start='2027-01-01', lessons=str(n_))
    check(f'日文總堂數 {got_} 堂（含發音課 6 堂）' in amy.get(f'{P}/{js}').get_data(as_text=True), f'簽署前看得到錄入學員的總堂數 {n_} → {got_}')
    sign(js, *w_)
    cs = cards(row(js)['learner_id'])
    check(len(cs) == 1 and cs[0]['total_quota'] == got_, f"協議書寫 {n_} 堂：學員方案 {cs[0]['total_quota']} 堂（班別含發音共 {full1} 堂）")
    lv_ = ag.learner_values(classes.learner(row(js)['learner_id']), ag.learner_plan(classes.learner(row(js)['learner_id']))[0])[0]
    check(ag.ap.with_sound(int(lv_['lessons']), classes.q('SELECT ps.quota, s.name, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=?', (P1['id'],)), '日文')[0] == got_, '從學員方案再建一份協議書，堂數不會多出來')
who8 = ('錄入辛', '0922000008', 'in8@example.com')
j8 = make(*who8)
act(j8, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-01', 'start_韓文': '2027-02-01', 'lessons_英文': '150'})
x = labels(j8)
check(x['全方位課程 共幾堂'] == '150' and x['韓文1級 共幾堂'] == '80', '雙修：各語言分開輸入，沒填的依班別')
with classes.Tx() as c:
    sid = c.execute("INSERT INTO subjects (name, grp, sort) VALUES ('口說一對一測試', '', 99)").lastrowid
    P9 = c.execute("INSERT INTO plans (name, months, active) VALUES ('口說一對一測試方案', 3, 1)").lastrowid
    c.execute('INSERT INTO plan_subjects (plan_id, subject_id, quota) VALUES (?,?,10)', (P9, sid))
who9 = ('錄入壬', '0922000009', 'in9@example.com')
j9 = make(*who9)
act(j9, action='plan', plan_id=P9, start='2027-01-01', lessons='24')
check('24 堂' in amy.get(f'{P}/{j9}').get_data(as_text=True), '課程表沒有對應列的班別：堂數另外記著並顯示')
sign(j9, *who9)
cs = cards(row(j9)['learner_id'])
check(len(cs) == 1 and cs[0]['total_quota'] == 24, f"錄入時套用手動輸入的堂數 {cs and cs[0]['total_quota']}")
x = labels(j9)
check(x['契約攜回審閱日'] == x['收受契約日'] == classes.today().isoformat() and x['插班開課日'] == '', '建立時契約攜回審閱日、收受契約日帶入當天，其他日期不帶')
PS = classes.q1('SELECT * FROM plans WHERE name=?', (classes.SPEAKING_PLAN,))
who10 = ('錄入癸', '0922000010', 'in10@example.com')
j10 = make(*who10)
act(j10, action='plan', plan_id=PS['id'], start='2027-01-05', lessons='8')
x = labels(j10)
check('線上口試20分鐘 次數' not in x and x['修業結束日'] == '' and '8 堂' in amy.get(f'{P}/{j10}').get_data(as_text=True), '雅思口說線上一對一：課程表沒有這一列，堂數另外記著並顯示')
act(j10, action='plan', plan_id=PS['id'], start='2027-01-05', lessons='10')
sign(j10, *who10)
cs = cards(row(j10)['learner_id'])
check(len(cs) == 1 and cs[0]['plan_name'] == classes.SPEAKING_PLAN and cs[0]['total_quota'] == 10 and not cs[0]['end_date'] and not row(j10)['plan_rec'].count('未套用'), f"簽署後依協議書上的堂數錄入 {cs and cs[0]['total_quota']}")
reg = app.test_client()
with reg.session_transaction() as ss:
    ss['agr_done'] = [j4]
h = reg.get(f'/register?agr={j4}').get_data(as_text=True)
check('in4@example.com' in h and '錄入丁' in h, '簽署後學生照樣可以註冊並帶入資料')
who5 = ('錄入甲', '0922999999', 'other@example.com')
j5 = make(*who5)
act(j5, action='plan', plan_id=P1['id'], start='2027-01-01')
sign(j5, *who5)
check(row(j5)['learner_id'] is None and '歸入 錄入甲' in amy.get(f'{P}/{j5}').get_data(as_text=True), '同名但電話信箱不同時不自動建立，由工作人員確認')
check(ro.post(f'{P}/{j3}', data=dict(csrf='tok', action='record', plan_id=P1['id'])).status_code == 403, '唯讀人員不能錄入')

print('清單篩選')
with classes.Tx() as c:
    c.execute("DELETE FROM agreements")
    for nm, br, st, l, ti, made, sg, seen in (('篩一', TPE, 'open', None, '契約甲', '2026-12-01 10:00', '', ''), ('篩二', TPE, 'signed', lid, '契約乙', '2026-12-01 10:00', '2026-12-20 23:59', ''),
                                              ('篩三', '新竹站前校', 'signed', None, '契約甲', '2026-12-02 10:00', '2026-12-10 09:00', 'x'), ('篩四', TPE, 'void', None, '契約甲', '2026-12-03 10:00', '', '')):
        c.execute('INSERT INTO agreements (token, title, body, branch, name, status, learner_id, created_at, signed_at, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?)', (nm, ti, t['body'], br, nm, st, l, made, sg, seen))
see = lambda who=amy, **kw: ''.join(x for x in '一二三四' if f'>篩{x}</a>' in who.get(P, query_string=kw).get_data(as_text=True))
check([see(), see(tab='open'), see(tab='new'), see(tab='signed'), see(tab='void')] == ['一二三', '一', '二', '二三', '四'], '狀態與新收到')
check([see(branch=TPE), see(link='1'), see(link='0'), see(title='契約甲'), see(q='篩三'), see(title='契約甲', link='0', branch=TPE)] == ['一二', '二', '一三', '一三', '三', '一'], '校區、歸入學員、種類、關鍵字，可合併使用')
check([see(d1='2026-12-10'), see(d2='2026-12-10'), see(d1='2026-12-20', d2='2026-12-20'), see(d1='亂填')] == ['二三', '一三', '二', '一二三'], '日期區間（頭尾都算），亂填的日期忽略')
check(see(hsin) == '一二三' and see(hsin, branch=TPE) == '一二' and see(hsin, tab='new') == '', '校區工作人員看得到所有校區，新收到只列自己校區')

print('查看不限校區，修改依校區')
hc = staff_hr.conn()
for u, slug, more in (('tpe', 'taipei', '[]'), ('zl', 'zhongli', '[]'), ('two', 'zhongli', '["hsinchu"]')):
    hc.execute('INSERT INTO profiles (username, name, emp_type, campus, extra_campuses) VALUES (?,?,?,?,?)', (u, u, 'full', slug, more))
hc.commit()
hc.close()
tpe, zl, two_, non, mgr = [staff(x) for x in ('tpe', 'zl', 'two', 'non', 'mgr')]
check([see(x) for x in (tpe, zl, two_, non, mgr, boss, hsin)] == ['一二三'] * 7, '每個工作人員都看得到所有校區，帳號沒有設定校區的也是')
can = lambda who: ''.join(x for x in '一二三' if f'data-name="篩{x}"' in who.get(P).get_data(as_text=True))
check([can(x) for x in (tpe, zl, two_, non, mgr, boss, hsin)] == ['一二', '', '三', '', '一二三', '一二三', '三'], '複製、刪除只出現在自己校區的（帳號沒有校區時依打卡區任職校區）')
f1 = classes.q1("SELECT id, learner_id FROM agreements WHERE name='篩一'")
f3 = classes.q1("SELECT id FROM agreements WHERE name='篩三'")['id']
check([x.get(f'{P}/{i}{y}').status_code for x, i in ((tpe, f3), (zl, f1['id']), (non, f1['id'])) for y in ('', '/print')] == [200] * 6 and not classes.q1('SELECT seen_at FROM agreements WHERE id=?', (f1['id'],))['seen_at'], '別校區的內容與列印都打得開')
f2 = classes.q1("SELECT id FROM agreements WHERE name='篩二'")['id']
h = hsin.get(f'{P}/{f2}').get_data(as_text=True)
check('僅供查看與列印' in h and 'value="unlink"' not in h and f'/learner/{lid}' not in h and not row(f2)['seen_at'], '別校區打開：沒有修改按鈕、不連到看不到的學員、不影響「新收到」')
check([x.post(f'{P}/{i}/save', data=dict(csrf='tok', payload='{}')).status_code for x, i in ((tpe, f3), (non, f1['id']))] == [404, 404]
      and tpe.post(f'{P}/{f3}', data=dict(csrf='tok', action='copy', name='偷看')).status_code == 404 and tpe.post(f'{P}/{f3}/delete', data=dict(csrf='tok')).status_code == 404, '別校區的不能存、不能複製、不能刪')
h, h2, h3 = [x.get(P).get_data(as_text=True) for x in (tpe, non, mgr)]
check('建立、修改僅限台北' in h and '新竹站前校' in h and '尚未設定校區' in h2 and 'id="new"' not in h2 and '可查看所有校區' not in h3, '頁面標示可以修改的校區')
check(all('class="cx-tabbar" id="list"' in x and x.index('<nav class="cx-tabs"') < x.index('id="switch"') for x in (h, h2, h3)), '按鈕和分頁同一排，貼齊分隔線')
LP = f'/admin/classes/learner/{lid}'
check('契約乙' in tpe.get(LP).get_data(as_text=True) and zl.get(LP).status_code == 404, '學員頁：自己校區看得到協議書，別校區的學員頁打不開（2026-12-31 起依打卡區任職校區）')
h = boss.get('/admin/staff').get_data(as_text=True)
check('修改協議書：僅限台北' in h and '修改協議書：僅限中壢、新竹' in h and '修改協議書：未設定校區，僅可查看' in h, '帳號管理標出每個人能修改哪些校區的協議書')
boss.post('/admin/staff/two', data=dict(csrf='tok', action='student_scope', campus=''))
all_ = can(two_)
boss.post('/admin/staff/two', data=dict(csrf='tok', action='student_scope', campus='auto'))
check((all_, can(two_)) == ('一二三', '三'), '管理者可改成全部校區，也可改回依任職校區')

print('刪除與復原')
with classes.Tx() as c:
    c.execute("INSERT INTO agreements (token, title, body, branch, name, status, copy_of, created_at) VALUES ('old2', '契約乙', '', ?, '篩二', 'void', (SELECT id FROM agreements WHERE token='篩二'), '2026-12-01 10:00')", (TPE,))
two, one = (classes.q1('SELECT id FROM agreements WHERE token=?', (k,))['id'] for k in ('篩二', '篩一'))
dele = lambda who, i, do='delete', **kw: who.post(f'{P}/{i}/{do}', query_string=kw, data=dict(csrf='tok'))
check([dele(ro, one).status_code, dele(tea, one).status_code in (302, 403), dele(hsin, one).status_code, row(one)['deleted_at']] == [403, True, 404, ''], '唯讀人員、教師、別校區不能刪除')
r = dele(amy, two, tab='signed', branch=TPE)
check('tab=signed' in r.location and 'branch=' in r.location, '刪除後回到原本的篩選')
dele(amy, one)
check([see(), see(tab='void'), see(tab='deleted'), see(tab='new')] == ['三', '四', '', ''] and '篩二' in amy.get(P + '?tab=deleted').get_data(as_text=True), '清單只在「已刪除」看得到')
check([amy.get(f'{P}/{two}').status_code, amy.get(f'{P}/{two}/print').status_code, anon.post('/agreement/篩一', json={}).status_code] == [404, 404, 404]
      and '已失效' in anon.get('/agreement/篩一').get_data(as_text=True), '刪除後協議書頁、列印、簽署連結都不能使用')
check(two not in [x['id'] for x in ag.of_learner(classes.learner(lid))['items']] and two not in [x['id'] for x in ag.of_learner(classes.learner(lid), student=True)['items']], '學員頁與學生端都不顯示')
dele(amy, two, 'restore'), dele(amy, one, 'restore')
check([row(two)['status'], row(one)['status'], see(), row(two)['deleted_at']] == ['signed', 'open', '一二三', ''] and dele(amy, one, 'restore').status_code == 404, '復原後回到刪除前的狀態')
check(classes.q1("SELECT status, deleted_at FROM agreements WHERE token='old2'")['status'] == 'void' and see(tab='deleted') == '' and '篩二' not in amy.get(P + '?tab=deleted').get_data(as_text=True), '留底版本一起復原，仍是已作廢')

print('AI學習系統：自動帶入科目、專員調整、簽署後自動開通')
check('AI學習系統 多益' in row(j1)['body'] and ag.with_ai_section(row(j1)['body']) == row(j1)['body'], '協議書有 AI學習系統使用權限，不會重複加入')
ka = make('開通雙修', '0933000001', 'ai1@example.com')
act(ka, action='plan', plan_id=P2['id'], start='2027-02-01')
x = labels(ka)
check(x['AI學習系統 多益'] == x['AI學習系統 韓檢'] == '1' and x['AI學習系統 日檢'] == x['AI學習系統 雅思'] == ''
      and (x['AI學習系統 多益開始日'], x['AI學習系統 韓檢結束日']) == ('2027-02-01', x['修業結束日']) and not x['AI學習系統 日檢開始日'], f'選班別：依科目勾好多益、韓檢，各科使用期間帶入修業期間')
check(x['AI學習系統 多益｜單字庫'] == x['AI學習系統 多益｜模擬考'] == x['AI學習系統 韓檢｜單字庫'] == '1' and '1' in [x[f'AI學習系統 韓檢｜{n}級'] for n in range(1, 7)] and not x['AI學習系統 日檢｜模擬考'],
      '每科一列：等級與功能依班別勾好，沒勾的科目空白')
import accounts as _acc
check(all([(n, tuple(fx)) for _k, n, fx, _d in _acc.OPTIONS[k]] == [(n, tuple(fx)) for n, fx in ag.ap.AI_FEATS[k]] for k, _n in ag.ap.AI_EXAMS), '協議書上可勾的功能和審核頁相同')
vw = str(ag.render(row(ka)['body'], ag.data_of(row(ka)), 'view'))
check('多益</span></td>' in vw and '韓檢</span></td>' in vw and '日檢</span></td>' not in vw and 'class="nw"' in vw and '日檢</span></td>' in str(ag.render(row(ka)['body'], ag.data_of(row(ka)), 'fill')), '簽署、查看、列印只列有勾的科目，填寫頁全部列出')
fa = {f['label']: f['id'] for f in ag.fields_of(row(ka)['body'])}
ra = save(amy, ka, rev=row(ka)['rev'], changed=1, values={fa['AI學習系統 雅思']: '1', fa['AI學習系統 多益']: ''}).json
x = labels(ka)
check(ra['ok'] and x['AI學習系統 雅思開始日'] == '2027-02-01' and x['AI學習系統 雅思｜聽說讀寫模擬考'] == '1' and not x['AI學習系統 多益｜單字庫'] and not x['AI學習系統 多益開始日'] and fa['AI學習系統 雅思｜單字庫'] in ra.get('set', {}),
      '在協議書上勾科目：那一列的期間、程度、功能帶入；取消勾選就清空')
save(amy, ka, rev=row(ka)['rev'], changed=1, values={fa['AI學習系統 雅思']: '', fa['AI學習系統 多益']: '1'})
save(amy, ka, rev=row(ka)['rev'], changed=1, values={fa['AI學習系統 多益｜模擬考']: '', fa['AI學習系統 韓檢｜2級']: '', fa['AI學習系統 韓檢｜1級']: '1'})
wa = ag.ai_want(row(ka))
check('mock' not in wa['toeic']['features'] and 'learn' in wa['toeic']['features'] and 2 not in wa['topik']['levels'] and 1 in wa['topik']['levels']
      and labels(ka)['AI學習系統 多益｜模擬考'] == '' and json.loads(row(ka)['ai_opt'])['toeic']['features'] == wa['toeic']['features'], '在協議書上取消功能、等級：開通內容照勾選，存檔不會被換回去')
save(amy, ka, rev=row(ka)['rev'], changed=1, values={fa['AI學習系統 多益｜模擬考']: '1', fa['AI學習系統 韓檢｜2級']: '1'})
act(ka, action='plan', plan_id=P1['id'], start='2027-02-01')
x = labels(ka)
check(x['AI學習系統 多益'] == x['AI學習系統 韓檢'] == '' and x['AI學習系統 日檢'] == '1', '換班別：原本帶入的科目清掉')
act(ka, action='plan', plan_id=P2['id'], start='2027-02-01')
h = amy.get(f'{P}/{ka}').get_data(as_text=True)
check('簽署後自動開通' in h and 'name="topik__on" value="1" checked' in h and 'name="jlpt__on" value="1" checked' not in h, '協議書頁列出將開通的科目與細項')
check(sign(ka, '開通雙修', '0933000001', 'ai1@example.com'), '雙修學生簽署')
with app.app_context():
    sa = Student.query.filter_by(email='ai1@example.com').first()
    acc = json.loads(sa.access or '{}') if sa else {}
    check(sa and sa.status == 'active' and set(acc) == {'toeic', 'topik'} and acc['topik']['levels'] == [1, 2, 3] and {'mock1', 'mock2'} <= set(acc['topik']['features'])
          and acc['toeic']['course_start'] == '2027-02-01' and '協議書' in (sa.staff_note or '') and sa.check_state == 'todo', f'雙修：多益、韓檢 1～3 級都開通 {acc}')
    said = sa.id
h = amy.get(f'{P}/{ka}').get_data(as_text=True)
check('已自動開通' in h and f'/admin/students/{said}' in h, '協議書頁顯示已開通並連到審核頁調整細項')
with app.app_context():
    sa = db.session.get(Student, said)
    acc = json.loads(sa.access)
    acc['toeic']['features'] = ['learn']
    sa.access = json.dumps(acc)
    db.session.commit()
ag.ai_open(ka)
ag.record(ka)
with app.app_context():
    check(json.loads(db.session.get(Student, said).access)['toeic']['features'] == ['learn'], '只自動開通一次：專員之後調整的不會被蓋回去')

kb = make('開通調整', '0933000002', 'ai2@example.com')
act(kb, action='plan', plan_id=P1['id'], start='2027-02-01')
r = act(kb, action='ai', jlpt__on='1', jlpt__opt__learn='1', jlpt__opt__vocab_quiz='1', jlpt__lv__5='1', toeic__on='1')
check('未勾選任何項目' in amy.get(f'{P}/{kb}').get_data(as_text=True) and 'toeic' not in row(kb)['ai_opt'], '細項沒勾功能不能儲存')
act(kb, action='ai', jlpt__on='1', jlpt__opt__learn='1', jlpt__opt__vocab_quiz='1', jlpt__lv__5='1', general__on='1', general__opt__learn='1')
x = labels(kb)
check(x['AI學習系統 日檢'] == x['AI學習系統 一般英文'] == '1' and json.loads(row(kb)['ai_opt'])['jlpt']['levels'] == [5], '專員調整：科目同步到協議書，沒開模考就取消模考權限')
check(act(kb, action='ai', jlpt__on='1').status_code == 302 and ro.post(f'{P}/{kb}', data=dict(csrf='tok', action='ai', toeic__on='1', toeic__opt__learn='1')).status_code == 403, '唯讀人員不能調整')
check(sign(kb, '開通調整', '0933000002', 'ai2@example.com'), '調整後簽署')
with app.app_context():
    sb = Student.query.filter_by(email='ai2@example.com').first()
    acc = json.loads(sb.access or '{}') if sb else {}
    check(sb and acc.get('jlpt', {}).get('features') == ['learn', 'vocab_quiz'] and acc['jlpt']['levels'] == [5] and acc['general']['features'] == ['learn'] and set(acc) == {'jlpt', 'general'},
          f'照專員調整的細項開通 {acc}')

with app.app_context():
    db.session.add(Student(token='agr-ai3', name='電話不同', email='ai3@example.com', phone='0911111111', status='active', campus='台北', password_hash='x'))
    old = dict(on=True, features=['learn', 'vocab_quiz', 'mock'], levels=[], open_from='2026-01-01', course_start='', course_end='2029-12-31', mock_open=['P1-1'])
    db.session.add(Student(token='agr-ai4', name='已開通', email='ai4@example.com', phone='0933000004', status='active', campus='台北', password_hash='x',
                           access=json.dumps(dict(toeic=old)), check_state='ok'))
    db.session.commit()
kc = make('電話不同', '0933000003', 'ai3@example.com')
act(kc, action='plan', plan_id=P3['id'], start='2027-02-01')
check(sign(kc, '電話不同', '0933000003', 'ai3@example.com'), '信箱相同、電話不同的學生簽署')
with app.app_context():
    sc = Student.query.filter_by(email='ai3@example.com').all()
    check(len(sc) == 1 and not sc[0].access, '信箱相同但電話不同：不自動開通、不另建帳號')
check('尚未自動開通' in amy.get(f'{P}/{kc}').get_data(as_text=True) and '電話與協議書不一致' in amy.get(f'{P}/{kc}').get_data(as_text=True), '協議書頁列出原因，由專員確認')
check(ro.post(f'{P}/{kc}', data=dict(csrf='tok', action='ai_open')).status_code == 403 and act(kc, action='ai_open').status_code == 302, '專員確認是同一人後按開通')
with app.app_context():
    sc = Student.query.filter_by(email='ai3@example.com').one()
    check(json.loads(sc.access or '{}').get('toeic', {}).get('on') and sc.check_state == 'todo', '確認後照協議書開通')
kd = make('已開通', '0933000004', 'ai4@example.com')
act(kd, action='plan', plan_id=P2['id'], start='2027-02-01')
check(sign(kd, '已開通', '0933000004', 'ai4@example.com'), '已開通的學生簽署')
with app.app_context():
    sd = Student.query.filter_by(email='ai4@example.com').first()
    acc = json.loads(sd.access)
    # 新買的多益方案補到 10 回（classes.ai_auto_sweep），其他照舊
    check({**acc['toeic'], 'mock_open': 0} == {**old, 'mock_open': 0} and len(acc['toeic']['mock_open']) == 70 and acc['topik']['on'] and sd.check_state == 'todo', f'已開通的只加不減：多益期限不縮短，加開韓檢，重新列入待檢查 {acc["toeic"]}')
ke = make('不開通', '0933000005', 'ai5@example.com')
check(sign(ke, '不開通', '0933000005', 'ai5@example.com'), '沒勾 AI學習系統的協議書簽署')
with app.app_context():
    check(not Student.query.filter_by(email='ai5@example.com').first() and not row(ke)['ai_rec'], '沒勾科目不開通、不建立帳號')
kf = make('換班別', '0933000006', 'ai6@example.com')
act(kf, action='plan', plan_id=P2['id'], start='2027-02-01')
ff = {f['label']: f['id'] for f in ag.fields_of(row(kf)['body'])}
save(amy, kf, rev=row(kf)['rev'], changed=1, values={ff['AI學習系統 韓檢｜3級']: ''})
check(json.loads(row(kf)['ai_opt'])['topik']['levels'] == [1, 2], '取消 3 級後細項記著 1、2 級')
act(kf, action='plan', plan_id=P2['id'], start='2027-02-01')
check(labels(kf)['AI學習系統 韓檢｜3級'] == '', '同班別重新帶入：保留自己改過的級數')
act(kf, action='plan', plan_id=P1['id'], start='2027-02-01')
check(not row(kf)['ai_opt'].strip('{}') or 'topik' not in json.loads(row(kf)['ai_opt']), '換班別：舊班別的細項不沿用')
act(kf, action='plan', plan_id=P2['id'], start='2027-02-01')
x = labels(kf)
check(x['AI學習系統 韓檢｜3級'] == x['AI學習系統 韓檢｜1級'] == '1' and json.loads(row(kf)['ai_opt'])['topik']['levels'] == [1, 2, 3], '換班別後級數照新班別勾好，不停在舊的級數')
ff = {f['label']: f['id'] for f in ag.fields_of(row(kf)['body'])}
rf = save(amy, kf, rev=row(kf)['rev'], changed=1, values={ff[l]: '' for l in ff if l.startswith('AI學習系統 多益｜')}).json
x = labels(kf)
check(rf['ok'] and x['AI學習系統 多益'] == '1' and not any(x[l] for l in x if l.startswith('AI學習系統 多益｜')) and 'toeic' not in ag.ai_want(row(kf)), '功能全部取消不會被自動勾回來，那一科不開通')
save(amy, kf, rev=row(kf)['rev'], changed=1, values={ff['AI學習系統 多益']: ''})
save(amy, kf, rev=row(kf)['rev'], changed=1, values={ff['AI學習系統 多益']: '1'})
check(labels(kf)['AI學習系統 多益｜單字庫'] == '1', '重新勾科目才帶入預設的功能')
rf = save(amy, kf, rev=row(kf)['rev'], changed=1, values={ff[f'AI學習系統 韓檢｜{n}級']: '' for n in range(1, 7)}).json
x = labels(kf)
check([x[f'AI學習系統 韓檢｜{n}級'] for n in range(1, 7)] == ['1', '1', '1', '', '', ''] and ff['AI學習系統 韓檢｜1級'] in rf.get('set', {}), '韓檢勾了單字庫卻一級都沒勾：補上班別的級數')
m1 = ag._mock_rounds('topik', ['learn', 'mock1', 'mock2'], ['TOPIK1'])
check('TOPIK1' in m1 and 'TOPIK1-2' not in m1 and 'TOPIK2' in m1 and 'TOPIK2-2' in m1 and ag._mock_rounds('topik', ['mock2'], ['TOPIK1', 'TOPIK2-3']) == ['TOPIK2-3'],
      '模考回數：新勾的模考補上全部回數，取消的拿掉，原本逐回設定的保留')
kg = make('英文期間', '0933000007', 'ai7@example.com')
DU = {'start_英文': '2027-01-14', 'end_英文': '2027-04-13', 'start_韓文': '2027-01-12', 'end_韓文': '2027-08-11'}
act(kg, action='plan', plan_id=P2['id'], **DU)
fg = {f['label']: f['id'] for f in ag.fields_of(row(kg)['body'])}
save(amy, kg, rev=row(kg)['rev'], changed=1, values={fg['AI學習系統 一般英文']: '1'})
x = labels(kg)
span = lambda x, n: (x[f'AI學習系統 {n}開始日'], x[f'AI學習系統 {n}結束日'])
check(span(x, '多益') == span(x, '一般英文') == ('2027-01-14', '2027-04-13') and span(x, '韓檢') == ('2027-01-12', '2027-08-11'), f'雙修：英文各科的使用期間跟英文方案一樣，韓檢跟韓文 {span(x, "多益")}')
save(amy, kg, rev=row(kg)['rev'], changed=1, values={fg['英文修業結束日']: '2027-05-13'})
x = labels(kg)
check(span(x, '多益') == span(x, '一般英文') == ('2027-01-14', '2027-05-13') and span(x, '韓檢') == ('2027-01-12', '2027-08-11'), '改英文的修業期間：英文各科（含另外加勾的）跟著變，韓檢不動')
save(amy, kg, rev=row(kg)['rev'], changed=1, values={fg['英文修業結束日']: '2027-04-13'})
with classes.Tx() as c_:
    dg = ag.data_of(row(kg))
    eng = [l for l in fg if re.match(r'英文第\d期(開始|結束)日$', l)]
    was_p = {l: dg['v'].get(fg[l], '') for l in eng}
    whole = ag.ap.period_labels(ag.cls.pdate('2027-01-12'), ag.cls.pdate('2027-08-11'))
    dg['v'].update({fg[l]: whole[l[2:]] for l in eng})
    dg['v'].update({fg['AI學習系統 多益開始日']: '2027-01-12', fg['AI學習系統 多益結束日']: '2027-08-11', fg['AI學習系統 一般英文開始日']: '2027-01-12', fg['AI學習系統 一般英文結束日']: '2027-06-30'})
    c_.execute('UPDATE agreements SET data=? WHERE id=?', (ag.pack(dg), kg))
    c_.execute("DELETE FROM settings WHERE key='agr_ai_span_v1'")
ag.init_db()
x = labels(kg)
check(span(x, '多益') == ('2027-01-14', '2027-04-13') and span(x, '一般英文') == ('2027-01-12', '2027-06-30') and span(x, '韓檢') == ('2027-01-12', '2027-08-11')
      and {l: x[l] for l in eng} == was_p and classes.q1("SELECT 1 FROM settings WHERE key='agr_ai_span_v1'"),
      '啟動時：英文各科與英文分期表還是整份期間的換成英文方案的期間；自己改過的、韓檢不動')
kh = make('手機格式', '', 'ai8@example.com')
fh = {f['label']: f for f in ag.fields_of(row(kh)['body'])}
check('class="rq">必填' in str(ag.render(row(kh)['body'], ag.data_of(row(kh)), 'fill')) and 'class="rq"' in str(ag.render(row(kh)['body'], ag.data_of(row(kh)), 'sign'))
      and 'class="rq"' not in str(ag.render(row(kh)['body'], ag.data_of(row(kh)), 'view')), '手機標示必填（填寫頁、簽署頁），查看與列印不顯示')
check(not sign(kh, '手機格式', '12345', 'ai8@example.com') and row(kh)['status'] == 'open', '手機號碼格式不對不能送出')
check(sign(kh, '手機格式', '0933-000-008', 'ai8@example.com'), '09 開頭 10 碼（可有 -）可以送出')
# 雙修：整份的修業期間那一行拿掉、期數寫在各課程那一行；舊版（兩種都有）啟動時換好
old_t = ag.clean(ag._expand(ag.WHOLE + '<p>' + ag.LANG_INTRO + '韓文課程：自中華民國[[o:date:韓文修業開始日]]至[[o:date:韓文修業結束日]]止，開課日為[[o:date:韓文開課日]]。<br>英文課程：自中華民國[[o:date:英文修業開始日]]至[[o:date:英文修業結束日]]止，開課日為[[o:date:英文開課日]]。</p>'))
new_t = ag.with_term_lines(old_t)
io, in_ = {f['label']: f['id'] for f in ag.fields_of(old_t)}, {f['label']: f['id'] for f in ag.fields_of(new_t)}
check('修業開始日' not in in_ and '共分幾期' not in in_ and in_['韓文修業結束日'] == io['韓文修業結束日'] and {'韓文共分幾期', '英文共分幾期'} <= set(in_)
      and len(set(in_.values())) == len(in_) and ag.with_term_lines(new_t) == new_t and ag.LANG_INTRO in new_t, '雙修：整份那一行拿掉，各課程那一行加期數，原本的空格代號不變')
back_t = ag.with_langs(new_t, {})
check('data-label="修業開始日"' in back_t and '韓文修業開始日' not in back_t and 'data-label="共分幾期"' in back_t, '換回單一語言的班別：放回整份的那一行')
with classes.Tx() as c_:
    c_.execute('UPDATE agreements SET body=? WHERE id=?', (ag.clean(row(kg)['body'].replace('<p>' + ag.LANG_INTRO, ag._expand(ag.WHOLE) + '<p>' + ag.LANG_INTRO)), kg))
    c_.execute("DELETE FROM settings WHERE key='agr_term_lines_v1'")
ag.init_db()
x = labels(kg)
check('data-label="修業開始日"' not in row(kg)['body'] and (x['英文共分幾期'], x['韓文共分幾期']) == ('1', '2') and span(x, '多益') == ('2027-01-14', '2027-04-13')
      and classes.q1("SELECT 1 FROM settings WHERE key='agr_term_lines_v1'"), '啟動時：尚未簽署的雙修協議書換成新的寫法，期數照各語言帶入')
act(kg, action='plan', plan_id=P3['id'], start='2027-02-01')
x = labels(kg)
check('data-label="修業開始日"' in row(kg)['body'] and x['修業開始日'] == '2027-02-01' and x['共分幾期'] and '韓文共分幾期' not in x, '雙修換成單一課程的班別：整份那一行回來並帶入日期與期數')
# 建立後才在協議書上填日期：各期課程期間、共分幾期、信託期間依開課日帶入（沒選班別也帶）
ki = make('後填日期', '0933000009', 'ai9@example.com')
put(ki, 修業開始日='2026-12-23', 開課日='2026-12-23')
check(not labels(ki)['第1期開始日'] and labels(ki)[ag.ap.TRUST_END] == '2027-12-22', '只填了開始日：還切不出各期，信託期間先帶入')
put(ki, 修業結束日='2028-03-22')
x = labels(ki)
check([(x[f'第{n}期開始日'], x[f'第{n}期結束日']) for n in (1, 2, 3, 4)] == [('2026-12-23', '2027-06-22'), ('2027-06-23', '2027-12-22'), ('2027-12-23', '2028-03-22'), ('', '')]
      and x['共分幾期'] == '3' and not x['第1期學費'], '後來才填日期：各期課程期間與共分幾期自動帶入，學費不帶')
put(ki, 第2期結束日='2027-12-31')
put(ki, 開課日='2027-01-05')
x = labels(ki)
check((x['第1期開始日'], x['第1期結束日'], x['第2期開始日'], x['第2期結束日']) == ('2027-01-05', '2027-07-04', '2027-07-05', '2027-12-31') and x[ag.ap.TRUST_END] == '2028-01-04',
      '改開課日：各期從開課日起算跟著重算，自己改過的保留')
kj = make('先填結束', '0933000010', 'ai10@example.com')
put(kj, 修業結束日='2027-12-31')
put(kj, 修業開始日='2027-01-01', 開課日='2027-01-01')
check((labels(kj)['第2期開始日'], labels(kj)['第2期結束日'], labels(kj)['共分幾期']) == ('2027-07-01', '2027-12-31', '2'), '先填結束日、後填開始日也帶入')
with classes.Tx() as c_:
    for i_ in (ki, kj):
        a_ = c_.execute('SELECT * FROM agreements WHERE id=?', (i_,)).fetchone()
        d_ = ag.data_of(a_)
        for f in ag.fields_of(a_['body']):
            if i_ == kj and (f['label'].startswith('第') and f['label'].endswith('日') or f['label'] == '共分幾期'):
                d_['v'].pop(f['id'], None)
            if i_ == ki and f['label'] == '第1期結束日':
                d_['v'][f['id']] = '2028-03-22'
        c_.execute('UPDATE agreements SET data=? WHERE id=?', (ag.pack(d_), i_))
    c_.execute("DELETE FROM settings WHERE key='agr_period_fill_v1'")
ag.init_db()
check((labels(kj)['第1期結束日'], labels(kj)['第2期結束日'], labels(kj)['共分幾期']) == ('2027-06-30', '2027-12-31', '2') and labels(ki)['第1期結束日'] == '2027-07-04'
      and labels(ki)['第2期結束日'] == '2027-12-31', '啟動時：空白的各期課程期間補上；第 1 期結束日寫成修業結束日的改回來，自己改過的不動')
OLD_AI = ('<table class="st"><tbody><tr><th class="n">AI學習系統<br>使用權限</th><td>開通科目：' + '　'.join(f'[[o:check:AI學習系統 {n}]]{n}' for _k, n in ag.ap.AI_EXAMS)
          + '<br>使用期間：[[o:date:AI學習系統開始日]]~[[o:date:AI學習系統結束日]]　學員完成簽署後，依上列科目開通 AI學習系統。</td></tr></tbody></table>')
o0 = ag.clean(ag._expand('<p>甲</p>' + OLD_AI + '<p>約定事項:</p>'))
o1 = ag.with_ai_section(o0)
ids = lambda b: {f['label']: f['id'] for f in ag.fields_of(b)}
check('AI學習系統開始日' not in o1 and 'AI學習系統 多益｜單字庫' in ids(o1) and ids(o1)['AI學習系統 韓檢'] == ids(o0)['AI學習系統 韓檢'] and ag.with_ai_section(o1) == o1
      and len(set(ids(o1).values())) == len(ids(o1)), '舊版那一段換成每科一列，勾選的代號不變')
TXT_AI = ('<table class="st"><tbody><tr><th class="n">AI學習系統<br>開通科目</th><th class="n">使用期間</th><th class="n">開通程度</th><th class="n">開通功能</th></tr>'
          + ''.join(f'<tr><td>[[o:check:AI學習系統 {n}]]{n}</td><td>[[o:date:AI學習系統 {n}開始日]]~[[o:date:AI學習系統 {n}結束日]]</td><td>[[o:area:AI學習系統 {n}程度:11]]</td><td>[[o:area:AI學習系統 {n}功能:20]]</td></tr>' for _k, n in ag.ap.AI_EXAMS)
          + '</tbody></table>')
x0 = ag.clean(ag._expand('<p>甲</p>' + TXT_AI + '<p>約定事項:</p>'))
x1 = ag.with_ai_section(x0)
check('AI學習系統 韓檢程度' not in ids(x1) and ids(x1)['AI學習系統 韓檢'] == ids(x0)['AI學習系統 韓檢'] and ids(x1)['AI學習系統 韓檢開始日'] == ids(x0)['AI學習系統 韓檢開始日']
      and 'AI學習系統 韓檢｜3級' in ids(x1) and len(set(ids(x1).values())) == len(ids(x1)) and ag.with_ai_section(x1) == x1, '程度、功能用文字寫的版本換成勾選，科目與日期的代號不變')
# 啟動時把已建立、尚未簽署的舊版換成每科一列：勾選保留、共用的使用期間帶到各科、寫上程度與功能
ka = make('舊版換新', '0933000010', 'ai10@example.com')
act(ka, action='plan', plan_id=P2['id'], start='2027-02-01')
bk = row(ka)['body']
ob = ag.clean(ag._AI_NEW.sub(lambda m: ag._expand(OLD_AI), bk))
with ag.Tx() as c_:
    dk = ag.data_of(row(ka)); fo = ids(ob)
    dk['v'] = {k: x for k, x in dk['v'].items() if k in fo.values()}
    dk['v'].update({fo['AI學習系統 多益']: '1', fo['AI學習系統 韓檢']: '1', fo['AI學習系統開始日']: '2027-03-03', fo['AI學習系統結束日']: '2027-09-09'})
    c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (ob, ag.pack(dk), ka))
    c_.execute("DELETE FROM settings WHERE key='agr_ai_checks_v1'")
ag.init_db()
x = labels(ka)
check(x['AI學習系統 多益'] == x['AI學習系統 韓檢'] == '1' and (x['AI學習系統 多益開始日'], x['AI學習系統 韓檢結束日']) == ('2027-03-03', '2027-09-09') and x['AI學習系統 韓檢｜單字庫'] == '1'
      and not x['AI學習系統 雅思開始日'] and 'AI學習系統開始日' not in x and x['修業開始日'] == '2027-02-01', f'啟動時舊版換成每科一列，勾選與使用期間保留')
# 單字庫、背單字神器移到「開通程度」那一格：舊排法（都在開通功能那一格）啟動時換好，代號與已勾的內容不變
def _old_cells(k, n):
    lv = '　'.join(f'[[o:check:{ag.ap.ai_item(n, ag.ap.AI_LV_NAME[k](x))}]]{ag.ap.AI_LV_NAME[k](x)}' for x in ag.ap.AI_LEVELS.get(k, ())) or '不分級'
    return lv, '　'.join(f'[[o:check:{ag.ap.ai_item(n, f)}]]{f}' for f, _fs in ag.ap.AI_FEATS[k])
OLD_COLS = ('<table class="st"><tbody><tr><th class="n">AI學習系統<br>開通科目</th><th class="n">使用期間</th><th class="n">開通程度</th><th class="n">開通功能</th></tr>'
            + ''.join(f'<tr><td>[[o:check:AI學習系統 {n}]]{n}</td><td>[[o:date:AI學習系統 {n}開始日]]~[[o:date:AI學習系統 {n}結束日]]</td>' + '<td>{}</td><td>{}</td></tr>'.format(*_old_cells(k, n)) for k, n in ag.ap.AI_EXAMS)
            + '</tbody></table>')
kc = make('換格子', '0933000011', 'ai11@example.com')
act(kc, action='plan', plan_id=P2['id'], start='2027-02-01')
before = {l: x for l, x in labels(kc).items() if '｜課本' not in l}      # 舊排法還沒有課本冊數
oc = ag.clean(ag._AI_NEW.sub(lambda m: ag._expand(OLD_COLS), row(kc)['body']))
with ag.Tx() as c_:
    dk = ag.data_of(row(kc)); now_ids, old_ids = ids(row(kc)['body']), ids(oc)
    dk['v'] = {old_ids[l]: dk['v'][i] for l, i in now_ids.items() if i in dk['v'] and l in old_ids}
    c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (oc, ag.pack(dk), kc))
    c_.execute("DELETE FROM settings WHERE key='agr_ai_cols_v2'")
ag.init_db()
nb = row(kc)['body']
cell = lambda b, name: re.search(r'<td>((?:(?!</td>).)*data-label="' + re.escape(name) + r'"(?:(?!</td>).)*)</td>', b, re.S).group(1)
check(ids(nb) == ids(oc) and labels(kc) == before and 'AI學習系統 韓檢｜3級' in cell(nb, 'AI學習系統 韓檢｜單字庫') and 'AI學習系統 韓檢｜單字庫' not in cell(nb, 'AI學習系統 韓檢｜TOPIK I 模考')
      and '<br>不分級' in cell(nb, 'AI學習系統 多益｜背單字神器') and 'AI學習系統 日檢｜N5' in cell(nb, 'AI學習系統 日檢｜單字庫') and '<td>—</td>' in nb
      and ag.with_ai_section(nb) == nb, '單字庫、背單字神器移到開通程度那一格，代號與已勾的內容不變')
cl = cell(nb, 'AI學習系統 韓檢｜單字庫'); cj = cell(nb, 'AI學習系統 日檢｜N5')
check(cl.index('韓檢｜背單字神器') < cl.index('<br>') < cl.index('韓檢｜1級') and cj.index('日檢｜背單字神器') < cj.index('<br>') < cj.index('日檢｜N5'), '單字庫、背單字神器在級數上面')
# 前一版（等級在上、單字庫在下）啟動時也換成新排法
def _mid_cells(k, n):
    lv, fs = _old_cells(k, n)
    box = lambda keep: '　'.join(f'[[o:check:{ag.ap.ai_item(n, f)}]]{f}' for f, _fs in ag.ap.AI_FEATS[k] if (f in ag._AI_WORDS) == keep)
    return lv + '<br>' + box(True), box(False) or '—'
MID_COLS = OLD_COLS.split('</th></tr>')[0] + '</th></tr>' + ''.join(f'<tr><td>[[o:check:AI學習系統 {n}]]{n}</td><td>[[o:date:AI學習系統 {n}開始日]]~[[o:date:AI學習系統 {n}結束日]]</td>' + '<td>{}</td><td>{}</td></tr>'.format(*_mid_cells(k, n)) for k, n in ag.ap.AI_EXAMS) + '</tbody></table>'
mc = ag.clean(ag._AI_NEW.sub(lambda m: ag._expand(MID_COLS), nb))
with ag.Tx() as c_:
    dk = ag.data_of(row(kc)); now_ids, mid_ids = ids(nb), ids(mc)
    dk['v'] = {mid_ids[l]: dk['v'][i] for l, i in now_ids.items() if i in dk['v'] and l in mid_ids}
    c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (mc, ag.pack(dk), kc))
    c_.execute("DELETE FROM settings WHERE key='agr_ai_cols_v2'")
check('不分級<br>' in mc and '<br>不分級' not in mc, '測試用的前一版排法')
ag.init_db()
nb2 = row(kc)['body']
cl = cell(nb2, 'AI學習系統 韓檢｜單字庫')
check(ids(nb2) == ids(mc) and labels(kc) == before and cl.index('韓檢｜單字庫') < cl.index('韓檢｜1級') and '<br>不分級' in nb2 and '不分級<br>' not in nb2 and ag.with_ai_section(nb2) == nb2,
      '前一版排法啟動時換成單字庫在上，代號與已勾的內容不變')
# 日檢的單字庫、背單字神器原本合成一格：啟動時拆開，原本有勾的兩格都勾；已簽署的不動、照樣認得
def _joined(b):
    b = re.sub(r'　<span[^>]*data-label="AI學習系統 日檢｜背單字神器"[^>]*></span>背單字神器', '', b)
    b = re.sub(r'(data-label="AI學習系統 日檢｜)單字庫("[^>]*></span>)單字庫', r'\1A 單字庫與背單字神器\2A 單字庫與背單字神器', b)
    return re.sub(r'(data-label="AI學習系統 日檢｜)模擬考("[^>]*></span>)模擬考', r'\1B 模考\2B 模考', b)
jl = 'AI學習系統 日檢'
for tick in ('1', ''):
    jo = _joined(row(kc)['body']); jid = ids(jo)
    check(jl + '｜A 單字庫與背單字神器' in jid and jl + '｜B 模考' in jid and jl + '｜背單字神器' not in jid, '測試用的合併一格')
    with ag.Tx() as c_:
        dk = ag.data_of(row(kc))
        dk['v'] = {k: x for k, x in dk['v'].items() if k in jid.values()}
        dk['v'].update({jid[jl]: '1', jid[jl + '｜A 單字庫與背單字神器']: tick, jid[jl + '｜B 模考']: '1', jid[jl + '｜N5']: '1'})
        c_.execute('UPDATE agreements SET body=?, data=? WHERE id=?', (jo, ag.pack(dk), kc))
        c_.execute("DELETE FROM settings WHERE key='agr_jlpt_words_v1'")
    old_got = ag.ai_checked(jo, dk['v'])['jlpt']
    ag.init_db()
    jr = row(kc); jv = ag.data_of(jr)['v']; jn = ids(jr['body'])
    keep = lambda b, v: {l: v.get(i) or '' for l, i in ids(b).items() if '日檢｜' not in l}
    check(jv.get(jn[jl + '｜單字庫'], '') == jv.get(jn[jl + '｜背單字神器'], '') == tick and jv[jn[jl + '｜模擬考']] == '1' and 'A 單字庫' not in jr['body'] and 'B 模考' not in jr['body']
          and keep(jo, dk['v']) == keep(jr['body'], jv) and len(set(jn.values())) == len(jn), f'日檢拆成單字庫、背單字神器兩格（原本{"有" if tick else "沒"}勾），其他內容不變')
    check(set(old_got['features']) == set(ag.ai_checked(jr['body'], jv)['jlpt']['features']) == ({'learn', 'vocab_quiz', 'mock'} if tick else {'mock'}), '拆開前後開通的功能相同，舊名稱仍認得')
jv[jn[jl + '｜單字庫']] = '1'
check(ag.ai_checked(jr['body'], jv)['jlpt']['features'] == ['learn', 'mock'], '日檢可以只開單字庫')
with app.app_context():
    f_, e_ = _acc._access_from_form({'jlpt__on': '1', 'jlpt__opt__vocab': '1', 'jlpt__lv__5': '1'})
check(f_['jlpt']['features'] == ['learn', 'vocab_quiz'] and not e_, '更新前開著的審核頁照樣存得進去')
t0 = ag.clean(ag._expand('<p>甲</p><p>約定事項:</p><p>乙</p>'))
t1 = ag.with_ai_section(t0)
check(t1 != t0 and t1.index('AI學習系統') < t1.index('約定事項') and ag.with_ai_section('<p>沒有約定事項</p>') == '<p>沒有約定事項</p>', '舊範本補上這一段；找不到位置的不動')

E = ag._expand
od = ('<p class="li">3.堂數制課程約定：<br>' + E('英文課程：每週[[o:text:英文堂數制每週堂數:3:]]堂課，一堂課1.5小時，補課期限[[o:text:英文補課期限（月）:3:]]個月（[[o:date:英文補課開始日]]至[[o:date:英文補課結束日]]）。<br>'
      '韓文課程：每週[[o:text:韓文堂數制每週堂數:3:]]堂課，一堂課1.5小時，補課期限[[o:text:韓文補課期限（月）:3:]]個月。<br>') + ag._CLAUSE_END.format('各課程補課期限內'))
nd = ag.with_makeup_after(od)
T = lambda b: re.sub(r'<span[^>]*data-label="([^"]*)"[^>]*></span>', '＿', b)
check(T(nd) == '<p class="li">3.堂數制課程約定：<br>英文課程：每週＿堂課，一堂課1.5小時。<br>韓文課程：每週＿堂課，一堂課1.5小時。<br>如學員因自行缺課，排課系統顯示未扣課，以便學員安排補課，可於各課程補課期限內完成，逾期恕無法辦理補課。'
      '<br>英文課程補課期限＿個月（＿至＿）。<br>韓文課程補課期限＿個月。</p>' and [f['id'] for f in ag.fields_of(ag.clean(nd))] and sorted(f['label'] for f in ag.fields_of(nd)) == sorted(f['label'] for f in ag.fields_of(od))
      and ag.with_makeup_after(nd) == nd and ag.with_lang_clause(nd, ['英文', '韓文']) == nd, f'雙修：補課期限與日期移到「逾期恕無法辦理補課。」後面，空格都留著 {T(nd)[-60:]}')
j7 = make('補課順序', '0933000007', 'mk7@example.com')
act(j7, action='plan', plan_id=P2['id'], **{'start_英文': '2027-01-12', 'end_英文': '2027-04-11', 'start_韓文': '2027-03-01'})
b7 = row(j7)['body']
i7 = b7.index('逾期恕無法辦理補課。')
check(b7.index('data-label="英文補課期限（月）"') > i7 and b7.index('data-label="韓文補課結束日"') > i7 and b7.index('data-label="韓文堂數制每週堂數"') < i7, '新帶入的雙修協議書也是這個順序')
check((labels(j7)['信託開始日（簽約日）'], labels(j7)['信託結束日']) == ('2027-01-12', '2028-01-11'), '信託期間帶入開課日起算一年（雙修從最早的開課日）')
check(labels(j7)['英文補課開始日'] == '2027-04-12' and labels(j7)['韓文補課結束日'] > '2028-03-01', '補課期間照樣自動帶入')
j8 = make('時間制', '0933000008', 'mk8@example.com')
j9 = make('啟動改寫', '0933000009', 'mk9@example.com')
old = '<p class="li">3.堂數制課程約定：每週時數共' + ag._expand('[[o:text:堂數制每週時數:3:]]') + '小時共' + ag._expand('[[o:text:堂數制每週堂數:3:]]') + '堂課。</p>'
new = ag.with_lesson_hours(old)
check(re.sub(r'<span[^>]*></span>', '＿', new) == '<p class="li">3.堂數制課程約定：每週＿堂課，一堂課1.5小時。</p>' and '堂數制每週時數' not in new and ag.with_lesson_hours(new) == new
      and '堂數制每週時數' not in classes.q1('SELECT body FROM agr_templates ORDER BY id')['body'], '堂數制課程約定改成「每週＿堂課，一堂課1.5小時」，每週堂數的空格留著')

print('側邊選單：業務專區')
sd_ = lambda c, u=P: c.get(u).get_data(as_text=True)
h_ = sd_(amy); i_ = h_.index('業務專區'); j_ = h_.index('排課選課', i_)
check(h_.count(f'href="{P}">線上協議書') == 1 and f'sd-link on" href="{P}">線上協議書' in h_[i_:j_] and '業務專區' in sd_(ro) and '業務專區' in sd_(ro, '/admin/') and 'sd-link' in sd_(tea, '/admin/classes/teach') and '業務專區' not in sd_(tea, '/admin/classes/teach'),
      '線上協議書在業務專區，排課選課裡不重複；教師看不到')
print('請假那一點改成兩點')
seed_ = classes.q1('SELECT body FROM agr_templates ORDER BY id')['body']
check('5.補習班時間制或密集班提供請假制度，學員辦理請假期間仍屬在班期間計算' in seed_ and '6.時間制或密集班在課程期間內請假' in seed_ and '7.學員因個人因素申請至其他分校上課' in seed_
      and 'data-label="約定課程' not in seed_ and '雖有提供請假服務' not in seed_, '新範本是使用者給的文字，三格日期拿掉、後面的點往後編號')
new5 = ('<p class="li">5.補習班時間制或密集班提供請假制度，甲，將會依原本約定課程期間辦理。</p>\n<p class="li">6.時間制或密集班在課程期間內請假　＿7天至30天　＿7天至90天。且課程到期之申請補課期間亦不得要求退費。</p>'
        '\n<p class="li">7.分校。</p><p>師資：</p><p class="li">6.不動。</p>')
old5 = ag._expand('<p class="li">5.補習班雖有提供請假服務（時間制或密集班），甲，將會依原本約定課程期間辦理。課程[[o:text:約定課程名稱:9:key=tcourse]]開課日[[o:date:約定課程開始日::key=tstart]]~'
                  '[[o:date:約定課程結束日::key=tend]]。且課程到期之申請補課期間亦不得要求退費。</p>\n<p class="li">6.分校。</p><p>師資：</p><p class="li">6.不動。</p>')
got5 = ag.with_leave_clause(old5)
check(T(got5) == new5 and ag.with_leave_clause(got5) == got5 and [(f['t'], f['who']) for f in ag.fields_of(got5)] == [('check', 'o')] * 2, f'舊條文換成新的兩點，兩個勾選由櫃台填，重跑不變 {T(got5)}')
# 啟動時的一次性更新：未簽署的換掉、已填的其他內容不變；已簽署的不動
act(j9, action='plan', plan_id=P1['id'], start='2027-01-01')
b9, l9 = row(j9)['body'], labels(j9)
i_ = b9.index('<p class="li">5.補習班'); e_ = b9.index('<p>師資：</p>')
was9 = b9[:i_] + ag.clean(old5.split('<p>師資')[0]) + b9[e_:]
sg_ = classes.q1("SELECT id, body FROM agreements WHERE status='signed' ORDER BY id")
with ag.Tx() as c_:
    c_.execute('UPDATE agreements SET body=? WHERE id=?', (was9, j9))
    c_.execute('UPDATE agreements SET body=? WHERE id=?', (was9, sg_['id']))
    c_.execute("DELETE FROM settings WHERE key='agr_leave_clause_v1'")
ag.init_db()
n9 = labels(j9)
check('約定課程名稱' not in n9 and '請假7天至90天' in n9 and not n9['請假7天至30天'] and {k: x for k, x in n9.items() if '請假7' not in k} == {k: x for k, x in l9.items() if '請假7' not in k}
      and row(sg_['id'])['body'] == was9, '啟動時未簽署的換成新條文、已填內容不變、不預先勾選；已簽署的不動')
with ag.Tx() as c_:
    c_.execute('UPDATE agreements SET body=? WHERE id=?', (sg_['body'], sg_['id']))
oldp = ag._expand('聯絡電話：[[s:text:聯絡電話:9:req]]')
check('data-key="phone"' in ag.with_party_phone(oldp) and 'key === \'phone\'' in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'agreement_sign.js'), encoding='utf-8').read(), '立約書人的聯絡電話和手機連動，簽署頁開啟時帶入')

# 複製給另一位學員：櫃台填的照抄，個人資料、簽名、收據編號不抄；新的一份待簽署、各自獨立
new = dict(csrf='tok', template=t['id'], branch=TPE, name='測試甲', phone='0912-345-678', email='A@example.com')
c1 = make('一起報名甲', '0955000001', 'pair1@example.com')
act(c1, action='plan', plan_id=P2['id'], start='2027-02-01')
put(c1, **{'收據編號': 'R-777', '完成註冊金額': '88000', '學員編號': 'A001', '地址': '甲的地址一號', '身分證統一編號': 'A123456789'})
r1 = row(c1)
r = act(c1, action='copy', name='一起報名乙', student_no='A002', phone='0955000002', email='pair2@example.com')
c2 = int(r.location.rsplit('/', 1)[1])
r2 = row(c2); l1, l2 = labels(c1), labels(c2)
diff = {k for k in l1 if l1[k] != l2.get(k)}
blob = r2['body'] + json.dumps(ag.data_of(r2), ensure_ascii=False)
check(c2 != c1 and r2['status'] == 'open' and r2['token'] != r1['token'] and not r2['learner_id'] and not r2['plan_rec'] and not r2['ai_rec'] and not r2['copy_of']
      and (r2['name'], r2['phone'], r2['email'], r2['branch'], r2['plan_id'], r2['body']) == ('一起報名乙', '0955000002', 'pair2@example.com', r1['branch'], r1['plan_id'], r1['body'])
      and r2['plan_opt'] == r1['plan_opt'] and r2['ai_opt'] == r1['ai_opt'], '複製出一份新的待簽署協議書，班別與內文相同、連結不同')
check(l2['學員編號'] == 'A002' and l2['手機'] == '0955000002' and l2['完成註冊金額'] == '88000' and l2['修業開始日'] == '2027-02-01' and l2['AI學習系統 多益'] == '1' and not l2['收據編號']
      and diff <= {'學員編號', '手機', '聯絡電話', '收據編號', '地址', '身分證統一編號'} | {f['label'] for f in ag.fields_of(r1['body']) if f['who'] == 's'}
      and not any(x in blob for x in ('一起報名甲', '0955000001', 'A001', '甲的地址一號', 'A123456789', 'R-777', 'pair1@')), '櫃台內容照抄，原學員的個資、學號、收據編號不會出現在新的一份')
put(c2, **{'完成註冊金額': '99000'})
check(labels(c1)['完成註冊金額'] == '88000' and row(c1)['rev'] == r1['rev'], '複製後兩份各自獨立')
n0 = classes.q1('SELECT COUNT(*) n FROM agreements')['n']
check(act(c1, action='copy', name='').status_code == 302 and ro.post(f'{P}/{c1}', data=dict(csrf='tok', action='copy', name='丙')).status_code == 403
      and classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == n0, '沒填姓名不複製，唯讀人員不能複製')
hc = amy.get(f'{P}/{c1}').get_data(as_text=True)
check(hc.count('data-copy-next aria') == 2 and '兩位學員一起報名' not in hc and 'data-copy-next aria' not in ro.get(f'{P}/{c1}').get_data(as_text=True), '最上面與最下面都有「複製內容給下一位學生」')
lh, lr = amy.get(P).get_data(as_text=True), ro.get(P).get_data(as_text=True)
check(f'data-url="{P}/{c1}"' in lh and 'id="copy"' in lh and 'value="tok"' in lh.split('id="copy"')[1][:900] and 'data-copy-next' not in lr and 'id="copy"' not in lr, '清單每一列可以直接按「複製」，唯讀人員沒有')
check('value="copy"' in hc and 'data-save-first' in hc and 'value="copy"' not in ro.get(f'{P}/{c1}').get_data(as_text=True), '協議書頁有複製給另一位學員，唯讀人員沒有')

print('連結預覽、簽完直接註冊')
NOTE = '只需簽名＋手機號碼 → 按確認 → 直接註冊 → 直接開通'


def sign_in(i, name, phone, email):
    """用同一個瀏覽器簽署，回 (瀏覽器, 簽署網址, 簽完那一頁)。"""
    a, c = row(i), app.test_client()
    u, f_ = f"/agreement/{a['token']}", ag.fields_of(a['body'])
    vv = {f['id']: {'name': name, 'phone': phone}.get(f['key'], {'date': '2000-01-01', 'check': '1'}.get(f['t'], 'x')) for f in f_ if f['who'] == 's' and f['req'] == '1'}
    r = c.post(u, json=dict(rev=a['rev'], values=vv, email=email, minor=False, agree=True, signs={f['id']: PNG for f in f_ if f['t'] == 'sign' and f['req'] == '1'}))
    return c, u, r.json['ok'] and c.get(u).get_data(as_text=True)


def set_pw(c, u, pw='abc123', pw2=None, csrf=None):
    with c.session_transaction() as ss:
        tok = csrf or ss.get('form_csrf', '')
    return c.post(u + '/account', data=dict(csrf=tok, password=pw, password2=pw if pw2 is None else pw2))


def who(email):
    with app.app_context():
        got = [(s.id, s.status, bool(s.password_hash), json.loads(s.access or '{}'), s.name) for s in Student.query.filter_by(email=email)]
    return got


z1 = make('直接註冊', '0944000001', 'z1@example.com')
act(z1, action='plan', plan_id=P2['id'], start='2027-02-01')
h = anon.get(f"/agreement/{row(z1)['token']}").get_data(as_text=True)
check('<meta property="og:title" content="直接註冊 的線上協議書｜驅勢英日韓">' in h and f'<meta property="og:description" content="{NOTE}">' in h, '待簽署的連結預覽有學生姓名與說明字樣')
h = amy.get(f'{P}/{z1}').get_data(as_text=True)
check(f'data-text="直接註冊 的線上協議書\n{NOTE}"' in h and '?n=' in h and '尚未填寫電子郵件' not in h, '複製連結一併帶上姓名與說明')
z0 = make('沒信箱', '0944000009', '')
check('尚未填寫電子郵件' in amy.get(f'{P}/{z0}').get_data(as_text=True), '沒填電子郵件時提醒櫃台')
act(z0, action='email', email='不是信箱')
check(not row(z0)['email'] and ro.post(f'{P}/{z0}', data=dict(csrf='tok', action='email', email='z0@example.com')).status_code == 403, '格式不對不存，唯讀人員不能改')
act(z0, action='email', email='Z0@example.com')
check(row(z0)['email'] == 'z0@example.com' and 'value="z0@example.com"' in anon.get(f"/agreement/{row(z0)['token']}").get_data(as_text=True), '櫃台補上電子郵件後，簽署頁直接帶入')
c, u, h = sign_in(z1, '直接註冊', '0944000001', 'z1@example.com')
check('最後一步：設定登入密碼' in h and 'AI學習系統已開通：多益（2027/02/01 起可使用）、韓檢。' in h and 'z1@example.com' in h, '簽完同一頁設定密碼，註明英文從約定開課日起可用')
h = anon.get(u).get_data(as_text=True)
check('直接註冊 的' not in h and 'z1@example.com' not in h and 'name="password"' not in h and set_pw(anon, u).status_code == 404, '別的瀏覽器開已簽署的連結：預覽不顯示姓名、不能設定密碼')
check(set_pw(c, u, csrf='bad').status_code == 400 and '兩次輸入的密碼不一致' in set_pw(c, u, pw2='zzz').get_data(as_text=True)
      and '密碼至少須 6 個字元' in set_pw(c, u, pw='123').get_data(as_text=True) and not who('z1@example.com')[0][2], 'csrf 不對、密碼太短、兩次不一致都擋下')
r = set_pw(c, u)
sid_, st_, pw_, acc, _n = who('z1@example.com')[0]
check(r.status_code == 302 and r.location.endswith(f'/dashboard/{sid_}') and c.get(r.location + '/topik').status_code == 200 and c.get(f'/vocab-quiz/{sid_}').status_code == 200
      and c.get(r.location + '/toeic').status_code == 302
      and st_ == 'active' and pw_ and set(acc) == {'toeic', 'topik'}, '設定密碼後直接登入，韓檢馬上能用，多益要等約定開課日')
with app.app_context():
    h0 = db.session.get(Student, sid_).password_hash
check(set_pw(c, u, pw='hacked9').status_code == 302 and '您目前已登入' in c.get(u).get_data(as_text=True), '設定過密碼後顯示已登入')
with app.app_context():
    check(db.session.get(Student, sid_).password_hash == h0, '已有密碼的帳號不能從簽署頁改密碼')

z2 = make('直接註冊', '0944000001', 'z1@example.com')
act(z2, action='plan', plan_id=P2['id'], start='2028-02-01')
c, u, h = sign_in(z2, '直接註冊', '0944000001', 'z1@example.com')
check('請以原本的密碼登入' in h and 'name="password"' not in h, '續約、已有密碼的學生：請用原本的密碼登入')

z3 = make('只買課程', '0944000003', 'z3@example.com')
c, u, h = sign_in(z3, '只買課程', '0944000003', 'z3@example.com')
check('最後一步：設定登入密碼' in h and 'AI學習系統已開通' not in h and not who('z3@example.com'), '沒勾 AI學習系統也能直接註冊')
r = set_pw(c, u)
got = who('z3@example.com')
check(r.status_code == 302 and len(got) == 1 and got[0][1] == 'active' and got[0][2] and not got[0][3] and c.get(r.location).status_code == 200
      and c.get(f'/vocab-quiz/{got[0][0]}').status_code == 302 and c.get(f'/classes/{got[0][0]}').status_code == 200, '註冊後可用選課系統，沒有開通 AI學習系統的功能')
check(classes.q1('SELECT student_id FROM learners WHERE id=?', (row(z3)['learner_id'],))['student_id'] == got[0][0], '帳號連到協議書建立的學員')

with app.app_context():
    db.session.add_all([Student(token='agr-z4', name='別人的帳號', email='z4@example.com', phone='', status='active', campus='台北'),
                        Student(token='agr-z5', name='電話不同人', email='z5@example.com', phone='0900000000', status='active', campus='台北'),
                        Student(token='agr-z6', name='停用學生', email='z6@example.com', phone='0944000006', status='disabled', campus='台北'),
                        Student(token='agr-z7', name='櫃台建檔', email='z7@example.com', phone='0944000007', status='pending', campus='台北')])
    db.session.commit()
for n_, m_, why_ in (('冒用', 4, '姓名、電話都對不上的沒密碼帳號'), ('電話不同人', 5, '電話不同'), ('停用學生', 6, '停用的帳號')):
    i_ = make(n_, f'094400000{m_}', f'z{m_}@example.com')
    c, u, h = sign_in(i_, n_, f'094400000{m_}', f'z{m_}@example.com')
    set_pw(c, u)
    check('需由櫃台確認' in h and 'name="password"' not in h and not who(f'z{m_}@example.com')[0][2], why_ + '：請洽櫃台，不能設定密碼')
i_ = make('櫃台建檔', '0944000007', 'z7@example.com')
c, u, h = sign_in(i_, '櫃台建檔', '0944000007', 'z7@example.com')
r = set_pw(c, u)
got = who('z7@example.com')
check(len(got) == 1 and got[0][2] and got[0][1] == 'active' and c.get(r.location).status_code == 200, '櫃台先建檔、還沒密碼的帳號：直接接手並開通，不多建一筆')

print('— 已自行註冊、等待開通的學生：簽完協議書自動合併並開通')
with app.app_context():
    from werkzeug.security import generate_password_hash
    for m_, n_ in ((1, '先註冊甲'), (2, '先註冊乙'), (3, '先註冊丙'), (4, '先註冊丁')):
        db.session.add(Student(token=f'agr-y{m_}', name=n_, email=f'y{m_}@example.com', phone=f'094500000{m_}', status='pending', campus='台北',
                               password_hash=generate_password_hash('mypass1'), courses='["ielts", "korean"]'))
    db.session.commit()
    sid = {m_: Student.query.filter_by(email=f'y{m_}@example.com').one().id for m_ in (1, 2, 3, 4)}
y1 = make('先註冊甲', '0945000001', 'y1@example.com')
act(y1, action='plan', plan_id=P2['id'], start='2027-02-01')
y3 = make('先註冊丙', '0945000099', 'other@example.com')
with app.app_context():
    db.session.add(Student(token='agr-y9', name='先註冊戊', email='y9@example.com', phone='0945000009', status='pending', campus='台北', password_hash='x'))
    db.session.commit()
make('先註冊戊', '', '')
h = amy.get('/admin/classes/approvals?tab=pending').get_data(as_text=True)
check('協議書待簽署，簽完自動開通' in h and '協議書待簽署，但電子郵件、手機與註冊資料不同，請先核對' in h and '填寫與註冊相同的手機、電子郵件即自動開通' in h, '審核名單標出協議書簽完會不會自動開通')
h = amy.get('/admin/').get_data(as_text=True)
check('待簽協議書' in h and '協議書待核對' in h, '後台首頁也標出')
h = amy.get(f'/admin/students/{sid[1]}').get_data(as_text=True)
check('學生簽署後自動開通' in h and f'{P}/{y1}' in h, '審核頁說明簽完會自動合併，並連到協議書')
c, u, h = sign_in(y1, '先註冊甲', '0945000001', 'y1@example.com')
got = who('y1@example.com')
check(len(got) == 1 and got[0][1] == 'active' and set(got[0][3]) == {'toeic', 'topik'} and '請以原本的密碼登入' in h, '同一個電子郵件：合併到原本的帳號並開通，用原本的密碼登入')
check(classes.q1('SELECT student_id FROM learners WHERE id=?', (row(y1)['learner_id'],))['student_id'] == sid[1], '方案與註冊帳號連在一起')
y2 = make('先註冊乙', '0945000002', '')
c, u, h = sign_in(y2, '先註冊乙', '0945000002', 'y2-new@example.com')
got = who('y2@example.com')
check(got[0][1] == 'active' and not who('y2-new@example.com') and 'y2***@example.com' in h and 'y2-new@example.com' not in h
      and classes.q1('SELECT student_id FROM learners WHERE id=?', (row(y2)['learner_id'],))['student_id'] == sid[2], '電子郵件不同但姓名、手機相同，也沒勾 AI學習系統：一樣合併並開通，不多建帳號')
c, u, h = sign_in(y3, '先註冊丙', '0945000099', 'other@example.com')
check(who('y3@example.com')[0][1] == 'pending', '只有姓名相同的不會自動合併')
h = amy.get('/admin/classes/approvals?tab=pending').get_data(as_text=True)
check('協議書已簽署，尚未自動開通' in h, '簽完仍對不上的，名單提醒核對')
y4 = make('先註冊丁', '0945000088', 'y4@example.com')
sign_in(y4, '先註冊丁', '0945000088', 'y4@example.com')
check(who('y4@example.com')[0][1] == 'pending', '電子郵件相同、手機不同：不自動開通，由櫃台確認')

print('各校區專用範本（新竹分校版：只有最後一張不同）')
HS = next(b['name'] for b in classes.branches() if classes.campus_of(b['name']) == '新竹')
th = classes.q1("SELECT * FROM agr_templates WHERE campus='新竹'")
t0 = classes.q1("SELECT * FROM agr_templates WHERE campus='' ORDER BY id")
pg = lambda b: b.split('<div class="pg">')[1:]
fh = ag.fields_of(th['body'])
PV = f'<p class="li">{ag.LAST_SHEETS["新竹"]["prevail"]}</p>\n'
check(classes.q1("SELECT COUNT(*) n FROM agr_templates WHERE campus='新竹'")['n'] == 1 and len(pg(th['body'])) == 3 and pg(th['body'])[0].replace(PV, '') == pg(FIRST)[0].replace('工本費20元', '工本費100元'), '自動做出一份，第一頁和館前分校版相同，只有上課證補辦費照新竹')
check(th['body'].count(PV + '<p class="sg">確認以上資料無誤') == 1 and '條文為準' not in t0['body'], '第一張簽名上面有「以新竹為準」，館前分校版沒有')
check('工本費20元' not in th['body'] and th['body'].count('100元') == 2 and '工本費20元' in t0['body'], '上課證補辦費：新竹版兩處都是 100 元，館前分校版不變')
check('服務契約書2-2' not in th['body'] and '套裝課程' in pg(th['body'])[1] and '第十七條' in pg(th['body'])[2], '後面兩頁是新竹自己的，沒有台北的第二張')
check(not re.search('館前|臺北市|台北市', th['body']) and '第36條規定' in th['body'] and '第十七條' in th['body'] and '20240821版' in th['body'] and '館前' in t0['body'], '最後一張是新竹的條文，沒有台北的內容；館前分校版不變')
check('[[' not in th['body'] and len({f['id'] for f in fh}) == len(fh) == len(ag.FIELD_RE.findall(ag.clean(th['body']))) and len({f['label'] for f in fh}) == len(fh), '空格代號與名稱都不重複')
ag.init_db()
check(classes.q1("SELECT COUNT(*) n FROM agr_templates WHERE campus='新竹'")['n'] == 1, '重新啟動不會重複建立')
zc = make('竹校舊', '0977000111', 'hs0@example.com', template=th['id'], branch=HS)
with classes.Tx() as c:      # 上線前已建立的範本與待簽署協議書
    c.execute("DELETE FROM settings WHERE key IN ('agr_hsinchu_card_v1', 'agr_hsinchu_prevail_v1')")
    for tb, i in (('agr_templates', th['id']), ('agreements', zc)):
        c.execute(f"UPDATE {tb} SET body=REPLACE(REPLACE(body, '工本費100元', '工本費20元'), ?, '') WHERE id=?", (PV, i))
ag.init_db()
check(all(b.count(PV) == 1 and '工本費100元' in b and '工本費20元' not in b for b in (row(zc)['body'], classes.q1('SELECT body FROM agr_templates WHERE id=?', (th['id'],))['body'])), '已建立的新竹範本與待簽署協議書一起改')
check(classes.q1('SELECT body FROM agr_templates WHERE id=?', (t0['id'],))['body'] == t0['body'], '館前分校範本不動')
n0 = classes.q1('SELECT COUNT(*) n FROM agreements')['n']
make_err = amy.post(P, data=dict(new, template=th['id'], branch=TPE, name='新竹錯'))
check(classes.q1('SELECT COUNT(*) n FROM agreements')['n'] == n0, '台北的學生不能用新竹專用範本')
h = amy.get(P).get_data(as_text=True)
check(f'<option value="{th["id"]}" data-campus="新竹">' in h and 'data-campus="新竹"' in h.split('name="branch"')[1], '建立表單依校區自動選範本')
z1 = make('竹校甲', '0977123456', 'hs1@example.com', template=th['id'], branch=HS)
x = labels(z1)
check(x['收受定型化契約日'] == ag.today().isoformat() and x['學生姓名（甲方）'] == '竹校甲' and x['手機（甲方）'] == '0977123456' and x['Mail'] == 'hs1@example.com', '姓名、手機、電子郵件、收受日自動帶入')
act(z1, action='plan', plan_id=P1['id'], start='2027-01-01')
x = labels(z1)
check((x['第三條修業開始日'], x['第三條修業結束日'], x['班別名稱']) == ('2027-01-01', '2027-07-31', 'N5-N4'), '選班別：班別名稱、修業期間帶入')
w = ag.ai_want(row(z1))
check(set(w) == {'jlpt'} and w['jlpt']['levels'] == [5, 4] and w['jlpt']['course_end'] == '2027-07-31', f'沒有開通表：AI學習系統依班別帶入 {w}')
act(z1, action='plan', plan_id=P1['id'], start='2027-01-01', lessons='50')
check(ag.plan_state(row(z1))['terms']['lessons'] == {'日文': 50}, '沒有課程表：手動輸入的堂數另外記著')
h = amy.get(f'{P}/{z1}').get_data(as_text=True)
check('id="ai"' in h and '不印在協議書上' in h and '日檢' in h, '協議書頁仍可選擇 AI學習系統科目')

act(z1, action='ai', jlpt__on='1', jlpt__opt__learn='1', jlpt__lv__5='1')
check({k: e['features'] for k, e in ag.ai_want(row(z1)).items()} == {'jlpt': ['learn']}, '專員調整的科目與細項照用')
act(z1, action='ai')
check(ag.ai_want(row(z1)) == {}, '專員全部取消就不開通')
act(z1, action='plan', plan_id=P2['id'], start='2027-01-01', start_英文='2027-01-01', end_英文='2027-06-30', start_韓文='2027-02-01', end_韓文='2027-12-31')
x = labels(z1)
check((x['第三條修業開始日'], x['第三條修業結束日']) == ('2027-01-01', '2027-12-31') and ag.plan_state(row(z1))['terms']['langs']['韓文']['start'] == '2027-02-01', '雙修：第三條是整份的最早到最晚，各語言期間另外記著')
w = ag.ai_want(row(z1))
check('topik' in w and w['topik']['course_start'] == '2027-02-01' and 'jlpt' not in w, f'雙修：AI學習系統各科期間跟著各語言 {w}')
put(z1, **{'現金（契約）': '1', '一次全部繳納': '1'})
b = ag.render(row(z1)['body'], ag.data_of(row(z1)), 'view', live=True)
check('loan xo' in b and '乙方收取費用應開立正式收據' not in b.split('loan xo')[1].split('</div>')[0], '沒有分期：只有分期繳納那一行畫叉')
a_, fz = row(z1), ag.fields_of(row(z1)['body'])
r = app.test_client().post(f"/agreement/{a_['token']}", json=dict(rev=a_['rev'], email='hs1@example.com', minor=False, agree=True, signs={f['id']: PNG for f in fz if f['t'] == 'sign'},
                           values={f['id']: '12345' if f['key'] == 'phone' else '2000-01-01' if f['t'] == 'date' else 'x' for f in fz if f['who'] == 's' and f['t'] in ('text', 'date')}))
check(r.status_code == 400 and '手機號碼格式' in r.json['msg'], '手機格式不正確不能送出')
check('<i class="rq">必填</i>' in app.test_client().get(f"/agreement/{a_['token']}").get_data(as_text=True), '手機標示必填')
check(sign(z1, '竹校甲', '0977123456', 'hs1@example.com') and row(z1)['status'] == 'signed' and row(z1)['learner_id'], '學生簽署完成並錄入學員')
check(amy.get(f'{P}/{z1}/print').get_data(as_text=True).count('class="pg"') == 3, '列印三頁')
with app.app_context():
    st_ = classes._['Student'].query.filter_by(email='hs1@example.com').first()
    check(st_ and st_.status == 'active' and 'topik' in json.loads(st_.access or '{}'), '簽署後自動開通 AI學習系統')
check(len(ag.plan_state(row(z1))['rec'].get('cards') or []) == 2, '雙修方案錄入兩張')
print('法定代理人不用強制簽名')
for who_, flag, born, kid in (('未滿甲', True, '', True), ('未滿乙', False, f'{ag.today().year - 15}-01-01', True), ('成年丙', False, '1990-01-01', False)):
    tid = th['id'] if born else t0['id']
    z = make(who_, '09771' + str(20000 + len(who_) * 7 + kid + 3 * flag), f'kid{flag:d}{kid:d}@example.com', template=tid, branch=HS if born else TPE)
    a_ = row(z)
    fz = ag.fields_of(a_['body'])
    r = app.test_client().post(f"/agreement/{a_['token']}", json=dict(rev=a_['rev'], email=a_['email'], minor=flag, agree=True, signs={f['id']: PNG for f in fz if f['t'] == 'sign' and not ag.guardian(f)},
                               values={f['id']: '0977123499' if f['key'] == 'phone' else (born or '1990-01-01') if f['t'] == 'date' else 'x' for f in fz if f['who'] == 's' and f['t'] in ('text', 'date') and not ag.guardian(f)}))
    h, pr = amy.get(f'{P}/{z}').get_data(as_text=True), amy.get(f'{P}/{z}/print').get_data(as_text=True)
    check(r.status_code == 200 and row(z)['status'] == 'signed' and row(z)['learner_id'], f'{who_}：法定代理人沒簽也能送出、錄入學員')
    check(('法定代理人未簽' in h) == kid and ('>未簽<' in h) == kid and ('>未簽<' in pr) == kid, f'{who_}：後台與列印' + ('顯示未簽' if kid else '不另外標示'))
ag.LAST_SHEETS['新竹']['front'] = 2      # 更正前的做法：台北的前兩頁＋新竹兩頁
old4 = ag.campus_body(t0['body'], '新竹').strip()
ag.LAST_SHEETS['新竹']['front'] = 1
check(len(pg(old4)) == 4 and pg(ag.without_second_page(old4)) == [pg(old4)[i] for i in (0, 2, 3)] and ag.without_second_page(t0['body']) == t0['body'] and ag.without_second_page(th['body']) == th['body'], '已上線的四頁版換成三頁，其他範本不變')
with classes.Tx() as c:
    c.execute('UPDATE agr_templates SET body=? WHERE id=?', (old4, th['id']))
    c.execute("DELETE FROM settings WHERE key='agr_hsinchu_3p_v1'")
ag.init_db()
check(classes.q1('SELECT body FROM agr_templates WHERE id=?', (th['id'],))['body'] == ag.without_second_page(old4), '啟動時自動轉換')
U = f"{P}/template/{t0['id']}"
with classes.Tx() as c:
    c.execute("UPDATE agr_templates SET active=0 WHERE campus='' AND id<>?", (t0['id'],))
pay = lambda **k: dict(csrf='tok', payload=json.dumps(dict(dict(rev=t0['updated_at'], name=t0['name'], body=t0['body']), **k)))
check(amy.post(U, data=pay(campus='桃園')).status_code == 400 and amy.post(U, data=pay(campus='火星')).status_code == 400, '至少保留一份不限校區的範本、校區要存在')
r = amy.post(f"{P}/template/{th['id']}", data=dict(csrf='tok', action='copy'))
tc = classes.q1('SELECT * FROM agr_templates ORDER BY id DESC')
r = amy.post(f"{P}/template/{tc['id']}", data=dict(csrf='tok', payload=json.dumps(dict(rev=tc['updated_at'], name='桃園版', body=tc['body'], campus='桃園'))))
check(tc['campus'] == '' and r.json['ok'] and classes.q1('SELECT campus FROM agr_templates WHERE id=?', (tc['id'],))['campus'] == '桃園', '其他校區：複製範本後設定適用校區')

print('桃園、中壢、南崁分校版（只有最後一頁的退費規定與乙方資料不同）')
txt = lambda b: re.sub(r'\s+', '', re.sub(r'<[^>]+>', '', b))
for cam, x in ag.CITY_SHEETS.items():
    tt = classes.q1('SELECT * FROM agr_templates WHERE campus=? ORDER BY id', (cam,))
    a_, b_ = t0['body'], tt['body']
    la, lb = pg(a_)[-1].split('</p>'), pg(b_)[-1].split('</p>')
    diff = [txt(v) for u, v in zip(la, lb) if u != v]
    check(tt['name'] == x['name'] and len(pg(b_)) == len(pg(a_)) and ag.clean(b_) == b_ and ag.fields_of(a_) == ag.fields_of(b_) and not re.search('館前|[臺台]北', b_), f'{cam}：自動做出一份，空格和館前分校版一樣，沒有台北的內容')
    check(len(la) == len(lb) and len(diff) == 14 and all(any(v in d for d in diff) for v in (*x['info'], *(r_ for r_ in x['refund'][:4]))), f'{cam}：最後一頁只換退費規定與乙方資料 {len(diff)}')
    check(pg(b_)[0] == pg(FIRST)[0] and pg(b_)[1] == pg(a_)[1].replace('館前分校', x['head']).replace(ag.ADDR_1, x['info'][3]), f'{cam}：前兩頁只換分校名稱與上課地點')
    br = next(b['name'] for b in classes.branches() if classes.campus_of(b['name']) == cam)
    i_ = make(cam + '生', '09330000' + str(len(cam) + tt['id']).zfill(2), f"c{tt['id']}@example.com", template=tt['id'], branch=br)
    act(i_, action='plan', plan_id=P1['id'], start='2027-01-01')
    h = amy.get(f'{P}/{i_}/print').get_data(as_text=True)
    check(h.count('class="pg"') == len(pg(a_)) and x['info'][2] in h and '2027' in str(labels(i_)['修業開始日']) and '百分之80' in h, f'{cam}：建立、帶入班別、列印')
ag.init_db()
check(all(classes.q1('SELECT COUNT(*) n FROM agr_templates WHERE campus=? AND name=?', (k_, v_['name']))['n'] == 1 for k_, v_ in ag.CITY_SHEETS.items()), '重新啟動不會重複建立')
check(ag.city_body(t0['body'].replace('核准字號：', '字號：'), '桃園') == '' and ag.city_body(t0['body'].replace('</h1>', '台北</h1>', 1), '桃園') == '', '有一處對不上就不建立，不會做出一半的契約')

print('課程科目內容下面的「雲端課」、堂數制的請假兩格打叉')
whoc = ('雲端甲', '0922000081', 'cloud1@example.com')
c1 = make(*whoc)
b_ = row(c1)['body']
check(b_.count('data-label="雲端課堂數"') == 1 and b_.index('保證分數') < b_.index('data-label="雲端課堂數"') < b_.index('贈送課程：') and '不可用於實體課程' in b_ and ag.with_cloud_row(b_) == b_ and ag.clean(b_) == b_, '雲端課在課程科目內容下面一列，不重複加')
noc = re.sub(r'<tr><th class="n">雲端課</th>.*?</tr>', '', b_, flags=re.S)
nid = lambda h: re.sub(r'data-f="[^"]*"', '', h)      # 新加的空格代號是隨機的
check(nid(ag.with_cloud_row(noc)) == nid(b_) and ag.with_cloud_row(ag.campus_body(t0['body'], '新竹')).count('雲端課堂數') == 0, '以前的內文補上這一列、其他不變；新竹版沒有這張表不動')
sgc = classes.q1("SELECT id, body FROM agreements WHERE status='signed' ORDER BY id")
put(c1, **{'保證分數': '88'})
with ag.Tx() as c_:
    c_.execute('UPDATE agreements SET body=? WHERE id IN (?,?)', (noc, c1, sgc['id']))
    c_.execute("DELETE FROM settings WHERE key='agr_cloud_row_v1'")
ag.init_db()
check(nid(row(c1)['body']) == nid(b_) and labels(c1)['保證分數'] == '88' and row(sgc['id'])['body'] == noc, '啟動時：待簽署的加上這一列、已填內容不變，已簽署的不動')
with ag.Tx() as c_:
    c_.execute('UPDATE agreements SET body=? WHERE id=?', (sgc['body'], sgc['id']))
page = lambda i, m='': amy.get(f'{P}/{i}{m}').get_data(as_text=True)
xo = lambda i: page(i).count('class="lvx xo"')
check(xo(c1) == 0 and page(c1).count('class="lvx"') == 2, '還沒選班別、沒填堂數：請假兩格照舊可以勾')
put(c1, **{'請假7天至30天': '1'})
act(c1, action='plan', plan_id=P1['id'], start='2027-01-01')
check(xo(c1) == 2 and page(c1, '/print').count('☒') == 2 and app.test_client().get(f"/agreement/{row(c1)['token']}").get_data(as_text=True).count('☒') == 2, '堂數制：填寫頁、列印、學生簽署頁兩格都打叉')
put(c1, **{'雲端課堂數': '20', '贈送課程內容': '日文', '贈送課程堂數': '3'})
check('20 堂（僅限觀看雲端課程' in page(c1), '簽署前看得到將錄入的雲端課')
check(sign(c1, *whoc) and page(c1, '/print').count('☒') == 2 and not labels(c1)['請假7天至30天'] and ag.data_of(row(c1)).get('lx') == 1, '簽署後照樣打叉，之前勾的不留')
k = cards(row(c1)['learner_id'])[0]
check((k['gift'], k['gift_cloud_left']) == (3, 20), f"雲端課錄入成只能看雲端的堂數，和贈課分開 {k['gift']} {k['gift_cloud_left']}")
act(c1, action='reopen')
check('lx' not in ag.data_of(row(c1)), '退回重簽時重新判斷')
put(c1, **{'雲端課堂數': '10', '贈送課程內容': '雲端課程'})
sign(c1, *whoc)
k = cards(row(c1)['learner_id'])
check(len(k) == 1 and (k[0]['gift'], k[0]['gift_cloud']) == (0, 13), f"重簽只更新有改的；贈送課程寫雲端時相加 {k[0]['gift']} {k[0]['gift_cloud']}")
c2 = make('時間甲', '0922000082', 'cloud2@example.com')
act(c2, action='plan', plan_id=P3['id'], start='2027-01-01')
check(xo(c2) == 0, '不限堂數（時間制）：照舊由櫃台勾')
r_ = lambda **l: (put(c2, **l), xo(c2))[1]
check(r_(**{'全方位課程 共幾堂': '96'}) == 2 and r_(**{'全方位課程 共幾堂': '不限'}) == 0, '協議書改填堂數就是堂數制，改回不限就取消')
v_ = lambda i: (ag.fields_of(row(i)['body']), ag.data_of(row(i))['v'])
with app.app_context():
    check(not ag.ap.by_lessons(*v_(c1), dict(P1, name='日文密集班')) and ag.ap.by_lessons(*v_(c1), P1), '密集班不打叉')
    old_ = row(sgc['id'])
    check('☒' not in ag.render_of(old_, ag.data_of(old_), 'view'), '以前簽署的不變')

print('還沒簽署先錄入：可以報到扣堂，簽署後接續同一個方案')
e1 = make('先錄甲', '0922000091', 'early1@example.com')
check('value="early"' not in page(e1), '還沒選班別時沒有先錄入的按鈕')
act(e1, action='early')
check(not row(e1)['learner_id'], '沒有班別不能先錄入')
act(e1, action='plan', plan_id=P1['id'], start=classes.today().isoformat())
check('先錄入學員資料' in page(e1), '選了班別後可以先錄入')
act(e1, action='early')
le = row(e1)['learner_id']
k = cards(le)
check(le and len(k) == 1 and k[0]['total_quota'] == 126 and row(e1)['status'] == 'open' and '已先錄入，可扣課' in amy.get(P).get_data(as_text=True), f"待簽署就建立學員與方案 {k and k[0]['total_quota']}")
act(e1, action='early')
check(len(cards(le)) == 1, '再按一次不會重複加入')
sub = classes.q1("SELECT cs.subject_id FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=? AND s.grp='日文' AND s.name LIKE '%N5%' ORDER BY s.sort", (k[0]['id'],))['subject_id']
with classes.Tx() as c:
    cid = c.execute('INSERT INTO courses (name, subject_id, weekday, start, end, modes) VALUES (?,?,?,?,?,?)',
                    ('先錄測試課', sub, classes.today().weekday(), '10:00', '11:30', json.dumps(['線上', TPE], ensure_ascii=False))).lastrowid
r_ = amy.post(f'/admin/classes/roll/{cid}', data=dict(csrf='tok', action='walkin', walk_lid=le, walk_mode='線上', day=classes.today().isoformat()), follow_redirects=True).get_data(as_text=True)
used = lambda i: classes.q1('SELECT SUM(used) n FROM card_subjects WHERE card_id=?', (i,))['n']
check(used(cards(le)[0]['id']) == 1 and '已為 先錄甲 報到' in r_, '尚未簽署已可報到扣堂')
act(e1, action='early_off')
check(row(e1)['plan_rec'] and cards(le)[0]['active'], '已有扣課紀錄時不能取消錄入')
put(e1, **{'日文N4 共幾堂': '40', '雲端課堂數': '5'})
check('尚未更新到學員資料' in page(e1), '協議書改過堂數，提醒尚未更新')
check(sign(e1, '先錄甲', '0922000092', 'early1b@example.com'), '學生簽署（更正手機與電子郵件）')
k = cards(le)
l_ = classes.q1('SELECT * FROM learners WHERE id=?', (le,))
check(row(e1)['learner_id'] == le and len(k) == 1 and k[0]['total_quota'] == 106 and k[0]['gift_cloud'] == 5 and used(k[0]['id']) == 1,
      f"簽署後接續同一個方案：堂數依協議書更新、已扣的保留 {k[0]['total_quota']}")
check((l_['phone'], l_['email']) == ('0922000092', 'early1b@example.com') and classes.q1("SELECT COUNT(*) n FROM learners WHERE name='先錄甲'")['n'] == 1, '學生更正的手機、電子郵件跟著更新，沒有多出一位學員')
with app.app_context():
    st_ = Student.query.filter_by(name='先錄甲').all()
    check(len(st_) == 1 and st_[0].email == 'early1b@example.com' and st_[0].status == 'active', f'只有一個帳號、用學生填的電子郵件，簽署後自動開通 {[(x.email, x.status) for x in st_]}')
e2 = make('先錄乙', '0922000093', 'early2@example.com')
act(e2, action='plan', plan_id=P1['id'], start='2027-01-01')
act(e2, action='early')
act(e2, action='early_off')
l2 = row(e2)['learner_id']
check(not row(e2)['plan_rec'] and not [x for x in cards(l2) if x['active']], '還沒扣過堂可以取消錄入，方案停用')
act(e2, action='plan', plan_id=P2['id'], start='2027-01-01')
act(e2, action='early')
sign(e2, '先錄乙', '0922000093', 'early2@example.com')
check(sorted(x['plan_id'] for x in cards(l2) if x['active']) == [P2['id']] * 2, '換班別後重新錄入，簽署後不重複')
e3 = make('先錄甲', '', '')
act(e3, action='plan', plan_id=P1['id'], start='2027-01-01')
act(e3, action='early')
check(not row(e3)['learner_id'] and '歸入 先錄甲' in page(e3), '已有同名的學員：先由工作人員確認，不自動建立')

print('簽約後的開通時間：日韓文簽完就開、英文照約定開課日、選課馬上能用')
import exams  # noqa: E402
now_ = classes.today()
far = classes.add_months(now_, 2).replace(day=1)
iso = lambda d: d.isoformat()
end15 = iso(classes.add_months(far, 15) - classes.timedelta(days=1))
w1 = make('等課甲', '0922000101', 'wait1@example.com')
act(w1, action='plan', plan_id=P2['id'], **{'start_英文': iso(far), 'end_英文': end15, 'start_韓文': iso(far), 'end_韓文': end15})
h = page(w1)
check(f'可使用期間 簽署當天 ～ {end15}' in h and f'可使用期間 {iso(far)} ～ {end15}' in h, '協議書頁列出各科實際可使用期間')
c, u, h = sign_in(w1, '等課甲', '0922000101', 'wait1@example.com')
r = set_pw(c, u)
sid_, _s, _p, acc, _n = who('wait1@example.com')[0]
state = lambda k, d: exams.entry_state(acc[k], d)
day_ = classes.timedelta(days=1)
check(acc['topik']['open_from'] == iso(now_) and acc['topik']['course_end'] == end15 and state('topik', now_) == 'open', '韓文 15 個月、兩個月後開課：簽完當天開通，用到約定期間結束（等課期間多送）')
check(acc['toeic']['open_from'] == iso(far) and state('toeic', far - day_) == 'not_yet' and state('toeic', far) == 'open', '英文：約定開課日當天才開通')
check('多益：' in c.get(r.location + '/ai').get_data(as_text=True) and c.get(r.location + '/toeic').status_code == 302 and c.get(r.location + '/topik').status_code == 200, 'AI學習系統頁說明多益哪天開通')
lw = row(w1)['learner_id']
kor = classes.q1("SELECT cs.subject_id FROM card_subjects cs JOIN cards ON cards.id=cs.card_id JOIN subjects s ON s.id=cs.subject_id WHERE cards.learner_id=? AND s.grp='韓文'", (lw,))['subject_id']
with classes.Tx() as cc:
    wid = cc.execute('INSERT INTO courses (name, subject_id, weekday, start, end, modes) VALUES (?,?,?,?,?,?)',
                     ('等課測試課', kor, now_.weekday(), '23:00', '23:59', json.dumps(['線上'], ensure_ascii=False))).lastrowid
r_ = c.get(f'/classes/{sid_}')
check(r_.status_code == 302 and r_.location.endswith('/pick'), '簽完約、還沒開課：進「課程」直接帶到選課')
tok_ = re.search(r'name="csrf" value="([^"]+)"', c.get(f'/classes/{sid_}/pick').get_data(as_text=True)).group(1)
c.post(f'/classes/{sid_}/pick', data={'csrf': tok_, f'c_{wid}': '線上'})
check([x['id'] for x in classes.enrolled(lw)] == [wid], '還沒開課就可以選課')
nx = classes.next_class(lw, classes.enrolled(lw))
check(nx and far <= nx['day'] < far + 7 * day_ and f'{far.month}/{far.day} 起' in c.get(f'/classes/{sid_}').get_data(as_text=True), '下一堂課從方案開始日算起，之前的課標明何時起上課')
rl = [x for x in classes.roll(classes.course(wid), now_) if x['learner']['id'] == lw][0]
check(not rl['ok'] and rl['problem'] == f'方案 {far.month}/{far.day} 才開始', '點名單標明方案何時開始，開課前不能扣堂')
h = c.get(f'/classes/{sid_}/profile/plans').get_data(as_text=True)
check('目前尚無有效方案' not in h and 'KOR1-3' in h and '尚未開始' in h, '等課期間「方案與堂數」列出已購買、尚未開始的方案')
w2 = make('等課乙', '0922000102', 'wait2@example.com')
act(w2, action='plan', plan_id=P3['id'], start=iso(now_ - 5 * day_))
check(ag.ai_want(row(w2))['toeic']['open_from'] == iso(now_), '英文開課日已過才簽：簽完當天開通')
import accounts as ac_  # noqa: E402
old_ = dict(on=True, features=['learn'], levels=[], open_from='2026-01-01', course_start='2026-01-01', course_end=iso(now_ - day_))
new_ = dict(old_, open_from=iso(far), course_start=iso(far), course_end=end15)
check(ac_.merge_access(dict(toeic=old_), dict(toeic=new_))[0]['toeic']['open_from'] == iso(far), '英文續約、之前的課程已結束：也等約定開課日')
check(ac_.merge_access(dict(toeic=dict(old_, course_end=iso(now_ + day_))), dict(toeic=new_))[0]['toeic']['open_from'] == '2026-01-01', '之前的課程還沒結束：不中斷')

print('紙本已簽（2026-12-31 使用者：「有些專員會列印下來給家長簽名」）')
from io import BytesIO as _BytesIO  # noqa: E402
JPG = b'\xff\xd8\xff\xe0' + b'signed-paper-1'
def paper(c, i, day=None, files=((JPG, '第1頁.jpg'), (b'%PDF-1.4 x', '第2頁.pdf')), a='paper'):
    return c.post(f'{P}/{i}', data=dict(csrf='tok', action=a, day=day or iso(now_), file=[(_BytesIO(x), n) for x, n in files]), content_type='multipart/form-data')
pf = lambda i: classes.q('SELECT * FROM agr_files WHERE agr_id=? ORDER BY id', (i,))
cards_n = lambda l: classes.q1('SELECT COUNT(*) n FROM cards WHERE learner_id=? AND active=1', (l,))['n']
k1 = make('紙本甲', '0922000201', 'paper1@example.com')
act(k1, action='plan', plan_id=P2['id'], **{'start_英文': iso(now_), 'end_英文': end15, 'start_韓文': iso(now_), 'end_韓文': end15})
act(k1, action='early')
lk, n0 = row(k1)['learner_id'], cards_n(row(k1)['learner_id'])
left0 = [(x['id'], str(x['groups'])) for x in classes.cards_of(lk)]
h = amy.get(P).get_data(as_text=True)
check(f'data-paper data-url="{P}/{k1}"' in h and 'data-paper data-url' not in ro.get(P).get_data(as_text=True) and 'data-paper aria' in page(k1) and 'data-paper aria' not in hsin.get(f'{P}/{k1}').get_data(as_text=True),
      '「紙本已簽」在清單「⋯」與協議書頁，唯讀與別校區沒有')
nf = len(os.listdir(tmp))
for why, kw in (('沒有檔案', dict(files=())), ('種類不對', dict(files=((JPG, 'a.jpg'), (b'x', 'b.docx')))), ('空檔', dict(files=((b'', 'a.jpg'),))), ('未來日期', dict(day=iso(now_ + day_))), ('日期格式', dict(day='abc'))):
    paper(amy, k1, **kw)
    check(row(k1)['status'] == 'open' and not pf(k1) and len(os.listdir(tmp)) == nf, f'{why}：不登記、不留檔案')
check([paper(c_, k1).status_code for c_ in (ro, hsin, tea)] == [403, 404, 403] and paper(anon, k1).status_code == 302 and row(k1)['status'] == 'open', '唯讀、別校區、教師、沒登入都不能登記')
yest, ag_who = iso(now_ - day_), 'amy（amy）'
paper(amy, k1, day=yest)
z = row(k1)
check([z['status'], z['signed_at'], z['paper_by'], bool(z['paper_at'])] == ['signed', yest, ag_who, True] and ag.status_of(z) == '已簽署（紙本）', '狀態、簽名日期、登記人')
check(cards_n(lk) == n0 and [(x['id'], str(x['groups'])) for x in classes.cards_of(lk)] == left0, '已先錄入的不重複加方案與堂數')
check(classes.q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%登記紙本已簽%'", (lk,)) is not None, '學員異動紀錄有登記')
fs_ = pf(k1)
check(len(fs_) == 2 and all(JPG not in open(os.path.join(tmp, x['file']), 'rb').read() for x in fs_) and amy.get(f"/admin/classes/agreement-file/{fs_[0]['id']}").data == JPG, '檔案加密保存，後台看得到')
FU = f"/admin/classes/agreement-file/{fs_[0]['id']}"
check(anon.get(FU).status_code == 302 and tea.get(FU).status_code in (302, 403) and ro.get(FU).status_code == 200, '沒登入、教師打不開簽好的檔案')
h = page(k1)
check('已簽署（紙本）' in h and '第1頁.jpg' in h and '見紙本' in h and 'data-auto' not in h and 'value="reopen"' not in h and '已簽署（紙本）' in amy.get(P).get_data(as_text=True), '協議書頁列出檔案、只能查看，工作人員沒有改回按鈕')
lh = f"/agreement/{z['token']}"
h = anon.get(lh).get_data(as_text=True)
check('已完成簽署' in h and '0922000201' not in h and anon.post(lh, json=dict(rev=z['rev'], email='x@example.com', agree=True, signs={}, values={})).status_code == 409, '線上連結不能再簽，也不顯示內容')
paper(amy, k1); check(len(pf(k1)) == 2, '重複登記不會再加')
paper(amy, k1, a='paper_add', files=((JPG, '第3頁.jpg'),)); check(len(pf(k1)) == 3, '可以補上漏掉的檔案')
amy.post(f'/admin/classes/learner/{lk}/agreement-file', data=dict(csrf='tok', delete=fs_[0]['id'])); check(len(pf(k1)) == 3, '不能從學員頁刪掉')
check('已簽署（紙本）' in boss.get(f'/admin/classes/learner/{lk}').get_data(as_text=True), '學員頁顯示紙本')
check(json.dumps('紙本簽名日期')[1:-1] in amy.get(f'{P}/{k1}/print').get_data(as_text=True), '列印頁註明紙本簽名')
st_ = site.Student
with app.app_context():
    s1 = st_.query.filter_by(email='paper1@example.com').first()
    check(s1 is not None and s1.status == 'active' and s1.check_state == 'todo', 'AI學習系統和線上簽署一樣自動開通、列入待檢查')
    sid1 = s1.id
sc_ = app.test_client()
with app.app_context():
    s1 = site.db.session.get(st_, sid1); s1.password_hash = generate_password_hash('secret1'); site.db.session.commit(); tag_ = ac_.pw_tag(s1)
with sc_.session_transaction() as ss:
    ss['student_id'], ss['student_pw'] = sid1, tag_
h = sc_.get(f'/classes/{sid1}/profile/agreements').get_data(as_text=True)
SF = f"/classes/{sid1}/agreement-file/{fs_[0]['id']}"
check(SF in h and sc_.get(SF).data == JPG and sc_.get(f'/classes/{sid1}/agreement/{k1}').status_code == 302 and c.get(SF).status_code != 200 and c.get(f"/classes/{sid_}/agreement-file/{fs_[0]['id']}").status_code == 404, '學生看得到自己簽的檔案，別的學生看不到')
check(amy.post(f'{P}/{k1}', data=dict(csrf='tok', action='reopen')).status_code == 403 and row(k1)['status'] == 'signed', '工作人員不能改回待簽署')
boss.post(f'{P}/{k1}', data=dict(csrf='tok', action='reopen'))
z = row(k1)
old_1 = classes.q1('SELECT * FROM agreements WHERE copy_of=? ORDER BY id DESC', (k1,))
check([z['status'], z['paper_at'], z['signed_at'], len(pf(k1)), len(pf(old_1['id']))] == ['open', '', '', 0, 3] and old_1['status'] == 'void' and 'paper' not in ag.data_of(z), '管理者改回待簽署：原登記與檔案留底')
check('第1頁.jpg' in page(old_1['id']) and sc_.get(SF).status_code == 404, '留底的版本後台看得到檔案，學生端看不到')
check('請在此簽名' in anon.get(lh).get_data(as_text=True), '改回後線上連結恢復可簽')
paper(amy, k1); check(row(k1)['status'] == 'signed' and cards_n(lk) == n0, '再登記一次也不重複加堂數')
k2 = make('紙本乙', '0922000202', 'paper2@example.com')
act(k2, action='plan', plan_id=P3['id'], start=iso(now_))
paper(amy, k2)
check(row(k2)['learner_id'] and cards_n(row(k2)['learner_id']) >= 1, '沒有先錄入的：登記後建立學員並錄入方案')
k3 = make('紙本丙', '0922000203', '')
r_ = paper(amy, k3)
check(row(k3)['status'] == 'signed' and '方案尚未錄入' in amy.get(r_.location).get_data(as_text=True), '沒選班別也能登記，並提醒方案尚未錄入')
k4 = make('紙本妹妹', '', 'paper2@example.com')      # 沒有電話、和姊姊（紙本乙）共用信箱
act(k4, action='plan', plan_id=P2['id'], **{'start_英文': iso(now_), 'end_英文': end15, 'start_韓文': iso(now_), 'end_韓文': end15})
paper(amy, k4)
check(row(k4)['status'] == 'signed' and row(k4)['learner_id'] != row(k2)['learner_id'] and not ag._load(row(k4)['ai_rec']).get('ok') and '協議書沒有電話' in ag._load(row(k4)['ai_rec']).get('why', ''),
      '沒有電話、同信箱但姓名不同：不當成同一人、不自動開通到另一位的帳號')

print('簽到一半，櫃台修改內容')
m1 = make('更新甲', '0922000301', 'live1@example.com')
act(m1, action='plan', plan_id=P1['id'], start='2027-01-01')
z = row(m1)
su, lu = f"/agreement/{z['token']}", lambda c, rev, have=None, now=1: c.get(f"/agreement/{z['token']}/live?rev={rev}" + (f'&have={have}' if have else '') + ('&now=1' if now else '')).json
s1 = app.test_client()
s1.get(su)
r0 = row(m1)['rev']
check(lu(s1, r0, r0) == {'same': 1}, '沒有修改時不動')
fz = ag.fields_of(z['body'])
fid = lambda l: next(f['id'] for f in ag.fields_of(row(m1)['body']) if f['label'] == l)
put(m1, **{'完成註冊金額': '36000', '日文N4 共幾堂': '50'})
check(lu(s1, r0, r0, 0) == {'same': 1}, '櫃台還在打字時先不換')
d_ = lu(s1, r0, r0)
got = {x['label']: (x['was'], x['now']) for x in d_['changes']}
check(d_['rev'] == row(m1)['rev'] and got.get('完成註冊金額') == ('（空白）', '36000') and got.get('日文N4 共幾堂') == ('60', '50') and '36000' in d_['doc'] and 'class="chg"' in d_['doc'], f'換成最新內容，列出改了哪裡 {got}')
vals_ = {f['id']: {'name': '更新甲', 'phone': '0922000301', 'id_no': 'A123456789'}.get(f['key'], {'date': '2000-01-01', 'check': '1'}.get(f['t'], 'x')) for f in fz if f['who'] == 's' and f['req'] == '1'}
go = lambda c, rev: c.post(su, json=dict(rev=rev, values=vals_, email='live1@example.com', minor=False, agree=True, signs={f['id']: PNG for f in fz if f['t'] == 'sign' and f['req'] == '1'}))
r_ = [go(s1, r0), go(s1, row(m1)['rev'])]
check([x.status_code for x in r_] == [409, 409] and all(x.json['stale'] for x in r_) and row(m1)['status'] == 'open', '舊版內容、還沒確認更新的都不能送出')
check(s1.post(su + '/seen', json={'from': r0, 'rev': r0}).status_code == 409, '確認的不是最新版：請再看一次')
h = s1.get(su).get_data(as_text=True)
check(f'data-base="{r0}"' in h and f'data-rev="{row(m1)["rev"]}"' in h, '重新整理後仍會請學生確認更新')
check(s1.post(su + '/seen', json={'from': r0, 'rev': row(m1)['rev']}).json['ok'], '學生按「我已看過更新內容」')
k_ = ag.acks_of(row(m1))
check(len(k_) == 1 and 'amy' in k_[0]['by'] and k_[0]['at'] and k_[0]['edited_at'] and {x['label'] for x in k_[0]['changes']} == set(got) and '36000' not in classes.q1('SELECT changes FROM agr_acks')['changes'], '留下改前、改後、修改人、確認時間，內容加密')
b_ = row(m1)
r1 = b_['rev']
save(amy, m1, rev=r1, body=b_['body'].replace('一般注意事項', '一般注意事項（更正）', 1))
d_ = lu(s1, r1, r1)
check([x['label'] for x in d_['changes']] == ['內文'] and '（更正）' in d_['changes'][0]['now'], f"改內文也列出改了哪一段 {d_['changes']}")
save(amy, m1, rev=row(m1)['rev'], body=b_['body'])
check(lu(s1, r1, r1)['changes'] == [] and s1.post(su + '/seen', json={'from': r1, 'rev': row(m1)['rev']}).json['ok'] and len(ag.acks_of(row(m1))) == 1, '改了又改回來：不用再確認')
check('簽署過程中的內容更新' in amy.get(f'{P}/{m1}').get_data(as_text=True), '後台看得到更新與確認紀錄')
check(go(s1, row(m1)['rev']).json['ok'] and not classes.q1('SELECT 1 FROM agr_snaps WHERE agr_id=?', (m1,)) and len(ag.acks_of(row(m1))) == 1, '確認後可以送出，比對用的舊版本清掉、紀錄保留')
o_ = tuple(row(m1))
check(lu(s1, 1) == {'state': 'closed'} and s1.post(su + '/seen', json={'from': 1, 'rev': 1}).status_code == 404 and save(amy, m1, rev=row(m1)['rev'], values={fid('完成註冊金額'): '1'}).status_code == 409 and tuple(row(m1)) == o_, '已完成簽署的不受影響、不重開')
act(m1, action='reopen')
check(not ag.acks_of(row(m1)) and f'data-base="{row(m1)["rev"]}"' in s1.get(su).get_data(as_text=True), '退回重簽：從頭看新的一份，舊紀錄跟著留底')

print()
print('課本單字的冊數（2027-01-02）')
BK = lambda x: [x.get(f'AI學習系統 韓檢｜課本第{i}冊') for i in range(1, 5)]
no_books = lambda b: re.sub(r'<br>課本單字：.*?(?=</td>)', '', b, flags=re.S)
with app.app_context():
    tpl = [r['body'] for r in ag.q('SELECT body FROM agr_templates') if 'AI學習系統 韓檢｜1級' in r['body']]
check(tpl and all(b.count('課本單字：') == 2 and '韓檢｜課本第4冊' in b and '日檢｜課本初階I' in b and '日檢｜課本進階II' in b for b in tpl), '範本的韓檢那一列有第 1～4 冊，日檢那一列有初階I～進階II')
b1 = make('課本甲', '0933000091', 'bk1@example.com')
act(b1, action='plan', plan_id=P2['id'], start='2027-02-01')
check(BK(labels(b1)) == ['1', '1', '1', ''], f'選班別：課本冊數依級數勾好 {BK(labels(b1))}')
fb = ids(row(b1)['body'])
save(amy, b1, rev=row(b1)['rev'], changed=1, values={fb['AI學習系統 韓檢｜課本第1冊']: '', fb['AI學習系統 韓檢｜課本第4冊']: '1'})
check(json.loads(row(b1)['ai_opt'])['topik']['books'] == ['Y2', 'Y3', 'Y4'] and labels(b1)['AI學習系統 韓檢｜1級'] == '1', '在協議書上改勾冊數：開通內容跟著改，級數不變')
h = amy.get(f'{P}/{b1}').get_data(as_text=True)
check('課本單字 第2冊、第3冊、第4冊' in h and 'name="topik__book__Y4" value="1" checked' in h and 'name="topik__book__Y1" value="1" checked' not in h, '協議書頁的細項列出冊數')
T_ = {'topik__on': '1', 'topik__opt__learn': '1', 'topik__lv__1': '1', 'topik__lv__2': '1', 'topik__books': '1', 'topik__book__Y2': '1'}
act(b1, action='ai', **T_)
check(BK(labels(b1)) == ['', '1', '', ''], '在細項調整冊數：協議書上的勾選跟著改')
check(sign(b1, '課本甲', '0933000091', 'bk1@example.com'), '課本甲簽署')
with app.app_context():
    acc = json.loads(Student.query.filter_by(email='bk1@example.com').first().access)
check(acc['topik']['books'] == ['Y2'] and acc['topik']['levels'] == [1, 2], f'簽署後依勾選的冊數開通 {acc}')
# 加上冊數以前的協議書：已簽署的一個字都不動、也不重新開通；待簽署的補上格子、依級數勾好
b2, b3 = make('課本乙', '0933000092', 'bk2@example.com'), make('課本丙', '0933000093', 'bk3@example.com')
for b in (b2, b3):
    act(b, action='plan', plan_id=P2['id'], start='2027-02-01')
    with ag.Tx() as c_:
        c_.execute("UPDATE agreements SET body=?, ai_opt='' WHERE id=?", (no_books(row(b)['body']), b))
was3 = {l: x for l, x in labels(b3).items()}
check('課本單字' not in row(b2)['body'] and sign(b2, '課本乙', '0933000092', 'bk2@example.com'), '舊版協議書簽署')
with app.app_context():
    acc = json.loads(Student.query.filter_by(email='bk2@example.com').first().access)
check('books' not in acc['topik'] and acc['topik']['levels'] == [1, 2, 3], '舊版協議書沒有冊數：照舊跟著級數')
old2, rec2 = dict(row(b2)), json.loads(row(b2)['ai_rec'])
with ag.Tx() as c_:
    c_.execute("DELETE FROM settings WHERE key='agr_ai_books'")
ag.init_db()
check(dict(row(b2)) == old2, '啟動時補格子：已簽署的完全不動')
x = labels(b3)
check(BK(x) == ['1', '1', '1', ''] and {l: y for l, y in x.items() if '｜課本' not in l} == was3, '待簽署的補上冊數並依級數勾好，其他內容不變')
rev3 = row(b3)['rev']
ag.init_db()
check(row(b3)['rev'] == rev3 and row(b3)['body'].count('課本單字：') == 2, '重新啟動不會重複加')
act(b2, action='reopen')
check(BK(labels(b2)) == ['1', '1', '1', ''], '退回重簽：重簽的那一份補上冊數')
check([r['body'] for r in ag.q('SELECT body FROM agreements WHERE copy_of=?', (b2,))] == [old2['body']], '留底的那一份照原樣')
# 之後公開日文：同一套自動補上，不影響韓語已勾的
import textbook_books as tb_
real = tb_.published
tb_.published = lambda k: ['J1', 'J2'] if k == 'jlpt' else real(k)
try:
    nb, _v = ag.with_ai_books(row(b3)['body'], {})
    tb_.published = lambda k: ['J1', 'J2', 'J3'] if k == 'jlpt' else real(k)
    nb2, _v = ag.with_ai_books(nb, {})
    one = re.sub(r'<[^>]+>', '□', nb2)
    check('課本單字：□□初階I　□□初階II　□□進階I' in one and nb2.count('課本單字：') == 2, '日文公開後自動多出那幾冊，再公開的接在後面')
finally:
    tb_.published = real

shutil.rmtree(tmp, ignore_errors=True)
print('全部通過' if not fails else f'{len(fails)} 項失敗：' + '；'.join(fails))
sys.exit(1 if fails else 0)
