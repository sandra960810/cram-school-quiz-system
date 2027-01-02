"""新增學號（業務專區，2026-12-28 使用者要求「在業務專區加一個新增學號的功能」）。

  D 213 115 12 029 ＝ 校區代號＋固定 213＋民國年＋月份＋本月第幾位學生
- **115 年 12 月以前的日期由專員自己填，116 年 1 月起自動跳號**（2026-12-29 使用者要求「下個月開始新增學號的區域要跟我製作的原版一樣 自動跳學號」，
  AUTO_FROM，看「日期」欄位判斷）：儲存時取這個月的下一號，「本月第幾位」可以修改；每個月從 001 重新開始
- 12 月以前：學號由專員自己填（2026-12-29 使用者要求「學號讓專員自己填」，取代原本由系統往下編）：只檢查格式、校區代號、年月和日期相符、沒有重複；
  頁面提示這個月目前編到第幾號。全區共用同一組流水號，作廢的號碼保留不再使用，可以復原
- **這一頁先填學員、班別、費用資料，按「新增並建立協議書」直接帶入協議書**（同一天使用者要求「在這個介面先設定填多一點資料 可以直接帶到協議書裡面」）：
  （接著要求「就是基本上從這裡填完權益書需要填的內容這樣」：協議書上要人工填的空格都在這一頁，MORE／TERM，依校區範本有沒有那一格決定顯示；手機 2026-12-31 改成不必填，沒填的由學生簽署時自己填）。
  values_for 依空格名稱帶入，班別、期間、堂數走協議書頁「帶入協議書」同一套（agreements._plan_action）。也可以只新增學號，之後再建立
資料表 student_numbers 在 instance/classes.db（不進 git）；聯絡資料等加密存在 info。看得到哪些校區和線上協議書同一套規則（agreements.my_campuses）。
"""
import json
import re
import unicodedata
from datetime import timedelta

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import admin
import agreement_plan as ap
import agreements as agr
import classes as cls
import staff_hr
from classes import Tx, now_str, q, q1, staff_only, today, who

FIXED = '213'
LETTERS = {'台北': 'A', '內湖': 'B', '桃園': 'C', '中壢': 'D', '新竹': 'E', '南崁': 'G'}      # 使用者指定；B 是以前的內湖校
FLOOR = {'11512': 38}      # LINE 記事本已編到的號碼（使用者 2026-12-28 截圖：12 月到 038，「學號應該要從39開始」），從下一號接著編
AUTO_FROM = '11601'      # 這個月份（含）以後的日期由系統自動編號，之前的由專員自己填
JUMP = 30
LESSON = 1.5      # 一堂課幾小時
PAYS = ('現金', '轉帳', '刷卡', 'momo', '銀行分期')
NO_RE = re.compile(r'^[A-Z]?' + FIXED + r'(\d{3}(?:0[1-9]|1[0-2]))(\d{3})$')

SCHEMA = """
CREATE TABLE IF NOT EXISTS student_numbers (id INTEGER PRIMARY KEY, ym TEXT, seq INTEGER, no TEXT, branch TEXT, name TEXT, day TEXT,
    course TEXT DEFAULT '', hours TEXT DEFAULT '', pays TEXT DEFAULT '[]', specialist TEXT DEFAULT '', note TEXT DEFAULT '',
    status TEXT DEFAULT 'ok', agr_id INTEGER, created_at TEXT, created_by TEXT DEFAULT '', UNIQUE (ym, seq));
"""


# 學員資料、課程欄位：（欄位, 顯示名稱, 協議書的空格名稱, 長度）
PERSON = (('company', '公司／學校', '公司/學校', 60), ('jobtitle', '職稱／科系', '職稱/科系', 60), ('grade', '年級', '年級', 20), ('address', '地址', '地址', 120),
          ('parent', '家長姓名', '家長姓名', 50), ('parent_tel', '家長電話', '家長電話', 30))
COURSE = (('score', '保證分數', '保證分數', 20), ('cloud', '雲端課堂數', '雲端課堂數', 4), ('gift', '贈送課程內容', '贈送課程內容', 60),
          ('gift_n', '贈送課程堂數', '贈送課程堂數', 4))
