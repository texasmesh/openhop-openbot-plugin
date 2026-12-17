"""The companion client over a real socket, against a scriptable fake companion.

The fake listens on 127.0.0.1, records every command the client sends and
answers from a per-command script, so these check the bytes on the wire, how
replies are matched to commands, and what happens when the link drops.

The client's own timers (2 s doorbell poll, 2..30 s reconnect backoff) are
shortened by ``fast`` only where a test needs a reconnect; it records the
backoff the client asked for, so the schedule is still checked.
"""

import asyncio
import struct
import time

import pytest

from openhop_openbot.mesh.companion import CompanionClient

from .test_companion_frames import KEY, PREFIX, chan_v3, contact, dm_v3, self_info, snr_byte

APP_START, SEND_TXT, SEND_CHAN, GET_CONTACTS, SET_TIME = 1, 2, 3, 4, 6
SELF_ADVERT, SET_NAME, SYNC, GET_CHANNEL, SET_CHANNEL = 7, 8, 10, 31, 32
SIGN_START, SIGN_DATA, SIGN_FINISH = 33, 34, 35
SET_SCOPE, SET_HASH_MODE, SEND_DATA = 54, 61, 62
OK, ERR, SENT, NO_MORE = b"\x00", b"\x01", b"\x06", b"\x0a"

CLOSE = object()                            # script item: drop the connection


def wire(payload: bytes) -> bytes:
    return b"\x3e" + struct.pack("<H", len(payload)) + payload


async def until(cond, timeout=2.0):
    """Wait for ``cond()`` without a fixed sleep."""
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in %ss" % timeout)
        await asyncio.sleep(0.005)


class Conn:
    def __init__(self, writer):
        self.writer = writer
        self.received = []                  # inbound payloads, in order
        self.closed = asyncio.Event()

    def cmds(self, *, sync=False):
        """Inbound payloads, without the idle SYNC_NEXT polling unless asked."""
        return [p for p in self.received if sync or p[:1] != bytes([SYNC])]


class FakeCompanion:
    """Answers APP_START with SELF_INFO, SYNC_NEXT from ``inbox``, the rest
    from ``script[code]`` (a callable payload -> items), else OK.

    An item is a payload (framed for you), ``bytes`` wrapped in a 1-tuple
    (written raw), or CLOSE."""

    def __init__(self, name=b"fakebot"):
        self.name = name
        self.script = {}
        self.inbox = []
        self.conns = []

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def close(self):
        for c in self.conns:
            c.writer.close()
        self.server.close()
        await self.server.wait_closed()

    @property
    def conn(self):
        return self.conns[-1]

    def answer(self, payload):
        code = payload[0]
        if code in self.script:
            return self.script[code](payload)
        if code == APP_START:
            return [self_info(name=self.name)]
        if code == SYNC:
            return [self.inbox.pop(0) if self.inbox else NO_MORE]
        return [OK]

    async def _serve(self, reader, writer):
        conn = Conn(writer)
        self.conns.append(conn)
        try:
            while True:
                head = await reader.readexactly(3)
                assert head[0] == 0x3C, "client sent a bad prefix"
                payload = await reader.readexactly(struct.unpack("<H", head[1:])[0])
                conn.received.append(payload)
                for item in self.answer(payload):
                    if item is CLOSE:
                        return
                    writer.write(item[0] if isinstance(item, tuple) else wire(item))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            conn.closed.set()
            writer.close()

    def push(self, payload):
        self.conn.writer.write(wire(payload))


@pytest.fixture
async def fake():
    f = await FakeCompanion().start()
    yield f
    await f.close()


class Session:
    """A running client plus what its callbacks saw."""

    def __init__(self, port):
        self.client = CompanionClient("127.0.0.1", port)
        self.connects, self.messages, self.raw, self.data = 0, [], [], []
        self.client.on_connected = self._connected
        self.client.on_message = self._message
        self.client.on_raw_frame = self._raw
        self.client.on_channel_data = self._data
        self.task = None

    async def _connected(self):
        self.connects += 1

    async def _message(self, m):
        self.messages.append(m)

    async def _raw(self, frame, snr, rssi):
        self.raw.append((frame, snr, rssi))

    async def _data(self, *args):
        self.data.append(args)

    async def start(self, wait=True):
        self.task = asyncio.ensure_future(self.client.run())
        if wait:
            await until(self.client.is_connected)
        return self

    async def stop(self):
        await self.client.stop()
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


