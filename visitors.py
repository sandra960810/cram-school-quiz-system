"""訪客建檔（業務專區，2026-12-29 使用者要求「業務專區加入一個訪客建檔 姓名電話 詢問的課程 服務專員」）。

現場或來電詢問的訪客，由工作人員建檔；和官網訪客自己填的「官網諮詢名單」（school_site.py，leads.db）是分開的兩份。
資料表 visitors 在 instance/classes.db（不進 git）；看得到哪些校區和線上協議書同一套規則（agreements.my_campuses）。
刪除只是標記 deleted_at，不會真的移除。
"""
import re

from flask import abort, flash, redirect, render_template, request, url_for

import admin
import agreements as agr
import classes as cls
import school_site
import staff_hr
import student_numbers as sn
from classes import Tx, now_str, q, q1, staff_only, today, who

OTHER = '其他／尚未確定'
COURSES = [c['name'] for c in school_site.COURSES] + [OTHER]
LIST_MAX = 300      # 一次最多列幾筆，更早的用搜尋找
NOTE_MAX = 500      # 備註最多幾個字（P+ 紀錄共用）

SCHEMA = """
CREATE TABLE IF NOT EXISTS visitors (id INTEGER PRIMARY KEY, day TEXT, branch TEXT, name TEXT, phone TEXT, courses TEXT DEFAULT '',
    specialist TEXT DEFAULT '', note TEXT DEFAULT '', created_at TEXT, created_by TEXT DEFAULT '', updated_at TEXT DEFAULT '', deleted_at TEXT DEFAULT '');
"""


def init_db(c):
    c.executescript(SCHEMA)
    if 'note' not in {r[1] for r in c.execute('PRAGMA table_info(visitors)')}:
        c.execute("ALTER TABLE visitors ADD COLUMN note TEXT DEFAULT ''")


def note_text():
    return request.form.get('note', '').replace('\r\n', '\n').strip()[:NOTE_MAX]


def my_branch(branches):
    """新增時預設的校區：只有一個就是它，其次帳號申請時或打卡區建檔的任職校區，都沒有就請他選。"""
    me = admin.current_user()
    mine = [cls.campus_of(me.get('campus'))] + staff_hr.work_campuses(me['username'])
    return branches[0] if len(branches) == 1 else next((b for x in mine for b in branches if x and cls.campus_of(b) == x), '')


def get(vid):
    """看得到的一筆，沒有回 None。"""
    r = q1("SELECT * FROM visitors WHERE id=? AND deleted_at=''", (vid or 0,))
    return r if r and agr.branch_ok(r['branch']) else None


def _form(branches):
    """表單 → (欄位, 錯誤訊息)。只有一個校區的人不用選，直接帶入。"""
    picked = request.form.getlist('courses')
    v = dict(name=sn._text('name', 50), phone=re.sub(r'[\s\-()（）]', '', sn._text('phone', 30)),
             courses='、'.join(x for x in COURSES if x in picked), specialist=sn._text('specialist', 50),
             branch=branches[0] if len(branches) == 1 else sn._text('branch', 40), note=note_text())
    err = ''
    if v['branch'] not in branches:
        err = '請選擇校區'
    elif not v['name']:
        err = '請填寫姓名'
    elif not school_site.PHONE_RE.match(v['phone']):
        err = '電話格式不正確，例如 0912345678 或 0223456789'
    elif not v['courses']:
        err = '請勾選詢問的課程'
    elif not v['specialist']:
        err = '請填寫服務專員'
    return v, err


@cls.bp.route('/admin/classes/visitors', methods=['GET', 'POST'])
@staff_only
def visitors():
    branches, keep = [b['name'] for b in sn.campus_branches()], None
    if request.method == 'POST':
        act = request.form.get('action')
        if act not in ('add', 'edit', 'delete'):
            abort(400)
        r = get(request.form.get('id', type=int)) if act != 'add' else None
        if act != 'add' and not r:
            abort(404)
        if act == 'delete':
            with Tx() as c:
                c.execute('UPDATE visitors SET deleted_at=? WHERE id=?', (now_str(), r['id']))
            admin.log_action('訪客建檔：刪除', r['name'])
            flash(f"已刪除 {r['name']}", 'ok')
            return redirect(url_for('cls.visitors'))
        v, err = _form(branches)
        if not err:
            with Tx() as c:
                if act == 'edit':
                    c.execute(f"UPDATE visitors SET {', '.join(k + '=?' for k in v)}, updated_at=? WHERE id=?", (*v.values(), now_str(), r['id']))
                elif c.execute("SELECT 1 FROM visitors WHERE day=? AND name=? AND phone=? AND deleted_at=''", (today().isoformat(), v['name'], v['phone'])).fetchone():
                    err = f"{v['name']} 今日已建檔"      # 連按兩次不會多一筆
                else:
                    row = dict(v, day=today().isoformat(), created_at=now_str(), created_by=who())
                    c.execute(f"INSERT INTO visitors ({', '.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
        if not err:
            admin.log_action('訪客建檔：' + ('修改' if r else '新增'), v['name'])
            flash('已儲存' if r else f"已建檔 {v['name']}", 'ok')
            return redirect(url_for('cls.visitors'))
        keep = dict(v, id=r['id'] if r else 0, err=err)      # 填錯時視窗再打開，保留剛剛填的內容
    f = {k: request.args.get(k, '').strip()[:50] for k in ('q', 'course', 'specialist', 'branch')}
    mine = [r for r in q("SELECT * FROM visitors WHERE deleted_at='' ORDER BY day DESC, id DESC") if agr.branch_ok(r['branch'])]
    words = f['q'].lower().split()
    rows = [r for r in mine if (not f['course'] or f['course'] in r['courses'].split('、')) and (not f['specialist'] or r['specialist'] == f['specialist'])
            and (not f['branch'] or r['branch'] == f['branch']) and all(w in f"{r['name']} {r['phone']}".lower() or w.replace('-', '') in r['phone'] for w in words)]
    me = admin.current_user()
    return agr._nostore(render_template('classes/visitors.html', rows=rows[:LIST_MAX], total=len(rows), limit=LIST_MAX, f=f, keep=keep, branches=branches, my_branch=my_branch(branches), note_max=NOTE_MAX, courses=COURSES,
                                        specialists=sorted({r['specialist'] for r in mine}),
                                        staff=sorted({u.get('name') or k for k, u in staff_hr.staff_accounts().items()}),
                                        my_name=me.get('name') or me['username']))
