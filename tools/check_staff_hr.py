"""檢查打卡區（staff_hr.py，2026-12 使用者要求）。

用法：python tools/check_staff_hr.py

- 資料庫、工作人員帳號檔、打卡區資料（hr.db、加密照片、金鑰）全部用暫存資料夾，不會動到真的資料
- 檢查：登入後首頁是今日總覽（我的今日、待辦事項）；第一次進打卡區要先建檔（正職要學歷與畢業證書、兼職不用；
  身分證字號檢查碼）；身分證字號與證件照片加密存檔，只有打卡區管理者看得到；GPS 不在校區範圍內打卡失敗、在範圍內成功；
  休息計時扣掉；公告簽名；排班第一次填寫→審核→之後要申請更改；只有擁有者能指定打卡區管理者；唯讀人員也能打卡；
  管理者修正打卡；沒有 csrf 的送出被擋；給主管的分享連結 /dashboard/1 照常
全部通過會印出「全部通過」。
"""
import base64
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='hr_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import admin  # noqa: E402
import staff_hr  # noqa: E402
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
admin.log_action = lambda action, target='': None
hr_dir = os.path.join(tmp, 'inst')
os.makedirs(hr_dir)
staff_hr.db_path = lambda: os.path.join(hr_dir, 'hr.db')
staff_hr.files_dir = lambda: os.path.join(hr_dir, 'hr_files')
staff_hr._fernet = None
_orig_instance = app.instance_path


def _fernet():
    from cryptography.fernet import Fernet
    if staff_hr._fernet is None:
        staff_hr._fernet = Fernet(Fernet.generate_key())
    return staff_hr._fernet


staff_hr.fernet = _fernet


def user(role, **kw):
    return dict(name=kw.pop('name', role), role=role, password_hash=generate_password_hash('x' * 10), active=True,
                version='v-' + role + kw.get('tag', ''), must_change=False, created_at=kw.pop('created_at', '2026-12-02'),
                last_login='', **{k: v for k, v in kw.items() if k != 'tag'})


users = {'boss': user('admin', name='老闆', owner=True, created_at='2026-12-01'),
         'felicity.e': user('admin', name='Felicity', tag='f'),
         'amy': user('staff', name='Amy'), 'ro': user('viewer', name='唯讀'),
         'other': user('admin', name='另一位', tag='o'), 'kate': user('teacher', name='Kate老師')}
for k, u in users.items():
    u['version'] = 'v-' + k
with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': users}, f)


