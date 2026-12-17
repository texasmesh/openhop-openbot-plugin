"""services/shortener.py: what tests/test_pathlink.py doesn't already cover.

The default HTTP getter is faked at ``urllib.request.urlopen``; the rest at
the ``get`` seam. Nothing touches the network.
"""

import io
import urllib.error

import pytest

from openhop_openbot.services import shortener
from openhop_openbot.services.shortener import (
    CACHE_MAX,
    MAX_BYTES,
    TIMEOUT_S,
    Shortener,
    ShortenError,
    _default_get,
    make_shortener,
)

LONG = "https://cs.example/#/map?packet=AB12&hops=3c4d,b7a1"


class FakeGet:
    def __init__(self, status=200, body="https://v.gd/AbC123"):
        self.status, self.body = status, body
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers, timeout))
        return self.status, self.body


def raising(exc):
    def get(url, headers, timeout):
        raise exc
    return get


# ------------------------------------------------------------ choosing ----

@pytest.mark.parametrize("name, service", [(" V.GD ", "v.gd"), ("TinyURL.com", "tinyurl.com"),
                                           ("Da.Gd", "da.gd")])
def test_names_are_case_and_space_insensitive(name, service):
    assert make_shortener(name).service == service


@pytest.mark.parametrize("name", [None, "", "  ", "NONE", " none "])
def test_none_means_no_shortener(name):
    assert make_shortener(name) is None


def test_custom_needs_a_base_url():
    with pytest.raises(ValueError, match="https://"):
        make_shortener("custom")


# ------------------------------------------------------------- request ----

def test_default_headers_and_timeout():
    get = FakeGet()
    Shortener("v.gd", get=get).shorten(LONG)
    _, headers, timeout = get.calls[0]
    assert headers == {"User-Agent": "openhop-openbot", "Accept": "text/plain"}
    assert timeout == TIMEOUT_S


def test_only_the_long_url_is_sent():
    get = FakeGet()
    Shortener("v.gd", get=get).shorten(LONG)
    url = get.calls[0][0]
    assert url == "https://v.gd/create.php?format=simple&url=" + \
        "https%3A%2F%2Fcs.example%2F%23%2Fmap%3Fpacket%3DAB12%26hops%3D3c4d%2Cb7a1"


def test_a_custom_key_with_reserved_characters_is_encoded():
    get = FakeGet(body="https://s.example.org/x")
    Shortener("custom", base_url="https://s.example.org", key=" a b&c=d ", get=get).shorten(LONG)
    assert get.calls[0][0].startswith(
        "https://s.example.org/create.php?format=simple&key=a%20b%26c%3Dd&url=")


# ------------------------------------------------------------- replies ----

def test_whitespace_around_the_link_is_ignored():
    assert Shortener("v.gd", get=FakeGet(body="  https://v.gd/x_1 \r\n")).shorten(LONG) == \
        "https://v.gd/x_1"


@pytest.mark.parametrize("status, body, message", [
    (406, "Error: rate limit", "v.gd: HTTP 406 Error: rate limit"),
    (503, "", "v.gd: HTTP 503 empty response"),
    (200, None, "v.gd: HTTP 200 empty response"),
    (201, "https://v.gd/abc", "v.gd: HTTP 201 https://v.gd/abc"),
])
def test_failure_messages_name_the_service_and_status(status, body, message):
    with pytest.raises(ShortenError) as e:
        Shortener("v.gd", get=FakeGet(status, body)).shorten(LONG)
    assert str(e.value) == message


def test_a_long_error_body_is_cut_to_80_characters():
    with pytest.raises(ShortenError) as e:
        Shortener("v.gd", get=FakeGet(400, "E" * 500)).shorten(LONG)
    assert str(e.value) == "v.gd: HTTP 400 " + "E" * 80


def test_a_reply_with_a_query_or_path_is_rejected():
    for body in ("https://v.gd/abc?x=1", "https://v.gd/a/b", "https://v.gd/",
                 "https://tinyurl.com/abc"):
        with pytest.raises(ShortenError):
            Shortener("v.gd", get=FakeGet(body=body)).shorten(LONG)


def test_an_exception_without_a_message_is_named():
    with pytest.raises(ShortenError, match="^TimeoutError$"):
        Shortener("v.gd", get=raising(TimeoutError())).shorten(LONG)