@pytest.fixture
async def session(fake):
    s = await Session(fake.port).start()
    yield s
    await s.stop()


@pytest.fixture
def fast(monkeypatch):
    """Shrink a client's backoff and doorbell waits; record the backoff asked."""
    real = asyncio.wait_for
    clients = {}

    async def wait_for(aw, timeout):
        owner = getattr(getattr(aw, "cr_frame", None), "f_locals", {}).get("self")
        for client, backoffs in clients.items():
            if owner is client._wake:
                backoffs.append(timeout)
                timeout = 0.001
            elif owner is client._msg_waiting:
                timeout = 0.01
        return await real(aw, timeout)

    monkeypatch.setattr(asyncio, "wait_for", wait_for)

    def register(client):
        clients[client] = []
        return clients[client]

    return register


# ---------------------------------------------------------------- handshake

async def test_handshake_speaks_app_target_v3_and_reads_self_info(fake, session):
    assert fake.conn.received[0] == bytes([APP_START, 3]) + bytes(6)
    assert session.client.self_info.name == "fakebot"
    assert session.client.self_info.public_key == KEY
    assert session.connects == 1
    # queued messages are drained right after connecting
    await until(lambda: bytes([SYNC]) in fake.conn.received)


async def test_inbound_frames_carry_the_0x3c_prefix_and_le_length(fake, session):
    raw = []
    real_write = session.client._writer.write
    session.client._writer.write = lambda b: (raw.append(b), real_write(b))
    await session.client.set_advert_name("n" * 31)
    assert raw[-1] == b"\x3c" + struct.pack("<H", 32) + bytes([SET_NAME]) + b"n" * 31


async def test_error_on_app_start_still_connects_without_self_info(fake):
    fake.script[APP_START] = lambda p: [ERR]
    s = await Session(fake.port).start()
    try:
        assert s.client.self_info is None and s.connects == 1
    finally:
        await s.stop()


async def test_on_connected_failure_does_not_drop_the_session(fake):
    s = Session(fake.port)

    async def boom():
        raise RuntimeError("slot push failed")

    s.client.on_connected = boom
    await s.start()
    try:
        assert await s.client.set_channel(1, "#bot", bytes(16))
        assert s.client.is_connected()
    finally:
        await s.stop()


# ---------------------------------------------------------------- command encoding

async def test_set_channel_bytes(fake, session):
    secret = bytes(range(16))
    assert await session.client.set_channel(3, "#bot", secret) is True
    assert fake.conn.cmds()[-1] == bytes([SET_CHANNEL, 3]) + b"#bot".ljust(32, b"\x00") + secret


async def test_set_channel_clamps_a_long_name_to_the_field(fake, session):
    assert await session.client.set_channel(1, "#" + "x" * 40, bytes(16))
    sent = fake.conn.cmds()[-1]
    assert len(sent) == 2 + 32 + 16 and sent[2:34] == ("#" + "x" * 31).encode()


@pytest.mark.xfail(strict=True, reason="set_channel slices the name at byte 32 and can cut "
                   "a UTF-8 codepoint in half; utf8_truncate exists for exactly this")
async def test_set_channel_never_tears_a_codepoint(fake, session):
    await session.client.set_channel(1, "#" + "é" * 20, bytes(16))
    name = fake.conn.cmds()[-1][2:34].rstrip(b"\x00")
    name.decode("utf-8")                                    # strict


async def test_set_channel_refused(fake, session):
    fake.script[SET_CHANNEL] = lambda p: [ERR]
    assert await session.client.set_channel(1, "#bot", bytes(16)) is False


async def test_set_device_time_bytes(fake, session):
    assert await session.client.set_device_time(TS := 1_700_000_123) is True
    assert fake.conn.cmds()[-1] == bytes([SET_TIME]) + struct.pack("<I", TS)
    before = int(time.time())
    await session.client.set_device_time()
    stamp = struct.unpack("<I", fake.conn.cmds()[-1][1:5])[0]
    assert before <= stamp <= int(time.time())


