"""托福 TOEFL iBT 模擬考（2026 年 1 月起的新制）：閱讀、聽力各多回（第 1 回起 R-1、L-1…）。

題庫是純文字檔（格式見 toefl_mock/README.md），一個科目的一回一個檔：toefl_mock/R-2.txt＝閱讀第 2 回。
比照 ETS 公布的新制題型（正式考試是兩階段適性測驗，這裡用固定題本，題數取官方上限）：
- 閱讀 50 題（約 30 分鐘）：Complete the Words 2 篇×10 格（打字補字母）、Read in Daily Life 6 篇共 15 題、
  Read an Academic Passage 3 篇×5 題
- 聽力 47 題（約 29 分鐘）：Listen and Choose a Response 13 題、Conversation 5 組×2 題、
  Announcement 4 組×2 題、Academic Talk 4 組×4 題
成績照新制 1～6 級（0.5 一級）換算，標明只是參考。

聽力錄音：題庫台詞由伺服器用 edge-tts 產生（共用 word_audio 的快取），一句一個音檔，網址只有編號、不含文字。
美國口音男女聲（W1～W3、M1～M3，見 VOICES）。比照正式考試每組只播一次，播完才出現題目
（選出回應題播放時就出現四個回應）；前端載不到會重試，仍失敗就停在那句、再按一次接著播（同多益模擬考，PR #199 的做法）。
有人打開聽力頁就在背景把整份錄音先產生好（warm_audio）。錄音文字不能有阿拉伯數字、縮寫、符號（tools/check_toefl_mock.py 會擋），
每題的根據（題庫的 " 行）一定逐字出現在錄音裡。

交卷後同一頁變成檢討：正解、自己的答案、中文解析、聽力原文與重聽；答錯的題目可以「問 AI 老師」（ai_tutor.py），
錯題本 /toefl-mock/<id>/mistakes 列出每一回最近一次答錯的題目。

權限：托福的功能 mock（後台審核頁托福「模擬考」），開哪幾回在「模考開放的回數」逐回勾選（access 的 mock_open，
例如 ["R-1", "L-2"]，判斷用 exams.open_mock_tests）；沒有逐回設定過的學生，開了 mock 就每一回都能考。
"""
import json
import os
import re
import threading
from datetime import datetime

from flask import Blueprint, abort, redirect, render_template, request, send_file, url_for
from markupsafe import Markup, escape

bp = Blueprint('toefl_mock', __name__, url_prefix='/toefl-mock')
_ = {}

ROOT = os.path.dirname(os.path.abspath(__file__))
BANK_DIR = os.path.join(ROOT, 'toefl_mock')
LETTERS = 'ABCD'

SECTIONS = {
    'R': dict(name='閱讀', en='Reading', minutes=30, count=50, icon='book-open',
              desc='Complete the Words 補字母、Read in Daily Life 生活短文、Read an Academic Passage 學術短文'),
    'L': dict(name='聽力', en='Listening', minutes=29, count=47, icon='headphones',
              desc='Choose a Response 選出回應、Conversation 校園對話、Announcement 校園廣播、Academic Talk 學術講課'),
}

# 題組種類：(科目, 中文名, 英文名, 每組題數或 None, 組數)
KINDS = {
    'words': ('R', '補完單字', 'Complete the Words', 10, 2),
    'daily': ('R', '生活短文', 'Read in Daily Life', None, 6),
    'academic': ('R', '學術短文', 'Read an Academic Passage', 5, 3),
    'response': ('L', '選出回應', 'Listen and Choose a Response', 1, 13),
    'conversation': ('L', '校園對話', 'Listen to a Conversation', 2, 5),
    'announcement': ('L', '校園廣播', 'Listen to an Announcement', 2, 4),
    'talk': ('L', '學術講課', 'Listen to an Academic Talk', 4, 4),
}

DIRECTIONS = {
    'words': 'Fill in the missing letters in the paragraph.',
    'daily': 'Read the text and answer the questions.',
    'academic': 'Read the passage and answer the questions.',
    'response': 'Listen to the speaker and choose the best response.',
    'conversation': 'Listen to a conversation. Then answer the questions.',
    'announcement': 'Listen to an announcement. Then answer the questions.',
    'talk': 'Listen to part of a talk. Then answer the questions.',
}

