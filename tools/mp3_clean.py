"""把「好幾段 mp3 直接接起來」的聽力音檔整理成一條乾淨的 mp3。

為什麼需要（2026-12 使用者反映「手機板日文跟韓文聽力都有問題」）：
雅思、日檢、韓檢的整回聽力音檔，是把每一句 edge-tts 的 mp3 和無聲檔（tools/assets/silence_1s.mp3）的位元組直接相接。
無聲檔開頭有 ID3 標籤，句子之間又只取「半個無聲檔」，會切在一個音框的中間，所以一個檔案裡夾了六百多處不是聲音的資料
（ffmpeg 解碼會報六百多次 Header missing）。電腦瀏覽器會自己跳過，手機（尤其 iPhone）的解碼器比較嚴格，
遇到壞資料可能直接停掉、時間軸也算不準。

這支程式只留下完整的音框（聲音內容完全不變、不重新壓縮），最前面加一個 Xing 標頭寫明總長度與位置表，
手機就能正確顯示長度、拖曳、一路播到最後。

用法：
    python tools/mp3_clean.py            整理 static/audio/ 底下 listening、jlpt_mock、topik_mock 的全部 mp3（已經整理過的會跳過）
    python tools/mp3_clean.py 檔案.mp3 …  只整理指定的檔案
產生音檔的三支程式（make_listening_audio、make_jlpt_audio、make_topik_audio）寫檔前也會呼叫 clean()，之後新產生的都是乾淨的。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIRS = ('listening', 'jlpt_mock', 'topik_mock')

_BR1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]      # MPEG-1 Layer III
_BR2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]          # MPEG-2／2.5 Layer III
_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _frame(d, i):
    """d[i:] 是不是一個 Layer III 音框的開頭；是的話回傳 (長度, 版本, 取樣率, 聲道模式)。"""
    if i + 4 > len(d) or d[i] != 0xFF or d[i + 1] & 0xE0 != 0xE0:
        return None
    ver, layer, bri, sri = (d[i + 1] >> 3) & 3, (d[i + 1] >> 1) & 3, d[i + 2] >> 4, (d[i + 2] >> 2) & 3
    if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
        return None
    br, sr = (_BR1 if ver == 3 else _BR2)[bri], _SR[ver][sri]
    return (144 if ver == 3 else 72) * br * 1000 // sr + ((d[i + 2] >> 1) & 1), ver, sr, d[i + 3] >> 6


def _is_xing(d, i, f):
    side = (17 if f[3] == 3 else 32) if f[1] == 3 else (9 if f[3] == 3 else 17)
    return d[i + 4 + side:i + 8 + side] in (b'Xing', b'Info')


def frames(data):
    """找出所有完整的音框，回傳 [(位置, 長度)]、格式 (版本, 取樣率, 聲道模式)、丟掉了幾個位元組。
    格式以第一個音框為準，其他格式的（多半是壞資料裡碰巧像標頭的）不算；舊的 Xing 標頭也不留。"""
    out, fmt, i, n, junk = [], None, 0, len(data), 0
    while i < n:
        f = _frame(data, i)
        if f and (fmt is None or f[1:] == fmt) and i + f[0] <= n:
            nxt = i + f[0]
            # 後面要接著另一個音框（或剛好到檔尾、或接著 ID3 標籤）才算數，避免把壞資料當成音框
            if nxt == n or data[nxt:nxt + 3] == b'ID3' or _frame(data, nxt):
                if fmt is None:
                    fmt = f[1:]
                if not _is_xing(data, i, f):                # 舊的 Xing 標頭不留（下面會重寫一個），也不算雜資料
                    out.append((i, f[0]))
                i = nxt
                continue
        if data[i:i + 3] == b'ID3' and i + 10 <= n:          # ID3v2 標籤：長度寫在標頭裡，整個跳過
            size = 10 + ((data[i + 6] & 0x7F) << 21 | (data[i + 7] & 0x7F) << 14 | (data[i + 8] & 0x7F) << 7 | data[i + 9] & 0x7F)
            junk += min(size, n - i)
            i += size
            continue
        i += 1
        junk += 1
    return out, fmt, junk


def _xing(fmt, sizes):
    """Xing 標頭音框：寫明共有幾個音框、幾個位元組，以及 100 格的位置表（拖曳用）。"""
    ver, sr, mode = fmt
    # 選一個裝得下標頭（4＋邊資訊＋120）的位元率
    side = (17 if mode == 3 else 32) if ver == 3 else (9 if mode == 3 else 17)
    table = _BR1 if ver == 3 else _BR2
    bri = next(k for k in range(1, 15) if (144 if ver == 3 else 72) * table[k] * 1000 // _SR[ver][{v: i for i, v in enumerate(_SR[ver])}[sr]] >= 4 + side + 120)
    sri = _SR[ver].index(sr)
    length = (144 if ver == 3 else 72) * table[bri] * 1000 // sr
    head = bytearray(length)
    head[0:4] = bytes([0xFF, 0xE0 | ver << 3 | 0x03, bri << 4 | sri << 2, mode << 6 | 0x04])
    total = length + sum(sizes)
    toc, pos, k, acc = [], 0, 0, length
    for p in range(100):                                    # 第 p% 的時間點在檔案的哪裡（0～255）
        want = len(sizes) * p // 100
        while k < want:
            acc += sizes[k]
            k += 1
        toc.append(min(255, acc * 256 // total))
    o = 4 + side
    head[o:o + 4] = b'Xing'
    head[o + 4:o + 8] = (7).to_bytes(4, 'big')              # 有：音框數、位元組數、位置表
    head[o + 8:o + 12] = len(sizes).to_bytes(4, 'big')
    head[o + 12:o + 16] = total.to_bytes(4, 'big')
    head[o + 16:o + 116] = bytes(toc)
    return bytes(head)


def clean(data):
    """回傳 (乾淨的 mp3, 資訊)。資訊：frames 音框數、seconds 長度、junk 丟掉的位元組、changed 有沒有變。"""
    fr, fmt, junk = frames(data)
    if not fr:
        raise ValueError('裡面找不到 mp3 音框')
    sizes = [n for _, n in fr]
    out = _xing(fmt, sizes) + b''.join(data[i:i + n] for i, n in fr)
    seconds = len(fr) * (1152 if fmt[0] == 3 else 576) / fmt[1]
    return out, {'frames': len(fr), 'seconds': seconds, 'junk': junk, 'changed': out != data}


def clean_file(path):
    """就地整理一個檔案（先寫暫存檔再換上去）。回傳資訊；已經乾淨的不動。"""
    path = Path(path)
    data = path.read_bytes()
    out, info = clean(data)
    if info['changed']:
        again, check = clean(out)                           # 整理過的再整理一次必須一模一樣、音框一個不少
        if again != out or check['frames'] != info['frames'] or check['junk']:
            raise RuntimeError('整理後的檔案檢查沒過，沒有換上去')
        tmp = path.with_suffix('.cleaning')
        tmp.write_bytes(out)
        os.replace(tmp, path)
    return info


def main(argv):
    files = [Path(a) for a in argv] or sorted(p for d in DIRS for p in (ROOT / 'static' / 'audio' / d).glob('*.mp3'))
    done = same = bad = 0
    for p in files:
        try:
            info = clean_file(p)
        except Exception as e:                              # 檔案正被使用、壞檔：記下來繼續做下一個
            bad += 1
            print(f'  ✗ {p.name}：{e}')
            continue
        m, s = divmod(round(info['seconds']), 60)
        if info['changed']:
            done += 1
            print(f'  ✓ {p.parent.name}/{p.name}：{m} 分 {s:02d} 秒，清掉 {info["junk"]} 位元組的雜資料')
        else:
            same += 1
    print(f'整理完成：{done} 個檔案已整理，{same} 個本來就乾淨，{bad} 個失敗。')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