async def test_set_path_hash_mode_bytes(fake, session):
    for n in (1, 2, 3):
        assert await session.client.set_path_hash_mode(n)
        assert fake.conn.cmds()[-1] == bytes([SET_HASH_MODE, 0, n - 1])
    for bad in (0, 4):
        with pytest.raises(ValueError):
            await session.client.set_path_hash_mode(bad)


async def test_set_advert_name_bytes_and_limits(fake, session):
    assert await session.client.set_advert_name("  openbot  ")
    assert fake.conn.cmds()[-1] == bytes([SET_NAME]) + b"openbot"
    n = len(fake.conn.cmds())
    for bad in ("", "   ", "x" * 32, "é" * 16):
        with pytest.raises(ValueError):
            await session.client.set_advert_name(bad)
    assert len(fake.conn.cmds()) == n                       # nothing sent for a bad name


async def test_self_advert_flood_and_zero_hop(fake, session):
    assert await session.client.send_self_advert()
    assert await session.client.send_self_advert(flood=False)
    assert fake.conn.cmds()[-2:] == [bytes([SELF_ADVERT, 1]), bytes([SELF_ADVERT, 0])]


async def test_send_text_message_bytes(fake, session):
    before = int(time.time())
    assert await session.client.send_text_message(PREFIX + b"extra", "hi there") is True
    sent = fake.conn.cmds()[-1]
    assert sent[:3] == bytes([SEND_TXT, 0, 0])
    assert before <= struct.unpack("<I", sent[3:7])[0] <= int(time.time())
    assert sent[7:13] == PREFIX and sent[13:] == b"hi there"


async def test_send_text_message_pads_a_short_prefix_and_clamps_text(fake, session):
    fake.script[SEND_TXT] = lambda p: [SENT]
    assert await session.client.send_text_message(b"\xab\xcd", "é" * 100)
    sent = fake.conn.cmds()[-1]
    assert sent[7:13] == b"\xab\xcd" + bytes(4)
    assert sent[13:] == ("é" * 80).encode()                 # 160 bytes, whole codepoints


async def test_send_text_message_err(fake, session):
    fake.script[SEND_TXT] = lambda p: [ERR]
    assert await session.client.send_text_message(PREFIX, "hi") is False


async def test_send_channel_message_bytes(fake, session):
    assert await session.client.send_channel_message(2, "x" * 200) is True
    sent = fake.conn.cmds()[-1]
    assert sent[:3] == bytes([SEND_CHAN, 0, 2]) and sent[7:] == b"x" * 160
    fake.script[SEND_CHAN] = lambda p: [ERR]
    assert await session.client.send_channel_message(2, "hi") is False


async def test_send_channel_data_bytes(fake, session):
    assert await session.client.send_channel_data(4, 0x1234, b"\x01\x02") is True
    assert fake.conn.cmds()[-1] == bytes([SEND_DATA, 4, 0xFF, 0x34, 0x12, 1, 2])
    fake.script[SEND_DATA] = lambda p: [SENT]
    assert await session.client.send_channel_data(4, 1, b"") is True
    fake.script[SEND_DATA] = lambda p: [ERR]
    assert await session.client.send_channel_data(4, 1, b"") is False


# ---------------------------------------------------------------- flood scope

async def test_scoped_send_sets_then_clears_the_override(fake, session):
    key = bytes(range(100, 116))
    assert await session.client.send_channel_message(1, "hi", scope=key + b"ignored")
    cmds = fake.conn.cmds()[-3:]
    assert cmds[0] == bytes([SET_SCOPE, 0]) + key
    assert cmds[1][0] == SEND_CHAN
    assert cmds[2] == bytes([SET_SCOPE, 0])


async def test_unscoped_override_is_mode_1(fake, session):
    assert await session.client.send_channel_message(1, "hi", scope=b"")
    assert [c[:2] for c in fake.conn.cmds()[-3:]] == \
        [bytes([SET_SCOPE, 1]), bytes([SEND_CHAN, 0]), bytes([SET_SCOPE, 0])]


