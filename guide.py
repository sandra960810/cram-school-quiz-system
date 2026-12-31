"""AI學習系統第一次操作的使用引導（2026-12-23 使用者要求「AI學習系統第一次操作的功能要有使用引導」）。

學生第一次打開主頁與每個功能時，自動一步一步圈出畫面上的按鈕並說明用法；看完或略過就不再自動出現，
每頁的「使用引導」（手機在頁面最下面）可以隨時重看。前端是 static/guide.js／guide.css，由 app_shell.inject 插入，不用改各樣板。

- 看過沒有記在資料庫（GuideSeen，一人一個功能一筆），換手機、換電腦也不會重複出現；
  示範帳號與工作人員預覽只記在那個瀏覽器，不會動到學生的紀錄
- 每一步的 sel 是要圈起來的元素（CSS 選擇器，依序找第一個看得見的）；畫面上沒有就跳過那一步，
  所以沒開通的功能不會被介紹。sel 空白＝不圈、放在畫面中間
- 作答中的測驗頁有計時，不放引導，考試規則在各模擬考首頁的引導先說明
- 改了頁面的 class／id 要一起改這裡，改完跑 python tools/check_guide.py
"""
import json

from flask import Blueprint, jsonify, request

bp = Blueprint('guide', __name__)
_ = {}

ALL = '*'   # 學生按了「關閉所有引導」


def s(sel, title, text):
    return {'sel': sel, 'title': title, 'text': text}


_MISTAKES = s('.mistake-cta', '錯題本', '答錯的題目會自動收進這裡，考完後請回來複習。')
_WEAK = s('.ai-cta', 'AI 弱點練習', 'AI 依您的作答紀錄找出常錯的地方，出一份專屬練習題。')

