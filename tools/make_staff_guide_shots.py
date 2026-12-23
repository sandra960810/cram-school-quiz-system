"""產生「AI學習系統功能介紹」（/admin/ai-guide）與「選課・上課功能介紹」（/admin/class-guide）的圖：實際操作畫面＋圈出按鈕、標上編號。

用法（開發環境，要有 playwright、pillow 與 Chrome）：
    python tools/make_staff_guide_shots.py            # 全部重做
    python tools/make_staff_guide_shots.py swipe quiz # 只做指定的圖

- 排課選課（cls_ 開頭的圖）用全新的暫存 classes.db：課表是種子資料、老師改成示範名稱、會議號碼是假的，不碰 instance/classes.db
- 在暫存的資料庫複本上建一位「示範學生」與示範作答紀錄，不會動到真的資料
- AI 老師的內容是程式裡寫好的示範文字，不會呼叫真的 AI、也不花錢
- 每張圖要圈哪些地方寫在 SHOTS（CSS 選擇器，依序是 1、2、3…），說明文字在 templates/admin/ai_guide.html、class_guide.html，順序要一致
- 輸出到 static/images/staff_guide/<名稱>.webp；學生頁面改版後重跑這支就能更新圖
"""
import io
import json
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
OUT = os.path.join(ROOT, 'static', 'images', 'staff_guide')
tmp = tempfile.mkdtemp(prefix='guide_shots_')
DB = os.path.join(tmp, 'quiz.db')
shutil.copy(os.environ.get('GUIDE_SHOTS_DB', 'instance/quiz.db'), DB)
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + DB.replace('\\', '/')

import classes  # noqa: E402
_register = classes.register


def _reg(a, d, deps):       # 排課選課的資料庫換到暫存資料夾
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _register(a, d, deps)


classes.register = _reg
OPEN = [False]              # 只有拍排課選課的圖時才開放
classes.is_open = lambda: OPEN[0]

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
import ai_tutor  # noqa: E402
import exams  # noqa: E402
import toeic_mock  # noqa: E402
import writing_bank  # noqa: E402

app, db = site.app, site.db
with app.app_context():
    if site.Vocabulary.query.filter_by(category='TOEIC').first() is None:   # 開發環境的資料庫沒有各科單字：先匯入
        for f in ('vocab_master.xlsx', 'toeic/toeic_vocab.csv', 'toefl/toefl_vocab.csv', 'basic/basic_vocab.csv',
                  'general/general_vocab.csv', 'topik/topik_vocab.csv', 'jlpt/jlpt_vocab.csv'):
            subprocess.run([sys.executable, 'import_sheet.py', f], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, 'tools/dedupe_vocab.py'], check=True, stdout=subprocess.DEVNULL)


def fake_ai(system, message, schema, effort='high', light=False, quick=False):
    """示範用的 AI 回覆（格式和真的一樣）。"""
    p = schema['properties']
    if 'why' in p:
        return {'why': '空格在名詞前面，要用形容詞；您選的是副詞，不能直接修飾名詞。',
                'tip': '先看空格後面的字：後面是名詞，就找形容詞。',
                'practice': {'question': 'The company offers ___ training.', 'options': ['regular', 'regularly', 'regulate'],
                             'answer': 0, 'explain': 'training 是名詞，前面用形容詞 regular。'}}, 'demo'
    if 'mnemonic' in p:
        return {'mnemonic': '開學第一天拿到的「課程大綱」，寫著整學期要學什麼，就是 curriculum。',
                'example': {'sentence': 'The school updated its curriculum this year.', 'zh': '學校今年更新了課程。'}}, 'demo'
    if 'headline' in p:
        return {'headline': '答對率穩定上升，接下來優先加強閱讀的是非題與配對題。',
                'plan': [{'when': '第 1–4 天', 'todo': '不熟的單字每天 20 題'}, {'when': '第 5–9 天', 'todo': '完成一回閱讀模擬考'},
                         {'when': '第 10–14 天', 'todo': 'AI 弱點練習兩份'}]}, 'demo'
    raise RuntimeError('示範畫面沒有這種 AI 回覆')


writing_bank.ask_json = fake_ai
writing_bank.ai_ready = lambda: True