async def test_refused_scope_sends_nothing(fake, session):
    fake.script[SET_SCOPE] = lambda p: [ERR]
    assert await session.client.send_channel_message(1, "hi", scope=bytes(16)) is False
    assert [c[0] for c in fake.conn.cmds()].count(SEND_CHAN) == 0


async def test_scope_is_cleared_even_when_the_send_fails(fake, session):
    fake.script[SEND_CHAN] = lambda p: [ERR]
    assert await session.client.send_channel_message(1, "hi", scope=bytes(16)) is False
    assert fake.conn.cmds()[-1] == bytes([SET_SCOPE, 0])


# ---------------------------------------------------------------- channel slots

async def test_get_channel_name_empty_and_error(fake, session):
    def slot(p):
        idx = p[1]
        if idx == 9:
            return [ERR]
        name = {1: b"#bot", 2: b"Public"}.get(idx, b"")
        return [bytes([18, idx]) + name.ljust(32, b"\x00") + bytes(16)]

    fake.script[GET_CHANNEL] = slot
    assert await session.client.get_channel(1) == "#bot"
    assert await session.client.get_channel(2) == "Public"
    assert await session.client.get_channel(5) == ""          # empty slot: radio answered
    assert await session.client.get_channel(9) is None        # refused
    assert fake.conn.cmds()[-1] == bytes([GET_CHANNEL, 9])


async def test_get_channel_full_width_name(fake, session):
    fake.script[GET_CHANNEL] = lambda p: [bytes([18, p[1]]) + b"N" * 32 + bytes(16)]
    assert await session.client.get_channel(0) == "N" * 32


async def test_slot_writes_then_reads_round_trip(fake, session):
    slots = {}

    def put(p):
        slots[p[1]] = p[2:34]
        return [OK]

    fake.script[SET_CHANNEL] = put
    fake.script[GET_CHANNEL] = lambda p: [bytes([18, p[1]]) + slots.get(p[1], bytes(32))
                                          + bytes(16)]
    for idx, name in [(1, "#bot"), (2, "#openbot"), (39, "#weather")]:
        assert await session.client.set_channel(idx, name, bytes(16))
    names = [await session.client.get_channel(i) for i in (1, 2, 3, 39)]
    assert names == ["#bot", "#openbot", "", "#weather"]


# ---------------------------------------------------------------- correlation

async def test_a_stale_reply_ahead_of_ours_is_discarded(fake, session):
    # a late OK from some earlier, timed-out command arrives first
    fake.script[GET_CHANNEL] = lambda p: [OK, SENT, bytes([18, 1]) + b"#bot".ljust(48, b"\x00")]
    assert await session.client.get_channel(1) == "#bot"


async def test_stale_frames_are_bounded(fake, session):
    fake.script[GET_CHANNEL] = lambda p: [OK] * 5 + [bytes([18, 1]) + b"#bot".ljust(48, b"\0")]
    assert await session.client.get_channel(1) is None        # gave up after 4 unexpected


async def test_push_in_the_middle_of_a_reply_goes_to_its_callback(fake, session):
    log_rx = bytes([0x88, snr_byte(5.25), 0xA0]) + b"FRAME"
    fake.script[SET_CHANNEL] = lambda p: [log_rx, bytes([0x82, 1, 2, 3]), OK]
    assert await session.client.set_channel(1, "#bot", bytes(16)) is True
    assert session.raw == [(b"FRAME", 5.25, -96)]


async def test_reply_split_across_writes(fake, session):
    reply = wire(bytes([18, 1]) + b"#bot".ljust(48, b"\x00"))
    fake.script[GET_CHANNEL] = lambda p: [(reply[:1],), (reply[1:2],), (reply[2:20],),
                                          (reply[20:],)]
    assert await session.client.get_channel(1) == "#bot"


async def test_reply_and_next_push_in_one_write(fake, session):
    log_rx = bytes([0x88, 0, 0]) + b"X"
    fake.script[SELF_ADVERT] = lambda p: [(wire(OK) + wire(log_rx) + wire(log_rx),)]
    assert await session.client.send_self_advert()
    await until(lambda: len(session.raw) == 2)