MONEY = (('receipt', '收據編號', '收據編號', 40), ('inst_n', '分期期數', '分期期數', 3), ('inst_pay', '月付金', '分期月付金', 9))
NUMS = ('cloud', 'gift_n', 'inst_n', 'inst_pay')      # 只能填數字
# 其餘要人工填的空格（2026-12-29 使用者要求「基本上從這裡填完權益書需要填的內容」）：區塊 → （協議書的空格名稱, 顯示名稱, 種類）。
# 畫面只顯示所選校區的範本有的（labels_of）；簽名、簽署日期、同意由學生在協議書上完成，日期、課程表、AI學習系統依班別自動帶入
MORE = {
    'person': (('身分證統一編號', '身分證字號', 'text'), ('出生年月日', '出生年月日', 'date'), ('性別', '性別', 'sex'), ('電話', '市話', 'tel')),
    'guard': (('法定代理人關係', '關係', 'text'), ('法定代理人身分證統一編號', '身分證字號', 'text'), ('法定代理人聯絡電話', '聯絡電話', 'tel'), ('法定代理人地址', '地址', 'text')),
    'ads': (('未到班上課傳簡訊告知家長', '未到班上課傳簡訊告知家長', 'check'),) + tuple(('廣告來源：' + x, x, 'check') for x in ('網際網路', '校園推廣', '報紙雜誌', '親朋好友', '路過傳單', '招牌', '特約企業')),
    'course': (('程度', '英文課程程度', 'text'), ('贈送課程月數', '贈送課程月數', 'num'), ('原課程期限加幾個月', '贈課延長幾個月', 'num'), ('插班開課日', '插班開課日', 'date'),
               ('時間制每週時數', '時間制每週時數', 'text'), ('時間制每週堂數', '時間制每週堂數', 'text'), ('當週已出席堂數', '當週出席超過幾堂不補課', 'text'),
               ('課程科目與時數', '課程科目與時數（第四條）', 'text'), ('第四條課程科目內容', '課程科目內容（第四條）', 'text'), ('每週授課時數', '每週授課時數', 'text'),
               ('第五條課程科目內容', '課程科目內容（第五條）', 'text'), ('保證期間', '保證期間', 'text'), ('上課科目名稱', '上課科目名稱（第七條）', 'text'), ('上課教室', '上課教室', 'text'),
               ('科目每週時數', '科目每週時數', 'text'), ('科目全部時數', '科目全部時數', 'text')),
    'course_ck': (('贈送課程直接開啟', '贈送課程直接開啟', 'check'), ('請假7天至30天', '請假 7 天至 30 天', 'check'), ('請假7天至90天', '請假 7 天至 90 天', 'check'), ('履約保證保險', '履約保證保險', 'check')),
    'money': (('註冊金額（計算方式）', '註冊金額計算方式', 'text'), ('學費', '學費', 'num'), ('雜費', '雜費', 'num'), ('講義費', '講義費', 'num'), ('代辦費', '代辦費', 'num'), ('其他費用', '其他費用', 'num'),
              ('一次繳納期限', '一次繳納期限', 'date'), ('貸款機構名稱', '分期銀行／貸款機構', 'text'), ('貸款機構得收取費用', '貸款機構得收取費用', 'num'),
              ('分期第一期繳交日', '第一期繳交日', 'date'), ('分期第一期金額', '第一期金額', 'num'), ('贈品價值', '贈品價值', 'num'), ('其他退費方式', '其他退費方式', 'text')),
    'money_ck': (('退費：現金（含匯款）', '現金（含匯款）', 'check'), ('退費：信用貸款', '信用貸款', 'check'), ('退費：其他', '其他', 'check')),
}
# 課程區的收合小組（2026-12-29 使用者要求「同性質的選項一起收起來」）：（標題, 欄位）；COURSE、MORE 的 course／course_ck 每一項都要在其中一組
TIMED_GROUP = '時間制・補課・請假'      # 選了時間制、密集班或不限堂數的班別時自動展開
COURSE_GROUPS = (
    ('贈送課程', ('gift', 'gift_n', '贈送課程月數', '原課程期限加幾個月', '贈送課程直接開啟')),
    (TIMED_GROUP, ('時間制每週時數', '時間制每週堂數', '當週已出席堂數', '請假7天至30天', '請假7天至90天')),
    ('課程科目・時數・教室', ('課程科目與時數', '第四條課程科目內容', '每週授課時數', '第五條課程科目內容', '上課科目名稱', '上課教室', '科目每週時數', '科目全部時數')),
    ('其他課程資料', ('score', 'cloud', '程度', '插班開課日', '保證期間', '履約保證保險')))
# 費用區的收合小組（同一天使用者看費用區說「這裡也是同理」）：MONEY、MORE 的 money／money_ck 每一項都要在其中一組
INST_GROUP = '分期資料'      # 付款方式選了分期才出現，並自動展開
MONEY_GROUPS = (
    ('繳費資料', ('receipt', '註冊金額（計算方式）', '一次繳納期限', '學費', '雜費', '講義費', '代辦費', '其他費用')),
    (INST_GROUP, ('inst_n', 'inst_pay', '貸款機構名稱', '貸款機構得收取費用', '分期第一期繳交日', '分期第一期金額')),
    ('退費・贈品', ('退費：現金（含匯款）', '退費：信用貸款', '退費：其他', '其他退費方式', '贈品價值')))
INST_ONLY = ('貸款機構名稱', '貸款機構得收取費用', '分期第一期繳交日', '分期第一期金額')      # 選了分期才顯示
# 每種語言各填一次的（雙修時空格名稱前面加語言，例如「韓文第1期學費」）
TERM = (('堂數制每週堂數', '每週堂數', 'text'), ('補課期限（月）', '補課期限（月）', 'num'))
FEES = tuple((n, f'第{n}期學費', f'第{n}期時數') for n in range(1, ap.PERIOD_MAX + 1))
ALIAS = {'分期幾期': '分期期數', '月付金': '分期月付金', '分期銀行': '貸款機構名稱'}      # 各校範本名稱不同、同一項資料
INSTAL = {'momo': 'MOMO分期', '銀行分期': '銀行分期'}


def timed_plans():
    """要填時間制、請假那一組的班別：名稱有「密集」，或有語言科目不限堂數（和協議書判斷堂數制同一套規則）。"""
    return {r['id'] for r in q("SELECT id FROM plans WHERE name LIKE '%密集%' OR id IN (SELECT ps.plan_id FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id "
                               "WHERE ps.quota IS NULL AND s.grp IN ('英文','日文','韓文') AND s.name NOT LIKE '%發音%')")}


def english_plans():
    """有英文科目的班別（協議書課程表的「程度」只有英文課程有）。"""
    return {r['plan_id'] for r in q("SELECT DISTINCT ps.plan_id FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE s.grp='英文'")}


def init_db(c):
    c.executescript(SCHEMA)
    if 'info' not in {r[1] for r in c.execute('PRAGMA table_info(student_numbers)')}:
        c.execute("ALTER TABLE student_numbers ADD COLUMN info TEXT DEFAULT ''")


def info_of(r):
    """這一筆另外填的學員、課程、費用資料（加密存放）。"""
    try:
        return json.loads(staff_hr.dec(r['info'])) if r['info'] else {}
    except ValueError:
        return {}


