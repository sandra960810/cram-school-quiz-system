"""協議書的方案、堂數、期間錄入學員資料（2026-12-24 使用者要求「協議書會寫上方案堂數、期間、開課期間等等，就都直接錄入學生資料」）。

- 櫃台在協議書頁選班別 → fill()：課程名稱、修業期間、課程期限、各科堂數、補課期間自動帶進協議書的空格，可以再改
- 學生簽署、歸入學員後 → record()：依協議書上寫的內容替學員加方案卡；寫的堂數、補課期限和班別設定不同時以協議書為準
- 一份協議書只錄入一次（agreements.plan_rec 記錄錄入了哪些方案卡）：退回重簽只更新有改的項目，不會再加一次；
  學員已有同一個班別、期間重疊的方案時不重複加入，由工作人員確認

- 雙修（班別含兩種以上語言）：各語言的開始日、結束日、開課日分開填寫（2026-12-26 使用者要求），協議書多一段「各語言修業期間及開課日」，
  錄入時各語言的方案卡照自己的期間；整份的修業期間是最早開始日到最晚結束日

這裡不碰協議書的存取與畫面（agreements.py），只收空格清單 fs 與填寫內容 v。
"""
import re
from datetime import timedelta

import classes as cls

LANGS = ('英文', '日文', '韓文')
SPEAK_ROW = '線上口試20分鐘'      # 課程表「模擬考試」欄的這一列＝雅思口說線上一對一 20 分鐘（classes.SPEAKING_GRP），欄位是「次數」
cnt = lambda k: f"{k} {'次數' if k == SPEAK_ROW else '共幾堂'}"
ROW = re.compile(r'^(.+?)\s*共幾堂$')      # 課程表每一列的欄位名稱：「日文N5 共幾堂」「日文N5 權限」「日文N5 月數」


CLOUD_CNT = '雲端課堂數'      # 課程科目內容下面那一列：只能看雲端課程的堂數，不能上實體（方案卡的 gift_cloud）


def num(x):
    m = re.fullmatch(r'\s*(\d{1,3})\s*堂?\s*', str(x or ''))
    return int(m.group(1)) if m else None


def lang_of(text):
    t = text or ''
    return ('日文' if re.search(r'日文|日語|N[1-5]', t) else '韓文' if re.search(r'韓文|韓語|\d\s*級', t) else
            '英文' if re.search(r'英文|會話|多益|雅思|托福|TOEIC|IELTS|TOEFL', t, re.I) else '')


def terms(fs, v, opt=None):
    """協議書上寫的方案內容：開始日、結束日、開課日、各語言堂數、贈課、補課期限。opt＝協議書沒有日期欄位時，工作人員另外選的起訖日。"""
    opt = opt or {}
    by = {}
    for f in fs:
        if v.get(f['id']) and f['label'] not in by:
            by[f['label']] = str(v[f['id']]).strip()
    key = lambda k: next((v[f['id']] for f in fs if f['key'] == k and f['t'] == 'date' and v.get(f['id'])), '')
    start = cls.pdate(by.get('修業開始日') or key('start') or opt.get('start'))
    end = cls.pdate(by.get('修業結束日') or key('end') or opt.get('end'))
    months = num(by.get('課程期限（月）'))
    if start and not end and months:
        end = cls.plan_end(start, months, 0)
    iso = lambda d: d.isoformat() if d else ''
    # 雙修：各語言自己的期間；協議書上沒有這一段時，用工作人員另外選的
    langs = {}
    for g in LANGS:
        s, e, o = (iso(cls.pdate(by.get(g + k))) for k in ('修業開始日', '修業結束日', '開課日'))
        if s or e:
            langs[g] = dict(start=s or iso(start), end=e, open=o if o != s else '')
    langs = langs or opt.get('langs') or {}
    lessons = {}
    for label, x in by.items():
        m, n = ROW.match(label), num(x)
        if m and n is not None:
            g = m.group(1)[:2] if m.group(1)[:2] in ('日文', '韓文') else '英文'
            lessons[g] = lessons.get(g, 0) + n
    open_day = iso(cls.pdate(by.get('開課日')))
    gift_for = by.get('贈送課程內容', '')
    if num(by.get(cnt(SPEAK_ROW))) is not None:
        lessons[cls.SPEAKING_GRP] = num(by[cnt(SPEAK_ROW)])
    for g, n in (opt.get('lessons') or {}).items():      # 工作人員手動輸入、協議書上沒有對應列的堂數
        lessons[g] = int(n)
    start, end, open_day = iso(start), iso(end), open_day if open_day != iso(start) else ''
    if langs:
        start, open_day = min(x['start'] for x in langs.values()), ''
        end = max(x['end'] for x in langs.values()) if all(x['end'] for x in langs.values()) else ''
    return dict(start=start, end=end, open=open_day, lessons=lessons, **(dict(langs=langs) if langs else {}),
                gift=num(by.get('贈送課程堂數')) or 0, gift_for=gift_for, gift_cloud='雲端' in gift_for, cloud=num(by.get(CLOUD_CNT)) or 0,
                makeup={k: d for k, d in ((k, iso(cls.pdate(by.get(k + '補課結束日')))) for k in MK_KEYS) if d})