def client_as(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'] = name
        s['admin'] = 'v-' + name
        s['admin_at'] = time.time()
        s['admin_csrf'] = 'tok-' + name
    return c


def png(w=40, h=30):
    import struct
    import zlib
    raw = b''.join(b'\x00' + bytes([(x * 7 + y * 3) % 256 for x in range(w * 3)]) for y in range(h))

    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


TP = staff_hr.CAMPUS_COORDS['taipei']
FORM = dict(name='王小美', gender='女', birthday='1995-05-05', phone='0912345678', national_id='A123456789',
            address='台北市中正區館前路 1 號', emergency_name='王大明（父）', emergency_phone='0922333444',
            start_date='2026-12-01', campus='taipei', education='大學', school='師大 英語系', consent='1')

print('首頁今日總覽')
amy = client_as('amy')
r = amy.get('/admin/')
html = r.get_data(as_text=True)
check(r.status_code == 200 and '打卡區' in html and '我的今日' in html and '待辦事項' in html, '登入後首頁是今日總覽（我的今日、待辦事項）')
check('尚未建立員工資料' in html, '還沒建檔時首頁提醒要先建檔')

print('教師不用打卡')
kate = client_as('kate')
h = kate.get('/admin/').get_data(as_text=True)
check('我的今日' not in h and '前往打卡' not in h and 'href="/admin/hr/' not in h, '教師首頁與側邊選單沒有打卡區')
r = kate.get('/admin/hr/')
check(r.status_code == 302 and '/admin/hr' not in r.headers['Location'], '教師開打卡區網址被導回首頁')
check(kate.post('/admin/hr/clock', json={}, headers={'X-CSRF': 'tok-kate'}).status_code == 403, '教師不能打卡')
check('kate' not in staff_hr.staff_accounts(), '教師不列入員工打卡名單')

print('建檔')
r = amy.get('/admin/hr/')
check(r.status_code == 302 and '/onboarding' in r.headers['Location'], '還沒建檔進打卡區會被導去建檔')
r = amy.get('/admin/hr/calendar')
check(r.status_code == 302 and '/onboarding' in r.headers['Location'], '還沒建檔不能看日曆')


staff_hr.SELF_SCHEDULE = False    # 先檢查「全部要管理者審核」的流程；最後再檢查員工自己改直接生效
staff_hr.PHOTO_UPLOAD = True      # 先把大家都當新進員工檢查照片上傳（加密、權限）；後面再檢查現職員工免上傳
staff_hr.NEW_HIRE_FROM = '2000-01-01'; staff_hr.PHOTO_REQUIRED = True   # 這一段檢查「必傳」的舊行為


def post_profile(c, extra=None, files=None, csrf=None):
    data = dict(FORM, csrf=csrf or 'tok-amy', emp_type='full')
    data.update(extra or {})
    for k, v in (files or {}).items():
        data[k] = (io.BytesIO(v), k + '.png')
    return c.post('/admin/hr/onboarding', data=data, content_type='multipart/form-data')


r = post_profile(amy, {'national_id': 'A123456788'}, {'id_front': png(), 'id_back': png(), 'diploma': png()})
check('身分證字號格式不正確' in r.get_data(as_text=True), '身分證字號檢查碼錯誤會擋下')
r = post_profile(amy, files={'id_front': png(), 'id_back': png()})
check('畢業證書' in r.get_data(as_text=True), '正職沒上傳畢業證書會擋下')
r = post_profile(amy, {'education': ''}, {'id_front': png(), 'id_back': png(), 'diploma': png()})
check('最高學歷' in r.get_data(as_text=True), '正職沒填學歷會擋下')
r = post_profile(amy, {'emp_type': 'part'}, {'id_front': b'not an image', 'id_back': png()})
check('JPG、PNG' in r.get_data(as_text=True), '不是圖片的檔案擋下')
r = post_profile(amy, files={'id_front': png(), 'id_back': png(), 'diploma': png()}, csrf='wrong')
check(r.status_code == 400, '沒有正確 csrf 的建檔表單被擋')
r = post_profile(amy, files={'id_front': png(), 'id_back': png(), 'diploma': png()})
check(r.status_code == 302, '正職資料齊全建檔成功')
db = sqlite3.connect(staff_hr.db_path())
db.row_factory = sqlite3.Row
row = db.execute("SELECT * FROM profiles WHERE username = 'amy'").fetchone()
check(row and 'A123456789' not in row['national_id'] and staff_hr.dec(row['national_id']) == 'A123456789', '身分證字號加密存檔')
files = db.execute("SELECT * FROM files WHERE username = 'amy'").fetchall()
check(len(files) == 3, '三張證件照片都存了')
blob = open(os.path.join(staff_hr.files_dir(), files[0]['path']), 'rb').read()
check(not blob.startswith(b'\x89PNG') and b'IHDR' not in blob, '照片在硬碟上是加密的')
check(os.path.dirname(staff_hr.files_dir()) != os.path.join(ROOT, 'static'), '照片不在 static 公開資料夾')

ro = client_as('ro')
r = ro.post('/admin/hr/onboarding', data=dict(FORM, csrf='tok-ro', emp_type='part', national_id='B223456782',
                                               id_front=(io.BytesIO(png()), 'a.png'), id_back=(io.BytesIO(png()), 'b.png')),
            content_type='multipart/form-data')
check(r.status_code == 302, '兼職不用畢業證書就能建檔（唯讀人員也能用打卡區）')
_r = client_as('ro').post('/admin/hr/onboarding', data=dict(FORM, csrf='tok-ro', emp_type='part', national_id='B223456782', education='', school=''), content_type='multipart/form-data')
check('最高學歷' in _r.get_data(as_text=True), '兼職沒填學歷也會擋下（2026-12-09 都要填學歷）')

print('證件照片只有打卡區管理者能看')
fid = files[0]['id']
check(amy.get(f'/admin/hr/manage/file/{fid}').status_code == 403, '一般員工看不到證件照片')
check(ro.get(f'/admin/hr/manage/file/{fid}').status_code == 403, '唯讀人員看不到證件照片')
fel = client_as('felicity.e')
r = fel.get(f'/admin/hr/manage/file/{fid}')
check(r.status_code == 200 and r.data.startswith(b'\x89PNG') and 'no-store' in r.headers.get('Cache-Control', ''),
      'felicity.e（預設打卡區管理者）看得到照片、不讓瀏覽器快取')
boss = client_as('boss')
check(boss.get(f'/admin/hr/manage/file/{fid}').status_code == 200, '擁有者看得到照片')
# 2026-12-15 起選單改成側邊選單：員工打卡、打卡管理兩組都在左側，目前那組展開（取代原本擁有者的畫面切換）
h = boss.get('/admin/hr/manage/people').get_data(as_text=True)
check('class="side"' in h and '員工與工時' in h and '我的排班' in h and '切換畫面' not in h and 'sd-grp cur' in h, '打卡區選單在側邊、管理頁展開打卡管理')
h = boss.get('/admin/hr/manage/settings').get_data(as_text=True)
check('class="sd-link on" href="/admin/hr/manage/settings"' in h, '側邊選單標出目前所在的校區與設定')
h = fel.get('/admin/hr/manage/people').get_data(as_text=True)
check('切換畫面' not in h and '我的排班' in h and '員工與工時' in h, '其他管理者沒有切換按鈕、兩排選單照舊')

other = client_as('other')
check(other.get(f'/admin/hr/manage/file/{fid}').status_code == 403, '沒被指定的其他後台管理者看不到')
check(staff_hr.is_hr_admin(dict(user('staff'), username='admin', hr_admin=False)), '帳號 admin 一定是打卡區管理者（關不掉）')
check(staff_hr.is_hr_full(dict(user('admin'), username='admin')) and not staff_hr.is_hr_full(dict(user('admin'), username='felicity.e')),
      '帳號 admin 有全部權限、felicity.e 沒有')
r = fel.get('/admin/hr/manage/people/amy')
check(r.status_code == 200 and 'A123456789' in r.get_data(as_text=True), '打卡區管理者看得到員工資料')
check(amy.get('/admin/hr/manage/people/amy').status_code == 403, '一般員工不能進員工資料管理頁')

print('GPS 打卡與計時')


PHONE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'


def clock(c, action, lat=None, lng=None, acc=20, csrf=None, name='amy', ip=None, ua=PHONE_UA):
    body = {'action': action}
    if lat is not None:
        body.update(lat=lat, lng=lng, acc=acc)
    h = {'X-CSRF': csrf or 'tok-' + name}
    if ua:
        h['User-Agent'] = ua
    if ip:
        h['Cf-Connecting-Ip'] = ip
    return c.post('/admin/hr/clock', json=body, headers=h).get_json()


j = clock(amy, 'in', TP[0] + 0.01, TP[1])   # 約 1.1 公里外
check(j and not j['ok'] and '公尺' in j['msg'], '離校區 1 公里打卡失敗並說距離')
j = clock(amy, 'in', TP[0], TP[1], acc=2000)
check(not j['ok'] and '誤差' in j['msg'], '定位誤差太大不收')
j = clock(amy, 'in')
check(not j['ok'], '沒有定位不能打卡')
r = amy.post('/admin/hr/clock', json={'action': 'in', 'lat': TP[0], 'lng': TP[1], 'acc': 10})
check(r.status_code == 400, '沒有 csrf 的打卡被擋')
j = clock(amy, 'in', TP[0] + 0.0005, TP[1])   # 約 55 公尺
check(j['ok'] and j['state']['on'], '在校區範圍內上班打卡成功')
j = clock(amy, 'in', TP[0], TP[1])
check(not j['ok'], '重複上班打卡被擋')
check(clock(amy, 'break_start')['ok'], '開始休息')
check(not clock(amy, 'break_start')['ok'], '休息中不能再開始休息')
check(clock(amy, 'break_end')['ok'], '休息結束')
check(not clock(amy, 'out', TP[0] + 0.02, TP[1])['ok'], '不在校區不能下班打卡')
j = clock(amy, 'out', TP[0], TP[1])
check(j['ok'] and not j['state']['on'], '在校區下班打卡成功')
j = clock(ro, 'in', TP[0], TP[1], name='ro')
check(j['ok'], '唯讀人員也能打卡')

# 用假時間做一段：上班 09:00–18:00、休息 12:00–13:00 → 工作 8 小時
day = staff_hr.today_tw() - staff_hr.timedelta(days=1)
a, _b = staff_hr.day_bounds(day)
cur = db.execute("INSERT INTO shifts (username, campus, start_at, end_at, start_dist) VALUES ('amy', 'taipei', ?, ?, 10)",
                 (a + 9 * 3600, a + 18 * 3600))
db.execute('INSERT INTO breaks (shift_id, start_at, end_at) VALUES (?, ?, ?)', (cur.lastrowid, a + 12 * 3600, a + 13 * 3600))
db.commit()
c2 = staff_hr.conn()
data = staff_hr.month_data(c2, 'amy', day.year, day.month)
c2.close()
check(data[day]['work'] == 8 * 3600 and data[day]['rest'] == 3600, '09:00–18:00 扣掉休息 1 小時＝工作 8 小時')
r = amy.get(f'/admin/hr/calendar?month={day:%Y-%m}')
check(r.status_code == 200 and '8.0h' in r.get_data(as_text=True), '工時日曆顯示 8.0 小時')
check(amy.get('/admin/hr/calendar?user=ro').status_code == 403, '員工不能看別人的日曆')
check(fel.get('/admin/hr/calendar?user=amy').status_code == 200, '打卡區管理者看得到員工日曆')
sid = cur.lastrowid
r = amy.post(f'/admin/hr/shift/{sid}', data={'csrf': 'tok-amy', 'start': f'{day}T09:00', 'end': f'{day}T19:00'})
check(r.status_code == 403, '員工不能改打卡紀錄')
fel.post(f'/admin/hr/shift/{sid}', data={'csrf': 'tok-felicity.e', 'start': f'{day}T09:00', 'end': f'{day}T19:00', 'note': '忘記打卡'})
end = db.execute('SELECT end_at, note FROM shifts WHERE id = ?', (sid,)).fetchone()
check(end['end_at'] == a + 19 * 3600 and end['note'] == '忘記打卡', '管理者可以修正打卡並留原因')

# 管理者手動調整上班時間（2026-12 使用者要求）：改休息、補登、直接改班表
fel.post(f'/admin/hr/shift/{sid}', data={'csrf': 'tok-felicity.e', 'start': f'{day}T09:00', 'end': f'{day}T19:00', 'note': '', 'rest': '30'})
check(db.execute('SELECT SUM(end_at - start_at) FROM breaks WHERE shift_id = ?', (sid,)).fetchone()[0] == 3600, '修正打卡沒寫原因擋下')
fel.post(f'/admin/hr/shift/{sid}', data={'csrf': 'tok-felicity.e', 'start': f'{day}T09:00', 'end': f'{day}T19:00', 'note': '午休只有半小時', 'rest': '30'})
c2 = staff_hr.conn(); data = staff_hr.month_data(c2, 'amy', day.year, day.month); c2.close()
check(data[day]['rest'] == 1800 and data[day]['work'] == 9.5 * 3600, '管理者可以直接改休息時間（工時跟著變）')
day2 = staff_hr.today_tw() - staff_hr.timedelta(days=2)
r = amy.post('/admin/hr/shift/new', data={'csrf': 'tok-amy', 'user': 'amy', 'start': f'{day2}T10:00', 'end': f'{day2}T15:00', 'note': 'x'})
check(r.status_code == 403, '員工不能自己補登打卡')
fel.post('/admin/hr/shift/new', data={'csrf': 'tok-felicity.e', 'user': 'amy', 'start': f'{day2}T10:00', 'end': f'{day2}T15:00', 'rest': '60'})
check(not db.execute("SELECT 1 FROM shifts WHERE username = 'amy' AND note = '外出上課'").fetchone(), '補登沒寫原因擋下')
fel.post('/admin/hr/shift/new', data={'csrf': 'tok-felicity.e', 'user': 'amy', 'start': f'{day2}T10:00', 'end': f'{day2}T15:00', 'rest': '60', 'note': '外出上課'})
c2 = staff_hr.conn(); data = staff_hr.month_data(c2, 'amy', day2.year, day2.month); c2.close()
check(day2 in data and data[day2]['work'] == 4 * 3600, '管理者可以補登一整段上班（扣休息）')
fel.post('/admin/hr/shift/new', data={'csrf': 'tok-felicity.e', 'user': 'amy', 'start': f'{day2}T14:00', 'end': f'{day2}T16:00', 'note': '重疊'})
check(not db.execute("SELECT 1 FROM shifts WHERE note = '重疊'").fetchone(), '補登和已有紀錄重疊擋下')
fut = staff_hr.today_tw() + staff_hr.timedelta(days=3)
fel.post('/admin/hr/shift/new', data={'csrf': 'tok-felicity.e', 'user': 'amy', 'start': f'{fut}T10:00', 'end': f'{fut}T12:00', 'note': '未來'})
check(not db.execute("SELECT 1 FROM shifts WHERE note = '未來'").fetchone(), '不能補登還沒到的時間')
h = fel.get(f'/admin/hr/calendar?user=amy&month={day2:%Y-%m}').get_data(as_text=True)
check('補登上班紀錄' in h and '管理者補登' in h, '管理者在工時日曆每一天都能補登、補登的紀錄有標示')
check('管理者修正</span>' in h and '（Felicity（felicity.e））' in h, '一般員工的打卡改過會標「管理者修正」與修改人')

# 工時日曆：已下班打卡的日期同時顯示原排班與實際打卡時間（2027-01-02 使用者要求）
import re as _re0
def _cell(cl, who, d):
    h = cl.get(f'/admin/hr/calendar?user={who}&month={d:%Y-%m}').get_data(as_text=True)
    m = _re0.search(rf'<div class="day [^>]*data-day="{d}">(.*?)\n      </div>\n', h, _re0.S)
    return _re0.sub(r'\s+', ' ', _re0.sub(r'<[^>]+>', '', _re0.sub(r'<(span class="dash"|/?u|/span></u)>', '', m.group(1)).replace('</i>', ' '))) if m else ''
_old_plan = staff_hr.schedule_for_day
staff_hr.schedule_for_day = lambda c, u, d: {'items': [{'start': '14:40', 'end': '22:10'}], 'temp': False}
_t = _cell(fel, 'amy', day)
check('排班 14:40–22:10' in _t and '打卡 09:00–19:00' in _t, f'已下班打卡的日期同時顯示原排班與實際打卡時間（{_t}）')
staff_hr.schedule_for_day = lambda c, u, d: {'items': [], 'temp': True}
check('排班 排休' in _cell(fel, 'amy', day), '排休但有打卡的日期寫「排休」')
staff_hr.schedule_for_day = lambda c, u, d: None
check('排班 未排班' in _cell(fel, 'amy', day) and '打卡 09:00–19:00' in _cell(fel, 'amy', day), '沒有排班但有打卡的日期寫「未排班」')
db.execute('UPDATE shifts SET end_at = ? WHERE id = ?', (a + 25 * 3600, sid)); db.commit()
check('次日 01:00' in _cell(fel, 'amy', day), '跨夜下班標「次日」')
db.execute('UPDATE shifts SET end_at = NULL WHERE id = ?', (sid,)); db.commit()
_t = _cell(fel, 'amy', day)
check('上班中' in _t and '打卡' not in _t, '尚未下班打卡的日期照舊只標「上班中」')
db.execute('UPDATE shifts SET end_at = ? WHERE id = ?', (a + 19 * 3600, sid)); db.commit()
staff_hr.schedule_for_day = _old_plan

# 帳號 admin 自己的打卡不顯示更改標示（2027-01-02 使用者要求），資料照樣保留
_users = json.load(open(admin_file, encoding='utf-8'))
_users['users']['admin'] = dict(user('admin', name='管理者'), version='v-admin')
json.dump(_users, open(admin_file, 'w', encoding='utf-8'), ensure_ascii=False)
db.execute("INSERT INTO profiles (username, emp_type, name, campus) VALUES ('admin', 'full', '管理者', 'taipei')")
_s1 = db.execute("INSERT INTO shifts (username, campus, start_at, end_at, start_dist, end_dist) VALUES ('admin', 'taipei', ?, ?, 10, 12)",
                 (a + 9 * 3600, a + 18 * 3600)).lastrowid
db.commit()
fel.post(f'/admin/hr/shift/{_s1}', data={'csrf': 'tok-felicity.e', 'start': f'{day}T08:30', 'end': f'{day}T18:00', 'note': '測試更改原因'})
fel.post('/admin/hr/shift/new', data={'csrf': 'tok-felicity.e', 'user': 'admin', 'start': f'{day2}T10:00', 'end': f'{day2}T15:00', 'note': '測試補登原因'})
for _who, _c in (('打卡區管理者', fel), ('admin 本人', client_as('admin'))):
    for _d in {day.strftime('%Y-%m'), day2.strftime('%Y-%m')}:
        r = _c.get(f'/admin/hr/calendar?user=admin&month={_d}')
        h = r.get_data(as_text=True)
        check(r.status_code == 200 and '管理者修正</span>' not in h and '管理者補登' not in h and '測試更改原因' not in h
              and '測試補登原因' not in h and '（Felicity（felicity.e））' not in h, f'{_who}看 admin 的打卡沒有更改標示（{_d}）')
    h = _c.get(f'/admin/hr/calendar?user=admin&month={day:%Y-%m}').get_data(as_text=True)
    check('08:30 – 18:00' in h, f'{_who}看到的是改過後的時間')
check([tuple(x) for x in db.execute("SELECT note, edited_by FROM shifts WHERE username = 'admin' ORDER BY start_at")]
      == [('測試補登原因', 'Felicity（felicity.e）'), ('測試更改原因', 'Felicity（felicity.e）')], 'admin 的更改原因與修改人仍留在資料庫')
_t0 = staff_hr.day_bounds(staff_hr.today_tw())[0]
for _u in ('admin', 'amy'):
    db.execute("INSERT INTO shifts (username, campus, start_at, end_at, note, edited_by) VALUES (?, 'taipei', ?, ?, '測試', 'Felicity')", (_u, _t0, _t0 + 60))
db.commit()
c2 = staff_hr.conn(); _rows = {x['username']: x for x in staff_hr.live_board(c2)['rows']}; c2.close()
check(not any(x['manual'] for x in _rows['admin']['shifts']) and any(x['manual'] for x in _rows['amy']['shifts']), '即時打卡狀態：admin 不標補登，其他人照標')
db.execute("DELETE FROM shifts WHERE username = 'admin' OR note = '測試'")
db.execute("DELETE FROM profiles WHERE username = 'admin'")
db.commit()
del _users['users']['admin']
json.dump(_users, open(admin_file, 'w', encoding='utf-8'), ensure_ascii=False)
check('補登一段上班' not in amy.get('/admin/hr/calendar').get_data(as_text=True), '員工看不到補登表單')

print('公告與簽名')
r = amy.post('/admin/hr/manage/announcements', data={'csrf': 'tok-amy', 'title': 'x', 'body': 'y'})
check(r.status_code == 403, '一般員工不能發公告')
fel.post('/admin/hr/manage/announcements', data={'csrf': 'tok-felicity.e', 'title': '年終聚餐', 'body': '12/20 晚上七點'})
r = amy.get('/admin/hr/')
check('年終聚餐' in r.get_data(as_text=True) and '待簽名' in r.get_data(as_text=True), '員工打卡區首頁看到待簽名公告')
_h = r.get_data(as_text=True)
check('id="hrmap"' in _h and 'leaflet.js' in _h and '&#34;kind&#34;: &#34;in&#34;' in _h.replace('"kind": "in"', '&#34;kind&#34;: &#34;in&#34;'),
      '打卡頁有地圖，標出今天上班打卡的位置')
_h = amy.get('/admin/hr/calendar').get_data(as_text=True)
check('class="hrmap"' in _h and 'hr_map.js' in _h, '工時日曆的打卡明細有地圖')
aid = db.execute('SELECT id FROM announcements').fetchone()[0]
r = amy.post(f'/admin/hr/announcements/{aid}', data={'csrf': 'tok-amy', 'signature': ''})
check(db.execute('SELECT COUNT(*) FROM ann_signs').fetchone()[0] == 0, '沒簽名送不出去')
sig = 'data:image/png;base64,' + base64.b64encode(png(300, 120)).decode()
amy.post(f'/admin/hr/announcements/{aid}', data={'csrf': 'tok-amy', 'signature': sig})
check(db.execute('SELECT COUNT(*) FROM ann_signs WHERE username = ?', ('amy',)).fetchone()[0] == 1, '簽名後記錄已簽')
r = fel.get(f'/admin/hr/manage/announcements/{aid}')
html = r.get_data(as_text=True)
check('王小美' in html and '尚未簽名（' in html, '管理者看得到誰簽了、誰還沒簽')

print('排班')
week = {'csrf': 'tok-amy', 'kind': 'initial', 's_0_0': '09:00', 'e_0_0': '18:00', 's_2_0': '13:00', 'e_2_0': '21:00'}
amy.post('/admin/hr/schedule', data=dict(week, e_0_0='08:00'))
check(db.execute('SELECT COUNT(*) FROM schedules').fetchone()[0] == 0, '下班早於上班的班表擋下')
amy.post('/admin/hr/schedule', data=week)
check(db.execute("SELECT status FROM schedules WHERE username = 'amy'").fetchone()[0] == 'pending', '第一次固定班表送出等審核')
amy.post('/admin/hr/schedule', data=week)
check(db.execute("SELECT COUNT(*) FROM schedules WHERE username = 'amy'").fetchone()[0] == 1, '已填過不能再送第一次班表')
check(amy.post('/admin/hr/manage/schedules', data={'csrf': 'tok-amy', 'id': 1, 'action': 'approve'}).status_code == 403,
      '員工不能自己核准')
fel.post('/admin/hr/manage/schedules', data={'csrf': 'tok-felicity.e', 'id': 1, 'action': 'approve'})
c2 = staff_hr.conn()
w = staff_hr.current_weekly(c2, 'amy')
c2.close()
check(w and len(w['items']) == 2, '核准後成為固定班表')
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'change', 'effective': str(staff_hr.today_tw()),
                                     's_1_0': '10:00', 'e_1_0': '19:00'})