async def test_concurrent_commands_each_get_their_own_reply(fake, session):
    replies = {1: b"#one", 2: b"#two", 3: b"#three"}
    fake.script[GET_CHANNEL] = lambda p: [bytes([18, p[1]]) + replies[p[1]].ljust(48, b"\0")]
    got = await asyncio.gather(*(session.client.get_channel(i) for i in (1, 2, 3, 1)))
    assert got == ["#one", "#two", "#three", "#one"]


async def test_command_times_out_when_the_companion_is_silent(fake, session):
    fake.script[GET_CHANNEL] = lambda p: []
    async with session.client._command_lock:
        with pytest.raises(asyncio.TimeoutError):
            await session.client._command(bytes([GET_CHANNEL, 1]), timeout=0.05)


@pytest.mark.xfail(strict=True, reason="sends call _command without `expected`, so a late "
                   "reply to an earlier command is taken as the send's result")
async def test_send_does_not_take_a_stale_reply_for_its_own(fake, session):
    # a CHANNEL_INFO that arrived after its get_channel gave up is still queued
    fake.script[SEND_TXT] = lambda p: [ERR]
    fake.push(bytes([18, 1]) + b"#bot".ljust(48, b"\x00"))
    await until(lambda: not session.client._responses.empty())
    assert await session.client.send_text_message(PREFIX, "hi") is False


# ---------------------------------------------------------------- message sync

async def test_doorbell_drains_every_waiting_message(fake, session):
    await until(lambda: bytes([SYNC]) in fake.conn.received)  # initial drain done
    fake.inbox += [chan_v3("bob: one"), dm_v3("two"), chan_v3("bob: three", chan=2)]
    fake.push(bytes([0x83]))
    # well inside the 2 s idle poll: the doorbell, not the poll, fetched these
    await until(lambda: len(session.messages) == 3, timeout=1.0)
    assert [m.text for m in session.messages] == ["bob: one", "two", "bob: three"]
    assert session.messages[1].sender_prefix == PREFIX
    assert session.messages[2].channel_idx == 2


async def test_messages_queued_before_connect_are_drained(fake):
    fake.inbox += [chan_v3("early 1"), chan_v3("early 2")]
    s = await Session(fake.port).start()
    try:
        await until(lambda: len(s.messages) == 2, timeout=1.0)
        assert fake.inbox == []
    finally:
        await s.stop()


async def test_channel_data_is_delivered_and_the_drain_continues(fake, session):
    await until(lambda: bytes([SYNC]) in fake.conn.received)
    data = bytes([27, snr_byte(-3.0), 0, 0, 5, 2]) + struct.pack("<H", 0xBEEF) + b"\x03abc"
    fake.inbox += [data, chan_v3("after")]
    fake.push(bytes([0x83]))
    await until(lambda: len(session.messages) == 1, timeout=1.0)
    assert session.data == [(5, 0xBEEF, b"abc", -3.0, 2)]
    assert session.messages[0].text == "after"


async def test_a_failing_message_handler_does_not_stop_the_drain(fake):
    s = Session(fake.port)
    seen = []

    async def picky(m):
        seen.append(m.text)
        if m.text == "bad":
            raise RuntimeError("handler bug")

    s.client.on_message = picky
    fake.inbox += [chan_v3("bad"), chan_v3("good")]
    await s.start()
    try:
        await until(lambda: seen == ["bad", "good"], timeout=1.0)
    finally:
        await s.stop()


async def test_unparseable_sync_frames_are_skipped(fake, session):
    await until(lambda: bytes([SYNC]) in fake.conn.received)
    fake.inbox += [chan_v3("")[:9], chan_v3("ok")]
    fake.push(bytes([0x83]))
    await until(lambda: len(session.messages) == 1, timeout=1.0)
    assert session.messages[0].text == "ok"


# ---------------------------------------------------------------- contacts

async def test_contact_walk(fake, session):
    fake.script[GET_CONTACTS] = lambda p: [
        b"\x02\x03\x00\x00\x00", contact(name=b"one"), bytes([0x88, 0, 0]) + b"x",
        contact(name=b"short")[:100], contact(name=b"two"), b"\x04",
    ]
    contacts = await session.client.get_contacts()
    assert [c.name for c in contacts] == ["one", "two"]
    assert fake.conn.cmds()[-1] == bytes([GET_CONTACTS])


