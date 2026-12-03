"""多益 TOEIC Listening & Reading 模擬考：Part 1～7 分開練，每個 Part 有多回（第 1 回起 P1-1、P1-2…）。

題庫是純文字檔（格式見 toeic_mock/README.md），一個 Part 的一回一個檔：toeic_mock/P3-2.txt＝Part 3 第 2 回。
比照正式多益（2018 年起的新制題型）：
- 聽力：Part 1 照片描述 6 題、Part 2 應答問題 25 題、Part 3 簡短對話 39 題（13 組）、Part 4 簡短獨白 30 題（10 組）
- 閱讀：Part 5 句子填空 30 題、Part 6 段落填空 16 題（4 篇）、Part 7 閱讀理解 54 題（單篇 29、雙篇 10、三篇 15）
題號也照正式考卷（Part 3 從 32 號開始…Part 7 是 147～200 號），同一回的 Part 1～7 合起來就是一份完整的 200 題模考，
七個 Part 都考過會依答對題數換算參考分數（標明只是參考）。

聽力錄音：題庫裡的台詞由伺服器用 edge-tts 產生（和官網迷你模考一樣共用 word_audio 的快取），一句一個音檔，
網址只有編號、不含文字，作答時看不到原文。美、英、澳、加四種口音（說話者代號 W-Am、M-Br、W-Au、M-Cn…，見 VOICES）。
有人打開聽力頁就在背景把整份錄音先產生好（warm_audio）；前端某句載不到會自動重試，仍失敗就停在那句、再按一次接著播。
比照正式考試錄音只播一次；交卷後的檢討頁每題都能重聽，也看得到原文。

交卷後同一頁變成檢討：正解、自己選的、中文解析、聽力原文；答錯的題目可以「問 AI 老師」（ai_tutor.py），
另外有錯題本（/toeic-mock/<id>/mistakes），列出每一回最近一次答錯的題目。

權限：多益的功能 mock（後台審核頁「模擬考」），開哪幾回在「模考開放的回數」逐回勾選（access 的 mock_open，
例如 ["P1-1", "P5-2"]，判斷用 exams.open_mock_tests）；沒有逐回設定過的學生，開了 mock 就每一回都能考。
"""
import json
import os
import re
import threading
from datetime import datetime

import time

from flask import Blueprint, abort, jsonify, redirect, render_template, request, send_file, session, url_for
from markupsafe import Markup

bp = Blueprint('toeic_mock', __name__, url_prefix='/toeic-mock')
_ = {}

ROOT = os.path.dirname(os.path.abspath(__file__))
BANK_DIR = os.path.join(ROOT, 'toeic_mock')
LETTERS = 'ABCD'

# 正式多益各 Part：名稱、題數、第一題的題號、每題選項數、聽力或閱讀、建議作答時間（分鐘，閱讀才有）
PARTS = {
    1: dict(name='照片描述', en='Photographs', count=6, start=1, options=4, skill='listening'),
    2: dict(name='應答問題', en='Question-Response', count=25, start=7, options=3, skill='listening'),
    3: dict(name='簡短對話', en='Conversations', count=39, start=32, options=4, skill='listening', sets=13),
    4: dict(name='簡短獨白', en='Talks', count=30, start=71, options=4, skill='listening', sets=10),
    5: dict(name='句子填空', en='Incomplete Sentences', count=30, start=101, options=4, skill='reading', minutes=11),
    6: dict(name='段落填空', en='Text Completion', count=16, start=131, options=4, skill='reading', minutes=9, sets=4),
    7: dict(name='閱讀理解', en='Reading Comprehension', count=54, start=147, options=4, skill='reading',
            minutes=55),
}
SKILL_ZH = {'listening': '聽力', 'reading': '閱讀'}
# 模擬考首頁的大卡片（比照雅思模擬考首頁）：圖示與一句說明
CARDS = {
    1: ('image', '看照片聽四個敘述，選最符合的'),
    2: ('speech', '聽問句選最適當的回應'),
    3: ('users', '聽兩三人對話，每段三題'),
    4: ('megaphone', '聽廣播、留言、演講，每段三題'),
    5: ('pencil', '單句挑字彙與文法'),
    6: ('file', '短文裡的字詞與句子填空'),
    7: ('book-open', '單篇、多篇文章閱讀理解'),
}

# 說話者代號 → edge-tts 語音。比照正式多益的美（Am）、英（Br）、澳（Au）、加（Cn）四種口音，W 女、M 男
VOICES = {
    'N': 'en-US-ChristopherNeural',     # 旁白（題號、指示、Part 3／4 的題目）
    'W-Am': 'en-US-JennyNeural', 'W-Am2': 'en-US-MichelleNeural',
    'M-Am': 'en-US-GuyNeural', 'M-Am2': 'en-US-EricNeural',
    'W-Br': 'en-GB-SoniaNeural', 'W-Br2': 'en-GB-LibbyNeural',
    'M-Br': 'en-GB-RyanNeural', 'M-Br2': 'en-GB-ThomasNeural',
    'W-Au': 'en-AU-NatashaNeural', 'M-Au': 'en-AU-WilliamMultilingualNeural',
    'W-Cn': 'en-CA-ClaraNeural', 'M-Cn': 'en-CA-LiamNeural',
}
ACCENT_ZH = {'Am': '美國', 'Br': '英國', 'Au': '澳洲', 'Cn': '加拿大'}

