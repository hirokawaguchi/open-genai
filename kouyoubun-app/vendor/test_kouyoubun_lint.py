# -*- coding: utf-8 -*-
"""kouyoubun_lint.py のテスト。

入力は、全て、このファイルの中に書いた合成の文。外のファイル・実データは読まない
（読むのは、常用漢字の一覧 joyo.txt と、CLI の試験で作る一時ファイルだけ）。
規則ごとに、「当たる例」と「当たらない例」を書く。

    cd scripts && python3 -m pytest -q test_kouyoubun_lint.py
"""
import json
import os
import re
import subprocess
import sys

import pytest

import kouyoubun_lint as L

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "kouyoubun_lint.py")


def run(text, profile="standard", **kw):
    return L.lint_text(text, profile, **kw)


def ids(text, profile="standard", **kw):
    return [f.rule for f in run(text, profile, **kw)]


def hit(text, rule, profile="standard", **kw):
    return rule in ids(text, profile, **kw)


def get(text, rule, profile="standard", **kw):
    return [f for f in run(text, profile, **kw) if f.rule == rule]


def sev(text, rule, profile="standard", **kw):
    fs = get(text, rule, profile, **kw)
    assert fs, "%s が出ていない: %r" % (rule, text)
    return fs[0].severity


# ---------------------------------------------------------------------------
# 規則の表そのもの
# ---------------------------------------------------------------------------

def test_規則の表は1規則1項目():
    all_ids = [r.id for r in L.RULES]
    assert len(all_ids) == len(set(all_ids))
    for r in L.RULES:
        assert r.sev in L.SEVERITIES
        assert len(r.prof) == 3
        assert r.ref
        assert (r.kind == "re") == (r.pattern is not None)


def test_仕様の規則IDが全てある():
    want = ("K1 K2 H1 H2 H3 H4 H5 H6 H7 H8 H9 H10 H11 H12 H13 H14 H15 H16 H17 H18 H19 H20 H21 "
            "H22 H23 H24 H25 H26 H27 O1 K3 N1 N2 N3 N4 N5 N6 N7 N8 P1 P2 P3 P4 P5 P6 P7 P8 P9 G1 G2 "
            "Y1 Y2 Y3 Y4 Y5 Y6 Y7 Y8 Y9 Y10 Y11 Y12 Y13 Y14 Y15 Y16 Y17 S1 S1b S2 S3 S4 S5 S6 S7").split()
    assert sorted(want) == sorted(L.RULE_IDS)


def test_常用漢字の一覧は2136字():
    assert len(L.load_joyo()) == 2136


# ---------------------------------------------------------------------------
# K
# ---------------------------------------------------------------------------

def test_K1_当たる_直し案に改ざん():
    fs = get("改竄を防ぐ。", "K1")
    assert len(fs) == 1
    assert fs[0].text == "改竄"  # 辞書の語（表のエ）は、語ごとに、必須で、直し案は一つ
    assert fs[0].suggestion == "改ざん"
    assert fs[0].severity == "必須" and fs[0].fixable


def test_K1_当たらない():
    assert not hit("改善を図る。", "K1")


def test_K1_同じ字は1件にまとめ_出現行を列挙():
    fs = get("改竄を防ぐ。\n\n改竄は許さない。", "K1")
    assert len(fs) == 1
    assert "1" in fs[0].note and "3" in fs[0].note
    assert fs[0].line == 1


def test_K1_辞書にない語は固有名詞の助言():
    fs = get("鱒を釣る。", "K1")
    assert fs and "固有名詞" in fs[0].suggestion


def test_K1_Hで拾う語は二重に出さない():
    assert not hit("殆ど終わった。", "K1")
    assert hit("殆ど終わった。", "H20")


def test_K1_踊り字と〇は対象外():
    assert not hit("人々が二〇二四年に集まる。", "K1")


def test_K1_no_kanjiで止まる():
    assert not hit("改竄を防ぐ。", "K1", kanji=False)


def test_K2_当たる_strictだけ():
    assert hit("予算を填める。", "K2", "strict")
    assert not hit("予算を填める。", "K2", "standard")
    assert not hit("予算を填める。", "K2", "plain")
    f = get("予算を填める。", "K2", "strict")[0]
    assert f.suggestion == "塡" and "表示できない" in f.note
    assert f.severity == "判断"


def test_K2_K1では出さない():
    assert not hit("予算を填める。", "K1", "strict")


def test_K2_当たらない():
    assert not hit("予算を塡める。", "K2", "strict")


# ---------------------------------------------------------------------------
# H
# ---------------------------------------------------------------------------

def test_H1():
    assert hit("提出して下さい。", "H1")
    assert hit("御確認下さい。", "H1")
    assert not hit("贈物を下さる。", "H1")
    assert not hit("提出してください。", "H1")


def test_H2():
    assert hit("御確認して頂く。", "H2")
    assert not hit("賞状を頂く。", "H2")


def test_H3():
    assert hit("見て欲しい。", "H3")
    assert not hit("資格が欲しい。", "H3")


def test_H4():
    assert hit("提出して良い。", "H4")
    assert hit("見ても良い。", "H4")
    assert not hit("声が良い。", "H4")


def test_H5():
    assert hit("調べて行く。", "H5")
    assert hit("やって来た。", "H5")
    assert not hit("街へ行く。", "H5")
    assert sev("調べて行く。", "H5") == "判断"


def test_H6():
    assert hit("利用が出来る。", "H6")
    assert not hit("出来事を記す。", "H6")
    assert not hit("出来高を数える。", "H6")
    assert not hit("出来上がりを待つ。", "H6")


def test_H7():
    assert hit("会場に居る。", "H7")
    assert hit("待って居ます。", "H7")
    assert not hit("居住地を示す。", "H7")
    assert not hit("居場所を示す。", "H7")


def test_H8():
    assert hit("委員と成る。", "H8")
    assert not hit("三者から成る。", "H8")
    assert not hit("議論が成り立つ。", "H8")


def test_H9():
    assert hit("問題が無い。", "H9")
    assert hit("方法が有る。", "H9")
    assert hit("所在が在る。", "H9")
    assert not hit("有無を確かめる。", "H9")


def test_H10():
    assert hit("従って、延期する。", "H10")
    assert hit("更に、検討する。", "H10")
    assert hit("又、報告する。", "H10")
    assert hit("確認した。但し、例外がある。", "H10")
    assert not hit("規則に従って処理する。", "H10")
    assert not hit("更に検討を進める。", "H10")
    assert not hit("甲及び乙が協議する。", "H10")
    f = get("更に、検討する。", "H10")[0]
    assert f.suggestion == "さらに" and f.text == "更に"


def test_H11():
    assert hit("この事を伝える。", "H11")
    assert not hit("事は重大である。", "H11")


def test_H12():
    assert hit("終わった時は連絡する。", "H12")
    assert not hit("時は金なり。", "H12")


def test_H13():
    assert hit("見た所で分からない。", "H13")
    assert not hit("所在を確かめる。", "H13")


def test_H14():
    assert hit("確認の為に集まる。", "H14")
    assert not hit("為替を確かめる。", "H14")


def test_H15():
    assert hit("通知の通り実施する。", "H15")
    assert hit("説明した通りである。", "H15")
    assert not hit("大通りに面する。", "H15")
    assert not hit("表通りを歩く。", "H15")
    assert not hit("あの通りを歩く。", "H15")


def test_H16():
    assert hit("できない訳ではない。", "H16")
    assert not hit("通訳を頼む。", "H16")


def test_H17():
    assert hit("次の様に進める。", "H17")
    assert hit("見える様な形にする。", "H17")
    assert not hit("同様に扱う。", "H17")


def test_H18():
    assert hit("これ程である。", "H18")
    assert not hit("程度を示す。", "H18")
    assert sev("これ程である。", "H18") == "推奨"


