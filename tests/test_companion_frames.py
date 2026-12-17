"""The companion client's decoders and framing, without a socket.

Frame layouts come from openhop_core's frame server; the reader loop is fed
through a bare StreamReader so fragmentation is exact, not left to TCP.
"""

import asyncio
import struct

import pytest

from openhop_openbot.mesh.companion import (
    CompanionClient,
    CompanionProtocolError,
    parse_self_info,
    utf8_truncate,
)

KEY = bytes(range(32))
PREFIX = bytes.fromhex("a1b2c3d4e5f6")
TS = 1_700_000_000


# ---------------------------------------------------------------- builders

def wire(payload: bytes) -> bytes:
    """One repeater -> plugin frame."""
    return b"\x3e" + struct.pack("<H", len(payload)) + payload


def self_info(name=b"wirebot", key=KEY, lat=39.8, lon=-105.2, freq=910525, bw=250000,
              sf=11, cr=5) -> bytes:
    return (bytes([5, 1, 22, 22]) + key + struct.pack("<ii", round(lat * 1e6), round(lon * 1e6))
            + bytes(4) + struct.pack("<II", freq, bw) + bytes([sf, cr]) + name)


def contact(name=b"RptNorth", key=KEY, ctype=2, last_advert=TS, lat=40.0, lon=-105.5) -> bytes:
    body = (key + bytes([ctype, 0, 0]) + bytes(64) + name.ljust(32, b"\x00")
            + struct.pack("<Iii", last_advert, round(lat * 1e6), round(lon * 1e6))
            + struct.pack("<I", TS + 5))
    assert len(body) == 147
    return bytes([3]) + body


def snr_byte(snr: float) -> int:
    return struct.pack("b", int(snr * 4))[0]


def chan_v3(text, chan=1, path_len=2, snr=6.5, ts=TS) -> bytes:
    return (bytes([17, snr_byte(snr), 0, 0, chan, path_len, 0]) + struct.pack("<I", ts)
            + text.encode())


def chan_v1(text, chan=1, path_len=2, ts=TS) -> bytes:
    return bytes([8, chan, path_len, 0]) + struct.pack("<I", ts) + text.encode()


def dm_v3(text, prefix=PREFIX, path_len=3, snr=-4.25, ts=TS) -> bytes:
    return (bytes([16, snr_byte(snr), 0, 0]) + prefix + bytes([path_len, 0])
            + struct.pack("<I", ts) + text.encode())


def dm_v1(text, prefix=PREFIX, path_len=3, ts=TS) -> bytes:
    return bytes([7]) + prefix + bytes([path_len, 0]) + struct.pack("<I", ts) + text.encode()


# ---------------------------------------------------------------- utf8_truncate

@pytest.mark.parametrize("text", [
    "plain ascii", "é" * 100, "x" + "é" * 100, "🐇" * 50, "ab🐇" * 40, "日本語" * 30,
])
def test_utf8_truncate_never_splits_a_codepoint(text):
    for limit in range(0, 170):
        out = utf8_truncate(text, limit)
        assert len(out) <= limit
        decoded = out.decode("utf-8")                       # strict: no torn codepoint
        assert text.startswith(decoded)
        # nothing dropped that would have fit
        rest = text[len(decoded):]
        if rest:
            assert len(out) + len(rest[0].encode()) > limit


def test_utf8_truncate_keeps_short_text_whole():
    assert utf8_truncate("hello", 5) == b"hello"
    assert utf8_truncate("hello", 160) == b"hello"
    assert utf8_truncate("", 0) == b""


# ---------------------------------------------------------------- SELF_INFO

def test_self_info_layout():
    info = parse_self_info(self_info(name=b"wirebot\x00\x00junk"))
    assert info.public_key == KEY and info.name == "wirebot"
    assert info.latitude == pytest.approx(39.8) and info.longitude == pytest.approx(-105.2)
    assert (info.radio_freq_khz, info.radio_bw_hz, info.radio_sf, info.radio_cr) == \
        (910525, 250000, 11, 5)


