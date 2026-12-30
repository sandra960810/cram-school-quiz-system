"""手機版 APP 外殼（2026-12-21 使用者要求「整個系統的後台跟學生端的電腦跟手機板界面都要區分好，
手機板就要比照 APP 的排版跟操作模式，不能跟著網頁亂動」）。

電腦版只加上方分頁列（.as-dtabs，學生端每一頁都有）；手機（寬度 760px 以下）由 static/app_shell.css／app_shell.js 換成 APP 的操作方式：
- 畫面不能縮放、不會左右晃、拉到底不回彈，點輸入框 iPhone 不會自動放大
- 學生端：上方固定 APP 標題列（返回、頁名），下方固定分頁列（學習／單字庫／背單字神器／模考，
  排課選課看得到時改成主頁（實課）／線上課／錄影課／AI學習系統加個人資料，見 zone_tabs）
- 滑卡、單字卡只加分頁列；作答中的測驗頁不加標題列與分頁列，只套不縮放、不回彈
- 後台本來就有手機上方選單列（admin/base.html 的 .mbar），只套不縮放、不回彈、寬表格在自己的框裡左右滑

做法：每個學生端與後台的 HTML 回應，在送出前插入樣式、程式與外殼的 HTML（after_request），
不用逐一修改六十幾個樣板；官網（公開頁）不動。
"""
import html as htmllib
import json
import re

from flask import current_app, g, request, url_for
from markupsafe import escape

import exams
import guide
from icons import icon

# 作答中的頁面：不加標題列與分頁列（避免作答時誤觸跳走）
FOCUS_ENDPOINTS = {
    'listen_test', 'read_test', 'speaking_test', 'writing_test',
    'jlpt_mock.take', 'topik_mock.take', 'toefl_mock.take', 'toefl_ws.take',
    'toeic_mock.take', 'toeic_mock.take_section', 'vocab_quiz.quiz_start', 'ai_tutor.practice_take',
}
# 滑卡與單字卡：手機固定一個畫面、頁面自己有返回鍵，所以只加分頁列、不加標題列（2026-12-30 使用者要求「每個介面都有下方功能列」）
CARD_ENDPOINTS = {'learn_study', 'learn_favorites_study', 'word_roots.family_study', 'learn_word'}
# 分頁列上的「第一層」頁面：不顯示返回鍵
ROOT_ENDPOINTS = {'dashboard', 'ai_home', 'cls.my_classes', 'cls.my_onsite', 'cls.my_online', 'cls.my_profile', 'cls.cloud_home'}
# 各考試的模考入口
MOCK_ENTRY = {'ielts': ('exam', 'exam_home', '模考'), 'toeic': ('mock', 'toeic_mock.home', '模考'),
              'toefl': ('mock', 'toefl_mock.home', '模考'), 'jlpt': ('mock', 'jlpt_mock.home', '模考'),
              'topik': (('mock1', 'mock2'), 'topik_mock.home', '模考')}
# 不處理的網址：檔案、音檔、API
SKIP_PREFIXES = ('/static/', '/api/', '/tts', '/agreement/')      # 協議書簽署頁字多，保留手機放大

_VIEWPORT_RE = re.compile(r'<meta\s+name="viewport"[^>]*>', re.I)
APP_VIEWPORT = ('<meta name="viewport" content="width=device-width, initial-scale=1, '
                'maximum-scale=1, viewport-fit=cover">')

_ = {}


def _kind():
    """這一頁是學生端（student）、後台（staff）、登入註冊（auth），或不處理（None）。"""
    path = request.path
    if path.startswith(SKIP_PREFIXES):
        return None
    try:
        import school_site
        if school_site.is_public(path):
            return None
    except Exception:
        pass
    ep = request.endpoint or ''
    if ep.endswith('_print') or request.args.get('print'):
        return None
    if path.startswith('/admin'):
        return 'staff'
    if (request.view_args or {}).get('student_id'):
        return 'student'
    return 'auth'


def _student():
    sid = (request.view_args or {}).get('student_id')
    if not sid:
        return None
    try:
        return _['db'].session.get(_['Student'], sid)
    except Exception:
        return None


def _cls_visible():
    try:
        import classes
        return classes.can_see()
    except Exception:
        return False


def _class_home(sid):
    """主頁是不是實課（同一個請求只查一次）。"""
    if 'cls_home' not in g:
        import classes
        g.cls_home = classes.home_is_class(_['db'].session.get(_['Student'], sid))
    return g.cls_home


