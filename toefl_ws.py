"""托福 TOEFL iBT 模擬考的寫作與口說（2026 年 1 月起的新制；閱讀、聽力在 toefl_mock.py）。

題庫一回一個 JSON：toefl_mock/W-2.json＝寫作第 2 回、toefl_mock/S-2.json＝口說第 2 回（格式見 toefl_mock/README.md）。
比照 ETS 公布的新制題型：
- 寫作（約 23 分鐘）：Build a Sentence 10 題（把詞組排成正確的句子，程式自動批改）、
  Write an Email 1 題（7 分鐘）、Write for an Academic Discussion 1 題（10 分鐘），後兩題由 AI 老師依 0～5 分評分
- 口說（約 8 分鐘）：Listen and Repeat 7 句（聽一句、照著說一次）、Take an Interview 4 題（每題 45 秒），
  錄音交卷後由 AI 老師評分（每題 0～5 分）
級數照新制 1～6 級（0.5 一級）近似換算，標明只是參考。

錄音題目（跟讀的句子、面試官的問題）由伺服器用 edge-tts 產生（共用 word_audio 的快取），網址只有編號、不含文字；
題目文字不能有阿拉伯數字、縮寫、符號（tools/check_toefl_ws.py 會擋），確保語音唸的和題目一字不差。
AI 老師沿用寫作區的設定（writing_bank）：Gemini 直接聽錄音、Claude 用瀏覽器語音辨識的逐字稿（發音是推估）。
寫作、口說的 AI 評分各每月 1 次（ai_tutor.MONTHLY_FEATURES 的 toefl_writing、toefl_speaking，和雅思一樣）。

權限沿用托福的 mock 功能與「模考開放的回數」（mock_open 裡寫 W-1、S-2…）。
"""
import difflib
import json
import os
import random
import re
import threading
from datetime import datetime

from flask import Blueprint, abort, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for

import speaking_bank
import writing_bank

bp = Blueprint('toefl_ws', __name__, url_prefix='/toefl-mock')
_ = {}

ROOT = os.path.dirname(os.path.abspath(__file__))
BANK_DIR = os.path.join(ROOT, 'toefl_mock')
AUDIO_DIR = os.path.join(ROOT, 'instance', 'toefl_speaking_audio')

SECTIONS = {
    'W': dict(name='寫作', en='Writing', minutes=23, count=12, icon='pen',
              desc='Build a Sentence 排句子、Write an Email 寫電子郵件、Academic Discussion 學術討論'),
    'S': dict(name='口說', en='Speaking', minutes=8, count=11, icon='mic',
              desc='Listen and Repeat 聽完跟讀、Take an Interview 模擬面試'),
}
EMAIL_MINUTES, DISCUSSION_MINUTES = 7, 10
INTERVIEW_SECONDS = 45
MAX_UPLOAD = 25 * 1024 * 1024


def tid(sec, rnd):
    return f'{sec}-{rnd}'


def rounds(sec):
    found = []
    if os.path.isdir(BANK_DIR):
        for name in os.listdir(BANK_DIR):
            m = re.fullmatch(rf'{sec}-(\d+)\.json', name)
            if m:
                found.append(int(m.group(1)))
    return sorted(found)


def words(text):
    return re.findall(r"[a-z]+(?:'[a-z]+)?", (text or '').lower().replace('’', "'"))


def count_words(text):
    return len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", text or ''))


def repeat_seconds(sentence):
    """跟讀每句可以說多久：比原句多一點時間（約每個字 0.5 秒＋5 秒），最少 8 秒。"""
    return max(8, round(len(words(sentence)) * 0.5) + 5)


_cache = {}


def load(sec, rnd):
    """讀寫作或口說某一回；沒有題庫檔回傳 None。檔案改過會重新讀。"""
    key = tid(sec, rnd)
    path = os.path.join(BANK_DIR, key + '.json')
    if sec not in SECTIONS or not os.path.exists(path):
        return None
    mtime = os.path.getmtime(path)
    if _cache.get(key, (0, None))[0] != mtime:
        with open(path, encoding='utf-8') as f:
            test = json.load(f)
        test.update(id=key, section=sec, round=rnd, info=SECTIONS[sec])
        (prepare_writing if sec == 'W' else prepare_speaking)(test)
        _cache[key] = (mtime, test)
    return _cache[key][1]


def prepare_writing(test):
    """Build a Sentence：每題的詞組在畫面上打亂（每一回固定的亂序，確定不會剛好是正確順序）。"""
    for i, b in enumerate(test['build'], 1):
        b['n'] = i
        b['answer'] = ' '.join(b['chunks'])
        pool = list(b['chunks']) + ([b['extra']] if b.get('extra') else [])
        rng = random.Random(f"{test['id']}-{i}")
        for _try in range(20):
            rng.shuffle(pool)
            if pool[:len(b['chunks'])] != b['chunks']:
                break
        b['shuffled'] = pool
    test['total_build'] = len(test['build'])