# ---------------------------------------------------------------- 示範資料
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
rnd = random.Random(7)
end = (exams.today_tw() + timedelta(days=180)).isoformat()
with app.app_context():
    everything = {e['key']: {'on': True, 'features': list(e['features']), 'levels': e.get('levels') or [], 'course_end': end}
                  for e in exams.EXAMS}
    st = site.Student(name='示範學生', student_no='A0001', status='active', email='student@example.com', phone='0900000000',
                      campus='台北', courses='["ielts", "toeic"]', access=json.dumps(everything), token=secrets.token_hex(8))
    new = site.Student(name='示範新生', student_no='A0002', status='pending', email='new@example.com', phone='0900000000',
                       campus='台北', courses='["toeic", "japanese"]', token=secrets.token_hex(8), applied_at=NOW)
    db.session.add_all([st, new])
    db.session.commit()
    SID, NEW, TAG = st.id, new.id, accounts.pw_tag(st)
    import guide
    db.session.add(guide._['Seen'](student_id=SID, key=guide.ALL))      # 不要跳出使用引導
    for course in ('IELTS', 'TOEIC'):
        words = site.Vocabulary.query.filter_by(category=course).order_by(site.Vocabulary.id).limit(260).all()
        for v in words:
            r = rnd.random()
            if r < .75 and v.word.lower() != 'curriculum':
                db.session.add(site.LearningProgress(student_id=SID, vocab_id=v.id,
                                                     status='familiar' if r < .55 else 'unfamiliar'))
    db.session.commit()

# 排課選課：一位學員、一個 192 堂的英文方案，今天有線上課、其他天有實體課；缺課一堂、下週停課一堂、一門雲端課程
T = classes.today()
STAMP = classes.now_str()
with classes.Tx() as c:
    for i, t in enumerate(c.execute('SELECT id FROM teachers ORDER BY id').fetchall()):
        c.execute('UPDATE teachers SET name=? WHERE id=?', (f'示範老師 {i + 1}', t['id']))
    lid = c.execute("INSERT INTO learners (student_no, name, email, branch, status, student_id, class_note, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    ('A0001', '示範學生', 'student@example.com', '台北站前校', 'active', SID, '多益全方位', STAMP)).lastrowid
    plan = c.execute("SELECT id FROM plans WHERE name='TE全方位192堂'").fetchone()['id']
    card = classes.give_plan(c, lid, plan, T - timedelta(days=60), by='示範', gift_cloud=5)
    c.execute('UPDATE cards SET can_leave=1 WHERE id=?', (card,))
    subs = {r['subject_id'] for r in c.execute('SELECT subject_id FROM plan_subjects WHERE plan_id=?', (plan,))}
    mine = []
    for k in (0, 1, 3, 5):                          # 今天、明天、三天後、五天後各一門
        wd = (T.weekday() + k) % 7
        for r in c.execute("SELECT * FROM courses WHERE active=1 AND weekday=? AND end_date IS NULL AND modes LIKE '%台北站前校%' ORDER BY start DESC", (wd,)):
            modes = json.loads(r['modes'])
            if r['subject_id'] in subs and (k or '線上' in modes):
                classes.enroll(c, lid, r['id'], '線上' if '線上' in modes and k in (0, 5) else '台北站前校', 'student', by='示範')
                mine.append(r['id'])
                break
    c.execute('UPDATE enrollments SET created_at=? WHERE learner_id=?', ((T - timedelta(days=60)).isoformat() + ' 10:00', lid))
    c.execute("UPDATE courses SET live_url='https://example.com/', meeting='會議 ID：000 0000 0000　密碼：0000', rooms=? WHERE id=?",
              (json.dumps({'線上': 'Zoom 1', '台北站前校': 'A 教室'}), mine[0]))
    for i, title in enumerate(('單字與例句講義', '上週課堂練習')):
        c.execute("INSERT INTO course_units (course_id, sort, title, file, file_name, active, created_at) VALUES (?,?,?,'demo.pdf','demo.pdf',1,?)",
                  (mine[0], i, title, STAMP))
    ser = c.execute("INSERT INTO cloud_series (subject_id, title, teacher, level, category, created_at) VALUES (1, '1000 句會話', '示範老師 1', '初級', '英文', ?)",
                    (STAMP,)).lastrowid
    ser2 = c.execute("INSERT INTO cloud_series (subject_id, title, teacher, level, category, created_at) VALUES (6, '基礎文法', '示範老師 2', '初級', '英文', ?)",
                     (STAMP,)).lastrowid
    for sr, sub, titles in ((ser, 1, ('自我介紹', '點餐與購物', '問路與交通', '電話會話')), (ser2, 6, ('句子的組成', '現在式與過去式'))):
        for i, title in enumerate(titles):
            v = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id, created_at) VALUES (?,?,?,'link',?,?,?)",
                          (sub, i + 1, title, f'https://www.youtube.com/watch?v=demo000000{i}', sr, STAMP)).lastrowid
            c.execute("INSERT INTO cloud_handouts (video_id, file, name, created_at) VALUES (?,'demo.pdf',?,?)", (v, f'第 {i + 1} 單元講義.pdf', STAMP))
    long_ser = c.execute("INSERT INTO cloud_series (subject_id, title, teacher, level, category, created_at) VALUES (1, '會話進階', '示範老師 1', '中級', '英文', ?)",
                         (STAMP,)).lastrowid        # 多支影片合成一支的示範（說明在 templates/admin/cloud_guide.html）
    long_vid = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id, created_at) VALUES (1,1,'第 1～3 課','link',?,?,?)",
                         ('https://youtu.be/demo0000009', long_ser, STAMP)).lastrowid
