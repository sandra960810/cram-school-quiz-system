"""新增學號（業務專區，2026-12-28 使用者要求「在業務專區加一個新增學號的功能」）。

原本專員在 LINE 記事本自己往下編號、貼一行「D21311512029 吳○○ kor 189小時 momo 36100 現金313」，現在由系統編：
  D 213 115 12 029 ＝ 校區代號＋固定 213＋民國年＋月份＋本月第幾位學生
- 全區共用同一組流水號（A…029 之後是 D…030，不分校區），每個月從 001 重新開始
- 下一號＝這裡登記過的、學員與 AI學習系統帳號裡已經有的同月份學號，取最大的 +1（單獨跳太遠的當成打錯，不跟著跳）；第幾位也可以自己填（例如 LINE 上已先編到更後面）
- 作廢的號碼保留不再發給別人，可以復原
- 登記後自動進入線上協議書的建立表單，那位學生已選好；表單也可以從「選擇學員」挑其他尚未建立協議書的學號，姓名、校區、學號自動帶入；學生簽署後學號跟著進學員資料（agreements.py 原本的流程）
資料表 student_numbers 在 instance/classes.db（不進 git）。看得到哪些校區和線上協議書同一套規則（agreements.my_campuses）。
"""
import json
import re
from datetime import timedelta

from flask import abort, flash, redirect, render_template, request, url_for

import admin
import agreements as agr
import classes as cls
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


def ym_of(d):
    """2026-12-28 → 11512（民國年＋月份）。"""
    return f'{d.year - 1911:03d}{d.month:02d}'


def number(branch, ym, seq):
    return f'{LETTERS[cls.campus_of(branch)]}{FIXED}{ym}{seq:03d}'


def used(c, ym):
    """這個月已經用掉的流水號 → 用在哪裡。"""
    Student = cls._['Student']
    out = {}
    nos = [(r['student_no'], r['name']) for t in ('learners', 'legacy_learners')
           for r in c.execute(f'SELECT student_no, name FROM {t} WHERE student_no LIKE ?', (f'%{FIXED}{ym}%',))]
    nos += Student.query.filter(Student.student_no.like(f'%{FIXED}{ym}%')).with_entities(Student.student_no, Student.name).all()
    for no, name in nos:
        m = NO_RE.match((no or '').strip().upper())
        if m and m.group(1) == ym:
            out[int(m.group(2))] = f'{no} {name}'
    for r in c.execute('SELECT * FROM student_numbers WHERE ym=?', (ym,)):
        out[r['seq']] = f"{r['no']} {r['name']}" + ('（已作廢）' if r['status'] == 'void' else '')
    return out


