"""產生官網日檢、韓檢的「分級版」迷你模考（2026-12 使用者要求：日檢多分成「N5 還是 N4？」「N3 還是 N2？」「N2 還是 N1？」，韓檢照樣分三份）。

每份兩個級數、每級 10 題，共 20 題：
- 不分級版 public_site/mock/jlpt.json、topik.json 裡那兩級的題目（日檢每級 5 題、韓檢每級 4 題）
- 再從學生系統的模擬考題庫（jlpt_mock/、topik_mock/，原創）挑題目補到每級 10 題（PICKS 寫死挑哪幾題）

輸出 public_site/mock/jlpt54.json、jlpt32.json、jlpt21.json、topik12.json、topik34.json、topik56.json，
json 的 exam 欄位是原本的考試代號（jlpt／topik），school_mock 用它判斷科目。改完重跑：
    python tools/make_placement_mocks.py
"""
import copy
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import jlpt_mock  # noqa: E402
import topik_mock  # noqa: E402

MOCK_DIR = os.path.join(ROOT, 'public_site', 'mock')
SRC_DIR = os.path.join(ROOT, 'public_site', 'mock_src')   # 整份另外寫的題目（目前只有 topik56）
WHO = {'f': '女：', 'm': '男：'}


def clean(text):
    """題庫標記 → 純文字：<u>字</u> 變「字」，{漢字|よみ} 留漢字，其他 HTML 拿掉。"""
    text = re.sub(r'<u>\s*</u>|<u>(\s|　)+</u>', '＿＿', text)
    text = re.sub(r'<u>(.*?)</u>', r'「\1」', text)
    text = re.sub(r'\{([^{}|]+)\|([^{}|]+)\}', r'\1', text)
    text = re.sub(r'<br\s*/?>|</tr>|</p>|</div>|</li>', '\n', text)
    text = re.sub(r'</t[dh]>', '　', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'[ \t]+', ' ', text)
    return re.sub(r'\n\s*\n+', '\n', text).strip()


def audio_lines(cues):
    out = []
    for c in cues:
        if c['v'] == 'pause':
            continue
        out.append(WHO.get(c['v'][:1], '') + clean(c['t']))
    return out


def letters_in(text):
    """題庫解析用選項號碼（→ 2、1、3 錯），迷你模考的選項是 A～D，換成字母。"""
    abc = lambda m: chr(64 + int(m.group(0)))   # noqa: E731
    text = re.sub(r'(?<=→ )[1-4](?![0-9])', abc, text)
    text = re.sub(r'(?<![0-9.])[1-4](?=(?:、[1-4])* ?錯)', abc, text)
    text = re.sub(r'(?<=、)[1-4](?=(?:、[1-4])* ?錯)', abc, text)
    text = re.sub(r'(?<=。)[1-4](?= ?(是|意思|正是|也|才))', abc, text)
    return text


def mini_q(q, lv, stem=None):
    return {'lv': lv, 'q': clean(stem if stem is not None else q['stem']).replace('\n', ' '),
            'options': [clean(str(o)) for o in q['options']],
            'answer': chr(64 + q['answer']), 'explain': letters_in(clean(' '.join(q['explain'])))}


# ---------------------------------------------------------------------------
# 日檢：每級從題庫某一回挑 V 2 題、G 1 題、R 1 題、L 1 題
# ---------------------------------------------------------------------------

def jlpt_pick(level, rnd, lv):
    t = jlpt_mock.load(level, rnd)
    groups = [(s, g) for s in t['sections'] for g in s['groups']]
    qs = lambda g: [it for it in g['items'] if it['type'] == 'q']   # noqa: E731
    blank = lambda g: all('（　　）' in q['stem'] and '<u>' not in q['stem'] for q in qs(g))   # noqa: E731
    lang = [(s, g) for s, g in groups if g['kind'] == 'lang' and qs(g) and blank(g)]
    # 語彙：第一個「（　　）に入れる」題組；文法：說明寫「文の（　　）」或在文法那一節的
    vg = next(g for s, g in lang if '文の' not in jlpt_mock.plain(g['instr']) and s['key'] != 'grammar')
    gg = next(g for s, g in lang if ('文の' in jlpt_mock.plain(g['instr']) or s['key'] == 'grammar') and g is not vg)
    out = {'V': [{'questions': [mini_q(q, lv)]} for q in qs(vg)[:2]],
           'G': [{'questions': [mini_q(qs(gg)[0], lv)]}]}
    # 讀解：第一個沒有表格的讀解題組，取第一篇文章和它的第一題
    for _s, g in groups:
        if g['kind'] != 'read':
            continue
        passage = None
        for it in g['items']:
            if it['type'] == 'passage':
                passage = it
            elif passage and not any(ln.lstrip().startswith('<') for ln in passage['lines']):
                out['R'] = [{'passage': clean('\n'.join(passage['lines'])), 'questions': [mini_q(it, lv)]}]
                break
        if 'R' in out:
            break
    # 聽解：「問題２」（ポイント理解，選項印在紙上）第一題；題目是旁白第一句裡的問句
    listen = [g for _s, g in groups if g['kind'] == 'listen' and not g['spoken']]
    q = qs(listen[1])[0]
    first = clean(q['cues'][0]['t'])
    ask = re.split(r'(?<=。)', first)
    stem = next((x for x in reversed(ask) if x.strip()), first)
    out['L'] = [{'audio': audio_lines(q['cues']), 'questions': [mini_q(q, lv, stem=stem)]}]
    return out