def zone_tabs(sid):
    """學生端的四大區＋個人資料，回 (分頁, 目前所在)。2026-12-29 使用者要求「學員操作介面分為實課／線上課／錄影課／AI學習系統」。
    選課、月課表、課堂資訊放在實課與線上課裡面，屬於哪一區由頁面記在 g.cls_zone。電腦（_app_nav.html、.as-dtabs）與手機（.as-tabs）共用。"""
    ep = request.endpoint or ''
    # 第一個是主頁，內容就是實課（2026-12-30 使用者要求「主頁是實課」「下面也要主頁按鈕」），不另外放「實課」避免重複
    tabs = [('onsite', url_for('dashboard', student_id=sid), 'home', '主頁'),
            ('online', url_for('cls.my_online', student_id=sid), 'wifi', '線上課'),
            ('video', url_for('cls.cloud_home', student_id=sid), 'monitor', '錄影課'),
            ('learn', url_for('ai_home', student_id=sid), 'book-open', 'AI學習系統'),
            ('profile', url_for('cls.my_profile', student_id=sid), 'user', '個人資料')]
    if ep.startswith('cls.cloud'):
        cur = 'video'
    elif ep in ('cls.my_classes', 'cls.my_onsite', 'cls.my_online', 'cls.my_course', 'cls.pick_courses', 'cls.my_month'):
        cur = g.get('cls_zone') or 'onsite'
    elif ep.startswith('cls.'):
        cur = 'profile'
    elif ep == 'dashboard':
        cur = 'onsite'
    else:
        cur = 'learn'
    if not _class_home(sid):      # 沒有學員資料：主頁就是選科目頁，不重複放 AI學習系統
        tabs = [t for t in tabs if t[0] != 'learn']
        cur = 'onsite' if cur == 'learn' else cur
    return tabs, cur


def _tabs(st):
    """分頁列的項目：(代號, 網址, 圖示, 名稱)。"""
    sid = st.id
    ep = request.endpoint or ''
    if _cls_visible():
        return zone_tabs(sid)
    exam = exams.current_exam()
    feats = exams.features_for(st, exam)
    if not feats:   # 目前記住的考試沒開通：改看第一個開通的考試
        for e in exams.exams_for(st):
            exam, feats = e, exams.features_for(st, e)
            break
    tabs = [('home', url_for('dashboard', student_id=sid), 'home', '首頁')]
    if feats:
        tabs.append(('menu', url_for('exam_dashboard', student_id=sid, exam_key=exam['key']), exam.get('icon') or 'globe',
                     exam['name']))
    if 'phonics' in feats:
        tabs.append(('phonics', url_for('phonics.phonics_home', student_id=sid), 'volume', '學發音'))
    if 'learn' in feats:
        tabs.append(('learn', url_for('learn_home', student_id=sid), 'library', '單字庫'))
    if 'vocab_quiz' in feats:
        tabs.append(('quiz', url_for('vocab_quiz.quiz_home', student_id=sid), 'quiz', '背單字'))
    m = MOCK_ENTRY.get(exam['key'])
    if m:
        need = m[0] if isinstance(m[0], tuple) else (m[0],)
        if any(f in feats for f in need):
            tabs.append(('mock', url_for(m[1], student_id=sid), 'exam', m[2]))
    path = request.path
    cur = 'home'
    if ep == 'exam_dashboard':
        cur = 'menu'
    elif path.startswith('/phonics/'):
        cur = 'phonics'
    elif path.startswith(('/learn/', '/vocab/', '/vocab_themes/', '/profile/', '/kana/', '/hangul/')):
        cur = 'learn' if not path.startswith(('/kana/', '/hangul/')) else 'menu'
    elif path.startswith('/vocab-quiz/'):
        cur = 'quiz'
    elif path.startswith(('/exam/', '/toeic-mock/', '/toefl-mock/', '/jlpt-mock/', '/topik-mock/')):
        cur = 'mock'
    elif path.startswith('/ai/'):
        cur = 'menu'
    return tabs, cur


_NAV_BACK_RE = re.compile(r'<a\s+href="([^"]+)"\s+class="nav-back"|<a\s+class="nav-back"\s+href="([^"]+)"')
_TITLE_RE = re.compile(r'<title>(.*?)</title>', re.S)