check(db.execute("SELECT COUNT(*) FROM schedules WHERE kind = 'change'").fetchone()[0] == 0, '長期更改沒寫原因擋下')
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'change', 'effective': str(staff_hr.today_tw()),
                                     'reason': '課表調整', 's_1_0': '10:00', 'e_1_0': '19:00'})
tday = staff_hr.today_tw() + staff_hr.timedelta(days=3)
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(tday), 'reason': '請事假'})
reqs = db.execute("SELECT id, kind FROM schedules WHERE status = 'pending' ORDER BY id").fetchall()
check([r_['kind'] for r_ in reqs] == ['change', 'temp'], '之後要改班要送申請（長期與臨時）')
for r_ in reqs:
    fel.post('/admin/hr/manage/schedules', data={'csrf': 'tok-felicity.e', 'id': r_['id'], 'action': 'approve'})
c2 = staff_hr.conn()
w = staff_hr.current_weekly(c2, 'amy')
tmp_day = staff_hr.schedule_for_day(c2, 'amy', tday)
c2.close()
check(w['items'] == [{'wd': 1, 'start': '10:00', 'end': '19:00'}], '長期更改核准後換成新班表')
check(tmp_day and tmp_day['temp'] and tmp_day['items'] == [], '臨時變動核准後那天排休')
check(fel.get('/admin/hr/manage/schedules').status_code == 200 and amy.get('/admin/hr/schedule').status_code == 200,
      '排班頁與審核頁正常')
_pg = fel.get('/admin/hr/manage/schedules').get_data(as_text=True)
check('尚未建檔' in _pg and '尚無員工建檔' not in _pg, '大家的班表也列出還沒建檔的人（不會整個空白）')

# 管理者直接調整班表（不用員工申請、直接生效）
check(amy.get('/admin/hr/manage/schedule/amy').status_code == 403, '員工不能進調整班表頁')
check(fel.get('/admin/hr/manage/schedule/amy').status_code == 200, '管理者可以開調整班表頁')
check('調整班表' in fel.get('/admin/hr/manage/schedules').get_data(as_text=True), '排班審核頁每個人有「調整班表」')
xday = staff_hr.today_tw() + staff_hr.timedelta(days=9)
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(xday), 'reason': '想換班'})
fel.post('/admin/hr/manage/schedule/amy', data={'csrf': 'tok-felicity.e', 'kind': 'temp', 'day': str(xday), 's_d_0': '13:00', 'e_d_0': '17:00'})
c2 = staff_hr.conn(); sd = staff_hr.schedule_for_day(c2, 'amy', xday); c2.close()
check(sd and sd['temp'] and sd['items'] == [{'start': '13:00', 'end': '17:00'}], '管理者直接改某一天的班，立即生效')
check(db.execute("SELECT status FROM schedules WHERE username = 'amy' AND day = ? AND reason = '想換班'", (str(xday),)).fetchone()[0] == 'rejected',
      '同一天還在等審核的申請一併結案')
wk = {'csrf': 'tok-felicity.e', 'kind': 'weekly', 'effective': str(staff_hr.today_tw()), 's_0_0': '10:00', 'e_0_0': '16:00'}
fel.post('/admin/hr/manage/schedule/amy', data=wk)
c2 = staff_hr.conn(); w = staff_hr.current_weekly(c2, 'amy'); c2.close()
check(w and w['items'] == [{'wd': 0, 'start': '10:00', 'end': '16:00'}] and w['review_note'] == '管理者直接調整', '管理者直接改固定班表，立即生效')

# 加班：管理者把某一天標成加班，時數＝那天排的－固定班表那天的
td_ = staff_hr.today_tw()
sat = td_ + staff_hr.timedelta(days=(5 - td_.weekday()) % 7 + 35)     # 五週後的週六（固定班表沒排）
mon = td_ + staff_hr.timedelta(days=(0 - td_.weekday()) % 7 + 35)     # 五週後的週一（固定 10:00–16:00）
ot = {'csrf': 'tok-felicity.e', 'kind': 'temp', 'day_type': 'overtime'}
fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(sat), s_d_0='10:00', e_d_0='14:00', reason='主管請加班'))
fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(mon), s_d_0='10:00', e_d_0='18:00'))
c2 = staff_hr.conn()
s1, s2 = staff_hr.schedule_for_day(c2, 'amy', sat), staff_hr.schedule_for_day(c2, 'amy', mon)
check(s1 and s1['overtime'] and s1['ot_hours'] == 4, '休假日加班 10:00–14:00 算 4 小時')
check(s2 and s2['overtime'] and s2['ot_hours'] == 2, '固定 10–16 改成 10–18，加班 2 小時')
n_before = c2.execute('SELECT COUNT(*) FROM schedules').fetchone()[0]
c2.close()
fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(mon + staff_hr.timedelta(days=7)), s_d_0='11:00', e_d_0='15:00'))
fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(sat + staff_hr.timedelta(days=7))))
fel.post('/admin/hr/manage/schedule/amy', data={'csrf': 'tok-felicity.e', 'kind': 'temp', 'day_type': 'leave', 'day': str(sat + staff_hr.timedelta(days=14))})
c2 = staff_hr.conn()
check(c2.execute('SELECT COUNT(*) FROM schedules').fetchone()[0] == n_before, '沒有比固定班表多、沒填時間、請假沒選假別都擋下')
wk2 = staff_hr.two_weeks(c2, 'amy', sat)
check([x['mark'] for x in wk2 if x['day'] in (sat, mon)].count('overtime') >= 1, '排班表標成「加班」')
check(staff_hr.overtime_month(c2, 'amy', sat.year, sat.month)[1] >= 2, '每月加班時數有算')
c2.close()
page = fel.get('/admin/hr/manage/schedule/amy').get_data(as_text=True)
check('加班' in page and 'day_type' in page, '調整班表頁有「加班」選項與標示')
check('本月加班' in fel.get('/admin/hr/manage/people').get_data(as_text=True), '員工工時列表有「本月加班」')
# 點排班表方塊修改：改完回到原本那頁、可以恢復照固定班表
_pg = fel.get('/admin/hr/manage/schedules').get_data(as_text=True)
check('day-ed' in _pg and 'data-day=' in _pg, '排班審核的大家班表可以點方塊修改')
check('day-ed-form' not in amy.get('/admin/hr/schedule').get_data(as_text=True), '員工的排班頁沒有管理者的單日修改視窗')
r_ = fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(sat), s_d_0='10:00', e_d_0='15:00', next='/admin/hr/manage/schedules'))
check(r_.status_code == 302 and r_.headers['Location'].endswith('/admin/hr/manage/schedules'), '改完回到排班審核頁')
r_ = fel.post('/admin/hr/manage/schedule/amy', data=dict(ot, day=str(sat), s_d_0='10:00', e_d_0='15:00', next='//evil.example/x'))
check(r_.headers['Location'].endswith('/admin/hr/manage/schedule/amy'), '外部網址不會被當成回去的頁面')
fel.post('/admin/hr/manage/schedule/amy', data={'csrf': 'tok-felicity.e', 'kind': 'temp', 'day_type': 'reset', 'day': str(sat)})
c2 = staff_hr.conn(); s3 = staff_hr.schedule_for_day(c2, 'amy', sat); c2.close()
check(s3 is None or not s3['temp'], '恢復照固定班表後那天不再是加班')
check(amy.post('/admin/hr/manage/schedule/amy', data={'csrf': 'tok-amy', 'kind': 'temp', 'day_type': 'reset', 'day': str(mon)}).status_code == 403,
      '員工不能用修改視窗改班')

print('特休時數停用（2026-12-28 使用者要求先拿掉）')
check(staff_hr.ANNUAL_LEAVE_ON is False, '特休時數預設停用')
offday = staff_hr.today_tw() + staff_hr.timedelta(days=40)
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(offday), 'leave_type': '特休', 'leave_hours': '8'})
check(db.execute("SELECT COUNT(*) FROM schedules WHERE leave_type = '特休' AND status = 'pending'").fetchone()[0] == 1,
      '停用時照樣可以申請特休、不檢查剩餘時數，仍要審核')
check('我的特休' not in amy.get('/admin/hr/').get_data(as_text=True) and
      '我的特休' not in amy.get('/admin/hr/schedule').get_data(as_text=True), '員工頁面不顯示特休時數')
check('<th>特休</th>' not in fel.get('/admin/hr/manage/people').get_data(as_text=True), '員工列表沒有特休欄')
db.execute("DELETE FROM schedules WHERE leave_type = '特休'"); db.commit()

print('特休與假別（恢復計算時）')
staff_hr.ANNUAL_LEAVE_ON = True
D = staff_hr.date
al = staff_hr.annual_leave
check([staff_hr.leave_days_for(m) for m in (5, 6, 12, 24, 36, 48, 60, 108, 120, 132, 240, 300)] ==
      [0, 3, 7, 10, 14, 14, 15, 15, 16, 17, 26, 30], '勞基法第 38 條各年資的特休天數')
x = al('2025-03-15', D(2026, 12, 8))
check(x['days'] == 7 and x['from'] == D(2026, 3, 15) and x['to'] == D(2027, 3, 14) and x['next_days'] == 10,
      '滿 1 年 7 天，年度從到職週年起算')
x = al('2026-07-01', D(2026, 12, 8))
check(x['days'] == 0 and x['next_from'] == D(2027, 1, 1) and x['next_days'] == 3, '未滿 6 個月沒有特休，顯示幾號起有 3 天')
x = al('2026-01-31', D(2026, 7, 31))
check(x['days'] == 3 and x['from'] == D(2026, 7, 31), '月底到職：滿 6 個月算到同一天（7/31）')
check(staff_hr.fmt_hours(20) == '2 天 4 小時' and staff_hr.fmt_hours(0) == '0 小時', '時數顯示成幾天幾小時')
lday = staff_hr.today_tw() + staff_hr.timedelta(days=10)
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday), 'leave_type': '特休', 'leave_hours': '8'})
check(db.execute("SELECT COUNT(*) FROM schedules WHERE leave_type = '特休'").fetchone()[0] == 0, '到職未滿 6 個月不能請特休')
db.execute("UPDATE profiles SET start_date = '2023-01-01' WHERE username = 'amy'"); db.commit()
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday), 'leave_type': '特休', 'leave_hours': '8'})
row = db.execute("SELECT id, leave_hours, status FROM schedules WHERE leave_type = '特休'").fetchone()
check(row and row['leave_hours'] == 8 and row['status'] == 'pending', '年資 3 年可以請特休（不用寫原因）')
c2 = staff_hr.conn()
b = staff_hr.leave_balance(c2, 'amy', staff_hr.profile_of('amy', c2), lday)
c2.close()
check(b['days'] == 14 and b['left'] == 14 * 8 - 8, '等審核的特休先從剩餘時數扣掉')
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday + staff_hr.timedelta(days=1)), 'leave_type': '特休', 'leave_hours': '23'})
for i in range(5):
    amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday + staff_hr.timedelta(days=2 + i)),
                                         'leave_type': '特休', 'leave_hours': '24'})