# ---------------------------------------------------------------------------
# 韓檢：依題號挑（TOPIK I 給 1、2 級，TOPIK II 依題號前後給 3～6 級）
# 每個項目：(考試 1/2, 節 listening/reading, 題號清單, 放在哪一部分 L/V/R)
# ---------------------------------------------------------------------------

TOPIK_PICKS = {
    '1': [(1, 'listening', [7], 'L'), (1, 'listening', [11], 'L'),
          (1, 'reading', [34], 'V'), (1, 'reading', [35], 'V'),
          (1, 'reading', [43], 'R'), (1, 'reading', [46], 'R')],
    '2': [(1, 'listening', [17], 'L'), (1, 'listening', [22], 'L'),
          (1, 'reading', [38], 'V'), (1, 'reading', [39], 'V'),
          (1, 'reading', [49, 50], 'R')],
    '3': [(2, 'listening', [4], 'L'), (2, 'listening', [9], 'L'),
          (2, 'reading', [3], 'V'),
          (2, 'reading', [5], 'R'), (2, 'reading', [13], 'R'), (2, 'reading', [16], 'R')],
    '4': [(2, 'listening', [13], 'L'), (2, 'listening', [17], 'L'),
          (2, 'reading', [2], 'V'), (2, 'reading', [4], 'V'),
          (2, 'reading', [19, 20], 'R')],
    '5': [(2, 'listening', [27, 28], 'L'),
          (2, 'reading', [29], 'R'), (2, 'reading', [35], 'R'), (2, 'reading', [42, 43], 'R')],
    '6': [(2, 'listening', [41, 42], 'L'),
          (2, 'reading', [44, 45], 'R'), (2, 'reading', [46, 47], 'R')],
}


def topik_title(g):
    """題組標題「[7~10] 여기는 어디입니까? …」拿掉題號當題目。"""
    return re.sub(r'^\[[^\]]*\]\s*', '', g['title']).strip()


def topik_pick(rnd, lv):
    out = {}
    for no, sec, nums, part in TOPIK_PICKS[lv]:
        t = topik_mock.load(no, rnd)
        s = next(x for x in t['sections'] if x['key'] == sec)
        g = next(g for g in s['groups'] if any(it['type'] == 'q' and it['n'] == nums[0] for it in g['items']))
        items = g['items']
        qs = [it for it in items if it['type'] == 'q' and it['n'] in nums]
        assert len(qs) == len(nums), (lv, nums)
        assert not g['pic'], (lv, nums)
        grp = {}
        if sec == 'listening':
            grp['audio'] = audio_lines(qs[0]['cues'])
        idx = items.index(qs[0])
        passage = next((it for it in reversed(items[:idx]) if it['type'] == 'passage'), None)
        if passage:
            assert all(isinstance(ln, str) for ln in passage['lines']), (lv, nums)
            grp['passage'] = clean('\n'.join(passage['lines']))
        grp['questions'] = []
        if part == 'R' and not passage:
            # 閱讀題沒有另外的文章時，題庫把文章寫在題幹：文章放進 passage，題目改用題組標題
            grp['passage'] = clean(qs[0]['stem'])
            qs[0] = dict(qs[0], stem='')
        for q in qs:
            stem = q['stem'] if q['stem'].strip() else topik_title(g)
            assert all(isinstance(o, str) for o in q['options']), (lv, nums)
            grp['questions'].append(mini_q(q, lv, stem=stem))
        out.setdefault(part, []).append(grp)
    return out


# ---------------------------------------------------------------------------
# 組成一份
# ---------------------------------------------------------------------------

