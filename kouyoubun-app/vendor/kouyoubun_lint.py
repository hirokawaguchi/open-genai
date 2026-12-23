#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kouyoubun_lint: 公用文（文化審議会建議「公用文作成の考え方」）の点検スクリプト。

機械で確実に拾える規則だけを拾い、「候補」として出す。採否は、読む人（モデル）が決める。

- 標準ライブラリだけ。ネットワークを使わない。入力を書き換えない。
- 自動修正は、`--fix OUT` だけ（AUTOFIX の規則と、混在の統一だけを、OUT に書く。仕様: DESIGN.md「2.6」）。
- 規則は、RULES（表）に 1 規則 1 項目で持つ。規則の追加・削除は、1 項目の追加・削除でできる。
- 仕様: DESIGN.md「2. 点検スクリプトの仕様」。

使い方:
    python3 kouyoubun_lint.py [--profile strict|standard|plain] [--format text|json]
                              [--no-kanji] [--max-sentence N] [--kind auto|normal|speech]
                              [--fix OUT [--fix-log LOG]] FILE|-
    python3 kouyoubun_lint.py --changes 元 後 [--fix-log LOG] [--format text|json]

終了コード: 指摘の有無によらず 0。入力が読めないときだけ 2。
"""
import argparse
import bisect
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

# ---------------------------------------------------------------------------
# 定数
# ---------------------------------------------------------------------------

PROFILES = ("strict", "standard", "plain")
_PROF_IDX = {"strict": 0, "standard": 1, "plain": 2}
SEVERITIES = ("必須", "推奨", "判断")
_SEV_RANK = {"必須": 0, "推奨": 1, "判断": 2}
_SEV_CHAR = {"必": "必須", "推": "推奨", "判": "判断"}

JA = "ぁ-んァ-ヶ一-龥ー"  # 和文の文字（正規表現の文字クラスの中身）
LONG_SENTENCE = 100  # S1b の長さ

_HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# 前処理（点検しない範囲を、同じ長さの空白に置き換える）
# ---------------------------------------------------------------------------

_RE_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_RE_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_RE_INLINE_CODE = re.compile(r"(?P<q>`+)(?!`)[^\n]*?(?<!`)(?P=q)(?!`)")
_RE_QUOTE_LINE = re.compile(r"^ {0,3}>[^\n]*", re.M)
_RE_LINK_URL = re.compile(r"(?<=\])\([^()\n]*\)")
_RE_URL = re.compile(r"(?:https?|ftp)://[A-Za-z0-9\-._~:/?#\[\]@!$&'*+,;=%]+")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_RE_TABLE_SEP = re.compile(
    r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$", re.M)


def preprocess(src: str) -> str:
    """点検しない範囲を空白に置き換えた文字列を返す（長さ・改行位置は変えない）。"""
    chars = list(src)

    def blank(a: int, b: int) -> None:
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "

    # 1. コードブロック（``` と ~~~）。行単位で追う。
    pos = 0
    fence = None  # (記号, 長さ)
    for ln in src.split("\n"):
        end = pos + len(ln)
        if fence is None:
            m = _RE_FENCE_OPEN.match(ln)
            if m:
                fence = (m.group(1)[0], len(m.group(1)))
                blank(pos, end)
        else:
            blank(pos, end)
            m = _RE_FENCE_CLOSE.match(ln)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1]:
                fence = None
        pos = end + 1

    def apply(rx, check=None) -> None:
        s = "".join(chars)
        for m in rx.finditer(s):
            if check is None or check(m):
                blank(*m.span())

    apply(_RE_HTML_COMMENT)
    apply(_RE_INLINE_CODE)
    apply(_RE_QUOTE_LINE)
    apply(_RE_LINK_URL)
    apply(_RE_URL)
    apply(_RE_EMAIL)
    apply(_RE_TABLE_SEP, lambda m: "|" in m.group(0))
    return "".join(chars)


# ---------------------------------------------------------------------------
# 文の分割
# ---------------------------------------------------------------------------

_OPEN = "「（『("
_CLOSE = "」）』)"
_RE_HEADING = re.compile(r"^\s*#")
_RE_BULLET = re.compile(r"^\s*(?:[-*+]\s|[・○◯●◎■□◆◇▪▫※]|[0-9０-９]+[.．](?![0-9０-９]))")
_RE_TABLE_ROW = re.compile(r"^\s*\|")


def line_kind(ln: str) -> str:
    """行の種類: blank / heading / bullet / table / sentence。"""
    if not ln.strip():
        return "blank"
    if _RE_HEADING.match(ln):
        return "heading"
    if _RE_TABLE_ROW.match(ln):
        return "table"
    if _RE_BULLET.match(ln):
        return "bullet"
    return "sentence"


@dataclass
class Sentence:
    start: int  # 文頭の位置（空白を除く）
    end: int  # 文末の位置（終端記号を含む）
    body: str  # 終端記号を除いた本文
    term: str  # 終端記号（なければ空）

    @property
    def text(self) -> str:
        return self.body + self.term


def split_sentences(clean: str) -> List[Sentence]:
    """「。」「！」「？」と改行で区切る。括弧内では区切らない。見出し・箇条書・表の行は数えない。"""
    sents: List[Sentence] = []
    base = 0
    for ln in clean.split("\n"):
        if line_kind(ln) == "sentence":
            n = len(ln)

            def add(a: int, b: int) -> None:
                seg = ln[a:b]
                lead = len(seg) - len(seg.lstrip())
                seg = seg.strip()
                if not seg:
                    return
                a += lead
                term = seg[-1] if seg[-1] in "。！？" else ""
                body = seg.rstrip("。！？") if term else seg
                sents.append(Sentence(base + a, base + a + len(seg), body, term))

            depth = 0
            i = 0
            s0 = 0
            while i < n:
                ch = ln[i]
                if ch in _OPEN:
                    depth += 1
                elif ch in _CLOSE:
                    depth = max(0, depth - 1)
                elif ch in "。！？" and depth == 0:
                    j = i + 1
                    while j < n and ln[j] in "。！？":
                        j += 1
                    add(s0, j)
                    s0 = j
                    i = j
                    continue
                i += 1
            add(s0, n)
        base += len(ln) + 1
    return sents


# ---------------------------------------------------------------------------
# 点検の文脈・結果
# ---------------------------------------------------------------------------

_RE_MDLINK = re.compile(r"\[([^\[\]\n]*)\]\([^()\n]*\)")


def quoted_positions(clean: str, src: Optional[str] = None) -> Set[int]:
    """「 」『 』の内側（同じ行の中で閉じるもの。入れ子は外側の対）と、Markdown のリンクの
    表示文字列の位置。閉じていない括弧は、保護しない。--fix が触らず、N6・N8・P1 の数にも入れない。"""
    out: Set[int] = set()
    base = 0
    for ln in clean.split("\n"):
        depth = 0
        start = 0
        for i, ch in enumerate(ln):
            if ch in "「『":
                if depth == 0:
                    start = i + 1
                depth += 1
            elif ch in "」』" and depth > 0:
                depth -= 1
                if depth == 0:
                    out.update(range(base + start, base + i))
        base += len(ln) + 1
    for m in _RE_MDLINK.finditer(src if src is not None else clean):
        out.update(range(*m.span(1)))
    return out


def load_joyo(path: Optional[str] = None) -> Set[str]:
    """常用漢字の一覧を読む（# で始まる行と空白を無視）。"""
    path = path or os.path.join(_HERE, "joyo.txt")
    chars: Set[str] = set()
    with open(path, encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("#"):
                continue
            chars.update(c for c in ln if not c.isspace())
    return chars


@dataclass
class Hit:
    """規則が返す一つの該当。位置は、前処理後の文字列の添字。"""
    start: int
    end: int
    sugg: str = ""
    advice: bool = False  # True なら、sugg は「直し案」でなく助言（出力で「」に入れない）
    note: str = ""
    sev: Optional[str] = None  # 区分を、規則の既定から変えるとき（型の指定がなければ使う）
    text: Optional[str] = None  # 表示する現状（なければ clean[start:end]）
    fixable: Optional[bool] = None  # 直し案が一つの語句か（なければ、助言でなく、「・」「（」を含まないとき真）


class Ctx:
    """1 回の点検に必要な情報。"""

    def __init__(self, src: str, profile: str, kanji: bool, max_sentence: int,
                 joyo: Optional[Set[str]]):
        self.src = src
        self.clean = preprocess(src)
        self.profile = profile
        self.kanji = kanji
        self.max_sentence = max_sentence
        self.joyo = joyo
        self.line_starts = [0]
        for m in re.finditer("\n", src):
            self.line_starts.append(m.end())
        self.quoted = quoted_positions(self.clean, src)
        self.sents = split_sentences(self.clean)
        self.keitai, self.joutai = classify_sentences(self.sents)
        self._h_cover: Optional[Set[int]] = None
        # 仮名がない長い行（中国語・英語などの多言語ページ）は、和文の規則の対象にしない。
        self.foreign: Set[int] = set()
        pos = 0
        for ln in self.clean.split("\n"):
            if len(ln.strip()) >= 10 and not re.search("[ぁ-んァ-ヶ]", ln):
                self.foreign.update(range(pos, pos + len(ln)))
            pos += len(ln) + 1

    def locate(self, pos: int) -> Tuple[int, int]:
        """位置 → (行, 桁)。どちらも 1 始まり。"""
        i = bisect.bisect_right(self.line_starts, pos) - 1
        return i + 1, pos - self.line_starts[i] + 1

    def lines_of(self, positions: List[int]) -> List[int]:
        out: List[int] = []
        for p in positions:
            ln = self.locate(p)[0]
            if not out or out[-1] != ln:
                out.append(ln)
        return out

    @property
    def h_cover(self) -> Set[int]:
        """H 系の規則が当たる範囲の位置の集合（K1 から除くのに使う）。"""
        if self._h_cover is None:
            cov: Set[int] = set()
            for r in RULES:
                if r.id.startswith("H") and r.kind == "re":
                    for m in r.rx.finditer(self.clean):
                        cov.update(range(*m.span()))
            self._h_cover = cov
        return self._h_cover


def _short(t: str, n: int = 30) -> str:
    t = t.replace("\n", " ")
    return t if len(t) <= n else t[:n] + "…"


def _fmt_lines(lines: List[int], limit: int = 12) -> str:
    s = "、".join(str(x) for x in lines[:limit])
    return s + ("ほか" if len(lines) > limit else "")


# ---------------------------------------------------------------------------
# 規則の定義
# ---------------------------------------------------------------------------

Sugg = Union[str, Dict[str, str], Callable]


@dataclass
class Rule:
    """規則 1 項目。

    id: 規則 ID。pattern: 正規表現（kind="re"）。fn: 関数（kind="func"）。
    sugg: 直し案（文字列・辞書・関数 (text, m) -> str）。ref: 項番。
    sev: 既定の区分。prof: s/t/p の扱い（3 文字。○＝既定の区分、−＝出さない、必・推・判＝その区分に変える）。
    advice: sugg が助言のとき True。note: 直し案に添える注意。
    grp: 該当の範囲に使う正規表現のグループ番号。sev_fn: 該当ごとに区分を変える関数。
    slot: 同じ位置で重複を整理する単位の名前（既定は規則 ID。"span" は表記系で共有）。
    """
    id: str
    sev: str
    ref: str
    pattern: Optional[str] = None
    sugg: Sugg = ""
    prof: str = "○○○"
    kind: str = "re"
    fn: Optional[Callable] = None
    advice: bool = False
    note: str = ""
    grp: int = 0
    sev_fn: Optional[Callable] = None
    slot: str = ""
    rx: Optional["re.Pattern"] = None

    def __post_init__(self):
        if self.kind == "re":
            self.rx = re.compile(self.pattern, re.M)
        if not self.slot:
            self.slot = "span" if self.kind == "re" else self.id

    def severity_for(self, profile: str) -> Optional[str]:
        c = self.prof[_PROF_IDX[profile]]
        if c == "−":
            return None
        if c == "○":
            return self.sev
        return _SEV_CHAR[c]


def rep(*pairs: Tuple[str, str]) -> Callable:
    """該当した文字列の一部を置き換えた、直し案を返す関数を作る。"""
    def f(t: str, m) -> str:
        for a, b in pairs:
            t = t.replace(a, b)
        return t
    return f


def mapping(d: Dict[str, str], default: str = "") -> Callable:
    def f(t: str, m) -> str:
        return d.get(t, default)
    return f


def _nfkc_int(s: str) -> int:
    return int(unicodedata.normalize("NFKC", s))


# ---- 辞書 ------------------------------------------------------------------

# K1 の辞書: references/hyoki.md の 1.2 の表にある語
K1_DICT: Dict[str, str] = {
    "敢えて": "あえて", "予め": "あらかじめ", "或いは": "あるいは", "未だ": "いまだ",
    "謳う": "うたう", "嬉しい": "うれしい", "概ね": "おおむね", "自ずから": "おのずから",
    "叶う": "かなう", "叩く": "たたく", "止める": "とどめる", "留める": "とどめる",
    "経つ": "たつ", "為す": "なす", "則る": "のっとる", "捗る": "はかどる",
    "以て": "もって", "依る": "よる", "拠る": "よる", "宜しく": "よろしく", "坩堝": "るつぼ",
    "斡旋": "あっせん", "億劫": "おっくう", "痙攣": "けいれん", "御馳走": "ごちそう",
    "颯爽": "さっそう", "杜撰": "ずさん", "石鹼": "せっけん", "覿面": "てきめん",
    "咄嗟": "とっさ", "煉瓦": "れんが",
    "鼠": "ねずみ（ネズミ）", "駱駝": "らくだ", "薄": "すすき",
    "活かす": "生かす", "威す": "脅す", "嚇す": "脅す", "伐る": "切る", "剪る": "切る",
    "口惜しい": "悔しい", "歎く": "嘆く", "脱ける": "抜ける", "拓く": "開く",
    "解る": "分かる", "判る": "分かる", "仇": "敵", "手許": "手元", "想い": "思い",
    "哀しい": "悲しい", "真に": "誠に",
    "吉方": "恵方", "恰好": "格好", "確乎": "確固", "義捐金": "義援金", "醵出金": "拠出金",
    "車輛": "車両", "穿鑿": "詮索", "洗滌": "洗浄", "煽動": "扇動", "碇泊": "停泊",
    "顚覆": "転覆", "杜絶": "途絶", "日蝕": "日食", "脳裡": "脳裏", "編輯": "編集",
    "抛棄": "放棄", "聯合": "連合", "煉乳": "練乳",
    "隘路": "支障・困難・障害", "軋轢": "摩擦", "改悛": "改心", "干魃": "干害",
    "瀆職": "汚職", "竣工": "落成・完工", "剪除": "切除", "捺印": "押印",
    "誹謗": "中傷・悪口", "逼迫": "切迫", "罹災": "被災", "論駁": "反論・抗論",
    "安堵する": "安心する・ほっとする", "陥穽": "落とし穴", "狭隘な": "狭い",
    "豪奢な": "豪華な・ぜいたくな", "誤謬": "誤り", "塵埃": "ほこり",
    "脆弱な": "弱い・もろい", "庇護する": "かばう・守る", "畢竟": "つまるところ",
    "酩酊する": "酔う", "凌駕する": "しのぐ・上回る", "漏洩する": "漏らす",
    "帰趨": "動向・成り行き", "斟酌": "遠慮・手加減",
    "改竄": "改ざん", "絆": "きずな", "牽引": "けん引", "口腔": "口こう", "招聘": "招へい",
    "綴る": "つづる", "綴じる": "とじる", "酉の市": "とりの市",
    "燐酸": "リン酸", "沃素": "ヨウ素", "弗素": "フッ素",
}

K2_MAP = {"填": "塡", "剥": "剝", "頬": "頰", "叱": "𠮟"}

# H20 の一覧: 語 → (仮名, 区分の指定。None なら既定)
# 常用漢字で書けて、訓だけが表外の字（捗）と、表外漢字の動詞（謳・叶・叩）は、
# 活用形だけを入れる。単独の字にすると「進捗」「謳歌」に当たるため。
H20_DICT: Dict[str, Tuple[str, Optional[str]]] = {
    "色々": ("いろいろ", None), "概ね": ("おおむね", None), "自ずから": ("おのずから", None),
    "沢山": ("たくさん", None), "丁度": ("ちょうど", None), "余程": ("よほど", None),
    "予め": ("あらかじめ", None), "敢えて": ("あえて", None), "或いは": ("あるいは", None),
    "未だ": ("いまだ", None), "謳わ": ("うたわ", None), "謳い": ("うたい", None), "謳う": ("うたう", None), "謳え": ("うたえ", None), "謳っ": ("うたっ", None), "嬉し": ("うれし", None),
    "叶わ": ("かなわ", None), "叶い": ("かない", None), "叶う": ("かなう", None), "叶え": ("かなえ", None), "叶っ": ("かなっ", None), "叩か": ("たたか", None), "叩き": ("たたき", None), "叩く": ("たたく", None), "叩け": ("たたけ", None), "叩い": ("たたい", None),
    "則っ": ("のっと", None), "則り": ("のっと", None), "則る": ("のっと", None),
    "捗ら": ("はかどら", None), "捗り": ("はかどり", None), "捗る": ("はかどる", None), "捗れ": ("はかどれ", None), "捗っ": ("はかどっ", None), "以て": ("もって", None), "宜しく": ("よろしく", None),
    "拠る": ("よる", None), "依る": ("よる", None),
    "如何": ("いかん（「いかが」の場合もある）", None), "流石": ("さすが", None),
    "素晴らし": ("すばらし", None), "煙草": ("たばこ", None), "滅多": ("めった", None),
    "普段": ("ふだん", None), "有難う": ("ありがとう", None), "お早う": ("おはよう", None),
    "逆様": ("逆さま", None), "思惑": ("思わく", "判断"), "何時も": ("いつも", None),
    "所謂": ("いわゆる", None), "此の": ("この", None), "其の": ("その", None),
    "殆ど": ("ほとんど", None), "暫く": ("しばらく", None),
}

# H23 の一覧: 仮名 → 漢字（references/kunrei.md 1（2）イ）
H23_DICT: Dict[str, str] = {
    "いたって": "至って", "おおいに": "大いに", "おそらく": "恐らく", "がいして": "概して",
    "かならず": "必ず", "かならずしも": "必ずしも", "かろうじて": "辛うじて", "きわめて": "極めて",
    "じつに": "実に", "すくなくとも": "少なくとも", "すこし": "少し", "すでに": "既に",
    "すべて": "全て", "せつに": "切に", "たいして": "大して", "たえず": "絶えず",
    "たがいに": "互いに", "ただちに": "直ちに", "たとえば": "例えば", "つとめて": "努めて",
    "つねに": "常に", "とくに": "特に", "とつぜん": "突然", "はじめて": "初めて",
    "はたして": "果たして", "はなはだ": "甚だ", "ふたたび": "再び", "まったく": "全く",
    "むろん": "無論", "もっとも": "最も", "もっぱら": "専ら", "わずか": "僅か", "わりに": "割に",
}

H10_DICT = {"従って": "したがって", "更に": "さらに", "又": "また", "尚": "なお", "但し": "ただし",
            "然し": "しかし", "然しながら": "しかしながら", "故に": "ゆえに"}

H21_DICT = {"虞": "おそれ", "且つ": "かつ", "但書": "ただし書", "外": "ほか", "他": "ほか"}

H22_DICT = {"および": "及び", "または": "又は", "ならびに": "並びに"}

H25_DICT = {"可成り": "かなり", "不図": "ふと", "矢張": "やはり"}

# K3: 常用漢字の字だが、表にない読み（表外音訓）で使われている語。
K3_DICT = {
    "活かす": "生かす", "活かし": "生かし", "活かさ": "生かさ", "活かせ": "生かせ",
    "切り拓く": "切り開く", "切り拓き": "切り開き", "切り拓い": "切り開い", "切り拓か": "切り開か",
    "切り拓け": "切り開け", "拓く": "開く", "拓き": "開き", "拓い": "開い", "拓か": "開か", "拓け": "開け",
    "却って": "かえって", "相応しい": "ふさわしい", "相応しく": "ふさわしく",
    "凡そ": "およそ", "何れ": "いずれ", "挙って": "こぞって", "予て": "かねて",
    "所為": "せい", "何卒": "なにとぞ",
}

G1_WORDS = [
    "コンピュータ", "サーバ(?!ント)", "ユーザ(?!ビリティ)", "プリンタ", "フォルダ", "ブラウザ",
    "ドライバ", "エレベータ", "エスカレータ", "モニタ(?!リング)", "センサ(?!ス)", "パラメータ",
    "プロバイダ", "マネージャ", "メーカ", "スキャナ", "ルータ", "フィルタ(?!リング)",
    "カテゴリ(?!ー|ゼ|カル)", "メモリ(?!アル)", "セキュリティ", "コミュニティ", "アクセサリ",
    "バッテリ", "ライブラリ(?!アン)", "ディレクトリ", "エントリ", "プロパティ", "ユーティリティ",
    "エネルギ(?!ッシュ)",
]

Y5_DICT = {"従来から": "従来", "従来より": "従来", "まず最初に": "最初に", "返事を返": "返事をする",
           "排気ガス": "排ガス", "被害を被": "被害を受ける"}

Y12_DICT = {"んとする": "ようとする", "べからざる": "口語に（例: 変えられない）", "大いなる": "大きな"}

Y13_DICT = {
    "喫緊": "すぐに対応すべき重要な（課題）", "可及的速やかに": "できる限り早く",
    "並びに": "「と」「や」など、平易な言い方に", "若しくは": "「か」など、平易な言い方に",
    "模する": "似せる", "擬する": "なぞらえる", "賭する": "賭ける", "滅する": "滅ぼす",
    "橋梁": "橋", "塵埃": "ほこり", "眼瞼": "まぶた", "アジェンダ": "議題",
    "インキュベーション": "起業支援", "インタラクティブ": "双方向的",
    "サプライヤー": "仕入先・供給業者",
}

_KANSUJI = "〇一二三四五六七八九"


def _alt(words) -> str:
    """語の一覧から、長い順の選択肢の正規表現を作る。"""
    return "|".join(sorted(words, key=len, reverse=True))


# ---- 規則ごとの関数（kind="func"）-----------------------------------------------

def _is_cjk_unified(ch: str) -> bool:
    o = ord(ch)
    if o < 0x3400:
        return False
    return unicodedata.name(ch, "").startswith("CJK UNIFIED IDEOGRAPH")


# K1_DICT のうち、hyoki.md の表のウ（言い換え）の語。直し案が一つの形でないので、自動の直しにしない。
K1_U = frozenset(
    "隘路 軋轢 改悛 干魃 瀆職 竣工 剪除 捺印 誹謗 逼迫 罹災 論駁 "
    "安堵する 陥穽 狭隘な 豪奢な 誤謬 塵埃 脆弱な 庇護する 畢竟 酩酊する 凌駕する 漏洩する "
    "帰趨 斟酌".split())

# 表外漢字 1 字の直後の平仮名が、これだけのときは、送り仮名でなく助詞とみなす（噂が、鴨は）
_RE_KUN_PARTICLE = re.compile(
    r"(?:[がをはもにでとのへやかねよなだ]|です|では|には|とは|でも|にも|とも|から|まで|より"
    r"|など|ほど|こそ|さえ|だけ|しか|ばかり)")


def _k1_stem(k: str) -> str:
    return k[:-2] if k.endswith("する") else (k[:-1] if k.endswith("な") else k)


def _k1_fixable(k: str) -> bool:
    v = K1_DICT[k]
    return k not in K1_U and "・" not in v and "（" not in v


def fn_k1(ctx: Ctx, rule: Rule) -> List[Hit]:
    """K1: 常用漢字表にない漢字。語ごと・字ごとに、区分を分ける。

    必須・直し案が一つ: 辞書の語（表のア・イ・エ）。語ごとに 1 件。
    必須・助言: 1 字の直後が平仮名で、直前が漢字でない（訓の仮名書き）。字ごとに 1 件。
    判断: そのほか（熟語の一部、表のウの語、1 字の名詞、固有名詞の恐れ）。字ごとに 1 件。"""
    if not ctx.joyo:
        return []
    cover = ctx.h_cover
    clean = ctx.clean
    word_at: Dict[int, Tuple[str, int, int]] = {}
    for k in sorted(K1_DICT, key=len, reverse=True):
        stem = _k1_stem(k)
        for m in re.finditer(re.escape(stem), clean):
            for p in range(m.start(), m.end()):
                word_at.setdefault(p, (k, m.start(), m.end()))
    fix: Dict[str, List[Tuple[int, int]]] = {}
    kun: Dict[str, List[int]] = {}
    other: Dict[str, List[int]] = {}
    for i, ch in enumerate(clean):
        if ord(ch) < 0x3400 or ch in ctx.joyo or ch in K2_MAP:
            continue
        if i in cover or i in ctx.foreign or not _is_cjk_unified(ch):
            continue
        w = word_at.get(i)
        if w and _k1_fixable(w[0]):
            lst = fix.setdefault(w[0], [])
            if (w[1], w[2]) not in lst:
                lst.append((w[1], w[2]))
            continue
        if w is None and i + 1 < len(clean) and "ぁ" <= clean[i + 1] <= "ん" \
                and (i == 0 or not (_is_cjk_unified(clean[i - 1]) or clean[i - 1] == "々")):
            j = i + 1
            while j < len(clean) and "ぁ" <= clean[j] <= "ん":
                j += 1
            if not _RE_KUN_PARTICLE.fullmatch(clean[i + 1:j]):
                kun.setdefault(ch, []).append(i)
                continue
        other.setdefault(ch, []).append(i)
    hits = []
    for k, spans in fix.items():
        lines = ctx.lines_of([a for a, _ in spans])
        note = "出現 %d か所、行: %s" % (len(spans), _fmt_lines(lines))
        hits.append(Hit(spans[0][0], spans[0][1], K1_DICT[k], note=note, sev="必須",
                        fixable=True, text=k))
    for ch, poss in kun.items():
        sugg = ("その 1 字を、訓の仮名書きに（出現 %d か所、行: %s）"
                % (len(poss), _fmt_lines(ctx.lines_of(poss))))
        hits.append(Hit(poss[0], poss[0] + 1, sugg, advice=True, sev="必須", fixable=False))
    for ch, poss in other.items():
        words = []
        for p in poss:
            w = word_at.get(p)
            if w:
                t = "%s→%s" % (w[0], K1_DICT[w[0]])
                if t not in words:
                    words.append(t)
        if words:
            sugg = "言い換え・仮名書き: " + "、".join(words)
        else:
            sugg = "固有名詞なら可。それ以外は、言い換え・仮名書き・振り仮名（Ⅰ-1）"
        sugg += "（出現 %d か所、行: %s）" % (len(poss), _fmt_lines(ctx.lines_of(poss)))
        hits.append(Hit(poss[0], poss[0] + 1, sugg, advice=True, sev="判断"))
    return hits


def _runs(poss: List[int]) -> List[List[int]]:
    """位置の列を、連続する位置のまとまりに分ける。"""
    runs: List[List[int]] = []
    for p in poss:
        if runs and runs[-1][-1] == p - 1:
            runs[-1].append(p)
        else:
            runs.append([p])
    return runs


def _alpha_lists(ctx: Ctx) -> Tuple[List[int], List[int]]:
    """英字の位置（半角, 全角）。N8 と、--fix の統一が使う。「 」の中・リンクの表示は数えない。"""
    half = [m.start() for m in re.finditer("[A-Za-z]", ctx.clean)
            if m.start() not in ctx.foreign and m.start() not in ctx.quoted]
    full = [m.start() for m in re.finditer("[Ａ-Ｚａ-ｚ]", ctx.clean) if m.start() not in ctx.quoted]
    return half, full


def _alpha_mixed(ctx: Ctx, half: List[int], full: List[int]) -> bool:
    """混在か。全角の英字の連なりが、全部、大文字だけ（頭文字の略語）なら、混在としない。"""
    if not half or not full:
        return False
    return any(not all("Ａ" <= ctx.clean[p] <= "Ｚ" for p in r) for r in _runs(full))


def _digit_lists(ctx: Ctx) -> Tuple[List[int], List[int]]:
    """数字の位置（半角, 全角）。N6 と、--fix の統一が使う。「 」の中・リンクの表示は数えない。"""
    half = [m.start() for m in re.finditer("[0-9]", ctx.clean) if m.start() not in ctx.quoted]
    full = [m.start() for m in re.finditer("[０-９]", ctx.clean) if m.start() not in ctx.quoted]
    return half, full


def _digit_mixed(ctx: Ctx, half: List[int], full: List[int]) -> bool:
    """混在か。全角の連なりが全部 1 桁で、半角の連なり（コンマ・小数点で続くものは 1 つ）が
    全部 2 桁以上なら、使い分けがそろっているので、混在としない（解説 Ⅰ-4-エ の例）。"""
    if not half or not full:
        return False
    if any(len(r) > 1 for r in _runs(full)):
        return True
    merged: List[List[int]] = []
    for r in _runs(half):
        if merged and r[0] - merged[-1][-1] == 2 and ctx.clean[r[0] - 1] in ",.":
            merged[-1] = merged[-1] + r
        else:
            merged.append(r)
    return any(len(r) < 2 for r in merged)


def _p1_lists(ctx: Ctx) -> Tuple[List[int], List[int]]:
    """「、」の位置と、和文の直後の「，」の位置。P1 と、--fix の統一が使う。「 」の中は数えない。"""
    touten = [m.start() for m in re.finditer("、", ctx.clean)
              if m.start() not in ctx.foreign and m.start() not in ctx.quoted]
    comma = [m.start() for m in re.finditer("(?<=[%s])，" % JA, ctx.clean)
             if m.start() not in ctx.foreign and m.start() not in ctx.quoted]
    return touten, comma


def fn_n8(ctx: Ctx, rule: Rule) -> List[Hit]:
    """N8: 半角英字と全角英字の両方がある（全角が頭文字の略語だけなら、混在としない）。"""
    half, full = _alpha_lists(ctx)
    if not _alpha_mixed(ctx, half, full):
        return []
    minor = full if len(full) < len(half) else half
    name = "全角" if minor is full else "半角"
    sugg = ("英字の全角・半角を統一する（半角 %d 字、全角 %d 字。少ない方は%s、行: %s）"
            % (len(half), len(full), name, _fmt_lines(ctx.lines_of(minor))))
    return [Hit(minor[0], minor[0] + 1, sugg, advice=True)]


def fn_n6(ctx: Ctx, rule: Rule) -> List[Hit]:
    """N6: 半角数字と全角数字の混在（全角が全部 1 桁・半角が全部 2 桁以上なら、混在としない）。"""
    half, full = _digit_lists(ctx)
    if not _digit_mixed(ctx, half, full):
        return []
    minor = full if len(full) < len(half) else half
    name = "全角" if minor is full else "半角"
    sugg = ("使い分けの考え方を統一する（半角 %d 字、全角 %d 字。少ない方は%s、行: %s）"
            % (len(half), len(full), name, _fmt_lines(ctx.lines_of(minor))))
    return [Hit(minor[0], minor[0] + 1, sugg, advice=True)]


def fn_p1(ctx: Ctx, rule: Rule) -> List[Hit]:
    """P1: 「、」と、和文の直後の「，」の両方がある。少ない方を列挙する。"""
    touten, comma = _p1_lists(ctx)
    if not touten or not comma:
        return []
    minor, name = (touten, "、") if len(touten) < len(comma) else (comma, "，")
    sugg = ("どちらかに統一（「、」%d 個、「，」%d 個。少ない方「%s」の行: %s）"
            % (len(touten), len(comma), name, _fmt_lines(ctx.lines_of(minor))))
    return [Hit(minor[0], minor[0] + 1, sugg, advice=True)]


def fn_p6(ctx: Ctx, rule: Rule) -> List[Hit]:
    """P6: 『 』が、「 」の外で使われている。"""
    hits = []
    depth = 0
    base = 0
    for ln in ctx.clean.split("\n"):
        if not ln.strip():
            depth = 0
        i = 0
        while i < len(ln):
            ch = ln[i]
            if ch == "「":
                depth += 1
            elif ch == "」":
                depth = max(0, depth - 1)
            elif ch == "『" and depth == 0:
                j = ln.find("』", i)
                j = i + 1 if j < 0 else j + 1
                hits.append(Hit(base + i, base + j, "「 」", advice=False))
                i = j
                continue
            i += 1
        base += len(ln) + 1
    return hits


def fn_p9(ctx: Ctx, rule: Rule) -> List[Hit]:
    """P9: 丸囲み数字。1 件にまとめる。"""
    poss = [m.start() for m in re.finditer("[①-⑳]", ctx.clean)]
    if not poss:
        return []
    chars = "".join(sorted(set(ctx.clean[p] for p in poss)))
    sugg = ("文字化けに留意（使ってもよい）（%d か所、行: %s）"
            % (len(poss), _fmt_lines(ctx.lines_of(poss))))
    return [Hit(poss[0], poss[0] + 1, sugg, advice=True, text=chars)]


def fn_s1(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S1: 文の長さが --max-sentence を超える。"""
    return [Hit(s.start, s.end, "切れないか確かめる（%d 字）" % len(s.body), advice=True,
                text=_short(s.body))
            for s in ctx.sents if len(s.body) > ctx.max_sentence]


def fn_s1b(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S1b: 文の長さが 100 字を超える。"""
    return [Hit(s.start, s.end, "文を分ける（%d 字）" % len(s.body), advice=True,
                text=_short(s.body))
            for s in ctx.sents if len(s.body) > LONG_SENTENCE]


def fn_s2(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S2: 一文に「が、」が 2 回以上。"""
    return [Hit(s.start, s.end, "文を切る（「が、」%d 回）" % s.body.count("が、"), advice=True,
                text=_short(s.body))
            for s in ctx.sents if s.body.count("が、") >= 2]


_RE_S3 = re.compile(r"[^の、。\n]{1,12}の[^の、。\n]{1,12}の[^の、。\n]{1,12}の")


# 助詞でない「の」（この・その・あの・どの、もの、ので・のに・のみ）は、数えない。
# 「子どもの」の「もの」は、助詞の「の」なので残す。
_RE_S3_MASK = re.compile(r"(?<=[こそあど])の|(?<!ども)(?<=も)の|の(?=[でにみ])")


def fn_s3(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S3: 助詞の「の」が 3 回以上、読点・句点を挟まずに続く。"""
    hits = []
    for s in ctx.sents:
        m = _RE_S3.search(_RE_S3_MASK.sub("＿", s.text))
        if m:
            hits.append(Hit(s.start + m.start(), s.start + m.end(),
                            "動詞を使う言い方に", advice=True))
    return hits


_RE_KEITAI = re.compile(r"(?:です|ます|ました|でした|ません|ましょう|でしょう|ください|下さい)$")
_RE_QLINE = re.compile(r"^\s*(?:[QＱ質問]|問)[.．:：\s　0-9０-９]")
_RE_WISH = re.compile(r"(?:たい|ほしい|欲しい)$")
_RE_JOUTAI = re.compile(r"[るうくぐすつぬぶむたいだ]$")


def classify_sentences(sents: List[Sentence]):
    """文を、敬体・常体に分ける。体言止め・括弧で終わる文は、どちらにも入れない。

    敬体: 文末が です・ます・ました・でした・ません・ましょう・でしょう・ください（下さい）。
    除外: 「？」で終わる文、Ｑ・問で始まる文、「〜たい」「〜ほしい」「〜か」で終わる常体の文（質問の形）。
    常体: 終端記号があり、文末が動詞・形容詞・助動詞の形（仮名）で終わる。
    """
    keitai: List[Sentence] = []
    joutai: List[Sentence] = []
    for s in sents:
        if s.term in "？！" and s.term or _RE_QLINE.match(s.body):
            continue  # 問いの文（Ｑ＆Ａの質問など）と、「！」で終わる呼び掛け・標語は、文体の混在に数えない
        b = re.sub(r"[かねよ]$", "", s.body.rstrip())
        if _RE_KEITAI.search(b):
            keitai.append(s)
        elif _RE_WISH.search(b) or s.body.rstrip().endswith("か"):
            continue  # 「〜を知りたい。」「〜てほしい。」「〜いいか。」は、質問の形。文体の混在に数えない
        elif s.term and _RE_JOUTAI.search(b):
            joutai.append(s)
    return keitai, joutai


def fn_s4(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S4: 文体の混在。少ない方の文を列挙する（同数のときは、常体の文を挙げる）。"""
    k, j = ctx.keitai, ctx.joutai
    if not k or not j:
        return []
    minor, name, major = (k, "敬体", "常体") if len(k) < len(j) else (j, "常体", "敬体")
    nlines = len(set(ctx.locate(s.start)[0] for s in minor))
    sugg = ("どちらかに統一（%s %d 文・%s %d 文。この文は%s。少ない方は%s、%d 行）"
            % ("敬体", len(k), "常体", len(j), name, name, nlines))
    return [Hit(s.start, s.end, sugg, advice=True, text=_short(s.text)) for s in minor]


def fn_s5(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S5: 常体の文書で、文末が「だ。」「だった。」「だろう。」。"""
    if len(ctx.joutai) <= len(ctx.keitai):
        return []
    hits = []
    for s in ctx.sents:
        if s.term != "。":
            continue
        for end, to in (("だろう", "であろう"), ("だった", "であった"), ("だ", "である")):
            if s.body.endswith(end):
                a = s.end - 1 - len(end)
                hits.append(Hit(a, s.end, to))
                break
    return hits


def fn_s6(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S6: 標題・見出し（行頭 #、又は最初の非空行）が「について」で終わる。"""
    hits = []
    base = 0
    first_done = False
    for ln in ctx.clean.split("\n"):
        kind = line_kind(ln)
        is_first = (kind != "blank" and not first_done)
        if kind != "blank":
            first_done = True
        if kind == "heading" or is_first:
            t = ln.rstrip()
            if t.endswith("について"):
                a = base + len(ln) - len(ln.lstrip())
                hits.append(Hit(a, base + len(t), "主題と、文書の性格（報告・依頼など）を入れる",
                                advice=True, text=_short(t.strip())))
        base += len(ln) + 1
    return hits


_RE_S7 = re.compile(r"(?:[^、。\n]{1,12}、){3,}[^、。\n]{1,12}(?:の|を|が|は|に|で)")


def fn_s7(ctx: Ctx, rule: Rule) -> List[Hit]:
    """S7: 一文に、読点で並ぶ名詞句が 4 個以上。"""
    hits = []
    for s in ctx.sents:
        m = _RE_S7.search(s.text)
        if m:
            hits.append(Hit(s.start + m.start(), s.start + m.end(), "箇条書を検討", advice=True))
    return hits


_RE_Y3 = re.compile(r"等々|などなど|(?<![同平対均])等(?![しい級価])|など")


def fn_y3(ctx: Ctx, rule: Rule) -> List[Hit]:
    """Y3: 一文に「等」又は「など」が 2 回以上。「等々」「などなど」。"""
    hits = []
    for s in ctx.sents:
        ms = list(_RE_Y3.finditer(s.text))
        if not ms:
            continue
        dbl = [m for m in ms if m.group(0) in ("等々", "などなど")]
        if dbl:
            m = dbl[0]
            hits.append(Hit(s.start + m.start(), s.start + m.end(),
                            "中身を挙げるか、包括する言葉に", advice=True))
        elif len(ms) >= 2:
            hits.append(Hit(s.start, s.end, "中身を挙げるか、包括する言葉に（%d 回）" % len(ms),
                            advice=True, text=_short(s.body)))
    return hits


_RE_Y16 = re.compile(r"(?:いたし|致し)(?=ま[すしせ])")
_RE_Y17 = re.compile(r"(?<=[てでがはもに])おり(?=ま[すしせ])")


def _keigo_count(rx: "re.Pattern", to: str):
    """敬語の多用: 「 」の中を除いて数え、3 回以上のときだけ、各箇所を指摘する。"""
    def fn(ctx: Ctx, rule: Rule) -> List[Hit]:
        ms = [m for m in rx.finditer(ctx.clean)
              if m.start() not in ctx.quoted and m.start() not in ctx.foreign]
        if len(ms) < 3:
            return []
        return [Hit(m.start(), m.end(), to, fixable=True,
                    note="同じ語が %d 回（活用形を含む）" % len(ms)) for m in ms]
    return fn


def _y9_sugg(t, m):
    p = m.group("p")
    past = m.group("s") == "した"
    if p == "で":
        return ("でした" if past else "です", False)
    if p in ("が", "は", "も", "に"):
        return (p + ("ありました" if past else "あります"), False)
    if p == "て":
        return ("てありました" if past else "てあります", False)
    return ("です・ます", True)


# ---- 送り仮名の 186 語（O1）と、「若しくは」の段階（H27）---------------------------

# 名詞にしかならない形（動詞の連用形と紛れない）。「省かない形:省いた形」の組。
O1_NOUN = dict(p.split(":") for p in (
    "手続き:手続 売り場:売場 置き場:置場 捨て場:捨場 船着き場:船着場 受け皿:受皿 雇い主:雇主 "
    "日雇い:日雇 持ち家:持家 持ち分:持分 元請け:元請 下請け:下請 前払い:前払 未払い:未払 "
    "不払い:不払 月払い:月払 見習い:見習 縁組み:縁組 渦巻き:渦巻 缶切り:缶切 栓抜き:栓抜 "
    "立て札:立札 釣り針:釣針 釣り鐘:釣鐘 釣り銭:釣銭 染め物:染物 飲み物:飲物 買い物:買物 "
    "贈り物:贈物 催し物:催物 田植え:田植 格付け:格付 期限付き:期限付 条件付き:条件付 "
    "砂糖漬け:砂糖漬 掛け金:掛金 貸し金:貸金 預かり金:預り金 内払い:内払 切り土:切土 "
    "盛り土:盛土 帯留め:帯留 折り詰め:折詰 歩留まり:歩留り".split()))

# 動詞の連用形でもある形。名詞として使われていると確かめられたときだけ、指摘する。
O1_VERBAL = dict(p.split(":") for p in (
    "取り扱い:取扱い 申し込み:申込み 打ち合わせ:打合せ 組み合わせ:組合せ 取り消し:取消し "
    "引き渡し:引渡し 受け入れ:受入れ 問い合わせ:問合せ 届け出:届出 申し出:申出 申し入れ:申入れ "
    "見積もり:見積り 取り締まり:取締り 取り調べ:取調べ 引き継ぎ:引継ぎ 引き取り:引取り "
    "引き受け:引受け 引き上げ:引上げ 引き下げ:引下げ 払い込み:払込み 払い戻し:払戻し "
    "払い出し:払出し 繰り越し:繰越し 繰り入れ:繰入れ 差し押さえ:差押え 差し止め:差止め "
    "差し引き:差引き 積み立て:積立て 積み込み:積込み 立ち入り:立入り 立ち会い:立会い "
    "話し合い:話合い 付き添い:付添い 乗り換え:乗換え 買い上げ:買上げ 買い入れ:買入れ "
    "買い取り:買取り 貸し付け:貸付け 貸し出し:貸出し 借り入れ:借入れ 切り替え:切替え "
    "切り捨て:切捨て 切り上げ:切上げ 取り下げ:取下げ 取り決め:取決め 取り替え:取替え "
    "取り付け:取付け 取り戻し:取戻し 取り立て:取立て 割り当て:割当て 割り増し:割増し "
    "読み替え:読替え 呼び出し:呼出し 売り上げ:売上げ 売り出し:売出し 売り渡し:売渡し "
    "組み立て:組立て 組み入れ:組入れ 据え置き:据置き 備え付け:備付け 見合わせ:見合せ".split()))

_O1_NEXT_NOUN = re.compile(
    r"(?:[のをがはもへにでとや]|について|に関|に係|上|方法|基準|要領|要綱|規程|規則|規定|方針|窓口"
    r"|状況|手数料|用紙|期間|期限|先|書|票|額|費|担当|事務|業務|制度|事業|係|課|一覧|案内)")
_O1_RX = re.compile("|".join(sorted(list(O1_NOUN) + list(O1_VERBAL), key=len, reverse=True)))


def fn_o1(ctx: Ctx, rule: Rule) -> List[Hit]:
    """O1: 186 語の送り仮名（原則型・標準型）。名詞の用法と確かめられたものだけを挙げる。
    同じ語の省いた形が文書にもあるとき（混在）は推奨、そうでないときは判断。"""
    clean = ctx.clean
    hits = []
    for m in _O1_RX.finditer(clean):
        w = m.group(0)
        a, b = m.span()
        if a in ctx.quoted or a in ctx.foreign:
            continue
        if w in O1_NOUN:
            abbr = O1_NOUN[w]
        else:
            abbr = O1_VERBAL[w]
            prev = clean[a - 1] if a > 0 else ""
            nxt = clean[b:b + 6]
            noun = bool(_O1_NEXT_NOUN.match(nxt)) or (prev == "の" and nxt[:1] not in "またてなつ")
            if not noun:
                continue  # 動詞かもしれない。迷えば、直さない
        n_abbr = clean.count(abbr) - (clean.count(w) if abbr in w else 0)
        mixed = n_abbr > 0  # 同じ語の、省いた形も使っている（混在）
        hits.append(Hit(a, b, abbr, sev="推奨" if mixed else "判断", fixable=True,
                        note="名詞の用法。動詞は、省かない" if w in O1_VERBAL
                        else "動詞でない名詞の語（省いた形が表にある）"))
    return hits


_RE_LARGER_CONJ = re.compile(r"又は|または|或いは|あるいは|並びに|ならびに")


def fn_h27(ctx: Ctx, rule: Rule) -> List[Hit]:
    """H27: 「もしくは」「若しくは」の段階。「若しくは」は、二段階以上の選択の小さい方の接続。
    同じ文に大きい方の接続（又は・並びに）があれば、「若しくは」の可能性が高い。なければ、一段階の
    選択かもしれない（「又は」）。どちらも判断。自動では直さない（段階は、文脈で決める）。"""
    clean = ctx.clean
    hits = []
    for m in re.finditer(r"もしくは|若しくは", clean):
        a, b = m.span()
        if a in ctx.quoted or a in ctx.foreign:
            continue
        sent = None
        for st in ctx.sents:
            if st.start <= a < st.end:
                sent = clean[st.start:st.end]
                break
        if sent is None:
            sent = clean[max(0, a - 40):b + 40]
        if _RE_LARGER_CONJ.search(sent):
            if m.group(0) == "もしくは":
                hits.append(Hit(a, b, "同じ文に「又は」などがある。その下の段（小さい結び付き）なら「若しくは」"
                                "（上の段なら、そのまま）", advice=True, sev="判断",
                                note="自動では直さない。文脈で決める"))
        else:
            hits.append(Hit(a, b, "一段階の選択なら「又は」（「若しくは」は、二段階以上の小さい方の接続）",
                            advice=True, sev="判断",
                            note="段階を確かめられないときは、直さない"))
    return hits


# ---- 規則の表 ----------------------------------------------------------------

def _h10_sugg(t, m):
    return H10_DICT.get(t.rstrip("、,"), "")


def _h21_sugg(t, m):
    if t == "に因る" or t.startswith("に因"):
        return t.replace("因", "よ")
    return H21_DICT.get(t, "")


def _h21_sev(m):
    return "判断" if m.group(0) in ("外", "他") else None


def _h20_sugg(t, m):
    return H20_DICT[t][0]


def _h20_sev(m):
    return H20_DICT[m.group(0)][1]


def _n1_sugg(t, m):
    mm = re.match(r"([0-9０-９]+)[ \t]?.(.)", t)
    return mm.group(1) + "か" + mm.group(2)


def _n2_sugg(t, m):
    mm = re.match(r"([^かヶヵケカ]+).(.)", t)
    return mm.group(1) + "箇" + mm.group(2)


def _n3_sugg(t, m):
    return "{:,}".format(_nfkc_int(t))


def _n4_sugg(t, m):
    return "{:,}".format(_nfkc_int(t[:-1]) * (1000 if t[-1] == "千" else 100))


def _n5_sugg(t, m):
    return _KANSUJI[int(unicodedata.normalize("NFKC", t[0]))] + "つ"


def _p8_sugg(t, m):
    return unicodedata.normalize("NFKC", t)


def _y4_sugg(t, m):
    if m.group("ka") is not None:
        x = m.group("ka")
        return "各%sで、%sごとに" % (x, x)
    if m.group("kn") is not None:
        n = m.group("kn")
        return "第%s日、%s日目" % (n, n)
    if m.group("ky") is not None:
        x, suf = m.group("ky"), m.group("ks")
        return "約%s、又は、%s%s" % (x, x, suf)
    if t == "諸先生方":
        return "諸先生、先生方"
    return "違和感を覚える、違和感がある"


def _y6_sugg(t, m):
    return {"することができ": "できる", "することが可能": "できる"}.get(t, "（削る）")


def _y11_sugg(t, m):
    if t == "するべき":
        return "すべき"
    if t.startswith("べき"):
        return "すべきである（又は、すべきもの）"
    return "「べく」「べし」は使わない（言い換える）"


def _y13_sugg(t, m):
    return Y13_DICT[t]


_Y13_RE = ("(?<![一-龥])(?:模する|擬する|賭する|滅する)|"
           + _alt(w for w in Y13_DICT if w not in ("模する", "擬する", "賭する", "滅する")))

_P8_CHARS = "㈱㈲㈳㈴㈵㈶㈷㍻㍼㍽㍾㎜㎝㎞㎎㎏㏄㎡㎥㎖㎗㎘㌔㌘㌢㌧㌫㌶㌻㍉㍍㍑㍗№℡㏍㏊㏋㏌㏏"

RULES: List[Rule] = [
    # ---- K: 漢字（Ⅰ-1）
    Rule("K1", "判断", "Ⅰ-1", kind="func", fn=fn_k1),
    Rule("K2", "判断", "Ⅰ-1（通用字体）", pattern="[填剥頬叱]", prof="○−−",
         sugg=lambda t, m: K2_MAP[t],
         note="環境によって表示できない場合は、そのままでよい"),

    # ---- H: 仮名で書く語（Ⅰ-1、解説（2）（3））
    Rule("H1", "必須", "Ⅰ-1(3)ア", sugg=rep(("下さ", "くださ")),
         pattern=r"[てで]下さ[いるっれ]|(?:お|ご|御)[^、。\n]{1,6}(?<!を)下さ[いるっ]"),
    Rule("H2", "必須", "Ⅰ-1(3)ア", pattern=r"[てで]頂[くきいけこ]", sugg=rep(("頂", "いただ"))),
    Rule("H3", "必須", "Ⅰ-1(3)ア", pattern=r"[てで]欲し[いくか]", sugg=rep(("欲し", "ほし"))),
    Rule("H4", "必須", "Ⅰ-1(3)ア", pattern=r"[てで]も?良[いく]", sugg=rep(("良", "よ"))),
    Rule("H5", "判断", "Ⅰ-1(3)ア",
         pattern=r"[てで]行[くきっ]|[てで]来[るたて]|[てで]見[るたて]",
         sugg=rep(("行", "い"), ("来る", "くる"), ("来た", "きた"), ("来て", "きて"), ("見", "み")),
         note="実際の移動・視覚なら漢字のまま"),
    Rule("H6", "必須", "Ⅰ-1(3)ア", pattern=r"出来(?=[るれまなたてずぬよ])", sugg="でき"),
    Rule("H7", "必須", "Ⅰ-1(3)ア", pattern=r"[がはもに]居[るまなたて]|て居[るまなたり]",
         sugg=rep(("居", "い"))),
    Rule("H8", "判断", "Ⅰ-1(3)ア", pattern=r"[にと]成[るりっ](?!立|果|績|功)",
         sugg=rep(("成", "な")), note="「から成る」「歩が金に成る」は漢字"),
    Rule("H9", "判断", "Ⅰ-1(3)ア", pattern=r"[がはもく]無[いくか]|が有[るりっ]|が在[るりっ]",
         sugg=rep(("無", "な"), ("有", "あ"), ("在", "あ")),
         note="有無の対照・所在の強調は漢字"),
    Rule("H10", "必須", "Ⅰ-1(3)ア",
         pattern=r"(?:^|(?<=[。！？\s]))(従って(?=[、,])|更に(?=[、,])|又(?=[、,])"
                 r"|尚(?![一-龥])[、,]?|但し(?!書)|然し(?:ながら)?|故に)",
         grp=1, sugg=_h10_sugg),
    Rule("H11", "判断", "Ⅰ-1(3)ア", pattern=r"(?<=[ぁ-ん])事(?=[がをはもにでと、。])",
         sugg="こと", note="特定の事柄は漢字"),
    Rule("H12", "判断", "Ⅰ-1(3)ア", pattern=r"(?<=[るたいのな])時(?=[はにも、])",
         sugg="とき", note="特定の時点は漢字"),
    Rule("H13", "判断", "Ⅰ-1(3)ア", pattern=r"(?<=[るいた])所(?=[でをがはに、])",
         sugg="ところ", note="特定の場所は漢字"),
    Rule("H14", "必須", "Ⅰ-1(3)ア", pattern=r"[のるた]為(?=[にのだで、])",
         sugg=rep(("為", "ため"))),
    Rule("H15", "必須", "Ⅰ-1(3)ア", pattern=r"(?<=[のるた])通り(?=[にでのだ、。]|[一-龥])",
         sugg="とおり"),
    Rule("H16", "必須", "Ⅰ-1(3)ア", pattern=r"(?<=[るいた])訳(?=[でにがはも])", sugg="わけ"),
    Rule("H17", "必須", "Ⅰ-1(3)ア", pattern=r"の様(?=[にだなで])|[るたい]様(?=[にだな])",
         sugg=rep(("様", "よう"))),
    Rule("H18", "推奨", "Ⅰ-1(3)ア", pattern=r"(?<=[ぁ-ん])程(?=[ぁ-ん、。])", sugg="ほど"),
    Rule("H19", "必須", "Ⅰ-1(3)ア", pattern=r"[るいうくすつぬむぶぐ]と共に", sugg=rep(("共", "とも"))),
    Rule("H20", "必須", "Ⅰ-1(2)(3)",
         pattern=_alt(H20_DICT), sugg=_h20_sugg, sev_fn=_h20_sev),
    Rule("H21", "必須", "Ⅰ-1(3)ア",
         pattern=r"虞|且つ|但書|(?<=[のるた])(?<!その)外(?=[、はに])"
                 r"|(?<=[のるた])(?<!その)他(?=[、はに]|ない)|に因[るりっ]",
         sugg=_h21_sugg, sev_fn=_h21_sev),
    Rule("H22", "必須", "Ⅰ-1(3)", pattern=_alt(H22_DICT), prof="○○−",
         sugg=mapping(H22_DICT)),
    Rule("H23", "推奨", "訓令 1（2）イ", prof="○○−",
         pattern="(?<![%s])(?:%s)" % (JA, _alt(H23_DICT)), sugg=mapping(H23_DICT)),
    Rule("H24", "判断", "Ⅰ-1(3)", pattern=r"ご(?=[一-龥]{2})", prof="○−−", sugg="御"),
    Rule("H25", "必須", "訓令 1（2）イ", pattern=_alt(H25_DICT), sugg=mapping(H25_DICT)),
    Rule("H26", "必須", "Ⅰ-2", pattern=r"問い合せ|問合わせ",
         sugg="問い合わせ（公用文の名詞は「問合せ」）"),
    Rule("H27", "判断", "Ⅱ-1", kind="func", fn=fn_h27, prof="○○−"),
    Rule("O1", "推奨", "Ⅰ-2", kind="func", fn=fn_o1, prof="○○−"),
    Rule("K3", "必須", "Ⅰ-1（表外音訓）",
         pattern=_alt(K3_DICT), sugg=mapping(K3_DICT),
         note="表にない読み（表外音訓）。常用漢字の字でも、使わない"),

    # ---- N: 数字（Ⅰ-4）
    Rule("N1", "必須", "Ⅰ-4-ケ", pattern=r"[0-9０-９]+[ \t]?[ヶヵケカ箇](?:月|所|国|年|条|村)",
         sugg=_n1_sugg),
    Rule("N2", "必須", "Ⅰ-4-ケ", pattern=r"[一二三四五六七八九十百数何]+[かヶヵケカ](?:月|所|国|年)",
         prof="○○判", sugg=_n2_sugg),
    Rule("N3", "必須", "Ⅰ-4-イ",
         pattern=r"(?<![0-9０-９.,，．])(?<!〒)(?<!第)(?<!No)(?<!ID)"
                 r"([0-9０-９]{4,})(?=円|人|件|名|個|台|冊|枚|社|回|点|票|戸|世帯|トン|kg|km|g|m|％|%)",
         grp=1, sugg=_n3_sugg),
    Rule("N4", "必須", "Ⅰ-4-ウ", # 「12,345百万円」のような、表の単位としての「百万」は除く
         pattern=r"(?<![0-9０-９.,，])[0-9０-９]+(?:千(?=[円人件名個万億])|百(?=[円人件名個億]))",
         sugg=_n4_sugg),
    Rule("N5", "必須", "Ⅰ-4-カ", pattern=r"(?<![0-9０-９.,])[0-9０-９]つ(?!き)", prof="○○判",
         sugg=_n5_sugg),
    Rule("N6", "推奨", "Ⅰ-4-エ", kind="func", fn=fn_n6),
    Rule("N7", "推奨", "Ⅰ-4-ア", pattern=r"(?:[一二三四五六七八九十〇]+(?:年|月|日|時|分)){2,}",
         sugg="算用数字（横書き）", advice=True),
    Rule("N8", "推奨", "Ⅰ-6-エ", kind="func", fn=fn_n8),

    # ---- P: 符号（Ⅰ-5、Ⅰ-6）
    Rule("P1", "必須", "Ⅰ-5", kind="func", fn=fn_p1),
    Rule("P2", "必須", "Ⅰ-5",
         # 行頭の「ア．」「イ.」「・ウ．」のような項目の記号は除く
         pattern=r"(?<=[%s])(?<!^[ァ-ヶぁ-ん])(?<![\s　・（(][ァ-ヶぁ-ん])[．.](?=$|[%s])" % (JA, JA),
         sugg="。"),
    Rule("P3", "判断", "Ⅰ-5", prof="○○−",
         pattern=r"[（(][^（）()\n]*(?:である|する|した|いう|ます|です|ない|れる|いる|った)[）)]",
         sugg="括弧内で文が終わるなら「。」を打つ（文でなければ不要）", advice=True),
    Rule("P4", "必須", "Ⅰ-5.2", pattern=r"(?<=[%s])[？！?!](?!\[)" % JA, prof="○判−",
         sugg="原則型では使わない", advice=True),
    Rule("P5", "推奨", "Ⅰ-5.2", pattern=r"[？！](?=[ぁ-んァ-ヶ一-龥A-Za-z0-9])", prof="−○○",
         sugg="1 字分空ける", advice=True),
    Rule("P6", "判断", "Ⅰ-5", kind="func", fn=fn_p6, prof="○○−"),
    Rule("P7", "必須", "Ⅰ-6-イ", pattern="[ゝゞヽヾ〃〻]",
         sugg="繰り返し符号は「々」だけ。そのまま書く", advice=True),
    Rule("P8", "推奨", "Ⅰ-6-カ", pattern="[ｦ-ﾟ]+|[%s]" % _P8_CHARS, sugg=_p8_sugg),
    Rule("P9", "判断", "Ⅰ-6-カ", kind="func", fn=fn_p9, prof="○○−"),

    # ---- G: 外来語（Ⅰ-3）
    Rule("G1", "推奨", "Ⅰ-3", pattern="(?:%s)(?!ー)" % "|".join(G1_WORDS),
         sugg=lambda t, m: t + "ー"),
    Rule("G2", "判断", "Ⅰ-3", pattern="ヴ", sugg="バ行（固有名詞・慣用は可）", advice=True),

    # ---- Y: 用語（Ⅱ）
    Rule("Y1", "推奨", "Ⅱ-5-イ（ア）",
         pattern=r"(?:日|時|分|月|年|頃|[0-9０-９])より(?=[、 ]?(?:開始|開催|始|実施|施行|適用|受付"
                 r"|受け付け|販売|発売|運用|提供|配布|営業|順次))"
                 r"|(?:様|氏|課|部|局|長|会|省|庁|社)より(?=[、]?(?:説明|連絡|報告|通知|回答|依頼"
                 r"|指示|挨拶|発表|提出|お知らせ|御|ご))",
         sugg=rep(("より", "から"))),
    Rule("Y2", "判断", "Ⅱ-5-イ（イ）",
         pattern="幾つか|いくつか|多少|多め|少なめ|早めに|急いで|しばしば|しばらく|なるべく早く|若干",
         sugg="数字・日時で書く（書けなければ、そのまま）", advice=True),
    Rule("Y3", "判断", "Ⅱ-5-イ（ウ）", kind="func", fn=fn_y3),
    Rule("Y4", "推奨", "Ⅱ-5-ウ（ア）",
         pattern=r"諸先生方|各(?P<ka>[^、。\n]{1,10})(?:ごと|毎)に|第(?P<kn>[0-9０-９一二三四五六七八九十]+)日目"
                 r"|約(?P<ky>[0-9０-９一二三四五六七八九十百千万数][^、。\n]{0,11})(?P<ks>くらい|ぐらい|ほど|程度|前後)"
                 r"|違和感を感じ",
         sugg=_y4_sugg),
    Rule("Y5", "判断", "Ⅱ-5-ウ（ア）", pattern=_alt(Y5_DICT), sugg=mapping(Y5_DICT)),
    Rule("Y6", "推奨", "Ⅱ-5-ウ（イ）", pattern="することができ|することが可能|ということになる|であるということ",
         sugg=_y6_sugg),
    Rule("Y7", "判断", "Ⅱ-5-ウ（イ）", pattern=r"を実施(?:する|した|して|し、|します|しました)",
         sugg="「～する」（例: 調査を実施した→調査した）", advice=True),
    Rule("Y8", "推奨", "Ⅲ-3-コ",
         pattern=r"ないわけではない|なくはない|ないとは(?:言|い)えない|ないことはない|ないものではない",
         sugg="肯定の形に", advice=True),
    Rule("Y9", "推奨", "Ⅱ-6-ウ",
         pattern=r"(?<!ありがとう)(?<!おはよう)(?<!おめでとう)(?P<p>[でがはもにて])?ございま(?P<s>す|した)",
         prof="−○○", sugg=_y9_sugg),
    Rule("Y15", "判断", "一般的な助言", pattern="(?<=[さわかがまらたなば])せていただ[きくけこい]",
         prof="−○○", sugg="「～します」など（過度の敬語）", advice=True),
    Rule("Y16", "推奨", "Ⅱ-6-ウ", kind="func", fn=_keigo_count(_RE_Y16, "し"), prof="−○○"),
    Rule("Y17", "推奨", "Ⅱ-6-ウ", kind="func", fn=_keigo_count(_RE_Y17, "い"), prof="−○○"),
    Rule("Y10", "判断", "Ⅱ-6-ウ", pattern="申します|参ります|御利用たまわ|賜[りわ]", prof="−○○",
         sugg="敬語を控えめに", advice=True),
    Rule("Y11", "必須", "Ⅲ-1-オ",
         pattern=r"するべき|(?<!な)るべく(?!して)|すべく|べし(?=[。、」）]|$)|べき。?$",
         sugg=_y11_sugg, advice=True),
    Rule("Y12", "推奨", "Ⅲ-1-エ", pattern=r"の(?:ごと|如)[くき]|んとする|べからざる|大いなる",
         sugg=lambda t, m: "のように" if t.startswith("の") else Y12_DICT[t]),
    Rule("Y13", "推奨", "Ⅱ-6-ア、Ⅱ-8", pattern=_Y13_RE, prof="−判○", sugg=_y13_sugg),
    Rule("Y14", "判断", "Ⅱ-7", pattern="女医|女流|女史|のメッカ|帰国子女|年配の方でも|くらいであれば",
         sugg="必要性を確かめる（言い換えを考える）", advice=True),

    # ---- S: 文（Ⅲ）
    Rule("S1", "判断", "Ⅲ-3-ア", kind="func", fn=fn_s1, slot="S1"),
    Rule("S1b", "推奨", "Ⅲ-3-ア", kind="func", fn=fn_s1b, slot="S1"),
    Rule("S2", "推奨", "Ⅲ-3-カ", kind="func", fn=fn_s2),
    Rule("S3", "推奨", "Ⅲ-3-キ", kind="func", fn=fn_s3),
    Rule("S4", "必須", "Ⅲ-1-イ", kind="func", fn=fn_s4),
    Rule("S5", "推奨", "Ⅲ-1", kind="func", fn=fn_s5, prof="○○−",
         sugg="である・であった・であろう"),
    Rule("S6", "判断", "Ⅲ-2-ア", kind="func", fn=fn_s6, prof="○○推"),
    Rule("S7", "判断", "Ⅲ-3-ウ", kind="func", fn=fn_s7),
]

RULE_IDS = [r.id for r in RULES]


# ---------------------------------------------------------------------------
# 点検の本体
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    line: int
    col: int
    rule: str
    severity: str
    text: str
    suggestion: str
    ref: str
    advice: bool = False  # True なら suggestion は助言（「」に入れて出さない）
    note: str = ""
    fixable: bool = False  # True なら suggestion は一つの語句で、そのとおりに直せる

    def to_json(self) -> dict:
        s = self.suggestion + (" ※" + self.note if self.note else "")
        return {"line": self.line, "col": self.col, "rule": self.rule,
                "severity": self.severity, "text": self.text,
                "suggestion": s, "ref": self.ref, "fixable": self.fixable}

    def to_text(self) -> str:
        arrow = self.suggestion if self.advice else "「%s」" % self.suggestion
        if self.note:
            arrow += " ※" + self.note
        return "%d:%d [%s] %s 「%s」 → %s （%s）" % (
            self.line, self.col, self.severity, self.rule, self.text, arrow, self.ref)


def _run_rule(rule: Rule, ctx: Ctx) -> List[Hit]:
    if rule.kind == "func":
        return rule.fn(ctx, rule)
    hits = []
    for m in rule.rx.finditer(ctx.clean):
        a, b = m.span(rule.grp)
        if a == b:
            continue
        t = ctx.clean[a:b]
        s = rule.sugg
        if callable(s):
            s = s(t, m)
        elif isinstance(s, dict):
            s = s.get(t, "")
        adv = rule.advice
        if isinstance(s, tuple):  # (直し案, 助言か)
            s, adv = s
        sev = rule.sev_fn(m) if rule.sev_fn else None
        hits.append(Hit(a, b, s, advice=adv, note=rule.note, sev=sev))
    return hits


# 発言の記録（話した言葉の記録）では、区分を判断にする規則
SPEECH_DOWN = frozenset({"Y9", "Y15", "Y16", "Y17", "Y4", "Y6", "S1", "S1b", "S4"})
SPEECH_WORDS = ("会見", "議事録", "議事要旨", "議事概要", "会議録", "発言要旨", "質疑応答", "講演録",
                "挨拶", "あいさつ", "答弁", "談話", "インタビュー", "対談", "座談会")
_RE_QA_LINE = re.compile(r"^[ \t]*[（(][問答][）)]", re.M)
_RE_SPEAKER_LINE = re.compile(
    r"^[ \t]*[○◯◎]?[ \t]*[^\s：:。、]{0,12}"
    r"(?:大臣|長官|委員|議員|議長|座長|会長|知事|市長|町長|村長|総裁|記者|司会|事務局|理事長|代表"
    r"|課長|部長|局長|氏|さん)[ \t]*[：:]", re.M)


def detect_kind(src: str) -> Tuple[str, List[str]]:
    """発言の記録か。見出しの行（#）と最初の空でない行に SPEECH_WORDS の語があるか、
    行頭の「（問）」「（答）」又は発言者の表示が 2 行以上あれば、("speech", 当たった語)。"""
    lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    heads = [ln for ln in lines if _RE_HEADING.match(ln)]
    first = next((ln for ln in lines if ln.strip()), "")
    words = [w for w in SPEECH_WORDS if any(w in h for h in heads + [first])]
    n_qa = len(_RE_QA_LINE.findall("\n".join(lines)))
    n_sp = len(_RE_SPEAKER_LINE.findall("\n".join(lines)))
    if n_qa >= 2:
        words.append("（問）（答）")
    if n_sp >= 2:
        words.append("発言者の表示")
    return ("speech" if words else "normal"), words


def _collect(src: str, profile: str, kanji: bool, max_sentence: int,
             joyo: Optional[Set[str]], kind: str = "normal"):
    """点検の本体。改行を整えた文字列を受け、(Ctx, 残った該当の一覧) を返す。

    一覧の要素は (slot, 開始位置, 区分, 規則の順, Finding, Hit)。"""
    ctx = Ctx(src, profile, kanji, max_sentence, joyo)

    raw = []  # (slot, 開始位置, 区分, 規則の順, Finding, Hit)
    for ri, rule in enumerate(RULES):
        sev = rule.severity_for(profile)
        if sev is None:
            continue
        if not kanji and rule.id in ("K1", "K2"):
            continue
        for h in _run_rule(rule, ctx):
            # 区分: 型の指定（○以外）が最優先。次に、該当ごとの指定。最後に、規則の既定。
            c = rule.prof[_PROF_IDX[profile]]
            use = (h.sev or sev) if c == "○" else sev
            if kind == "speech" and rule.id in SPEECH_DOWN:
                use = "判断"
            line, col = ctx.locate(h.start)
            text = h.text if h.text is not None else ctx.clean[h.start:h.end]
            if h.fixable is not None:
                fixable = h.fixable
            else:
                fixable = (not h.advice and isinstance(h.sugg, str) and bool(h.sugg)
                           and "・" not in h.sugg and "（" not in h.sugg)
            f = Finding(line, col, rule.id, use, _short(text, 40), h.sugg, rule.ref,
                        advice=h.advice, note=h.note, fixable=fixable)
            raw.append((rule.slot, h.start, use, ri, f, h))

    # 同じ位置に複数の規則が当たったら、区分の重い方を残す（同じ重さなら、表の先の規則）。
    best: Dict[Tuple[str, int], tuple] = {}
    for item in raw:
        key = (item[0], item[1])
        cur = best.get(key)
        if cur is None or (_SEV_RANK[item[2]], item[3]) < (_SEV_RANK[cur[2]], cur[3]):
            best[key] = item
    return ctx, list(best.values())


def lint_text(src: str, profile: str = "standard", kanji: bool = True,
              max_sentence: int = 60, joyo: Optional[Set[str]] = None,
              kind: Optional[str] = None) -> List[Finding]:
    """文章を点検して、指摘（Finding）の一覧を行・桁の順で返す。入力は書き換えない。
    kind: "normal" / "speech"。None なら、detect_kind で決める。"""
    if profile not in PROFILES:
        raise ValueError("profile は %s のどれか" % "/".join(PROFILES))
    src = src.replace("\r\n", "\n").replace("\r", "\n")
    if joyo is None and kanji:
        try:
            joyo = load_joyo()
        except OSError:
            joyo = None
    if kind is None:
        kind = detect_kind(src)[0]
    _, items = _collect(src, profile, kanji, max_sentence, joyo, kind)
    out = [v[4] for v in items]
    out.sort(key=lambda f: (f.line, f.col, RULE_IDS.index(f.rule)))
    return out


# ---------------------------------------------------------------------------
# 自動修正（--fix）。仕様: DESIGN.md「2.6」
# ---------------------------------------------------------------------------

# 自動で直す規則。明示の一覧で持つ（規則の表の属性から、導かない）。
# 条件は全部: 直し案が助言でなく一意の文字列／区分が「必須」／文脈で意味が変わらない。
AUTOFIX = frozenset({
    "H1", "H2", "H6", "H7", "H10", "H14", "H17", "H19", "H20", "H21", "H22", "H25",
    "N1", "N2", "N3", "N4", "N5", "P2",
})
# 混在のときだけ、多い方にそろえる規則（区分は推奨）。同数なら、「、」・半角。
AUTOFIX_UNIFY = ("P1", "N6", "N8")
# AUTOFIX の規則でも、直さない語（辞書の直し案が、そのまま置き換えると壊れるもの）。
AUTOFIX_SKIP_TEXT: Dict[str, frozenset] = {
    "H20": frozenset({"如何", "則っ", "則り", "則る"}),  # 直し案が、助言・語幹だけ
    "H25": frozenset({"矢張"}),  # 「矢張り」の「り」が重なる
}
_MAX_FIX_PASSES = 8

# 訂正のお知らせの「正：」「誤：」の行は、引用なので、字幅も直さない
_RE_PROTECT = re.compile(r"^[ \t]*[（(]?[正誤][）)]?[ \t]*[:：][^\n]*|</?[A-Za-z][^<>\n]*>|^[ \t]*\[[^\]\n]+\]:[^\n]*|(?:https?|ftp)://\S+", re.M)


def _protected(text: str) -> Set[int]:
    """--fix が触らない位置（HTML のタグ、参照形式のリンク定義、和文を含む URL の全体、
    「 」『 』の内側、リンクの表示文字列）。番号付き箇条書の番号も入れる。
    点検しない範囲（preprocess）に、足りない所を補う。"""
    prot: Set[int] = quoted_positions(preprocess(text), text)
    for m in _RE_PROTECT.finditer(text):
        prot.update(range(*m.span()))
    for m in re.finditer(r"^[ \t]*([0-9]+)(?=[.)])", text, re.M):
        prot.update(range(*m.span(1)))
    return prot


def _replace_pass(text: str, profile: str, max_sentence: int):
    """AUTOFIX の規則の置換を 1 回当てる。(新しい文字列, 記録) を返す。"""
    ctx, items = _collect(text, profile, False, max_sentence, None)
    prot = _protected(text)
    cands = []
    for _slot, _start, use, ri, _f, h in items:
        rule = RULES[ri]
        if rule.id not in AUTOFIX or use != "必須" or h.advice:
            continue
        if not isinstance(h.sugg, str) or not h.sugg:
            continue
        before = text[h.start:h.end]
        # 点検しない範囲（空白に置き換えた所）を含む該当は、触らない。
        if before != ctx.clean[h.start:h.end] or "\n" in before:
            continue
        if before in AUTOFIX_SKIP_TEXT.get(rule.id, ()):
            continue
        if any(i in prot for i in range(h.start, h.end)):
            continue
        after = h.sugg
        tail = before[len(before.rstrip("、,")):]  # H10 の「尚、」の読点は、残す
        if tail and not after.endswith(tail):
            after += tail
        if after == before or "\n" in after:
            continue
        cands.append((h.start, h.end, before, after, rule, use))
    cands.sort(key=lambda c: (c[0], c[1], RULE_IDS.index(c[4].id)))
    edits, log, last = [], [], 0
    for a, b, before, after, rule, use in cands:
        if a < last:  # 重なる該当は、次の回に回す
            continue
        edits.append((a, b, after))
        log.append({"line": ctx.locate(a)[0], "before": before, "after": after,
                    "rule": rule.id, "ref": rule.ref, "level": use})
        last = b
    return _apply_edits(text, edits), log


def _apply_edits(text: str, edits: List[Tuple[int, int, str]]) -> str:
    out, pos = [], 0
    for a, b, after in sorted(edits):
        out.append(text[pos:a])
        out.append(after)
        pos = b
    out.append(text[pos:])
    return "".join(out)


_RE_ALNUM_TOKEN = re.compile(
    r"[0-9０-９A-Za-zＡ-Ｚａ-ｚ]+(?:[.,\-/:][0-9０-９A-Za-zＡ-Ｚａ-ｚ]+)*")


def _unify_pass(text: str, profile: str, max_sentence: int):
    """混在している P1・N6・N8 を、そろえる。P1 は多い方へ（同数は「、」）。N6・N8 は、
    全角→半角だけ（全角が半角以下のとき）。混在でない形（全角 1 桁・半角 2 桁以上、全角の
    大文字だけの略語）は、触らない。直した後、英数字の一まとまりに両方の字幅が残るときは、
    その範囲の全角を半角にする。"""
    ctx = Ctx(text, profile, False, max_sentence, None)
    by_id = {r.id: r for r in RULES}
    edits_map: Dict[int, Tuple[str, str]] = {}  # 位置 → (直した字, 規則 ID)

    def add(rid: str, poss: List[int], conv: Callable[[str], str]) -> None:
        for p in poss:
            if p not in edits_map:
                edits_map[p] = (conv(text[p]), rid)

    def enabled(rid: str) -> bool:
        return by_id[rid].severity_for(profile) is not None

    to_half = lambda c: chr(ord(c) - 0xFEE0)
    prot = _protected(text)

    if enabled("P1"):
        touten, comma = _p1_lists(ctx)
        if touten and comma:
            if len(comma) <= len(touten):
                add("P1", [p for p in comma if p not in prot], lambda c: "、")
            else:
                add("P1", [p for p in touten if p not in prot], lambda c: "，")
    active = False
    for rid, lists, mixed in (("N6", _digit_lists, _digit_mixed), ("N8", _alpha_lists, _alpha_mixed)):
        if not enabled(rid):
            continue
        half, full = lists(ctx)
        if mixed(ctx, half, full) and len(full) <= len(half):
            add(rid, [p for p in full if p not in prot], to_half)
            active = True
    if active:
        clean2 = list(ctx.clean)
        for p, (c, _rid) in edits_map.items():
            clean2[p] = c
        for m in _RE_ALNUM_TOKEN.finditer("".join(clean2)):
            seg = m.group(0)
            if not (re.search("[0-9A-Za-z]", seg) and re.search("[０-９Ａ-Ｚａ-ｚ]", seg)):
                continue
            for p in range(m.start(), m.end()):
                ch = clean2[p]
                if re.match("[０-９Ａ-Ｚａ-ｚ]", ch) and p not in prot and p not in edits_map:
                    edits_map[p] = (to_half(ch), "N6" if ch in "０１２３４５６７８９" else "N8")
    log = []
    for p, (after, rid) in edits_map.items():
        log.append({"line": ctx.locate(p)[0], "before": text[p], "after": after,
                    "rule": rid, "ref": by_id[rid].ref, "level": "推奨"})  # 統一の区分は、推奨
    log.sort(key=lambda e: e["line"])
    return _apply_edits(text, [(p, p + 1, a) for p, (a, _r) in edits_map.items()]), log


def fix_text(src: str, profile: str = "standard", max_sentence: int = 60):
    """AUTOFIX の規則と、混在の統一だけを当てた全文と、当てた変更の記録を返す。

    記録は [{line, before, after, rule, ref, level}]。行の数と並びは、変えない。
    変更がなくなるまで繰り返す（重なる該当や、置換で生じた混在があっても、冪等になる）。
    改行は、「\\n」にそろえて処理する（CRLF の戻しは、main が行う）。"""
    if profile not in PROFILES:
        raise ValueError("profile は %s のどれか" % "/".join(PROFILES))
    text = src.replace("\r\n", "\n").replace("\r", "\n")
    log: List[dict] = []
    for _ in range(_MAX_FIX_PASSES):
        text, l1 = _replace_pass(text, profile, max_sentence)
        text, l2 = _unify_pass(text, profile, max_sentence)
        if not l1 and not l2:
            break
        log.extend(l1 + l2)
    log.sort(key=lambda e: e["line"])
    return text, log


# 敬語の回数（文書全体。「 」の中と、外国語の行を除く）。「いたします」「おります」を直すのは、3 回以上のとき。
_KEIGO_WORDS = (
    ("いたします（活用形を含む）", re.compile(r"(?:いたし|致し)(?=ま[すしせ])")),
    ("おります（活用形を含む）", re.compile(r"(?<=[てでがはもに])おり(?=ま[すしせ])")),
    ("ございます（活用形を含む）", re.compile(r"ございま[すしせ]")),
    ("（さ）せていただく（活用形を含む）", re.compile(r"(?<=[さわかがまらたなば])せていただ[きくけこい]")),
)


def keigo_stats(src: str) -> List[dict]:
    """敬語の語ごとに、文書全体での回数と、行を返す。[{word, count, lines, over}]。
    over は、3 回以上（多用。直す対象）か。"""
    ctx = Ctx(src, "standard", False, 60, None)
    out = []
    for name, rx in _KEIGO_WORDS:
        poss = [m.start() for m in rx.finditer(ctx.clean)
                if m.start() not in ctx.quoted and m.start() not in ctx.foreign]
        out.append({"word": name, "count": len(poss), "lines": ctx.lines_of(poss),
                    "over": len(poss) >= 3})
    return out



def summarize(findings: List[Finding]) -> Dict[str, int]:
    s = {k: 0 for k in SEVERITIES}
    for f in findings:
        s[f.severity] += 1
    return s


def format_text(findings: List[Finding], kind: str = "normal", kind_words: Optional[List[str]] = None) -> str:
    lines = []
    if kind == "speech":
        lines.append("文書の種類: 発言の記録（%s）。用語・敬語・文体・文の長さの指摘は、判断にした"
                     % "、".join(kind_words or []))
    lines += [f.to_text() for f in findings]
    s = summarize(findings)
    lines.append("合計: 必須 %d 件・推奨 %d 件・判断 %d 件" % (s["必須"], s["推奨"], s["判断"]))
    return "\n".join(lines)


def format_json(findings: List[Finding], profile: str, kind: str = "normal",
                kind_words: Optional[List[str]] = None) -> str:
    return json.dumps({"profile": profile, "kind": kind, "kind_words": kind_words or [],
                       "findings": [f.to_json() for f in findings],
                       "summary": summarize(findings)}, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# 変更の記録（--changes 元 後）
# ---------------------------------------------------------------------------

def split_eol(src: str) -> Tuple[str, List[str]]:
    """改行を「\\n」にそろえた文字列と、行ごとの改行（行の数 - 1 個。最後の行の後は、あれば含む）。"""
    parts = re.split(r"(\r\n|\r|\n)", src)
    return "\n".join(parts[0::2]), parts[1::2]


def join_eol(text: str, eols: List[str]) -> str:
    """split_eol の逆。行の数が同じなら、変更のない行は、元と同じ改行になる。"""
    lines = text.split("\n")
    return "".join(l + (eols[i] if i < len(eols) else "") for i, l in enumerate(lines))


def changes_between(before: str, after: str, log: Optional[List[dict]] = None) -> List[dict]:
    """行ごとの、字の差分の最小の範囲を、変更の記録にする。行の数が違えば ValueError。

    前後の同じ字は含めない。字を足しただけ・削っただけの所は、直前の 1 字を付ける（行頭なら直後）。
    log（--fix-log）に、（行・変更前・変更後）が一致する項目があれば、規則・項番・区分を引き継ぐ。"""
    a_lines = before.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    b_lines = after.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(a_lines) != len(b_lines):
        raise ValueError("行の数が違う（元 %d 行、後 %d 行）" % (len(a_lines), len(b_lines)))
    import difflib
    pool = list(log or [])
    used = [False] * len(pool)
    out: List[dict] = []
    for n, (x, y) in enumerate(zip(a_lines, b_lines), 1):
        if x == y:
            continue
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
            if tag == "equal":
                continue
            if i1 == i2 or j1 == j2:  # 足しただけ・削っただけ
                if i1 > 0:
                    i1 -= 1
                    j1 -= 1
                else:
                    i2 = min(len(x), i2 + 1)
                    j2 = min(len(y), j2 + 1)
            bf, af = x[i1:i2], y[j1:j2]
            meta = None
            for k, e in enumerate(pool):  # 完全に一致するもの（未使用を先に）
                if e.get("line") == n and e.get("before") == bf and e.get("after") == af and not used[k]:
                    used[k] = True
                    meta = e
                    break
            if meta is None:
                for e in pool:  # 記録の語句の一部に当たるもの（「尚、」→「なお、」の読点など）
                    if e.get("line") == n and bf and bf in e.get("before", "") \
                            and af in e.get("after", ""):
                        meta = e
                        break
            out.append({"line": n, "before": bf, "after": af,
                        "rule": meta.get("rule") if meta else None,
                        "ref": meta.get("ref") if meta else None,
                        "level": meta.get("level") if meta else None})
    return out


def _use_utf8_streams() -> None:
    """Windows の既定の文字コード（cp932 など）で、出力・入力が崩れないように、UTF-8 にする。"""
    for s in (sys.stdout, sys.stderr, sys.stdin):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: Optional[List[str]] = None) -> int:
    _use_utf8_streams()
    ap = argparse.ArgumentParser(
        description="公用文の点検（機械で確かめられる規則だけ。出力は候補で、採否は読む人が決める）")
    ap.add_argument("file", metavar="FILE", nargs="?", help="点検する文書。「-」で標準入力")
    ap.add_argument("--profile", choices=PROFILES, default="standard",
                    help="strict=原則型、standard=標準、plain=読みやすさ型（既定: standard）")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--no-kanji", action="store_true", help="表外漢字の点検（K 系）を止める")
    ap.add_argument("--max-sentence", type=int, default=60, metavar="N",
                    help="文の長さの目安（既定: 60）")
    ap.add_argument("--kind", choices=("auto", "normal", "speech"), default="auto",
                    help="speech=発言の記録（会見録・議事録など。用語・敬語・文体・文の長さを判断にする）。"
                         "既定: auto（標題の語などで決める）")
    ap.add_argument("--fix", metavar="OUT",
                    help="自動で直す規則（AUTOFIX）と混在の統一だけを当てた全文を OUT に書く。"
                         "標準出力は、直した後に残った指摘")
    ap.add_argument("--fix-log", metavar="LOG",
                    help="--fix で当てた変更を、JSON で LOG に書く（--fix と一緒に使う）。"
                         "--changes と使うときは、LOG を読んで、規則・項番・区分を引き継ぐ")
    ap.add_argument("--stats", action="store_true",
                    help="敬語（いたします・おります・ございます・（さ）せていただく）の回数を、文書全体で数えて出す。"
                         "「 」の中は数えない。3 回以上が多用（他の点検はしない）")
    ap.add_argument("--changes", nargs=2, metavar=("元", "後"),
                    help="元と後の差分を、行ごとの変更の記録にして出す（行の数が違えばエラー）")
    args = ap.parse_args(argv)

    if args.changes:
        try:
            with open(args.changes[0], "rb") as f:
                a = f.read().decode("utf-8-sig")
            with open(args.changes[1], "rb") as f:
                b = f.read().decode("utf-8-sig")
            log = None
            if args.fix_log:
                with open(args.fix_log, encoding="utf-8") as f:
                    log = json.load(f)
            ch = changes_between(a, b, log)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            print("変更の記録を作れません: %s" % e, file=sys.stderr)
            return 2
        if args.format == "json":
            sys.stdout.write(json.dumps({"count": len(ch), "changes": ch},
                                        ensure_ascii=False, indent=2) + "\n")
        else:
            for c in ch:
                sys.stdout.write("%d 「%s」 → 「%s」 [%s %s %s]\n" % (
                    c["line"], c["before"], c["after"], c["rule"] or "手", c["ref"] or "",
                    c["level"] or ""))
            sys.stdout.write("合計: %d 件\n" % len(ch))
        return 0

    if args.file is None:
        ap.error("FILE（又は --changes 元 後）が要る")
    if args.fix_log and not args.fix:
        ap.error("--fix-log は、--fix 又は --changes と一緒に使う")
    if args.fix and args.file != "-" and os.path.exists(args.fix) \
            and os.path.exists(args.file) and os.path.samefile(args.fix, args.file):
        ap.error("--fix の出力先が、入力と同じファイル。入力は書き換えない")

    try:
        if args.file == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(args.file, "rb") as f:
                data = f.read()
        src = data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        print("入力を読めません: %s" % e, file=sys.stderr)
        return 2

    if args.stats:
        st = keigo_stats(src)
        if args.format == "json":
            sys.stdout.write(json.dumps({"keigo": st}, ensure_ascii=False, indent=2) + "\n")
        else:
            for e in st:
                sys.stdout.write("%s: %d 回%s 行: %s\n" % (
                    e["word"], e["count"], "（多用）" if e["over"] else "",
                    _fmt_lines(e["lines"]) if e["lines"] else "-"))
        return 0

    joyo = None
    if not args.no_kanji:
        try:
            joyo = load_joyo()
        except OSError as e:
            print("警告: joyo.txt を読めないため、K 系の点検を止めます: %s" % e, file=sys.stderr)
    if args.fix:
        norm, eols = split_eol(src)  # 改行は、行ごとに覚えて、戻す
        fixed, log = fix_text(norm, args.profile, max_sentence=args.max_sentence)
        try:
            with open(args.fix, "w", encoding="utf-8", newline="") as f:
                f.write(join_eol(fixed, eols))
            if args.fix_log:
                with open(args.fix_log, "w", encoding="utf-8") as f:
                    json.dump(log, f, ensure_ascii=False, indent=2)
                    f.write("\n")
        except OSError as e:
            print("書き出せません: %s" % e, file=sys.stderr)
            return 2
        src = fixed
    if args.kind == "auto":
        kind, words = detect_kind(src)
    else:
        kind, words = args.kind, ["--kind で指定"]
    findings = lint_text(src, args.profile, kanji=not args.no_kanji,
                         max_sentence=args.max_sentence, joyo=joyo, kind=kind)
    out = (format_json(findings, args.profile, kind, words) if args.format == "json"
           else format_text(findings, kind, words))
    sys.stdout.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