def next_seq(c, ym):
    """下一號。學員資料裡單獨跳太遠的號碼（超過 JUMP，多半是打錯，例如編到 036 時有一筆 100）不跟著跳，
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
    return [dict(r, line=line_of(r)) for r in q("SELECT * FROM student_numbers WHERE status='ok' AND COALESCE(agr_id, 0) NOT IN "
                                               "(SELECT id FROM agreements WHERE COALESCE(deleted_at,'')='') ORDER BY ym DESC, seq DESC") if agr.branch_ok(r['branch'])]


def months():
    """可以登記的月份：上個月、本月、下個月。"""
    first = today().replace(day=1)
    return [(first - timedelta(days=1)).replace(day=1), first, (first + timedelta(days=32)).replace(day=1)]


def _form():
    """表單 → (欄位, 錯誤訊息)。"""
    fm = request.form
    t = lambda k, n: re.sub(r'\s+', ' ', fm.get(k, '')).strip()[:n]
    d = cls.pdate(fm.get('day'))
    v = dict(branch=t('branch', 40), name=t('name', 50), day=d.isoformat() if d else '', course=t('course', 60), hours=t('hours', 30),
             specialist=t('specialist', 50), note=t('note', 100))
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
    if v['branch'] not in {b['name'] for b in campus_branches()}:
        err = '請選擇校區'
    elif not v['name']:
        err = '請填寫學生姓名'
    elif not d:
        err = '請選擇日期'
    return v, err


def _add(v):
    """登記一筆 → (id, 錯誤訊息)。編號在寫入鎖裡決定，兩個人同時按也不會重號。"""
    d, raw = cls.pdate(v['day']), request.form.get('seq', '').strip()
    if d.replace(day=1) not in months():
        return 0, '日期僅可選擇上個月、本月或下個月'
    if raw and not (re.fullmatch(r'\d{1,3}', raw, re.ASCII) and int(raw)):
        return 0, '「本月第幾位」請填 1～999'
    ym = ym_of(d)
    with Tx() as c:
        taken = used(c, ym)
        n = next_seq(c, ym)
        if raw and raw != request.form.get('auto', ''):      # 自己填的號碼
            if int(raw) in taken:
                return 0, f'第 {int(raw):03d} 號已使用：{taken[int(raw)]}'
            n = int(raw)
        if n > 999:
            return 0, '本月號碼已用到 999，請自行填寫尚未使用的號碼'
        no = number(v['branch'], ym, n)
        rid = c.execute('INSERT INTO student_numbers (ym, seq, no, branch, name, day, course, hours, pays, specialist, note, created_at, created_by) '
                        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (ym, n, no, v['branch'], v['name'], v['day'], v['course'], v['hours'], v['pays'],
                                                             v['specialist'], v['note'], now_str(), who())).lastrowid
    admin.log_action('新增學號', f"{no} {v['name']}")
    return rid, ''


def _in_use(r):
    """學號已經帶到協議書或學員資料：不能再改校區（代號會變）。"""
    return bool(r['agr_id'] or q1('SELECT 1 FROM learners WHERE student_no=?', (r['no'],)))


def _edit(r, v):
    if v['branch'] != r['branch'] and _in_use(r):
        return '此學號已用於協議書或學員資料，無法變更校區'
    if ym_of(cls.pdate(v['day'])) != r['ym']:
        return '日期須與學號同一個月；要換月份請作廢後重新登記'
    v['no'] = number(v['branch'], r['ym'], r['seq'])
    with Tx() as c:
        c.execute(f"UPDATE student_numbers SET {', '.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), r['id']))
    admin.log_action('學號：修改', f"{r['no']} {r['name']}" + (f" → {v['no']} {v['name']}" if (v['no'], v['name']) != (r['no'], r['name']) else ''))
    return ''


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
        v, err = _form()
        if not err:
            if act == 'add':
                new, err = _add(v)
            else:
                err, new = _edit(r, v), r['id']
        if not err:
            if act == 'add':      # 2026-12-28 使用者要求「建立學員編號會自動連到合約書」
                flash(f"已新增學號 {get(new)['no']}，請接著建立協議書", 'ok')
                return redirect(url_for('cls.agreements', reg=new) + '#new')
            flash('已儲存', 'ok')
            return redirect(url_for('cls.student_numbers', month=get(new)['ym'], new=new))
        flash(err, 'warn')
        # 填錯時保留剛剛填的內容
        keep = dict(v, pays=[dict(m=m, amt=a) for m, a in zip(fm.getlist('pay_m'), fm.getlist('pay_a')) if a.strip()],
                    id=r['id'] if r else 0, no=r['no'] if r else '', seq=fm.get('seq', ''))
    if not keep:
        r = get(request.args.get('edit', type=int))
        if r and r['status'] != 'void' and admin.staff_can_write():
            keep = view(r)
    c = cls.conn()
    try:
        nexts = {ym_of(m): next_seq(c, ym_of(m)) for m in months()}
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
    return agr._nostore(render_template('classes/student_numbers.html', rows=rows, f=f, yms=yms, nexts=nexts, keep=keep, branches=bs, scope=mine, pays=PAYS,
                                        letters={b['name']: LETTERS[cls.campus_of(b['name'])] for b in bs}, fixed=FIXED, today=today().isoformat(),
                                        my_branch=just['branch'] if just else bs[0]['name'] if mine and bs else '',
                                        my_name=me.get('name') or me['username'],      # 不能叫 me：樣板底稿的 me 是整個帳號資料
                                        just=dict(view(just), agr=just['agr_id'] in agrs) if just else None))