def values_for(fields, r):
    """新增學號時填的資料 → 協議書的填寫內容 {空格代號: 內容}。各校區範本的名稱後面可能多「（甲方）」「（契約）」，視為同一項；同一項資料（data-key）的每一格都帶。"""
    x, pays, put = info_of(r), json.loads(r['pays'] or '[]'), {}
    put.update({label: x[k] for k, _, label, _ in PERSON + COURSE + MONEY if x.get(k)})
    total = lambda *ms: sum(p['amt'] for p in pays if p['m'] in ms)
    for m, label in (('現金', '現金'), ('刷卡', '刷卡'), ('轉帳', '轉帳')):
        if total(m):
            put.update({label: '1', label + '金額': str(total(m))})
    loan, ways = total(*INSTAL), [m for m in INSTAL if total(m)]
    if loan:
        put.update({'銀行分期': '1', '分期方式': INSTAL[ways[0]], '分期繳納': '1', '分期總金額': str(loan)})
        if ways == ['momo']:
            put['貸款機構名稱'] = 'MOMO'
        n = int(x.get('inst_n') or 0)
        if n and not x.get('inst_pay') and loan % n == 0:
            put['分期月付金'] = str(loan // n)
    elif pays:
        put.update({'一次全部繳納': '1', '一次繳納期限': r['day'] or ''})      # 已經實收，沒有另外填期限就是登記當天
    if pays:
        put['完成註冊金額'] = put['繳費總金額'] = str(total(*PAYS))
    if r['specialist']:
        put['專員簽名'] = r['specialist']
    if (x.get('plan') or {}).get('plan_id'):      # 新竹版：沒有另外寫就用班別名稱
        p = q1('SELECT name FROM plans WHERE id=?', (x['plan']['plan_id'],))
        put.update({k: p['name'] for k in ('第四條課程科目內容', '上課科目名稱') if p})
    more = x.get('more') or {}
    for a, b in (('每週授課時數', '科目每週時數'), ('科目每週時數', '每週授課時數')):      # 新竹版同一門課的每週時數寫兩處，填一處就好
        if more.get(a):
            put.setdefault(b, more[a])
    put.update(split(pays, x))      # 各期學費、時數：沒填的平均分
    put.update(more)
    get = lambda f: put.get(plain(f['label'])) or put.get(ALIAS.get(plain(f['label']), ''))
    keys = {f['key']: get(f) for f in fields if f['key'] and get(f)}
    out = {}
    for f in fields:
        v = get(f) or keys.get(f['key'] or None)
        if v and f['t'] in ('text', 'area', 'check', 'date'):
            out[f['id']] = v
    return out


def plain(s):
    return re.sub(r'（(甲方|契約)）$', '', s)


def template_of(branch):
    """這個校區用的範本：校區專用的，沒有就用不限校區那一份；都沒有回 None。"""
    ts, campus = q('SELECT * FROM agr_templates WHERE active=1 ORDER BY id'), cls.campus_of(branch) if branch else ''
    return next((t for t in ts if t['campus'] == campus), None) or next((t for t in ts if not t['campus']), None)


def labels_of(branch):
    """這個校區的協議書有哪些空格（畫面只顯示用得到的欄位）。"""
    t = template_of(branch)
    out = {plain(f['label']) for f in agr.fields_of(t['body'])} if t else set()
    out |= {ALIAS[x] for x in out if x in ALIAS} | ({'程度'} if any(x.endswith(' 程度') for x in out) else set())
    mine = [k for g in MORE.values() for k, *_ in g] + [k for k, *_ in TERM] + [k for _, *ks in FEES for k in ks] + [k for _, _, k, _ in PERSON + COURSE + MONEY]
    return sorted(out & set(mine))


def _plan_info(pid):
    """班別 → {語言: 是否限堂數}、名稱、是否有英文。"""
    p = q1('SELECT * FROM plans WHERE id=?', (pid,))
    lim = {}
    for s in q("SELECT ps.quota, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=? AND s.name NOT LIKE '%發音%'", (pid,)):
        lim[s['grp']] = lim.get(s['grp'], False) or s['quota'] is not None
    return p, lim


def _spans(pl, p, names):
    """各語言的（開始日, 結束日）；沒填結束日照班別算。"""
    out = {}
    for g in names:
        u = f'_{g}' if g else ''
        a, b = cls.pdate(pl.get('start' + u)), cls.pdate(pl.get('end' + u))
        out[g] = (a, b or (cls.plan_end(a, p['months'], p['days']) if a else None))
    return out


def _share(total, filled, unit=1):
    """總數平均分到空白的幾期：filled＝各期已經填的（None＝空白）→ 各期的數字，合計剛好等於總數；除不盡時前面幾期各多一個單位。
    已經填的合計超過（或剛好等於）總數時不分，由工作人員自行填寫。"""
    k = [i for i, x in enumerate(filled) if x is None]
    n, odd = divmod(total - sum(x or 0 for x in filled), unit)
    if not k or n < 0 or n + odd <= 0:
        return {}
    a, more = divmod(n, len(k))
    out = {i: (a + (j < more)) * unit for j, i in enumerate(k)}
    out[k[-1]] += odd
    return out if all(out.values()) else {}


def split(pays, x):
    """各期學費、時數依期數平均（2027-01-02 使用者要求）→ {協議書的空格名稱: 數字}，只算沒有填的那幾期。
    學費總額＝實收費用合計，雙修時兩個語言的每一期金額相同；時數＝協議書課程表上該語言的總堂數（不含贈送的發音課）× 1.5 小時，每期都是整數堂。"""
    pl, more, out = x.get('plan') or {}, x.get('more') or {}, {}
    p = q1('SELECT * FROM plans WHERE id=?', (pl['plan_id'],)) if pl.get('plan_id') else None
    if not p:
        return out
    names = list(ap.plan_langs().get(p['id'], {})) or ['']
    count = {g: len(ap.periods(*d)) or 1 for g, d in _spans(pl, p, names).items()}
    if max(count.values()) > ap.PERIOD_MAX:      # 協議書的表格寫不下，合計對不起來
        return out
    cells = [f'{g}第{n}期學費' for g in names for n in range(1, count[g] + 1)]
    for i, n in _share(sum(y['amt'] for y in pays), [int(more[k]) if more.get(k) else None for k in cells]).items():
        out[cells[i]] = str(n)
    subs = q('SELECT ps.quota, s.name, s.grp FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id WHERE ps.plan_id=?', (p['id'],))
    for g in names:
        rows = [s for s in subs if s['grp'] == (g or s['grp'])]
        n = int(pl.get('lessons' + (f'_{g}' if g else '')) or 0)
        if not rows or any(s['grp'] not in ap.LANGS for s in rows):      # 雅思口說一對一一堂 20 分鐘、雲端課，不是 1.5 小時
            continue
        rows = [s for s in rows if '發音' not in s['name']]      # 贈送的發音課沒有寫在協議書的課程表，時數要和課程表的堂數一致
        n = n or (0 if any(s['quota'] is None for s in rows) else sum(s['quota'] for s in rows))
        cells = [f'{g}第{i}期時數' for i in range(1, count[g] + 1)]
        try:
            filled = [float(more[k]) if more.get(k) else None for k in cells]
        except ValueError:      # 填了文字，不猜
            continue
        for i, h in _share(n * LESSON, filled, LESSON).items():
            out[cells[i]] = f'{h:g}'
    return out


def _months(a, b):
    a, b = cls.pdate(a), cls.pdate(b)
    return ap.months_of(a, b) if a and b else None


def missing(v, x):
    """這一頁填的資料建立協議書後，工作人員要填的部分還缺哪些 → ([{name: 表單欄位, label: 名稱}], {表單欄位: 建議})。
    2027-01-02 使用者要求「填完這個地方協議書內容就完成」。只列這個校區的範本有、而且這個班別與付款方式用得到的；
    選填的（保證分數、贈課、插班…）與學生自己填的不列。送出前的提示與建立後的訊息共用這一份。"""
    have, more, out = set(labels_of(v['branch'])), x.get('more') or {}, []
    auto = split(json.loads(v['pays'] or '[]'), x)      # 各期學費、時數沒填時平均帶入，欄位裡先寫出數字
    hint = {f'f:{k}': n for k, n in auto.items()}

    def need(k, label=None, lang=''):
        """k＝協議書的空格名稱；lang＝雙修各語言各填一次。"""
        box = next((b for b in PERSON + COURSE + MONEY if b[2] == k), None)
        if k in have and lang + k not in auto and not (x.get(box[0]) if box else more.get(lang + k)):
            out.append(dict(name=box[0] if box else f'f:{lang}{k}', label=label or next((n for g in MORE.values() for a, n, _ in g if a == k), lang + (box[1] if box else k))))

    pl, pays = x.get('plan') or {}, {p['m'] for p in json.loads(v['pays'] or '[]')}
    if not pl.get('plan_id'):
        out.append(dict(name='plan_id', label='班別'))
    else:
        p, lim = _plan_info(pl['plan_id'])
        names = list(ap.plan_langs().get(p['id'], {})) or ['']
        dense, span = '密集' in p['name'], _spans(pl, p, names)
        timed = dense or any(not y and not pl.get('lessons' + (f'_{g}' if len(names) > 1 else '')) for g, y in lim.items() if g in ap.LANGS)
        if '英文' in lim:
            need('程度')
        # 補課期限沒填時依班別帶入（finish），欄位裡先寫出是幾個月
        a, b = span[''] if '' in span else (min((d[0] for d in span.values() if d[0]), default=None), None)
        mk = ap.makeup_spans(p, a, b, {} if '' in span else {g: d for g, d in span.items() if d[0]}) if a else {}
        for g in names:
            n = _months(mk.get(f'{g}補課開始日'), mk.get(f'{g}補課結束日'))
            if n:
                hint[f'f:{g}補課期限（月）'] = f'{n}（依班別）'
        for g in names:
            u, (a, b) = f'_{g}' if g else '', span[g]
            if not dense and (pl.get('lessons' + u) or (lim.get(g) if g else any(lim.values()))):      # 限堂數的語言才有補課期限
                need('堂數制每週堂數', f'{g}每週堂數', g)
                if f'f:{g}補課期限（月）' not in hint:
                    need('補課期限（月）', f'{g}補課期限（月）', g)
            for n in range(1, min(len(ap.periods(a, b)) or 1, ap.PERIOD_MAX) + 1):
                need(f'第{n}期學費', f'{g}第 {n} 期學費', g)
                need(f'第{n}期時數', f'{g}第 {n} 期時數', g)
        if timed:
            for k in ('時間制每週時數', '時間制每週堂數', '當週已出席堂數'):
                need(k)
            if have & set(agr.LEAVE_TERMS) and not any(more.get(k) for k in agr.LEAVE_TERMS):
                out.append(dict(name='f:' + agr.LEAVE_TERMS[0], label='請假天數（勾選一項）'))
        for k in ('課程科目與時數', '每週授課時數', '上課教室', '科目全部時數'):
            if k != '每週授課時數' or not more.get('科目每週時數'):
                need(k)
        if '保證' in p['name']:
            for k in ('第五條課程科目內容', '保證期間'):
                need(k)
    if x.get('gift'):
        need('贈送課程堂數')
    if x.get('gift_n'):
        need('贈送課程內容')
    if not pays:
        out.append(dict(name='pay_a', label='實收費用'))
    for k in ('收據編號', '註冊金額（計算方式）', '學費'):
        need(k)
    if pays & set(INSTAL):
        need('分期期數')
        loan, n = sum(p['amt'] for p in json.loads(v['pays']) if p['m'] in INSTAL), int(x.get('inst_n') or 0)
        if n and loan % n:      # 除得盡時自動算好
            need('分期月付金')
        if 'momo' not in pays:
            need('貸款機構名稱')
        for k in ('貸款機構得收取費用', '分期第一期繳交日', '分期第一期金額'):
            need(k)
    back = [k for k, *_ in MORE['money_ck']]
    if have & set(back) and not any(more.get(k) for k in back):
        out.append(dict(name='f:' + back[0], label='退費方式（勾選一項）'))
    if more.get('退費：其他'):
        need('其他退費方式')
    if not v['specialist']:
        out.append(dict(name='specialist', label='專員'))
    return out, hint


def finish(c, a, r):
    """協議書建立、班別帶入之後再帶一次這一頁填的內容：雙修的欄位要等班別帶入才有；每週堂數、程度也寫進課程表勾選的那幾列。"""
    d, fs = agr.data_of(a), agr.fields_of(a['body'])
    was = d.get('v', {})
    v, more = dict(was, **values_for(fs, r)), info_of(r).get('more') or {}
    _rows(fs, v, more)
    if agr.no_leave(a, a['body'], v):      # 堂數制：請假兩格打叉、不能勾
        v.update({f['id']: '' for f in fs if f['label'] in agr.LEAVE_TERMS})
    d['v'] = v
    agr._follow_makeup(c, a, a['body'], was, v)      # 填了補課期限幾個月：補課期間照月數算
    ids = {f['label']: f['id'] for f in fs}
    for g in ap.MK_KEYS:      # 沒填幾個月：依班別算好的補課期間帶入月數
        m, n = ids.get(f'{g}補課期限（月）'), _months(*(v.get(ids.get(f'{g}{k}')) for k in ('補課開始日', '補課結束日')))
        if m and n and not v.get(m):
            v[m] = str(n)
    c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (agr.pack(d), a['id']))