def span(t, g):
    """這個語言的（開始日, 結束日, 開課日）。"""
    x = t.get('langs', {}).get(g)
    return (x['start'], x['end'], x['open']) if x else (t['start'], t['end'], t['open'])


def problem(t):
    """不能錄入的原因（空白＝可以）。"""
    if not t['start']:
        return '協議書沒有填寫修業開始日'
    if t['end'] and t['end'] < t['start']:
        return '協議書的修業結束日早於開始日'
    for g, x in t.get('langs', {}).items():
        if not x['start']:
            return f'協議書沒有填寫{g}修業開始日'
        if x['end'] and x['end'] < x['start']:
            return f'協議書的{g}修業結束日早於開始日'
    return ''


def course_text(fs, v):
    return next((str(v[f['id']]).strip() for f in fs if f['key'] == 'course' and v.get(f['id'])), '')


def match_plan(text):
    """課程名稱和班別名稱完全相同（忽略空白、大小寫）時就是那個班別。"""
    key = lambda s: re.sub(r'\s', '', s or '').upper()
    hit = [p for p in cls.q('SELECT * FROM plans WHERE active=1') if key(p['name']) == key(text)] if key(text) else []
    return hit[0] if len(hit) == 1 else None


# ---- 選班別 → 帶進協議書 ----

def plan_langs():
    """雙修班別（含兩種以上語言）：{班別 id: {語言: 這個語言的課程名稱}}。"""
    out = {}
    for r in cls.q('SELECT DISTINCT p.id, p.name, s.grp FROM plans p JOIN plan_subjects ps ON ps.plan_id=p.id JOIN subjects s ON s.id=ps.subject_id '
                   "WHERE s.name NOT LIKE '%發音%'"):      # 只贈送另一語言發音課的不算雙修
        if r['grp'] in LANGS:
            out.setdefault(r['id'], (r['name'], []))[1].append(r['grp'])
    return {i: cls._split_names(name, [g for g in LANGS if g in gs]) for i, (name, gs) in out.items() if len(gs) > 1}


def row_lang(k):
    return cls.SPEAKING_GRP if k == SPEAK_ROW else k[:2] if k[:2] in LANGS else '英文'


def by_lessons(fs, v, plan=None, opt=None):
    """這份協議書是不是堂數制（不用請假）：每個語言都限堂數。協議書上寫的堂數優先（班別不限、櫃台改填堂數的算堂數制）。
    名稱有「密集」的不算（約定事項寫時間制或密集班可以請假）；雙修只要有一個語言不限堂數就不算；看不出來的回 False。"""
    if '密集' in (plan['name'] if plan else course_text(fs, v)):
        return False
    lessons = {g for g, n in terms(fs, v, opt)['lessons'].items() if n}
    if not plan:      # 沒選班別：有寫堂數、沒有哪一列寫不限
        return bool(lessons) and not any(ROW.match(f['label']) and '不限' in str(v.get(f['id']) or '') for f in fs)
    free = {}
    for s in cls.q("SELECT ps.quota, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=? AND s.name NOT LIKE '%發音%'", (plan['id'],)):
        if s['grp'] in (*LANGS, cls.SPEAKING_GRP):
            free[s['grp']] = free.get(s['grp'], True) and s['quota'] is None
    return bool(free) and not any(x and g not in lessons for g, x in free.items())


def plan_lang(plan_id):
    """單一語言班別的語言（沒有語言科目、或雙修時回空字串）。"""
    gs = {r['grp'] for r in cls.q('SELECT DISTINCT s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id '
                                  "WHERE ps.plan_id=? AND s.name NOT LIKE '%發音%'", (plan_id,))} & {*LANGS, cls.SPEAKING_GRP}
    return next(iter(gs)) if len(gs) == 1 else ''