# 每題作答時間（秒），比照正式考試：Part 1、2 約 5 秒；Part 3、4 每題唸完後 8 秒
ANSWER_PAUSE = {1: 5, 2: 5, 3: 8, 4: 8}

# 錄音開頭的說明（自己寫的，不是官方指示語）
INTRO = {
    1: 'Part 1. For each question, you will see a photograph in your test book and hear four statements. '
       'Choose the statement that best describes the photograph. The statements will be spoken only once.',
    2: 'Part 2. You will hear a question or statement followed by three responses. '
       'Choose the best response. Everything will be spoken only once and will not be printed in your test book.',
    3: 'Part 3. You will hear some conversations between two or more people. '
       'After each conversation, you will hear three questions. Choose the best answer to each question. '
       'The conversations will be spoken only once.',
    4: 'Part 4. You will hear some talks given by a single speaker. '
       'After each talk, you will hear three questions. Choose the best answer to each question. '
       'The talks will be spoken only once.',
}


def tid(part, rnd):
    """一回的代號，也是題庫檔名：P3-2＝Part 3 第 2 回。"""
    return f'P{part}-{rnd}'


def parse_tid(key):
    m = re.fullmatch(r'P([1-7])-(\d+)', key or '')
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


# ---------------------------------------------------------------------------
# 題庫文字檔 → 結構
# ---------------------------------------------------------------------------

def blanks(text):
    """題庫裡的空格：Part 5 的 ____ 變成「-------」，Part 6 的 {131} 變成標了題號的空格。"""
    text = re.sub(r'_{3,}', '<span class="blank5">-------</span>', text)
    return re.sub(r'\{(\d{3})\}', r'<span class="blank6">-- \1 --</span>', text)


def mk(text):
    """題庫裡的 HTML（表格、<b>、<br>）原樣顯示；題庫是自己寫的，不是學生輸入。"""
    return Markup(blanks(text))


