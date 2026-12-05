from wisp.console import color, key_bytes


def test_keys_become_terminal_bytes():
    assert key_bytes("enter", None) == b"\r"
    assert key_bytes("up", None) == b"\x1b[A"
    assert key_bytes("ctrl+c", None) == b"\x03"
    assert key_bytes("a", "a") == b"a"
    assert key_bytes("f13", None) == b""


def test_pyte_colors_become_rich_colors():
    assert color("default") is None
    assert color("ff8800") == "#ff8800"
    assert color("brown") == "yellow"
    assert color("brightred") == "bright_red"