VARIANTS = [
    dict(key='jlpt54', base='jlpt', levels=['N5', 'N4'], src={'N5': (5, 10), 'N4': (4, 10)}, title='日檢迷你模考：N5 還是 N4？',
         below='N5 以下', ask='想考日檢，不知道該報 N5 還是 N4',
         verdicts={'': 'N5 的基礎還不穩，建議先從五十音、N5 單字和基本句型開始準備，再報考 N5。',
                   'N5': '建議報考 N5。N4 的題目還差一點，考完 N5 再往 N4 前進。',
                   'N4': '建議報考 N4。如果想挑戰更高，可以再做「N3 還是 N2？」確認。'}),
    dict(key='jlpt32', base='jlpt', levels=['N3', 'N2'], src={'N3': (3, 10), 'N2': (2, 10)}, title='日檢迷你模考：N3 還是 N2？',
         below='N3 以下', ask='想考日檢，不知道該報 N3 還是 N2',
         verdicts={'': 'N3 的題目還不穩，建議先報考 N4，可以做「N5 還是 N4？」再確認。',
                   'N3': '建議報考 N3。N2 的題目還差一點，先把 N3 考過再往 N2 前進。',
                   'N2': '建議報考 N2。如果想挑戰 N1，可以再做「N2 還是 N1？」確認。'}),
    dict(key='jlpt21', base='jlpt', levels=['N2', 'N1'], src={'N2': (2, 9), 'N1': (1, 10)}, title='日檢迷你模考：N2 還是 N1？',
         below='N2 以下', ask='想考日檢，不知道該報 N2 還是 N1',
         verdicts={'': 'N2 的題目還不穩，建議先報考 N3，可以做「N3 還是 N2？」再確認。',
                   'N2': '建議報考 N2。N1 的題目還差一點，先拿到 N2 再挑戰 N1。',
                   'N1': '建議直接挑戰 N1。'}),
    dict(key='topik12', base='topik', levels=['1', '2'], src={'1': 10, '2': 10}, title='韓檢迷你模考：1 級還是 2 級？',
         previous=[{'before': '2026-12-02 20:15', 'file': 'topik12-1'}],   # 2026-12 換了兩題圖片題，之前交的卷照舊題目顯示
         below='1 級以下', ask='想考韓檢 TOPIK I，不知道目標該訂 1 級還是 2 級',
         verdicts={'': '1 級的基礎還不穩，建議先從韓文字母、基本單字和句型開始，再報考 TOPIK I。',
                   '1': '建議報考 TOPIK I，目標 1 級（80 分）。2 級的題目還差一點，多練閱讀和聽力就能往 2 級前進。',
                   '2': '建議報考 TOPIK I，目標 2 級（140 分）。如果想挑戰 TOPIK II，可以再做「3 級還是 4 級？」確認。'}),
    dict(key='topik34', base='topik', levels=['3', '4'], src={'3': 10, '4': 10}, title='韓檢迷你模考：3 級還是 4 級？',
         below='3 級以下', ask='想考韓檢 TOPIK II，不知道目標該訂 3 級還是 4 級',
         verdicts={'': 'TOPIK II 的題目還不穩，建議先報考 TOPIK I 拿 2 級，可以做「1 級還是 2 級？」再確認。',
                   '3': '建議報考 TOPIK II，目標 3 級（120 分）。4 級的題目還差一點，先練長一點的聽力與閱讀。',
                   '4': '建議報考 TOPIK II，目標 4 級（150 分）。如果想挑戰高級，可以再做「5 級還是 6 級？」確認。'}),
    # 5／6 級：2026-12 使用者反映挑出來的題目偏 5 級、太簡單，改成整份另外寫（public_site/mock_src/topik56.json，TOPIK II 高級難度）。
    # 舊題目留在 public_site/mock/archive/topik56-1.json，換題前交的卷成績頁照舊題目顯示（previous）
    dict(key='topik56', base='topik', levels=['5', '6'], src={'5': 10, '6': 10}, title='韓檢迷你模考：5 級還是 6 級？',
         custom='topik56.json', previous=[{'before': '2026-12-02 20:15', 'file': 'topik56-1'}],
         below='5 級以下', ask='想考韓檢 TOPIK II，不知道目標該訂 5 級還是 6 級',
         verdicts={'': '5 級的題目還不穩，建議 TOPIK II 先以 4 級為目標，可以做「3 級還是 4 級？」再確認。',
                   '5': '建議報考 TOPIK II，目標 5 級（190 分）。6 級的題目還差一點，多讀論說文、聽講座類的內容。',
                   '6': '建議報考 TOPIK II，直接挑戰 6 級（230 分）。'}),
]