def prepare_speaking(test):
    """口說：展開成一步一步的流程（播一段錄音 → 錄音作答），錄音清單 clips 給 /clip/<i> 用。"""
    clips, steps = [], []

    def clip(text, voice):
        clips.append({'t': text, 'v': voice})
        return len(clips) - 1

    rp, iv = test['repeat'], test['interview']
    steps.append({'kind': 'intro', 'part': 1, 'title': 'Listen and Repeat',
                  'text': rp['setting'], 'clip': clip(rp['setting'], rp['voice'])})
    for i, s in enumerate(rp['sentences'], 1):
        steps.append({'kind': 'repeat', 'part': 1, 'qid': f'r{i}', 'n': i, 'text': s,
                      'clip': clip(s, rp['voice']), 'limit': repeat_seconds(s)})
    steps.append({'kind': 'intro', 'part': 2, 'title': 'Take an Interview',
                  'text': iv['intro'], 'clip': clip(iv['intro'], iv['voice'])})
    for i, q in enumerate(iv['questions'], 1):
        steps.append({'kind': 'interview', 'part': 2, 'qid': f'i{i}', 'n': i, 'text': q,
                      'clip': clip(q, iv['voice']), 'limit': INTERVIEW_SECONDS})
    test['clips'], test['steps'] = clips, steps
    test['questions'] = {s['qid']: s for s in steps if s.get('qid')}


# ---------------------------------------------------------------------------
# 分數
# ---------------------------------------------------------------------------

def band_of(rate):
    import toefl_mock
    return next(b for lo, b in toefl_mock.BAND_SCALE if rate >= lo)


def writing_band(build_correct, build_total, result):
    """寫作：排句子答對率、電子郵件與學術討論的 AI 分數（0～5）三塊平均，換成 1～6 級。AI 還沒評分回傳 None。"""
    if not result:
        return None
    parts = [build_correct / build_total if build_total else 0,
             result['email']['score'] / 5, result['discussion']['score'] / 5]
    return band_of(sum(parts) / len(parts))


def speaking_band(result):
    """口說：跟讀與面試各佔一半（每題 0～5 分），換成 1～6 級。"""
    if not result:
        return None
    rp = [x['score'] for x in result['repeat']] or [0]
    iv = [x['score'] for x in result['interview']] or [0]
    return band_of((sum(rp) / len(rp) / 5 + sum(iv) / len(iv) / 5) / 2)


def word_match(target, said):
    """跟讀的字對了幾成（程式算，給學生參考；AI 的分數另外給）。"""
    a, b = words(target), words(said)
    if not a:
        return 0
    m = difflib.SequenceMatcher(None, a, b)
    return round(sum(x.size for x in m.get_matching_blocks()) * 100 / len(a))


# ---------------------------------------------------------------------------
# AI 老師：寫作
# ---------------------------------------------------------------------------

WRITING_SYSTEM = """You are a strict, experienced TOEFL iBT rater at a Taiwanese cram school. You score two tasks from the updated TOEFL iBT Writing section (from January 2026): "Write an Email" and "Write for an Academic Discussion". Each task receives a WHOLE score from 0 to 5, following the public ETS scoring descriptions:

Write an Email
- 5: fully successful. Elaborated, clear and well organized; addresses every requested point; appropriate tone and register for the reader; varied syntax and precise, idiomatic word choice; almost no errors.
- 4: generally successful. Addresses the task with adequate elaboration; mostly appropriate register; some variety; a few errors that do not obscure meaning.
- 3: partially successful. Addresses most of the task but some points are missing, unclear or underdeveloped; register sometimes inappropriate; limited variety; noticeable errors that occasionally obscure meaning.
- 2: mostly unsuccessful. Large parts of the task missing or unclear; frequent errors; little control of register.
- 1: unsuccessful. Very little relevant content; serious and frequent errors make it hard to understand.
- 0: blank, not in English, copied from the prompt, or entirely off topic.

Write for an Academic Discussion
- 5: a relevant, very clearly expressed contribution to the online discussion, with well-elaborated explanations, examples or details; it engages with the professor's question and goes beyond simply repeating the other students' ideas; effective, varied syntax and precise vocabulary; almost no errors.
- 4: a relevant contribution that is easy to follow, with adequately elaborated explanations; some variety; a few errors.
- 3: mostly relevant and understandable, but explanations are missing, unclear or only partly developed; limited variety; noticeable errors.
- 2: an attempt that is limited by underdeveloped or unclear ideas or that mostly repeats other posts; frequent errors.
- 1: ineffective; few relevant ideas; serious errors.
- 0: blank, not in English, copied from the prompt or the other posts, or entirely off topic.

Scoring principles — be rigorous, never generous:
- Score only what the student wrote. If a response falls between two scores, give the LOWER one.
- Very short responses cannot score high: an email under about 60 words or a discussion post under about 70 words cannot exceed 3; under about 30 words cannot exceed 2.
- Memorised templates that do not answer this exact prompt earn little credit.
- Do not inflate scores to encourage the student. Encouragement belongs in the comments.

Write all comments for a Taiwanese student in Traditional Chinese (繁體中文, Taiwan usage). Quote the student's own English words exactly as evidence. Corrections and model answers must be in English. Do not use emoji."""

