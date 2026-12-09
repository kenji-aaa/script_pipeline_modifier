import pipeline as P
import finish as F
import slides


SP = ["めたん", "ずんだもん"]
BEFORE = "スライド1\nタイトル\n\nスライド2\nあ。い。\n\nスライド3\n第1章\n仕事\n[読まない]\n\nスライド4\nう。え。"
AFTER = "スライド1\nタイトル\n\nスライド2\nめたん：あ。\nずんだもん：い。\n\nスライド3\n第1章\n仕事\n[読まない]\n\nスライド4\nめたん：う。え。"


def test_speakers_fallback():
    assert P.kakeai_speakers(None) == ["めたん", "ずんだもん"]
    assert P.kakeai_speakers(["つむぎ", "つむぎ"]) == ["めたん", "ずんだもん"]
    assert P.kakeai_speakers(["春日部つむぎ：", ""]) == ["春日部つむぎ", "ずんだもん"]


def test_check_ok_and_problems():
    assert P.kakeai_check(BEFORE, AFTER, SP) == []
    assert P.kakeai_check(BEFORE, BEFORE, SP)                      # 名前が付いていない
    assert "スライドの数" in P.kakeai_check(BEFORE, AFTER.replace("スライド4", "スライド5"), SP)[0]


def test_faithful_words_unchanged_after_strip():
    added, removed = P.faithful_diff(P._body_text(BEFORE), P.strip_speaker_labels(AFTER, SP))
    assert not added and not removed


def test_prompt_modes():
    f, r = P.kakeai_prompt(SP, True), P.kakeai_prompt(SP, False)
    assert "1文字も変えない" in f and "あいづち" in r and "{A}" not in f and "めたん：" in f


def test_telop_strip_and_carry_speaker():
    e = [(0, 1, "めたん：こんにちは。"), (1, 2, "ずんだもん：やあ。"), (2, 3, "続き"), (3, 4, "めたん：はい。"),
         (4, 5, "ずんだもん：うん。")]
    out, who = F.speaker_telop(e)
    assert [x[2] for x in out] == ["こんにちは。", "やあ。", "続き", "はい。", "うん。"]
    assert who == ["めたん", "ずんだもん", "ずんだもん", "めたん", "ずんだもん"]
    cols = F.speaker_colors(["めたん", "ずんだもん"])
    assert cols["めたん"] != cols["ずんだもん"]


def test_telop_not_kakeai_untouched():
    e = [(0, 1, "例：これは例です。"), (1, 2, "ふつうの文。")]
    out, who = F.speaker_telop(e)
    assert out == e and who == [None, None]


def test_slides_hide_names():
    s = slides.parse_script("スライド1\nタイトル\n\nスライド2\nめたん：こんにちは。今日は話すわ。\nずんだもん：よろしくなのだ。\n\n"
                            "スライド3\nめたん：はい。\nずんだもん：うん。")
    assert s[1]["sentences"] == ["こんにちは。", "今日は話すわ。", "よろしくなのだ。"]


def test_zundamon_noda_only_when_rewriting():
    assert "のだ" in P.kakeai_prompt(SP, False) and "わね" in P.kakeai_prompt(SP, False)
    assert "の口調" not in P.kakeai_prompt(SP, True)            # 忠実は言葉を変えない
    assert "{STYLE}" not in P.kakeai_prompt(["Aさん", "Bさん"], False)