# 說話者代號 → edge-tts 語音（全部美國口音；W 女、M 男）
VOICES = {
    'W1': 'en-US-JennyNeural', 'W2': 'en-US-MichelleNeural', 'W3': 'en-US-AriaNeural',
    'M1': 'en-US-GuyNeural', 'M2': 'en-US-EricNeural', 'M3': 'en-US-ChristopherNeural',
}

# 答對率 → 1～6 級（和官網托福迷你模考同一張表；只是參考）
BAND_SCALE = [(0.95, 6), (0.85, 5.5), (0.75, 5), (0.65, 4.5), (0.55, 4), (0.45, 3.5), (0.35, 3), (0.25, 2.5),
              (0.15, 2), (0.05, 1.5), (0, 1)]
CEFR = [(6, 'C2'), (5, 'C1'), (4, 'B2'), (3, 'B1'), (2, 'A2'), (1, 'A1')]


def tid(sec, rnd):
    """一回的代號，也是題庫檔名：R-2＝閱讀第 2 回。"""
    return f'{sec}-{rnd}'


def parse_tid(key):
    m = re.fullmatch(r'([RL])-(\d+)', key or '')
    return (m.group(1), int(m.group(2))) if m else (None, None)


def mk(text):
    """題庫裡的 HTML（表格、<b>、<br>）原樣顯示；題庫是自己寫的，不是學生輸入。"""
    return Markup(text)