def spread(base, n):
    """手動輸入的總堂數分到這個語言的各列：前面幾列照班別，差額算在最後一列；不夠分時依比例。"""
    base = [b or 0 for b in base]
    rest = n - sum(base[:-1])
    if len(base) == 1 or rest > 0:
        return base[:-1] + [rest]
    out = [n * b // (sum(base) or 1) for b in base]
    out[-1] += n - sum(out)
    return out


# 協議書「AI學習系統使用權限」的科目勾選：(考試代號, 協議書上的名稱)，空格名稱是「AI學習系統 多益」…
AI_EXAMS = (('toeic', '多益'), ('ielts', '雅思'), ('toefl', '托福'), ('jlpt', '日檢'), ('topik', '韓檢'), ('basic', '英文零基礎'), ('general', '一般英文'))
AI_LABEL = 'AI學習系統 '
AI_START, AI_END = 'AI學習系統開始日', 'AI學習系統結束日'      # 舊版整段共用的使用期間（已簽署的舊協議書還有）
AI_LANG = {'toeic': '英文', 'ielts': '英文', 'toefl': '英文', 'basic': '英文', 'general': '英文', 'jlpt': '日文', 'topik': '韓文'}
ai_start = lambda n: f'{AI_LABEL}{n}開始日'      # 每科一列：使用期間、開通程度、開通功能（使用者要求「每科的日期跟開到甚麼程度跟功能」）
ai_end = lambda n: f'{AI_LABEL}{n}結束日'
ai_item = lambda n, x: f'{AI_LABEL}{n}｜{x}'      # 那一科的一個勾選：等級（N5、3級）或功能（單字庫…）
AI_LEVELS = {'jlpt': (5, 4, 3, 2, 1), 'topik': (1, 2, 3, 4, 5, 6)}
AI_LV_NAME = {'jlpt': lambda n: f'N{n}', 'topik': lambda n: f'{n}級'}


def ai_books(k, only=None):
    """協議書上那一科可勾的課本冊數 {空格名稱: 冊的代號}（textbook_books.py）。only＝只要這幾冊。"""
    import textbook_books
    return {ai_item(dict(AI_EXAMS)[k], f'課本{n}'): i for i, n, _lv in textbook_books.BOOKS.get(k, ()) if only is None or i in only}


# 各科可勾的功能（名稱, 功能代號）：和 accounts.OPTIONS 相同，檢查程式會比對
AI_FEATS = {'ielts': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)), ('聽說讀寫模擬考', ('exam',))),
            'toeic': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)), ('模擬考', ('mock',))),
            'toefl': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)), ('模擬考', ('mock',))),
            'topik': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)), ('TOPIK I 模考', ('mock1',)), ('TOPIK II 模考', ('mock2',))),
            'jlpt': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)), ('模擬考', ('mock',))),
            'basic': (('學發音', ('phonics',)), ('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',))),
            'general': (('單字庫', ('learn',)), ('背單字神器', ('vocab_quiz',)))}
AI_FEATS_OLD = {'jlpt': (('A 單字庫與背單字神器', ('learn', 'vocab_quiz')), ('B 模考', ('mock',)))}      # 2026-12-26 以前的名稱：已簽署的協議書仍是這樣寫，要認得
AI_MOCK_ROW = {'toeic': '多益模考', 'ielts': '雅思模考', 'toefl': '托福模考', 'jlpt': '日檢模考', 'topik': '韓檢模考'}      # 課程表「AI學習系統模考」的列