_TASK_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['score', 'reason', 'strengths', 'fixes', 'model'],
    'properties': {
        'score': {'type': 'integer', 'description': '整數 0 到 5'},
        'reason': {'type': 'string', 'description': '為什麼是這個分數、為什麼不是高一分（繁體中文，引用原文為證）'},
        'strengths': {'type': 'array', 'items': {'type': 'string'}, 'description': '做得好的地方，1–3 點'},
        'fixes': {'type': 'array', 'description': '最重要的文法與用字錯誤，最多 6 個',
                  'items': {'type': 'object', 'additionalProperties': False,
                            'required': ['original', 'correction', 'explain'],
                            'properties': {'original': {'type': 'string'}, 'correction': {'type': 'string'},
                                           'explain': {'type': 'string'}}}},
        'model': {'type': 'string', 'description': '針對這一題、5 分水準的英文示範（電子郵件約 120 字、學術討論約 120 字）'},
    }}
WRITING_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['email', 'discussion', 'summary', 'next_steps'],
    'properties': {'email': _TASK_SCHEMA, 'discussion': _TASK_SCHEMA,
                   'summary': {'type': 'string', 'description': '整體評語，2–4 句，繁體中文'},
                   'next_steps': {'type': 'array', 'items': {'type': 'string'},
                                  'description': '要進步最該先做的 3 件事，繁體中文'}}}


def writing_message(test, email, discussion):
    e, d = test['email'], test['discussion']
    lines = ['TASK 1 — Write an Email (7 minutes).', f"Situation: {e['situation']}", f"To: {e['to']}",
             'In your email, do the following:'] + [f'- {p}' for p in e['points']]
    lines += [f'Student\'s email ({count_words(email)} words):', '"""', email.strip() or '(blank)', '"""', '',
              'TASK 2 — Write for an Academic Discussion (10 minutes, at least 100 words recommended).',
              f"Class: {d['course']}", f"Professor {d['professor']['name']}: {d['professor']['text']}"]
    lines += [f"{p['name']}: {p['text']}" for p in d['posts']]
    lines += [f'Student\'s post ({count_words(discussion)} words):', '"""', discussion.strip() or '(blank)', '"""',
              '', 'Score both tasks strictly.']
    return '\n'.join(lines)


def blank_task():
    return {'score': 0, 'reason': '沒有作答（空白），以 0 分計。', 'strengths': [], 'fixes': [], 'model': ''}


def grade_writing(test, email, discussion):
    """請 AI 老師評電子郵件與學術討論。兩篇都空白不呼叫 AI。回傳 dict（多 model 欄位）。失敗丟 RuntimeError。"""
    if not email.strip() and not discussion.strip():
        return {'email': blank_task(), 'discussion': blank_task(), 'summary': '兩篇都沒有作答。',
                'next_steps': [], 'model': ''}
    data, model = writing_bank.ask_json(WRITING_SYSTEM, writing_message(test, email, discussion), WRITING_SCHEMA,
                                        effort='high')
    try:
        for k, text in (('email', email), ('discussion', discussion)):
            if not text.strip():
                data[k] = blank_task()
            data[k]['score'] = max(0, min(5, int(data[k]['score'])))
            data[k].setdefault('fixes', [])
            data[k].setdefault('strengths', [])
            data[k].setdefault('model', '')
    except (KeyError, TypeError, ValueError):
        raise RuntimeError('AI 回覆的格式不正確，請再按一次批改。')
    data.setdefault('summary', '')
    data.setdefault('next_steps', [])
    data['model'] = model
    return data


# ---------------------------------------------------------------------------
# AI 老師：口說
# ---------------------------------------------------------------------------