def test_H19():
    assert hit("実施すると共に、報告する。", "H19")
    assert not hit("彼と共に行く。", "H19")


def test_H20():
    assert hit("色々な方法がある。", "H20")
    assert hit("予め知らせる。", "H20")
    assert hit("暫く待つ。", "H20")
    assert not hit("是非参加してください。", "H20")
    assert not hit("いろいろな方法がある。", "H20")
    assert sev("思惑がある。", "H20") == "判断"
    assert sev("色々ある。", "H20") == "必須"


def test_H21():
    assert hit("遅れる虞がある。", "H21")
    assert hit("確認し且つ報告する。", "H21")
    assert hit("法令に因り決める。", "H21")
    assert not hit("その他、必要な事項を定める。", "H21")
    assert sev("遅れる虞がある。", "H21") == "必須"
    assert sev("これの他に例がある。", "H21") == "判断"


def test_H22_standardで出てplainでは出ない():
    assert hit("Ａおよび Ｂ", "H22", "standard")
    assert hit("Ａおよび Ｂ", "H22", "strict")
    assert not hit("Ａおよび Ｂ", "H22", "plain")
    assert not hit("Ａ及び Ｂ", "H22", "standard")


def test_H23():
    assert hit("すでに終わった。", "H23")
    assert hit("確認した。つねに注意する。", "H23")   # 語頭（句点の後）
    assert not hit("既に終わった。", "H23")
    assert not hit("すでに終わった。", "H23", "plain")
    assert not hit("あまり多くない。", "H23")


def test_H24_strictだけ():
    assert hit("ご確認ください。", "H24", "strict")
    assert not hit("ご確認ください。", "H24", "standard")
    assert not hit("ご覧ください。", "H24", "strict")


def test_H25():
    assert hit("可成り進んだ。", "H25")
    assert hit("矢張り同じだ。", "H25")
    assert not hit("かなり進んだ。", "H25")


# ---------------------------------------------------------------------------
# N
# ---------------------------------------------------------------------------

def test_N1():
    assert hit("3ヶ月かかる。", "N1")
    assert hit("３カ所で行う。", "N1")
    assert not hit("3か月かかる。", "N1")
    assert get("3ヶ月かかる。", "N1")[0].suggestion == "3か月"
    assert get("３カ所で行う。", "N1")[0].suggestion == "３か所"


def test_N2_standardで必須_plainで判断():
    assert hit("三か月かかる。", "N2")
    assert sev("三か月かかる。", "N2", "standard") == "必須"
    assert sev("三か月かかる。", "N2", "strict") == "必須"
    assert sev("三か月かかる。", "N2", "plain") == "判断"
    assert not hit("三箇月かかる。", "N2")
    assert get("三か月かかる。", "N2")[0].suggestion == "三箇月"


def test_N3():
    assert hit("12000円を支払う。", "N3")
    assert get("12000円を支払う。", "N3")[0].suggestion == "12,000"
    assert not hit("2024年に行う。", "N3")
    assert not hit("12,000円を支払う。", "N3")
    assert not hit("1億2644万人が住む。", "N3")
    assert not hit("〒1008959 東京都", "N3")
    assert not hit("第1234号を示す。", "N3")
    assert not hit("0.1234人を示す。", "N3")
    assert hit("２０００人が集まる。", "N3")


def test_N4():
    assert hit("5千円を支払う。", "N4")
    assert get("5千円を支払う。", "N4")[0].suggestion == "5,000"
    assert not hit("5,000円を支払う。", "N4")


def test_N5_standardは必須_plainは判断():
    assert hit("2つの方法がある。", "N5")
    assert sev("2つの方法がある。", "N5", "standard") == "必須"
    assert sev("2つの方法がある。", "N5", "plain") == "判断"
    assert not hit("一つの方法がある。", "N5")
    assert not hit("12つの方法がある。", "N5")


def test_N6_半角と全角の混在():
    fs = get("定員は10人、予備は２人。", "N6")
    fs = get("定員は10人、予備は２人。", "N6")
    assert len(fs) == 0  # 全角は 1 桁だけ・半角は 2 桁以上は、使い分けがそろっている
    fs = get("定員は10人、予備は2人、あと３人。", "N6")
    assert len(fs) == 1 and fs[0].severity == "推奨"
    assert not hit("定員は10人、予備は2人。", "N6")
    assert not hit("定員は１０人、予備は２人。", "N6")


def test_N7():
    assert hit("二〇二四年四月一日に開催する。", "N7")
    assert not hit("2024年4月1日に開催する。", "N7")
    assert not hit("二〇二四年に開催する。", "N7")


# ---------------------------------------------------------------------------
# P
# ---------------------------------------------------------------------------

def test_P1():
    fs = get("まず確認し、次に報告し，最後に提出する。", "P1")
    assert len(fs) == 1 and fs[0].severity == "必須"
    assert not hit("まず確認し、次に報告し、最後に提出する。", "P1")
    assert not hit("1,000 円，Ａ,Ｂ", "P1")


def test_P2():
    assert hit("確認した．次に進む。", "P2")
    assert hit("確認した.\n次に進む。", "P2")
    assert not hit("確認した。", "P2")
    assert not hit("README.md を読む。", "P2")


def test_P3():
    assert hit("予定している（日程は未定である）。", "P3")
    assert not hit("予定している（日程は未定である。）。", "P3")
    assert not hit("国立科学博物館（上野）に行く。", "P3")
    assert not hit("予定している（日程は未定である）。", "P3", "plain")


def test_P4():
    assert sev("開催！", "P4", "strict") == "必須"
    assert sev("開催！", "P4", "standard") == "判断"
    assert not hit("開催！", "P4", "plain")
    assert not hit("開催します。", "P4", "strict")


def test_P5():
    assert hit("開催！次回は未定。", "P5", "standard")
    assert hit("開催！次回は未定。", "P5", "plain")
    assert not hit("開催！次回は未定。", "P5", "strict")
    assert not hit("開催！ 次回は未定。", "P5")
    assert not hit("開催！」と述べた。", "P5")


def test_P6():
    assert hit("『報告書』を示す。", "P6", "standard")
    assert not hit("「『報告書』を示す」と述べた。", "P6", "standard")
    assert not hit("『報告書』を示す。", "P6", "plain")


def test_P7():
    assert hit("こゝに示す。", "P7")
    assert not hit("人々が集まる。", "P7")


def test_P8():
    assert hit("ﾃｽﾄを行う。", "P8")
    assert get("ﾃｽﾄを行う。", "P8")[0].suggestion == "テスト"
    assert hit("㈱東京商事", "P8")
    assert not hit("テストを行う。", "P8")


def test_P9_1件にまとめる():
    fs = get("①を確認し、②を実施する。", "P9")
    assert len(fs) == 1 and fs[0].severity == "判断"
    assert not hit("①を確認する。", "P9", "plain")
    assert not hit("1 を確認する。", "P9")


# ---------------------------------------------------------------------------
# G
# ---------------------------------------------------------------------------

def test_G1():
    assert hit("コンピュータを使う。", "G1")
    assert hit("ユーザが操作する。", "G1")
    assert not hit("コンピューターを使う。", "G1")
    assert not hit("モニタリングを続ける。", "G1")
    assert not hit("ユーザビリティを高める。", "G1")
    assert get("コンピュータを使う。", "G1")[0].suggestion == "コンピューター"


def test_G2():
    assert hit("ヴァイオリンを弾く。", "G2")
    assert not hit("バイオリンを弾く。", "G2")


# ---------------------------------------------------------------------------
# Y
# ---------------------------------------------------------------------------

def test_Y1():
    assert hit("4月1日より開始する。", "Y1")
    assert hit("部長より説明がある。", "Y1")
    assert not hit("東京より京都の方が寒い。", "Y1")
    assert get("4月1日より開始する。", "Y1")[0].severity == "推奨"