GUIDES = {
    'home': [
        s('', '歡迎使用 AI學習系統', '第一次使用，用幾個步驟帶您認識這一頁。之後第一次打開每個功能時，也會有簡短說明。'),
        s('a.exam-card', '從這裡選科目', '點選科目，即可進入該科的單字庫、背單字神器與模擬考。卡片上會顯示單字學習進度。'),
        s('.report-box', 'AI學習報告', '練習一段時間後點選這裡，查看需要加強的題型與兩週學習計畫，也可列印給家長。'),
        s('.as-tabs, .app-tabs, .as-dtabs', '切換功能', '每個分頁對應一個主要功能，點選即可切換。'),
        s('.gd-help', '隨時再看一次', '忘記如何操作時，點選「使用引導」，即可重看目前頁面的說明。每個功能頁都有。'),
    ],
    'class_home': [
        s('.sa-next', '下一堂課', '主頁最上面顯示下一堂課的時間與地點。沒上到的課，下課後可以點選下方的「雲端補課」看錄影。'),
        s('.wk-cal', '我的課程', '這一週有課的日期與課程，點選課程可查看地點、老師與講義。'),
        s('.sa-zone', '選課與補課', '選課、月課表、線上教室、雲端補課、講義都從這裡進入。'),
        s('.as-tabs, .app-tabs, .as-dtabs', '切換功能', '背單字、模擬考請點選「AI學習系統」；方案與剩餘堂數在「個人資料」。'),
    ],
    'menu': [
        s('.menu-grid .menu-card', '從第一張卡片開始', '卡片依建議的練習順序排列，從第一張開始，由前往後練習即可。'),
        s('.menu-card[href^="/learn/"]', '先背單字：單字庫', '一張一張滑單字卡，標記「熟」或「不熟」。'),
        s('.menu-card[href^="/vocab-quiz/"]', '再闖關：背單字神器', '用拼寫、聽寫、選擇題測試是否真的記住。'),
        s('.menu-card[href*="-mock/"], .menu-card[href^="/exam/"]', '最後驗收：模擬考', '比照正式考試的題型作答，交卷後可查看解析。'),
    ],
    'learn': [
        s('.theme-grid a.theme-card', '選一個主題', '點選主題，進入後按「開始」即可背單字。卡片上會顯示該主題的學習進度。'),
        s('#searchInput', '搜尋單字', '想查某個字時在這裡輸入，外文或中文意思皆可。'),
        s('.side-link.fav', '我的收藏', '單字卡上按過星星的字都在這裡，方便考前複習。'),
        s('.side-link[href*="/roots"]', '字根字首', '同一個字根的字整組一起背，記得更快。'),
    ],
    'theme': [
        s('.actions .btn-learn', '按「開始」背單字', '每次背一小組單字，會的按「熟」，不會的按「不熟」。'),
        s('.actions .btn-weak', '只練不熟區', '只複習先前標記為「不熟」的字。'),
        s('.zones', '分區查看', '綠色是熟、橘色是不熟、灰色是尚未學習，點選可只看其中一區。'),
        s('#dexGrid .dex-card', '點開單字卡', '點選任一個字，可查看例句並聆聽發音。'),
    ],
    'swipe': [
        s('#word-display', '看單字，回想意思', '先想一想這個字的意思，再對照下方的中文與例句。'),
        s('.word-row .play-btn', '聆聽發音', '點選喇叭播放單字；例句旁的喇叭可播放整句。'),
        s('.swipe-actions', '標記熟或不熟', '會的按「熟」，不會的按「不熟」；也可以直接滑動卡片，右滑是熟、左滑是不熟。不熟的字之後會優先出現。'),
        s('.browse', '上一題／下一題', '只想翻看或先跳過時使用，不會改變熟與不熟的標記。'),
        s('#fav-btn', '收藏單字', '點選星星即可收藏，之後在單字庫的「我的收藏」複習。'),
        s('#tools', '更多記憶方法', '點選這排按鈕，可查看這個字的補充說明；「AI 記憶法」會提供一句口訣與例句。'),
    ],
    'quiz_home': [
        s('#start-btn', '直接開始闖關', '不需要設定，按「開始闖關」就會依上方顯示的範圍與題數出題。'),
        s('#custom > summary', '自訂範圍與題型', '想自己選擇主題或級數、考哪些字、題型與題數時，在這一區設定。'),
        s('.ai-cta', 'AI 弱點練習', 'AI 依您不熟的字與常錯的題型，出一份專屬練習題。'),
    ],
    'quiz': [
        s('#go', '按「開始」出題', '每題作答後立即顯示對錯。打字題不會時，可按「打不出來？看答案」，再照著輸入一次加深記憶。'
                      '答錯的字會自動放進「不熟」，下次背單字時優先出現。'),
        # 作答中按「使用引導」才會看到下面這些（開始前畫面上還沒有）
        s('#play', '聆聽發音', '聽寫題會自動播放；點選喇叭可以再聽一次。'),
        s('.choices', '選出答案', '點選正確的選項；電腦也可以按鍵盤的 1～4 或 A～D。'),
        s('#ans', '輸入答案', '輸入後按「確定」，立即顯示對錯。'),
        s('#giveup', '打不出來？看答案', '會先顯示正確答案，再照著輸入一次加深記憶。這一題會算答錯，並放進「不熟」。'),
    ],
    'phonics': [
        s('#src', '選擇要學的單字', '從選單選一個主題，最下方另有「常見字尾」可練習。'),
        s('#play', '聆聽發音', '看著單字與 KK 音標，按「聽」並跟著唸。'),
        s('#slow', '慢慢聽', '聽不清楚時，用慢速再聽一次。'),
        s('#next', '換下一個字', '按「下一個」繼續，也可以點選下方清單中的任何一個字。'),
    ],
    'alphabet': [
        s('#mode', '先認識，再測驗', '先學會每個字的發音，再切換到「小測驗」檢查是否記住。'),
        s('#table', '選擇字表', '建議先學清音，熟悉後再學其他字表。'),
        s('#script', '平假名與片假名', '可切換平假名、片假名，或兩種對照。'),
        s('#play', '聆聽發音', '按「聽」播放發音，並跟著唸；聽不清楚可按旁邊的「慢慢聽」。'),
        s('#grid', '點選任一個字', '點選字表中的字，上方會顯示讀音與例字。'),
    ],
    'hangul': [
        s('#mode', '三個步驟學 40 音', '先認識每個子音與母音，再到「拼拼看」組成字，最後用「小測驗」檢查是否記住。'),
        s('#play', '聆聽發音', '按「聽發音」並跟著唸；聽不清楚可按旁邊的「慢慢聽」。'),
        s('#next', '換下一個', '按「下一個」依序學習，也可以直接點選下方表格中的任何一個字。'),
    ],
    'roots': [
        s('.grid a', '選一組字根', '每組列出意思相關的單字，點選進入後可以整組一起背。'),
        s('#filter', '搜尋字根', '輸入字根、意思或單字，快速找到需要的那一組。'),
    ],
    'favorites': [
        s('#study-btn:not(.disabled)', '複習收藏的單字', '按這裡，用滑卡方式複習收藏的字。'),
        s('#searchInput', '搜尋收藏', '收藏較多時，可在這裡搜尋。'),
        s('.unfav', '取消收藏', '已經記住的字，點選星星即可移出收藏。'),
    ],
    'mock_ielts': [
        s('a.skill', '選擇聽、讀、寫、說', '點選科目後再選一回作答。聽力、閱讀交卷後立即批改，寫作、口說由 AI 老師評分。'),
        _MISTAKES, _WEAK,
    ],
    'ielts_listening': [
        s('.tcard', '選一回開始', '每回 40 題。音檔只播放一次，開始前請先戴好耳機並確認音量。'),
        s('.hint', '作答前請留意', '開始後請一次完成，中途勿暫停。交卷後可查看解析。'),
    ],
    'ielts_reading': [
        s('.tcard', '選一回開始', '每回 3 篇文章、共 40 題，全程 60 分鐘，每篇約 20 分鐘。填空題請留意字數限制。'),
    ],
    'ielts_writing': [
        s('.tcard', '選一回開始', '包含 Task 1 與 Task 2，共 60 分鐘，交卷後由 AI 老師批改。'),
        s('.hint', '時間與字數', '請依此處建議分配時間，並寫滿規定字數。'),
    ],
    'ielts_speaking': [
        s('.tcard', '選一回開始', '考官會以語音發問，瀏覽器詢問是否使用麥克風時請按「允許」，並在安靜的地方作答。'),
    ],
    'mock_toeic': [
        s('a.mk-sec', '正式模考（限時）', '聽力與閱讀分開考，比照正式考試限時。聽力錄音只播放一次，請預留完整時間。'),
        s('a.sk', '分 Part 練習（不限時）', '想加強某個 Part 時，從這裡選擇。'),
        s('.ts-grid', '預估分數', '每考完一節或一個 Part，該回的預估分數就會往上累加。'),
        _MISTAKES, _WEAK,
    ],
    'mock_toefl': [
        s('a.sk', '選擇科目', '點選科目後再選一回作答。聽力每組錄音只播放一次，請先確認音量。'),
        _MISTAKES, _WEAK,
    ],
    'mock_jlpt': [
        s('.lv:not(.off) details.round > summary', '選擇級數與回數', '點選一回即可展開，查看該回有哪些科目。'),
        s('.lv:not(.off) .sec .btn', '一節一節作答', '每一節可以分開考。交卷後立即顯示正解與中文解析，全部考完會推算總分。'),
        _WEAK,
    ],
    'mock_topik': [
        s('.lv:not(.off) details.round > summary', '選擇 TOPIK I 或 II 與回數', '點選一回即可展開，查看該回有哪些科目。'),
        s('.lv:not(.off) .sec .btn', '一節一節作答', '每一節可以分開考。交卷後立即顯示正解與中文解析，寫作由 AI 老師批改，全部考完會算出總分與級數。'),
        _WEAK,
    ],
    'practice': [
        s('.stats, .weak, .panel .empty', '您的弱點分析', '系統依您的作答紀錄統計。尚無紀錄時，會先出一份程度診斷題。'),
        s('#go', '產生專屬練習', '按下後請稍候，AI 會依您的弱點出 8 題，交卷後可查看解析。'),
    ],
    'report': [
        s('#make', '產生學習報告', 'AI 老師會依您的作答紀錄寫出一句診斷與兩週計畫。每月次數有限，建議累積一些練習後再產生。'),
        s('.two > .panel', '要加強的題型', '系統依作答紀錄即時列出最弱的題型與答對率，不需要產生報告也能查看。'),
    ],
    'explain': [
        s('.ai-slot .ai-btn', '答錯了？問 AI 老師', '點選後，AI 老師會說明為什麼錯、下次如何判斷；想多練習時，可再按「再練一題」。'),
    ],
}