SPEAKING_SYSTEM = """You are a strict, experienced TOEFL iBT rater at a Taiwanese cram school. You score one practice of the updated TOEFL iBT Speaking section (from January 2026), which has two tasks:

1. Listen and Repeat (7 items): the candidate hears one sentence and must repeat it exactly. Score each item from 0 to 5:
- 5: the full sentence repeated exactly (or with only a tiny slip that does not change any word), clear and fully intelligible.
- 4: the meaning and almost all words are kept; one or two small words changed or missing, or minor pronunciation problems.
- 3: most of the sentence is there but several words are missing or changed, or pronunciation sometimes makes words hard to identify.
- 2: only part of the sentence is repeated, or many words are wrong or unintelligible.
- 1: only a few words are recognisable.
- 0: no response, or nothing related to the sentence.

2. Take an Interview (4 questions, 45 seconds each): score each answer from 0 to 5:
- 5: fully answers the question with relevant, well-developed ideas and details; fluent with only natural pauses; clear pronunciation and intonation; effective, precise grammar and vocabulary with only minor errors.
- 4: answers the question with relevant, mostly developed ideas; generally fluent; generally clear pronunciation; good control of language with some errors.
- 3: addresses the question but ideas are limited or not well connected; noticeable pauses or hesitation; pronunciation sometimes requires listener effort; limited range or frequent errors.
- 2: a limited response; ideas are basic, repetitive or unclear; frequent long pauses; pronunciation problems often obscure meaning.
- 1: very little relevant content; mostly unintelligible or only isolated words.
- 0: no response, or entirely off topic.

Scoring principles — be rigorous, never generous:
- Score only what the candidate actually said. If a response falls between two scores, give the LOWER one.
- An interview answer that stops well before 45 seconds (check the stated duration) cannot score high: under 15 seconds cannot exceed 2; under 25 seconds cannot exceed 3.
- Memorised answers that do not respond to this exact question earn little credit.
- Do not inflate scores to encourage the candidate.

Write all comments for a Taiwanese student in Traditional Chinese (繁體中文, Taiwan usage). Quote the candidate's own English words exactly as evidence. Model answers must be in English. Do not use emoji."""


def _speaking_schema(with_transcripts):
    item = {'type': 'object', 'additionalProperties': False, 'required': ['qid', 'score', 'note'],
            'properties': {'qid': {'type': 'string'}, 'score': {'type': 'integer', 'description': '整數 0 到 5'},
                           'note': {'type': 'string', 'description': '為什麼是這個分數（繁體中文，一到兩句，引用考生說的字）'}}}
    props = {
        'repeat': {'type': 'array', 'items': item, 'description': '跟讀 r1～r7 每一句的分數'},
        'interview': {'type': 'array', 'items': item, 'description': '面試 i1～i4 每一題的分數'},
        'summary': {'type': 'string', 'description': '整體評語，2–4 句，繁體中文'},
        'pronunciation': {'type': 'array', 'description': '最需要改的發音問題，最多 6 個',
                          'items': {'type': 'object', 'additionalProperties': False, 'required': ['item', 'issue', 'tip'],
                                    'properties': {'item': {'type': 'string'}, 'issue': {'type': 'string'},
                                                   'tip': {'type': 'string'}}}},
        'next_steps': {'type': 'array', 'items': {'type': 'string'}, 'description': '要進步最該先做的 3 件事，繁體中文'},
        'model_answer': {'type': 'object', 'additionalProperties': False, 'required': ['qid', 'text'],
                         'description': '挑面試表現最弱的一題，示範 5 分水準、約 45 秒的英文回答',
                         'properties': {'qid': {'type': 'string'}, 'text': {'type': 'string'}}},
    }
    required = ['repeat', 'interview', 'summary', 'pronunciation', 'next_steps', 'model_answer']
    if with_transcripts:
        props = {'transcripts': {'type': 'array', 'description': '每一段錄音的逐字稿，照實記下考生說的話',
                                 'items': {'type': 'object', 'additionalProperties': False, 'required': ['qid', 'text'],
                                           'properties': {'qid': {'type': 'string'}, 'text': {'type': 'string'}}}},
                 **props}
        required = ['transcripts'] + required
    return {'type': 'object', 'additionalProperties': False, 'properties': props, 'required': required}


def _speaking_line(q, ans):
    if q['kind'] == 'repeat':
        line = f"[{q['qid']}] Listen and Repeat. Sentence the candidate must repeat: \"{q['text']}\""
    else:
        line = f"[{q['qid']}] Take an Interview. Interviewer's question: {q['text']}"
    return line + f"\nAnswer duration: {ans.get('seconds', 0)} seconds."


