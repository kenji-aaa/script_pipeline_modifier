import pipeline as P


def test_prompt_with_chapters_is_unchanged():
    assert P.faithful_prompt(True) == P.load_prompt(P.FAITHFUL_PROMPT)


def test_prompt_without_chapters_drops_quiet_section():
    s = P.faithful_prompt(False)
    assert "【章のスライド（読まない）を足す】" not in s
    assert "[読まない]」のスライドは作らない" in s
    assert "【出力の形" in s and "【区切り方】" in s
    assert "原稿に「第1章」などの章の見出しがあるときは" in s   # 原稿にある見出しは残す


def test_drop_quiet_slides_renumbers():
    text = "スライド1\nタイトル\n\nスライド2\n本文A。\n\nスライド3\n第1章\n仕事\n[読まない]\n\nスライド4\n本文B。"
    out = P.drop_quiet_slides(text, log=lambda m: None)
    order, blocks = P.split_slides(out)
    assert order == [1, 2, 3]
    assert "本文B。" in blocks[3] and "[読まない]" not in out