check(db.execute("SELECT SUM(leave_hours) FROM schedules WHERE leave_type = '特休'").fetchone()[0] <= 14 * 8, '超過剩餘特休擋下')
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday), 'leave_type': '病假', 'leave_hours': '4',
                                     's_d_0': '14:00', 'e_d_0': '18:00'})
amy.post('/admin/hr/schedule', data={'csrf': 'tok-amy', 'kind': 'temp', 'day': str(lday), 'leave_type': '颱風假', 'leave_hours': '4'})
check(db.execute("SELECT COUNT(*) FROM schedules WHERE leave_type = '病假'").fetchone()[0] == 1 and
      db.execute("SELECT COUNT(*) FROM schedules WHERE leave_type = '颱風假'").fetchone()[0] == 0, '可以選其他假別，不在清單的假別擋下')
fel.post('/admin/hr/manage/schedules', data={'csrf': 'tok-felicity.e', 'id': row['id'], 'action': 'approve'})
c2 = staff_hr.conn()
pl = staff_hr.schedule_for_day(c2, 'amy', lday)
c2.close()
h = amy.get('/admin/hr/schedule').get_data(as_text=True)
check('請假／單日改班' in h and 'name="leave_type"' in h and '特休 1 天' in h, '排班頁標明「請假／改班」區、有假別、紀錄顯示假別')
check('特休' in fel.get('/admin/hr/manage/schedules').get_data(as_text=True), '審核頁看得到假別與時數')
check('剩餘 ' in fel.get('/admin/hr/manage/people').get_data(as_text=True), '員工列表顯示剩餘特休')
check('我的特休' in amy.get('/admin/hr/').get_data(as_text=True), '正職員工打卡區首頁有「我的特休」')
# 排班表標出請假與改班（2026-12 使用者要求「排班表那邊要標示改動、請假」）
c2 = staff_hr.conn()
w2 = {d['day']: d for d in staff_hr.two_weeks(c2, 'amy', lday)}
w3 = {d['day']: d for d in staff_hr.two_weeks(c2, 'amy', tday)}
c2.close()
check(len(w2) == 14 and min(w2).weekday() == 0, '排班表從週一起排兩週')
check(w2[lday]['mark'] == 'leave' and w2[lday]['leave_type'] == '特休', '核准的請假在排班表標成請假、寫出假別')
check(w2[lday]['pending'] and w2[lday]['pending']['leave_type'] == '病假', '還在等審核的請假也標出來')
check(w3[tday]['mark'] == 'change', '某一天改班（不是請假）標成改班')
check(all(d['mark'] == '' for k, d in w2.items() if k != lday and not w3.get(k, {}).get('mark')), '照固定班表的日子不標')
h = amy.get('/admin/hr/schedule').get_data(as_text=True)
check('class="rcal mine"' in h and '下個月' in h and '全校區' in h and 'id="roster"' not in h, '我的排班預設是自己整個月的日曆，可切換全校區')
h = amy.get('/admin/hr/schedule?who=all').get_data(as_text=True)
check('排班表' in h and 'id="roster"' in h and '下個月' in h, '切到全校區是整個月的校區排班表')
check('<div id="roster">' in h and 'class="panel" id="roster"' not in h, '排班表的標題、今日上班和月曆在同一塊白底')
_c3 = staff_hr.conn(); _md, _pm, _nm = staff_hr.month_days(_c3, 'amy', 2027, 2); _c3.close()
check(len(_md) == 28 and _md[0]['day'].isoformat() == '2027-02-01' and (_pm, _nm) == ('2027-01', '2027-03'), '月曆從週一排到週日、可切換月份')
_c3 = staff_hr.conn(); _md = staff_hr.month_days(_c3, 'amy', 2027, 5)[0]; _c3.close()
check(len(_md) == 42 and _md[0]['day'].isoformat() == '2027-04-26' and _md[-1]['day'].isoformat() == '2027-06-06', '跨六週的月份完整顯示')
check('2027 年 3 月' in amy.get('/admin/hr/schedule?month=2027-03').get_data(as_text=True)
      and '2027 年 3 月' in fel.get('/admin/hr/manage/schedule/amy?month=2027-03').get_data(as_text=True), '員工與管理者的班表都能看其他月份')
h = fel.get('/admin/hr/manage/schedules').get_data(as_text=True)
check('全體班表（本週＋下週）' in h and 'class="dw editable"' in h, '排班審核的大家班表標出請假與改班')
db.execute("UPDATE profiles SET start_date = '2026-12-01' WHERE username = 'amy'"); db.commit()

print('請假／排班申請寄信通知')
import lead_mail  # noqa: E402
sent = []
lead_mail.log = lambda msg: None
lead_mail.send = lambda cfg, to, subject, body: sent.append((list(to), subject, body))
lead_mail.load_config = lambda: {'user': 'x@example.com', 'password': 'p'}


def post_and_wait(data):
    th = []
    orig = staff_hr.notify_request

    def spy(*a, **kw):
        t = orig(*a, **kw)
        th.append(t)
        return t
    staff_hr.notify_request = spy
    try:
        amy.post('/admin/hr/schedule', data=data)
    finally:
        staff_hr.notify_request = orig
    for t in th:
        if t:
            t.join(5)


nday = staff_hr.today_tw() + staff_hr.timedelta(days=20)
post_and_wait({'csrf': 'tok-amy', 'kind': 'temp', 'day': str(nday), 'leave_type': '事假', 'leave_hours': '3', 'reason': '家裡有事'})
check(not sent, '還沒填通知信箱就不寄（信箱另外定）')
r = amy.post('/admin/hr/manage/settings', data={'csrf': 'tok-amy', 'action': 'notify', 'notify_email': 'a@b.com'})
check(r.status_code in (302, 403) and staff_hr.notify_emails() == [], '員工不能改通知信箱')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'notify', 'notify_email': 'bad-mail'})
check(staff_hr.notify_emails() == [], '信箱格式不對擋下')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'notify', 'notify_email': 'boss@example.com，hr@example.com'})
check(staff_hr.notify_emails() == ['boss@example.com', 'hr@example.com'], '管理者可以填通知信箱（多個）')
post_and_wait({'csrf': 'tok-amy', 'kind': 'temp', 'day': str(nday + staff_hr.timedelta(days=1)), 'leave_type': '事假', 'leave_hours': '3', 'reason': '家裡有事'})
check(len(sent) == 1 and sent[0][0] == ['boss@example.com', 'hr@example.com'] and '事假' in sent[0][1]
      and '/admin/hr/manage/schedules' in sent[0][2] and '家裡有事' in sent[0][2], '新的請假申請寄信給通知信箱，信裡有假別、原因、審核連結')
check(all(k not in sent[0][2] for k in ('A123', '身分證')), '通知信不放個資')
h = fel.get('/admin/hr/manage/settings').get_data(as_text=True)
check('請假／排班申請通知信' in h and 'boss@example.com' in h, '設定頁有通知信箱')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'notify_test'})
check(len(sent) == 2 and '測試信' in sent[1][1], '可以寄測試信')
lead_mail.send = lambda *a: (_ for _ in ()).throw(OSError('smtp down'))
post_and_wait({'csrf': 'tok-amy', 'kind': 'temp', 'day': str(nday + staff_hr.timedelta(days=2)), 'reason': '代班'})
check(db.execute("SELECT COUNT(*) FROM schedules WHERE reason = '代班'").fetchone()[0] == 1, '寄信失敗也不影響申請')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'notify', 'notify_email': ''})
check(staff_hr.notify_emails() == [], '清空就不寄')

print('打卡區管理者')
r = fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'hr_on', 'username': 'amy'})
check(r.status_code == 403, '非擁有者不能指定打卡區管理者')
boss.post('/admin/hr/manage/settings', data={'csrf': 'tok-boss', 'action': 'hr_on', 'username': 'other'})
check(other.get(f'/admin/hr/manage/file/{fid}').status_code == 200, '擁有者指定後，另一位管理者可以進管理功能')
boss.post('/admin/hr/manage/settings', data={'csrf': 'tok-boss', 'action': 'campus', 'slug': 'taipei',
                                              'lat': '25.05', 'lng': '121.51', 'radius': '300'})
check(staff_hr.campus_of('taipei')['radius'] == 300, '管理者可以改校區座標與範圍')
boss.post('/admin/hr/manage/settings', data={'csrf': 'tok-boss', 'action': 'campus', 'slug': 'taipei',
                                              'lat': '40', 'lng': '121.51', 'radius': '300'})
check(staff_hr.campus_of('taipei')['lat'] == 25.05, '台灣以外的座標擋下')

users2 = json.load(open(admin_file, encoding='utf-8'))
users2['users']['admin'] = dict(user('admin', name='admin帳號'), version='v-admin')
json.dump(users2, open(admin_file, 'w', encoding='utf-8'))
adm = client_as('admin')
adm.post('/admin/hr/manage/settings', data={'csrf': 'tok-admin', 'action': 'hr_on', 'username': 'amy'})
check(amy.get(f'/admin/hr/manage/file/{fid}').status_code == 200, 'admin 帳號可以指定打卡區管理者')
adm.post('/admin/hr/manage/settings', data={'csrf': 'tok-admin', 'action': 'hr_off', 'username': 'amy'})
boss.post('/admin/hr/manage/settings', data={'csrf': 'tok-boss', 'action': 'hr_off', 'username': 'admin'})
check(adm.get(f'/admin/hr/manage/file/{fid}').status_code == 200, '帳號 admin 的打卡區管理權限關不掉')

print('新進員工要上傳證件、現職員工免上傳')
staff_hr.NEW_HIRE_FROM = '2026-12-10'
check(staff_hr.required_files('full', '2026-12-01') == [] and staff_hr.required_files('full', '2026-12-10') == ['id_front', 'id_back', 'diploma']
      and staff_hr.required_files('part', '2027-01-05') == ['id_front', 'id_back'], '到職日期決定要不要上傳（正職另加畢業證書）')
db.execute("DELETE FROM files WHERE username = 'amy'"); db.commit()
r = post_profile(amy, {'start_date': '2026-12-15'})
check(r.status_code == 200 and '請上傳照片' in r.get_data(as_text=True), '新進員工沒上傳身分證、畢業證書不能完成建檔')
r = post_profile(amy, {'start_date': '2026-12-15'}, {'id_front': png(), 'id_back': png(), 'diploma': png()})
check(r.status_code == 302 and db.execute("SELECT COUNT(*) FROM files WHERE username = 'amy'").fetchone()[0] == 3, '新進員工上傳齊全就能建檔')
db.execute("DELETE FROM files WHERE username = 'amy'"); db.commit()
r = post_profile(amy, {'start_date': ''})
check(r.status_code == 302, '到職日期不填也能存（當現職員工、免上傳）')
check(staff_hr.annual_leave('') is None, '沒有到職日期不算特休')
check(amy.get('/admin/hr/').status_code == 200 and felicity.get('/admin/hr/manage/people').status_code == 200 if 'felicity' in globals() else amy.get('/admin/hr/').status_code == 200, '沒有到職日期頁面照常顯示')
r = post_profile(amy, {'start_date': '2025-03-01'})
check(r.status_code == 302, '現職員工不用上傳證件就能建檔')
_h = amy.get('/admin/hr/onboarding').get_data(as_text=True)
check('現職員工免上傳' in _h and 'type="file"' in _h, '表單說明新進員工要上傳、現職員工免上傳')
post_profile(amy, files={'id_front': png(), 'id_back': png(), 'diploma': png()})   # 後面的檢查要用到之前上傳的照片
print('新進員工上傳證件也不是必填（現在的設定）')
staff_hr.PHOTO_REQUIRED = False
check(staff_hr.required_files('full', '2027-01-05') == [], '不強制時誰都不用上傳')
r = post_profile(amy, {'start_date': '2026-12-15'})
check(r.status_code == 302, '新進員工沒上傳證件也能建檔')
_h = amy.get('/admin/hr/onboarding').get_data(as_text=True)
check('非必填' in _h and 'type="file"' in _h and '必須上傳' not in _h, '表單寫可以不傳、仍可自願上傳')
post_profile(amy, {'start_date': '2025-03-01'})
staff_hr.PHOTO_REQUIRED = True
staff_hr.NEW_HIRE_FROM = '2000-01-01'