def test_self_info_without_a_name_or_nul():
    assert parse_self_info(self_info(name=b"")).name == ""
    assert parse_self_info(self_info(name=b"x" * 31)).name == "x" * 31
    assert parse_self_info(self_info(name=b"bad\xffname")).name == "bad�name"


@pytest.mark.parametrize("frame", [b"", self_info()[:57], b"\x00" + self_info()[1:]])
def test_self_info_rejects_short_or_foreign_frames(frame):
    assert parse_self_info(frame) is None


# ---------------------------------------------------------------- sync messages

def parse(frame):
    return CompanionClient("127.0.0.1", 0)._parse_message(frame)


def test_channel_message_v3():
    m = parse(chan_v3("bob: hi", chan=4, path_len=0x42, snr=-7.75))
    assert (m.text, m.channel_idx, m.path_len, m.timestamp) == ("bob: hi", 4, 0x42, TS)
    assert m.snr == -7.75 and m.sender_prefix == b""


def test_channel_message_v1_has_no_snr():
    m = parse(chan_v1("bob: hi", chan=2, path_len=1))
    assert (m.text, m.channel_idx, m.path_len, m.timestamp, m.snr) == ("bob: hi", 2, 1, TS, 0.0)


def test_direct_message_v3():
    m = parse(dm_v3("hello"))
    assert (m.text, m.sender_prefix, m.path_len, m.timestamp) == ("hello", PREFIX, 3, TS)
    assert m.snr == -4.25 and m.channel_idx is None


def test_direct_message_v1():
    m = parse(dm_v1("hello"))
    assert (m.text, m.sender_prefix, m.path_len, m.timestamp, m.snr) == \
        ("hello", PREFIX, 3, TS, 0.0)
    assert m.channel_idx is None


def test_message_text_trailing_nuls_and_bad_utf8():
    assert parse(chan_v3("hi\x00\x00")).text == "hi"
    frame = chan_v3("") + b"ok\xff"
    assert parse(frame).text == "ok�"
    assert parse(chan_v3("")).text == ""                    # header only, empty text
    assert parse(dm_v1("")).text == ""


@pytest.mark.parametrize("frame", [
    chan_v3("")[:10], chan_v1("")[:7], dm_v3("")[:15], dm_v1("")[:12],
    bytes([10]), bytes([27, 0, 0, 0, 1, 0, 0, 0, 0]),
])
def test_truncated_or_other_sync_frames_are_ignored(frame):
    assert parse(frame) is None


# ---------------------------------------------------------------- contacts and adverts

def test_contact_layout():
    c = CompanionClient("127.0.0.1", 0)._parse_contact(contact())
    assert c.public_key == KEY and c.name == "RptNorth" and c.type == 2
    assert c.last_advert == TS
    assert c.latitude == pytest.approx(40.0) and c.longitude == pytest.approx(-105.5)


def test_contact_name_fills_the_field():
    c = CompanionClient("127.0.0.1", 0)._parse_contact(contact(name=b"N" * 32))
    assert c.name == "N" * 32


def test_short_contact_is_skipped():
    client = CompanionClient("127.0.0.1", 0)
    assert client._parse_contact(contact()[:143]) is None
    assert client._parse_contact(contact()[:144]) is not None     # last-modified is optional


def test_advert_push_reads_only_the_key():
    client = CompanionClient("127.0.0.1", 0)
    a = client._parse_advert(bytes([0x80]) + KEY + b"rest")
    assert a.public_key == KEY and a.raw == KEY + b"rest" and a.name == ""
    assert client._parse_advert(bytes([0x80]) + KEY[:31]) is None


# ---------------------------------------------------------------- reader loop

