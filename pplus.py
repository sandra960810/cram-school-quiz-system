"""P+ 紀錄（業務專區，2026-12-29 使用者要求「加入一個P+紀錄 對象是已經是學員的學生」）。

和訪客建檔（visitors.py，還不是學員的人）並列：這裡只能選現有學員，姓名、學號、電話都讀學員資料，不另外填。
校區（同一天使用者要求「還要校區跟備註欄」）是這次洽談的校區，先帶入學員的校區、可以改，只影響這筆紀錄；空白（加欄位前的紀錄）＝照學員的校區。
資料表 pplus_records 在 instance/classes.db（不進 git）；誰看得到一律看學員的校區（agreements.my_campuses），和紀錄填的校區無關，
以前內湖校的學員每個校區都看得到。刪除只是標記 deleted_at。
"""
from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import admin
import agreements as agr
import classes as cls
import student_numbers as sn
from classes import Tx, now_str, q, q1, staff_only, today, who
from visitors import COURSES, LIST_MAX, NOTE_MAX, note_text

FIND_MAX = 20      # 搜尋學員一次列幾位

SCHEMA = """
CREATE TABLE IF NOT EXISTS pplus_records (id INTEGER PRIMARY KEY, day TEXT, learner_id INTEGER, courses TEXT DEFAULT '',
    specialist TEXT DEFAULT '', branch TEXT DEFAULT '', note TEXT DEFAULT '', created_at TEXT, created_by TEXT DEFAULT '', updated_at TEXT DEFAULT '', deleted_at TEXT DEFAULT '');
"""


def init_db(c):
    c.executescript(SCHEMA)
    have = {r[1] for r in c.execute('PRAGMA table_info(pplus_records)')}
    for k in ('branch', 'note'):
        if k not in have:
            c.execute(f"ALTER TABLE pplus_records ADD COLUMN {k} TEXT DEFAULT ''")


def campuses():
    """可以選的校區＝全部開班中的校區（跨校區洽談用）；選哪一個不影響誰看得到這筆紀錄。"""
    return [b['name'] for b in cls.branches() if cls.campus_of(b['name']) in sn.LETTERS]


def _full(branch):
    """學員資料的校區（可能是簡稱）→ 選單裡的校區名稱，對不到回空白。"""
    return next((b for b in campuses() if branch and cls.campus_of(b) == cls.campus_of(branch)), '')


def _ok(l):
    return agr.branch_ok(l['branch']) or admin.is_neihu(l['student_no'])


def _person(l):
    """學員 → 畫面用的資料；學員資料沒有電話時用登入帳號登記的電話。"""
    d = {k: l[k] or '' for k in ('name', 'student_no', 'phone', 'branch')}
    if not d['phone'].strip() and l['student_id']:
        st = cls._['db'].session.get(cls._['Student'], l['student_id'])
        d['phone'] = (st.phone if st else '') or ''
    return d


def learner(lid):
    """可以選的學員，沒有或看不到回 None。"""
    l = q1("SELECT * FROM learners WHERE id=? AND status<>'demo'", (lid or 0,))
    return l if l and _ok(l) else None


def records():
    """看得到的全部紀錄，新的在前；學員資料之後有修改時跟著更新。"""
    out = []
    for r in q(
        "SELECT l.name, l.student_no, l.phone, l.branch, l.student_id, p.id, p.day, p.learner_id, p.courses, p.specialist, p.branch AS at, p.note FROM pplus_records p JOIN learners l ON l.id=p.learner_id "
        "WHERE p.deleted_at='' ORDER BY p.day DESC, p.id DESC"):
        if _ok(r):
            p = _person(r)
            out.append(dict(r, **p, campus=_full(p['branch']), at=r['at'] or p['branch']))
    return out


def of_learner(lid):
    """後台學員頁「學員服務紀錄」用：這位學員的 P+ 紀錄（和清單同一份資料，不另外存），新的在前。學生端不能呼叫這裡。"""
    return [dict(r, at=r['branch'] or r['home'] or '') for r in q(
        "SELECT p.*, l.branch AS home FROM pplus_records p JOIN learners l ON l.id=p.learner_id WHERE p.learner_id=? AND p.deleted_at='' ORDER BY p.day DESC, p.id DESC", (lid,))]