def _ask_gemini(key, test, answers):
    from google.genai import errors, types
    client = speaking_bank.gemini_client(key)
    total = sum(os.path.getsize(a['path']) for a in answers if a.get('path'))
    contents = [types.Part.from_text(text=(
        f"TOEFL iBT Speaking practice: {test['id']}. Interview topic: {test['interview']['intro']} "
        "Below is each task followed by the candidate's recorded answer. First transcribe every recording verbatim "
        "(keep hesitations such as 'um', false starts and repetitions; write (...) for a pause longer than about "
        "2 seconds; write (no answer) if the recording is silent). Then score every item strictly, listening "
        "carefully to pronunciation."))]
    for a in answers:
        q = test['questions'][a['qid']]
        contents.append(types.Part.from_text(text=_speaking_line(q, a)))
        if not a.get('path'):
            contents.append(types.Part.from_text(text='(no recording — the candidate did not answer)'))
            continue
        mime = speaking_bank.audio_mime(a['path'])
        try:
            if total > speaking_bank.INLINE_LIMIT:
                f = client.files.upload(file=a['path'], config={'mime_type': mime})
                contents.append(types.Part.from_uri(file_uri=f.uri, mime_type=mime))
            else:
                with open(a['path'], 'rb') as fh:
                    contents.append(types.Part.from_bytes(data=fh.read(), mime_type=mime))
        except errors.APIError as e:
            raise speaking_bank.gemini_exc(e)
        except Exception as e:
            raise RuntimeError(f'上傳錄音到 Gemini 失敗，請確認這台電腦有網路。（{type(e).__name__}）')
    contents.append(types.Part.from_text(text='Now give the transcripts and your scores in the required JSON format.'))
    config = types.GenerateContentConfig(system_instruction=SPEAKING_SYSTEM, response_mime_type='application/json',
                                         response_json_schema=_speaking_schema(True), max_output_tokens=16000)
    last = None
    for model in speaking_bank.gemini_models():
        try:
            resp = client.models.generate_content(model=model, contents=contents, config=config)
        except errors.APIError as e:
            if speaking_bank._try_next_model(e):
                last = e
                continue
            if e.code == 400 and 'mime' in str(e).lower():
                raise RuntimeError('Gemini 不接受這個瀏覽器的錄音格式，請改用 Edge 或 Chrome 重新錄一次。')
            raise speaking_bank.gemini_exc(e)
        except Exception as e:
            raise RuntimeError(f'連不上 Gemini，請確認這台電腦有網路。（{type(e).__name__}）')
        text = resp.text or ''
        if not text:
            raise RuntimeError('Gemini 沒有回覆評分內容，請再按一次評分。')
        return text, model
    raise RuntimeError(speaking_bank._no_model_error(last))


def _ask_claude(key, test, answers):
    lines = [f"TOEFL iBT Speaking practice: {test['id']}. Interview topic: {test['interview']['intro']}",
             "Claude cannot hear audio, so each answer below is a transcript produced by the browser's automatic "
             "speech recognition (no punctuation, and recognition errors are possible). Judge pronunciation cautiously "
             "from evidence such as words the recogniser clearly misheard, and say in the notes that pronunciation is "
             "estimated from the transcript only.", '']
    for a in answers:
        q = test['questions'][a['qid']]
        lines += [_speaking_line(q, a), 'Candidate (speech-recognition transcript):', '"""',
                  (a.get('transcript') or '').strip() or '(no answer)', '"""', '']
    lines.append('Score every item strictly.')
    return writing_bank._claude_json(key, SPEAKING_SYSTEM, '\n'.join(lines), _speaking_schema(False), effort='high')


def grade_speaking(test, answers):
    """請 AI 老師評口說。answers：[{qid, seconds, path?, transcript?}]。回傳 dict。失敗丟 RuntimeError。"""
    if not writing_bank.ai_config()[1]:
        raise RuntimeError('AI 老師還沒設定：請在櫃台電腦雙擊 set_ai_key.bat 輸入 API 金鑰。')
    if all(not a.get('path') and not (a.get('transcript') or '').strip() for a in answers):
        raise RuntimeError('這次沒有任何錄音或辨識到的內容，無法評分。請確認麥克風有收到聲音後再考一次。')
    used = {}

    def run(provider, key):
        if provider == 'claude' and not any((a.get('transcript') or '').strip() for a in answers):
            raise RuntimeError('目前的 AI 老師是 Claude，它聽不到錄音，需要瀏覽器的語音辨識逐字稿；'
                               '這次沒有辨識到文字。請改用 Edge 重新考一次，或改設定 Gemini 金鑰（可以直接聽錄音）。')
        used['provider'] = provider
        return (_ask_gemini if provider == 'gemini' else _ask_claude)(key, test, answers)
    text, model = writing_bank.run_ai(run, '托福口說')
    try:
        data = json.loads(text)
        out = {}
        for kind, prefix, n in (('repeat', 'r', len(test['repeat']['sentences'])),
                                ('interview', 'i', len(test['interview']['questions']))):
            got = {str(x.get('qid')): x for x in data.get(kind, []) if isinstance(x, dict)}
            out[kind] = [{'qid': f'{prefix}{i}', 'score': max(0, min(5, int(got.get(f'{prefix}{i}', {}).get('score', 0)))),
                          'note': str(got.get(f'{prefix}{i}', {}).get('note', ''))} for i in range(1, n + 1)]
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError('AI 回覆的格式不正確，請再按一次評分。')
    for k in ('summary', 'pronunciation', 'next_steps', 'model_answer'):
        out[k] = data.get(k) or ({} if k == 'model_answer' else ([] if k != 'summary' else ''))
    if used['provider'] == 'gemini':
        out['transcripts'] = {t['qid']: t['text'] for t in data.get('transcripts', []) if isinstance(t, dict)}
        out['transcript_source'] = 'gemini'
    else:
        out['transcripts'] = {a['qid']: a.get('transcript', '') for a in answers}
        out['transcript_source'] = 'browser'
    out['model'], out['provider'] = model, used['provider']
    return out