rows = [classes.course(i) for i in mine]
with classes.Tx() as c:
    for n, co in enumerate(rows):
        back = (T.weekday() - co['weekday']) % 7 or 7
        for w in (3, 2, 1, 0):
            d = T - timedelta(days=back + 7 * w)
            if n == 1 and w == 0:
                classes.mark_absent(c, lid, co, d)
            else:
                classes.check_in(c, lid, co, d, '線上' if n == 0 else '台北站前校')
    d = T + timedelta(days=(rows[1]['weekday'] - T.weekday()) % 7 + 7)
    classes.suspend_course(c, rows[1], d, '老師請假')

client = app.test_client()
with client.session_transaction() as s:
    s['student_id'], s['student_pw'] = SID, TAG
LETTERS = 'ABCDEFGHIJ'
for sec, bank, path in (('reading', site.reading_bank, 'reading'), ('listening', site.listening_bank, 'listening-bank')):
    for i, rate in enumerate((.5, .58, .68, .75)):
        key = f'{sec[0].upper()}0{i + 1}'
        form = {}
        for n, ans in bank.answer_key(key).items():
            form[f'q_{n}'] = ans[0] if rnd.random() < rate else ('TRUE' if ans[0] != 'TRUE' else 'FALSE')
        r = client.post(f'/exam/{SID}/{path}/{key}/submit', data=form)
        assert r.status_code == 302, r.status_code
with app.app_context():
    for a in site.TestAttempt.query.filter_by(student_id=SID).all():
        a.finished_at = a.started_at = NOW - timedelta(days=(4 - int(a.test_key[1:])) * 7 + 1)
    A = toeic_mock._['Attempt']
    for part in (1, 2, 3, 5):
        t = toeic_mock.load(part, 1)
        ans = {q['n']: (q['answer'] if rnd.random() < .7 else q['answer'] % 3 + 1)
               for g in t['groups'] for q in g['items']}
        ok = sum(ans[q['n']] == q['answer'] for g in t['groups'] for q in g['items'])
        db.session.add(A(student_id=SID, part=part, rnd=1, answers=json.dumps(ans), correct=ok, total=len(ans)))
    crit = lambda b, why, good, bad: {'band': b, 'reason': why, 'strengths': [good], 'weaknesses': [bad]}  # noqa: E731
    essay = {1: 'The line graph illustrates changes over the period shown. Overall, the figures rose steadily. ' * 9,
             2: 'Some people believe that this trend is positive. In my opinion, it brings more benefits than drawbacks. ' * 15}
    task = {'band': 6, 'criteria': {}, 'summary': '重點清楚、段落分明，再加上具體數據會更有說服力。',
            'next_steps': ['每個主體段都引用一到兩個數據', '改用不同句型描述趨勢'],
            'errors': [{'original': 'The figure rise steadily.', 'correction': 'The figure rose steadily.', 'explain': '描述過去的資料要用過去式。'}],
            'model_paragraph': ''}
    res = {'overall': 6.0, 'model': 'demo', 'tasks': {}}
    for n in (1, 2):
        res['tasks'][str(n)] = dict(task, criteria={k: crit(6, '內容切題，但細節不足。', '有清楚的總結句', '數據引用太少')
                                                    for k, _e, _z in writing_bank.CRITERIA[n]})
    w = site.WritingSubmission(student_id=SID, test_key='W01', task1=essay[1], task2=essay[2], seconds_used=3300,
                               ai_status='done', ai_result=json.dumps(res), overall=6.0, graded_at=NOW)
    db.session.add(w)
    db.session.commit()
    WID, P5 = w.id, A.query.filter_by(student_id=SID, part=5).first().id
    TID = '01'
    CUR = site.Vocabulary.query.filter(site.Vocabulary.category == 'IELTS', db.func.lower(site.Vocabulary.word) == 'curriculum').first()

