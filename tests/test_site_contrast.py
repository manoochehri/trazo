"""Contrast guard for the docs site palette (issue #418).

The owner saw crimson links on a near-black page and could not read them. A palette edit is
invisible to the build, so this reads `handbook/assets/stylesheets/extra.css`, resolves each
scheme's `--trazo-*` colour tokens, and fails when a declared foreground/background pair falls
under WCAG 2.x AA: 4.5:1 for text, 3:1 for large text and UI components. Body text must reach
7:1. Every colour token must appear in a pair (or be listed as decorative), so a new token
cannot dodge the check. Also pins the light-first palette with no system-follow media query.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "handbook" / "assets" / "stylesheets" / "extra.css").read_text()

SCHEMES = ("default", "slate")

# (foreground token, background token, minimum ratio, what it is)
PAIRS = [
    ("fg", "bg", 7.0, "body text"),
    ("fg", "bg-alt", 7.0, "body text on cards, tables, admonitions"),
    ("fg-muted", "bg", 4.5, "muted text, nav, subline"),
    ("fg-muted", "bg-alt", 4.5, "muted text on cards"),
    ("link", "bg", 4.5, "links"),
    ("link", "bg-alt", 4.5, "links on cards"),
    ("link-hover", "bg", 4.5, "link hover"),
    ("accent", "bg", 3.0, "large accent, UI"),
    ("btn-fg", "btn-bg", 4.5, "button text"),
    ("btn-fg", "btn-hover-bg", 4.5, "button text on hover"),
    ("btn-bg", "bg", 3.0, "button shape against the page (UI component)"),
    ("header-fg", "header-bg", 4.5, "header text"),
    ("header-fg-muted", "header-bg", 4.5, "header tabs"),
    ("link", "header-bg", 4.5, "active tab"),
    ("code-fg", "code-bg", 7.0, "code"),
    ("footer-fg", "footer-bg", 4.5, "footer"),
]
DECORATIVE = {"border"}  # hairlines; carry no information on their own


def tokens(scheme: str) -> dict[str, str]:
    pattern = r'body\[data-md-color-scheme="' + scheme + r'"\]\s*\{(.*?)\}'
    block = re.search(pattern, CSS, re.S)
    assert block, f"no token block for scheme {scheme}"
    found = dict(re.findall(r"--trazo-([\w-]+):\s*(#[0-9a-fA-F]{6})\s*;", block.group(1)))
    assert found, f"no tokens in scheme {scheme}"
    return found


def luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


@pytest.mark.parametrize("scheme", SCHEMES)
@pytest.mark.parametrize("fg,bg,minimum,what", PAIRS)
def test_pair_meets_contrast(scheme, fg, bg, minimum, what):
    t = tokens(scheme)
    got = ratio(t[fg], t[bg])
    assert got >= minimum, (
        f"{scheme}: {what}: --trazo-{fg} {t[fg]} on --trazo-{bg} {t[bg]} is {got:.2f}:1, "
        f"needs {minimum}:1"
    )


@pytest.mark.parametrize("scheme", SCHEMES)
def test_every_token_is_checked(scheme):
    used = {x for fg, bg, _, _ in PAIRS for x in (fg, bg)} | DECORATIVE
    unchecked = set(tokens(scheme)) - used
    assert not unchecked, f"{scheme}: tokens in no contrast pair: {sorted(unchecked)}"


def test_schemes_declare_the_same_tokens():
    assert set(tokens("default")) == set(tokens("slate"))


def test_dark_scheme_is_not_near_black():
    assert luminance(tokens("slate")["bg"]) > luminance("#1a1f23")


def test_light_first_and_not_following_the_system():
    text = (ROOT / "mkdocs.yml").read_text()
    palette = text[text.index("  palette:") : text.index("  features:")]
    assert re.findall(r"scheme: (\w+)", palette) == ["default", "slate"]
    assert "media:" not in palette and "prefers-color-scheme" not in palette


def test_grid_cards_extensions_enabled():
    text = (ROOT / "mkdocs.yml").read_text()
    assert "md_in_html" in text and "attr_list" in text