async def test_contact_walk_without_start_frame(fake, session):
    fake.script[GET_CONTACTS] = lambda p: [contact(name=b"one"), b"\x04"]
    assert [c.name for c in await session.client.get_contacts()] == ["one"]


async def test_contact_walk_cut_off_raises(fake, session):
    fake.script[GET_CONTACTS] = lambda p: [b"\x02\x05\x00\x00\x00", contact(), CLOSE]
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(session.client.get_contacts(), 1.0)


# ---------------------------------------------------------------- signing

async def test_sign_streams_the_data_in_128_byte_chunks(fake, session):
    sig = bytes(range(64))
    fake.script[SIGN_START] = lambda p: [bytes([19])]
    fake.script[SIGN_FINISH] = lambda p: [bytes([20]) + sig]
    data = bytes(i & 0xFF for i in range(300))
    assert await session.client.sign(data) == sig
    cmds = fake.conn.cmds()[-5:]
    assert cmds[0] == bytes([SIGN_START]) and cmds[-1] == bytes([SIGN_FINISH])
    assert [c[0] for c in cmds[1:4]] == [SIGN_DATA] * 3
    assert b"".join(c[1:] for c in cmds[1:4]) == data
    assert [len(c) - 1 for c in cmds[1:4]] == [128, 128, 44]


async def test_sign_refusals(fake, session):
    fake.script[SIGN_START] = lambda p: [ERR]
    assert await session.client.sign(b"data") is None
    assert fake.conn.cmds()[-1] == bytes([SIGN_START])        # stopped at once

    fake.script[SIGN_START] = lambda p: [bytes([19])]
    fake.script[SIGN_DATA] = lambda p: [ERR]
    assert await session.client.sign(b"x" * 200) is None
    assert [c[0] for c in fake.conn.cmds()].count(SIGN_FINISH) == 0

    fake.script[SIGN_DATA] = lambda p: [OK]
    fake.script[SIGN_FINISH] = lambda p: [bytes([20]) + bytes(63)]
    assert await session.client.sign(b"x") is None            # short signature


# ---------------------------------------------------------------- link loss

async def test_drop_mid_command_fails_fast_and_so_does_the_next(fake, session):
    fake.script[GET_CHANNEL] = lambda p: [CLOSE]
    t0 = time.monotonic()
    with pytest.raises(ConnectionError):
        await session.client.get_channel(1)
    # the sentinel is re-armed: a second waiter does not burn its 10 s timeout
    with pytest.raises(ConnectionError):
        await session.client._command(bytes([GET_CHANNEL, 2]))
    assert time.monotonic() - t0 < 1.0


async def test_garbage_from_the_companion_fails_the_command(fake, session):
    fake.script[GET_CHANNEL] = lambda p: [(b"\x55\x01\x00\x00",)]
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(session.client.get_channel(1), 1.0)


async def test_truncated_reply_then_close_fails_the_command(fake, session):
    fake.script[GET_CHANNEL] = lambda p: [(wire(bytes([18, 1]) + bytes(48))[:10],), CLOSE]
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(session.client.get_channel(1), 1.0)


async def test_reconnects_after_the_companion_drops(fake, fast):
    s = Session(fake.port)
    backoffs = fast(s.client)
    await s.start()
    try:
        fake.conn.writer.close()                             # repeater restarted
        await until(lambda: len(fake.conns) == 2 and s.client.is_connected())
        assert s.connects == 2 and backoffs == [2]
        assert fake.conns[1].received[0][0] == APP_START
        assert await s.client.set_channel(1, "#bot", bytes(16))
        assert fake.conns[1].cmds()[-1][0] == SET_CHANNEL
        assert fake.conns[0].closed.is_set()
    finally:
        await s.stop()


async def test_reconnects_after_a_protocol_error(fake, fast):
    s = Session(fake.port)
    fast(s.client)
    await s.start()
    try:
        fake.conn.writer.write(b"\x00garbage")
        await until(lambda: len(fake.conns) == 2 and s.client.is_connected())
        assert await s.client.send_self_advert()
    finally:
        await s.stop()