# ---------------------------------------------------------------------------
# 頁面
# ---------------------------------------------------------------------------

def _context(student_id):
    import toefl_mock
    return toefl_mock._context(student_id)


def _test(sec, rnd, allowed):
    if sec not in SECTIONS:
        abort(404)
    if not allowed(sec, rnd):
        abort(403, description='這一回模擬考還沒開通')
    test = load(sec, rnd)
    if not test:
        abort(404)
    return test


def latest(student_id):
    """每個科目每一回最近一次交卷：{(sec, rnd): submission}。"""
    S = _['Sub']
    out = {}
    for s in S.query.filter_by(student_id=student_id).order_by(S.id.desc()).all():
        out.setdefault((s.section, s.rnd), s)
    return out


def recent(student_id, limit=6):
    S = _['Sub']
    return S.query.filter_by(student_id=student_id).order_by(S.id.desc()).limit(limit).all()


def nice(b):
    """5.0 → 5、4.5 → 4.5（資料庫存成小數）。"""
    return None if b is None else (int(b) if float(b).is_integer() else b)


def sub_band(s):
    return nice(s.band) if s and s.ai_status == 'done' else None


def home_rows(student, allowed):
    """給托福模擬考首頁：寫作、口說兩列（和閱讀、聽力同樣的格式）。"""
    mine = latest(student.id)
    rows, hidden = [], 0
    for sec, info in SECTIONS.items():
        row = dict(sec=sec, **info, cells=[])
        for r in rounds(sec):
            if not allowed(sec, r):
                hidden += 1
                continue
            s = mine.get((sec, r))
            cell = dict(rnd=r, attempt=s,
                        take_url=url_for('toefl_ws.take', student_id=student.id, sec=sec, rnd=r))
            if s:
                cell['review_url'] = url_for('toefl_ws.result', student_id=student.id, sub_id=s.id)
                cell['done_text'] = (f'參考 {nice(s.band)} 級' if s.ai_status == 'done' else
                                     ('等 AI 老師評分' if sec == 'S' else f'排句子 {s.build_correct} / {s.build_total}，等 AI 老師評分'))
            row['cells'].append(cell)
        rows.append(row)
    return rows, hidden, {k: sub_band(s) for k, s in mine.items() if sub_band(s) is not None}


@bp.route('/<int:student_id>/<any(W, S):sec>-<int:rnd>')
def take(student_id, sec, rnd):
    student, allowed = _context(student_id)
    test = _test(sec, rnd, allowed)
    if sec == 'W':
        return render_template('toefl_ws_write.html', student=student, test=test, info=test['info'], review=None,
                               email_min=EMAIL_MINUTES, disc_min=DISCUSSION_MINUTES)
    warm_audio(test)
    # 跟讀的句子不送到前端（要用聽的）；面試題目可以按鈕顯示文字
    steps_js = [{k: v for k, v in st.items() if not (k == 'text' and st['kind'] == 'repeat')} for st in test['steps']]
    return render_template('toefl_ws_speak.html', student=student, test=test, info=test['info'], steps_js=steps_js,
                           provider=writing_bank.ai_config()[0], paid=writing_bank.paid_config()[0],
                           clip_base=url_for('toefl_ws.clip', student_id=student.id, key=test['id'], i=0)[:-1])


@bp.route('/<int:student_id>/W-<int:rnd>', methods=['POST'])
def submit_writing(student_id, rnd):
    student, allowed = _context(student_id)
    test = _test('W', rnd, allowed)
    build, correct = {}, 0
    for b in test['build']:
        raw = (request.form.get(f"b{b['n']}") or '').strip()
        order = [int(x) for x in raw.split(',') if x.isdigit() and int(x) < len(b['shuffled'])][:len(b['shuffled'])]
        said = ' '.join(b['shuffled'][i] for i in order)
        build[str(b['n'])] = said
        correct += said == b['answer']
    answers = {'build': build, 'email': (request.form.get('email') or '')[:6000],
               'discussion': (request.form.get('discussion') or '')[:6000]}
    s = _['Sub'](student_id=student.id, section='W', rnd=rnd, answers=json.dumps(answers, ensure_ascii=False),
                 build_correct=correct, build_total=len(test['build']))
    _['db'].session.add(s)
    _['db'].session.commit()
    return redirect(url_for('toefl_ws.result', student_id=student.id, sub_id=s.id))