def get(rid):
    r = q1("SELECT * FROM pplus_records WHERE id=? AND deleted_at=''", (rid or 0,))
    return r if r and learner(r['learner_id']) else None


def _hit(p, words):
    return all(w in f"{p['name']} {p['student_no']} {p['phone']}".lower() or (w.replace('-', '').isdigit() and w.replace('-', '') in p['phone'].replace('-', ''))
               for w in words)


@cls.bp.route('/admin/classes/pplus/find')
@staff_only
def pplus_find():
    """新增視窗搜尋學員：姓名、學號、電話，只列看得到的校區。"""
    words = request.args.get('q', '').strip().lower()[:50].split()
    out = []
    for l in q("SELECT * FROM learners WHERE status<>'demo' ORDER BY name, id") if words else []:
        if _ok(l):
            p = _person(l)
            if _hit(p, words):
                out.append(dict(p, id=l['id'], campus=_full(p['branch'])))
                if len(out) >= FIND_MAX:
                    break
    return agr._nostore(jsonify(out))


def _form():
    picked = request.form.getlist('courses')
    v = dict(courses='、'.join(x for x in COURSES if x in picked), specialist=sn._text('specialist', 50),
             branch=sn._text('branch', 40), note=note_text())
    return v, ('請勾選詢問的課程' if not v['courses'] else '請填寫服務專員' if not v['specialist'] else '請選擇校區' if v['branch'] not in campuses() else '')


@cls.bp.route('/admin/classes/pplus', methods=['GET', 'POST'])
@staff_only
def pplus():
    branches, keep = [b['name'] for b in sn.campus_branches()], None
    if request.method == 'POST':
        act = request.form.get('action')
        if act not in ('add', 'edit', 'delete'):
            abort(400)
        r = get(request.form.get('id', type=int)) if act != 'add' else None
        if act != 'add' and not r:
            abort(404)
        l = learner(r['learner_id'] if r else request.form.get('learner_id', type=int))
        if act == 'delete':
            with Tx() as c:
                c.execute('UPDATE pplus_records SET deleted_at=? WHERE id=?', (now_str(), r['id']))
            admin.log_action('P+ 紀錄：刪除', l['name'])
            flash(f"已刪除 {l['name']} 的紀錄", 'ok')
            return redirect(url_for('cls.pplus'))
        v, err = _form()
        if not l:
            err = '請先搜尋並選擇學員'
        if not err:
            with Tx() as c:
                if r:
                    c.execute(f"UPDATE pplus_records SET {', '.join(k + '=?' for k in v)}, updated_at=? WHERE id=?", (*v.values(), now_str(), r['id']))
                elif c.execute("SELECT 1 FROM pplus_records WHERE day=? AND learner_id=? AND courses=? AND branch=? AND note=? AND deleted_at=''",
                               (today().isoformat(), l['id'], v['courses'], v['branch'], v['note'])).fetchone():
                    err = f"{l['name']} 今日已有相同的紀錄"      # 連按兩次不會多一筆
                else:
                    row = dict(v, day=today().isoformat(), learner_id=l['id'], created_at=now_str(), created_by=who())
                    c.execute(f"INSERT INTO pplus_records ({', '.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
        if not err:
            admin.log_action('P+ 紀錄：' + ('修改' if r else '新增'), l['name'])
            flash('已儲存' if r else f"已新增 {l['name']} 的紀錄", 'ok')
            return redirect(url_for('cls.pplus'))
        keep = dict(v, id=r['id'] if r else 0, err=err, learner=dict(_person(l), id=l['id']) if l else None)
    f = {k: request.args.get(k, '').strip()[:50] for k in ('q', 'course', 'specialist', 'branch')}
    mine, words = records(), f['q'].lower().split()
    rows = [r for r in mine if (not f['course'] or f['course'] in r['courses'].split('、')) and (not f['specialist'] or r['specialist'] == f['specialist'])
            and (not f['branch'] or cls.campus_of(r['at']) == cls.campus_of(f['branch'])) and _hit(r, words)]
    return agr._nostore(render_template('classes/pplus.html', rows=rows[:LIST_MAX], total=len(rows), limit=LIST_MAX, f=f, keep=keep, branches=branches, campuses=campuses(), note_max=NOTE_MAX, courses=COURSES,
                                        specialists=sorted({r['specialist'] for r in mine})))