async def test_failed_handshakes_do_not_leak_connections(fake, fast):
    fake.script[APP_START] = lambda p: [CLOSE]
    s = Session(fake.port)
    fast(s.client)
    await s.start(wait=False)
    try:
        await until(lambda: len(fake.conns) >= 3)
        assert not s.client.is_connected() and s.connects == 0
        del fake.script[APP_START]
        await until(s.client.is_connected)
        await until(lambda: all(c.closed.is_set() for c in fake.conns[:-1]))
        assert s.connects == 1
    finally:
        await s.stop()


async def test_backoff_doubles_to_a_30s_cap(fast):
    probe = await FakeCompanion().start()
    port = probe.port
    await probe.close()                                      # nothing listens here now
    s = Session(port)
    backoffs = fast(s.client)
    await s.start(wait=False)
    try:
        await until(lambda: len(backoffs) >= 7)
        assert backoffs[:7] == [2, 4, 8, 16, 30, 30, 30]
    finally:
        await s.stop()


@pytest.mark.xfail(strict=True, reason="run() resets `attempt` only when _session returns, "
                   "which it never does while running: every drop of a session that had "
                   "connected still grows the backoff, so after a few repeater restarts "
                   "each reconnect waits 30 s")
async def test_a_session_that_connected_resets_the_backoff(fake, fast):
    s = Session(fake.port)
    backoffs = fast(s.client)
    await s.start()
    try:
        for n in range(2, 5):
            fake.conn.writer.close()
            await until(lambda: len(fake.conns) == n and s.client.is_connected())
        assert backoffs == [2, 2, 2]
    finally:
        await s.stop()


# ---------------------------------------------------------------- retarget and stop

async def test_retarget_moves_a_live_session(fake, fast):
    other = await FakeCompanion(name=b"newbot").start()
    s = Session(fake.port)
    backoffs = fast(s.client)
    await s.start()
    try:
        assert s.client.retarget("127.0.0.1", str(other.port)) is True   # port may be a str
        await until(lambda: other.conns and s.client.is_connected())
        assert s.client.self_info.name == "newbot" and s.connects == 2
        await until(fake.conns[0].closed.is_set)
        assert backoffs == []                                # moved at once, no backoff
        assert await s.client.send_self_advert()
        assert other.conn.cmds()[-1][0] == SELF_ADVERT
    finally:
        await s.stop()
        await other.close()


async def test_retarget_wakes_a_backoff_wait(fake):
    probe = await FakeCompanion().start()
    dead = probe.port
    await probe.close()
    s = Session(dead)
    await s.start(wait=False)
    try:
        await asyncio.sleep(0.05)                            # first attempt refused, waiting 2 s
        assert not s.client.is_connected()
        t0 = time.monotonic()
        assert s.client.retarget("127.0.0.1", fake.port)
        await until(s.client.is_connected, timeout=1.0)
        assert time.monotonic() - t0 < 1.0
    finally:
        await s.stop()


async def test_retarget_to_the_same_address_keeps_the_session(fake, session):
    assert session.client.retarget("127.0.0.1", fake.port) is False
    assert session.client.retarget("127.0.0.1", str(fake.port)) is False
    assert await session.client.send_self_advert()
    assert len(fake.conns) == 1 and not fake.conn.closed.is_set()


async def test_stop_closes_the_socket(fake, session):
    await session.client.stop()
    await asyncio.wait_for(fake.conn.closed.wait(), 1.0)
    assert len(fake.conns) == 1


async def test_stop_during_backoff_returns_promptly():
    probe = await FakeCompanion().start()
    dead = probe.port
    await probe.close()
    c = CompanionClient("127.0.0.1", dead)
    task = asyncio.ensure_future(c.run())
    await asyncio.sleep(0.05)
    await c.stop()
    await asyncio.wait_for(task, 1.0)


async def test_commands_without_a_session_fail_cleanly():
    c = CompanionClient("127.0.0.1", 1)
    with pytest.raises(ConnectionError):
        await c.set_channel(1, "#bot", bytes(16))
