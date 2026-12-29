"""新增學號（業務專區，2026-12-28 使用者要求「在業務專區加一個新增學號的功能」）。

  D 213 115 12 029 ＝ 校區代號＋固定 213＋民國年＋月份＋本月第幾位學生
- **學號由專員自己填**（2026-12-29 使用者要求「學號讓專員自己填」，取代原本由系統往下編）：只檢查格式、校區代號、年月和日期相符、沒有重複；
  頁面提示這個月目前編到第幾號。全區共用同一組流水號，作廢的號碼保留不再使用，可以復原
- **這一頁先填學員、班別、費用資料，按「新增並建立協議書」直接帶入協議書**（同一天使用者要求「在這個介面先設定填多一點資料 可以直接帶到協議書裡面」）：
  values_for 依空格名稱帶入，班別、期間、堂數走協議書頁「帶入協議書」同一套（agreements._plan_action）。也可以只新增學號，之後再建立
資料表 student_numbers 在 instance/classes.db（不進 git）；聯絡資料等加密存在 info。看得到哪些校區和線上協議書同一套規則（agreements.my_campuses）。
"""
import json
import re
import unicodedata
from datetime import timedelta

from flask import abort, flash, redirect, render_template, request, url_for

import admin
import agreement_plan as ap
import agreements as agr
import classes as cls
import staff_hr
from classes import Tx, now_str, q, q1, staff_only, today, who

FIXED = '213'
LETTERS = {'台北': 'A', '內湖': 'B', '桃園': 'C', '中壢': 'D', '新竹': 'E', '南崁': 'G'}      # 使用者指定；B 是以前的內湖校
FLOOR = {'11512': 38}      # LINE 記事本已編到的號碼（使用者 2026-12-28 截圖：12 月到 038，「學號應該要從39開始」），從下一號接著編
JUMP = 30
PAYS = ('現金', '轉帳', '刷卡', 'momo', '銀行分期')
NO_RE = re.compile(r'^[A-Z]?' + FIXED + r'(\d{3}(?:0[1-9]|1[0-2]))(\d{3})$')

SCHEMA = """
CREATE TABLE IF NOT EXISTS student_numbers (id INTEGER PRIMARY KEY, ym TEXT, seq INTEGER, no TEXT, branch TEXT, name TEXT, day TEXT,
    course TEXT DEFAULT '', hours TEXT DEFAULT '', pays TEXT DEFAULT '[]', specialist TEXT DEFAULT '', note TEXT DEFAULT '',
    status TEXT DEFAULT 'ok', agr_id INTEGER, created_at TEXT, created_by TEXT DEFAULT '', UNIQUE (ym, seq));
"""


# 學員資料、課程欄位：（欄位, 顯示名稱, 協議書的空格名稱, 長度）
PERSON = (('company', '公司／學校', '公司/學校', 60), ('jobtitle', '職稱／科系', '職稱/科系', 60), ('grade', '年級', '年級', 20), ('address', '地址', '地址', 120),
          ('parent', '家長姓名', '家長姓名', 50), ('parent_tel', '家長電話', '家長電話', 30))
COURSE = (('score', '保證分數', '保證分數', 20), ('cloud', '雲端課堂數', '雲端課堂數', 4), ('gift', '贈送課程內容', '贈送課程內容', 60),
          ('gift_n', '贈送課程堂數', '贈送課程堂數', 4))
MONEY = (('receipt', '收據編號', '收據編號', 40), ('inst_n', '分期期數', '分期期數', 3), ('inst_pay', '月付金', '分期月付金', 9))
NUMS = ('cloud', 'gift_n', 'inst_n', 'inst_pay')      # 只能填數字
INSTAL = {'momo': 'MOMO分期', '銀行分期': '銀行分期'}


def init_db(c):
    c.executescript(SCHEMA)
    if 'info' not in {r[1] for r in c.execute('PRAGMA table_info(student_numbers)')}:
        c.execute("ALTER TABLE student_numbers ADD COLUMN info TEXT DEFAULT ''")


def info_of(r):
    """這一筆另外填的學員、課程、費用資料（加密存放）。"""
    try:
        return json.loads(staff_hr.dec(r['info'])) if r['info'] else {}
    except ValueError:
        return {}


