"""優惠活動（業務專區，2026-12-31 使用者給週年慶優惠 PDF，要求「優化排版 然後加入業務專區 變成可更改內文」）。

給專員報價用的內部優惠表：一個活動一頁，分成幾個區塊（標題＋內文），管理者直接在畫面上修改。
**活動內容（折扣、金額）是內部資料，PDF 標明禁止外傳；這個 repo 是公開的，內容只存 instance/classes.db，不要寫進程式、測試或 PR。**
第一次放內容用 tools/import_promo.py（標準輸入讀 JSON）。工作人員、唯讀人員只能看；每次儲存前的版本留在 promo_history，可以還原。
"""
import html as htmllib
import json
from html.parser import HTMLParser

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import admin
import agreements as agr
import classes as cls
from classes import Tx, now_str, q, q1, staff_only, who

SECS_MAX, HTML_MAX, KEEP = 40, 20000, 50      # 一頁幾個區塊、一個區塊幾個字元、留幾個舊版本
TAGS = {'p', 'b', 'i', 'ul', 'li', 'table', 'thead', 'tbody', 'tr', 'th', 'td'}      # i＝紅字
SAME = {'div': 'p', 'strong': 'b', 'em': 'i', 'ol': 'ul'}
DROP = {'script', 'style', 'title', 'template', 'textarea', 'select', 'iframe', 'object', 'svg', 'math', 'noscript'}

SCHEMA = """
CREATE TABLE IF NOT EXISTS promos (id INTEGER PRIMARY KEY, title TEXT, period TEXT DEFAULT '', note TEXT DEFAULT '', secs TEXT DEFAULT '[]',
    rev INTEGER DEFAULT 1, created_at TEXT, updated_at TEXT, updated_by TEXT DEFAULT '', deleted_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS promo_history (id INTEGER PRIMARY KEY, promo_id INTEGER, title TEXT, period TEXT, note TEXT, secs TEXT, updated_at TEXT, updated_by TEXT);
"""
FIELDS = ('title', 'period', 'note', 'secs')


def init_db(c):
    c.executescript(SCHEMA)


