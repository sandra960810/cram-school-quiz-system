"""忘記管理者密碼時用（reset_admin_password.bat 會呼叫）。

把所有「管理者」帳號拿掉，工作人員的帳號不動；之後在櫃台電腦打開 http://127.0.0.1:5000/admin
就能重新建立管理者帳號。舊版只有一組共用密碼的檔案直接清空。
"""
import json
import os
import sys

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'admin.json')


def main():
    try:
        with open(PATH, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        print('目前沒有管理者帳號，直接到 http://127.0.0.1:5000/admin 建立即可。')
        return 0
    users = data.get('users') if isinstance(data, dict) else None
    if not isinstance(users, dict):
        users = {}
    removed = [k for k, u in users.items() if u.get('role') == 'admin']
    keep = {k: u for k, u in users.items() if u.get('role') != 'admin'}
    tmp = PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'users': keep}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)
    print('已移除管理者帳號：' + ('、'.join(removed) if removed else '（原本的共用密碼）'))
    print(f'工作人員帳號保留 {len(keep)} 個。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