def values_for(fields, r):
    """新增學號時填的資料 → 協議書的填寫內容 {空格代號: 內容}。各校區範本的名稱後面可能多「（甲方）」「（契約）」，視為同一項；同一項資料（data-key）的每一格都帶。"""
    x, pays, put = info_of(r), json.loads(r['pays'] or '[]'), {}
    put.update({label: x[k] for k, _, label, _ in PERSON + COURSE + MONEY if x.get(k)})
    total = lambda *ms: sum(p['amt'] for p in pays if p['m'] in ms)
    for m, label in (('現金', '現金'), ('刷卡', '刷卡'), ('轉帳', '轉帳')):
        if total(m):
            put.update({label: '1', label + '金額': str(total(m))})
    loan, ways = total(*INSTAL), [m for m in INSTAL if total(m)]
    if loan:
        put.update({'銀行分期': '1', '分期方式': INSTAL[ways[0]], '分期繳納': '1', '分期總金額': str(loan)})
        if ways == ['momo']:
            put['貸款機構名稱'] = 'MOMO'
        n = int(x.get('inst_n') or 0)
        if n and not x.get('inst_pay') and loan % n == 0:
            put['分期月付金'] = str(loan // n)
    elif pays:
        put['一次全部繳納'] = '1'
    if pays:
        put['完成註冊金額'] = put['繳費總金額'] = str(total(*PAYS))
    plain = lambda s: re.sub(r'（(甲方|契約)）$', '', s)
    alias = {'分期幾期': '分期期數', '月付金': '分期月付金'}
    get = lambda f: put.get(plain(f['label'])) or put.get(alias.get(plain(f['label']), ''))
    keys = {f['key']: get(f) for f in fields if f['key'] and get(f)}
    out = {}
    for f in fields:
        v = get(f) or keys.get(f['key'] or None)
        if v and f['t'] in ('text', 'area', 'check'):
            out[f['id']] = v
    return out


def ym_of(d):
    """2026-12-28 → 11512（民國年＋月份）。"""
    return f'{d.year - 1911:03d}{d.month:02d}'


def number(branch, ym, seq):
    return f'{LETTERS[cls.campus_of(branch)]}{FIXED}{ym}{seq:03d}'


def used(c, ym, skip=0):
    """這個月已經用掉的流水號 → 用在哪裡（skip＝不看正在修改的這一筆）。"""
    Student = cls._['Student']
    out = {}
    nos = [(r['student_no'], r['name']) for t in ('learners', 'legacy_learners')
           for r in c.execute(f'SELECT student_no, name FROM {t} WHERE student_no LIKE ?', (f'%{FIXED}{ym}%',))]
    nos += Student.query.filter(Student.student_no.like(f'%{FIXED}{ym}%')).with_entities(Student.student_no, Student.name).all()
    for no, name in nos:
        m = NO_RE.match((no or '').strip().upper())
        if m and m.group(1) == ym:
            out[int(m.group(2))] = f'{no} {name}'
    for r in c.execute('SELECT * FROM student_numbers WHERE ym=? AND id<>?', (ym, skip)):
        out[r['seq']] = f"{r['no']} {r['name']}" + ('（已作廢）' if r['status'] == 'void' else '')
    return out


def next_seq(c, ym):
    """下一號（頁面提示「目前編到」用）。學員資料裡單獨跳太遠的號碼（超過 JUMP，多半是打錯，例如編到 036 時有一筆 100）不跟著跳，
    但輪到時會避開；在這裡登記的（含自己填的）一定接著編。"""
    taken = used(c, ym)
    n = max([FLOOR.get(ym, 0)] + [r['seq'] for r in c.execute('SELECT seq FROM student_numbers WHERE ym=?', (ym,))])
    for x in sorted(taken):
        if n < x <= n + JUMP:
            n = x
    n += 1
    while n in taken:
        n += 1
    return n


def line_of(r):
    """貼到 LINE 記事本的那一行，格式照使用者給的例子。"""
    pays = ' '.join(f"{p['m']}{' ' if p['m'].isascii() else ''}{p['amt']}" for p in json.loads(r['pays'] or '[]'))
    return ' '.join(x for x in (r['no'], r['name'], r['course'], r['hours'], pays, r['note']) if x)


def view(r, linked=()):
    d = dict(r, pays=json.loads(r['pays'] or '[]'), line=line_of(r), linked=r['no'] in linked)
    d['total'] = sum(p['amt'] for p in d['pays'])
    return d


def campus_branches():
    return [b for b in cls.branches() if cls.campus_of(b['name']) in LETTERS and agr.branch_ok(b['name'])]


def get(rid):
    """看得到的一筆，沒有回 None。"""
    r = q1('SELECT * FROM student_numbers WHERE id=?', (rid or 0,))
    return r if r and agr.branch_ok(r['branch']) else None


def pickable():
    """協議書「選擇學員」的清單：看得到的、沒作廢、還沒有協議書的學號（協議書刪除後會再出現），新的在前。"""
    return [dict(r, line=line_of(r), known=info_of(r)) for r in q("SELECT * FROM student_numbers WHERE status='ok' AND COALESCE(agr_id, 0) NOT IN "
                                               "(SELECT id FROM agreements WHERE COALESCE(deleted_at,'')='') ORDER BY ym DESC, seq DESC") if agr.branch_ok(r['branch'])]


def months():
    """頁面提示「目前編到」的月份：上個月、本月、下個月。"""
    first = today().replace(day=1)
    return [(first - timedelta(days=1)).replace(day=1), first, (first + timedelta(days=32)).replace(day=1)]


def _text(k, n):
    return re.sub(r'\s+', ' ', request.form.get(k, '')).strip()[:n]


def _plan_form(x):
    """班別、期間、堂數（欄位名稱和協議書頁的「方案」相同）→ 錯誤訊息；內容寫進 x['plan']。"""
    pid = _text('plan_id', 9)
    if not pid:
        return ''
    p = q1('SELECT * FROM plans WHERE id=? AND active=1', (int(pid) if pid.isdecimal() else 0,))
    if not p:
        return '請重新選擇班別'
    names = ap.plan_langs().get(p['id'], {})
    plan = dict(plan_id=str(p['id']))
    x['plan'] = plan
    for g in names or ('',):
        k = f'_{g}' if g else ''
        raw = [_text(f'{a}{k}', 10) for a in ('start', 'end')]
        d1, d2 = map(cls.pdate, raw)
        n = _text(f'lessons{k}', 10)
        plan.update({f'start{k}': raw[0], f'end{k}': raw[1], f'lessons{k}': n})
        if not d1:
            return f'請填寫{g}開始日'
        if raw[1] and (not d2 or d2 < d1):
            return f'{g}結束日不能早於開始日'
        if n and not re.fullmatch(r'\d{1,4}', n, re.ASCII):
            return '堂數請填寫數字'
    return ''


def _form():
    """表單 → (欄位, 另外填的資料, 錯誤訊息)。"""
    fm = request.form
    d = cls.pdate(fm.get('day'))
    v = dict(no=re.sub(r'\s', '', unicodedata.normalize('NFKC', fm.get('no', ''))).upper()[:20], branch=_text('branch', 40), name=_text('name', 50),
             day=d.isoformat() if d else '', course=_text('course', 60), hours=_text('hours', 30), specialist=_text('specialist', 50), note=_text('note', 100))
    pays, err = [], ''
    for m, a in zip(fm.getlist('pay_m'), fm.getlist('pay_a')):
        a = re.sub(r'[,\s元$]', '', a)
        if not a:
            continue
        if not re.fullmatch(r'\d{1,8}', a, re.ASCII) or m not in PAYS:
            err = '付款金額請填數字'
            continue
        if int(a):
            pays.append(dict(m=m, amt=int(a)))
    v['pays'] = json.dumps(pays, ensure_ascii=False)
    x = dict(phone=_text('phone', 30), email=_text('email', 120).lower())
    for k, label, _, n in PERSON + COURSE + MONEY:
        x[k] = _text(k, n + 4)
        if k in NUMS:
            x[k] = re.sub(r'[,\s元$]', '', x[k])
            if x[k] and not re.fullmatch(r'\d{1,%d}' % n, x[k], re.ASCII):
                err = err or f'「{label}」請填數字'
        x[k] = x[k][:n]
    if x['email'] and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', x['email']):
        err = err or '電子郵件格式不正確'
    err = err or _plan_form(x)
    m = NO_RE.match(v['no'])
    if v['branch'] not in {b['name'] for b in campus_branches()}:
        err = '請選擇校區'
    elif not v['name']:
        err = '請填寫學生姓名'
    elif not d:
        err = '請選擇日期'
    elif not m or not v['no'][0].isalpha() or m.group(2) == '000':
        err = '學號格式不正確，請確認校區代號、213、年月與三位數號碼，例如 ' + number(v['branch'], ym_of(d), 29)
    elif v['no'][0] != LETTERS[cls.campus_of(v['branch'])]:
        err = f"學號開頭與校區不符，{v['branch']}為 {LETTERS[cls.campus_of(v['branch'])]}"
    elif m.group(1) != ym_of(d):
        err = f"學號的年月（{int(m.group(1)[:3])} 年 {int(m.group(1)[3:])} 月）與日期不同"
    if x.get('plan') and not v['course']:      # LINE 那一行沒有另外寫簡稱時用班別名稱
        p = q1('SELECT name FROM plans WHERE id=?', (x['plan']['plan_id'],))
        v['course'] = p['name'][:60] if p else ''
    return v, {k: y for k, y in x.items() if y}, err


def _split(no):
    m = NO_RE.match(no)
    return m.group(1), int(m.group(2))


def _add(v, x):
    """登記一筆 → (id, 錯誤訊息)。在寫入鎖裡檢查重複，兩個人同時按也不會重號。"""
    ym, n = _split(v['no'])
    with Tx() as c:
        taken = used(c, ym)
        if n in taken:
            return 0, f'第 {n:03d} 號已使用：{taken[n]}'
        row = dict(v, ym=ym, seq=n, info=agr.pack(x) if x else '', created_at=now_str(), created_by=who())
        rid = c.execute(f"INSERT INTO student_numbers ({', '.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid
    admin.log_action('新增學號', f"{v['no']} {v['name']}")
    return rid, ''


def live_agreement(r):
    return q1("SELECT * FROM agreements WHERE id=? AND COALESCE(deleted_at,'')=''", (r['agr_id'],)) if r['agr_id'] else None


def _edit(r, v, x):
    a = live_agreement(r)
    if v['no'] != r['no']:
        if q1('SELECT 1 FROM learners WHERE student_no=?', (r['no'],)):
            return '此學號已用於學員資料，無法變更'
        if a and a['status'] != 'open':
            return '協議書已簽署，無法變更學號'
    if v['branch'] != r['branch'] and a:
        return '此學號已建立協議書，無法變更校區'
    ym, n = _split(v['no'])
    row = dict(v, ym=ym, seq=n)
    if not a:      # 已建立協議書的，其他資料在協議書上修改
        row['info'] = agr.pack(x) if x else ''
    with Tx() as c:
        taken = used(c, ym, r['id'])
        if n in taken:
            return f'第 {n:03d} 號已使用：{taken[n]}'
        if a and v['no'] != r['no']:      # 尚未簽署的協議書一起改
            a = c.execute('SELECT * FROM agreements WHERE id=?', (a['id'],)).fetchone()
            if a['status'] != 'open':
                return '協議書已簽署，無法變更學號'
            d = agr.data_of(a)
            for f in agr.fields_of(a['body']):
                if f['key'] == 'student_no' and d.get('v', {}).get(f['id']) == r['no']:
                    d['v'][f['id']] = v['no']
            c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (agr.pack(d), a['id']))
        c.execute(f"UPDATE student_numbers SET {', '.join(k + '=?' for k in row)} WHERE id=?", (*row.values(), r['id']))
    admin.log_action('學號：修改', f"{r['no']} {r['name']}" + (f" → {v['no']} {v['name']}" if (v['no'], v['name']) != (r['no'], r['name']) else ''))
    return ''


def _agreement(r):
    """依這一筆建立協議書並帶入資料 → 協議書 id；範本照校區（沒有專用的用不限校區那一份），沒有可用範本回 0。"""
    ts, campus = q('SELECT * FROM agr_templates WHERE active=1 ORDER BY id'), cls.campus_of(r['branch'])
    t = next((t for t in ts if t['campus'] == campus), None) or next((t for t in ts if not t['campus']), None)
    if not t:
        return 0
    x = info_of(r)
    return agr.new_agreement(t, r['branch'], dict(name=r['name'], phone=x.get('phone', ''), email=x.get('email', ''), student_no=r['no']), reg=r)


@cls.bp.route('/admin/classes/student-numbers', methods=['GET', 'POST'])
@staff_only
def student_numbers():
    fm, err, keep, new = request.form, '', None, 0
    if request.method == 'POST':
        act = fm.get('action')
        r = get(fm.get('id', type=int)) if act != 'add' else None
        if act != 'add' and not r:
            abort(404)
        if act in ('void', 'restore'):
            with Tx() as c:
                c.execute('UPDATE student_numbers SET status=? WHERE id=?', ('void' if act == 'void' else 'ok', r['id']))
            admin.log_action('學號：' + ('作廢' if act == 'void' else '復原'), f"{r['no']} {r['name']}")
            flash(f"{r['no']} 已" + ('作廢，號碼保留不再使用' if act == 'void' else '復原'), 'ok')
            return redirect(url_for('cls.student_numbers', month=r['ym']))
        if act not in ('add', 'edit'):
            abort(400)
        v, x, err = _form()
        if not err:
            if act == 'add':
                new, err = _add(v, x)
            else:
                err, new = _edit(r, v, x), r['id']
        if not err:
            if act == 'add' and fm.get('then') != 'stop':      # 2026-12-28 使用者要求「建立學員編號會自動連到合約書」
                aid = _agreement(get(new))
                flash(f"已新增學號 {v['no']}" + ('，資料已帶入協議書，請核對後複製連結給學生' if aid else '，請接著建立協議書'), 'ok')
                return redirect(url_for('cls.agreement', aid=aid, reg=1) if aid else url_for('cls.agreements', reg=new) + '#new')
            flash('已儲存', 'ok')
            return redirect(url_for('cls.student_numbers', month=get(new)['ym'], new=new))
        flash(err, 'warn')
        # 填錯時保留剛剛填的內容
        keep = dict(v, pays=[dict(m=m, amt=a) for m, a in zip(fm.getlist('pay_m'), fm.getlist('pay_a')) if a.strip()],
                    id=r['id'] if r else 0, old=r['no'] if r else '', agr=bool(r and live_agreement(r)), info=x)
    if not keep:
        r = get(request.args.get('edit', type=int))
        if r and r['status'] != 'void' and admin.staff_can_write():
            keep = dict(view(r), old=r['no'], info=info_of(r), agr=bool(live_agreement(r)))
    c = cls.conn()
    try:
        last = {ym_of(m): next_seq(c, ym_of(m)) - 1 for m in months()}
    finally:
        c.close()
    rows = [r for r in q('SELECT * FROM student_numbers ORDER BY ym DESC, seq DESC') if agr.branch_ok(r['branch'])]
    yms = sorted({r['ym'] for r in rows} | {ym_of(today())}, reverse=True)
    f = {k: request.args.get(k, '').strip()[:50] for k in ('month', 'branch', 'q')}
    if f['month'] not in yms and f['month'] != 'all':
        f['month'] = ym_of(today())
    kw = f['q'].lower()
    rows = [r for r in rows if (f['month'] == 'all' or r['ym'] == f['month']) and (not f['branch'] or r['branch'] == f['branch'])
            and (not kw or kw in f"{line_of(r)} {r['specialist']}".lower())]
    linked = {x['student_no'] for x in q("SELECT student_no FROM learners WHERE student_no<>''")}
    agrs = {x['id'] for x in q("SELECT id FROM agreements WHERE COALESCE(deleted_at,'')=''")}
    rows = [dict(view(r, linked), agr=r['agr_id'] in agrs) for r in rows]
    just = get(request.args.get('new', type=int))
    mine = agr.my_campuses()
    bs = campus_branches()
    me = admin.current_user()
    return agr._nostore(render_template('classes/student_numbers.html', rows=rows, f=f, yms=yms, last=last, keep=keep, branches=bs, scope=mine, pays=PAYS,
                                        letters={b['name']: LETTERS[cls.campus_of(b['name'])] for b in bs}, person=PERSON, course=COURSE, money=MONEY, nums=NUMS, today=today().isoformat(), dual=ap.plan_langs(), groups=cls.SUBJECT_GROUP_ORDER,
                                        plans=q('SELECT * FROM plans WHERE active=1 ORDER BY name'),
                                        my_branch=just['branch'] if just else bs[0]['name'] if mine and bs else '',
                                        my_name=me.get('name') or me['username'],      # 不能叫 me：樣板底稿的 me 是整個帳號資料
                                        just=dict(view(just), agr=just['agr_id'] in agrs) if just else None))