def sub_dir(sub_id):
    return os.path.join(AUDIO_DIR, str(int(sub_id)))


@bp.route('/<int:student_id>/S-<int:rnd>/submit', methods=['POST'])
def submit_speaking(student_id, rnd):
    """交卷：表單裡有 meta（每題秒數與瀏覽器辨識的逐字稿）和每題一個錄音檔 audio_<qid>。"""
    student, allowed = _context(student_id)
    test = _test('S', rnd, allowed)
    if (request.content_length or 0) > MAX_UPLOAD:
        return jsonify({'ok': False, 'error': '錄音檔太大，請重新考一次。'}), 413
    try:
        meta = json.loads(request.form.get('meta', '{}'))
    except ValueError:
        return jsonify({'ok': False, 'error': '交卷資料格式不正確'}), 400
    s = _['Sub'](student_id=student.id, section='S', rnd=rnd, answers='[]')
    _['db'].session.add(s)
    _['db'].session.flush()
    folder = sub_dir(s.id)
    os.makedirs(folder, exist_ok=True)
    rows = []
    for qid in test['questions']:
        info = meta.get(qid) if isinstance(meta, dict) else None
        f = request.files.get('audio_' + qid)
        if not info and not f:
            continue
        info = info if isinstance(info, dict) else {}
        row = {'qid': qid, 'transcript': str(info.get('transcript', ''))[:3000], 'file': ''}
        try:
            row['seconds'] = max(0, min(120, int(info.get('seconds', 0))))
        except (TypeError, ValueError):
            row['seconds'] = 0
        if f:
            ext = speaking_bank.audio_ext(f.mimetype) or speaking_bank.audio_ext(info.get('mime', ''))
            if ext:
                name = f'{qid}.{ext}'
                f.save(os.path.join(folder, name))
                row['file'] = name
        rows.append(row)
    s.answers = json.dumps(rows, ensure_ascii=False)
    _['db'].session.commit()
    return jsonify({'ok': True, 'url': url_for('toefl_ws.result', student_id=student.id, sub_id=s.id)})


def _sub(student, sub_id):
    s = _['db'].session.get(_['Sub'], sub_id)
    if not s or s.student_id != student.id:
        abort(404)
    return s


@bp.route('/<int:student_id>/ws/<int:sub_id>')
def result(student_id, sub_id):
    student, allowed = _context(student_id)
    s = _sub(student, sub_id)
    test = _test(s.section, s.rnd, allowed)
    res = json.loads(s.ai_result) if s.ai_result else None
    ready = writing_bank.ai_ready()
    if s.section == 'W':
        ans = json.loads(s.answers or '{}')
        return render_template('toefl_ws_write.html', student=student, test=test, info=test['info'], review=s,
                               ans=ans, res=res, ai_ready=ready, count_words=count_words,
                               email_min=EMAIL_MINUTES, disc_min=DISCUSSION_MINUTES)
    rows = {a['qid']: a for a in json.loads(s.answers or '[]')}
    trans = (res or {}).get('transcripts') or {q: a.get('transcript', '') for q, a in rows.items()}
    match = {q['qid']: word_match(q['text'], trans.get(q['qid'], ''))
             for q in test['questions'].values() if q['kind'] == 'repeat' and trans.get(q['qid'])}
    return render_template('toefl_ws_speak_result.html', student=student, test=test, info=test['info'], sub=s,
                           rows=rows, res=res, trans=trans, match=match, ai_ready=ready,
                           clip_base=url_for('toefl_ws.clip', student_id=student.id, key=test['id'], i=0)[:-1])