def fill_rows(c, a):
    """建立協議書之後才選班別：新增學號時填的程度、每週堂數寫進課程表空白的格子。"""
    r = c.execute('SELECT * FROM student_numbers WHERE agr_id=?', (a['id'],)).fetchone()
    more = info_of(r).get('more') if r else None
    if more:
        d = agr.data_of(a)
        _rows(agr.fields_of(a['body']), d.setdefault('v', {}), more)
        c.execute('UPDATE agreements SET data=?, rev=rev+1 WHERE id=?', (agr.pack(d), a['id']))
        agr.edited(c, a['id'])


def _rows(fs, v, more):
    on = {f['label'][:-3] for f in fs if f['label'].endswith(' 權限') and v.get(f['id'])}
    week = more.get('英文堂數制每週堂數') or more.get('堂數制每週堂數') or more.get('時間制每週堂數')
    for f in fs:
        row, _, what = f['label'].rpartition(' ')
        x = {'程度': more.get('程度'), '一週堂數': week}.get(what)
        if row in on and x and not v.get(f['id']):
            v[f['id']] = x


def ym_of(d):
    """2026-12-28 → 11512（民國年＋月份）。"""
    return f'{d.year - 1911:03d}{d.month:02d}'


def auto_no(d):
    return ym_of(d) >= AUTO_FROM