afile = os.path.join(tmp, 'admin.json')
with open(afile, 'w', encoding='utf-8') as f:
    json.dump({'users': {'demo': dict(name='示範專員', role='staff', password_hash='x', active=True, version='v', must_change=False,
                                      created_at='', last_login='', campus='台北')}}, f)
admin._admin_file = lambda: afile
staff = app.test_client()
with staff.session_transaction() as s:
    s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v', 'demo', time.time(), 'tok'

# ---------------------------------------------------------------- 要拍的畫面
# 名稱：(誰的畫面 s 學生手機／w 工作人員電腦／o 未登入手機, 網址, 要圈的地方, 其他設定)
# 設定：click 依序點、hide 藏掉哪些元素（讓重點排得進同一張圖）、top 捲到哪個元素（gap 上方留多少）、h 畫面高度、js 先執行的程式、main 只留右側內容
# yt：剪輯頁用示範播放器代替 YouTube（不連網），影片長度是秒數；pre 在 click 之前先執行
FAKE_YT = '''window.YT = {Player: function (el, o) {
  var s = this, t = 0; if (typeof el === 'string') el = document.getElementById(el);
  var f = document.createElement('div'); f.textContent = '示範影片';
  f.style.cssText = 'position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#fff;font-size:22px';
  el.replaceWith(f);
  s.getPlayerState = () => 2; s.getCurrentTime = () => t; s.getDuration = () => 16200; s.isMuted = () => true; s.getIframe = () => f;
  s.mute = s.unMute = s.setPlaybackRate = s.playVideo = s.pauseVideo = () => {}; s.seekTo = x => { t = x; };
  setTimeout(() => { o.events.onReady(); o.events.onStateChange({data: 2}); }, 50);
}}; window.onYouTubeIframeAPIReady();'''
CUT_AT = """for (const t of ['1:32:10', '1:40:00', '3:05:00']) {
  const n = document.querySelector('#ec-now'); n.value = t; n.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
  n.dispatchEvent(new Event('change', {bubbles: true})); document.querySelector('#ec-cut').click();
}"""
CUT_DEL = CUT_AT + """
[...document.querySelectorAll('.ec-row')][1].querySelectorAll('button').forEach(b => b.textContent === '刪除這段' && b.click());"""
TITLES = """document.querySelector('input[value=many]').click();
document.querySelectorAll('.ec-row .ttl').forEach((e, i) => { e.value = '第 ' + (i + 1) + ' 課'; e.dispatchEvent(new Event('input', {bubbles: true})); });"""
SHOTS = {
    'login': ('o', '/login', ['input[type=email], input[inputmode=email]', 'a[href*="/forgot"]', 'a[href*="/register"]'], {'h': 760}),
    'home': ('s', f'/dashboard/{SID}', ['a.exam-card', '.report-box', '.as-tabs', '.as-bar .gd-help'],
             {'js': "document.querySelectorAll('a.exam-card').forEach((e, i) => i > 2 && e.remove())"}),
    'theme': ('s', f'/learn/{SID}/theme/{TID}?exam=ielts', ['.actions .btn-learn', '.actions .btn-weak', '.zones', '#dexGrid .dex-card'], {}),
    'swipe': ('s', f'/learn/{SID}/study/{TID}?exam=ielts', ['.word-row .play-btn', '#fav-btn', '#tools', '.swipe-actions'], {}),
    'word_ai': ('s', f'/learn/{SID}/theme/{TID}/word/{CUR.id}?exam=ielts', ['#ai-word-out'], {'click': ['#tool-ai']}),
    'quiz_home': ('s', f'/vocab-quiz/{SID}?exam=ielts', ['#start-btn', '#custom > summary'], {}),
    'quiz': ('s', f'/vocab-quiz/{SID}/start?exam=ielts&type=dictate&n=10', ['#play', '#ans', '#giveup'], {'click': ['#go']}),
    'mock': ('s', f'/toeic-mock/{SID}', ['.ts-grid', 'a.mk-sec', 'a.sk'],
             {'h': 1080, 'hide': '.banner, .mk-round:nth-child(n+2)'}),
    'explain': ('s', f'/toeic-mock/{SID}/result/{P5}', ['.ai-slot'], {'click': ['.ai-slot .ai-btn'], 'top': '.ai-slot'}),
    'practice': ('s', f'/ai/{SID}/practice?exam=ielts', ['.weak', '#go'],
                 {'js': "document.querySelectorAll('.weak li').forEach((e, i) => i > 3 && e.remove())", 'hide': '.stats', 'h': 860}),
    'report': ('s', f'/ai/{SID}/report?exam=ielts', ['.headline', '.two > .panel:nth-child(1)', '.two > .panel:nth-child(2)'],
               {'h': 1090, 'click': ['#make']}),
    'writing': ('s', f'/exam/{SID}/writing/result/{WID}', ['.overall', '.crit'],
                {'h': 1000, 'hide': '.tpanel .sheet:first-child, .actions, .nav-row, .exam-head'}),
    'phonics': ('s', f'/phonics/{SID}', ['#src', '#play', '#slow'], {}),
    'kana': ('s', f'/kana/{SID}', ['#mode', '#script', '#play'], {}),
    'hangul': ('s', f'/hangul/{SID}', ['#mode', '#play', '#name'], {}),
    # 排課選課的學生端（說明在 templates/admin/class_guide.html）
    'cls_home': ('s', f'/classes/{SID}', ['.sa-next', '.sa-plans', '.sa-seg', '.as-tabs'], {'h': 900}),
    'cls_info': ('s', f'/classes/{SID}/course/{mine[0]}', ['.sc-meet ~ .cx-btn', '.sc-next', '.cs-units'], {'h': 980, 'hide': '.stop-notice, .sc-tbl tr:nth-child(n+5)'}),
    'cls_makeup': ('s', f'/classes/{SID}#makeup', ['#makeup .cx-btn.go', '#makeup .cx-more'], {'h': 900, 'hide': '.sa-next, .sa-plans, .stop-notice'}),
    'cls_campus': ('s', f'/classes/{SID}#campus', ['#campus h2 .cx-btn', '#campus .cx-chip.ok'], {'js': 'scrollTo(0, 0)', 'hide': '.sa-next, .sa-plans, .stop-notice'}),
    'cls_stop': ('s', f'/dashboard/{SID}', ['.stop-notice'], {'click': ['.stop-notice summary']}),
    'cls_pick': ('s', f'/classes/{SID}/pick', ['.sp-search', '#fbtn', '#wd', '.sp-row .sp-pick', '.sp-save .cx-btn'], {'hide': '.stop-notice'}),
    'cls_cloud': ('s', f'/classes/{SID}/cloud', ['.sa-stats', '#cl-q', '.cc-card'], {'hide': '.stop-notice'}),
    'cls_watch': ('s', f'/classes/{SID}/cloud/c/{ser}', ['.cs-player', '.cs-handout', '.cw-list'], {'h': 1000, 'hide': '.stop-notice'}),
    'cls_gate': ('s', f'/classes/{SID}/cloud/c/{ser}', ['.cp-ok', '.cp-no'],
                 {'hide': '.stop-notice', 'js': "document.querySelector('.cp-gate').hidden = false"}),
    'cls_plans': ('s', f'/classes/{SID}/profile', ['.sa-seg', '.pt-p'], {'hide': '.stop-notice'}),
    'cls_hist': ('s', f'/classes/{SID}/profile#hist', ['#hist .cx-log'], {'js': 'scrollTo(0, 0)', 'hide': '.stop-notice'}),
    'cls_leave': ('s', f'/classes/{SID}/profile#leave', ['#leave input[type=date]', '#leave .cx-btn'], {'hide': '.stop-notice'}),
    # 雲端課程影片上架流程（工作人員畫面，說明在 templates/admin/cloud_guide.html）；cls_vid_done 會真的存檔，要放最後
    'cls_vid_add': ('w', f'/admin/classes/cloud?series={long_ser}', ['#add-form [name=series_id]', '#add-form [name=title]', '#add-form [name=url]', '#add-form button.go'],
                    {'pre': "document.querySelector('#add-form').parentNode.open = true; document.querySelector('#add-form [name=title]').value = '第 1～3 課';"
                            "document.querySelector('#add-form [name=url]').value = 'https://youtu.be/…'", 'h': 760, 'top': '#add-form', 'gap': 70, 'main': True,
                     'hide': '#add-form > .grid:nth-of-type(n+5)'}),
    'cls_vid_list': ('w', f'/admin/classes/cloud?series={long_ser}', [f'#u{long_vid} .acts a[href$="/cut"]'],
                     {'h': 260, 'top': f'#u{long_vid}', 'gap': 110, 'main': True}),
    'cls_vid_cut': ('w', f'/admin/classes/cloud/{long_vid}/cut', ['#ec-now', '#ec-cut', '.ec-h', '.ec-row:nth-child(2) .acts button:last-child', '#ec-undo'],
                    {'yt': True, 'pre': CUT_AT, 'h': 1000, 'top': '.ec-view', 'gap': -180, 'main': True}),
    'cls_vid_many': ('w', f'/admin/classes/cloud/{long_vid}/cut', ['.ec-row .ttl', 'label:has(input[value=many])', '#ec-save'],
                     {'yt': True, 'pre': CUT_DEL + TITLES, 'h': 640, 'top': '#ec-list', 'gap': 20, 'main': True}),
    'cls_vid_done': ('w', f'/admin/classes/cloud/{long_vid}/cut', ['.ca-unit .nm', '.ca-unit .ca-addh', '.ca-unit [value=down]'],
                     {'yt': True, 'pre': CUT_DEL + TITLES, 'click': ['#ec-save'], 'h': 520, 'top': '.ca-unit', 'gap': 70, 'main': True}),
    'staff_list': ('w', '/admin/students?tab=pending', ['.side .sd-link.on', 'a[href*="tab=pending"]', f'.main a[href*="/students/{NEW}"]'], {'h': 540}),
    'staff_info': ('w', f'/admin/students/{NEW}', ['form .row2', 'form .row2 ~ .checks'], {'h': 640, 'top': 'form .panel', 'gap': 20, 'main': True}),
    'staff_open': ('w', f'/admin/students/{NEW}', ['.exam-tone-jlpt .switch', '.exam-tone-jlpt .body > .checks', '.exam-tone-jlpt .checks.lvl',
                                                   '.exam-tone-jlpt .mock-grid', '.exam-tone-jlpt .dates', '.actions .btn'],
                   {'h': 740, 'top': '.exam-tone-jlpt', 'gap': 20, 'main': True, 'hide': '.exam-tone-jlpt .mock-row:nth-child(n+3)'}),
    'staff_done': ('w', f'/admin/students/{SID}', ['.actions .btn', '.actions a.btn.ghost'], {'h': 330, 'top': '.actions', 'gap': 210, 'main': True}),
}
OVERLAY = """(sels) => {
  const vw = innerWidth, vh = innerHeight, pad = 6, boxes = [], miss = [];
  sels.forEach((s, i) => {
    const el = [...document.querySelectorAll(s)].find(e => { const r = e.getBoundingClientRect(); return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < vh; });
    if (!el) { miss.push(s); return; }
    const r = el.getBoundingClientRect();
    const tabs = document.querySelector('.as-tabs'), low = tabs && !tabs.contains(el) && tabs.offsetHeight ? tabs.getBoundingClientRect().top - 4 : vh - 4;   // 不要圈到下方分頁列
    const x = Math.max(4, r.left - pad), y = Math.max(4, r.top - pad);
    boxes.push({n: i + 1, x, y, w: Math.min(vw - 4, r.right + pad) - x, h: Math.min(low, r.bottom + pad) - y});
  });
  const R = 14, c = getComputedStyle(document.documentElement), ring = c.getPropertyValue('--cta').trim(), ink = c.getPropertyValue('--primary').trim();
  const d = document.createElement('div');
  d.style.cssText = 'position:fixed;inset:0;z-index:2147483000;pointer-events:none';
  d.innerHTML = `<svg width="${vw}" height="${vh}" style="position:absolute;inset:0"><defs><mask id="gsm"><rect width="100%" height="100%" fill="#fff"/>${
    boxes.map(b => `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${R}" fill="#000"/>`).join('')}</mask></defs>
    <rect width="100%" height="100%" fill="rgb(31,29,26)" fill-opacity=".38" mask="url(#gsm)"/>${
    boxes.map(b => `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${R}" fill="none" stroke="${ring}" stroke-width="4"/>`).join('')}${
    boxes.map(b => { const cx = Math.min(vw - 17, Math.max(17, b.x - 4)), cy = Math.max(17, b.y - 3);
      return `<circle cx="${cx}" cy="${cy}" r="15" fill="${ink}" stroke="#fff" stroke-width="2.5"/><text x="${cx}" y="${cy + 6}" text-anchor="middle" font-family="Arial" font-size="17" font-weight="bold" fill="#fff">${b.n}</text>`; }).join('')}</svg>`;
  document.documentElement.appendChild(d);
  return miss;
}"""