print('建檔不再上傳證件照片（PHOTO_UPLOAD 關掉時）')
staff_hr.PHOTO_UPLOAD = False
_n = db.execute('SELECT COUNT(*) FROM files').fetchone()[0]
_h = amy.get('/admin/hr/onboarding').get_data(as_text=True)
check('type="file"' not in _h and '證件照片' not in _h, '建檔表單沒有上傳照片的欄位')
check(staff_hr.required_files('full') == [] and staff_hr.required_files('part') == [], '正職、兼職都不用上傳照片')
r = post_profile(amy, files={'id_front': png()})
check(r.status_code == 302 and db.execute('SELECT COUNT(*) FROM files').fetchone()[0] == _n, '不帶照片也能存檔；硬送照片也不會存')
check('先前上傳的證件照片' in fel.get('/admin/hr/manage/people/amy').get_data(as_text=True), '之前上傳的照片管理者照樣看得到')
staff_hr.PHOTO_UPLOAD = True

print('辦公室網路')
OFFICE, HOME = '203.0.113.7', '198.51.100.9'
camp_slug = db.execute("SELECT campus FROM profiles WHERE username = 'amy'").fetchone()[0]
TP = tuple(db.execute('SELECT lat, lng FROM campuses WHERE slug = ?', (camp_slug,)).fetchone())   # 前面的測試可能改過校區座標
db.execute("UPDATE shifts SET end_at = start_at + 60 WHERE username = 'amy' AND end_at IS NULL"); db.commit()
check(clock(amy, 'in', TP[0], TP[1], ip=HOME)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=HOME)['ok'], '校區沒登記網路時照舊只看定位')
check(amy.post('/admin/hr/manage/settings', data={'csrf': 'tok-amy', 'action': 'net_add', 'slug': camp_slug},
               headers={'Cf-Connecting-Ip': HOME}).status_code == 403, '一般員工不能登記網路')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_add', 'slug': camp_slug, 'label': '櫃台'},
         headers={'Cf-Connecting-Ip': OFFICE})
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_add', 'slug': camp_slug},
         headers={'Cf-Connecting-Ip': OFFICE})
check(db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 1, '管理者登記現在連的網路（同一個不重複登記）')
NEWIP = '61.216.99.5'
j = clock(amy, 'in', TP[0] + 0.02, TP[1], ip=NEWIP)
check(not j['ok'] and '公尺' in j['msg'] and db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 1, '網路不同、定位也不在範圍內不能打卡，也不會記下位址')
j = clock(amy, 'in', TP[0] + 0.02, TP[1], ip=OFFICE)
check(not j['ok'] and '公尺' in j['msg'], '連著辦公室網路但定位不在範圍內也不能打卡')
j = clock(amy, 'in', TP[0], TP[1], ip=NEWIP)
check(j['ok'], '位址換了但定位在範圍內照樣可以上班打卡（浮動 IP）')
check(db.execute("SELECT start_ip FROM shifts WHERE username = 'amy' AND end_at IS NULL").fetchone()[0] == NEWIP, '打卡紀錄記下當時的網路')
check(db.execute("SELECT COUNT(*) FROM campus_networks WHERE ip = ? AND label = '自動記下'", (NEWIP,)).fetchone()[0] == 1, '新位址自動記成該校區的網路')
check(clock(amy, 'break_start', ip=HOME)['ok'] and clock(amy, 'break_end', ip=HOME)['ok'], '休息開始／結束不檢查網路')
check(clock(amy, 'out', TP[0], TP[1], ip=NEWIP)['ok'] and db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 2, '同一個位址不重複記')
h_ = amy.get('/admin/hr/', headers={'Cf-Connecting-Ip': HOME}).get_data(as_text=True)
check('與登記的辦公室網路不同' in h_, '打卡頁說明網路不同、定位在範圍內照樣可以打卡')
check('已連上辦公室網路' in amy.get('/admin/hr/', headers={'Cf-Connecting-Ip': OFFICE}).get_data(as_text=True), '打卡頁顯示已連上辦公室網路')
db.execute("DELETE FROM campus_networks WHERE label = '自動記下'"); db.commit()
check(staff_hr.same_network('2001:db8:1:2::5', '2001:db8:1:2:aaaa::9') and not staff_hr.same_network('2001:db8:1:3::5', '2001:db8:1:2::5')
      and not staff_hr.same_network('203.0.113.7', '203.0.113.8'), 'IPv4 要完全一樣、IPv6 看同一個網段')
nid = db.execute('SELECT id FROM campus_networks').fetchone()[0]
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_del', 'slug': camp_slug, 'id': nid})
check(db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 0, '管理者可以移除登記的網路')
check(clock(amy, 'in', TP[0], TP[1], ip=HOME)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=HOME)['ok'], '移除後又只看定位')
check('登記目前連線的網路' in fel.get('/admin/hr/manage/settings').get_data(as_text=True), '設定頁有登記網路的按鈕')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_add', 'slug': camp_slug, 'ip': '192.168.1.5'},
         headers={'Cf-Connecting-Ip': HOME})
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_add', 'slug': camp_slug, 'ip': '不是位址'},
         headers={'Cf-Connecting-Ip': HOME})
check(db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 0, '手動輸入擋掉區域網路內部位址與格式不對的字')
MANUAL = '61.216.20.30'
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'net_add', 'slug': camp_slug, 'ip': ' 61.216.20.30 '},
         headers={'Cf-Connecting-Ip': HOME})
check([r[0] for r in db.execute('SELECT ip FROM campus_networks')] == [MANUAL], '管理者人不在校區也能手動輸入同事傳來的位址登記')
check(clock(amy, 'in', TP[0], TP[1], ip=MANUAL)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=MANUAL)['ok'], '手動登記的網路可以打卡')
check(amy.post('/admin/hr/manage/settings', data={'csrf': 'tok-amy', 'action': 'net_add', 'slug': camp_slug, 'ip': '8.8.8.8'}).status_code == 403,
      '一般員工不能手動登記')
h_ = amy.get('/admin/hr/myip', headers={'Cf-Connecting-Ip': MANUAL}).get_data(as_text=True)
check(MANUAL in h_ and '已登記' in h_, '員工可以打開「查我的網路位址」，已登記的會標出校區')
_r = app.test_client().get('/admin/hr/myip', headers={'Cf-Connecting-Ip': MANUAL})
_h = _r.get_data(as_text=True)
check(_r.status_code == 200 and MANUAL in _h and '已登記' not in _h, '沒登入也能查網路位址，但不顯示是哪個校區登記的')
db.execute('DELETE FROM campus_networks'); db.commit()

print('辦公室電腦')
db.execute('DELETE FROM campus_networks'); db.commit()
PC1, PC2, PHONE = '61.216.50.1', '61.216.50.2', '61.230.9.9'
check(amy.post('/admin/hr/manage/settings', data={'csrf': 'tok-amy', 'action': 'pc_set', 'slug': camp_slug},
               headers={'Cf-Connecting-Ip': PC1}).status_code == 403, '一般員工不能設定辦公室電腦')
r_ = fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'pc_set', 'slug': camp_slug}, headers={'Cf-Connecting-Ip': PC1})
check('hr_office=' in (r_.headers.get('Set-Cookie') or '') and db.execute('SELECT last_ip FROM campus_beacons').fetchone()[0] == PC1, '管理者把這台電腦設成辦公室電腦（存 cookie、記下位址）')
j = clock(amy, 'in', TP[0], TP[1], ip=PHONE)
check(not j['ok'] and '辦公室電腦' in j['msg'] and db.execute('SELECT COUNT(*) FROM campus_networks').fetchone()[0] == 0, '有辦公室電腦的校區以網路為準：位址不同、定位在範圍內也不能打卡，不自動記下')
check(clock(amy, 'in', TP[0], TP[1], ip=PC1)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=PC1)['ok'], '和辦公室電腦同一個網路可以打卡')
h_ = fel.get('/admin/hr/office', headers={'Cf-Connecting-Ip': PC2}).get_data(as_text=True)
check(PC2 in h_ and db.execute('SELECT last_ip FROM campus_beacons').fetchone()[0] == PC2, '辦公室位址換了：辦公室電腦一開網站就自動更新')
check(not clock(amy, 'in', TP[0], TP[1], ip=PC1)['ok'] and clock(amy, 'in', TP[0], TP[1], ip=PC2)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=PC2)['ok'], '之後照新位址檢查')
amy.get('/admin/hr/', headers={'Cf-Connecting-Ip': PHONE})
check(db.execute('SELECT last_ip FROM campus_beacons').fetchone()[0] == PC2, '沒有 cookie 的裝置不會改到辦公室位址')
check('尚未設為辦公室電腦' in app.test_client().get('/admin/hr/office').get_data(as_text=True), '別台電腦打開辦公室電腦頁面只看到說明')
h_ = fel.get('/admin/hr/manage/settings', headers={'Cf-Connecting-Ip': PC2}).get_data(as_text=True)
check('即本機' in h_, '設定頁標出目前這台就是辦公室電腦')
bid = db.execute('SELECT id FROM campus_beacons').fetchone()[0]
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'pc_del', 'slug': camp_slug, 'id': bid})
check(db.execute('SELECT COUNT(*) FROM campus_beacons').fetchone()[0] == 0 and clock(amy, 'in', TP[0], TP[1], ip=PHONE)['ok'] and clock(amy, 'out', TP[0], TP[1], ip=PHONE)['ok'], '取消辦公室電腦後回到只看定位')
fel.delete_cookie('hr_office')
import re as _re
_link = _re.search(r'value="(https?://[^"]+/office/setup/[^"]+)"', fel.get('/admin/hr/manage/settings').get_data(as_text=True)).group(1)
_path = _link.split('://', 1)[1].split('/', 1)[1]
pc = app.test_client()
_h = pc.get('/' + _path, headers={'Cf-Connecting-Ip': PC1}).get_data(as_text=True)
check('確認並設定此電腦' in _h and db.execute('SELECT COUNT(*) FROM campus_beacons').fetchone()[0] == 0, '設定連結不用登入就能開；只是打開不會設定（LINE 預覽不誤觸）')
r_ = pc.post('/' + _path, headers={'Cf-Connecting-Ip': PC1})
check(r_.status_code == 302 and 'hr_office=' in (r_.headers.get('Set-Cookie') or '') and db.execute('SELECT last_ip FROM campus_beacons').fetchone()[0] == PC1, '按下按鈕就設成辦公室電腦')
check('正在自動回報' in pc.get('/admin/hr/office', headers={'Cf-Connecting-Ip': PC1}).get_data(as_text=True), '設定完看到回報中的頁面')
check(not clock(amy, 'in', TP[0], TP[1], ip=PHONE)['ok'], '用連結設定後該校區以網路為準')
check('已失效' in app.test_client().get('/admin/hr/office/setup/abc').get_data(as_text=True), '亂打的連結顯示失效')
db.execute('DELETE FROM campus_beacons'); db.commit()

