"""檢查 IG 專用頁（/ig、/ig/<語言>）與名單來源標示。在暫存資料夾跑，不動真的名單、不寄信。
用法：python tools/check_ig_pages.py"""
import os
import re
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from flask import Flask, Blueprint  # noqa: E402

import icons  # noqa: E402
import lead_mail  # noqa: E402
import school_mock  # noqa: E402
import school_site as site  # noqa: E402

bad = []


def ok(cond, name):
    print(('✓ ' if cond else '✗ ') + name)
    if not cond:
        bad.append(name)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:   # Windows 上 leads.db 可能還開著
    app = Flask(__name__, instance_path=tmp, root_path=ROOT)
    app.secret_key, app.testing = 'test', True
    app.jinja_env.globals['icon'] = icons.icon
    site._['app'] = app
    lead_mail.notify_lead = lambda *a, **k: None
    site.too_many = lambda *a, **k: False
    acc = Blueprint('accounts', __name__)
    acc.add_url_rule('/login', 'login', lambda: '')
    app.register_blueprint(acc)
    app.register_blueprint(site.bp)
    if 'site.mock_take' not in app.view_functions:
        app.register_blueprint(school_mock.bp)
    app.after_request(site.noindex_private)

    def leads():
        c = sqlite3.connect(os.path.join(tmp, 'leads.db'))
        return c.execute('SELECT source, courses FROM leads ORDER BY id').fetchall()

    def send(c, html, **kw):
        csrf = re.search(r'name="csrf" value="(\w+)"', html).group(1)
        return c.post('/contact', data={'csrf': csrf, 'name': '測試', 'phone': '0912345678', 'campus': '台北', 'consent': 'yes', **kw})

    r = app.test_client().get('/ig')
    ok(r.status_code == 200 and all(f'/ig/{k}' in r.text for k in site.IG_PAGES), '選語言頁列出每個語言')
    ok(app.test_client().get('/ig/xx').status_code == 404, '沒有的語言回 404')
    ok([sum(x is not None for x in site.ig_sounds(k)[1]) for k in ('japanese', 'english', 'korean')] == [46, 26, 40],
       '字數：五十音 46、字母 26、40 音 40')
    ok(all(len(x[0]) == 2 and x[1].startswith(x[0][1]) or x[0] == 'Xx' for x in site.ig_sounds('english')[1]), '英文例字和字母對得上')
    r = app.test_client().get('/ig/japanese')
    src = re.findall(r'data-src="/static/([^"]+)"', r.text)
    ok(len(src) == 46 and all(os.path.exists(os.path.join(ROOT, 'static', x)) for x in src), '五十音 46 格都播事先做好的平穩發音')
    for key, g in site.IG_PAGES.items():
        c = app.test_client()
        r = c.get(f'/ig/{key}')
        ok(r.status_code == 200 and '待填' not in r.text, f"{g['name']}頁開得起來")
        ok('noindex' in r.headers.get('X-Robots-Tag', ''), f"{g['name']}頁不給搜尋引擎收錄")
        ok(all(f'/mock-test/{k}"' in r.text for k in g['mocks']), f"{g['name']}頁有免費測驗入口")
        before = len(leads()) if os.path.exists(os.path.join(tmp, 'leads.db')) else 0
        r2 = send(c, r.text, source=f"IG {g['name']}", courses=g['pick'][0])
        rows = leads()
        ok(r2.status_code == 302 and len(rows) == before + 1 and rows[-1][0] == f"IG {g['name']}" and rows[-1][1],
           f"{g['name']}頁送出的名單標「IG {g['name']}」")
        send(c, c.get('/contact').text, source='多益迷你模考')
        ok(leads()[-1][0] == f"IG {g['name']}・多益迷你模考", '同一個人改從別的表單留資料，也看得出是 IG 來的')
    c = app.test_client()
    ok('/threads/english' in c.get('/threads').text, '脆的選語言頁連到脆的語言頁')
    r = c.get('/threads/english')
    send(c, r.text, source=re.search(r'name="source" value="([^"]+)"', r.text).group(1), courses='basic')
    ok(leads()[-1][0] == '脆 英文', '從脆來的名單標「脆 英文」')
    c = app.test_client()
    send(c, c.get('/contact').text, source='首頁表單')
    ok(leads()[-1][0] == '首頁表單', '不是從 IG 來的照舊')

print('\n全部通過' if not bad else f'\n{len(bad)} 項沒過')
sys.exit(1 if bad else 0)
