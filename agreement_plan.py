"""協議書的方案、堂數、期間錄入學員資料（2026-12-24 使用者要求「協議書會寫上方案堂數、期間、開課期間等等，就都直接錄入學生資料」）。

- 櫃台在協議書頁選班別 → fill()：課程名稱、修業期間、課程期限、各科堂數、補課期間自動帶進協議書的空格，可以再改
- 學生簽署、歸入學員後 → record()：依協議書上寫的內容替學員加方案卡；寫的堂數、補課期限和班別設定不同時以協議書為準
- 一份協議書只錄入一次（agreements.plan_rec 記錄錄入了哪些方案卡）：退回重簽只更新有改的項目，不會再加一次；
  學員已有同一個班別、期間重疊的方案時不重複加入，由工作人員確認

這裡不碰協議書的存取與畫面（agreements.py），只收空格清單 fs 與填寫內容 v。
"""
import re
from datetime import timedelta

import classes as cls

LANGS = ('英文', '日文', '韓文')
ROW = re.compile(r'^(.+?)\s*共幾堂$')      # 課程表每一列的欄位名稱：「日文N5 共幾堂」「日文N5 權限」「日文N5 月數」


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
    lessons = {}
    for label, x in by.items():
        m, n = ROW.match(label), num(x)
        if m and n is not None:
            g = m.group(1)[:2] if m.group(1)[:2] in ('日文', '韓文') else '英文'
            lessons[g] = lessons.get(g, 0) + n
    iso = lambda d: d.isoformat() if d else ''
    open_day = iso(cls.pdate(by.get('開課日')))
    gift_for = by.get('贈送課程內容', '')
    return dict(start=iso(start), end=iso(end), open=open_day if open_day != iso(start) else '', lessons=lessons,
                gift=num(by.get('贈送課程堂數')) or 0, gift_for=gift_for, gift_cloud='雲端' in gift_for,
                makeup={k: d for k, d in (('日韓文', iso(cls.pdate(by.get('日韓文補課結束日')))), ('英文', iso(cls.pdate(by.get('英文補課結束日'))))) if d})


def problem(t):
    """不能錄入的原因（空白＝可以）。"""
    if not t['start']:
        return '協議書沒有填寫修業開始日'
    if t['end'] and t['end'] < t['start']:
        return '協議書的修業結束日早於開始日'
    return ''


def course_text(fs, v):
    return next((str(v[f['id']]).strip() for f in fs if f['key'] == 'course' and v.get(f['id'])), '')


def match_plan(text):
    """課程名稱和班別名稱完全相同（忽略空白、大小寫）時就是那個班別。"""
    key = lambda s: re.sub(r'\s', '', s or '').upper()
    hit = [p for p in cls.q('SELECT * FROM plans WHERE active=1') if key(p['name']) == key(text)] if key(text) else []
    return hit[0] if len(hit) == 1 else None


# ---- 選班別 → 帶進協議書 ----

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
    if en:
        n = plan['name']
        k = ('雅思課程' if re.search(r'IELTS|雅思', n, re.I) else '托福課程' if re.search(r'TOEFL|托福|(?<![A-Z])TF(?![A-Z])', n, re.I) else
             '會話課程' if all(s['name'] == 'Conversation' for s in en) else '全方位課程')
        out[k] = None if any(s['quota'] is None for s in en) else sum(s['quota'] for s in en)
    return out


def auto_cards(plan_id, start, end):
    """這個班別加進去會變成哪幾張方案卡（自動算的補課期限、語言），只試算、不寫入。"""
    c = cls.conn()
    try:
        cid = cls.give_plan(c, -1, plan_id, start, end, by='試算')
        return [dict(x, grp=card_lang(c, x['id'])) for x in _cards(c, -1, cid)]
    finally:
        c.rollback()
        c.close()


def _cards(c, lid, first):
    return c.execute(f'SELECT cards.*, {cls.CARD_UNTIL} AS until FROM cards WHERE learner_id=? AND id>=? ORDER BY id', (lid, first)).fetchall()


def card_lang(c, card_id):
    gs = {r['grp'] for r in c.execute('SELECT DISTINCT s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=? AND COALESCE(cs.lent,0)=0', (card_id,))}
    return next((g for g in LANGS if g in gs), '')


def fill(fs, v, plan, start, end, old=None):
    """回新的填寫內容：帶入課程名稱、期間、堂數、補課期間。old＝原本選的班別（換班別時清掉它帶入的列）。只動有對應名稱的空格。"""
    v = dict(v)
    end = end or cls.plan_end(start, plan['months'], plan['days'])
    put = {}
    if not old or old['id'] != plan['id']:
        for k in (rows_of(old) if old else {}):
            put.update({f'{k} 權限': '', f'{k} 共幾堂': '', f'{k} 月數': ''})
        for k, n in rows_of(plan).items():
            put.update({f'{k} 權限': '1', f'{k} 共幾堂': '不限' if n is None else str(n) if n else ''})
    months = next((m for m in range(1, 61) if end and cls.plan_end(start, m, 0) == end), None)
    for k in rows_of(plan):
        put[f'{k} 月數'] = str(months or '')
    put['課程期限（月）'] = str(months or '')
    mk = {}
    for x in auto_cards(plan['id'], start, end):
        if x['until'] and end and x['until'] > end.isoformat():
            g = '英文' if x['grp'] == '英文' else '日韓文'
            mk[g] = max(mk.get(g, ''), x['until'])
    for g in ('日韓文', '英文'):
        put[f'{g}補課開始日'] = (end + timedelta(days=1)).isoformat() if g in mk else ''
        put[f'{g}補課結束日'] = mk.get(g, '')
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