print('多個校區打卡')
db.execute("UPDATE shifts SET end_at = start_at + 60 WHERE username = 'amy' AND end_at IS NULL"); db.commit()
TY = tuple(db.execute("SELECT lat, lng FROM campuses WHERE slug = 'taoyuan'").fetchone())
other = 'taoyuan' if camp_slug != 'taoyuan' else 'taipei'
TY = tuple(db.execute('SELECT lat, lng FROM campuses WHERE slug = ?', (other,)).fetchone())
j = clock(amy, 'in', TY[0], TY[1])
check(not j['ok'], '沒勾其他校區時，在別的校區不能打卡')
form = dict(staff_hr.profile_of('amy'), csrf='tok-felicity.e', emp_type='full', extra_campuses=[other, 'nowhere'])
form = {k: v for k, v in form.items() if isinstance(v, (str, list))}
form.pop('national_id', None); form['national_id'] = 'A123456789'
r_ = fel.post('/admin/hr/manage/people/amy', data=form)
check(r_.status_code == 302 and staff_hr.extra_slugs(staff_hr.profile_of('amy')) == [other], '管理者在員工資料勾其他可以打卡的校區（亂填的校區不收）')
check('其他可打卡校區' in fel.get('/admin/hr/manage/people/amy').get_data(as_text=True), '員工資料頁有其他校區的勾選')
print()
# 員工與工時列表可以篩選校區、身分
print('員工列表篩選')
_pa, _pr = staff_hr.profile_of('amy'), staff_hr.profile_of('ro')
_h = fel.get('/admin/hr/manage/people').get_data(as_text=True)
check('name="campus"' in _h and 'name="type"' in _h and '全部校區' in _h and '全部身分' in _h, '員工列表有校區、身分篩選')
def _in_list(h, u):
    return f'/admin/hr/manage/people/{u}"' in h
_h = fel.get('/admin/hr/manage/people?type=' + _pa['emp_type']).get_data(as_text=True)
check(_in_list(_h, 'amy') and (_in_list(_h, 'ro') == (_pr['emp_type'] == _pa['emp_type'])) and '清除篩選' in _h, '篩選身分只列該身分的員工')
_other_type = 'part' if _pa['emp_type'] == 'full' else 'full'
check(not _in_list(fel.get('/admin/hr/manage/people?type=' + _other_type).get_data(as_text=True), 'amy'), '別的身分不列出')
_h = fel.get('/admin/hr/manage/people?campus=' + _pa['campus']).get_data(as_text=True)
check(_in_list(_h, 'amy') and 'chip warn">尚未建檔' not in _h, '篩選校區只列該校區已建檔的員工')
for _x in staff_hr.extra_slugs(_pa):
    check(_in_list(fel.get('/admin/hr/manage/people?campus=' + _x).get_data(as_text=True), 'amy'), '其他可打卡校區也篩選得到')
_none = [x['slug'] for x in staff_hr.campuses() if x['slug'] not in [_pa['campus']] + staff_hr.extra_slugs(_pa)][0]
check(not _in_list(fel.get('/admin/hr/manage/people?campus=' + _none).get_data(as_text=True), 'amy'), '別的校區不列出')
_h = fel.get('/admin/hr/manage/people?campus=xxx&type=yyy').get_data(as_text=True)
check(_in_list(_h, 'amy') and '清除篩選' not in _h, '不認得的篩選條件當作沒有篩選')
_h = fel.get('/admin/hr/manage/people?month=2027-03&campus=' + _pa['campus']).get_data(as_text=True)
check('month=2027-04&campus=' + _pa['campus'] in _h.replace('&amp;', '&'), '換月份保留篩選條件')

j = clock(amy, 'in', TY[0], TY[1])
check(j['ok'] and db.execute("SELECT campus FROM shifts WHERE username = 'amy' AND end_at IS NULL").fetchone()[0] == other, '勾了之後在那個校區可以打卡，紀錄記在那個校區')
h_ = amy.get('/admin/hr/').get_data(as_text=True)
check('可以打卡的校區' in h_ and 'data-campuses' in h_, '打卡頁列出可以打卡的校區，地圖畫出每個校區')
check(clock(amy, 'out', TY[0], TY[1])['ok'], '在那個校區下班打卡')
check(clock(amy, 'in', TP[0], TP[1])['ok'] and clock(amy, 'out', TP[0], TP[1])['ok'], '任職校區照樣可以打卡')
j = clock(amy, 'in', TP[0] + 0.05, TP[1])
check(not j['ok'] and '可打卡的校區' in j['msg'], '兩個校區都不在範圍內：說明可以打卡的校區與最近的距離')
own = dict(FORM, csrf='tok-amy', emp_type='full'); own.pop('consent')
own['consent'] = '1'; own['campus'] = camp_slug; own['extra_campuses'] = ['hsinchu']
amy.post('/admin/hr/onboarding', data=own)
check(staff_hr.extra_slugs(staff_hr.profile_of('amy')) == [other], '員工自己存資料不能改其他校區，也不會清掉管理者勾的')
form['extra_campuses'] = []
fel.post('/admin/hr/manage/people/amy', data=form)
check(staff_hr.extra_slugs(staff_hr.profile_of('amy')) == [], '管理者取消勾選後只剩任職校區')

print('即時打卡狀態')
db.execute("DELETE FROM breaks WHERE shift_id IN (SELECT id FROM shifts WHERE username = 'amy' AND end_at IS NULL)")
db.execute("DELETE FROM shifts WHERE username = 'amy' AND end_at IS NULL"); db.commit()
def live_of(name='amy'):
    c_ = staff_hr.conn()
    try:
        return next(r for r in staff_hr.live_board(c_)['rows'] if r['username'] == name)
    finally:
        c_.close()
check(clock(amy, 'in', TP[0], TP[1])['ok'] and live_of()['status'] == 'on', '上班打卡後即時狀態是上班中')
clock(amy, 'break_start')
r_ = live_of()
check(r_['status'] == 'break' and any(not b['end'] for b in r_['breaks']), '休息開始後是休息中，列出休息開始時間')
db.execute("UPDATE shifts SET start_at = start_at - 1800 WHERE username = 'amy' AND end_at IS NULL")
db.execute("UPDATE breaks SET start_at = start_at - 900 WHERE end_at IS NULL"); db.commit()
clock(amy, 'break_end')
r_ = live_of()
check(r_['status'] == 'on' and any(b['end'] and b['minutes'] == 15 for b in r_['breaks']) and 890 <= r_['rest'] <= 910,
      '休息結束後回到上班中，休息時間算對（15 分）')
h_ = fel.get('/admin/hr/manage/live').get_data(as_text=True)
check('上班中' in h_ and '15 分' in h_ and '合計' in h_, '管理者的即時狀態區塊顯示休息時間')
check('今日即時打卡狀態' in fel.get('/admin/hr/manage/people').get_data(as_text=True), '員工與工時頁最上面有即時打卡狀態')
check(amy.get('/admin/hr/manage/live').status_code == 403, '一般員工看不到別人的即時狀態')
check(app.test_client().get('/admin/hr/manage/live').status_code == 302, '沒登入看不到即時狀態')
clock(amy, 'out', TP[0], TP[1])
check(live_of()['status'] == 'done', '下班打卡後是已下班')

print('各頁都打得開')
for path in ['/admin/', '/admin/hr/', '/admin/hr/announcements', '/admin/hr/manage/people', '/admin/hr/manage/announcements',
             '/admin/hr/manage/settings', '/admin/hr/onboarding', f'/admin/hr/announcements/{aid}']:
    check(fel.get(path).status_code in (200, 302), f'管理者 {path}')
check(boss.get('/admin/hr/').status_code == 200, '擁有者沒建檔也能進打卡區（管理）')
check(app.test_client().get('/admin/hr/').status_code == 302, '沒登入的人會被導去登入')
check(app.test_client().get('/dashboard/1').status_code == 200, '給主管的分享連結 /dashboard/1 照常')
check(fel.get('/admin/students').status_code == 200, 'AI學習系統管理後台（學生審核）照常')

# 只能用自己的手機打卡：電腦擋下、第一次打卡成功的手機綁定、別的手機與代打卡擋下、管理者可重設與關閉
print('個人手機打卡')
_db = staff_hr.conn(); _db.execute('DELETE FROM devices'); _db.execute("UPDATE shifts SET end_at = start_at + 60 WHERE end_at IS NULL"); _db.commit(); _db.close()
_a1 = client_as('amy')
j = clock(_a1, 'in', TP[0], TP[1], ua='Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130 Safari/537.36')
check(not j['ok'] and '電腦無法打卡' in j['msg'], '電腦打卡擋下')
j = clock(_a1, 'in', TP[0], TP[1])
check(j['ok'] and '綁定' in j['msg'] and 'hr_dev' in str(_a1._cookies if hasattr(_a1, '_cookies') else _a1.cookie_jar), '第一次用手機打卡成功並綁定這支手機')
check(clock(_a1, 'out', TP[0], TP[1])['ok'], '綁定的手機可以繼續打卡')
_a2 = client_as('amy')
j = clock(_a2, 'in', TP[0], TP[1])
check(not j['ok'] and '並非您綁定的打卡手機' in j['msg'], '換另一支手機打卡擋下')
_tok = _a1.get_cookie('hr_dev').value
_f2 = client_as('ro'); _f2.set_cookie('hr_dev', _tok)
_h = {'X-CSRF': 'tok-ro', 'User-Agent': PHONE_UA}
j = _f2.post('/admin/hr/clock', json={'action': 'in', 'lat': TP[0], 'lng': TP[1], 'acc': 20}, headers=_h).get_json()
check(not j['ok'] and '已綁定其他員工' in j['msg'], '同一支手機不能替另一個人打卡')
_pg = fel.get('/admin/hr/manage/settings').get_data(as_text=True)
check('僅限個人手機打卡' in _pg and '重設綁定' in _pg and 'iPhone' in _pg, '設定頁有開關與綁定名單')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'device_reset', 'username': 'amy'})
check(clock(_a2, 'in', TP[0], TP[1])['ok'], '管理者重設後新手機可以打卡並綁定')
check(clock(_a1, 'out', TP[0], TP[1])['ok'], '下班打卡只看定位：不是綁定的手機也能下班')
check(not clock(_a1, 'in', TP[0], TP[1])['ok'], '重設後舊手機不能上班打卡')
check(clock(_a2, 'in', TP[0], TP[1])['ok'], '綁定的新手機照常上班打卡')
check(clock(_a2, 'break_start')['ok'] and clock(_a2, 'break_end', ua='Mozilla/5.0 (Windows NT 10.0)')['ok'], '休息開始／結束不受限制')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'device_lock', 'on': '0'})
check(clock(_a1, 'out', TP[0], TP[1], ua='Mozilla/5.0 (Windows NT 10.0)')['ok'], '關閉限制後任何裝置都能打卡')
fel.post('/admin/hr/manage/settings', data={'csrf': 'tok-felicity.e', 'action': 'device_lock', 'on': '1'})
check(not app.test_client().post('/admin/hr/manage/settings', data={'action': 'device_lock', 'on': '0'}).status_code == 200
      and amy.post('/admin/hr/manage/settings', data={'csrf': 'tok-amy', 'action': 'device_lock', 'on': '0'}).status_code == 403
      and staff_hr.device_lock_on(), '一般員工不能關閉限制')

# 排班表：校區共用、大家都能看與修改、可以排好幾個月（2026-12-10 使用者要求）
print('排班表')
import json as _json
from datetime import timedelta as _td, date as _date
_t0 = staff_hr.today_tw()
_d1 = (_t0 + _td(days=40)).isoformat(); _d2 = (_t0 + _td(days=75)).isoformat()
staff_hr.set_setting('roster_pub_base', '9999-12')      # 這一段檢查已公布月份的行為；尚未公布的在下面「確認公布」
_pg = amy.get('/admin/hr/schedule?who=all').get_data(as_text=True)
check('排班表' in _pg and '"u": "ro"' in _pg and '"u": "amy"' in _pg and '今日' in _pg and 'class="rcal"' in _pg, '員工看得到同校區每個人的排班表（月曆）')
import re as _re
_dd = _json.loads(_re.search(r'const DATA = (\{.*?\});\n', _pg).group(1))
_cols = {p['u']: p['c'] for v in _dd.values() for p in v}
check(len(_cols) >= 2 and len(set(_cols.values())) == len(_cols), '排班表每位員工的顏色都不一樣')
_c2 = staff_hr.roster_colors(['zz', 'amy', 'ro'])
check(_c2 == staff_hr.roster_colors(['ro', 'zz', 'amy']) and len(set(_c2.values())) == 3, '顏色依帳號固定，不受順序影響')
check('rcp who-' in _pg, '月曆上的名字帶員工顏色')
_pg = amy.get('/admin/hr/schedule?view=table').get_data(as_text=True)
check('data-u="ro"' in _pg and 'data-u="amy"' in _pg and 'class="rcal"' not in _pg, '表格檢視照舊可以一次選多格')
# 匯出 Excel 與列印（2026-12-12 使用者要求「排班表要可以匯出跟列印」）
_r = amy.get('/admin/hr/roster/export?campus=taipei')
import io as _io
from openpyxl import load_workbook as _lw
_wb = _lw(_io.BytesIO(_r.data))
_txt = ' '.join(str(c.value) for w in _wb for row in w.iter_rows() for c in row if c.value is not None)
check(_r.status_code == 200 and 'spreadsheetml' in _r.mimetype and _wb.sheetnames == ['月曆', '名單'] and '排班表' in _txt and '上班天數' in _txt
      and staff_hr.profile_of('amy')['name'] in _txt, '排班表可匯出 Excel（月曆與名單兩張）')