PAGES = {
    'dashboard': 'home', 'ai_home': 'home', 'cls.my_onsite': 'class_home', 'exam_dashboard': 'menu',
    'learn_home': 'learn', 'learn_theme': 'theme', 'learn_favorites': 'favorites',
    'learn_study': 'swipe', 'learn_word': 'swipe', 'learn_favorites_study': 'swipe', 'word_roots.family_study': 'swipe',
    'word_roots.roots_home': 'roots',
    'vocab_quiz.quiz_home': 'quiz_home', 'vocab_quiz.quiz_start': 'quiz',
    'phonics.phonics_home': 'phonics', 'alphabet.kana_home': 'alphabet', 'alphabet.hangul_home': 'hangul',
    'exam_home': 'mock_ielts', 'listen_home': 'ielts_listening', 'read_home': 'ielts_reading',
    'writing_home': 'ielts_writing', 'speaking_home': 'ielts_speaking',
    'toeic_mock.home': 'mock_toeic', 'toefl_mock.home': 'mock_toefl',
    'jlpt_mock.home': 'mock_jlpt', 'topik_mock.home': 'mock_topik',
    'ai_tutor.practice_home': 'practice', 'ai_tutor.report_page': 'report',
}


def page_key(html):
    """這一頁用哪一份引導；沒有的話，有「問 AI 老師」的成績、檢討頁用 explain。"""
    ep = request.endpoint or ''
    if ep in ('toeic_mock.home', 'toefl_mock.home') and (request.view_args or {}).get('sel') is not None:
        return None   # 選回數那一層：版面單純，不另外引導
    if ep == 'dashboard' and 'class="exam-grid' not in html:      # 主頁是「我的課程」的學生
        return 'class_home'
    if ep == 'cls.my_onsite' and 'data-hello' not in html:
        return None
    return PAGES.get(ep) or ('explain' if 'class="ai-slot"' in html else None)