def test_a_shorten_error_from_the_getter_is_redacted_and_unchained():
    s = Shortener("custom", base_url="https://s.example.org", key="hunter2",
                  get=raising(ShortenError("response from ...key=hunter2 too large")))
    with pytest.raises(ShortenError) as e:
        s.shorten(LONG)
    assert "hunter2" not in str(e.value) and "***" in str(e.value)
    # ``from None``: neither chained nor shown as context, so the unredacted
    # original never reaches a traceback.
    assert e.value.__cause__ is None and e.value.__suppress_context__ is True


def test_without_a_key_nothing_is_redacted():
    with pytest.raises(ShortenError) as e:
        Shortener("v.gd", get=FakeGet(400, "Error: ***real***")).shorten(LONG)
    assert "***real***" in str(e.value)


# --------------------------------------------------------------- cache ----

def test_a_cached_link_needs_no_request():
    get = FakeGet()
    s = Shortener("v.gd", get=get)
    s.shorten(LONG)
    get.status, get.body = 503, ""
    assert s.shorten(LONG) == "https://v.gd/AbC123"
    assert len(get.calls) == 1
    with pytest.raises(ShortenError):
        s.shorten(LONG + "x")


def test_the_cache_is_bounded():
    get = FakeGet()
    s = Shortener("v.gd", get=get)
    for i in range(CACHE_MAX):
        s.shorten(LONG + str(i))
    assert len(s._cache) == CACHE_MAX
    s.shorten(LONG + "new")                       # full: starts over
    assert len(s._cache) == 1
    s.shorten(LONG + "0")
    assert len(get.calls) == CACHE_MAX + 2


# --------------------------------------------------------- default get ----

class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status
        self.read_sizes = []

    def read(self, n=-1):
        self.read_sizes.append(n)
        return super().read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def http_error(code, body):
    return urllib.error.HTTPError("https://v.gd/x", code, "err", {}, io.BytesIO(body))


@pytest.fixture
def urlopen(monkeypatch):
    calls = []

    def install(result):
        def fake(req, timeout):
            calls.append((req, timeout))
            if isinstance(result, BaseException):
                raise result
            return result
        monkeypatch.setattr(shortener.urllib.request, "urlopen", fake)
        return calls
    return install


def test_default_get_sends_a_plain_get(urlopen):
    resp = FakeResponse(b"https://v.gd/abc\n")
    calls = urlopen(resp)
    assert _default_get("https://v.gd/create.php?x", {"User-Agent": "ua"}, 3.0) == \
        (200, "https://v.gd/abc")
    req, timeout = calls[0]
    assert req.get_method() == "GET" and req.get_header("User-agent") == "ua"
    assert timeout == 3.0
    assert resp.read_sizes == [MAX_BYTES + 1]       # never reads more than it needs


def test_default_get_decodes_bad_utf8_without_failing(urlopen):
    urlopen(FakeResponse(b"\xff\xfeok"))
    status, body = _default_get("https://v.gd/x", {}, 1)
    assert status == 200 and body.endswith("ok")


def test_default_get_returns_an_error_status_with_its_body(urlopen):
    urlopen(http_error(406, b"Error: rate limited\n"))
    assert _default_get("https://v.gd/x", {}, 1) == (406, "Error: rate limited")


def test_default_get_oversize_error_body_is_dropped(urlopen):
    urlopen(http_error(500, b"x" * (MAX_BYTES + 1)))
    assert _default_get("https://v.gd/x", {}, 1) == (500, "")


def test_default_get_exact_limit_is_accepted(urlopen):
    urlopen(FakeResponse(b"y" * MAX_BYTES))
    assert _default_get("https://v.gd/x", {}, 1) == (200, "y" * MAX_BYTES)


def test_default_get_oversize_body_raises(urlopen):
    urlopen(FakeResponse(b"y" * (MAX_BYTES + 1)))
    with pytest.raises(ShortenError, match="larger than"):
        _default_get("https://v.gd/x", {}, 1)


def test_connection_errors_reach_shorten_as_shorten_error(urlopen):
    urlopen(urllib.error.URLError("Name or service not known"))
    with pytest.raises(ShortenError, match="Name or service not known"):
        Shortener("v.gd").shorten(LONG)


def test_shorten_end_to_end_through_the_default_get(urlopen):
    calls = urlopen(FakeResponse(b"https://da.gd/Ab-9"))
    assert Shortener("da.gd", user_agent="bot/2").shorten(LONG) == "https://da.gd/Ab-9"
    req, _ = calls[0]
    assert req.full_url.startswith("https://da.gd/s?url=https%3A%2F%2F")
    assert req.get_header("User-agent") == "bot/2"