def test_Y2():
    assert hit("幾つか指摘する。", "Y2")
    assert hit("早めに提出する。", "Y2")
    assert not hit("3 点指摘する。", "Y2")


def test_Y3():
    assert hit("会議や研修などを行い、資料等を配る。", "Y3")
    assert hit("会議などなどを行う。", "Y3")
    assert not hit("会議などを行う。", "Y3")
    assert not hit("平等に扱う。", "Y3")


def test_Y4():
    assert hit("各都道府県ごとに集計する。", "Y4")
    assert hit("約20名くらいが参加する。", "Y4")
    assert hit("第1日目に行う。", "Y4")
    assert hit("違和感を感じる。", "Y4")
    assert hit("諸先生方に伝える。", "Y4")
    assert not hit("都道府県ごとに集計する。", "Y4")
    assert not hit("約20名が参加する。", "Y4")
    assert not hit("約束をするほどのことではない。", "Y4")
    assert "各都道府県で、都道府県ごとに" in get("各都道府県ごとに集計する。", "Y4")[0].suggestion


def test_Y5():
    assert hit("従来から行っている。", "Y5")
    assert hit("まず最初に確認する。", "Y5")
    assert sev("従来から行っている。", "Y5") == "判断"
    assert not hit("従来の方法を使う。", "Y5")


def test_Y6():
    assert hit("利用することができる。", "Y6")
    assert not hit("利用できる。", "Y6")


def test_Y7():
    assert hit("調査を実施した。", "Y7")
    assert not hit("調査した。", "Y7")
    assert not hit("実施計画を示す。", "Y7")


def test_Y8():
    assert hit("反対しないわけではない。", "Y8")
    assert not hit("反対しない。", "Y8")


def test_Y9_strictでは出ない():
    assert hit("お待ちしております。ご案内でございます。", "Y9", "standard")
    assert hit("ご案内でございます。", "Y9", "plain")
    assert not hit("ご案内でございます。", "Y9", "strict")
    assert not hit("ご案内です。", "Y9", "standard")


def test_Y10():
    assert hit("私が申します。", "Y10", "standard")
    assert not hit("私が申します。", "Y10", "strict")
    assert not hit("私が話します。", "Y10", "standard")


def test_Y11():
    assert hit("検討するべきである。", "Y11")
    assert hit("実現すべく努める。", "Y11")
    assert hit("対応すべき。", "Y11")
    assert hit("努めるべし。", "Y11")
    assert not hit("なるべく早く返す。", "Y11")
    assert not hit("検討すべきである。", "Y11")
    assert sev("対応すべき。", "Y11") == "必須"


def test_Y12():
    assert hit("以下のごとく定める。", "Y12")
    assert hit("進まんとする。", "Y12")
    assert hit("大いなる進歩を遂げた。", "Y12")
    assert not hit("以下のように定める。", "Y12")


def test_Y13_型で区分が変わる():
    t = "喫緊の課題に対応する。"
    assert not hit(t, "Y13", "strict")
    assert sev(t, "Y13", "standard") == "判断"
    assert sev(t, "Y13", "plain") == "推奨"
    assert not hit("緊急の課題に対応する。", "Y13", "plain")
    assert not hit("全てが消滅する。", "Y13", "plain")


def test_Y14():
    assert hit("女医に相談する。", "Y14")
    assert not hit("医師に相談する。", "Y14")


# ---------------------------------------------------------------------------
# S
# ---------------------------------------------------------------------------

def test_S1_61字以上():
    s61 = "あ" * 60 + "い。"   # 本文 61 字
    s60 = "あ" * 60 + "。"     # 本文 60 字
    assert hit(s61, "S1")
    assert not hit(s60, "S1")
    assert not hit("# " + "あ" * 80, "S1")
    assert not hit("- " + "あ" * 80, "S1")
    assert not hit("| " + "あ" * 80 + " |", "S1")


def test_S1_max_sentenceで変わる():
    t = "あ" * 30 + "。"
    assert not hit(t, "S1")
    assert hit(t, "S1", max_sentence=20)


def test_S1b_100字超で推奨が残る():
    t = "あ" * 101 + "。"
    assert hit(t, "S1b")
    assert not hit(t, "S1")  # 同じ位置では、区分の重い方（推奨）を残す
    assert get(t, "S1b")[0].severity == "推奨"


def test_S1_括弧内の句点で切らない():
    t = "あ" * 30 + "（" + "い" * 20 + "。" + "う" * 20 + "）。"
    assert hit(t, "S1")


def test_S2():
    assert hit("確認したが、問題はなかったが、報告する。", "S2")
    assert not hit("確認したが、報告する。", "S2")


def test_S3():
    assert hit("会議の資料の作成の担当を決める。", "S3")
    assert not hit("会議の資料を作る担当を決める。", "S3")


def test_S4_敬体の文を挙げる():
    t = "報告する。確認しました。検討する。"
    fs = get(t, "S4")
    assert len(fs) == 1
    assert fs[0].text.startswith("確認しました")
    assert fs[0].severity == "必須"
    assert fs[0].col == 6


def test_S4_当たらない():
    assert not hit("報告します。確認しました。検討します。", "S4")
    assert not hit("報告する。「決めます。」と述べた。検討する。", "S4")
    assert not hit("報告する。\n- 確認しました。\n検討する。", "S4")
    assert not hit("報告する。\n確認の結果\n検討する。", "S4")


def test_S5():
    t = "報告する。確認した。検討は必要だ。"
    assert hit(t, "S5", "standard")
    assert not hit(t, "S5", "plain")
    assert not hit("報告します。確認しました。検討は必要だ。", "S5")
    assert not hit("報告する。確認した。検討は必要である。", "S5")


def test_S6():
    assert sev("# 会議について\n", "S6", "standard") == "判断"
    assert sev("# 会議について\n", "S6", "plain") == "推奨"
    assert hit("会議について\n\n本文である。", "S6")
    assert not hit("# 会議の開催について（通知）\n", "S6")
    assert not hit("# 会議の開催通知\n", "S6")


def test_S7():
    assert hit("会議では、予算、人事、組織、広報、研修を議論する。", "S7")
    assert not hit("会議では、予算と人事を議論する。", "S7")


# ---------------------------------------------------------------------------
# 前処理・位置・出力
# ---------------------------------------------------------------------------

def test_前処理_コードブロックは対象外():
    t = "本文である。\n```\n出来る 3ヶ月\n```\n以上である。\n"
    assert not hit(t, "H6")
    assert not hit(t, "N1")
    t2 = "~~~python\n出来る 3ヶ月\n~~~\n"
    assert not hit(t2, "H6")


def test_前処理_引用行は対象外():
    assert not hit("> 利用が出来る。3ヶ月\n", "H6")
    assert not hit("> 利用が出来る。3ヶ月\n", "N1")
    assert hit("> 引用\n利用が出来る。\n", "H6")


def test_前処理_インラインコード_URL_HTMLコメント():
    assert not hit("`出来る` を示す。", "H6")
    assert not hit("参照: https://example.com/a/3ヶ月/b を見る。", "N1")
    assert not hit("連絡先は a.b@example.com である。", "P2")
    assert not hit("<!-- 3ヶ月 -->\n本文である。", "N1")
    assert not hit("<!--\n3ヶ月\n-->\n本文である。", "N1")
    assert not hit("[手引](https://example.com/3ヶ月)を見る。", "N1")
    assert hit("[3ヶ月の手引](https://example.com/a)を見る。", "N1")


def test_前処理_表の区切り行():
    t = "| 項目 | 内容 |\n|---|---|\n| 期間 | 3ヶ月 |\n"
    fs = get(t, "N1")
    assert len(fs) == 1 and fs[0].line == 3