def plain(text):
    """拿掉 HTML，給語音合成與 AI 老師用。"""
    text = re.sub(r'\{(\d{3})\}', r'(\1)', str(text))
    text = re.sub(r'_{3,}', '-------', text)
    text = re.sub(r'<br\s*/?>|</tr>|</p>|</div>|</li>', '\n', text)
    text = re.sub(r'</t[dh]>', ' | ', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('&amp;', '&').replace('&nbsp;', ' ').replace('&mdash;', '—')
    return re.sub(r'[ \t]+', ' ', text).strip()


def parse(text):
    """把題庫文字檔轉成 dict。格式錯誤丟 ValueError（tools/check_toeic_mock.py 會全部檢查）。"""
    test = {'groups': []}
    group = q = None

    def new_group(kind='', graphic=''):
        g = {'kind': kind, 'graphic': graphic, 'docs': [], 'graphics': [], 'cues': [], 'items': []}
        test['groups'].append(g)
        return g

    for ln, raw in enumerate(text.split('\n'), 1):
        line = raw.rstrip()
        if not line.strip() or line.startswith('//'):
            continue
        head, rest = line[0], line[1:].strip()
        try:
            if line.startswith('@test'):
                part, rnd = [int(x) for x in line[5:].split('｜')[:2]]
                test.update(part=part, round=rnd)
            elif line.startswith('@img'):
                q['img'] = line[4:].strip()
            elif head == '#':
                parts = [x.strip() for x in rest.split('｜')]
                group = new_group(parts[0], parts[1] if len(parts) > 1 else '')
                q = None
            elif head == '>':
                who, said = rest.split(':', 1)
                who = who.strip()
                if who not in VOICES:
                    raise ValueError(f'說話者代號 {who} 不認得（可用：{"、".join(VOICES)}）')
                group = group or new_group()
                group['cues'].append({'v': who, 't': said.strip()})
            elif head == '|':
                group = group or new_group()
                if rest.startswith('@doc'):
                    group['docs'].append({'label': rest[4:].strip(), 'lines': []})
                else:
                    if not group['docs']:
                        group['docs'].append({'label': '', 'lines': []})
                    group['docs'][-1]['lines'].append(rest)
            elif head == '~':
                group = group or new_group()
                group['graphics'].append(rest)
            elif head == 'Q':
                group = group or new_group()
                q = {'stem': rest, 'options': [], 'answer': 0, 'explain': [], 'voice': [], 'say': '', 'img': ''}
                group['items'].append(q)
            elif head == 'V':
                q['voice'] = rest.split()
                for v in q['voice']:
                    if v not in VOICES:
                        raise ValueError(f'說話者代號 {v} 不認得')
            elif head == 'S':
                q['say'] = rest
            elif head == 'A':
                if rest.endswith('*'):
                    rest = rest[:-1].rstrip()
                    if q['answer']:
                        raise ValueError('一題只能有一個正解（*）')
                    q['answer'] = len(q['options']) + 1
                q['options'].append(rest)
            elif head == '=':
                q['explain'].append(rest)
            else:
                raise ValueError(f'看不懂：{line[:30]}')
        except (AttributeError, TypeError) as e:
            raise ValueError(f'第 {ln} 行：前面少了題目（Q）或題組（#）：{e}')
        except ValueError as e:
            raise ValueError(f'第 {ln} 行：{e}')
    part = test.get('part')
    if part not in PARTS:
        raise ValueError('第一行要寫 @test Part｜回數')
    n = PARTS[part]['start'] - 1
    for g in test['groups']:
        for it in g['items']:
            n += 1
            it['n'] = n
        g['first'] = g['items'][0]['n'] if g['items'] else None
        g['last'] = g['items'][-1]['n'] if g['items'] else None
    test['questions'] = [it for g in test['groups'] for it in g['items']]
    test['total'] = len(test['questions'])
    return test


_cache = {}


def rounds(part):
    """某個 Part 有哪幾回（看 toeic_mock/ 裡有哪些檔），由小到大。"""
    found = []
    if os.path.isdir(BANK_DIR):
        for name in os.listdir(BANK_DIR):
            m = re.fullmatch(rf'P{part}-(\d+)\.txt', name)
            if m:
                found.append(int(m.group(1)))
    return sorted(found)


def load(part, rnd):
    """讀某個 Part 某一回；沒有題庫檔回傳 None。檔案改過會重新讀。"""
    key = tid(part, rnd)
    path = os.path.join(BANK_DIR, key + '.txt')
    if not os.path.exists(path):
        return None
    mtime = os.path.getmtime(path)
    if _cache.get(key, (0, None))[0] != mtime:
        with open(path, encoding='utf-8') as f:
            test = parse(f.read())
        test['id'] = key
        test['info'] = PARTS[test['part']]
        test['timeline'] = timeline(test) if test['info']['skill'] == 'listening' else []
        _cache[key] = (mtime, test)
    return _cache[key][1]


# ---------------------------------------------------------------------------
# 聽力：整段錄音的播放順序（一句一個音檔＋停頓）
# ---------------------------------------------------------------------------

def _range(g):
    return f"Questions {g['first']} through {g['last']}"


def group_intro(g):
    """Part 3、4 每組開頭的旁白：「Questions 32 through 34 refer to the following conversation (and price list).」"""
    kind = g['kind'] or 'conversation'
    extra = f" and {g['graphic']}" if g['graphic'] else ''
    return f"{_range(g)} refer to the following {kind}{extra}."


def timeline(test):
    """回傳整段錄音的播放清單：[{'v': 語音代號, 't': 文字, 'q': 題號或 None, 'g': 題組序號}, {'pause': 秒}, …]。
    每一題另外記下自己用到哪幾句（q['clips']），檢討頁可以單獨重聽。"""
    part = test['part']
    out = []

    def say(v, t, q=None, gi=None):
        out.append({'v': v, 't': plain(t), 'q': q, 'g': gi})
        return len(out) - 1

    def pause(s):
        out.append({'pause': s})

    say('N', INTRO[part])
    pause(2)
    for gi, g in enumerate(test['groups']):
        if part in (1, 2):
            for it in g['items']:
                clips = []
                if part == 1:
                    clips.append(say('N', f"Number {it['n']}. Look at the picture marked number {it['n']} "
                                          f"in your test book.", it['n'], gi))
                    pause(1)
                    v = it['voice'][0] if it['voice'] else 'M-Am'
                else:
                    clips.append(say('N', f"Number {it['n']}.", it['n'], gi))
                    pause(0.5)
                    asker = it['voice'][0] if it['voice'] else 'W-Am'
                    clips.append(say(asker, it['say'], it['n'], gi))
                    pause(1)
                    v = it['voice'][1] if len(it['voice']) > 1 else 'M-Br'
                for i, o in enumerate(it['options']):
                    clips.append(say(v, f'{LETTERS[i]}. {o}', it['n'], gi))
                    pause(0.8)
                it['clips'] = clips
                pause(ANSWER_PAUSE[part])
        else:
            start = len(out)
            intro = say('N', group_intro(g), g['first'], gi)
            pause(1)
            talk = [intro] + [say(c['v'], chunk, g['first'], gi) for c in g['cues'] for chunk in chunks(c['t'])]
            pause(1.5)
            for it in g['items']:
                ask = say('N', f"{it['n']}. {plain(it['stem'])}", it['n'], gi)
                it['clips'] = talk + [ask]
                pause(ANSWER_PAUSE[part])
            g['clip_range'] = (start, len(out))
    return out


def chunks(text, limit=280):
    """一個人連續說很長（Part 4 的獨白）時，照句子切成幾段，每段不超過 limit 字，產生音檔比較快、也比較不會逾時。"""
    out = []
    for s in re.split(r'(?<=[.!?])\s+', plain(text)):
        if out and len(out[-1]) + len(s) + 1 <= limit:
            out[-1] += ' ' + s
        else:
            out.append(s)
    return out


def clip_of(test, i):
    """第 i 段錄音（只算說話的段落，不算停頓）回傳 (文字, 語音)。"""
    tl = test['timeline']
    if not (0 <= i < len(tl)) or 'pause' in tl[i]:
        return None
    return tl[i]['t'], VOICES[tl[i]['v']]


_warmed = set()
_warm_lock = threading.Lock()


def warm_audio(test):
    """在背景把整份聽力錄音先產生好（第一次要幾分鐘），學生按播放時就不用等。"""
    if not test or not test['timeline']:
        return
    with _warm_lock:
        if test['id'] in _warmed:
            return
        _warmed.add(test['id'])

    def run():
        import word_audio
        for c in test['timeline']:
            if 'pause' in c:
                continue
            try:
                word_audio.ensure_audio(c['t'], VOICES[c['v']], tries=2)
            except Exception as e:
                print(f'[多益模考] 預先產生錄音失敗（{test["id"]}）：{e!r}')
                _warmed.discard(test['id'])     # 下次有人開頁面再試
                return
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------------------
# 批改與分數
# ---------------------------------------------------------------------------

def grade(test, form):
    """回傳 (作答 {題號: 選項 1～4，0＝沒作答}, 答對題數)。"""
    answers, correct = {}, 0
    for it in test['questions']:
        raw = form.get(f"q{it['n']}", '')
        given = int(raw) if raw.isdigit() and 1 <= int(raw) <= len(it['options']) else 0
        answers[str(it['n'])] = given
        if given == it['answer']:
            correct += 1
    return answers, correct


# 答對題數 → 參考分數的換算點（0～100 題，每 5 題一點，中間線性內插）。
# ETS 每次考試依難度等化、沒有公開固定的換算表；這裡取坊間流傳的多益換算對照表各區間的中間值，
# 聽力在中高分段比閱讀寬鬆（同樣答對 80 題，聽力約 385、閱讀約 365），只是參考。
SCALE_POINTS = {
    'listening': [5, 20, 35, 50, 65, 90, 115, 140, 170, 195, 225, 250, 275, 300, 325, 355,
                  385, 410, 440, 465, 495],
    'reading':   [5, 15, 25, 35, 50, 70, 95, 115, 145, 170, 195, 225, 250, 275, 300, 335,
                  365, 395, 420, 450, 495],
}


def scaled(skill, raw):
    """聽力或閱讀答對題數（0～100）換算成參考分數（5～495，取 5 的倍數），用 SCALE_POINTS 內插。"""
    pts = SCALE_POINTS[skill]
    raw = max(0, min(100, raw))
    i, rest = divmod(raw, 5)
    score = pts[i] if i >= len(pts) - 1 else pts[i] + (pts[i + 1] - pts[i]) * rest / 5
    return max(5, min(495, int(round(score / 5)) * 5))


def round_estimate(mine, rnd=None, allowed=None):
    """同一回 Part 1～7 的預估分數，邊考邊累加：mine＝{part: 最近一次作答（沒考過是 None）}。
    考過的 Part 答對題數加進聽力／閱讀的原始分數再換算，所以每多考完一個 Part，分數就往上加；
    七個 Part 都考完（complete）就是完整 200 題的預估總分。某個技能一個 Part 都還沒考，那一科是 None。"""
    parts, skills = [], {}
    for part, info in PARTS.items():
        a = mine.get(part)
        parts.append(dict(part=part, name=info['name'], skill=info['skill'], count=info['count'],
                          done=bool(a), correct=a.correct if a else 0, attempt=a,
                          open=bool(rnd and allowed and allowed(part, rnd) and load(part, rnd))))
        sk = skills.setdefault(info['skill'], dict(raw=0, total=0, done=0, parts=0))
        sk['parts'] += 1
        if a:
            sk['raw'] += a.correct
            sk['total'] += a.total
            sk['done'] += 1
    for sk_name, sk in skills.items():
        sk['score'] = scaled(sk_name, sk['raw']) if sk['done'] else None
        sk['complete'] = sk['done'] == sk['parts']
    done = sum(1 for p in parts if p['done'])
    total = sum(sk['score'] or 0 for sk in skills.values())
    return dict(rnd=rnd, parts=parts, listening=skills['listening'], reading=skills['reading'], done=done,
                complete=done == len(PARTS), total=total,
                answered=sum(p['count'] for p in parts if p['done']))


def round_summary(rnd, latest):
    """同一回 Part 1～7 都考過時，合起來就是完整的 200 題：算聽力、閱讀參考分數與總分。缺任何一個 Part 回傳 None。"""
    est = round_estimate(latest)
    if not est['complete']:
        return None
    out = {k: {'raw': est[k]['raw'], 'total': est[k]['total'], 'score': est[k]['score']}
           for k in ('listening', 'reading')}
    out['total'] = est['total']
    return out


# ---------------------------------------------------------------------------
# 正式模考：聽力（Part 1～4）、閱讀（Part 5～7）各一節，照正式考試限時
# ---------------------------------------------------------------------------
# 2026-12 使用者要求：分 Part 做沒辦法限制作答時間，正式模考把聽力、閱讀分開、照正式規範限時。
# 聽力：Part 1～4 的錄音一路連續播完（只播一次、不能暫停倒帶），播完自動交卷；
# 閱讀：Part 5～7 一起 75 分鐘倒數，時間到自動交卷。開始時間記在 session（重新整理不會重設時間），
# 作答中的選項前端存在 localStorage（重新整理不會不見）。
# 交卷時照 Part 拆成一般的 ToeicMockAttempt（同一次交卷 batch 相同），所以預估分數、錯題本、AI 解釋都照舊。
# 分 Part 練習（/P3-2）照舊保留，不限時。
SECTIONS = {
    'L': dict(key='L', name='聽力', en='Listening', parts=(1, 2, 3, 4), skill='listening', minutes=45, icon='headphones'),
    'R': dict(key='R', name='閱讀', en='Reading', parts=(5, 6, 7), skill='reading', minutes=75, icon='book-open'),
}
GRACE_SEC = 90          # 時間到自動送出可能慢幾秒（網路），伺服器多給的寬限
LISTEN_WPS = 2.6        # 估算錄音長度：每秒約唸幾個字


def sid(sec, rnd):
    return f'{sec}-{rnd}'


def section_rounds(sec):
    """這一節每個 Part 都有題庫的回數。"""
    parts = SECTIONS[sec]['parts']
    common = set(rounds(parts[0]))
    for p in parts[1:]:
        common &= set(rounds(p))
    return sorted(common)


_sec_cache = {}


def load_section(sec, rnd):
    """一節（例如 L-2＝第 2 回聽力）：各 Part 的題目，聽力另外把 Part 1～4 的錄音接成一整段（clip 編號重排）。"""
    tests = [load(p, rnd) for p in SECTIONS[sec]['parts']]
    if not all(tests):
        return None
    key = sid(sec, rnd)
    stamp = tuple(id(t) for t in tests)
    hit = _sec_cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    timeline_all, plan, offsets, seconds = [], [], {}, 0.0
    for t in tests:
        offsets[t['part']] = len(timeline_all)
        for c in t['timeline']:
            timeline_all.append(c)
            if 'pause' in c:
                plan.append({'pause': c['pause']})
                seconds += c['pause']
            else:
                plan.append({'q': c['q'], 'g': f"{t['part']}-{c['g']}"})
                seconds += len(c['t'].split()) / LISTEN_WPS + 0.25
    info = SECTIONS[sec]
    est_min = round(seconds / 60) if timeline_all else info['minutes']
    sect = dict(id=key, sec=sec, round=rnd, info=info, tests=tests, timeline=timeline_all, plan=plan,
                total=sum(t['total'] for t in tests), offsets=offsets,
                limit=(est_min + 5) * 60 if sec == 'L' else info['minutes'] * 60, est_minutes=est_min)
    _sec_cache[key] = (stamp, sect)
    return sect


def section_allowed(allowed, sec, rnd):
    return all(allowed(p, rnd) for p in SECTIONS[sec]['parts'])


def _clock_key(student_id, key):
    return f'{student_id}:{key}'


def section_clock(student_id, key, limit, start=False):
    """回傳 (開始時間, 剩幾秒)。開始時間記在 session：重新整理、換頁回來都照原本的時間算。
    超過時間又過了 30 分鐘還沒交卷（例如關掉不考了），下次開就當成重新開始。"""
    clocks = session.get('toeic_clock') or {}
    k = _clock_key(student_id, key)
    now = time.time()
    st = clocks.get(k)
    if st and now - st > limit + 1800:
        st = None
    if st is None and start:
        st = now
        clocks[k] = st
        session['toeic_clock'] = clocks
        session.modified = True
    if st is None:
        return None, limit
    return st, int(st + limit - now)


def clear_clock(student_id, key):
    clocks = session.get('toeic_clock') or {}
    if clocks.pop(_clock_key(student_id, key), None) is not None:
        session['toeic_clock'] = clocks
        session.modified = True


def section_status(latest_batches, sec, rnd):
    """這一節最近一次正式模考（整節交卷）的成績：{'raw','total','score','attempt'}，沒考過 None。"""
    b = latest_batches.get(sid(sec, rnd))
    if not b:
        return None
    raw = sum(a.correct for a in b)
    tot = sum(a.total for a in b)
    return dict(raw=raw, total=tot, score=scaled(SECTIONS[sec]['skill'], raw), attempt=b[0],
                used=b[0].used_sec)


# ---------------------------------------------------------------------------
# 頁面
# ---------------------------------------------------------------------------

def _context(student_id):
    """回傳 (學生, allowed)。allowed(part, rnd) 判斷這一回有沒有開通：要開了 mock，
    後台有逐回勾選（mock_open）時要勾到這一回；沒逐回設定過就是每一回都開。"""
    student = _['get_student'](student_id)
    exams = _['exams']
    exam = exams.use_exam('toeic')
    feats = set(exams.features_for(student, exam))
    tests = exams.open_mock_tests(student, exam)

    def allowed(part, rnd):
        return 'mock' in feats and (tests is None or tid(part, rnd) in tests)
    return student, allowed


def _latest(student_id):
    """這個學生每個 Part 每一回最近一次的作答：{(part, rnd): attempt}。"""
    A = _['Attempt']
    latest = {}
    for a in A.query.filter_by(student_id=student_id).order_by(A.id.desc()).all():
        latest.setdefault((a.part, a.rnd), a)
    return latest


def _latest_batches(student_id):
    """每一節最近一次整節交卷的作答：{'L-2': [Part 1 的作答, Part 2 的作答…]}。"""
    A = _['Attempt']
    out = {}
    rows = A.query.filter(A.student_id == student_id, A.batch.isnot(None)).order_by(A.id.desc()).all()
    for a in rows:
        sec = 'L' if PARTS[a.part]['skill'] == 'listening' else 'R'
        key = sid(sec, a.rnd)
        if key not in out:
            out[key] = [x for x in rows if x.batch == a.batch]
            out[key].sort(key=lambda x: x.part)
    return out


@bp.route('/<int:student_id>')
@bp.route('/<int:student_id>/part/<int:sel>')
def home(student_id, sel=None):
    """模擬考首頁：Part 1～7 大卡片；點進 /part/<n> 列出那個 Part 的各回。"""
    if sel is not None and sel not in PARTS:
        abort(404)
    student, allowed = _context(student_id)
    latest = _latest(student.id)
    all_rounds = sorted({r for p in PARTS for r in rounds(p)})
    parts, hidden = [], 0
    for p, info in PARTS.items():
        row = dict(part=p, **info, icon=CARDS[p][0], desc=CARDS[p][1], cells=[])
        for r in rounds(p):
            if not allowed(p, r):
                hidden += 1
                continue
            a = latest.get((p, r))
            row['cells'].append(dict(rnd=r, attempt=a))
        parts.append(row)
    full = []
    for r in all_rounds:
        mine = {p: latest.get((p, r)) for p in PARTS}
        done = sum(1 for a in mine.values() if a)
        if done:
            full.append(dict(rnd=r, done=done, est=round_estimate(mine, r, allowed)))
    wrong = sum(1 for a in latest.values() for v in [json.loads(a.answers or '{}')]
                for k, given in v.items() if _is_wrong(a, int(k), given))
    # 最近的成績（和雅思模擬考首頁一樣，列最近 6 次交卷）
    A = _['Attempt']
    recent = A.query.filter_by(student_id=student.id).order_by(A.id.desc()).limit(6).all()
    batches = _latest_batches(student.id)
    mocks = []
    for r in sorted(set(section_rounds('L')) | set(section_rounds('R'))):
        row = dict(rnd=r, secs=[])
        for sec in ('L', 'R'):
            if r not in section_rounds(sec):
                continue
            row['secs'].append(dict(sec=sec, info=SECTIONS[sec], open=section_allowed(allowed, sec, r),
                                    status=section_status(batches, sec, r)))
        if row['secs']:
            mocks.append(row)
    return render_template('toeic_mock_home.html', student=student, parts=parts, hidden=hidden, full=full,
                           mocks=mocks, sections=SECTIONS,
                           wrong=wrong, recent=recent, part_names=PARTS, any_ready=any(r['cells'] for r in parts),
                           sel=next((r for r in parts if r['part'] == sel), None))


def _is_wrong(a, n, given):
    test = load(a.part, a.rnd)
    it = next((q for q in (test or {}).get('questions', []) if q['n'] == n), None)
    return bool(it) and given != it['answer']


def _test(part, rnd, allowed):
    if part not in PARTS:
        abort(404)
    if not allowed(part, rnd):
        abort(403, description='這一回模擬考還沒開通')
    test = load(part, rnd)
    if not test:
        abort(404)
    return test


def _render(student, test, review=None):
    if test['timeline'] and not review:
        warm_audio(test)
    plan = [({'pause': c['pause']} if 'pause' in c else {'q': c['q'], 'g': c['g']}) for c in test['timeline']]
    return render_template('toeic_mock_test.html', student=student, test=test, info=test['info'], review=review,
                           mk=mk, plan=plan, letters=LETTERS, accent=ACCENT_ZH,
                           audio_base=url_for('toeic_mock.audio', student_id=student.id, key=test['id'], i=0)[:-1])


@bp.route('/<int:student_id>/P<int:part>-<int:rnd>')
def take(student_id, part, rnd):
    student, allowed = _context(student_id)
    return _render(student, _test(part, rnd, allowed))


@bp.route('/<int:student_id>/P<int:part>-<int:rnd>', methods=['POST'])
def submit(student_id, part, rnd):
    student, allowed = _context(student_id)
    test = _test(part, rnd, allowed)
    answers, correct = grade(test, request.form)
    a = _['Attempt'](student_id=student.id, part=part, rnd=rnd, answers=json.dumps(answers), correct=correct,
                     total=test['total'])
    _['db'].session.add(a)
    _['db'].session.commit()
    return redirect(url_for('toeic_mock.result', student_id=student.id, attempt_id=a.id))


def _section(sec, rnd, allowed):
    if not section_allowed(allowed, sec, rnd):
        abort(403, description='這一回模擬考還沒開通')
    sect = load_section(sec, rnd)
    if not sect:
        abort(404)
    return sect


@bp.route('/<int:student_id>/<any(L, R):sec>-<int:rnd>')
def take_section(student_id, sec, rnd):
    """正式模考的一節：聽力 Part 1～4 或閱讀 Part 5～7，照正式考試限時。"""
    student, allowed = _context(student_id)
    sect = _section(sec, rnd, allowed)
    started = request.args.get('start') == '1'
    st, left = section_clock(student.id, sect['id'], sect['limit'], start=started)
    if st is None:
        # 還沒開始：先顯示規則說明頁，按「開始」才計時
        return render_template('toeic_mock_section.html', student=student, sect=sect, intro=True, mk=mk,
                               letters=LETTERS, accent=ACCENT_ZH)
    resumed = not started
    if sec == 'L' and not resumed:
        warm_audio(sect)
    return render_template('toeic_mock_section.html', student=student, sect=sect, intro=False, mk=mk,
                           letters=LETTERS, accent=ACCENT_ZH, started=st, left=max(0, left), resumed=resumed,
                           plan=sect['plan'] if sec == 'L' and not resumed else [],
                           audio_base=url_for('toeic_mock.audio', student_id=student.id, key=sect['id'], i=0)[:-1])


@bp.route('/<int:student_id>/<any(L, R):sec>-<int:rnd>', methods=['POST'])
def submit_section(student_id, sec, rnd):
    student, allowed = _context(student_id)
    sect = _section(sec, rnd, allowed)
    st, left = section_clock(student.id, sect['id'], sect['limit'])
    used = int(time.time() - st) if st else None
    if used is not None and left < -GRACE_SEC:
        used = sect['limit']                  # 超過時間很久才送出（例如斷線），作答時間記成上限
    batch = f"{sect['id']}@{int(time.time() * 1000)}"
    first = None
    for test in sect['tests']:
        answers, correct = grade(test, request.form)
        a = _['Attempt'](student_id=student.id, part=test['part'], rnd=rnd, answers=json.dumps(answers),
                         correct=correct, total=test['total'], batch=batch, used_sec=used)
        _['db'].session.add(a)
        first = first or a
    _['db'].session.commit()
    clear_clock(student.id, sect['id'])
    return redirect(url_for('toeic_mock.section_result', student_id=student.id, attempt_id=first.id))


@bp.route('/<int:student_id>/section/<int:attempt_id>')
def section_result(student_id, attempt_id):
    """正式模考一節的檢討：各 Part 依序列出正解、解析、聽力原文，上面是這一節的分數與這一回的預估分數。"""
    student, allowed = _context(student_id)
    a = _attempt(student, attempt_id)
    if not a.batch:
        return redirect(url_for('toeic_mock.result', student_id=student.id, attempt_id=a.id))
    A = _['Attempt']
    rows = A.query.filter_by(student_id=student.id, batch=a.batch).order_by(A.part).all()
    sec = 'L' if PARTS[a.part]['skill'] == 'listening' else 'R'
    sect = _section(sec, a.rnd, allowed)
    by_part = {r.part: r for r in rows}
    reviews = []
    for test in sect['tests']:
        r = by_part.get(test['part'])
        if r:
            reviews.append(dict(test=test, attempt=r,
                                answers={int(k): v for k, v in json.loads(r.answers).items()},
                                base=url_for('toeic_mock.audio', student_id=student.id, key=test['id'], i=0)[:-1]))
    raw = sum(r.correct for r in rows)
    tot = sum(r.total for r in rows)
    latest = _latest(student.id)
    mine = {p: latest.get((p, a.rnd)) for p in PARTS}
    est = round_estimate(mine, a.rnd, allowed)
    is_latest = all(mine.get(r.part) and mine[r.part].id == r.id for r in rows)
    if is_latest:
        before = round_estimate({**mine, **{r.part: None for r in rows}})
        est['before'], est['gain'] = before['total'], est['total'] - before['total']
    return render_template('toeic_mock_section_result.html', student=student, sect=sect, reviews=reviews,
                           raw=raw, total=tot, score=scaled(sect['info']['skill'], raw), used=a.used_sec,
                           est=est, is_latest=is_latest, first=a, mk=mk, letters=LETTERS, accent=ACCENT_ZH)


def _attempt(student, attempt_id):
    a = _['db'].session.get(_['Attempt'], attempt_id)
    if not a or a.student_id != student.id:
        abort(404)
    return a


@bp.route('/<int:student_id>/result/<int:attempt_id>')
def result(student_id, attempt_id):
    student, allowed = _context(student_id)
    a = _attempt(student, attempt_id)
    test = _test(a.part, a.rnd, allowed)
    review = {'answers': {int(k): v for k, v in json.loads(a.answers).items()}, 'attempt': a,
              'estimate': _estimate_after(student.id, a, allowed)}
    return _render(student, test, review=review)


def _estimate_after(student_id, a, allowed):
    """檢討頁的「第 N 回預估分數」：用這一回各 Part 最近一次的作答算，這次作答就是最近一次時，
    另外算出「這個 Part 加進來之前」的總分，頁面從那個數字往上加到現在（gain）。"""
    latest = _latest(student_id)
    mine = {p: latest.get((p, a.rnd)) for p in PARTS}
    est = round_estimate(mine, a.rnd, allowed)
    est['this_part'] = a.part
    est['is_latest'] = bool(mine.get(a.part)) and mine[a.part].id == a.id
    if est['is_latest']:
        before = round_estimate({**mine, a.part: None})
        est['before'] = before['total']
        est['gain'] = est['total'] - before['total']
    return est


@bp.route('/<int:student_id>/audio/<key>/<int:i>')
def audio(student_id, key, i):
    """聽力錄音的第 i 段：文字只在伺服器上，由 edge-tts 產生（和單字發音共用 word_audio 的快取）。"""
    student, allowed = _context(student_id)
    m = re.fullmatch(r'L-(\d+)', key or '')
    if m:
        test = _section('L', int(m.group(1)), allowed)       # 正式模考聽力：Part 1～4 接成一整段
    else:
        part, rnd = parse_tid(key)
        if not part:
            abort(404)
        test = _test(part, rnd, allowed)
    clip = clip_of(test, i)
    if not clip:
        abort(404)
    import word_audio
    try:
        path = word_audio.ensure_audio(clip[0], clip[1], tries=2)
    except Exception as e:
        print(f'[多益模考] 產生錄音失敗（{key} 第 {i} 段）：{e!r}')
        return ('', 503)
    return send_file(path, mimetype='audio/mpeg', conditional=True, max_age=30 * 24 * 3600)


@bp.route('/<int:student_id>/mistakes')
def mistakes(student_id):
    """錯題本：每個 Part 每一回最近一次作答答錯（或沒作答）的題目，附正解、解析、聽力原文與「問 AI 老師」。"""
    student, allowed = _context(student_id)
    want = request.args.get('part', type=int)
    latest = _latest(student.id)
    groups = []
    for (part, rnd), a in sorted(latest.items()):
        if want and part != want:
            continue
        if not allowed(part, rnd):
            continue
        test = load(part, rnd)
        if not test:
            continue
        given = {int(k): v for k, v in json.loads(a.answers or '{}').items()}
        items = []
        for g in test['groups']:
            wrong = [it for it in g['items'] if given.get(it['n'], 0) != it['answer']]
            if wrong:
                items.append({'g': g, 'wrong': wrong})
        if items:
            groups.append({'test': test, 'attempt': a, 'given': given, 'sets': items,
                           'count': sum(len(s['wrong']) for s in items)})
    return render_template('toeic_mock_mistakes.html', student=student, groups=groups, want=want, parts=PARTS,
                           mk=mk, letters=LETTERS, accent=ACCENT_ZH)


def register(app, db, deps):
    """掛到主程式：建立作答紀錄的資料表、註冊路由。"""
    _.update(deps, db=db)

    class ToeicMockAttempt(db.Model):
        """多益模擬考一個 Part 一回的作答紀錄（交卷一次存一筆）。"""
        id = db.Column(db.Integer, primary_key=True)
        student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
        part = db.Column(db.Integer, nullable=False)          # 1～7
        rnd = db.Column(db.Integer, nullable=False)           # 第幾回
        answers = db.Column(db.Text)                          # {題號: 選項 1～4}（0 是沒作答）
        correct = db.Column(db.Integer, default=0)
        total = db.Column(db.Integer, default=0)
        created_at = db.Column(db.DateTime, default=datetime.utcnow)
        batch = db.Column(db.String(40))                       # 正式模考整節交卷：同一次交卷的各 Part 相同（L-2@時間）；分 Part 練習是空的
        used_sec = db.Column(db.Integer)                       # 正式模考整節的作答秒數

    _['Attempt'] = ToeicMockAttempt
    app.jinja_env.globals['toeic_speaker'] = speaker_label
    with app.app_context():
        db.create_all()
        # 舊資料庫補欄位（原本的作答紀錄不動，這兩欄是空的＝分 Part 練習）
        from sqlalchemy import text
        cols = {row[1] for row in db.session.execute(text("PRAGMA table_info(toeic_mock_attempt)"))}
        for col, ddl in (('batch', 'VARCHAR(40)'), ('used_sec', 'INTEGER')):
            if col not in cols:
                db.session.execute(text(f"ALTER TABLE toeic_mock_attempt ADD COLUMN {col} {ddl}"))
        db.session.commit()
    app.register_blueprint(bp)


def speaker_label(code):
    """W-Am → 女（美國）；N → 旁白。"""
    if code == 'N':
        return '旁白'
    m = re.fullmatch(r'([WM])-(Am|Br|Au|Cn)(\d?)', code)
    if not m:
        return code
    return f"{'女' if m.group(1) == 'W' else '男'}{m.group(3)}（{ACCENT_ZH[m.group(2)]}）"

