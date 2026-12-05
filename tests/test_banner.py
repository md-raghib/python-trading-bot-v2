from bot.banner import CHANNEL, art, render


def test_art_is_five_rows_of_equal_ink():
    rows = art("TRADING BOT")
    assert len(rows) == 5 and all(rows)


def test_banner_has_subscribe_link_and_disclaimer():
    text = render(color=False, width=80)
    assert "Subscribe" in text and "Share" in text and "Like" in text
    assert CHANNEL in text
    assert "not financial advice" in text.lower()
    assert "\033[" not in text          # no colour codes when colour is off


def test_banner_colour_codes_only_when_enabled():
    assert "\033[" in render(color=True, width=80)