def plan_exams(plan):
    """班別含的科目 → AI學習系統要開的考試 {考試代號: 等級清單或 None（全部）}。
    日韓文依方案的級數：方案列的級數與比它簡單的級數（只有發音課＝最初級）；雅思口說一對一不是 AI學習系統的科目。"""
    out, top = {}, {}
    if not plan:
        return out
    for s in cls.q('SELECT s.name, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=?', (plan['id'],)):
        k = cls.course_key_of_subject(s['name'], s['grp'])
        if not k:
            continue
        ex = cls.EXAM_OF_COURSE[k]
        out.setdefault(ex, None)
        lv = cls.subject_level(s)
        if lv:
            top[ex] = max(top.get(ex, 0), lv[1] // 10)
    for ex, n in top.items():
        n = max(n, 1)
        out[ex] = [x for x in range(5, 0, -1) if x >= 6 - n] if ex == 'jlpt' else list(range(1, n + 1))
    return out


def months_of(start, end):
    return next((m for m in range(1, 61) if end and cls.plan_end(start, m, 0) == end), None)


def rows_of(plan):
    """班別含的科目對到協議書課程表的哪幾列：{'日文N5': 堂數或 None（不限）}。發音課是贈送的，不列。"""
    out, en = {}, []
    for s in cls.q('SELECT ps.quota, s.name, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=? ORDER BY s.sort, s.id', (plan['id'],)):
        lv = cls.subject_level(s)
        if lv and lv[1]:
            k = f'日文N{6 - lv[1] // 10}' if lv[0] == '日文' else f'韓文{lv[1] // 10}級'
            old = out.get(k, 0)
            out[k] = None if s['quota'] is None or old is None else old + s['quota']
        elif s['grp'] == '英文':
            en.append(s)
        elif s['grp'] == cls.SPEAKING_GRP:
            out[SPEAK_ROW] = s['quota']
    if en:
        n = plan['name']
        k = ('雅思課程' if re.search(r'IELTS|雅思', n, re.I) else '托福課程' if re.search(r'TOEFL|托福|(?<![A-Z])TF(?![A-Z])', n, re.I) else
             '會話課程' if all(s['name'] == 'Conversation' for s in en) else '全方位課程')
        out[k] = None if any(s['quota'] is None for s in en) else sum(s['quota'] for s in en)
    return out


def auto_cards(plan_id, start, end, langs=None):
    """這個班別加進去會變成哪幾張方案卡（自動算的補課期限、語言），只試算、不寫入。"""
    c = cls.conn()
    try:
        cid = cls.give_plan(c, -1, plan_id, start, end, by='試算')
        for x in _cards(c, -1, cid):
            d = (langs or {}).get(card_lang(c, x['id']))
            if d:
                c.execute('UPDATE cards SET start_date=?, end_date=? WHERE id=?', (d[0].isoformat(), d[1].isoformat() if d[1] else None, x['id']))
        return [dict(x, grp=card_lang(c, x['id'])) for x in _cards(c, -1, cid)]
    finally:
        c.rollback()
        c.close()


def _cards(c, lid, first):
    return c.execute(f'SELECT cards.*, {cls.CARD_UNTIL} AS until, {cls.CARD_BY_TIME} AS timed FROM cards WHERE learner_id=? AND id>=? ORDER BY id', (lid, first)).fetchall()


def card_lang(c, card_id):
    gs = {r['grp'] for r in c.execute('SELECT DISTINCT s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=? AND COALESCE(cs.lent,0)=0', (card_id,))}
    return next((g for g in (*LANGS, cls.SPEAKING_GRP) if g in gs), '')


def fill(fs, v, plan, start, end, old=None, langs=None, lessons=None):
    """回新的填寫內容：帶入課程名稱、期間、堂數、補課期間。old＝原本選的班別（換班別時清掉它帶入的列）。只動有對應名稱的空格。
    langs＝雙修各語言的 {語言: (開始日, 結束日)}，這時 start、end 是最早開始日與最晚結束日。
    lessons＝工作人員手動輸入的 {語言: 總堂數}，寫進該語言的各列。"""
    v = dict(v)
    langs = langs or {}
    end = end or (None if langs else cls.plan_end(start, plan['months'], plan['days']))
    put = {}
    for g, (s, e) in langs.items():
        put.update({f'{g}修業開始日': s.isoformat(), f'{g}修業結束日': e.isoformat() if e else '', f'{g}開課日': s.isoformat()})
    if not old or old['id'] != plan['id']:
        for k in (rows_of(old) if old else {}):
            put.update({f'{k} 權限': '', cnt(k): '', f'{k} 月數': ''})
        for k, n in rows_of(plan).items():
            put.update({f'{k} 權限': '1', cnt(k): '不限' if n is None else str(n) if n else ''})
    rows = rows_of(plan)
    for g, n in (lessons or {}).items():
        ks = [k for k in rows if row_lang(k) == g]
        for k, x in zip(ks, spread([rows[k] for k in ks], n) if ks else []):
            put.update({f'{k} 權限': '1', cnt(k): str(x) if x else ''})
    each = {g: months_of(*d) for g, d in langs.items()}
    months = months_of(start, end) if len(set(each.values())) != 1 else next(iter(each.values()))      # 雙修各語言月數相同就寫那個月數
    for k in rows_of(plan):
        put[f'{k} 月數'] = str(each.get(row_lang(k), months) or '')
    put['課程期限（月）'] = str(months or '')
    # AI學習系統：依班別的科目勾好（換班別時先清掉原班別帶入的），使用期間帶入修業期間；工作人員可以再改
    names = dict(AI_EXAMS)
    if not old or old['id'] != plan['id']:
        for ex in (plan_exams(old) if old else {}):
            put.update({AI_LABEL + names[ex]: '', AI_MOCK_ROW[ex] + ' 權限': ''})
        for ex in plan_exams(plan):
            put.update({AI_LABEL + names[ex]: '1', AI_MOCK_ROW[ex] + ' 權限': '1'})
    mk = dict(makeup_spans(plan, start, end, langs), **period_labels(start, end, langs), **ai_dates(plan, start, end, langs), **trust_dates(start))
    months_mk = makeup_months(fs, v)
    mk.update(month_spans(months_mk, end, langs))
    if old and old['id'] != plan['id'] and plan_exams(old) and not plan_exams(plan):
        mk.update({AI_START: '', AI_END: ''})
    if old and old['id'] != plan['id']:      # 換班別：原班別帶入的各科使用期間清掉（新班別也有的科目下面會重新帶入）
        mk = dict({f(names[ex]): '' for ex in plan_exams(old) for f in (ai_start, ai_end)}, **mk)
    # 同一個班別重新帶入：工作人員自己改過的補課期間保留（和原本自動算的不一樣＝改過）
    was, now = {}, {f['label']: v.get(f['id']) or '' for f in reversed(fs)}
    if old and old['id'] == plan['id']:
        t0 = terms(fs, v)
        if t0['start']:
            was = auto_labels(old, t0, months_mk)
    for k, d in mk.items():
        if not (was and now.get(k) and now[k] != was.get(k, '')):
            put[k] = d
    for f in fs:
        if f['who'] != 'o':
            continue
        if f['key'] == 'course' and (not v.get(f['id']) or (old and v[f['id']] == old['name'])):
            v[f['id']] = plan['name']
        elif f['t'] == 'date' and f['key'] in ('start', 'end'):
            v[f['id']] = start.isoformat() if f['key'] == 'start' else end.isoformat() if end else ''
        elif f['label'] in put:
            v[f['id']] = put[f['label']]
    return v


MK_KEYS = ('', '日韓文', '日文', '韓文', '英文')      # ''＝單一語言寫在開課日後面的那一組


def makeup_spans(plan, start, end, langs=None):
    """系統依方案算好的補課期間 {空格名稱: 日期}。日文、韓文合寫一欄時從最早到最晚；算時間的方案沒有補課期間＝空白。"""
    langs = langs or {}
    end = end or (None if langs else cls.plan_end(start, plan['months'], plan['days']))
    mk = {}
    for x in auto_cards(plan['id'], start, end, langs):
        last = langs[x['grp']][1] if x['grp'] in langs else end
        if x['until'] and last and x['until'] > last.isoformat():
            for g in {'', '英文'} if x['grp'] == '英文' else {'', '日韓文', x['grp']}:
                a, b = mk.get(g, ('9', ''))
                mk[g] = (min(a, (last + timedelta(days=1)).isoformat()), max(b, x['until']))
    out = {}
    for g in MK_KEYS:
        out[f'{g}補課開始日'], out[f'{g}補課結束日'] = mk.get(g, ('', ''))
    return out


def makeup_months(fs, v):
    """協議書「補課期限＿個月」填的月數 {語言（單一語言是空白）: 月數}。"""
    by = {f['label']: num(v.get(f['id'])) for f in reversed(fs) if f['label'].endswith('補課期限（月）')}
    return {g: by[g + '補課期限（月）'] for g in MK_KEYS if by.get(g + '補課期限（月）')}


def month_spans(months, end, langs=None):
    """有填補課期限幾個月：補課期間從課程結束隔天起算那幾個月（2026-12-26 使用者要求「從課程結束後開始結算，自動帶入前面我填的月數」）。
    end 是修業結束日，雙修用各語言自己的（langs）。"""
    out = {}
    for g, n in months.items():
        last = langs[g][1] if langs and g in langs else end
        if last:
            a = last + timedelta(days=1)
            out.update({f'{g}補課開始日': a.isoformat(), f'{g}補課結束日': (cls.add_months(a, n) - timedelta(days=1)).isoformat()})
    return out


PERIOD_MONTHS, PERIOD_MAX = 6, 6      # 教育局規定 6 個月為 1 期；協議書的表格有 6 期


def periods(start, end):
    """修業期間每 6 個月切一期：[(開始日, 結束日)]，最後一期到修業結束日。每期都從開始日起算，月底才不會越算越偏。"""
    out = []
    while start and end and len(out) < 60:
        a = cls.add_months(start, PERIOD_MONTHS * len(out))
        if a > end:
            break
        out.append((a, min(cls.add_months(start, PERIOD_MONTHS * (len(out) + 1)) - timedelta(days=1), end)))
    return out


def period_labels(start, end, langs=None):
    """各期課程期間與「共分幾期」（2026-12-26 使用者要求「自動用教育局的規定 6 個月為一期，依照學生上課的時間填，金額我們自己」）。
    學費、時數不帶；沒用到的期清空；超過 6 期時表格只寫得下前 6 期。"""
    ps = periods(start, end)
    out = {'共分幾期': str(len(ps)) if ps else ''}
    # 雙修：分期表每個語言各一列，各依自己的修業期間切（2026-12-26 使用者要求「如果有兩個課的話要分兩個」）
    for g, (s, e) in (langs or {'': (start, end)}).items():
        ps = periods(s, e or end)
        if g:
            out[f'{g}共分幾期'] = str(len(ps)) if ps else ''
        for i in range(PERIOD_MAX):
            a, b = ps[i] if i < len(ps) else (None, None)
            out[f'{g}第{i + 1}期開始日'], out[f'{g}第{i + 1}期結束日'] = (a.isoformat(), b.isoformat()) if a else ('', '')
    return out


def auto_labels(plan, t, months=None):
    """依協議書現在寫的期間，系統會自動帶入的空格（補課期間、各期課程期間）。plan 可以是 None（沒選班別）：只有信託期間與各期課程期間。
    months＝協議書上填的補課期限月數（makeup_months），有填的以它計算補課期間，沒填的照班別。"""
    day = cls.pdate
    langs = {g: (day(x['start']), day(x['end'])) for g, x in t.get('langs', {}).items()}
    start, end = day(t['start']), day(t['end'])
    if plan and start and not end and not langs:      # 只填了開始日：結束日照班別的期間
        end = cls.plan_end(start, plan['months'], plan['days'])
    # 各期從開課日起算（2026-12-26 使用者要求「都要依照開課日自動帶入日期」），沒填開課日用修業開始日
    first = day(t.get('open')) or start
    opens = {g: (day(t['langs'][g].get('open')) or s, e) for g, (s, e) in langs.items()}
    out = dict(trust_dates(first), **period_labels(first, end, opens))
    if plan:
        out = dict(makeup_labels(plan, t), **out, **ai_dates(plan, first, day(t['end']), opens, every=True))
    out.update(month_spans(months or {}, end, langs))
    return out


TRUST_START, TRUST_END = '信託開始日（簽約日）', '信託結束日'


def trust_dates(start):
    """信託期間：從開課日起算一年（2026-12-26 使用者要求「信託就是帶入開課日期開始起算一年」）。"""
    return {TRUST_START: start.isoformat(), TRUST_END: (cls.add_months(start, 12) - timedelta(days=1)).isoformat()} if start else {}


def ai_dates(plan, start, end, langs=None, every=False):
    """AI學習系統各科的使用期間：約定開課日～修業結束日，雙修時跟著那個語言的期間（2026-12-26 使用者要求「英文的開通期間要跟方案一樣」）。
    班別沒有對應的科目不帶；every＝另外加勾的科目（英文零基礎、一般英文…）也算，改修業期間時才會一起跟著。"""
    out, names = {}, dict(AI_EXAMS)
    iso = lambda d: d.isoformat() if d else ''
    for ex in (names if every else plan_exams(plan)):
        a, b = (langs or {}).get(AI_LANG[ex]) or (start, end)
        out.update({ai_start(names[ex]): iso(a), ai_end(names[ex]): iso(b)})
    if out:
        out.update({AI_START: iso(start), AI_END: iso(end)})
    return out


def makeup_labels(plan, t):
    """依協議書現在寫的期間（terms 的結果）算補課期間。"""
    langs = {g: (cls.pdate(x['start']), cls.pdate(x['end'])) for g, x in t.get('langs', {}).items()}
    return makeup_spans(plan, cls.pdate(t['start']), cls.pdate(t['end']), langs)


# ---- 協議書 → 學員的方案 ----

def same_cards(c, lid, plan_id, t):
    """學員已有同一個班別、期間重疊的方案（櫃台先手動加過）。"""
    return [x for x in c.execute('SELECT * FROM cards WHERE learner_id=? AND plan_id=? AND active=1 ORDER BY id', (lid, plan_id)).fetchall()
            if (not x['end_date'] or x['end_date'] >= t['start']) and (not t['end'] or (x['start_date'] or '') <= t['end'])]


def add(c, lid, plan_id, t, by):
    """加入方案並套用協議書的內容。回 (方案卡 id 清單, 沒辦法自動套用的說明)。"""
    cid = cls.give_plan(c, lid, plan_id, cls.pdate(t['start']), cls.pdate(t['end']), by=by)
    if not cid:
        return [], []
    ids = [x['id'] for x in _cards(c, lid, cid)]
    return ids, apply(c, lid, ids, t, by)


def with_sound(n, subs, g=''):
    """協議書寫的堂數 → (學員方案的總堂數, 其中的發音課堂數)。發音課是贈送的，協議書的級數列沒有它：級數列照班別寫時另外加上；
    寫的合計已經達到班別含發音課的總數（例如 1 級 60＋發音 6 直接寫成 66），就是已經含在裡面，不再加一次。"""
    rows = [x for x in subs if not g or x['grp'] == g]
    sound = sum(x['quota'] or 0 for x in rows if '發音' in x['name'])
    full = sum(x['quota'] or 0 for x in rows)
    return (n if n >= full else n + sound), sound


def apply(c, lid, ids, t, by, old=None):
    """把協議書寫的內容套到方案卡；old＝上次錄入的內容，只更新有改的項目（工作人員之後的調整才不會被蓋掉）。"""
    changed = lambda k: old is None or old.get(k) != t[k]
    cards = [x for x in (c.execute('SELECT * FROM cards WHERE id=? AND learner_id=? AND deleted_at IS NULL', (i, lid)).fetchone() for i in ids) if x]
    if not cards:
        return ['先前錄入的方案已不存在，請至學員頁確認']
    lang = {x['id']: card_lang(c, x['id']) for x in cards}
    warn, done = [], []
    if old is not None or t.get('langs'):
        moved = {}
        for x in cards:
            s, e, _ = span(t, lang[x['id']])
            if old is None:      # 雙修剛加進來：各語言改成自己的期間，沒寫結束日的照班別算
                p = c.execute('SELECT months, days FROM plans WHERE id=?', (x['plan_id'],)).fetchone()
                last = cls.plan_end(cls.pdate(s), p['months'], p['days']) if p and not e else None
                e = e or (last.isoformat() if last else '')
                same = (s, e) == (x['start_date'], x['end_date'] or '')
            else:
                s0, e0, _ = span(old, lang[x['id']])
                same = s == s0 and (e == e0 or not e)
            if not same:
                c.execute('UPDATE cards SET start_date=?, end_date=COALESCE(?, end_date) WHERE id=?', (s, e or None, x['id']))
                moved[lang[x['id']]] = f"{s} ～ {e or '照原方案'}"
        if moved:
            done.append('期間 ' + ('、'.join(f'{g} {d}' for g, d in moved.items()) if t.get('langs') else next(iter(moved.values()))))
    if changed('gift') or changed('gift_for') or old is None or (old.get('cloud') or 0) != t['cloud']:
        want = lang_of(t['gift_for'])
        to = cards[0] if t['gift_cloud'] or not want else next((x for x in cards if lang[x['id']] == want), None)
        if t['gift'] and not to:
            warn.append(f"贈送課程「{t['gift_for']}」{t['gift']} 堂不在此方案的科目內，請另外加入贈課方案")
        if t['cloud'] or (t['gift'] and to) or (old and not t['gift']):
            gift = t['gift'] if to else 0
            cloud = t['cloud'] + (gift if t['gift_cloud'] else 0)      # 雲端課＝只有看雲端課程能扣，報到（實體、線上）用不到
            c.execute(f"UPDATE cards SET gift=0, gift_cloud=0 WHERE id IN ({','.join('?' * len(cards))})", [x['id'] for x in cards])
            if gift and not t['gift_cloud']:
                c.execute('UPDATE cards SET gift=? WHERE id=?', (gift, to['id']))
            if cloud:
                c.execute('UPDATE cards SET gift_cloud=? WHERE id=?', (cloud, cards[0]['id']))
            if not t['gift_cloud'] and (gift or changed('gift')):
                done.append(f'贈課 {gift} 堂')
            if cloud or (old and (old.get('cloud') or old.get('gift_cloud'))):
                done.append(f'雲端課 {cloud} 堂（僅限觀看雲端課程）')
    for g, n in t['lessons'].items():
        if old is not None and old['lessons'].get(g) == n:
            continue
        x = next((x for x in cards if lang[x['id']] == g), None) if g else cards[0] if len(cards) == 1 else None
        card = c.execute('SELECT * FROM cards WHERE id=?', (x['id'],)).fetchone() if x else None
        pools = cls.group_pools(c, card) if card else []
        pool = next((p for p in pools if p['key'] == g), None) if g else pools[0] if len(pools) == 1 else None
        if not pool:
            warn.append(f'協議書寫{g} {n} 堂，但此方案' + (f'的{g}不限堂數或算時間' if card else f'沒有{g}課程') + '，堂數未套用')
            continue
        want, sound = with_sound(n, c.execute('SELECT cs.quota, s.name, s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id '
                                              'WHERE cs.card_id=? AND COALESCE(cs.lent,0)=0', (card['id'],)).fetchall(), g)
        if want != pool['paid']:
            cls.set_group_total(c, card, pool['key'], want + pool['gift'])
            done.append(f"{g}總堂數 {pool['paid']} → {want} 堂（協議書 {n} 堂" + ('，另加班別贈送的發音課）' if want != n else '）'))
    for g, d in t['makeup'].items():
        if old is not None and old['makeup'].get(g) == d:
            continue
        for x in _cards(c, lid, min(ids)):
            mine = (lang[x['id']] == g if g else lang[x['id']] not in t['makeup']) or (g == '日韓文' and lang[x['id']] != '英文' and lang[x['id']] not in t['makeup'])
            if x['id'] in ids and mine and x['end_date'] and x['until'] != d:
                if d < x['end_date']:
                    warn.append(f'協議書的{g}補課結束日早於方案結束日，補課期限未套用')
                    continue
                c.execute('UPDATE cards SET makeup_end=? WHERE id=?', (d, x['id']))
                done.append(f'{g}補課期限 {d}')
    opened = {}
    for x in cards:
        d = span(t, lang[x['id']])[2]
        if d and (old is None or span(old, lang[x['id']])[2] != d):
            note = re.sub(r'協議書開課日 \d{4}-\d\d-\d\d', '', x['note'] or '').strip()
            c.execute('UPDATE cards SET note=? WHERE id=?', ((f"協議書開課日 {d}\n{note}").strip(), x['id']))
            opened[lang[x['id']]] = d
    if opened:
        done.append('開課日 ' + ('、'.join(f'{g} {d}' for g, d in opened.items()) if t.get('langs') else t['open']))
    if done:
        cls.log(c, lid, '方案', ('協議書重新簽署，方案更新：' if old is not None else '方案依協議書內容調整：') + '、'.join(done), by=by)
    return warn


def summary(t, plan=None):
    """畫面用：將錄入的內容。"""
    line = lambda x: f"{x['start'] or '未填開始日'} ～ {x['end'] or '依班別設定'}"
    out = [(f'{g}期間', line(x) + (f"，開課日 {x['open']}" if x['open'] else '')) for g, x in t.get('langs', {}).items()] or [('期間', line(t))]
    if t['open']:
        out.append(('開課日', t['open']))
    if t['lessons']:
        out.append(('堂數', '、'.join(f'{g} {n} 堂'.strip() for g, n in t['lessons'].items())))
        subs = cls.q('SELECT ps.quota, s.name, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=?', (plan['id'],)) if plan else []
        tot = [(g, *with_sound(n, subs, g)) for g, n in t['lessons'].items()]
        if any(x for _g, _n, x in tot):      # 有贈送發音課的班別：先看得到學員方案會是幾堂
            out.append(('錄入學員', '、'.join(f'{g}總堂數 {n} 堂'.strip() + (f'（含發音課 {x} 堂）' if x else '') for g, n, x in tot)))
    if t['gift']:
        out.append(('贈課', f"{t['gift_for'] or '同方案科目'} {t['gift']} 堂"))
    if t['cloud']:
        out.append(('雲端課', f"{t['cloud']} 堂（僅限觀看雲端課程，不可用於實體課程）"))
    if t['makeup']:
        out.append(('補課至', '、'.join(f'{g} {d}'.strip() for g, d in t['makeup'].items())))
    return out