def build(v):
    with open(os.path.join(MOCK_DIR, v['base'] + '.json'), encoding='utf-8') as f:
        base = json.load(f)
    jp = v['base'] == 'jlpt'
    data = {k: copy.deepcopy(base[k]) for k in ('name', 'minutes', 'accent', 'lang', 'voices', 'free_explains',
                                                 'show_script', 'skills_text', 'keywords', 'advice')}
    lv_a, lv_b = v['levels']
    lvname = (lambda x: x) if jp else (lambda x: f'{x} 級')
    data.update(key=v['key'], exam=v['base'], title=v['title'], minutes=15,
                lead=f"{lvname(lv_a)}、{lvname(lv_b)}兩級：" + ('文字語彙、文法、讀解、聽解' if jp else '聽力、字彙文法、閱讀'),
                skills_text=f"{lvname(lv_a)}、{lvname(lv_b)}兩級各 10 題，" + ('文字語彙、文法、讀解、聽解' if jp else '聽力、字彙文法、閱讀'),
                est_text='建議報考的級數', pair=[lvname(lv_a), lvname(lv_b)], ask=v['ask'],
                keywords=base['keywords'][:3] + [f"{base['name']}{lvname(lv_a)}{lvname(lv_b)}", f"{base['name']}該考哪一級", f"{base['name']}程度測驗"])
    levels = [x for x in base['level_scale']['levels'] if str(x['key']) in v['levels']]
    data['level_scale'] = dict(
        label='程度判定', **{'pass': base['level_scale'].get('pass', 0.6)}, below=v['below'], levels=levels, verdicts=v['verdicts'],
        note=f"題目 {lvname(lv_a)}、{lvname(lv_b)} 各 10 題。先看 {lvname(lv_a)} 的題目答對六成（6 題）以上才算有 {lvname(lv_a)} 的程度，"
             f"再看 {lvname(lv_b)}；迷你模考題數少，只是程度參考，不代表正式考試成績。")
    data['_說明'] = ('tools/make_placement_mocks.py 產生，不要手改：題目寫在 public_site/mock_src/' + v['custom'] + '，改那份再重跑。'
                   '分級版：兩個級數各 10 題（原創）。level_scale.verdicts 是各結果的建議（空字串＝兩級都沒過）。') if v.get('custom') else ('tools/make_placement_mocks.py 產生，不要手改（改那支程式再重跑）。分級版：兩個級數各 10 題，'
                   '題目來自不分級版與學生系統模擬考題庫（原創）。level_scale.verdicts 是各結果的建議（空字串＝兩級都沒過）。')
    custom = None
    if v.get('custom'):   # 整份另外寫的題目：{部分代號: [題組…]}，每一部分先 5 級再 6 級
        with open(os.path.join(SRC_DIR, v['custom']), encoding='utf-8') as f:
            custom = json.load(f)
        data['minutes'] = v.get('minutes', data['minutes'])
    if v.get('previous'):
        data['previous'] = v['previous']
    parts = []
    for bp in base['parts']:
        p = {k: bp[k] for k in ('key', 'name', 'skill')}
        p['intro'] = re.sub(r'題目由[^。，]*?排到[^。，]*?(，越後面越難)?。', f'題目由 {lvname(lv_a)} 排到 {lvname(lv_b)}。', bp['intro'])
        groups = []
        for lv in ([] if custom else v['levels']):
            groups += [copy.deepcopy(g) for g in bp['groups'] if str(g['questions'][0]['lv']) == lv]
            src = v['src'][lv]
            picked = jlpt_pick(src[0], src[1], lv) if jp else topik_pick(src, lv)
            groups += picked.get(p['key'], [])
        if custom:
            groups = copy.deepcopy(custom.get(p['key'], []))
            assert [str(q['lv']) for g in groups for q in g['questions']] == sorted(str(q['lv']) for g in groups for q in g['questions']), p['key']
        p['groups'] = groups
        if groups:   # 韓檢 5、6 級沒有字彙文法題，那一部分就不放
            parts.append(p)
    data['parts'] = parts
    n = {lv: sum(1 for p in parts for g in p['groups'] for q in g['questions'] if str(q['lv']) == lv) for lv in v['levels']}
    assert all(x == 10 for x in n.values()), (v['key'], n)
    return data


# 正解位置太集中時調整選項順序（2026-12：topik12 有 9/20 題正解是 B）。{份: {題號: 新的選項順序}}；
# 會寫進 moved（調整時間＋舊字母→新字母），調整前交的卷在成績頁照樣對得上（school_mock.answers_of）
REORDER_AT = '2026-12-02 18:00'
REORDER = {'topik12': {10: ['병원', '서점', '극장', '은행'],
                       11: ['오지만', '오려고', '오거나', '오니까'],
                       14: ['탔습니다', '쳤습니다', '불었습니다', '불렀습니다']}}


