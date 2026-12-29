"""全站線條圖示：取代 emoji，讓圖示跟全站風格一致（單色、細線、跟著文字顏色）。

圖示本體在 static/icons.svg（一個 symbol 一個圖示），這裡把圖形直接寫進網頁。
2026-12-29 以前用 <use href=/static/icons.svg#…>，每次換頁都要另外下載，剛好遇到網站更新重啟就整頁沒有圖示。
輸出的 HTML 刻意不帶任何引號，所以放進 JS 字串（'…'、"…"、`…`）也不會壞掉。
"""
import os
import re
from markupsafe import Markup, escape

# 舊資料或舊樣板裡的 emoji → 圖示名稱。新程式請直接寫圖示名稱。
EMOJI = {
    '📚': 'library', '📖': 'book-open', '🎧': 'headphones', '🧠': 'quiz', '📝': 'exam',
    '✍️': 'pen', '✍': 'pen', '🗣️': 'speech', '🗣': 'speech', '🎙️': 'mic', '🎙': 'mic', '📒': 'notebook',
    '⚠️': 'alert', '⚠': 'alert', '🔑': 'key', '💡': 'bulb', '🕑': 'clock', '⏱': 'clock', '⏳': 'hourglass',
    '🔁': 'refresh', '✅': 'check-circle', '❌': 'x-circle', '✏️': 'pencil', '✏': 'pencil',
    '🔊': 'volume', '🔈': 'volume', '🔇': 'volume-x', '⭐': 'star', '🟠': 'dot', '🎉': 'sparkle',
    '🔒': 'lock', '🧑‍🏫': 'teacher', '🧑': 'user', '👆': 'swipe', '📄': 'file', '🤖': 'bot',
    '🧩': 'puzzle', '🔤': 'type', '🅰️': 'letter', '🧪': 'flask', '👁️': 'eye', '🙈': 'eye-off',
    '🔍': 'search', '🏷️': 'tag', '📋': 'clipboard', '🎯': 'target', '🐢': 'slow', '👍': 'thumb',
    '💪': 'trend', '🖼️': 'image', '🙂': 'smile', '🎓': 'cap', '🌍': 'globe', '🔬': 'microscope',
    '🏥': 'heart', '🤝': 'users', '💰': 'coins', '⚖️': 'scale', '🏙️': 'building', '🎨': 'palette',
    '✈️': 'plane', '🗂️': 'folder',
}
_EMOJI_RE = re.compile('|'.join(sorted(map(re.escape, EMOJI), key=len, reverse=True)))


def _load():
    """{名稱: (viewBox, 圖形)}；屬性不帶引號，裡面的空白寫成 &#32;。"""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'icons.svg'), encoding='utf-8') as f:
        svg = f.read()

    def bare(m):
        return '=' + re.sub(r'\s+', '&#32;', m.group(1).strip())
    out = {}
    for name, box, body in re.findall(r'<symbol id="i-([a-z-]+)" viewBox="([^"]+)">(.*?)</symbol>', svg, re.S):
        body = re.sub(r'<(\w+)([^<>]*?)\s*/>', r'<\1\2></\1>', body.strip())
        out[name] = (re.sub(r'\s+', '&#32;', box), re.sub(r'="([^"]*)"', bare, body))
    return out


SHAPES = _load()


def icon(name):
    """{{ icon('book-open') }} → 一個線條圖示。也接受 emoji（會換成對應圖示）。
    大小跟著外層的 font-size（1em），顏色跟著外層的 color。"""
    name = EMOJI.get(name, name)
    if name not in SHAPES:
        return Markup('')
    box, body = SHAPES[name]
    return Markup(f'<svg class=ui-ic aria-hidden=true viewBox={box}>{body}</svg>')


def iconize(text):
    """把字串裡的 emoji 換成圖示，其餘文字照常跳脫。給資料裡的標籤用：{{ label|ico }}"""
    s = str(escape(text or ''))
    return Markup(_EMOJI_RE.sub(lambda m: str(icon(EMOJI[m.group(0)])), s))


def init_app(app):
    app.jinja_env.globals['icon'] = icon
    app.add_template_filter(iconize, 'ico')