def main():
    from PIL import Image
    from playwright.sync_api import sync_playwright
    port = 5078
    threading.Thread(target=lambda: app.run(port=port, threaded=True), daemon=True).start()
    time.sleep(1.5)
    base = f'http://127.0.0.1:{port}'
    os.makedirs(OUT, exist_ok=True)
    names = sys.argv[1:] or list(SHOTS)
    bad = 0
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get('CHROME', '/usr/bin/google-chrome'))
        for name in names:
            who, url, sels, o = SHOTS[name]
            OPEN[0] = name.startswith('cls_')
            phone = who != 'w'
            ctx = b.new_context(viewport={'width': 390 if phone else 1180, 'height': o.get('h', 780)}, device_scale_factor=2 if phone else 1.5,
                                is_mobile=phone, has_touch=phone, reduced_motion='reduce', locale='zh-TW')
            c = {'s': client, 'w': staff}.get(who)
            if c:
                ctx.add_cookies([{'name': 'session', 'value': c.get_cookie('session').value, 'url': base}])
            pg = ctx.new_page()
            if o.get('yt'):
                pg.route('**/iframe_api', lambda r: r.fulfill(body=FAKE_YT, content_type='text/javascript'))
            pg.goto(base + url)
            pg.wait_for_timeout(700)
            if o.get('pre'):
                pg.evaluate('() => {' + o['pre'] + '}')
                pg.wait_for_timeout(300)
            for sel in o.get('click', []):
                pg.locator(sel).first.click()
                pg.wait_for_timeout(1200)
            if o.get('hide'):
                pg.add_style_tag(content=o['hide'] + ' { display: none !important }')
            pg.add_style_tag(content='.ui-toast { display: none !important }')      # 開發環境沒有語音，不要拍到提示
            if o.get('js'):
                pg.evaluate(o['js'])
                pg.wait_for_timeout(300)
            if o.get('top'):
                pg.evaluate('([s, d]) => { const e = document.querySelector(s); scrollTo(0, e.getBoundingClientRect().top + scrollY - d) }',
                            [o['top'], o.get('gap', 260)])
                pg.wait_for_timeout(300)
            miss = pg.evaluate(OVERLAY, sels) if sels else []
            im = Image.open(io.BytesIO(pg.screenshot())).convert('RGB')
            if o.get('main'):
                x = pg.evaluate("document.querySelector('.main').getBoundingClientRect().left") * im.width / 1180
                im = im.crop((int(x), 0, im.width, im.height))
            im.resize((780, im.height * 780 // im.width) if phone else (1500, im.height * 1500 // im.width)).save(
                os.path.join(OUT, name + '.webp'), quality=80, method=6)
            bad += len(miss)
            print(('✗ ' if miss else '✓ ') + name, im.size, '找不到：' + '、'.join(miss) if miss else '')
            ctx.close()
        b.close()
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
