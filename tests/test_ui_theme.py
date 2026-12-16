"""The console follows openHop's theme (plugin standard, rule 9).

openHop keeps the theme in the openhop_theme cookie and marks <html> with
data-theme and a "dark" class. ui/js/theme.js does the same before first paint;
ui/css/base.css colours the page from one block of variables per theme. These
read the files as text: there is no JS test runner.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parent.parent / "ui"
THEMES = ["light", "dark", "midnight", "cyberpunk", "dracula", "nord", "forest",
          "synthwave", "hacker", "amoled"]


def theme_blocks() -> dict[str, set[str]]:
    """Theme id -> the custom properties its html[data-theme="..."] block defines."""
    css = (UI / "css" / "base.css").read_text()
    blocks: dict[str, set[str]] = {}
    for m in re.finditer(r'html\[data-theme="([\w-]+)"\]\s*\{([^}]*)\}', css):
        assert m.group(1) not in blocks, "two blocks for %s" % m.group(1)
        blocks[m.group(1)] = set(re.findall(r"(--[\w-]+)\s*:", m.group(2)))
    return blocks


def head() -> str:
    html = (UI / "index.html").read_text()
    return html[:html.index("</head>")]


def test_base_css_has_a_block_for_every_theme():
    assert sorted(theme_blocks()) == sorted(THEMES)


@pytest.mark.parametrize("theme", THEMES)
def test_every_theme_defines_the_same_variables(theme):
    blocks = theme_blocks()
    assert theme in blocks
    every = set().union(*blocks.values())
    assert len(every) > 20
    assert blocks[theme] == every, "%s lacks %s" % (theme, sorted(every - blocks[theme]))


def test_colours_live_in_the_theme_blocks():
    """Outside the theme blocks, :root keeps only sizes and fonts: no colour token
    that one theme would silently share with all the others."""
    css = (UI / "css" / "base.css").read_text()
    root = re.search(r":root\s*\{([^}]*)\}", css).group(1)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", root)


def test_every_variable_the_ui_uses_is_defined():
    """Each variable is in :root (sizes, fonts) or in every theme block. A token
    dropped from all themes at once would pass the test above; this catches it.
    JS names colours too ('--c1', and '--c' + n for chart series)."""
    blocks = theme_blocks()
    assert sorted(blocks) == sorted(THEMES)
    base = (UI / "css" / "base.css").read_text()
    root = re.search(r":root\s*\{([^}]*)\}", base).group(1)
    files = sorted((UI / "css").glob("*.css"))
    css = "\n".join(f.read_text() for f in files)
    local = "\n".join(f.read_text() for f in files if f.name != "base.css")
    defined = (set(re.findall(r"(--[\w-]+)\s*:", root)) | set.intersection(*blocks.values())
               | set(re.findall(r"(--[\w-]+)\s*:", local)))
    used = set(re.findall(r"var\((--[\w-]+)", css))
    assert used - defined == set()
    js = "\n".join(f.read_text() for f in sorted((UI / "js").rglob("*.js")))
    for name in set(re.findall(r"'(--[\w-]+)'", js)):
        assert name in defined or any(re.fullmatch(re.escape(name) + r"\d+", d)
                                      for d in defined), name


def test_no_css_follows_the_operating_system_scheme():
    for f in sorted((UI / "css").glob("*.css")):
        assert "prefers-color-scheme" not in f.read_text(), f.name


def test_index_loads_theme_js_in_head_with_the_default_theme():
    top = head()
    tag = re.search(r"<html\b[^>]*>", top).group(0)
    assert 'data-theme="dark"' in tag and re.search(r'class="[^"]*\bdark\b', tag)
    assert re.search(r'<script src="js/theme\.js"></script>', top)
    # after the stylesheets, so the attributes it sets meet their rules at first paint
    assert top.index("js/theme.js") > top.rindex('rel="stylesheet"')
    assert '<meta name="color-scheme" content="dark">' in top


def test_theme_js_reads_the_cookie_and_knows_exactly_the_ten_themes():
    js = (UI / "js" / "theme.js").read_text()
    listed = re.search(r"THEMES\s*=\s*\[([^\]]*)\]", js).group(1)
    assert re.findall(r"'([\w-]+)'", listed) == THEMES
    assert "'openhop_theme'" in js and "document.cookie" in js
    assert "visibilitychange" in js and "'focus'" in js