def apply(c, lid, ids, t, by, old=None):
    """把協議書寫的內容套到方案卡；old＝上次錄入的內容，只更新有改的項目（工作人員之後的調整才不會被蓋掉）。"""
    changed = lambda k: old is None or old.get(k) != t[k]
    cards = [x for x in (c.execute('SELECT * FROM cards WHERE id=? AND learner_id=?', (i, lid)).fetchone() for i in ids) if x]
    if not cards:
        return ['先前錄入的方案已不存在，請至學員頁確認']
    lang = {x['id']: card_lang(c, x['id']) for x in cards}
    warn, done = [], []
    if old is not None and (changed('start') or (changed('end') and t['end'])):
        for x in cards:
            c.execute('UPDATE cards SET start_date=?, end_date=COALESCE(?, end_date) WHERE id=?', (t['start'], t['end'] or None, x['id']))
        done.append(f"期間 {t['start']} ～ {t['end'] or '照原方案'}")
    if changed('gift') or changed('gift_for'):
        want = lang_of(t['gift_for'])
        to = cards[0] if t['gift_cloud'] or not want else next((x for x in cards if lang[x['id']] == want), None)
        if t['gift'] and not to:
            warn.append(f"贈送課程「{t['gift_for']}」{t['gift']} 堂不在此方案的科目內，請另外加入贈課方案")
        elif t['gift'] or old:
            c.execute(f"UPDATE cards SET gift=0, gift_cloud=0 WHERE id IN ({','.join('?' * len(cards))})", [x['id'] for x in cards])
            if t['gift']:
                c.execute(f"UPDATE cards SET {'gift_cloud' if t['gift_cloud'] else 'gift'}=? WHERE id=?", (t['gift'], to['id']))
            done.append(('贈送雲端課' if t['gift_cloud'] else '贈課') + f" {t['gift']} 堂")
    for g, n in t['lessons'].items():
        if old is not None and old['lessons'].get(g) == n:
            continue
        x = next((x for x in cards if lang[x['id']] == g), None)
        card = c.execute('SELECT * FROM cards WHERE id=?', (x['id'],)).fetchone() if x else None
        pool = next((p for p in cls.group_pools(c, card) if p['key'] == g), None) if card else None
        if not pool:
            warn.append(f'協議書寫{g} {n} 堂，但此方案' + (f'的{g}不限堂數或算時間' if card else f'沒有{g}課程') + '，堂數未套用')
            continue
        # 發音課是贈送的、協議書的級數列沒有它：照方案另外加上
        extra = sum(r['quota'] or 0 for r in c.execute("SELECT cs.quota FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=? AND s.grp=? "
                                                       "AND s.name LIKE '%發音%'", (card['id'], g)))
        if n + extra != pool['paid']:
            cls.set_group_total(c, card, g, n + extra + pool['gift'])
            done.append(f"{g}總堂數 {pool['paid']} → {n + extra} 堂")
    for g, d in t['makeup'].items():
        if old is not None and old['makeup'].get(g) == d:
            continue
        for x in _cards(c, lid, min(ids)):
            if x['id'] in ids and (lang[x['id']] == '英文') == (g == '英文') and x['end_date'] and x['until'] != d:
                if d < x['end_date']:
                    warn.append(f'協議書的{g}補課結束日早於方案結束日，補課期限未套用')
                    continue
                c.execute('UPDATE cards SET makeup_end=? WHERE id=?', (d, x['id']))
                done.append(f'{g}補課期限 {d}')
    if t['open'] and changed('open'):
        for x in cards:
            note = re.sub(r'協議書開課日 \d{4}-\d\d-\d\d', '', x['note'] or '').strip()
            c.execute('UPDATE cards SET note=? WHERE id=?', ((f"協議書開課日 {t['open']}\n{note}").strip(), x['id']))
        done.append(f"開課日 {t['open']}")
    if done:
        cls.log(c, lid, '方案', ('協議書重新簽署，方案更新：' if old is not None else '方案依協議書內容調整：') + '、'.join(done), by=by)
    return warn


def summary(t):
    """畫面用：將錄入的內容。"""
    out = [('期間', f"{t['start'] or '未填開始日'} ～ {t['end'] or '依班別設定'}")]
    if t['open']:
        out.append(('開課日', t['open']))
    if t['lessons']:
        out.append(('堂數', '、'.join(f'{g} {n} 堂' for g, n in t['lessons'].items())))
    if t['gift']:
        out.append(('贈課', f"{t['gift_for'] or '同方案科目'} {t['gift']} 堂"))
    if t['makeup']:
        out.append(('補課至', '、'.join(f'{g} {d}' for g, d in t['makeup'].items())))
    return out