def number(branch, ym, seq):
    return f'{LETTERS[cls.campus_of(branch)]}{FIXED}{ym}{seq:03d}'


def used(c, ym, skip=0):
    """這個月已經用掉的流水號 → 用在哪裡（skip＝不看正在修改的這一筆）。"""
    Student = cls._['Student']
    out = {}
    nos = [(r['student_no'], r['name']) for t in ('learners', 'legacy_learners')
           for r in c.execute(f'SELECT student_no, name FROM {t} WHERE student_no LIKE ?', (f'%{FIXED}{ym}%',))]
    nos += Student.query.filter(Student.student_no.like(f'%{FIXED}{ym}%')).with_entities(Student.student_no, Student.name).all()
    for no, name in nos:
        m = NO_RE.match((no or '').strip().upper())
        if m and m.group(1) == ym:
            out[int(m.group(2))] = f'{no} {name}'
    for r in c.execute('SELECT * FROM student_numbers WHERE ym=? AND id<>?', (ym, skip)):
        out[r['seq']] = f"{r['no']} {r['name']}" + ('（已作廢）' if r['status'] == 'void' else '')
    return out


def next_seq(c, ym):
    """下一號（自動編號、頁面提示「目前編到」共用）。學員資料裡單獨跳太遠的號碼（超過 JUMP，多半是打錯，例如編到 036 時有一筆 100）不跟著跳，
    但輪到時會避開；在這裡登記的（含自己填的）一定接著編。"""
    taken = used(c, ym)
    n = max([FLOOR.get(ym, 0)] + [r['seq'] for r in c.execute('SELECT seq FROM student_numbers WHERE ym=?', (ym,))])
    for x in sorted(taken):
        if n < x <= n + JUMP:
            n = x
    n += 1
    while n in taken:
        n += 1
    return n


def line_of(r):
    """貼到 LINE 記事本的那一行，格式照使用者給的例子。"""
    pays = ' '.join(f"{p['m']}{' ' if p['m'].isascii() else ''}{p['amt']}" for p in json.loads(r['pays'] or '[]'))
    return ' '.join(x for x in (r['no'], r['name'], r['course'], r['hours'], pays, r['note']) if x)


def view(r, linked=()):
    d = dict(r, pays=json.loads(r['pays'] or '[]'), line=line_of(r), linked=r['no'] in linked)
    d['total'] = sum(p['amt'] for p in d['pays'])
    return d


def campus_branches():
    return [b for b in cls.branches() if cls.campus_of(b['name']) in LETTERS and agr.branch_ok(b['name'])]


def get(rid):
    """看得到的一筆，沒有回 None。"""
    r = q1('SELECT * FROM student_numbers WHERE id=?', (rid or 0,))
    return r if r and agr.branch_ok(r['branch']) else None


def pickable():
    """協議書「選擇學員」的清單：看得到的、沒作廢、還沒有協議書的學號（協議書刪除後會再出現），新的在前。"""
    return [dict(r, line=line_of(r), known=info_of(r)) for r in q("SELECT * FROM student_numbers WHERE status='ok' AND COALESCE(agr_id, 0) NOT IN "
                                               "(SELECT id FROM agreements WHERE COALESCE(deleted_at,'')='') ORDER BY ym DESC, seq DESC") if agr.branch_ok(r['branch'])]