def test_前処理は長さを変えない():
    t = "a `b` https://x.example/ <!-- c -->\n```\nd\n```\n> e\n"
    assert len(L.preprocess(t)) == len(t)
    assert [i for i, c in enumerate(L.preprocess(t)) if c == "\n"] == \
           [i for i, c in enumerate(t) if c == "\n"]


def test_行番号と桁は元の位置():
    t = "```\nコード\n```\n\n見出し\n報告である。利用が出来る。\n"
    f = get(t, "H6")[0]
    assert f.line == 6 and f.col == 10
    assert t.split("\n")[f.line - 1][f.col - 1:f.col + 1] == "出来"


def test_コードの置換後も桁がずれない():
    t = "`code` と `x` のあと、利用が出来る。"
    f = get(t, "H6")[0]
    assert f.line == 1
    assert t[f.col - 1:f.col + 1] == "出来"


def test_入力を書き換えない():
    t = "利用が出来る。\r\n3ヶ月\r\n"
    before = t
    run(t)
    assert t == before


def test_見出し_箇条書_表は文の規則の対象外_表記は対象():
    t = "# 見出し\n- 利用が出来る。確認しました。\n| 出来る |\n"
    assert not hit(t, "S4")
    assert len([f for f in run(t) if f.rule == "H6"]) == 2