def _is_self(student_id):
    """學生本人登入才寫進資料庫；示範帳號（大家共用）與工作人員預覽記在瀏覽器就好。"""
    me = _['current_student']()
    return bool(me and me.id == student_id and me.status != 'demo')


def config(st, html):
    """給前端的設定；這一頁沒有引導時回傳 None。"""
    key = page_key(html)
    if not key:
        return None
    mine = _is_self(st.id)
    seen = False
    if mine:
        Seen = _['Seen']
        seen = Seen.query.filter(Seen.student_id == st.id, Seen.key.in_([key, ALL])).first() is not None
    return {'key': key, 'sid': st.id, 'save': mine, 'seen': seen, 'steps': GUIDES[key]}


def head_html(st, html, static):
    """插入 <head> 的程式；static(檔名) 回傳靜態檔網址。"""
    cfg = config(st, html)
    if not cfg:
        return ''
    data = json.dumps(cfg, ensure_ascii=False).replace('<', '\\u003c')
    return (f'<link rel="stylesheet" href="{static("guide.css")}">'
            f'<script>window.APP_GUIDE={data};</script><script src="{static("guide.js")}" defer></script>')


@bp.route('/api/guide/seen', methods=['POST'])
def mark_seen():
    """記下看過（accounts.guard 已檢查這個學生編號是不是本人）。"""
    data = request.get_json(silent=True) or {}
    key, sid = data.get('key'), data.get('student_id')
    if not isinstance(key, str) or (key != ALL and key not in GUIDES) or not isinstance(sid, int):
        return jsonify({'ok': False}), 400
    if not _is_self(sid):
        return jsonify({'ok': True, 'saved': False})
    db, Seen = _['db'], _['Seen']
    if not Seen.query.filter_by(student_id=sid, key=key).first():
        db.session.add(Seen(student_id=sid, key=key))
        try:
            db.session.commit()
        except _['IntegrityError']:   # 兩個分頁同時送出：已經有一筆就好
            db.session.rollback()
    return jsonify({'ok': True, 'saved': True})


def register(app, db, current_student):
    from datetime import datetime
    from sqlalchemy.exc import IntegrityError

    class GuideSeen(db.Model):
        """學生看過哪些功能的使用引導（key 是 GUIDES 的代號，* ＝全部關閉）。"""
        id = db.Column(db.Integer, primary_key=True)
        student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
        key = db.Column(db.String(30), nullable=False)
        seen_at = db.Column(db.DateTime, default=datetime.utcnow)
        __table_args__ = (db.UniqueConstraint('student_id', 'key'),)

    _.update(db=db, Seen=GuideSeen, IntegrityError=IntegrityError, current_student=current_student)
    app.register_blueprint(bp)
    with app.app_context():
        db.create_all()