def find(name='', branch='', phone='', l=None):
    """同一個人新增過、還沒有協議書的學號（從學員頁建立、或自行填寫姓名時用）：學員看學號與姓名，自行填寫看姓名、校區與手機；不是剛好一筆就不猜。"""
    if l:
        hit = [r for r in pickable() if r['no'] == (l['student_no'] or '').strip().upper() and agr.norm(r['name']) == agr.norm(l['name']) and r['branch'] == l['branch']]
    else:
        n = agr.digits(phone or '')
        hit = [r for r in pickable() if n and agr.norm(r['name']) == agr.norm(name or '') and r['branch'] == branch and agr.digits(r['known'].get('phone', '')) == n]
    return hit[0] if len(hit) == 1 else None


def months():
    """可自動編號、頁面提示「目前編到」的月份：上個月、本月、下個月。"""
    first = today().replace(day=1)
    return [(first - timedelta(days=1)).replace(day=1), first, (first + timedelta(days=32)).replace(day=1)]


def _text(k, n):
    return re.sub(r'\s+', ' ', request.form.get(k, '')).strip()[:n]


def _plan_form(x):
    """班別、期間、堂數（欄位名稱和協議書頁的「方案」相同）→ 錯誤訊息；內容寫進 x['plan']。"""
    pid = _text('plan_id', 9)
    if not pid:
        return ''
    p = q1('SELECT * FROM plans WHERE id=? AND active=1', (int(pid) if pid.isdecimal() else 0,))
    if not p:
        return '請重新選擇班別'
    names = ap.plan_langs().get(p['id'], {})
    plan = dict(plan_id=str(p['id']))
    x['plan'] = plan
    for g in names or ('',):
        k = f'_{g}' if g else ''
        raw = [_text(f'{a}{k}', 10) for a in ('start', 'end')]
        d1, d2 = map(cls.pdate, raw)
        n = _text(f'lessons{k}', 10)
        plan.update({f'start{k}': raw[0], f'end{k}': raw[1], f'lessons{k}': n})
        if not d1:
            return f'請填寫{g}開始日'
        if raw[1] and (not d2 or d2 < d1):
            return f'{g}結束日不能早於開始日'
        if n and not re.fullmatch(r'\d{1,4}', n, re.ASCII):
            return '堂數請填寫數字'
    return ''


def _more():
    """其餘協議書空格 → ({空格名稱: 內容}, 錯誤訊息)。"""
    out, err = {}, ''
    kinds = [(k, label, t) for g in MORE.values() for k, label, t in g]
    for g in ('',) + ap.LANGS:
        kinds += [(g + k, g + label, t) for k, label, t in TERM]
        kinds += [(g + k, g + k, t) for _, fee, hours in FEES for k, t in ((fee, 'num'), (hours, 'text'))]
    for k, label, t in kinds:
        x = _text('f:' + k, 120)
        if t == 'num':
            x = re.sub(r'[,\s元$]', '', x)
            if x and not re.fullmatch(r'\d{1,8}', x, re.ASCII):
                err = err or f'「{label}」請填數字'
        elif t == 'date':
            d = cls.pdate(x)
            x = d.isoformat() if d else ''
        elif t == 'check':
            x = '1' if x else ''
        if x:
            out[k] = x
    return out, err


def _form(full=True):
    """表單 → (欄位, 另外填的資料, 錯誤訊息)。full＝False：已建立協議書的，只改學號、姓名那幾項。"""
    fm = request.form
    d = cls.pdate(fm.get('day'))
    v = dict(no=re.sub(r'\s', '', unicodedata.normalize('NFKC', fm.get('no', ''))).upper()[:20], branch=_text('branch', 40), name=_text('name', 50),
             day=d.isoformat() if d else '', hours=_text('hours', 30), specialist=_text('specialist', 50), note=_text('note', 100))
    pays, err = [], ''
    for m, a in zip(fm.getlist('pay_m'), fm.getlist('pay_a')):
        a = re.sub(r'[,\s元$]', '', a)
        if not a:
            continue
        if not re.fullmatch(r'\d{1,8}', a, re.ASCII) or m not in PAYS:
            err = '付款金額請填數字'
            continue
        if int(a):
            pays.append(dict(m=m, amt=int(a)))
    v['pays'] = json.dumps(pays, ensure_ascii=False)
    x = dict(phone=_text('phone', 30), email=_text('email', 120).lower())
    for k, label, _, n in PERSON + COURSE + MONEY:
        x[k] = _text(k, n + 4)
        if k in NUMS:
            x[k] = re.sub(r'[,\s元$]', '', x[k])
            if x[k] and not re.fullmatch(r'\d{1,%d}' % n, x[k], re.ASCII):
                err = err or f'「{label}」請填數字'
        x[k] = x[k][:n]
    x['more'], bad = _more()
    err = err or bad
    if full and x['phone'] and not agr.PHONE_OK.match(re.sub(r'[\s\-()（）]', '', x['phone'])):      # 2026-12-31 使用者要求「手機不用填」；有填才檢查格式，和簽署頁相同
        err = '手機格式不正確，請填 09 開頭的 10 碼號碼；國外號碼請以 + 開頭'
    if x['email'] and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', x['email']):
        err = err or '電子郵件格式不正確'
    err = err or _plan_form(x)
    m = NO_RE.match(v['no'])
    if v['branch'] not in {b['name'] for b in campus_branches()}:
        err = '請選擇校區'
    elif not v['name']:
        err = '請填寫學生姓名'
    elif not d:
        err = '請選擇日期'
    elif auto_no(d):
        v['no'], raw = '', _text('seq', 9)      # 學號在 _add／_edit 決定
        if raw and not (re.fullmatch(r'\d{1,3}', raw, re.ASCII) and int(raw)):
            err = '「本月第幾位」請填 1～999'
    elif not m or not v['no'][0].isalpha() or m.group(2) == '000':
        err = '學號格式不正確，請確認校區代號、213、年月與三位數號碼，例如 ' + number(v['branch'], ym_of(d), 29)
    elif v['no'][0] != LETTERS[cls.campus_of(v['branch'])]:
        err = f"學號開頭與校區不符，{v['branch']}為 {LETTERS[cls.campus_of(v['branch'])]}"
    elif m.group(1) != ym_of(d):
        err = f"學號的年月（{int(m.group(1)[:3])} 年 {int(m.group(1)[3:])} 月）與日期不同"
    if x.get('plan'):      # LINE 那一行的方案用班別名稱（方案簡稱 2026-12-29 使用者要求拿掉）
        p = q1('SELECT name FROM plans WHERE id=?', (x['plan']['plan_id'],))
        v['course'] = p['name'][:60] if p else ''
    return v, {k: y for k, y in x.items() if y}, err