# 圖片題（2026-12 使用者要求韓檢 1／2 級加 1～2 題圖片題）：比照 TOPIK I 閱讀「다음을 보고 맞지 않는 것」，看菜單、海報回答。
# {份: {題號: 換成這個題組}}；圖在 static/images/site/mock/（自己畫的 SVG），image_text 是圖上的字（AI 弱點診斷與看不到圖時用）
PICTURES = {'topik12': {
    16: {'image': 'images/site/mock/topik12-menu.svg',
         'image_text': '한빛 분식 / 김밥 3,000원 / 라면 4,000원 / 떡볶이 4,500원 / 비빔밥 7,000원 / 여는 시간: 오전 10시 ~ 오후 9시 / 일요일은 쉽니다',
         'questions': [{'lv': '1', 'q': '다음을 보고 맞지 않는 것을 고르십시오.',
                        'options': ['김밥은 삼천 원입니다.', '라면이 김밥보다 쌉니다.', '일요일에는 문을 열지 않습니다.', '오전 열 시에 문을 엽니다.'],
                        'answer': 'B',
                        'explain': '圖片題要選「맞지 않는 것」（不對的）。菜單上김밥 3,000 원、라면 4,000 원，泡麵比較貴，所以「라면이 김밥보다 쌉니다」（泡麵比紫菜飯捲便宜）不對 → B。A：김밥 3,000 원，對；C：「일요일은 쉽니다」＝星期日休息，對；D：「여는 시간: 오전 10시」，對。「보다」是「比」，「싸다」便宜、「비싸다」貴。'}]},
    18: {'image': 'images/site/mock/topik12-poster.svg',
         'image_text': '제5회 외국인 한국어 말하기 대회 / 일시: 10월 9일(토) 오후 2시 / 장소: 한빛대학교 대강당 / 신청: 9월 30일까지 홈페이지에서 / 참가비: 무료 / ※ 참가자 모두에게 기념품을 드립니다.',
         'questions': [{'lv': '2', 'q': '다음을 보고 맞지 않는 것을 고르십시오.',
                        'options': ['대회는 토요일 오후에 합니다.', '돈을 내지 않아도 됩니다.', '대회 날 대강당에서 신청합니다.', '참가한 사람은 모두 기념품을 받습니다.'],
                        'answer': 'C',
                        'explain': '海報上「신청: 9월 30일까지 홈페이지에서」＝9 月 30 日以前在網站報名，不是比賽當天在大禮堂報名 → C 不對。大禮堂（대강당）是比賽的「장소」（地點），這題的陷阱是把地點和報名方式混在一起。A：10 月 9 日（토）下午 2 點，對；B：「참가비: 무료」＝免費，對；D：「참가자 모두에게 기념품을 드립니다」，對。'}]},
}}


def pictures(key, data):
    n = 0
    for p in data['parts']:
        for i, g in enumerate(p['groups']):
            first = n + 1
            n += len(g['questions'])
            new = PICTURES.get(key, {}).get(first)
            if new:
                assert len(g['questions']) == 1 and g['questions'][0]['lv'] == new['questions'][0]['lv'], (key, first)
                assert os.path.exists(os.path.join(ROOT, 'static', new['image'])), new['image']
                p['groups'][i] = copy.deepcopy(new)


def reorder(key, data):
    n = 0
    for p in data['parts']:
        for g in p['groups']:
            for q in g['questions']:
                n += 1
                new = REORDER.get(key, {}).get(n)
                if not new:
                    continue
                assert sorted(new) == sorted(q['options']), (key, n, new)
                m = {chr(65 + i): chr(65 + new.index(o)) for i, o in enumerate(q['options'])}
                q['options'], q['answer'] = new, m[q['answer']]
                q['moved'] = {'at': REORDER_AT, 'map': {a: b for a, b in m.items() if a != b}}
                q['explain'] = re.sub(r'(?<=→ )[A-D]|[A-D](?= ?錯)', lambda x: m[x.group(0)], q['explain'])


def main():
    for v in VARIANTS:
        data = build(v)
        reorder(v['key'], data)
        pictures(v['key'], data)
        path = os.path.join(MOCK_DIR, v['key'] + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write('\n')
        print(f"{v['key']}: {sum(len(g['questions']) for p in data['parts'] for g in p['groups'])} 題 → {path}")


if __name__ == '__main__':
    main()