class _Cleaner(HTMLParser):
    """只留 TAGS，屬性一律拿掉；標籤一定成對。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.skip = [], [], []

    def handle_starttag(self, tag, attrs):
        tag = SAME.get(tag, tag)
        if self.skip:
            if tag == self.skip[0]:
                self.skip.append(tag)
        elif tag in DROP:
            self.skip.append(tag)
        elif tag == 'br':
            self.out.append('<br>')
        elif tag in TAGS:
            self.out.append(f'<{tag}>')
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag == 'br':
            self.out.append('<br>')

    def handle_endtag(self, tag):
        tag = SAME.get(tag, tag)
        if self.skip:
            if tag == self.skip[0]:
                self.skip.pop()
        elif tag in self.stack:
            while True:
                t = self.stack.pop()
                self.out.append(f'</{t}>')
                if t == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(htmllib.escape(data, quote=False))


def clean(body):
    p = _Cleaner()
    p.feed(body or '')
    p.close()
    return ''.join(p.out) + ''.join(f'</{t}>' for t in reversed(p.stack))


def tidy(d):
    """畫面或匯入送來的內容 → (欄位, 錯誤訊息)。"""
    if not isinstance(d, dict) or not isinstance(d.get('secs'), list):
        return {}, '內容格式不正確'
    line = lambda x, n: ' '.join(str(x or '').split())[:n]
    v = dict(title=line(d.get('title'), 60), period=line(d.get('period'), 60), note=line(d.get('note'), 120))
    secs = []
    for s in d['secs']:
        s = s if isinstance(s, dict) else {}
        t, h = line(s.get('t'), 60), clean(str(s.get('h') or ''))
        if len(h) > HTML_MAX:
            return {}, f'「{t}」內容過長'
        if t or h:
            secs.append(dict(t=t, h=h))
    if not v['title']:
        return {}, '請填寫活動名稱'
    if len(secs) > SECS_MAX:
        return {}, f'最多 {SECS_MAX} 個區塊'
    return dict(v, secs=json.dumps(secs, ensure_ascii=False)), ''


def add(c, v, by):
    now = now_str()
    return c.execute('INSERT INTO promos (title, period, note, secs, created_at, updated_at, updated_by) VALUES (?,?,?,?,?,?,?)',
                     (*(v[k] for k in FIELDS), now, now, by)).lastrowid


def _put(c, r, v):
    """換成新內容，原本的留一份。"""
    c.execute('INSERT INTO promo_history (promo_id, title, period, note, secs, updated_at, updated_by) VALUES (?,?,?,?,?,?,?)',
              (r['id'], *(r[k] for k in FIELDS), r['updated_at'], r['updated_by']))
    c.execute('DELETE FROM promo_history WHERE promo_id=? AND id NOT IN (SELECT id FROM promo_history WHERE promo_id=? ORDER BY id DESC LIMIT ?)', (r['id'], r['id'], KEEP))
    c.execute('UPDATE promos SET title=?, period=?, note=?, secs=?, rev=rev+1, updated_at=?, updated_by=? WHERE id=?', (*(v[k] for k in FIELDS), now_str(), who(), r['id']))


def can_edit():
    return admin.current_user()['role'] == 'admin'


def _post():
    if not can_edit():
        abort(403)
    fm = request.form
    act, r = fm.get('action'), q1("SELECT * FROM promos WHERE id=? AND deleted_at=''", (fm.get('id', type=int) or 0,))
    go = lambda pid=None, **kw: redirect(url_for('cls.promos', id=pid, **kw))
    if act == 'new':
        with Tx() as c:
            pid = add(c, dict(title='新的優惠活動', period='', note='', secs='[]'), who())
        admin.log_action('優惠活動：新增', '新的優惠活動')
        return go(pid, edit=1)
    if not r:
        abort(404)
    if act == 'save':
        try:
            v, err = tidy(json.loads(fm.get('data') or ''))
        except ValueError:
            v, err = {}, '內容格式不正確'
        if not err:
            with Tx() as c:
                now = c.execute('SELECT * FROM promos WHERE id=?', (r['id'],)).fetchone()
                if now['rev'] != fm.get('rev', type=int):
                    err = f"{now['updated_by']} 已先修改這一頁。請先複製您修改的內容，重新整理後再改"
                else:
                    _put(c, now, v)
        if err:
            return jsonify(ok=False, msg=err), 400
        admin.log_action('優惠活動：修改', v['title'])
        flash('已儲存', 'ok')
        return jsonify(ok=True, url=url_for('cls.promos', id=r['id']))
    if act == 'copy':
        with Tx() as c:
            pid = add(c, dict(r, title=(r['title'] + '（複本）')[:60]), who())
        admin.log_action('優惠活動：複製', r['title'])
        return go(pid, edit=1)
    if act == 'restore':
        h = q1('SELECT * FROM promo_history WHERE id=? AND promo_id=?', (fm.get('ver', type=int) or 0, r['id']))
        if not h:
            abort(404)
        with Tx() as c:
            _put(c, c.execute('SELECT * FROM promos WHERE id=?', (r['id'],)).fetchone(), h)
        admin.log_action('優惠活動：還原', f"{r['title']} {h['updated_at']}")
        flash('已還原', 'ok')
        return go(r['id'])
    if act == 'delete':
        with Tx() as c:
            c.execute('UPDATE promos SET deleted_at=? WHERE id=?', (now_str(), r['id']))
        admin.log_action('優惠活動：刪除', r['title'])
        flash(f"已刪除 {r['title']}", 'ok')
        return go()
    abort(400)


@cls.bp.route('/admin/classes/promos', methods=['GET', 'POST'])
@staff_only
def promos():
    if request.method == 'POST':
        return _post()
    rows, pid = q("SELECT * FROM promos WHERE deleted_at='' ORDER BY id DESC"), request.args.get('id', type=int)
    r = next((x for x in rows if x['id'] == pid), None) if pid else (rows[0] if rows else None)
    if pid and not r:
        abort(404)
    hist = q('SELECT id, title, updated_at, updated_by FROM promo_history WHERE promo_id=? ORDER BY id DESC', (r['id'],)) if r and can_edit() else []
    return agr._nostore(render_template('classes/promos.html', rows=rows, r=r, secs=json.loads(r['secs']) if r else [], hist=hist, can_edit=can_edit(),
                                        edit=bool(r and can_edit() and request.args.get('edit'))))
