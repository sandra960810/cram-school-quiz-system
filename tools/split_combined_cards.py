"""把學員已有的合併方案（例如「TE全方位192堂+JPN5-N3」英文＋日文）拆成每個語言一張方案（2026-12-17 使用者要求）。

新加的合併方案 give_plan 會自動拆，這支是給上線前就存在的方案卡。預設只列出會拆哪些方案；加 --apply 才寫入。
用法（主機）：/opt/quiz-system/venv/bin/python tools/split_combined_cards.py [--apply]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app  # noqa: E402,F401  （註冊排課系統、找到 instance 路徑）
import classes  # noqa: E402


def main():
    apply = '--apply' in sys.argv
    with app.app.app_context():
        n = 0
        with classes.Tx() as c:
            for card in c.execute('SELECT id, learner_id, plan_name FROM cards ORDER BY id').fetchall():
                ids = classes.split_card(c, card['id'], by='系統（拆分合併方案）')
                if ids:
                    names = [r['plan_name'] for r in c.execute(f"SELECT plan_name FROM cards WHERE id IN ({','.join('?' * (len(ids) + 1))}) ORDER BY id",
                                                              (card['id'], *ids))]
                    print(f"學員 {card['learner_id']}：{card['plan_name']} → {'、'.join(names)}")
                    n += 1
            if not apply:
                c.rollback()
        print(f'共 {n} 張合併方案' + ('，已拆分' if apply else '（試算，加 --apply 才寫入）'))


if __name__ == '__main__':
    main()
