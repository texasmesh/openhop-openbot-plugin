"""The page runs same-origin with openHop's admin UI, so it keeps to a strict policy:
a CSP with no inline script or style, DOM built only through h(), nothing loaded
from another origin. There is no JS runner in CI, so these read the UI files."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "ui"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; "
       "base-uri 'none'; form-action 'none'; img-src 'self'")
JS_FILES = sorted(UI.rglob("*.js"))
ABSOLUTE = re.compile(r"^\s*(https?:)?//", re.I)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []
        self.open: list[str] = []
        self.bodies: dict[str, list[str]] = {"script": [], "style": []}

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {k.lower(): v for k, v in attrs}))
        self.open.append(tag)

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if self.open and self.open[-1] == tag:
            self.open.pop()

    def handle_data(self, data):
        if self.open and self.open[-1] in self.bodies:
            self.bodies[self.open[-1]].append(data)


def page() -> Page:
    p = Page()
    p.feed((UI / "index.html").read_text(encoding="utf-8"))
    return p


def strip_js_comments(src: str) -> str:
    """Source without // and /* */ comments; strings, template literals and regex
    literals are kept as they are (a '//' inside them is not a comment)."""
    out: list[str] = []
    i, n = 0, len(src)
    prev = ""            # last significant character, to tell a regex from a division
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c in "'\"`" or (c == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^")):
            j = i + 1
            in_class = False
            while j < n:
                d = src[j]
                if d == "\\":
                    j += 2
                    continue
                if c == "/" and d == "[":
                    in_class = True
                elif c == "/" and d == "]":
                    in_class = False
                elif d == c and not in_class:
                    break
                elif d == "\n" and c != "`":
                    break
                j += 1
            out.append(src[i:j + 1])
            i = j + 1
            prev = "a"
            continue
        out.append(c)
        if not c.isspace():
            prev = c
        i += 1
    return "".join(out)


def js_code() -> dict[str, str]:
    return {f.relative_to(UI).as_posix(): strip_js_comments(f.read_text(encoding="utf-8"))
            for f in JS_FILES}


def test_comment_stripper_keeps_code_and_drops_comments():
    src = ("const a = 'x // y'; // gone innerHTML\n"
           "/* gone too: eval( */ const r = /^https?:\\/\\/[^\\/\\s]+/; const b = 4 / 2; // z\n"
           "const t = `a ${b} // kept`;")
    out = strip_js_comments(src)
    assert "gone" not in out and "innerHTML" not in out and "eval(" not in out
    assert "'x // y'" in out and "/^https?:\\/\\/[^\\/\\s]+/" in out and "`a ${b} // kept`" in out
    assert "4 / 2" in out


def test_index_html_has_the_strict_csp_first():
    tags = page().tags
    metas = [a for t, a in tags if t == "meta"]
    assert metas[0].get("charset", "").lower() == "utf-8"
    assert metas[1] == {"http-equiv": "Content-Security-Policy", "content": CSP}
    assert {"name": "referrer", "content": "no-referrer"} in metas
    assert sum(1 for m in metas if (m.get("http-equiv") or "").lower()
               == "content-security-policy") == 1


def test_index_html_has_no_inline_script_style_or_handlers():
    p = page()
    assert not any(b.strip() for b in p.bodies["script"]), "inline <script> body"
    assert not any(t == "style" for t, _ in p.tags), "<style> block"
    for tag, attrs in p.tags:
        assert "style" not in attrs, "style= on <%s>" % tag
        assert not [k for k in attrs if k.startswith("on")], "on*= on <%s>" % tag
        if tag == "script":
            assert attrs.get("src"), "<script> without src"


def test_page_loads_nothing_from_another_origin():
    for tag, attrs in page().tags:
        for k in ("src", "srcset", "data", "poster"):
            assert not ABSOLUTE.match(attrs.get(k) or ""), (tag, k, attrs.get(k))
        if tag == "link":
            assert not ABSOLUTE.match(attrs.get("href") or ""), attrs
    for name, code in js_code().items():
        assert not re.search(r"""\bfetch\(\s*['"`](https?:)?//""", code, re.I), name
        assert not re.search(r"""\b(src|srcset|data|poster)\s*:\s*['"`](https?:)?//""",
                             code, re.I), name
        assert not re.search(r"""\bnew\s+(WebSocket|EventSource)\(""", code), name
        assert not re.search(r"""\bimport\s*\(""", code), name
    for css in sorted(UI.rglob("*.css")):
        text = css.read_text(encoding="utf-8")
        assert not re.search(r"""url\(\s*['"]?(https?:)?//""", text, re.I), css.name
        assert "@import" not in text, css.name


@pytest.mark.parametrize("pattern", [
    r"\.innerHTML\b", r"\.outerHTML\b", r"\binsertAdjacentHTML\b", r"\bdocument\.write",
    r"\beval\(", r"\bnew\s+Function\b"])
def test_no_html_from_strings(pattern):
    hits = [name for name, code in js_code().items() if re.search(pattern, code)]
    assert not hits, hits


def test_no_inline_styles_in_js():
    for name, code in js_code().items():
        assert not re.search(r"""[{,]\s*['"]?style['"]?\s*:""", code), "style: prop in " + name
        assert not re.search(r"""setAttribute(NS)?\(\s*(null\s*,\s*)?['"`]style['"`]""",
                             code, re.I), "setAttribute('style') in " + name
        assert "cssText" not in code, "cssText in " + name


def h_source() -> str:
    code = strip_js_comments((UI / "js" / "core.js").read_text(encoding="utf-8"))
    start = code.index("function h(")
    end = code.index("\n}\n", start) + 3
    return code[start:end]


def test_h_refuses_style_srcdoc_and_inline_handlers():
    src = h_source()
    assert "'style'" in src and "'srcdoc'" in src and "typeof v !== 'function'" in src
    assert src.count("throw new Error") >= 2


NODE_HARNESS = r"""
const calls = [];
const document = { createElement(tag) { return {
  tag, attrs: {}, listeners: {}, kids: [],
  setAttribute(k, v) { this.attrs[k] = v; },
  addEventListener(k, f) { this.listeners[k] = f; },
  append(c) { this.kids.push(c); } }; },
  createTextNode(t) { return { text: t }; } };
class Node {}
%s
const out = {};
for (const [name, props] of Object.entries({
    style: { style: 'width:5%%' }, STYLE: { STYLE: 'color:red' }, srcdoc: { srcdoc: '<b>' },
    onclick_string: { onclick: 'alert(1)' }, onClick_string: { onClick: 'alert(1)' },
    onclick_true: { onclick: true } })) {
  try { h('div', props); out[name] = 'allowed'; } catch (e) { out[name] = 'refused'; }
}
const ok = h('button', { onclick: () => 1, class: 'x', title: 't', disabled: false, style: null });
out.fn = Object.keys(ok.listeners).join(',') + '|' + ok.attrs.title;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_h_guards_run(tmp_path):
    script = tmp_path / "h.js"
    script.write_text(NODE_HARNESS % h_source(), encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got.pop("fn") == "click|t"          # a function handler and plain attrs still work
    assert set(got.values()) == {"refused"}, got