_pg = amy.get('/admin/hr/schedule?who=all').get_data(as_text=True)
check('/admin/hr/roster/export' in _pg and 'window.print()' in _pg and '@media print' in _pg, '排班表有匯出與列印按鈕')
check(app.test_client().get('/admin/hr/roster/export').status_code in (302, 401, 403), '沒登入不能匯出')
# 月曆點某一天安排誰上班（2026-12-10 使用者要求「做成一般日曆那樣，點進去可以看到跟安排誰上班」）
_dd = (_t0 + _td(days=33)).isoformat()
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'day', 'day': _dd,
                                       'plan': _json.dumps([['ro', True, '11:00', '15:00'], ['amy', False, '', '']])}, follow_redirects=True)
_dbx = staff_hr.conn()
_a = staff_hr.schedule_for_day(_dbx, 'ro', _date.fromisoformat(_dd)); _b = staff_hr.schedule_for_day(_dbx, 'amy', _date.fromisoformat(_dd))
check('已更新 2 人' in _r.get_data(as_text=True) and _a['items'] == [{'start': '11:00', 'end': '15:00'}] and not (_b or {}).get('items'), '月曆點某一天：安排誰上班、誰休假，立即生效')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'day', 'day': _dd,
                                       'plan': _json.dumps([['ro', True, '15:00', '11:00']])}, follow_redirects=True)
check('請確認每位上班人員的時間' in _r.get_data(as_text=True) and staff_hr.schedule_for_day(_dbx, 'ro', _date.fromisoformat(_dd))['items'][0]['start'] == '11:00', '時間不對時不儲存')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'day', 'day': (_t0 - _td(days=40)).isoformat(),
                                       'plan': _json.dumps([['ro', True, '09:00', '12:00']])}, follow_redirects=True)
check('無法修改' in _r.get_data(as_text=True), '已過的日期不能安排')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'day', 'day': _dd,
                                       'plan': _json.dumps([['nobody', True, '09:00', '12:00']])}, follow_redirects=True)
check('有 1 人未修改' in _r.get_data(as_text=True), '不在此校區的人不能安排')
check(amy.post('/admin/hr/roster', data={'campus': 'taipei', 'action': 'day', 'day': _dd, 'plan': '[]'}).status_code == 400, '安排上班沒有 csrf 擋下')
amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'reset', 'cells': _json.dumps([['ro', _dd], ['amy', _dd]])})
_dbx.close()
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'work', 's_d_0': '10:00', 'e_d_0': '18:00',
                                       'cells': _json.dumps([['ro', _d1], ['amy', _d2]])}, follow_redirects=True)
check('已更新 2 格' in _r.get_data(as_text=True), '員工一次改多格（含別人的、幾個月後的）')
_db = staff_hr.conn()
from datetime import date as _date
_sd = staff_hr.schedule_for_day(_db, 'ro', _date.fromisoformat(_d1))
check(_sd and _sd['items'] == [{'start': '10:00', 'end': '18:00'}] and _sd['temp'], '排班表的修改立即生效')
_pg = fel.get('/admin/hr/roster?month=' + _d1[:7]).get_data(as_text=True)
check('10:00' in _pg, '管理者也看得到')
amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'off', 'cells': _json.dumps([['ro', _d1]])})
check(staff_hr.schedule_for_day(_db, 'ro', _date.fromisoformat(_d1))['items'] == [] if staff_hr.current_weekly(_db, 'ro', _date.fromisoformat(_d1)) and any(x['wd'] == _date.fromisoformat(_d1).weekday() for x in staff_hr.current_weekly(_db, 'ro', _date.fromisoformat(_d1))['items'])
      else staff_hr.schedule_for_day(_db, 'ro', _date.fromisoformat(_d1)) is None, '設為休假')
amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'reset', 'cells': _json.dumps([['amy', _d2]])})
_sd = staff_hr.schedule_for_day(_db, 'amy', _date.fromisoformat(_d2))
check(not (_sd or {}).get('temp'), '恢復固定班表')
_far = (_t0 + _td(days=500)).isoformat(); _past = (_t0 - _td(days=40)).isoformat()
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'work', 's_d_0': '09:00', 'e_d_0': '12:00',
                                       'cells': _json.dumps([['amy', _far], ['amy', _past], ['nobody', _d1]])}, follow_redirects=True)
check('有 3 格未修改' in _r.get_data(as_text=True), '超出範圍、已過的日期、不在此校區的人不修改')
check(amy.post('/admin/hr/roster', data={'campus': 'taipei', 'action': 'off', 'cells': '[]'}).status_code == 400, '沒有 csrf 擋下')
_d3 = (_t0 + _td(days=20)).isoformat()
amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'work', 's_d_0': '10:00', 'e_d_0': '18:00', 'cells': _json.dumps([['ro', _d3]])})
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'close', 'day': _d3, 'note': '春節'}, follow_redirects=True)
_sd = staff_hr.schedule_for_day(_db, 'ro', _date.fromisoformat(_d3))
check('已設為公司放假日' in _r.get_data(as_text=True) and _sd['closed'] and _sd['items'] == [] and _sd['reason'] == '春節', '設定公司放假日後當天不排班')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'work', 's_d_0': '10:00', 'e_d_0': '18:00', 'cells': _json.dumps([['ro', _d3]])}, follow_redirects=True)
check('有 1 格未修改' in _r.get_data(as_text=True) and '放假' in amy.get('/admin/hr/schedule?who=all&month=' + _d3[:7]).get_data(as_text=True), '公司放假日不能排班，排班表標示放假')
amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'open', 'day': _d3})
check(staff_hr.schedule_for_day(_db, 'ro', _date.fromisoformat(_d3))['items'] == [{'start': '10:00', 'end': '18:00'}], '取消放假後恢復原本班表')
# 「我的排班」頁直接是整個校區的排班表（2026-12-10 使用者要求「台北校的都可以看到整個台北校的班表、都可以改」「台北校的人才能看到」）
_pg = amy.get('/admin/hr/schedule?who=all').get_data(as_text=True)
check('"u": "ro"' in _pg and '"u": "amy"' in _pg and 'id="roster"' in _pg and 'class="rcal"' in _pg and 'rs-dlg-close' in _pg, '台北校員工在「我的排班」直接看到整個校區的排班表、可設定放假日')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'work', 's_d_0': '13:00', 'e_d_0': '17:00',
                                       'cells': _json.dumps([['ro', _d1]]), 'next': '/admin/hr/schedule?month=' + _d1[:7] + '#roster'})
check(_r.status_code == 302 and '/admin/hr/schedule?month=' + _d1[:7] in _r.headers['Location'], '在「我的排班」修改後回到同一頁')
check('13:00' in amy.get('/admin/hr/schedule?who=all&month=' + _d1[:7]).get_data(as_text=True), '修改立即顯示在「我的排班」')
_r = amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'action': 'reset', 'cells': _json.dumps([['ro', _d1]]), 'next': 'https://evil.example/'})
check('evil' not in _r.headers['Location'], '回去的網址只收打卡區內的')
check('"u": "amy"' in fel.get('/admin/hr/schedule?who=all').get_data(as_text=True) if staff_hr.profile_of('felicity.e') else True, '管理者在「我的排班」也看得到')
# 確認公布後工作人員才看得到（2026-12-29 使用者要求「等管理者確定上傳之後 其他工作人員才看的到」）
print('排班表確認公布')
staff_hr.set_setting('roster_pub_base', _t0.strftime('%Y-%m'))
_ym = _d1[:7]
_ds = [(_date.fromisoformat(_ym + '-01') + _td(days=i)).isoformat() for i in range(3, 7)]
def _ros(cl, **kw):
    return cl.post('/admin/hr/roster', data=dict({'csrf': 'tok-amy' if cl is amy else 'tok-felicity.e', 'campus': 'taipei', 'month': _ym}, **kw), follow_redirects=True).get_data(as_text=True)
def _see(cl, path='roster', ym=_ym):
    return cl.get(f'/admin/hr/{path}?month={ym}', follow_redirects=True).get_data(as_text=True)      # 工作人員開排班表會帶到「我的排班 → 全校區」
def _live(u, d):
    return (staff_hr.schedule_for_day(_db, u, _date.fromisoformat(d)) or {})
check('"u": "ro"' in _see(amy, ym=_t0.strftime('%Y-%m')), '上線當月視為已公布，工作人員照常看得到')
_h = _ros(fel, action='work', s_d_0='06:07', e_d_0='07:08', cells=_json.dumps([['amy', _ds[0]], ['ro', _ds[1]]]))
check('確認公布後' in _h and '06:07' in _h and '尚未公布' in _h and '確認公布' in _h, '管理者排的班先存成草稿，自己看得到')
check(_live('amy', _ds[0]).get('items') != [{'start': '06:07', 'end': '07:08'}], '草稿不影響打卡、工時用的班表')
for _p in ('roster', 'schedule'):
    _h = _see(amy, _p)
    check('尚未公布' in _h and '06:07' not in _h and '"u": "ro"' not in _h and 'const DATA' not in _h and '確認公布' not in _h, f'工作人員在 {_p} 看不到尚未公布的班表（原始碼也沒有）')
check('data-u=' not in amy.get(f'/admin/hr/schedule?view=table&month={_ym}').get_data(as_text=True), '表格檢視也看不到')
_r = amy.get(f'/admin/hr/roster/export?campus=taipei&month={_ym}')
check(_r.status_code == 302, '尚未公布不能匯出')
check(fel.get(f'/admin/hr/roster/export?campus=taipei&month={_ym}').status_code == 200, '管理者可以先匯出核對')
check('<i>排班</i>' not in _see(amy, 'calendar') and '原排班：' not in _see(amy, 'calendar') and '本月班表尚未公布' in _see(amy, 'calendar') and '本月班表尚未公布' not in _see(fel, 'calendar') , '工時日曆也不顯示尚未公布的班')
_h = _ros(amy, action='day', day=_ds[2], plan=_json.dumps([['ro', True, '09:00', '12:00']]))
check('有 1 人未修改' in _h and not _live('ro', _ds[2]).get('temp'), '工作人員不能修改尚未公布的月份')
_h = _ros(amy, action='close', day=_ds[2])
check('無法修改' in _h and not _live('ro', _ds[2]).get('closed'), '工作人員不能設定尚未公布月份的放假日')
check(amy.post('/admin/hr/roster', data={'csrf': 'tok-amy', 'campus': 'taipei', 'month': _ym, 'action': 'publish'}).status_code == 403
      and not staff_hr.roster_published(_db, 'taipei', _ym), '工作人員不能公布')