class Loop:
    """A client whose reader loop is fed by hand."""

    def __init__(self):
        self.client = CompanionClient("127.0.0.1", 0)
        self.reader = asyncio.StreamReader()
        self.client._reader = self.reader
        self.raw, self.adverts = [], []
        self.client.on_raw_frame = self._raw
        self.client.on_advert = self._advert
        self.task = asyncio.ensure_future(self.client._reader_loop())

    async def _raw(self, frame, snr, rssi):
        self.raw.append((frame, snr, rssi))

    async def _advert(self, advert):
        self.adverts.append(advert)

    def responses(self):
        q, out = self.client._responses, []
        while not q.empty():
            out.append(q.get_nowait())
        return out

    async def settle(self):
        for _ in range(10):
            await asyncio.sleep(0)

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


@pytest.fixture
async def loop():
    lp = Loop()
    yield lp
    await lp.close()


async def test_frame_split_byte_by_byte(loop):
    data = wire(bytes([0, 7, 7]))
    for b in data[:-1]:
        loop.reader.feed_data(bytes([b]))
        await loop.settle()
        assert loop.responses() == []
    loop.reader.feed_data(data[-1:])
    await loop.settle()
    assert loop.responses() == [bytes([0, 7, 7])]


async def test_split_inside_the_length_field(loop):
    data = wire(b"\x12" + b"n" * 300)                   # length > 255: both bytes matter
    loop.reader.feed_data(data[:2])
    await loop.settle()
    loop.reader.feed_data(data[2:])
    await loop.settle()
    assert loop.responses() == [b"\x12" + b"n" * 300]


async def test_many_frames_in_one_read_route_in_order(loop):
    log_rx = bytes([0x88, snr_byte(-2.5), struct.pack("b", -101)[0]]) + b"RAW"
    advert = bytes([0x8A]) + KEY
    loop.reader.feed_data(wire(b"\x00") + wire(log_rx) + wire(b"\x06abc") + wire(advert)
                          + wire(b"\x01\x02"))
    await loop.settle()
    assert loop.responses() == [b"\x00", b"\x06abc", b"\x01\x02"]
    assert loop.raw == [(b"RAW", -2.5, -101)]
    assert [a.public_key for a in loop.adverts] == [KEY]


async def test_empty_frames_are_skipped(loop):
    loop.reader.feed_data(wire(b"") + wire(b"\x00") + wire(b""))
    await loop.settle()
    assert loop.responses() == [b"\x00"] and not loop.task.done()


async def test_msg_waiting_is_a_doorbell_not_a_response(loop):
    loop.reader.feed_data(wire(bytes([0x83])))
    await loop.settle()
    assert loop.client._msg_waiting.is_set() and loop.responses() == []


async def test_unknown_and_short_pushes_never_reach_the_command_path(loop):
    loop.reader.feed_data(wire(bytes([0x82, 1, 2])) + wire(bytes([0x88, 1]))
                          + wire(bytes([0x80]) + KEY[:5]) + wire(b"\x00"))
    await loop.settle()
    assert loop.responses() == [b"\x00"]
    assert loop.raw == [] and loop.adverts == []


async def test_a_failing_push_handler_does_not_kill_the_reader(loop):
    async def boom(*_):
        raise RuntimeError("handler bug")

    loop.client.on_raw_frame = boom
    loop.reader.feed_data(wire(bytes([0x88, 0, 0]) + b"x") + wire(b"\x00"))
    await loop.settle()
    assert loop.responses() == [b"\x00"] and not loop.task.done()


async def test_bad_prefix_is_a_protocol_error(loop):
    loop.reader.feed_data(wire(b"\x00") + b"\x3c\x01\x00\x00")
    await loop.settle()
    assert loop.responses() == [b"\x00"]
    assert loop.task.done()
    with pytest.raises(CompanionProtocolError):
        loop.task.result()


async def test_truncated_frame_then_eof_ends_the_reader(loop):
    loop.reader.feed_data(wire(b"\x00abcdef")[:5])
    loop.reader.feed_eof()
    await loop.settle()
    assert loop.task.done() and loop.responses() == []
    with pytest.raises(asyncio.IncompleteReadError):
        loop.task.result()