def _split(no):
    m = NO_RE.match(no)
    return m.group(1), int(m.group(2))


def _add(v, x):
    """登記一筆 → (id, 錯誤訊息)。編號、檢查重複都在寫入鎖裡，兩個人同時按也不會重號。"""
    d, raw = cls.pdate(v['day']), _text('seq', 9)
    auto = auto_no(d)
    if auto and d.replace(day=1) not in months():
        return 0, '日期僅可選擇上個月、本月或下個月'
    ym, n = (ym_of(d), int(raw or 0)) if auto else _split(v['no'])
    if auto and raw == _text('auto', 9):      # 沒有自己改過：以儲存當下的下一號為準
        n = 0
    with Tx() as c:
        taken = used(c, ym)
        if auto:
            n = n or next_seq(c, ym)
            if n > 999:
                return 0, '本月號碼已用到 999，請自行填寫尚未使用的號碼'
            v['no'] = number(v['branch'], ym, n)
        if n in taken:
            return 0, f'第 {n:03d} 號已使用：{taken[n]}'
        row = dict(v, ym=ym, seq=n, info=agr.pack(x) if x else '', created_at=now_str(), created_by=who())
        rid = c.execute(f"INSERT INTO student_numbers ({', '.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values())).lastrowid
    admin.log_action('新增學號', f"{v['no']} {v['name']}")
    return rid, ''


def live_agreement(r):
    return q1("SELECT * FROM agreements WHERE id=? AND COALESCE(deleted_at,'')=''", (r['agr_id'],)) if r['agr_id'] else None


def _edit(r, v, x):
    a, d = live_agreement(r), cls.pdate(v['day'])
    if ym_of(d) != r['ym'] and (auto_no(d) or r['ym'] >= AUTO_FROM):
        return '日期須與學號同一個月；要換月份請作廢後重新登記'
    if auto_no(d):      # 代號跟著校區，「本月第幾位」可以改
        v['no'] = number(v['branch'], r['ym'], int(_text('seq', 9) or r['seq']))
    if v['no'] != r['no']:
        if q1('SELECT 1 FROM learners WHERE student_no=?', (r['no'],)):
            return '此學號已用於學員資料，無法變更'
        if a and a['status'] != 'open':
            return '協議書已簽署，無法變更學號'
    if v['branch'] != r['branch'] and a:
        return '此學號已建立協議書，無法變更校區'
    ym, n = _split(v['no'])
    row = dict(v, ym=ym, seq=n)
    if r['course'] and (info_of(r).get('plan') or {}).get('plan_id') == (x.get('plan') or {}).get('plan_id'):      # 班別沒有換，保留以前填的方案簡稱
        row.pop('course', None)
    if not a:      # 已建立協議書的，其他資料在協議書上修改
        row['info'] = agr.pack(x) if x else ''
    with Tx() as c:
        taken = used(c, ym, r['id'])
        if n in taken:
            return f'第 {n:03d} 號已使用：{taken[n]}'
        if a:
            a = c.execute('SELECT * FROM agreements WHERE id=?', (a['id'],)).fetchone()
            if v['no'] != r['no'] and a['status'] != 'open':
                return '協議書已簽署，無法變更學號'
            if a['status'] == 'open':
                _carry(c, a, r, dict(r, **row))
        c.execute(f"UPDATE student_numbers SET {', '.join(k + '=?' for k in row)} WHERE id=?", (*row.values(), r['id']))
    admin.log_action('學號：修改', f"{r['no']} {r['name']}" + (f" → {v['no']} {v['name']}" if (v['no'], v['name']) != (r['no'], r['name']) else ''))
    return ''


def _carry(c, a, old, new):
    """已建立、尚未簽署的協議書：這一頁改了學號、姓名、費用、專員，協議書上仍是原本帶入的那一格就跟著換；工作人員在協議書上另外改過的不動。"""
    d, fs = agr.data_of(a), agr.fields_of(a['body'])
    v, kept, other = d.setdefault('v', {}), [], {'no': 'student_no', 'name': 'name'}
    x, y = values_for(fs, old), values_for(fs, new)
    for f in fs:
        for col, key in other.items():
            if f['key'] == key:
                x[f['id']], y[f['id']] = old[col], new[col]
        i = f['id']
        if x.get(i, '') == y.get(i, ''):
            continue
        if (v.get(i) or '') == x.get(i, ''):
            v[i] = y.get(i, '')
        elif v.get(i) != y.get(i):
            kept.append(plain(f['label']))
    name = new['name'] if a['name'] == old['name'] else a['name']
    c.execute('UPDATE agreements SET data=?, name=?, rev=rev+1 WHERE id=?', (agr.pack(d), name, a['id']))
    agr.edited(c, a['id'])
    if kept:
        flash('協議書上另外修改過的欄位沒有變動，請核對：' + '、'.join(dict.fromkeys(kept)), 'warn')


def _agreement(r):
    """依這一筆建立協議書並帶入資料 → 協議書 id；範本照校區（沒有專用的用不限校區那一份），沒有可用範本回 0。"""
    t = template_of(r['branch'])
    if not t:
        return 0
    x = info_of(r)
    return agr.new_agreement(t, r['branch'], dict(name=r['name'], phone=x.get('phone', ''), email=x.get('email', ''), student_no=r['no']), reg=r)


@cls.bp.route('/admin/classes/student-numbers', methods=['GET', 'POST'])
@staff_only
def student_numbers():
    fm, err, keep, new = request.form, '', None, 0
    if request.method == 'POST':
        act = fm.get('action')
        if act == 'check':      # 填寫中：回報協議書還缺哪些欄位，不存檔
            v, x, _e = _form()
            need, hint = missing(v, x) if v['branch'] in {b['name'] for b in campus_branches()} else ([], {})
            return jsonify(need=need, hint=hint)
        r = get(fm.get('id', type=int)) if act != 'add' else None
        if act != 'add' and not r:
            abort(404)
        if act in ('void', 'restore'):
            with Tx() as c:
                c.execute('UPDATE student_numbers SET status=? WHERE id=?', ('void' if act == 'void' else 'ok', r['id']))
            admin.log_action('學號：' + ('作廢' if act == 'void' else '復原'), f"{r['no']} {r['name']}")
            flash(f"{r['no']} 已" + ('作廢，號碼保留不再使用' if act == 'void' else '復原'), 'ok')
            return redirect(url_for('cls.student_numbers', month=r['ym']))
        if act not in ('add', 'edit'):
            abort(400)
        v, x, err = _form(full=act == 'add' or not live_agreement(r))
        if not err:
            if act == 'add':
                new, err = _add(v, x)
            else:
                err, new = _edit(r, v, x), r['id']
        if not err:
            if act == 'add' and fm.get('then') != 'stop':      # 2026-12-28 使用者要求「建立學員編號會自動連到合約書」
                aid = _agreement(get(new))
                left = missing(v, x)[0] if aid else []
                flash(f"已新增學號 {v['no']}" + ('，請接著建立協議書' if not aid else '，資料已帶入協議書' if left else '，協議書由工作人員填寫的內容已齊全，核對後即可複製連結給學生'), 'ok')
                if left:
                    flash('協議書尚缺：' + '、'.join(y['label'] for y in left), 'warn')
                return redirect(url_for('cls.agreement', aid=aid, reg=1) if aid else url_for('cls.agreements', reg=new) + '#new')
            flash('已儲存', 'ok')
            return redirect(url_for('cls.student_numbers', month=get(new)['ym'], new=new))
        flash(err, 'warn')
        # 填錯時保留剛剛填的內容
        keep = dict(v, pays=[dict(m=m, amt=a) for m, a in zip(fm.getlist('pay_m'), fm.getlist('pay_a')) if a.strip()],
                    id=r['id'] if r else 0, old=r['no'] if r else '', seq='' if fm.get('seq') == fm.get('auto') else fm.get('seq', ''), agr=bool(r and live_agreement(r)), info=x)
    if not keep:
        r = get(request.args.get('edit', type=int))
        if r and r['status'] != 'void' and admin.staff_can_write():
            keep = dict(view(r), old=r['no'], info=info_of(r), agr=bool(live_agreement(r)))
    c = cls.conn()
    try:
        last = {ym_of(m): next_seq(c, ym_of(m)) - 1 for m in months()}
    finally:
        c.close()
    rows = [r for r in q('SELECT * FROM student_numbers ORDER BY ym DESC, seq DESC') if agr.branch_ok(r['branch'])]
    yms = sorted({r['ym'] for r in rows} | {ym_of(today())}, reverse=True)
    f = {k: request.args.get(k, '').strip()[:50] for k in ('month', 'branch', 'q')}
    if f['month'] not in yms and f['month'] != 'all':
        f['month'] = ym_of(today())
    kw = f['q'].lower()
    rows = [r for r in rows if (f['month'] == 'all' or r['ym'] == f['month']) and (not f['branch'] or r['branch'] == f['branch'])
            and (not kw or kw in f"{line_of(r)} {r['specialist']}".lower())]
    people = {x['student_no']: x for x in q("SELECT id, student_no, branch FROM learners WHERE student_no<>''")}
    linked = set(people)
    agrs = {x['id'] for x in q("SELECT id FROM agreements WHERE COALESCE(deleted_at,'')=''")}
    rows = [dict(view(r, linked), agr=r['agr_id'] in agrs,
                 lid=people[r['no']]['id'] if r['no'] in people and cls.learner_ok(people[r['no']]) else None) for r in rows]      # 姓名點進學員頁
    just = get(request.args.get('new', type=int))
    mine = agr.my_campuses()
    bs = campus_branches()
    me = admin.current_user()
    return agr._nostore(render_template('classes/student_numbers.html', rows=rows, f=f, yms=yms, last=last, auto_from=AUTO_FROM, fixed=FIXED, keep=keep, branches=bs, scope=mine, pays=PAYS,
                                        letters={b['name']: LETTERS[cls.campus_of(b['name'])] for b in bs}, person=PERSON, course=COURSE, money=MONEY, nums=NUMS, more=MORE, term=TERM, fees=FEES, inst_only=INST_ONLY, course_groups=COURSE_GROUPS, timed_group=TIMED_GROUP, money_groups=MONEY_GROUPS, inst_group=INST_GROUP, timed=timed_plans(), english=english_plans(),
                                        labels={'': labels_of(''), **{b['name']: labels_of(b['name']) for b in bs}}, today=today().isoformat(), dual=ap.plan_langs(), groups=cls.SUBJECT_GROUP_ORDER,
                                        plans=q('SELECT * FROM plans WHERE active=1 ORDER BY name'),
                                        my_branch=just['branch'] if just else bs[0]['name'] if mine and bs else '',
                                        my_name=me.get('name') or me['username'],      # 不能叫 me：樣板底稿的 me 是整個帳號資料
                                        just=dict(view(just), agr=just['agr_id'] in agrs) if just else None))