_ros(fel, action='close', day=_ds[1], note='校慶')
check('校慶' in _see(fel) and not _live('ro', _ds[1]).get('closed'), '放假日也先是草稿')
_h = _ros(fel, action='publish')
check('已公布' in _h and _live('amy', _ds[0])['items'] == [{'start': '06:07', 'end': '07:08'}] and _live('ro', _ds[1])['closed'], '確認公布後寫成正式班表')
check('06:07' in _see(amy) and '06:07' in _see(amy, 'schedule') and '校慶' in _see(amy), '公布後工作人員看得到')
# 公布後再改：工作人員先看到上次公布的版本
_h = _ros(fel, action='work', s_d_0='05:11', e_d_0='07:08', cells=_json.dumps([['amy', _ds[0]]]))
check('1 項修改尚未公布' in _h and '05:11' in _h and 'rcd-dr' in _h, '公布後的修改標示尚未公布')
_h = _see(amy)
check('05:11' not in _h and '06:07' in _h and '未公布</span>' not in _h, '再次公布前，工作人員看到上次公布的班表')
_h = _ros(amy, action='work', s_d_0='09:00', e_d_0='12:00', cells=_json.dumps([['amy', _ds[0]], ['ro', _ds[2]]]))
check('已更新 1 格，立即生效' in _h and '有 1 格未修改' in _h and _live('ro', _ds[2])['items'][0]['start'] == '09:00', '已公布的月份工作人員照舊可以改，管理者調整中的那一格除外')
_h = _ros(fel, action='open', day=_ds[1]); _ros(fel, action='publish')
check(_live('amy', _ds[0])['items'][0]['start'] == '05:11' and _live('ro', _ds[1])['items'] == [{'start': '06:07', 'end': '07:08'}], '再次公布後更新；取消放假恢復原本排好的班')
_ros(fel, action='off', cells=_json.dumps([['amy', _ds[0]]]))
check('項修改尚未公布' in _see(fel), '休假也是草稿')
_h = _ros(fel, action='discard')
check('已捨棄' in _h and '05:11' in _h and '項修改尚未公布' not in _h, '可以捨棄尚未公布的修改')
_ros(fel, action='off', cells=_json.dumps([['amy', _ds[0]]]))
_h = _ros(fel, action='work', s_d_0='05:11', e_d_0='07:08', cells=_json.dumps([['amy', _ds[0]]]))
check('項修改尚未公布' not in _h, '改回和已公布的一樣就不算修改')
# 排班表移到打卡管理、員工在「我的排班」看日曆式班表（2026-12-29 使用者要求）
_h = amy.get('/admin/hr/schedule').get_data(as_text=True)
check('/admin/hr/roster"' not in _h.split('<main')[0].split('id="roster"')[0], '工作人員的選單沒有排班表')
_r = amy.get(f'/admin/hr/roster?month={_ym}')
check(_r.status_code == 302 and '/admin/hr/schedule' in _r.headers['Location'] and 'who=all' in _r.headers['Location'] and _ym in _r.headers['Location'], '以前的排班表連結帶到我的排班的同一個月')
_h = fel.get('/admin/hr/roster').get_data(as_text=True); _side = _h[_h.index('打卡管理'):]
check('href="/admin/hr/roster">排班表' in _side and _h.count('href="/admin/hr/roster">排班表') == 1 and 'aria-label="員工選單"' not in _h, '管理者的排班表在打卡管理那一組')
_ros(fel, action='work', s_d_0='04:22', e_d_0='05:33', cells=_json.dumps([['amy', _ds[0]]]))
_c4 = app.test_request_context('/')
with _c4:
    _v = staff_hr.roster_view(_db, dict(username='felicity.e', role='admin', active=True, hr_admin=True), 'taipei', ['taipei'], int(_ym[:4]), int(_ym[5:]), public=True)
check(_v['pub']['readonly'] and not _v['pub']['manage'] and '04:22' not in str(_v['day_data']), '管理者在我的排班看到的是公布後的內容、只能看')
_h = amy.get(f'/admin/hr/schedule?month={_ym}').get_data(as_text=True)
check('05:11' in _h and '04:22' not in _h, '自己的日曆顯示公布後的班，看不到草稿')
_ros(fel, action='discard')
_nx = staff_hr._add_months(_date.fromisoformat(_ym + '-01'), 1).strftime('%Y-%m')
_h = amy.get(f'/admin/hr/schedule?month={_nx}').get_data(as_text=True)
check('月排班表尚未公布' in _h and 'rcal mine' not in _h.split('</style>')[-1], '自己的日曆：尚未公布的月份註明尚未公布、不顯示內容')
# 本月尚未公布時的首頁，與管理者的提醒
staff_hr.set_setting('roster_pub_base', '2000-01')
check('本月班表尚未公布' in amy.get('/admin/hr/').get_data(as_text=True) and '班表 尚未公布' in amy.get('/admin/').get_data(as_text=True), '打卡區首頁與後台首頁也不顯示尚未公布的班')
_h = fel.get('/admin/').get_data(as_text=True)
check('月排班表尚未公布' in _h and '月排班表尚未公布' not in amy.get('/admin/').get_data(as_text=True), '後台首頁提醒管理者公布')
staff_hr.set_setting('roster_pub_base', '9999-12')
_db.execute("UPDATE profiles SET campus = 'hsinchu' WHERE username = 'ro'"); _db.commit()
check(ro.get('/admin/hr/roster/export?campus=taipei').status_code == 403, '其他校區的人不能匯出台北校排班表')
check(ro.get('/admin/hr/roster').status_code == 403 and '/admin/hr/roster' not in ro.get('/admin/hr/schedule').get_data(as_text=True)
      and '"u": "amy"' not in ro.get('/admin/hr/schedule').get_data(as_text=True), '尚未開放的校區看不到排班表')
_h = ro.get('/admin/hr/schedule?month=2027-03').get_data(as_text=True)
check('class="rcal mine"' in _h and '全校區' not in _h and '尚未公布' not in _h and '2027 年 3 月' in _h, '其他校區的我的排班照舊是自己的月曆')
_db.execute("UPDATE profiles SET campus = 'taipei' WHERE username = 'ro'"); _db.commit(); _db.close()

# 打卡時的網路種類：只記錄、標示給管理者，不擋打卡（2026-12-10 使用者決定）
print('打卡網路標示')
_hn = {'X-CSRF': 'tok-amy', 'User-Agent': PHONE_UA}
j = _a2.post('/admin/hr/clock', json={'action': 'in', 'lat': TP[0], 'lng': TP[1], 'acc': 20, 'net': 'cellular'}, headers=_hn).get_json()
check(j['ok'], '用行動網路照樣可以上班打卡')
_pg = fel.get('/admin/hr/manage/live').get_data(as_text=True)
check('上班疑似行動網路' in _pg, '即時打卡狀態標示疑似行動網路')
j = _a2.post('/admin/hr/clock', json={'action': 'out', 'lat': TP[0], 'lng': TP[1], 'acc': 20, 'net': 'wifi'}, headers=_hn).get_json()
check(j['ok'], '下班打卡成功')
_db = staff_hr.conn(); _r = _db.execute("SELECT start_net, end_net FROM shifts WHERE username = 'amy' ORDER BY id DESC LIMIT 1").fetchone(); _db.close()
check(_r['start_net'] == 'cellular' and _r['end_net'] == 'wifi', '紀錄存下上下班的網路種類')
check(staff_hr.net_kind('<b>') == '' and staff_hr.net_kind(None) == '' and staff_hr.net_kind('ethernet') == 'wifi', '不認得的值一律當成無法判斷')
_pg = fel.get('/admin/hr/calendar?user=amy').get_data(as_text=True)
check('打卡網路' in _pg and '疑似行動網路' in _pg, '管理者在工時日曆看得到打卡網路')
check('打卡網路' not in amy.get('/admin/hr/calendar').get_data(as_text=True), '員工自己的日曆不顯示')

# 更改登入帳號：打卡區資料與管理者身分一併轉移，本人改以新帳號登入
print('更改登入帳號')
_db = staff_hr.conn(); _n0 = _db.execute("SELECT COUNT(*) FROM shifts WHERE username = 'amy'").fetchone()[0]; _db.close()
_boss = app.test_client()
with _boss.session_transaction() as _s:
    _o = admin.owner_of(admin._load_users()); _s['admin'] = admin._load_users()[_o]['version']; _s['admin_user'] = _o; _s['admin_at'] = time.time(); _s['admin_csrf'] = 'tok'
_r = _boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'rename_user', 'new_username': 'Amy@E'}, follow_redirects=True)
check('amy' in admin._load_users(), '格式不對的帳號擋下')
_r = _boss.post('/admin/staff/amy', data={'csrf': 'tok', 'action': 'rename_user', 'new_username': '  Amy   E. '}, follow_redirects=True)
_us = admin._load_users()
check('amy' not in _us and 'Amy E.' in _us, '登入帳號改成新的（可以有大寫、空格、句點）')
check(admin.find_username(_us, 'amy e.') == 'Amy E.' and admin.find_username(_us, ' AMY  E. ') == 'Amy E.' and admin.find_username(_us, 'amye.') is None, '登入時不分大小寫、空格多打也找得到')
_boss.post('/admin/staff/felicity.e', data={'csrf': 'tok', 'action': 'rename_user', 'new_username': 'amy e.'})
check('felicity.e' in admin._load_users(), '只差大小寫的帳號算重複')
_boss.post('/admin/staff/Amy E.', data={'csrf': 'tok', 'action': 'rename', 'name': '林小美'})
check(admin._load_users()['Amy E.']['name'] == '林小美' and _boss.get('/admin/hr/manage/people/Amy E.').status_code == 200, '有空格的帳號在後台各頁照常操作')
_db = staff_hr.conn()
check(_db.execute("SELECT COUNT(*) FROM shifts WHERE username = 'Amy E.'").fetchone()[0] == _n0 and _n0 > 0
      and _db.execute("SELECT COUNT(*) FROM profiles WHERE username = 'Amy E.'").fetchone()[0] == 1
      and not staff_hr.has_user_data('amy'), '打卡紀錄與員工資料轉到新帳號')
_db.close()
check(amy.get('/admin/hr/').status_code == 302, '本人要用新帳號重新登入')
if 'felicity.e' in _us and 'hr_admin' not in _us['felicity.e'] and _o != 'felicity.e':
    _boss.post('/admin/staff/felicity.e', data={'csrf': 'tok', 'action': 'rename_user', 'new_username': 'felicity-e'})
    _u2 = dict(admin._load_users()['felicity-e'], username='felicity-e')
    check(staff_hr.is_hr_admin(_u2), '預設的打卡區管理者換帳號後仍是管理者')


# 員工自己改班表直接生效（請假仍要審核）
print('員工自行修改班表')
staff_hr.SELF_SCHEDULE = True
_am = client_as('ro')
_day = (staff_hr.today_tw() + staff_hr.timedelta(days=3)).isoformat()
r = _am.post('/admin/hr/schedule', data={'csrf': 'tok-ro', 'kind': 'temp', 'day': _day, 'reason': '調課', 's_d_0': '10:00', 'e_d_0': '12:00'})
_db = staff_hr.conn()
_row = _db.execute("SELECT * FROM schedules WHERE username = 'ro' AND kind = 'temp' AND day = ? ORDER BY id DESC", (_day,)).fetchone()
check(_row and _row['status'] == 'approved' and _row['review_note'] == staff_hr.SELF_NOTE, '單日改班送出後直接生效')
_sd = staff_hr.schedule_for_day(_db, 'ro', staff_hr.date.fromisoformat(_day))
check(_sd and _sd['items'][0]['start'] == '10:00', '班表立即照新的時間')
_db.close()
_am.post('/admin/hr/schedule', data={'csrf': 'tok-ro', 'kind': 'temp', 'day': _day, 'leave_type': '事假', 'leave_hours': '4', 'reason': ''})
_db = staff_hr.conn()
_row = _db.execute("SELECT * FROM schedules WHERE username = 'ro' AND kind = 'temp' AND day = ? ORDER BY id DESC", (_day,)).fetchone()
check(_row and _row['status'] == 'pending' and _row['leave_type'] == '事假', '請假仍要管理者審核')
_db.close()

shutil.rmtree(tmp, ignore_errors=True)
print()
# 打卡頁有地圖、標出校區範圍與今天打卡的位置
print('打卡地圖')
staff_hr.shift_points([{'start_lat': 25.0, 'start_lng': 121.5, 'start_at': 1, 'start_dist': 10, 'end_lat': None, 'end_lng': None, 'end_at': None}])
_pts = staff_hr.shift_points([{'start_lat': 25.0, 'start_lng': 121.5, 'start_at': 1, 'start_dist': 10,
                               'end_lat': 25.001, 'end_lng': 121.5, 'end_at': 2, 'end_dist': 20}])
check([p['kind'] for p in _pts] == ['in', 'out'] and '離校區 10 公尺' in _pts[0]['label'], '打卡位置轉成地圖點（上班、下班）')
check(staff_hr.shift_points([{'start_lat': None, 'start_lng': None, 'start_at': 1, 'end_lat': None, 'end_lng': None, 'end_at': 2}]) == [],
      '管理者修正、沒有定位的紀錄不畫點')

print('全部通過' if not failures else f'有 {len(failures)} 項失敗：\n' + '\n'.join(failures))
sys.exit(1 if failures else 0)