@bp.route('/<int:student_id>/ws/<int:sub_id>/grade', methods=['POST'])
def grade(student_id, sub_id):
    """請 AI 老師評分（約 1 分鐘）。結果存進資料庫，重開不會重複扣次數。"""
    import ai_tutor
    student, allowed = _context(student_id)
    s = _sub(student, sub_id)
    test = _test(s.section, s.rnd, allowed)
    if s.ai_status == 'done':
        return jsonify({'ok': True})
    if not writing_bank.ai_ready():
        return jsonify({'ok': False, 'error': 'AI 老師還沒設定：請在櫃台電腦雙擊 set_ai_key.bat 輸入 API 金鑰。'}), 400
    feature = 'toefl_writing' if s.section == 'W' else 'toefl_speaking'
    try:
        ai_tutor.check_monthly(student.id, feature)
    except ai_tutor.QuotaError as e:
        s.ai_status, s.ai_error = 'error', str(e)[:300]
        _['db'].session.commit()
        return jsonify({'ok': False, 'error': str(e)}), 429
    try:
        if s.section == 'W':
            ans = json.loads(s.answers or '{}')
            res = grade_writing(test, ans.get('email', ''), ans.get('discussion', ''))
            s.band = writing_band(s.build_correct, s.build_total, res)
        else:
            answers = []
            for a in json.loads(s.answers or '[]'):
                if a['qid'] not in test['questions']:
                    continue
                path = os.path.join(sub_dir(s.id), a['file']) if a.get('file') else ''
                answers.append({**a, 'path': path if path and os.path.exists(path) else ''})
            res = grade_speaking(test, answers)
            s.band = speaking_band(res)
    except RuntimeError as e:
        s.ai_status, s.ai_error = 'error', str(e)[:300]
        _['db'].session.commit()
        return jsonify({'ok': False, 'error': str(e)}), 502
    except Exception as e:      # 其他意外：記下來，不讓整頁壞掉
        print(f'[托福寫作口說] 評分失敗：{e!r}')
        s.ai_status, s.ai_error = 'error', f'評分時發生錯誤：{e}'[:300]
        _['db'].session.commit()
        return jsonify({'ok': False, 'error': s.ai_error}), 500
    s.ai_result = json.dumps(res, ensure_ascii=False)
    s.ai_status, s.ai_error, s.graded_at = 'done', None, datetime.utcnow()
    if res.get('model'):            # 全部空白時沒有呼叫 AI，不算次數
        ai_tutor.record_monthly(student.id, feature)
    _['db'].session.commit()
    return jsonify({'ok': True, 'band': s.band})


@bp.route('/<int:student_id>/ws/<int:sub_id>/rec/<filename>')
def recording(student_id, sub_id, filename):
    student, _allowed = _context(student_id)
    _sub(student, sub_id)
    if not re.fullmatch(r'[ri]\d+\.[a-z0-9]+', filename):
        abort(404)
    return send_from_directory(sub_dir(sub_id), filename, mimetype=speaking_bank.audio_mime(filename))


@bp.route('/<int:student_id>/clip/<key>/<int:i>')
def clip(student_id, key, i):
    """口說題目的第 i 段錄音（跟讀的句子、面試官的話）：文字只在伺服器上，由 edge-tts 產生。"""
    import toefl_mock
    import word_audio
    student, allowed = _context(student_id)
    m = re.fullmatch(r'S-(\d+)', key or '')
    if not m:
        abort(404)
    test = _test('S', int(m.group(1)), allowed)
    if not 0 <= i < len(test['clips']):
        abort(404)
    c = test['clips'][i]
    try:
        path = word_audio.ensure_audio(c['t'], toefl_mock.VOICES[c['v']], tries=2)
    except Exception as e:
        print(f'[托福口說] 產生錄音失敗（{key} 第 {i} 段）：{e!r}')
        return ('', 503)
    return send_file(path, mimetype='audio/mpeg', conditional=True, max_age=30 * 24 * 3600)


_warmed = set()


def warm_audio(test):
    """有人打開口說頁就在背景把整份題目錄音先產生好。"""
    if test['id'] in _warmed:
        return
    _warmed.add(test['id'])

    def run():
        import toefl_mock
        import word_audio
        for c in test['clips']:
            try:
                word_audio.ensure_audio(c['t'], toefl_mock.VOICES[c['v']], tries=2)
            except Exception as e:
                print(f'[托福口說] 預先產生錄音失敗（{test["id"]}）：{e!r}')
                _warmed.discard(test['id'])
                return
    threading.Thread(target=run, daemon=True).start()


def register(app, db, deps):
    """掛到主程式：建立交卷紀錄的資料表、註冊路由。"""
    _.update(deps, db=db)

    class ToeflWsSubmission(db.Model):
        """托福模擬考寫作或口說一回的交卷紀錄。"""
        id = db.Column(db.Integer, primary_key=True)
        student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
        section = db.Column(db.String(2), nullable=False)      # W 寫作、S 口說
        rnd = db.Column(db.Integer, nullable=False)
        answers = db.Column(db.Text)            # 寫作 {build, email, discussion}；口說 [{qid, seconds, file, transcript}]
        build_correct = db.Column(db.Integer, default=0)       # 寫作：排句子答對幾題
        build_total = db.Column(db.Integer, default=0)
        ai_status = db.Column(db.String(10), default='')       # '' 還沒評、done、error
        ai_error = db.Column(db.Text)
        ai_result = db.Column(db.Text)
        band = db.Column(db.Float)                              # AI 評分後的參考級數 1～6
        created_at = db.Column(db.DateTime, default=datetime.utcnow)
        graded_at = db.Column(db.DateTime)

    _['Sub'] = ToeflWsSubmission
    with app.app_context():
        db.create_all()
    app.register_blueprint(bp)