def plain(text):
    """拿掉 HTML，給語音合成、檢查程式與 AI 老師用。"""
    text = re.sub(r'<br\s*/?>|</tr>|</p>|</div>|</li>', '\n', str(text))
    text = re.sub(r'</t[dh]>', ' | ', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('&amp;', '&').replace('&nbsp;', ' ').replace('&mdash;', '—')
    return re.sub(r'[ \t]+', ' ', text).strip()


def norm_word(s):
    return re.sub(r'[^a-z]', '', (s or '').lower())


# ---------------------------------------------------------------------------
# Complete the Words：第一句完整，第二句起每隔一個字拿掉後半段，共 10 格
# ---------------------------------------------------------------------------

def c_test(text, blanks=10):
    """回傳 [('t', 文字) 或 ('b', 單字, 保留的前半, 拿掉的後半), …] 與拿掉的單字清單。
    比照 ETS 說明：第一句保持完整，接下來每隔一個字（第 2、4、6…個字）刪掉後半段（保留 len//2 個字母）。
    只有一個字母、含大寫（專有名詞、句首）或不是純英文字母的字不挖，改挖下一個字，再繼續每隔一個字。"""
    m = re.search(r'(?<=[.!?])\s+', text)
    if not m:
        raise ValueError('Complete the Words 的段落至少要兩句')
    head, rest = text[:m.end()], text[m.end():]
    out, words = [('t', head)], []
    tokens = re.split(r'(\s+)', rest)
    want = 1          # 下一個要挖的是第幾個字（從 0 算）；第 2 個字開始
    k = -1
    for tok in tokens:
        if not tok or tok.isspace():
            out.append(('t', tok))
            continue
        k += 1
        mm = re.fullmatch(r'([^A-Za-z]*)([A-Za-z]+)([^A-Za-z]*)', tok)
        if len(words) < blanks and k >= want:
            if mm and len(mm.group(2)) >= 2 and mm.group(2).islower():
                pre, w, post = mm.groups()
                keep = len(w) // 2
                out += [('t', pre), ('b', w, w[:keep], w[keep:]), ('t', post)]
                words.append(w)
                want = k + 2
                continue
            want = k + 1    # 這個字不能挖：改挖下一個字
        out.append(('t', tok))
    if len(words) < blanks:
        raise ValueError(f'段落太短，只挖得出 {len(words)} 格（要 {blanks} 格）')
    # 合併相鄰的文字
    merged = []
    for seg in out:
        if seg[0] == 't' and merged and merged[-1][0] == 't':
            merged[-1] = ('t', merged[-1][1] + seg[1])
        elif seg != ('t', ''):
            merged.append(seg)
    return merged, words


# ---------------------------------------------------------------------------
# 題庫文字檔 → 結構
# ---------------------------------------------------------------------------

def parse(text):
    """把題庫文字檔轉成 dict。格式錯誤丟 ValueError（tools/check_toefl_mock.py 會全部檢查）。"""
    test = {'groups': []}
    group = q = None
    for ln, raw in enumerate(text.split('\n'), 1):
        line = raw.rstrip()
        if not line.strip() or line.startswith('//'):
            continue
        head, rest = line[0], line[1:].strip()
        try:
            if line.startswith('@test'):
                sec, rnd = [x.strip() for x in line[5:].split('｜')[:2]]
                test.update(section=sec, round=int(rnd))
            elif head == '#':
                parts = [x.strip() for x in rest.split('｜')]
                if parts[0] not in KINDS:
                    raise ValueError(f'題組種類 {parts[0]} 不認得（可用：{"、".join(KINDS)}）')
                group = {'kind': parts[0], 'title': parts[1] if len(parts) > 1 else '', 'docs': [], 'cues': [],
                         'items': [], 'notes': []}
                test['groups'].append(group)
                q = None
            elif head == '>':
                who, said = rest.split(':', 1)
                who = who.strip()
                if who not in VOICES:
                    raise ValueError(f'說話者代號 {who} 不認得（可用：{"、".join(VOICES)}）')
                group['cues'].append({'v': who, 't': said.strip()})
            elif head == '|':
                if rest.startswith('@doc'):
                    group['docs'].append({'label': rest[4:].strip(), 'lines': []})
                else:
                    if not group['docs']:
                        group['docs'].append({'label': '', 'lines': []})
                    group['docs'][-1]['lines'].append(rest)
            elif head == 'Q':
                q = {'type': 'mc', 'stem': rest, 'options': [], 'answer': 0, 'explain': [], 'quote': ''}
                group['items'].append(q)
            elif head == 'A':
                if q is None and group['kind'] == 'response':     # 選出回應：一組一題，不用寫 Q
                    q = {'type': 'mc', 'stem': '', 'options': [], 'answer': 0, 'explain': [], 'quote': ''}
                    group['items'].append(q)
                if rest.endswith('*'):
                    rest = rest[:-1].rstrip()
                    if q['answer']:
                        raise ValueError('一題只能有一個正解（*）')
                    q['answer'] = len(q['options']) + 1
                q['options'].append(rest)
            elif head == '"':
                q['quote'] = rest
            elif head == '=':
                if q is None:
                    group['notes'].append(rest)     # Complete the Words 每一格的解析
                else:
                    q['explain'].append(rest)
            else:
                raise ValueError(f'看不懂：{line[:30]}')
        except (AttributeError, TypeError) as e:
            raise ValueError(f'第 {ln} 行：前面少了題目（Q）或題組（#）：{e}')
        except ValueError as e:
            raise ValueError(f'第 {ln} 行：{e}')
    if test.get('section') not in SECTIONS:
        raise ValueError('第一行要寫 @test R｜回數 或 @test L｜回數')
    n = 0
    for g in test['groups']:
        if g['kind'] == 'words':
            para = ' '.join(line for d in g['docs'] for line in d['lines'])
            segs, words = c_test(para)
            g['segs'] = []
            for i, seg in enumerate(segs):
                if seg[0] == 'b':
                    note = g['notes'][len(g['items'])] if len(g['items']) < len(g['notes']) else ''
                    head, _sep, note = note.partition('｜') if '｜' in note else ('', '', note)
                    it = {'type': 'word', 'word': seg[1], 'shown': seg[2], 'missing': seg[3], 'stem': '',
                          'options': [], 'answer': seg[1], 'explain': [note.strip()] if note.strip() else [],
                          'quote': '', 'note_word': head.strip()}
                    g['items'].append(it)
                    g['segs'].append(('b', it))
                else:
                    g['segs'].append(('t', seg[1]))
        for it in g['items']:
            n += 1
            it['n'] = n
            if it['type'] == 'mc' and not it['stem'] and g['kind'] == 'response':
                it['stem'] = 'Choose the best response.'
        g['first'] = g['items'][0]['n'] if g['items'] else None
        g['last'] = g['items'][-1]['n'] if g['items'] else None
    test['questions'] = [it for g in test['groups'] for it in g['items']]
    test['total'] = len(test['questions'])
    return test


_cache = {}


def rounds(sec):
    """某個科目有哪幾回（看 toefl_mock/ 裡有哪些檔），由小到大。"""
    found = []
    if os.path.isdir(BANK_DIR):
        for name in os.listdir(BANK_DIR):
            m = re.fullmatch(rf'{sec}-(\d+)\.txt', name)
            if m:
                found.append(int(m.group(1)))
    return sorted(found)


def load(sec, rnd):
    """讀某個科目某一回；沒有題庫檔回傳 None。檔案改過會重新讀。"""
    key = tid(sec, rnd)
    path = os.path.join(BANK_DIR, key + '.txt')
    if not os.path.exists(path):
        return None
    mtime = os.path.getmtime(path)
    if _cache.get(key, (0, None))[0] != mtime:
        with open(path, encoding='utf-8') as f:
            test = parse(f.read())
        test['id'] = key
        test['info'] = SECTIONS[test['section']]
        test['clips'] = clips(test)
        _cache[key] = (mtime, test)
    return _cache[key][1]


# ---------------------------------------------------------------------------
# 聽力：每一組的錄音（一句一個音檔）
# ---------------------------------------------------------------------------

def chunks(text, limit=280):
    """一個人連續說很長（學術講課）時，照句子切成幾段，每段不超過 limit 字，產生音檔比較快、也比較不會逾時。"""
    out = []
    for s in re.split(r'(?<=[.!?])\s+', plain(text)):
        if out and len(out[-1]) + len(s) + 1 <= limit:
            out[-1] += ' ' + s
        else:
            out.append(s)
    return out


def clips(test):
    """整份錄音的清單 [{'v': 說話者, 't': 文字, 'g': 題組序號}, …]；每組記下自己用到哪幾段（g['clips']）。"""
    out = []
    for gi, g in enumerate(test['groups']):
        g['clips'] = []
        for c in g['cues']:
            for t in chunks(c['t']):
                g['clips'].append(len(out))
                out.append({'v': c['v'], 't': t, 'g': gi})
    return out


_warmed = set()
_warm_lock = threading.Lock()


def warm_audio(test):
    """在背景把整份聽力錄音先產生好（第一次要幾分鐘），學生按播放時就不用等。"""
    if not test or not test['clips']:
        return
    with _warm_lock:
        if test['id'] in _warmed:
            return
        _warmed.add(test['id'])

    def run():
        import word_audio
        for c in test['clips']:
            try:
                word_audio.ensure_audio(c['t'], VOICES[c['v']], tries=2)
            except Exception as e:
                print(f'[托福模考] 預先產生錄音失敗（{test["id"]}）：{e!r}')
                _warmed.discard(test['id'])     # 下次有人開頁面再試
                return
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------------------
# 批改與分數
# ---------------------------------------------------------------------------

def is_right(it, given):
    if it['type'] == 'word':
        g = norm_word(given)
        return bool(g) and g in (norm_word(it['missing']), norm_word(it['word']))
    return given == it['answer']


def grade(test, form):
    """回傳 (作答 {題號: 選項 1～4 或打的字母，0／''＝沒作答}, 答對題數)。"""
    answers, correct = {}, 0
    for it in test['questions']:
        raw = (form.get(f"q{it['n']}") or '').strip()
        if it['type'] == 'word':
            given = raw[:40]
        else:
            given = int(raw) if raw.isdigit() and 1 <= int(raw) <= len(it['options']) else 0
        answers[str(it['n'])] = given
        if is_right(it, given):
            correct += 1
    return answers, correct


def band(correct, total):
    """答對題數 → 1～6 級（0.5 一級）。ETS 沒有公開換算表，這裡依答對率近似，只是參考。"""
    rate = correct / total if total else 0
    return next(b for lo, b in BAND_SCALE if rate >= lo)


def cefr(b):
    return next(c for lo, c in CEFR if b >= lo)


def round_summary(latest_by_sec):
    """同一回閱讀、聽力都考過時算兩科級數與平均（新制總成績是各科平均，四捨五入到 0.5）。缺一科回傳 None。"""
    out = {}
    for sec in SECTIONS:
        a = latest_by_sec.get(sec)
        if not a:
            return None
        out[sec] = band(a.correct, a.total)
    avg = sum(out.values()) / len(out)
    out['avg'] = int(avg * 2 + 0.5) / 2
    out['cefr'] = cefr(out['avg'])
    return out


# ---------------------------------------------------------------------------
# 頁面
# ---------------------------------------------------------------------------

def _context(student_id):
    """回傳 (學生, allowed)。allowed(sec, rnd) 判斷這一回有沒有開通：要開了 mock，
    後台有逐回勾選（mock_open）時要勾到這一回；沒逐回設定過就是每一回都開。"""
    student = _['get_student'](student_id)
    exams = _['exams']
    exam = exams.use_exam('toefl')
    feats = set(exams.features_for(student, exam))
    tests = exams.open_mock_tests(student, exam)

    def allowed(sec, rnd):
        return 'mock' in feats and (tests is None or tid(sec, rnd) in tests)
    return student, allowed


def _latest(student_id):
    """這個學生每個科目每一回最近一次的作答：{(sec, rnd): attempt}。"""
    A = _['Attempt']
    latest = {}
    for a in A.query.filter_by(student_id=student_id).order_by(A.id.desc()).all():
        latest.setdefault((a.section, a.rnd), a)
    return latest


def _given(a):
    out = {}
    for k, v in json.loads(a.answers or '{}').items():
        out[int(k)] = v
    return out


def wrong_items(a):
    test = load(a.section, a.rnd)
    if not test:
        return test, []
    given = _given(a)
    return test, [it for it in test['questions'] if not is_right(it, given.get(it['n'], 0))]


@bp.route('/<int:student_id>')
@bp.route('/<int:student_id>/sec/<any(R, L, W, S):sel>')
def home(student_id, sel=None):
    """模擬考首頁：閱讀、聽力、寫作、口說大卡片；點進 /sec/<R|L|W|S> 列出那一科的各回。
    寫作、口說的資料由 toefl_ws.home_rows 給（格式相同）。"""
    import toefl_ws
    student, allowed = _context(student_id)
    latest = _latest(student.id)
    rows, hidden = [], 0
    for sec, info in SECTIONS.items():
        row = dict(sec=sec, **info, cells=[])
        for r in rounds(sec):
            if not allowed(sec, r):
                hidden += 1
                continue
            a = latest.get((sec, r))
            cell = dict(rnd=r, attempt=a, take_url=url_for('toefl_mock.take', student_id=student.id, sec=sec, rnd=r))
            if a:
                cell['review_url'] = url_for('toefl_mock.result', student_id=student.id, attempt_id=a.id)
                cell['done_text'] = f'答對 {a.correct} / {a.total} 題・{band(a.correct, a.total)} 級'
            row['cells'].append(cell)
        rows.append(row)
    ws_rows, ws_hidden, ws_bands = toefl_ws.home_rows(student, allowed)
    rows += ws_rows
    hidden += ws_hidden
    bands = {k: band(a.correct, a.total) for k, a in latest.items()}
    bands.update(ws_bands)
    full = []
    for r in sorted({r for s in SECTIONS for r in rounds(s)} | {r for s in toefl_ws.SECTIONS for r in toefl_ws.rounds(s)}):
        mine = {s: bands[(s, r)] for s in ('R', 'L', 'W', 'S') if (s, r) in bands}
        if mine:
            full.append(dict(rnd=r, bands=mine, summary=round_summary({s: latest.get((s, r)) for s in SECTIONS}),
                             overall=overall(mine)))
    wrong = sum(len(wrong_items(a)[1]) for a in latest.values())
    A = _['Attempt']
    recent = [dict(sec=a.section, rnd=a.rnd, at=a.created_at,
                   url=url_for('toefl_mock.result', student_id=student.id, attempt_id=a.id),
                   label=f'{a.correct} / {a.total}・{band(a.correct, a.total)} 級', pct=a.correct * 100 // a.total if a.total else 0)
              for a in A.query.filter_by(student_id=student.id).order_by(A.id.desc()).limit(6).all()]
    for s in toefl_ws.recent(student.id, 6):
        b = toefl_ws.sub_band(s)
        recent.append(dict(sec=s.section, rnd=s.rnd, at=s.created_at,
                           url=url_for('toefl_ws.result', student_id=student.id, sub_id=s.id),
                           label=f'{b} 級' if b is not None else '等 AI 評分', pct=(b - 1) * 20 if b is not None else None))
    recent = sorted(recent, key=lambda x: x['at'], reverse=True)[:6]
    names = {**SECTIONS, **toefl_ws.SECTIONS}
    return render_template('toefl_mock_home.html', student=student, rows=rows, hidden=hidden, full=full,
                           wrong=wrong, recent=recent, sections=names, band=band,
                           any_ready=any(r['cells'] for r in rows),
                           sel=next((r for r in rows if r['sec'] == sel), None))


def overall(bands):
    """四科都考過時的總成績：新制是四科平均，四捨五入到 0.5。缺科回傳 None。"""
    if not all(s in bands for s in ('R', 'L', 'W', 'S')):
        return None
    avg = sum(bands[s] for s in ('R', 'L', 'W', 'S')) / 4
    avg = int(avg * 2 + 0.5) / 2
    return dict(avg=avg, cefr=cefr(avg))


def _test(sec, rnd, allowed):
    if sec not in SECTIONS:
        abort(404)
    if not allowed(sec, rnd):
        abort(403, description='這一回模擬考尚未開通')
    test = load(sec, rnd)
    if not test:
        abort(404)
    return test


def _render(student, test, review=None):
    if test['clips'] and not review:
        warm_audio(test)
    return render_template('toefl_mock_test.html', student=student, test=test, info=test['info'], review=review,
                           mk=mk, letters=LETTERS, kinds=KINDS, directions=DIRECTIONS, is_right=is_right,
                           band=band, cefr=cefr, speaker=speaker_label,
                           audio_base=url_for('toefl_mock.audio', student_id=student.id, key=test['id'], i=0)[:-1])


@bp.route('/<int:student_id>/<any(R, L):sec>-<int:rnd>')
def take(student_id, sec, rnd):
    student, allowed = _context(student_id)
    return _render(student, _test(sec, rnd, allowed))


@bp.route('/<int:student_id>/<any(R, L):sec>-<int:rnd>', methods=['POST'])
def submit(student_id, sec, rnd):
    student, allowed = _context(student_id)
    test = _test(sec, rnd, allowed)
    answers, correct = grade(test, request.form)
    a = _['Attempt'](student_id=student.id, section=sec, rnd=rnd, answers=json.dumps(answers, ensure_ascii=False),
                     correct=correct, total=test['total'])
    _['db'].session.add(a)
    _['db'].session.commit()
    return redirect(url_for('toefl_mock.result', student_id=student.id, attempt_id=a.id))


def _attempt(student, attempt_id):
    a = _['db'].session.get(_['Attempt'], attempt_id)
    if not a or a.student_id != student.id:
        abort(404)
    return a


@bp.route('/<int:student_id>/result/<int:attempt_id>')
def result(student_id, attempt_id):
    student, allowed = _context(student_id)
    a = _attempt(student, attempt_id)
    test = _test(a.section, a.rnd, allowed)
    review = {'answers': _given(a), 'attempt': a}
    return _render(student, test, review=review)


@bp.route('/<int:student_id>/audio/<key>/<int:i>')
def audio(student_id, key, i):
    """聽力錄音的第 i 段：文字只在伺服器上，由 edge-tts 產生（和單字發音共用 word_audio 的快取）。"""
    student, allowed = _context(student_id)
    sec, rnd = parse_tid(key)
    if not sec:
        abort(404)
    test = _test(sec, rnd, allowed)
    if not 0 <= i < len(test['clips']):
        abort(404)
    c = test['clips'][i]
    import word_audio
    try:
        path = word_audio.ensure_audio(c['t'], VOICES[c['v']], tries=2)
    except Exception as e:
        print(f'[托福模考] 產生錄音失敗（{key} 第 {i} 段）：{e!r}')
        return ('', 503)
    return send_file(path, mimetype='audio/mpeg', conditional=True, max_age=30 * 24 * 3600)


@bp.route('/<int:student_id>/mistakes')
def mistakes(student_id):
    """錯題本：每個科目每一回最近一次作答答錯（或沒作答）的題目，附正解、解析、聽力原文與「問 AI 老師」。"""
    student, allowed = _context(student_id)
    want = request.args.get('sec')
    want = want if want in SECTIONS else None
    groups = []
    for (sec, rnd), a in sorted(_latest(student.id).items()):
        if (want and sec != want) or not allowed(sec, rnd):
            continue
        test, wrong = wrong_items(a)
        if not wrong:
            continue
        ns = {it['n'] for it in wrong}
        sets = [{'g': g, 'wrong': [it for it in g['items'] if it['n'] in ns]} for g in test['groups']]
        groups.append({'test': test, 'attempt': a, 'given': _given(a), 'sets': [s for s in sets if s['wrong']],
                       'count': len(wrong)})
    return render_template('toefl_mock_mistakes.html', student=student, groups=groups, want=want, sections=SECTIONS,
                           mk=mk, letters=LETTERS, kinds=KINDS, directions=DIRECTIONS, is_right=is_right,
                           speaker=speaker_label)


def speaker_label(code):
    """W1 → 女 1；M2 → 男 2（全部美國口音）。"""
    m = re.fullmatch(r'([WM])(\d)', code or '')
    if not m:
        return code
    return f"{'女' if m.group(1) == 'W' else '男'} {m.group(2)}"


def blank_html(it, mode, given=''):
    """Complete the Words 的一格：作答時是「保留的前半＋輸入框」，檢討時標出對錯。"""
    shown = escape(it['shown'])
    if mode == 'take':
        size = len(it['missing'])
        return Markup('<span class="cw" id="q%d" data-q="%d"><span class="cw-no">%d</span>%s'
                      '<input class="cw-in" name="q%d" maxlength="%d" style="width:%.1fch" autocomplete="off" '
                      'autocapitalize="off" spellcheck="false" aria-label="第 %d 格（%d 個字母）" placeholder="%s"></span>') % (
            it['n'], it['n'], it['n'], shown, it['n'], size + 4, size * 1.05 + 1.6, it['n'], size, '_' * size)
    ok = is_right(it, given)
    if ok:
        return Markup('<span class="cw right"><span class="cw-no">%d</span>%s<b>%s</b></span>') % (
            it['n'], shown, it['missing'])
    return Markup('<span class="cw wrong"><span class="cw-no">%d</span>%s<s>%s</s><b>%s</b></span>') % (
        it['n'], shown, given or '＿', it['missing'])


def register(app, db, deps):
    """掛到主程式：建立作答紀錄的資料表、註冊路由。"""
    _.update(deps, db=db)

    class ToeflMockAttempt(db.Model):
        """托福模擬考一個科目一回的作答紀錄（交卷一次存一筆）。"""
        id = db.Column(db.Integer, primary_key=True)
        student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
        section = db.Column(db.String(2), nullable=False)     # R 閱讀、L 聽力
        rnd = db.Column(db.Integer, nullable=False)           # 第幾回
        answers = db.Column(db.Text)                          # {題號: 選項 1～4 或打的字母}
        correct = db.Column(db.Integer, default=0)
        total = db.Column(db.Integer, default=0)
        created_at = db.Column(db.DateTime, default=datetime.utcnow)

    _['Attempt'] = ToeflMockAttempt
    app.jinja_env.globals['toefl_blank'] = blank_html
    with app.app_context():
        db.create_all()
    app.register_blueprint(bp)