def _menu(st, tabs, cur):
    """左上角的漢堡選單（2026-12-30 使用者要求「房子改成漢堡選單」）：功能列的項目，加上功能列放不下的個人資料各項、使用引導與登出。"""
    import accounts
    main = [(u, ic, label, k == cur) for k, u, ic, label in tabs]
    mine = []
    if _cls_visible():
        import agreements
        import classes
        lr = classes.learner_of_student(st)
        if lr:
            info = lambda pane: url_for('cls.my_info', student_id=st.id, pane=pane)  # noqa: E731
            here = request.path
            mine = [(info('me'), 'user', '基本資料'), (info('plans'), 'layers', '方案'), (info('weekly'), 'calendar', '每週課程'), (info('hist'), 'list', '扣課紀錄')]
            if any(c['leave_ok'] and c['state'] == 'on' for c in classes.cards_of(lr['id'])) or classes.q1('SELECT 1 FROM leaves WHERE learner_id=?', (lr['id'],)):
                mine.append((info('leave'), 'clipboard', '請假'))
            if agreements.student_visible():
                mine.append((info('agreements'), 'file', '協議書'))
            mine += [(url_for('cls.pick_courses', student_id=st.id), 'check-circle', '選課'), (url_for('cls.my_month', student_id=st.id), 'calendar', '月課表')]
            mine = [(u, ic, t, u == here) for u, ic, t in mine]
    row = lambda x: (f'<a href="{escape(x[0])}"{" class=on aria-current=page" if x[3] else ""}>{icon(x[1])}<span>{escape(x[2])}</span></a>')  # noqa: E731
    me = accounts.current_student()
    out = (f'<form method="post" action="{url_for("accounts.logout")}"><button>{icon("user")}<span>登出</span></button></form>'
           if me is not None and me.id == st.id else '')
    return ('<dialog class="as-menu" id="as-menu" aria-label="選單"><button type="button" class="as-menu-x" aria-label="關閉選單">×</button>'
            '<nav>' + ''.join(map(row, main)) + '</nav>' + ('<nav>' + ''.join(map(row, mine)) + '</nav>' if mine else '')
            + f'<nav><button type="button" data-guide hidden>{icon("bulb")}<span>使用引導</span></button>{out}</nav></dialog>')


def _student_shell(st, html):
    """學生端的標題列＋分頁列 HTML（只在手機顯示）。"""
    ep = request.endpoint or ''
    # 正式模考的規則說明頁（.sec-intro）還沒開始計時，照一般頁面顯示
    if ep in FOCUS_ENDPOINTS and 'class="sec-intro"' not in html:
        return '', {'focus': True}
    tabs, cur = _tabs(st)
    if ep == 'exam_dashboard':
        back = url_for('ai_home', student_id=st.id)
    else:
        menu = [t for t in tabs if t[0] == 'menu']
        back = menu[0][1] if menu else url_for('ai_home', student_id=st.id)
    m = _NAV_BACK_RE.search(html)   # 頁面自己的「回主介面」去哪裡，返回鍵就去哪裡
    if m and back:
        back = m.group(1) or m.group(2)
    if ep in ROOT_ENDPOINTS:
        back = ''
    tm = _TITLE_RE.search(html)
    title = re.split(r'[｜|]', tm.group(1))[0].strip() if tm else ''
    title = htmllib.unescape(re.sub(r'<[^>]+>', '', title)) or 'AI學習系統'
    if ep in ('dashboard', 'ai_home', 'cls.my_onsite'):   # 主頁上方只放 Logo（2026-12-30 使用者要求「中間標題不需要」）
        title = ''
    has_bar = ep not in CARD_ENDPOINTS and 'class="sa-bar"' not in html   # 排課選課的學生頁自己有 APP 標題列
    nav = ''.join(
        f'<a href="{escape(u)}" class="{"on" if k == cur else ""}"{" aria-current=page" if k == cur else ""}>'
        f'{icon(ic)}<span>{escape(label)}</span></a>' for k, u, ic, label in tabs)
    home = url_for('dashboard', student_id=st.id)
    bar = (f'<header class="as-bar" id="as-bar">'
           + (f'<a class="as-back" href="{escape(back)}" aria-label="返回">{icon("chevron")}</a>' if back
              else f'<button type="button" class="as-menu-btn" data-as-menu aria-label="選單">{icon("menu")}</button>')
           + '<div class="as-title">' + (str(escape(title)) if title or back else
               f'<a class="as-logo" href="{escape(home)}" aria-label="學習主頁"><img src="{url_for("static", filename="images/site/emblem.png")}" alt=""></a>') + '</div>'
           + '</header>')
    # 電腦版：每一頁上方都有分頁列（2026-12-23 使用者選「整理清楚版」；原本進了科目就沒有分頁列）。頁面自己有 .app-tabs 的不重複
    desk = (f'<nav class="as-dtabs" aria-label="主要功能">{nav}</nav>'
            if len(tabs) > 1 and 'class="app-tabs"' not in html else '')
    tabbar = f'<nav class="as-tabs" aria-label="主要功能">{nav}</nav>' if len(tabs) > 1 else ''
    page_has = 'data-as-menu' in (bar if has_bar else html)
    return (bar if has_bar else '') + tabbar + (_menu(st, tabs, cur) if page_has else ''), {'focus': False, 'bar': has_bar, 'tabs': len(tabs) > 1, 'desk': desk}


