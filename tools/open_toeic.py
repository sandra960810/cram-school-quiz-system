"""現有多益學員的 AI學習系統開通情形統計，以及使用者同意後批次開通（2026-12-30 使用者要求「有多益的學員自動開單字庫 模考開10回 沒有背單字神器」）。

用法：python tools/open_toeic.py                          只統計人數（資料庫用唯讀方式開啟，不印姓名、電話、信箱）
      python tools/open_toeic.py --apply waiting,closed   先備份 quiz.db、classes.db，再把這幾類開通

- 新加入的多益方案由 classes.ai_auto_sweep 自動開通；這支只處理上線前就有的方案（含舊系統搬來的）
- 分類：waiting 待校區設定或尚未綁定、closed 帳號可用但多益沒開、less 已開但內容不足、
  noacc 沒有電子郵件帳號、blocked 已停用或退回、enough 已符合（或開得更多）。只有 waiting、closed、less 能批次開通
- 開通只加不減：已開較多的功能、回數、期限都保留；電話和學員資料不一致的不會開
"""
import argparse
import collections
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GROUPS = [('waiting', '待校區設定／尚未綁定'), ('closed', '帳號可用，多益完全沒開'), ('less', '已開多益，但內容不足（缺單字庫、模考不足 10 回）'),
          ('enough', '已開且已符合或更多'), ('noacc', '沒有 AI學習系統帳號'), ('blocked', '帳號已停用或退回')]
# 和 classes.py 的 _EXAM_PLAN、_TOEIC_PLAN、is_exam_english 相同；統計要在還沒更新的主機上也能跑，所以不匯入網站程式
EXAM_PLAN = re.compile(r'IELTS|TOEFL|雅思|托福|(?<![A-Z])TF(?![A-Z])', re.I)
TOEIC_PLAN = re.compile(r'TOEIC|多益|(?<![A-Z])TE(?![A-Z])', re.I)
EXAM_SUBJECT = re.compile(r'IELTS|TOEFL|雅思|托福', re.I)
MOVED_BY = '系統（舊系統搬移）'
WANT = {f'P{p}-{r}' for p in range(1, 8) for r in range(1, 11)}


def ro(path):
    c = sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def classify(folder):
    """{分類: [(學員編號, 是不是舊生, [方案卡編號], 帳號 dict)]}"""
    cl, qz = ro(os.path.join(folder, 'classes.db')), ro(os.path.join(folder, 'quiz.db'))
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    subs = collections.defaultdict(list)
    for r in cl.execute('SELECT cs.card_id, s.name, s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE COALESCE(cs.lent,0)=0'):
        subs[r['card_id']].append(r)
    cards = collections.defaultdict(list)
    for r in cl.execute('SELECT id, learner_id, plan_name, created_by FROM cards WHERE active=1 AND deleted_at IS NULL AND (end_date IS NULL OR end_date>=?)', (today,)):
        n = r['plan_name'] or ''
        if (not EXAM_PLAN.search(n) or TOEIC_PLAN.search(n)) and any(s['grp'] == '英文' and not EXAM_SUBJECT.search(s['name'] or '') for s in subs[r['id']]):
            cards[r['learner_id']].append(r)
    accs = {r['id']: r for r in qz.execute('SELECT id, lower(trim(email)) AS email, status, access, password_hash FROM student')}
    mails = {r['email']: r for r in reversed(list(accs.values())) if r['email'] and r['status'] != 'rejected'}
    out = {k: [] for k, _n in GROUPS}
    for l in cl.execute("SELECT * FROM learners WHERE status NOT IN ('demo', 'left')"):
        if l['id'] not in cards or str(l['created_by'] or '') == '測試資料':
            continue
        st = accs.get(l['student_id']) or mails.get((l['email'] or '').strip().lower())
        e = json.loads(st['access'] or '{}').get('toeic') if st else None
        e = e if isinstance(e, dict) and e.get('on') and not (e.get('course_end') and e['course_end'] < today) else None
        if not st:
            k = 'noacc'
        elif st['status'] == 'pending':
            k = 'waiting'
        elif st['status'] != 'active':
            k = 'blocked'
        elif not e:
            k = 'closed'
        else:
            has = set(e.get('features') or [])
            rounds = {t if '-' in t else t + '-1' for t in e['mock_open']} if isinstance(e.get('mock_open'), list) else WANT
            k = 'enough' if {'learn', 'mock'} <= has and WANT <= rounds else 'less'
        old = l['created_by'] == MOVED_BY or all(x['created_by'] == MOVED_BY for x in cards[l['id']])
        out[k].append(dict(lid=l['id'], old=old, cards=[x['id'] for x in cards[l['id']]], mail=bool((l['email'] or '').strip()),
                           bound=bool(st and st['password_hash']), word='vocab_quiz' in ((e or {}).get('features') or [])))
    cl.close(), qz.close()
    return out


def show(g):
    print(f"有效的多益方案學員：{sum(map(len, g.values()))} 位")
    for k, name in GROUPS:
        v = g[k]
        more = {'waiting': f"；已註冊 {sum(x['bound'] for x in v)}、尚未綁定 {sum(not x['bound'] for x in v)}",
                'noacc': f"；沒有電子郵件 {sum(not x['mail'] for x in v)}"}.get(k, f"；目前有背單字神器 {sum(x['word'] for x in v)}" if k in ('less', 'enough') else '')
        print(f"- {k} {name}：{len(v)} 位（舊生 {sum(x['old'] for x in v)}、新系統 {sum(not x['old'] for x in v)}{more}）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', default='')
    ap.add_argument('--folder', default=os.path.join(ROOT, 'instance'), help='只統計別的資料夾時用')
    a = ap.parse_args()
    g = classify(a.folder)
    show(g)
    picked = [x for x in a.apply.split(',') if x]
    if not picked:
        return
    if set(picked) - {'waiting', 'closed', 'less'}:
        sys.exit('--apply 只能是 waiting、closed、less')
    d = '/opt/quiz-backups' if os.path.isdir('/opt/quiz-backups') else os.path.join(ROOT, 'instance')
    for f in ('quiz', 'classes'):
        path = os.path.join(d, f'{f}_before_toeic_{datetime.now():%Y%m%d_%H%M%S}.db')
        src, dst = sqlite3.connect(os.path.join(ROOT, 'instance', f + '.db')), sqlite3.connect(path)
        src.backup(dst)
        src.close(), dst.close()
        print('已備份：' + path)
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    import app as site
    import classes
    done = []
    with site.app.test_request_context():      # 寫操作紀錄要有請求環境
        for x in (x for k in picked for x in g[k]):      # 一位一位標記、馬上處理：網站同時在跑，不會和它搶著開
            with classes.Tx() as c:
                c.executemany('UPDATE cards SET ai_auto=2 WHERE id=?', [(i,) for i in x['cards']])
            done.append(classes._auto_open(x['lid']))
    print(f"已自動開通 {sum('已自動開通' in x for x in done)} 位，未開通 {sum('未自動開通' in x for x in done)} 位")
    show(classify(a.folder))


if __name__ == '__main__':
    main()