def test_出力_JSONとして読める():
    t = "# 報告について\n\n提出して下さい。3ヶ月かかる。\n"
    p = subprocess.run([sys.executable, SCRIPT, "--format", "json", "-"], input=t,
                       capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0
    d = json.loads(p.stdout)
    assert d["profile"] == "standard"
    assert set(d["summary"]) == {"必須", "推奨", "判断"}
    assert sum(d["summary"].values()) == len(d["findings"])
    for f in d["findings"]:
        assert set(f) == {"line", "col", "rule", "severity", "text", "suggestion", "ref", "fixable"}
    assert d["kind"] == "normal"
    h1 = [f for f in d["findings"] if f["rule"] == "H1"][0]
    assert (h1["line"], h1["col"]) == (3, 4)
    assert t.split("\n")[2][h1["col"] - 1:h1["col"] + 3] == "て下さい"


def test_出力_textの形式():
    t = "3ヶ月かかる。\n"
    p = subprocess.run([sys.executable, SCRIPT, "-"], input=t, capture_output=True,
                       text=True, encoding="utf-8")
    lines = p.stdout.strip().split("\n")
    assert lines[0] == "1:1 [必須] N1 「3ヶ月」 → 「3か月」 （Ⅰ-4-ケ）"
    assert re.match(r"合計: 必須 \d+ 件・推奨 \d+ 件・判断 \d+ 件", lines[-1])


def test_出力は行番号順():
    fs = run("利用が出来る。\n3ヶ月かかる。\nコンピュータを使う。\n")
    keys = [(f.line, f.col) for f in fs]
    assert keys == sorted(keys)


def test_CLI_ファイル指定_終了コード(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("利用が出来る。\n", encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--profile", "plain", str(p)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and "H6" in r.stdout
    assert p.read_text(encoding="utf-8") == "利用が出来る。\n"  # 書き換えない
    r = subprocess.run([sys.executable, SCRIPT, str(tmp_path / "なし.md")],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 2
    q = tmp_path / "b.bin"
    q.write_bytes(b"\xff\xfe\x00bad")
    r = subprocess.run([sys.executable, SCRIPT, str(q)], capture_output=True, text=True)
    assert r.returncode == 2


def test_CLI_指摘があっても終了コードは0():
    r = subprocess.run([sys.executable, SCRIPT, "-"], input="3ヶ月。\n", capture_output=True,
                       text=True, encoding="utf-8")
    assert r.returncode == 0


def test_CLI_no_kanjiとmax_sentence():
    t = "改竄を防ぐ。" + "あ" * 30 + "。\n"
    r = subprocess.run([sys.executable, SCRIPT, "--no-kanji", "--max-sentence", "20", "-"],
                       input=t, capture_output=True, text=True, encoding="utf-8")
    assert "K1" not in r.stdout and "S1" in r.stdout


def test_同じ位置では区分の重い方を残す():
    # S1b（推奨）と S1（判断）は、同じ文頭。重い方だけ残る。
    t = "あ" * 101 + "。"
    assert [f.rule for f in run(t) if f.rule in ("S1", "S1b")] == ["S1b"]


def test_区分の件数():
    fs = run("3ヶ月かかる。")
    s = L.summarize(fs)
    assert s["必須"] >= 1 and set(s) == {"必須", "推奨", "判断"}


# --- 点検（Opus）で見付けた誤検出の回帰テスト -----------------------------------

def test_h20_shinchoku_is_not_flagged():
    """「進捗」の「捗」は常用漢字。H20（捗る→はかどる）に当たってはいけない。"""
    assert not hit("作業の進捗は順調です。", "H20")


def test_h20_hakadoru_verb_is_flagged():
    hits = get("作業が捗る。", "H20")
    assert hits and hits[0].suggestion.startswith("はかど")


def test_h20_ouka_is_not_flagged():
    assert not hit("自由を謳歌する。", "H20")


def test_h20_verb_forms_of_hyogai_kanji_are_flagged():
    for s in ("夢が叶う。", "肩を叩く。", "目的を謳う。"):
        assert hit(s, "H20"), s


# --- 自治体文書の試験で見つけた誤検出の回帰試験 -------------------------------

def test_k1_skips_foreign_line():
    t = "这是一个关于福冈县的多语言说明页面，请参考日语页面。\n"
    assert not hit(t, "K1", "plain")


def test_p1_skips_foreign_line():
    t = "这是一个说明页面，请参考日语页面，谢谢。\n参照、お願いします。\n"
    assert not hit(t, "P1", "standard")


def test_s4_ignores_question_lines():
    t = "Ｑ１ 手続きについて知りたい。\n手続きは、窓口で行います。申請書を提出してください。\n"
    assert not hit(t, "S4", "plain")


def test_s4_kudasai_kanji_is_keitai():
    t = "手続きについて教えて下さい。\n窓口で受け付けます。\n"
    assert not hit(t, "S4", "plain")


def test_s3_ignores_non_particle_no():
    assert not hit("その内容の正確性を保証するものではありません。", "S3", "plain")
    assert not hit("介護保険のサービスはどのようなものですか。", "S3", "plain")


def test_s3_still_hits_particles():
    assert hit("本年の当課の取組の中心は、文化の振興である。", "S3", "plain")
    assert hit("子どもの医療の費用の助成を行います。", "S3", "plain")


def test_s4_ignores_wish_questions():
    t = "国民年金の納付状況を知りたい。\n窓口で確認できます。年金事務所でも確認できます。\n"
    assert not hit(t, "S4", "plain")


def test_s4_still_hits_real_mix():
    t = "窓口で確認できます。年金事務所でも確認できます。\n手続は不要である。\n"
    assert hit(t, "S4", "plain")


def test_s4_ignores_ka_questions():
    t = "感染した場合はどうすればいいか。\n保健所に相談してください。療養期間は５日です。\n"
    assert not hit(t, "S4", "plain")
    # 「ですか」「ますか」は、敬体のまま数える
    t2 = "申請はできますか。\n申請は不要である。手続は窓口で行う。\n"
    assert hit(t2, "S4", "plain")


# --- 50 点の実文書の添削で見つけた点の回帰試験 ---------------------------------

def test_maru_bullet_not_counted_for_s4():
    t = "審査の結果を公表します。次のとおりです。\n○Ａ大学は、審査を継続する。\n○Ｂ大学は、採否を決定する。\n"
    assert not hit(t, "S4", "standard")


def test_n8_latin_width_mix():
    assert hit("Ｗｏｒｄ形式とPDF形式があります。\n", "N8", "plain")
    assert not hit("PDF形式とWord形式があります。\n", "N8", "plain")
    assert not hit("ＰＤＦ形式とPDF形式があります。\n", "N8", "plain")  # 全角は頭文字の略語だけ
    assert get("Ｗｏｒｄ形式とPDF形式があります。\n", "N8", "plain")[0].severity == "推奨"


def test_n6_is_recommended():
    assert get("令和８年4月10日まで。\n", "N6", "plain")[0].severity == "推奨"  # 半角に 1 桁がある


def test_h26_toiawase():
    assert hit("お問い合せください。\n", "H26", "plain")
    assert hit("お問合わせはこちら。\n", "H26", "plain")
    assert not hit("お問い合わせください。\n", "H26", "plain")
    assert not hit("問合せ先\n", "H26", "strict")


def test_y6_kanou():
    f = get("選択することが可能です。\n", "Y6", "plain")
    assert f and "できる" in f[0].suggestion


def test_y15_saseteitadaku():
    assert hit("使わせていただきます。\n", "Y15", "plain")
    assert not hit("使わせていただきます。\n", "Y15", "strict")


def test_s4_ignores_exclamations():
    t = "体操の動画を公開しています。ぜひ御覧ください。\n一緒に踊って、県を盛り上げよう！\n"
    assert not hit(t, "S4", "plain")


# ---- 第 1 回の実文書試験（160 点）で見つかった誤検出の回帰試験
def test_p2_item_marker_not_flagged():
    assert not hit("ア．概要を示します。", "P2")
    assert not hit("・イ.説明します。", "P2")
    assert hit("これは誤りです．次へ進みます。", "P2")


def test_n4_unit_hyakuman_not_flagged():
    assert not hit("輸送量は12,345百万トンキロです。", "N4")
    assert not hit("予算は5百万円です。", "N4")
    assert hit("料金は3百円です。", "N4")
    assert hit("会費は2千円です。", "N4")


# ---------------------------------------------------------------------------
# --fix（自動修正）。入力は、全て合成の文
# ---------------------------------------------------------------------------

def fix(text, profile="standard"):
    return L.fix_text(text, profile)


# 規則ごとの置換: (規則 ID, 直す前, 直した後)
FIX_CASES = [
    ("H1", "書類を提出して下さい。\n", "書類を提出してください。\n"),
    ("H1", "お待ち下さい。\n", "お待ちください。\n"),
    ("H2", "確認して頂く。\n", "確認していただく。\n"),
    ("H6", "利用が出来る。\n", "利用ができる。\n"),
    ("H7", "担当者が居る。\n", "担当者がいる。\n"),
    ("H10", "従って、延期する。\n", "したがって、延期する。\n"),
    ("H10", "尚、詳細は別に定める。\n", "なお、詳細は別に定める。\n"),
    ("H14", "周知の為に配布する。\n", "周知のために配布する。\n"),
    ("H17", "次の様に定める。\n", "次のように定める。\n"),
    ("H19", "実施すると共に、報告する。\n", "実施するとともに、報告する。\n"),
    ("H20", "色々な意見がある。\n", "いろいろな意見がある。\n"),
    ("H21", "漏れる虞がある。\n", "漏れるおそれがある。\n"),
    ("H21", "調査し、且つ、報告する。\n", "調査し、かつ、報告する。\n"),
    ("H22", "報告および連絡。\n", "報告及び連絡。\n"),
    ("H25", "可成り遅れた。\n", "かなり遅れた。\n"),
    ("N1", "期間は3ヶ月とする。\n", "期間は3か月とする。\n"),
    ("N1", "会場は３カ所ある。\n", "会場は３か所ある。\n"),
    ("N2", "期間は三ヶ月とする。\n", "期間は三箇月とする。\n"),
    ("N3", "費用は12000円とする。\n", "費用は12,000円とする。\n"),
    ("N4", "費用は5千円とする。\n", "費用は5,000円とする。\n"),
    ("N5", "方法は2つある。\n", "方法は二つある。\n"),
    ("P2", "本件は承認された．次に進む。\n", "本件は承認された。次に進む。\n"),
]


@pytest.mark.parametrize("rule,before,after", FIX_CASES)
def test_fix_規則ごとの置換(rule, before, after):
    out, log = fix(before)
    assert out == after
    assert [e["rule"] for e in log] == [rule]
    assert log[0]["level"] == "必須"
    assert log[0]["ref"] == next(r.ref for r in L.RULES if r.id == rule)


def test_fix_規則の一覧は_全て必須_助言でない_明示の定数():
    by_id = {r.id: r for r in L.RULES}
    for rid in L.AUTOFIX:
        r = by_id[rid]
        assert not r.advice, rid
        assert any(r.severity_for(p) == "必須" for p in L.PROFILES), rid
    # 入れないと決めた規則
    for rid in ("K1", "K2", "S1b", "S4", "G1", "Y11", "H4", "H15", "H16", "H26", "P4", "P7"):
        assert rid not in L.AUTOFIX, rid
    for r in L.RULES:
        if r.id[0] in "KSGY":
            assert r.id not in L.AUTOFIX
        if r.sev != "必須" and all(c in "○−" for c in r.prof):
            assert r.id not in L.AUTOFIX, r.id
    assert set(L.AUTOFIX_UNIFY) == {"P1", "N6", "N8"}


def test_fix_直さない語():
    for t in ("法に則って進める。\n", "矢張り遅れた。\n", "如何に対応するか。\n"):
        assert fix(t)[0] == t
    # 判断の区分の規則は、直さない
    for t in ("実際に見て来る。\n", "彼は有無を言わせない。\n", "他にもある。\n", "コンピュータを使う。\n"):
        assert fix(t)[0] == t


def test_fix_型で必須でない規則は_直さない():
    assert fix("報告および連絡。\n", "plain")[0] == "報告および連絡。\n"
    assert fix("会議は三ヶ月ごと。\n", "plain")[0] == "会議は三ヶ月ごと。\n"


def test_fix_冪等():
    src = ("# 案内\n提出して下さい。利用が出来る。尚、費用は12000円、5千円、3ヶ月、２つ。\n"
           "従って、実施すると共に報告する。色々あるが、可成りの数。\n"
           "会場は１２か所、3件、ＡＢＣとabc、、，\n")
    out, log = fix(src)
    assert log
    out2, log2 = fix(out)
    assert log2 == []
    assert out2 == out
    # CLI でも同じ
    # （CLI の冪等は、下の別の試験で確かめる）


def test_fix_冪等_置換で混在が生じる文書():
    # 全角数字の文書で、N3 が半角のコンマ区切りを作る。統一が、また全角にそろえる
    src = "費用は１２０００円、定員は３４５人、期間は１２か月、会場は５か所。\n"
    out, _ = fix(src)
    out2, log2 = fix(out)
    assert log2 == [] and out2 == out
    # 全角が多数なので、統一はしない（全角→半角の向きだけ。半角→全角にはそろえない）


def test_fix_点検しない範囲は触らない():
    src = ("```\n提出して下さい。出来る。3ヶ月。12000円\n```\n"
           "> 引用の中の下さい。出来る\n"
           "コードは `出来る` と `3ヶ月`、URL は https://example.com/出来る/下さい です。\n"
           "<!-- 下さい 出来る -->\n"
           "[参照](https://example.com/下さい)\n")
    out, log = fix(src)
    assert log == []
    assert out == src


def test_fix_点検しない範囲を_またぐ該当は触らない():
    src = "お待ち`コード`下さい。\n"
    assert fix(src)[0] == src


def test_fix_そろっている文書は触らない():
    for src in ("読点は、全て、これです。\n", "数は、１２３と４５６です。\n",
                "Ａｂｃ、ＤＥＦ、ｇｈｉ。\n", "数は 123 と 456。 ABC と abc。\n",
                "読点は，全て，これです。数は１２。\n"):
        out, log = fix(src)
        assert out == src, src
        assert log == []


def test_fix_読点の統一は_多い方へ():
    out, log = fix("一、二、三，四。\n")
    assert out == "一、二、三、四。\n"
    assert [(e["rule"], e["before"], e["after"], e["level"]) for e in log] == \
        [("P1", "，", "、", "推奨")]
    out, log = fix("一，二，三、四。\n")
    assert out == "一，二，三，四。\n"
    assert [(e["before"], e["after"]) for e in log] == [("、", "，")]


def test_fix_同数のときは_読点は____数字は半角_英字は半角():
    assert fix("一、二，三。\n")[0] == "一、二、三。\n"
    assert fix("数は１と2です。\n")[0] == "数は1と2です。\n"
    assert fix("記号はＡｂとcdです。\n")[0] == "記号はAbとcdです。\n"


def test_fix_数字と英字の統一は_半角へだけ():
    out, log = fix("定員は12人、さらに３人、あるいは4人。\n")
    assert out == "定員は12人、さらに3人、あるいは4人。\n"
    assert [e["rule"] for e in log] == ["N6"]
    # 全角が多数: 直さない（指摘は残る）
    src = "定員は１２人、さらに３人、あるいは4人。\n"
    out, log = fix(src)
    assert out == src and log == []
    assert hit(src, "N6")
    # 全角の英字が大文字だけ（頭文字の略語）: 混在としない
    src = "記号はＡとＢとＣとdです。\n"
    out, log = fix(src)
    assert out == src and log == []
    assert not hit(src, "N8")
    # 全角に小文字がある: 混在。半角が多い方へ
    out, log = fix("記号はＡｂとcdとefです。\n")
    assert out == "記号はAbとcdとefです。\n"
    assert [e["rule"] for e in log] == ["N8", "N8"]


def test_fix_全角1桁_半角2桁以上は_使い分けがそろっている():
    for src in ("定員は10人、予備は２人、会場は３か所。\n",
                "令和８年度の定員は120人、予備は３人。\n"):
        out, log = fix(src)
        assert out == src and log == []
        assert not hit(src, "N6")


def test_fix_英数字の一まとまりに_字幅の混在を作らない():
    out, _ = fix("Ａ4判、Ｈ27.12、容量は２６４ＫＢ、図３と4と5。\n")
    assert "A4判" in out and "H27.12" in out and "264KB" in out
    # 混在としない文書では、触らない（頭文字の略語と、半角 2 桁以上）
    src = "Ｈ27.12の資料、ＰＡＺ、ＦＡＸ 03-1234-5678。\n"
    out, log = fix(src)
    assert out == src and log == []
    # 冪等
    out, _ = fix("Ａ4判、Ｈ27.12、容量は２６４ＫＢ、図３と4と5。\n")
    out2, log2 = fix(out)
    assert out2 == out and log2 == []


def test_fix_鉤括弧の中は_触らない_数にも入れない():
    src = "報告は「出来なくなります」と述べた。\n"
    out, log = fix(src)
    assert out == src and log == []
    assert hit(src, "H6")  # 指摘は残る
    # 「 」の中の全角数字・英字・読点は、統一の対象外、数にも入れない
    src = "定員は１２人、予備は１３人。「Ｈ２７，Ａ１」と「ｘ，ｙ」。\n"
    assert fix(src)[0] == src
    assert not hit("会場は10人と20人、「３」。\n", "N6")
    # 閉じていない括弧は、保護しない
    out, _ = fix("「提出して下さい。\n")
    assert out == "「提出してください。\n"
    # Markdown のリンクの表示文字列
    src = "[出来る手引き](https://example.com/a)を見る。\n"
    assert fix(src)[0] == src
    # 入れ子は、外側の対で決める
    src = "「外『出来る』も出来る」と出来る。\n"
    assert fix(src)[0] == "「外『出来る』も出来る」とできる。\n"


def test_fix_番号付き箇条書の番号と_htmlのタグは_全角にしない():
    src = "1. 手順は１２３人、４５６件、７８９台。\n<br>数は1と２と３と４。\n"
    out, _ = fix(src)
    assert out.startswith("1. ")
    assert "<br>" in out
    assert out == src  # 全角が多数なので、そろえない


def test_fix_冪等_新しい統一():
    for src in ("Ａ4判と２６４ＫＢ、図３と4と5と6。\n", "Ｈ２７.１２と10と11と12。\n",
                "「出来る」と出来る。Ａｂとcdと「Ｘｙ」。\n"):
        out, _ = fix(src)
        out2, log2 = fix(out)
        assert out2 == out and log2 == [], src


def test_fix_行数と並びを変えない():
    src = ("# 見出し 下さい\n\n本文は、これ，です。出来る。\n\n- 項目\n- 12000円\n\n"
           "| a | b |\n|---|---|\n| 出来る | 3ヶ月 |\n\n末尾")
    out, log = fix(src)
    assert out.count("\n") == src.count("\n")
    assert len(out.split("\n")) == len(src.split("\n"))
    assert log


def test_fix_記録の件数と差分が合う():
    src = ("第一段落です。提出して下さい。\n\n"
           "費用は12000円、期間は3ヶ月。\n"
           "利用が出来る。尚、確認する。\n")
    out, log = fix(src)
    a, b = src.split("\n"), out.split("\n")
    changed = [i + 1 for i in range(len(a)) if a[i] != b[i]]
    assert sorted(set(e["line"] for e in log)) == changed
    import difflib
    n = 0
    for x, y in zip(a, b):
        n += sum(1 for op in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes()
                 if op[0] != "equal")
    # 「尚、」→「なお、」は、1 件の記録で、差分は 1 か所。同じ語句の連続はない
    assert n == len(log)
    for e in log:
        assert e["before"] in a[e["line"] - 1]
        assert e["after"] in b[e["line"] - 1]
    assert set(log[0]) == {"line", "before", "after", "rule", "ref", "level"}


def test_fix_入力を書き換えない():
    src = "提出して下さい。\n"
    keep = src
    fix(src)
    assert src == keep


def test_fix_残った指摘を_直した後の文書で出す(tmp_path):
    inp = tmp_path / "in.md"
    out = tmp_path / "out.md"
    log = tmp_path / "log.json"
    inp.write_text("# 案内\n\n提出して下さい。改竄を防ぐ。\n3ヶ月ごと。\n", encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--profile", "standard", "--fix", str(out),
                        "--fix-log", str(log), "--format", "json", str(inp)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    rules = [f["rule"] for f in data["findings"]]
    assert "H1" not in rules and "N1" not in rules
    assert "K1" in rules  # 自動では直さない
    fixed = out.read_text(encoding="utf-8")
    assert "してください" in fixed and "3か月" in fixed and "改竄" in fixed
    entries = json.loads(log.read_text(encoding="utf-8"))
    assert sorted(e["rule"] for e in entries) == ["H1", "N1"]
    # 入力は、そのまま
    assert "下さい" in inp.read_text(encoding="utf-8")
    # もう一度かけると、変更は 0 件
    out2 = tmp_path / "out2.md"
    log2 = tmp_path / "log2.json"
    r2 = subprocess.run([sys.executable, SCRIPT, "--fix", str(out2), "--fix-log", str(log2),
                         str(out)], capture_output=True, text=True, encoding="utf-8")
    assert r2.returncode == 0
    assert json.loads(log2.read_text(encoding="utf-8")) == []
    assert out2.read_text(encoding="utf-8") == fixed


def test_fix_cli_text形式と標準入力():
    r = subprocess.run([sys.executable, SCRIPT, "--fix", os.devnull, "-"],
                       input="提出して下さい。\n".encode("utf-8"), capture_output=True)
    assert r.returncode == 0
    assert "H1" not in r.stdout.decode("utf-8")
    assert "合計: 必須 0 件" in r.stdout.decode("utf-8")


def test_fix_cli_crlfは戻す(tmp_path):
    inp = tmp_path / "in.txt"
    out = tmp_path / "out.txt"
    inp.write_bytes("一行目です。\r\n提出して下さい。\r\n".encode("utf-8"))
    subprocess.run([sys.executable, SCRIPT, "--fix", str(out), str(inp)], capture_output=True)
    assert out.read_bytes() == "一行目です。\r\n提出してください。\r\n".encode("utf-8")


def test_fix_cli_引数の誤り(tmp_path):
    inp = tmp_path / "in.txt"
    inp.write_text("本文です。\n", encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--fix-log", str(tmp_path / "l.json"), str(inp)],
                       capture_output=True, text=True)
    assert r.returncode == 2
    r = subprocess.run([sys.executable, SCRIPT, "--fix", str(inp), str(inp)],
                       capture_output=True, text=True)
    assert r.returncode == 2
    assert inp.read_text(encoding="utf-8") == "本文です。\n"


def test_fix_部品を混ぜた文書でも_冪等で行数が変わらない():
    import random
    frag = ["提出して下さい。", "利用が出来る。", "尚、", "従って、", "12000円", "５千円", "３ヶ月",
            "三か月", "２つ", "１２個", "abc", "ＡＢＣ", "、", "，", "．", "。", "\n", "\n\n", "1. ",
            "> 引用 出来る\n", "`出来る`", "http://a/出来る ", "色々", "矢張り", "報告および連絡",
            "虞", "の様に", "ると共に", "の為に", "123", "４５６", "これは本文です。", "本文である。"]
    rnd = random.Random(1)
    for _ in range(300):
        t = "".join(rnd.choice(frag) for _ in range(rnd.randint(3, 25)))
        for prof in L.PROFILES:
            out, _ = fix(t, prof)
            out2, log2 = fix(out, prof)
            assert log2 == [] and out2 == out, (t, prof)
            assert out.count("\n") == t.count("\n")


# ---------------------------------------------------------------------------
# 添削のブレを減らす仕組み・第 2 版（SPEC_bure2 の (c)）。入力は、全て合成の文
# ---------------------------------------------------------------------------

def _cli_fix(tmp_path, data: bytes, profile="standard"):
    inp = tmp_path / "in.txt"
    out = tmp_path / "out.txt"
    inp.write_bytes(data)
    r = subprocess.run([sys.executable, SCRIPT, "--profile", profile, "--fix", str(out), str(inp)],
                       capture_output=True)
    assert r.returncode == 0, r.stderr
    return out.read_bytes()


@pytest.mark.parametrize("name,data", [
    ("crlf", "一行目です。\r\n提出して下さい。\r\n三行目。\r\n"),
    ("lf", "一行目です。\n提出して下さい。\n三行目。\n"),
    ("混在", "一行目です。\r\n提出して下さい。\n三行目。\r\n四行目。\n"),
    ("末尾に改行なし", "一行目です。\r\n提出して下さい。\n末尾"),
])
def test_fix_cli_改行は行ごとに保つ(tmp_path, name, data):
    out = _cli_fix(tmp_path, data.encode("utf-8"))
    want = data.replace("提出して下さい", "提出してください").encode("utf-8")
    assert out == want
    # 変更のない行は、バイト単位で同じ
    a, b = data.encode("utf-8").split(b"\n"), out.split(b"\n")
    assert len(a) == len(b)
    assert [x for x, y in zip(a, b) if x == y] == [x for x in a if "下さい".encode("utf-8") not in x]


def test_split_join_eol():
    for t in ("a\r\nb\nc\r\n", "a", "", "\n\n", "a\rb\r\nc"):
        norm, eols = L.split_eol(t)
        assert "\r" not in norm
        assert L.join_eol(norm, eols) == t


def test_N6_全角1桁_半角2桁以上は混在としない_コンマ付きは1つ():
    assert not hit("令和８年度の定員は120人、予算は1,000万円。\n", "N6")
    assert hit("令和８年度の定員は12人、予算は1,000万円、枠は５つ、あと7人。\n", "N6")  # 半角の 1 桁
    assert hit("定員は１２人、予備は3人。\n", "N6")  # 全角の 2 桁


def test_N8_全角が大文字だけなら混在としない():
    assert not hit("ＰＡＺとＦＡＸとPDF。\n", "N8")
    assert hit("Ｗｅｂとweb。\n", "N8")


def test_Y9_挨拶は出ない_直し案は一つ():
    assert not hit("ありがとうございます。おはようございます。おめでとうございました。\n", "Y9", "plain")
    cases = [("ご案内でございます。", "です"), ("資料がございます。", "があります"),
             ("資料もございました。", "もありました"), ("お申し込みにはございます。", "はあります"),
             ("提出してございます。", "てあります")]
    for text, sug in cases:
        fs = get(text + "\n", "Y9", "plain")
        assert len(fs) == 1 and fs[0].suggestion == sug and fs[0].fixable, text
    fs = get("ただいまございます。\n", "Y9", "plain")
    assert fs and not fs[0].fixable and fs[0].suggestion == "です・ます"


def test_Y15は判断_一般的な助言():
    fs = get("使わせていただきます。\n", "Y15", "plain")
    assert fs[0].severity == "判断" and fs[0].ref == "一般的な助言"


def test_Y16_Y17_3回以上のときだけ_活用形も数える():
    t2 = "報告いたします。通知いたしました。\n"
    assert not hit(t2, "Y16", "plain")
    t3 = "報告いたします。通知いたしました。連絡いたしません。\n"
    fs = get(t3, "Y16", "plain")
    assert len(fs) == 3 and all(f.suggestion == "し" and f.fixable and f.severity == "推奨" for f in fs)
    u3 = "確認しております。手配しておりました。用意しておりまして。\n"
    fu = get(u3, "Y17", "plain")
    assert len(fu) == 3 and all(f.suggestion == "い" for f in fu)
    # 「 」の中は数えない
    t = "報告いたします。通知いたします。「連絡いたします」「相談いたします」\n"
    assert not hit(t, "Y16", "plain")
    # 語ごとに数える（いたす 2 回・おる 2 回は、どちらも出さない）
    t = "報告いたします。通知いたします。確認しております。手配しております。\n"
    assert not hit(t, "Y16", "plain") and not hit(t, "Y17", "plain")


def test_発言の記録を検出し_区分を判断にする():
    t = "# 大臣記者会見の要旨\n\n報告いたします。通知いたします。連絡いたします。\n本日は、お集まりいただきありがとうございます。\n"
    assert L.detect_kind(t)[0] == "speech"
    fs = get(t, "Y16", "plain")
    assert fs and all(f.severity == "判断" for f in fs)
    fs = L.lint_text(t, "plain", kind="normal")
    assert any(f.rule == "Y16" and f.severity == "推奨" for f in fs)
    qa = "（問）予算は。\n（答）検討します。\n本文です。\n"
    assert L.detect_kind(qa)[0] == "speech"
    assert L.detect_kind("（問）予算は。\n本文です。\n")[0] == "normal"
    assert L.detect_kind("# 施設のご案内\n\n日時：4月1日\n場所：本庁舎\n")[0] == "normal"
    sp = "財務大臣：本日は報告する。\n記者：質問する。\n"
    assert L.detect_kind(sp)[0] == "speech"


def test_cli_kind_JSONに出る(tmp_path):
    t = "# 会見要旨\n\n本文です。\n"
    r = subprocess.run([sys.executable, SCRIPT, "--format", "json", "-"], input=t,
                       capture_output=True, text=True, encoding="utf-8")
    d = json.loads(r.stdout)
    assert d["kind"] == "speech" and "会見" in d["kind_words"]
    r = subprocess.run([sys.executable, SCRIPT, "--format", "json", "--kind", "normal", "-"],
                       input=t, capture_output=True, text=True, encoding="utf-8")
    assert json.loads(r.stdout)["kind"] == "normal"


def test_S4_少ない方の行数を出す():
    t = "報告する。確認しました。\n検討する。\n決定する。\n"
    fs = get(t, "S4")
    assert fs and "少ない方は敬体、1 行" in fs[0].suggestion
    t = "報告する。確認する。\n検討します。\n決定します。\n実施します。\n"
    fs = get(t, "S4")
    assert "少ない方は常体、1 行" in fs[0].suggestion


def test_K1_区分を分ける():
    # 辞書の語（表のア・イ・エ）: 必須・直し案は一つ
    fs = get("手を繋がって進む。絆を深める。\n", "K1")
    by = {f.text: f for f in fs}
    assert by["絆"].severity == "必須" and by["絆"].fixable and by["絆"].suggestion == "きずな"
    # 訓の仮名書き: 必須・助言
    kun = [f for f in fs if f.text == "繋"]
    assert kun and kun[0].severity == "必須" and not kun[0].fixable
    # 熟語の一部・表のウの語・1 字の名詞は、判断
    for t in ("誹謗を避ける。\n", "伝播を防ぐ。\n", "噂が広がる。\n", "鴨は渡る。\n"):
        f = get(t, "K1")
        assert f and all(x.severity == "判断" and not x.fixable for x in f), t
    # 直前が漢字なら、訓の仮名書きとしない
    assert all(x.severity == "判断" for x in get("手繋がる。\n", "K1"))
    # AUTOFIX には入れない
    out, log = fix("絆を深める。\n")
    assert out == "絆を深める。\n"


def test_fixable_JSON(tmp_path):
    t = "提出して下さい。矢張り遅れた。使わせていただく。\n"
    r = subprocess.run([sys.executable, SCRIPT, "--format", "json", "-"], input=t,
                       capture_output=True, text=True, encoding="utf-8")
    d = json.loads(r.stdout)
    by = {f["rule"]: f for f in d["findings"]}
    assert by["H1"]["fixable"] is True
    assert by["Y15"]["fixable"] is False


def _changes(a, b, log=None):
    return L.changes_between(a, b, log)


def test_changes_置換_挿入_削除_同じ行に2か所():
    c = _changes("本文にテーマ\n", "本文をテーマ\n")
    assert [(x["line"], x["before"], x["after"]) for x in c] == [(1, "に", "を")]
    c = _changes("あいう\n", "あいXう\n")  # 挿入: 直前の 1 字を付ける
    assert [(x["before"], x["after"]) for x in c] == [("い", "いX")]
    c = _changes("あいXう\n", "あいう\n")  # 削除
    assert [(x["before"], x["after"]) for x in c] == [("いX", "い")]
    c = _changes("提出して下さい。\n確認する。\n出来る。出来る。\n", "提出してください。\n確認する。\nできる。できる。\n")
    assert [x["line"] for x in c] == [1, 3, 3]
    c = _changes("甲と乙と丙\n", "A と乙と B\n")
    assert len(c) == 2


def test_changes_機械の記録を引き継ぐ():
    src = "提出して下さい。尚、確認する。手で直す箇所。\n"
    out, log = L.fix_text(src, "standard")
    manual = out.replace("手で直す箇所", "手で直した箇所")
    c = _changes(src, manual, log)
    rules = [x["rule"] for x in c]
    assert rules.count("H1") >= 1 and "H10" in rules
    assert any(x["rule"] is None and "し" in x["after"] for x in c)
    for x in c:
        if x["rule"]:
            assert x["ref"] and x["level"] == "必須"


def test_changes_行の数が違えばエラー(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("一\n二\n", encoding="utf-8")
    b.write_text("一\n", encoding="utf-8")
    r = subprocess.run([sys.executable, SCRIPT, "--changes", str(a), str(b), "--format", "json"],
                       capture_output=True, text=True)
    assert r.returncode == 2
    with pytest.raises(ValueError):
        _changes("一\n二\n", "一\n")


def test_changes_cli(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    log = tmp_path / "log.json"
    a.write_text("提出して下さい。\n", encoding="utf-8")
    subprocess.run([sys.executable, SCRIPT, "--fix", str(b), "--fix-log", str(log), str(a)],
                   capture_output=True)
    r = subprocess.run([sys.executable, SCRIPT, "--changes", str(a), str(b), "--fix-log", str(log),
                        "--format", "json"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0
    d = json.loads(r.stdout)
    assert d["count"] == 1 and d["changes"][0]["rule"] == "H1"


# ---------------------------------------------------------------------------
# 評価報告の弱点の反映（O1・H27・K3・正誤の引用・敬語の回数）
# ---------------------------------------------------------------------------

def test_O1_名詞にしかならない語は挙げる():
    f = get("受付は、手続きが必要です。", "O1")
    assert [x.suggestion for x in f] == ["手続"]


def test_O1_動詞の連用形は挙げない():
    assert not hit("書類を適切に取り扱い、保管する。", "O1")
    assert not hit("窓口で申し込みたい方は、", "O1")


def test_O1_名詞の用法は挙げる():
    f = get("個人情報の取り扱いについて定める。", "O1")
    assert f and f[0].suggestion == "取扱い"
    assert hit("申し込みの方法は次のとおり。", "O1")


def test_O1_省いた形も使っていれば推奨_そうでなければ判断():
    assert get("手続きと手続を行う。", "O1")[0].severity == "推奨"
    assert get("個人情報の取り扱いについて定める。", "O1")[0].severity == "判断"


def test_O1_読みやすさ型では出ない():
    assert not hit("手続きの方法", "O1", "plain")


def test_O1_引用の中は出ない():
    assert not hit("「手続き」という語", "O1")


def test_H27_大きい接続があれば_若しくはの下の段かを確かめる判断():
    f = get("AもしくはBの場合又はCの場合", "H27")
    assert f and f[0].severity == "判断" and f[0].advice and "若しくは" in f[0].suggestion
    assert not get("A若しくはBの場合又はCの場合", "H27")


def test_H27_大きい接続がなければ判断():
    for t in ("AもしくはBを提出する。", "A若しくはBを提出する。"):
        f = get(t, "H27")
        assert f and f[0].severity == "判断" and f[0].advice and "又は" in f[0].suggestion


def test_H27_自動では直さない():
    for t in ("AもしくはBを提出する。\n", "AもしくはBの場合又はCの場合\n"):
        fixed, _ = L.fix_text(t)
        assert fixed == t


def test_K3_表外音訓():
    f = get("力を活かす。道を切り拓く。", "K3")
    assert [x.suggestion for x in f] == ["生かす", "切り開く"]
    assert not hit("活用する。開拓する。", "K3")


def test_正誤の行は自動で直さない():
    src = "誤：12000円\n正：12,000円\n本文は5000円。\n"
    fixed, _ = L.fix_text(src)
    assert "誤：12000円" in fixed
    assert "5,000円" in fixed


def test_敬語の回数は文書全体で数える():
    src = "案内いたします。\n\n受付いたします。\n\nご連絡いたします。\n「いたします」と述べた。\n"
    st = {e["word"].split("（")[0]: e for e in L.keigo_stats(src)}
    assert st["いたします"]["count"] == 3 and st["いたします"]["over"]
    assert st["いたします"]["lines"] == [1, 3, 5]
    st2 = {e["word"].split("（")[0]: e for e in L.keigo_stats("案内いたします。\n「受付いたします」。\n")}
    assert st2["いたします"]["count"] == 1 and not st2["いたします"]["over"]


def test_H19_動詞の終止形の後の_と共に():
    assert hit("調査を行うと共に、報告する。", "H19")
    assert hit("確認すると共に、公表する。", "H19")
    assert not hit("家族とともに暮らす。", "H19")