def inject(resp):
    if resp.status_code != 200 or resp.direct_passthrough or resp.mimetype != 'text/html':
        return resp
    kind = _kind()
    if not kind:
        return resp
    try:
        html = resp.get_data(as_text=True)
    except Exception:
        return resp
    if '</head>' not in html or 'data-app-shell' in html:
        return resp
    shell, cfg = '', {}
    if kind == 'student':
        st = _student()
        if st is not None:
            try:
                shell, cfg = _student_shell(st, html)
            except Exception:
                shell, cfg = '', {}
    desk = cfg.pop('desk', '')
    cfg['kind'] = kind
    cls = ['as-m-auto'] + (['as-has-bar'] if cfg.get('bar') else []) + (['as-has-tabs'] if cfg.get('tabs') else []) + (['as-student'] if kind == 'student' else [])
    # as-pop＝開在主頁的小視窗裡（student_home.html 的 #sa-pop）。先在 <head> 裡決定是不是手機，標題列、分頁列一開始就在對的位置，不會載入後才跳動
    early = ('<script>(function(r){r.classList.add(%s);if(matchMedia("(max-width: 760px)").matches)r.classList.add("as-m");'
             'try{if(frameElement&&frameElement.id=="pop-f")r.classList.add("as-pop")}catch(e){}})'
             '(document.documentElement);</script>') % ','.join(json.dumps(c) for c in cls)
    head = (early + f'<link rel="stylesheet" href="{url_for("static", filename="app_shell.css")}" data-app-shell>'
            f'<script>window.APP_SHELL={json.dumps(cfg)};</script>'
            f'<script src="{url_for("static", filename="app_shell.js")}" defer></script>')
    if kind == 'student' and not cfg.get('focus'):   # 學生端的動態；作答中的測驗頁不放，避免分心
        head += f'<link rel="stylesheet" href="{url_for("static", filename="motion.css")}">'
    if kind == 'student' and st is not None:   # 第一次操作的使用引導（guide.py）；出錯不能影響頁面
        try:
            head += guide.head_html(st, html, lambda f: url_for('static', filename=f))
        except Exception:
            current_app.logger.exception('使用引導插入失敗')
    html = _VIEWPORT_RE.sub(APP_VIEWPORT, html, count=1)
    if 'name="viewport"' not in html:
        html = html.replace('<head>', '<head>' + APP_VIEWPORT, 1)
    html = html.replace('</head>', head + '</head>', 1)
    if desk:   # 有品牌列就放在品牌列下面，否則放在頁面最上面
        n = 0
        if '<!--desk-tabs-->' in html:   # 主頁：歡迎區塊在最上面，分頁列排在它下面
            html, n = html.replace('<!--desk-tabs-->', desk, 1), 1
        elif 'class="sys-brand-tag"' in html:
            html, n = re.subn(r'(<span class="sys-brand-tag">[^<]*</span>\s*</div>)', lambda m: m.group(1) + desk, html, count=1)
        if not n:
            html = re.sub(r'(<body[^>]*>)', lambda m: m.group(1) + desk, html, count=1)
    if shell:
        top = '<div class="as-top-space"></div>' if cfg.get('bar') else ''
        bottom = '<div class="as-bottom-space"></div>' if cfg.get('tabs') else ''
        html = re.sub(r'(<body[^>]*>)', lambda m: m.group(1) + top, html, count=1)
        shell = bottom + shell
        idx = html.rfind('</body>')
        html = html[:idx] + shell + html[idx:] if idx >= 0 else html + shell
    resp.set_data(html)
    return resp


def register(app, db, Student):
    _.update(db=db, Student=Student)
    app.jinja_env.globals['zone_tabs'] = zone_tabs
    app.after_request(inject)
