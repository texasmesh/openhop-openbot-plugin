"""Config: shipped defaults deep-merged with the operator's config.json.

Under the plugin manager, ``$OPENHOP_PLUGIN_DATA/config.json`` is the file
the Plugins page edits. Objects merge key by key; lists replace (a command
list in config.json is the whole command list, not additions to the
defaults). Validation is lenient by design: a bad entry is reported and
skipped, never fatal, so one typo in the UI cannot take the bot off the air.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import site
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

from .engine.bot import channel_matches
from .engine.schedule import Schedule

logger = logging.getLogger("openbot.config")

PLUGIN_ID = "openhop.openbot"
_DATA_REL = Path("share/openhop/plugins") / PLUGIN_ID / "config.default.json"
_HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")


def _default_paths() -> List[Path]:
    candidates = [Path(__file__).resolve().parent.parent / "config.default.json"]
    for base in (sys.prefix, getattr(sys, "base_prefix", None), site.USER_BASE):
        if base:
            candidates.append(Path(base) / _DATA_REL)
    return candidates


def defaults() -> Dict[str, Any]:
    for candidate in _default_paths():
        try:
            return json.loads(candidate.read_text())
        except (OSError, ValueError):
            continue
    logger.warning("shipped config.default.json not found; starting from an empty config")
    return {}


def deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def data_dir() -> Path:
    return Path(os.environ.get("OPENHOP_PLUGIN_DATA") or ".").resolve()


def default_config_path() -> Path:
    return data_dir() / "config.json"


def read_json(path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must hold a JSON object")
    return raw


# Sections read without their own type check: one of the wrong type is
# reported and replaced by the shipped default instead of failing the load.
_SECTION_SHAPES = {"node": dict, "scope": dict, "corescope": dict,
                   "channels": list, "commands": list, "announcements": list}


def _check_shapes(cfg: Dict[str, Any], problems: List[str]) -> None:
    shipped = None
    for key, shape in _SECTION_SHAPES.items():
        if key not in cfg or cfg[key] is None or isinstance(cfg[key], shape):
            continue
        if shipped is None:
            shipped = defaults()
        what = "an object" if shape is dict else "a list"
        problems.append(f"{key} must be {what}; using the defaults")
        cfg[key] = copy.deepcopy(shipped.get(key, shape()))


def validate(cfg: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Normalise ``cfg`` in place-ish; return (cfg, problems)."""
    problems: List[str] = []
    cfg = copy.deepcopy(cfg)
    _check_shapes(cfg, problems)

    chans = []
    seen_idx = set()
    for i, ch in enumerate(cfg.get("channels") or [], 1):
        try:
            idx = int(ch.get("idx"))
        except (TypeError, ValueError, AttributeError):
            # Name the entry, never print it: it may carry a private channel's secret.
            label = (str(ch.get("name") or "").strip() if isinstance(ch, dict) else "") or f"#{i}"
            problems.append(f"channel {label}: idx must be a number")
            continue
        name = str(ch.get("name") or "").strip()
        secret = str(ch.get("secret") or "").strip()
        if not 1 <= idx <= 39:
            problems.append(f"channel {name or idx}: idx must be 1-39 (0 is Public)")
            continue
        if idx in seen_idx:
            problems.append(f"channel {name}: slot {idx} used twice")
            continue
        if not name or (not name.startswith("#") and not _HEX32.match(secret)):
            problems.append(f"channel {name or idx}: needs a #name or a 32-hex secret")
            continue
        seen_idx.add(idx)
        chans.append({"idx": idx, "name": name, **({"secret": secret} if secret else {})})
    cfg["channels"] = chans

    from .mesh.discovery import valid_name
    join = []
    for n in _str_list(cfg.get("join")):
        if not valid_name(n):
            problems.append(f"join: {n!r} is not a hashtag channel (#name); skipped")
        elif n not in join:
            join.append(n)
    cfg["join"] = join

    cmds = []
    seen_ids, seen_trig = set(), set()
    for i, c in enumerate(cfg.get("commands") or []):
        if not isinstance(c, dict):
            problems.append(f"command #{i + 1}: not an object")
            continue
        trig = str(c.get("trigger") or "").strip()
        cid = str(c.get("id") or trig.lstrip("!/") or f"cmd{i + 1}")
        if not trig:
            problems.append(f"command {cid}: empty trigger")
            continue
        if cid in seen_ids or trig.lower() in seen_trig:
            problems.append(f"command {cid}: duplicate id or trigger {trig}")
            continue
        try:
            cooldown = max(0.0, float(c.get("cooldown_s") or 0))
        except (TypeError, ValueError):
            problems.append(f"command {cid}: bad cooldown_s")
            cooldown = 10.0
        y = c.get("yield")
        if y is not None and not isinstance(y, bool):
            problems.append(f"command {cid}: yield must be true, false or null (got {y!r}); "
                            "using the default")
            y = None
        dm = c.get("dm")
        if dm is not None and not isinstance(dm, bool):
            problems.append(f"command {cid}: dm must be true, false or null (got {dm!r}); "
                            "using the default")
            dm = None
        extra = {}
        if "enabled" in c and not isinstance(c["enabled"], bool):
            problems.append(f"command {cid}: enabled must be true or false (got "
                            f"{c['enabled']!r}); using {bool(c['enabled'])}")
            extra["enabled"] = bool(c["enabled"])
        seen_ids.add(cid)
        seen_trig.add(trig.lower())
        cmds.append({**c, **extra, "id": cid, "trigger": trig, "cooldown_s": cooldown,
                     "yield": y, "dm": dm})
    # Aliases second, so an alias can never take a later command's trigger.
    for c in cmds:
        aliases = []
        for alias in _str_list(c.get("aliases")):
            if alias.lower() in seen_trig:
                problems.append(f"command {c['id']}: alias {alias} is already a trigger or "
                                "alias; dropped")
                continue
            seen_trig.add(alias.lower())
            aliases.append(alias)
        c["aliases"] = aliases
    cfg["commands"] = cmds

    anns = []
    for i, a in enumerate(cfg.get("announcements") or []):
        if not isinstance(a, dict):
            problems.append(f"announcement #{i + 1}: must be an object; skipped")
            continue
        aid = str(a.get("id") or f"ann{i + 1}")
        try:
            Schedule.parse(str(a.get("schedule") or ""))
        except ValueError as exc:
            problems.append(f"announcement {aid}: {exc}")
            continue
        if not str(a.get("channel") or "").strip():
            problems.append(f"announcement {aid}: no channel")
            continue
        ann = {**a, "id": aid}
        ch = str(a.get("channel")).strip()
        if ch.isdigit():
            problems.append(f"announcement {aid}: channel must be a slot name, not a number; "
                            "disabled")
            ann["enabled"] = False
        elif any(channel_matches(p, ch) for p in _str_list(
                (cfg.get("scope") or {}).get("protected_channels"))):
            problems.append(f"announcement {aid}: {ch} is a protected channel, the bot never "
                            "sends there; disabled")
            ann["enabled"] = False
        anns.append(ann)
    cfg["announcements"] = anns

    _validate_moderation(cfg, problems)
    _validate_notify(cfg, problems)
    _validate_discovery(cfg, problems)
    _validate_privacy(cfg, problems)
    _validate_adverts(cfg, problems)
    _validate_weather(cfg, problems)
    _validate_satellites(cfg, problems)
    admins = []
    raw = cfg.get("admins")
    for i, a in enumerate(raw if isinstance(raw, list) else [], 1):
        if not isinstance(a, dict):
            problems.append(f"admins #{i}: must be an object with name and/or pubkey; skipped")
            continue
        name = str(a.get("name") or "").strip()[:32]
        key = str(a.get("pubkey") or "").strip().lower()
        if key and not (12 <= len(key) <= 64 and all(c in "0123456789abcdef" for c in key)):
            problems.append(f"admins #{i}: pubkey is not a public key (hex, 12+ digits); "
                            "skipped")
            continue
        if not name and not key:
            problems.append(f"admins #{i}: needs a name or a pubkey; skipped")
            continue
        admins.append({"name": name, "pubkey": key})
    cfg["admins"] = admins
    up = cfg.get("updates")
    up = up if isinstance(up, dict) else {}
    auto = up.get("auto", False)
    if not isinstance(auto, bool):
        problems.append(f"updates.auto must be true or false (got {auto!r}); using false")
        auto = False
    cfg["updates"] = {"auto": auto}
    act = cfg.get("active", True)
    if not isinstance(act, bool):
        problems.append(f"active must be true or false (got {act!r}); using true")
        act = True
    cfg["active"] = act

    from .mesh.etiquette import LIMITS
    for key, (default, lo, hi) in LIMITS.items():
        _number(cfg["limits"], key, default, lo, hi, "limits." + key, problems)
    from .engine import parts
    for key, (default, lo, hi) in parts.LIMITS.items():
        _number(cfg["limits"], key, default, lo, hi, "limits." + key, problems,
                integer=key in parts.INTEGER)

    hb = (cfg.get("node") or {}).get("path_hash_bytes")
    if hb not in (None, 1, 2, 3):
        problems.append(f"node.path_hash_bytes must be 1, 2 or 3 (got {hb!r})")
        cfg.setdefault("node", {})["path_hash_bytes"] = None

    from .mesh.airtime import DEFAULT_PREAMBLE, PREAMBLE_RANGE
    if isinstance(cfg.get("node"), dict):
        _number(cfg["node"], "preamble_symbols", DEFAULT_PREAMBLE, *PREAMBLE_RANGE,
                "node.preamble_symbols", problems, integer=True)

    name = str((cfg.get("node") or {}).get("name") or "").strip()
    if len(name.encode("utf-8")) > 31:
        problems.append("node.name is %d bytes; the radio keeps at most 31, so it is not "
                        "applied to the radio" % len(name.encode("utf-8")))

    from .services.shortener import CHOICES, CUSTOM, custom_base
    cs = cfg.get("corescope") or {}
    sh = cs.get("shortener")
    if sh not in (None, "") and str(sh).strip().lower() not in CHOICES:
        problems.append(f"corescope.shortener must be one of {', '.join(CHOICES)} (got {sh!r})")
    elif str(sh or "").strip().lower() == CUSTOM:
        try:
            custom_base(cs.get("shortener_url"))
        except ValueError as exc:
            problems.append(f"corescope.shortener_url: {exc}")

    if isinstance(cfg.get("corescope"), dict) and \
            not isinstance(cfg["corescope"].get("regions", True), bool):
        problems.append("corescope.regions must be true or false (got %r); using true"
                        % (cfg["corescope"]["regions"],))
        cfg["corescope"]["regions"] = True

    return cfg, problems


def _str_list(v: Any) -> List[str]:
    """A list of non-empty strings, from a list or a comma-separated string."""
    if isinstance(v, str):
        v = v.split(",")
    if not isinstance(v, (list, tuple)):
        return []
    return [str(x).strip() for x in v if str(x).strip()]


def _number(obj: Dict[str, Any], key: str, default: float, lo: float, hi: float,
            what: str, problems: List[str], integer: bool = False) -> float:
    """``obj[key]`` as a number in [lo, hi]; the default (with a problem) otherwise."""
    v = obj.get(key)
    if v is None or v == "":
        obj[key] = default
        return default
    try:
        if isinstance(v, bool):
            raise ValueError
        n = float(v)
        if not math.isfinite(n) or (integer and n != int(n)):
            raise ValueError
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        problems.append(f"{what} must be {lo:g}-{hi:g} (got {v!r}); using {default:g}")
        n = default
    obj[key] = int(n) if integer else n
    return obj[key]


def _validate_moderation(cfg: Dict[str, Any], problems: List[str]) -> None:
    """bans, limits.user_max_requests / user_window_s, auto_ban and nudges."""
    from .engine import moderation as mod
    from .engine.bot import chan_norm

    def section(key: str, kind: type, what: str) -> Any:
        v = cfg.get(key)
        if v is None and kind is list:
            return []                   # null is as good as an empty list
        if not isinstance(v, kind):
            problems.append(f"{key} must be {what}; ignored")
            return kind()
        return v

    # Every entry keeps its place, usable or not, so "ban #3" is the third
    # entry the operator wrote; compile_bans skips the unusable ones.
    bans = []
    for i, b in enumerate(section("bans", list, "a list"), 1):
        if isinstance(b, str):
            b = {"pattern": b}
        if not isinstance(b, dict):
            problems.append(f"ban #{i}: not an object; skipped")
            bans.append({"pattern": "", "enabled": False})
            continue
        rule = {**b, "pattern": str(b.get("pattern") or ""),
                "ignore_case": b.get("ignore_case", True) is not False,
                "enabled": b.get("enabled", True) is not False}
        why = mod.rule_problem(rule)
        if why is not None:
            problems.append(f"ban #{i} {rule['pattern']!r}: {why}; skipped")
        bans.append(rule)
    cfg["bans"] = bans

    limits = cfg["limits"] = dict(section("limits", dict, "an object"))
    _number(limits, "user_max_requests", mod.USER_MAX_REQUESTS, 0, 1000,
            "limits.user_max_requests", problems, integer=True)
    _number(limits, "user_window_s", mod.USER_WINDOW_S, *mod.WINDOW_S_RANGE,
            "limits.user_window_s", problems)

    ab = {**mod.AUTO_BAN_DEFAULTS, **section("auto_ban", dict, "an object")}
    ab["enabled"] = ab.get("enabled") is True
    _number(ab, "strikes", mod.AUTO_BAN_DEFAULTS["strikes"], *mod.STRIKES_RANGE,
            "auto_ban.strikes", problems, integer=True)
    _number(ab, "window_s", mod.AUTO_BAN_DEFAULTS["window_s"], *mod.WINDOW_S_RANGE,
            "auto_ban.window_s", problems)
    _number(ab, "ban_h", mod.AUTO_BAN_DEFAULTS["ban_h"], *mod.BAN_H_RANGE,
            "auto_ban.ban_h", problems)
    cfg["auto_ban"] = ab
    if ab["enabled"] and not limits.get("user_max_requests"):
        problems.append("auto_ban counts refusals by the per-sender cap, which is off "
                        "(limits.user_max_requests 0): nobody will be banned")

    protected = {chan_norm(c) for c in _str_list((cfg.get("scope") or {}).get(
        "protected_channels"))}
    nudges, seen = [], set()
    for i, n in enumerate(section("nudges", list, "a list"), 1):
        if not isinstance(n, dict):
            problems.append(f"nudge #{i}: not an object")
            continue
        ch = str(n.get("channel") or "").strip()
        if not ch:
            problems.append(f"nudge #{i}: no channel")
            continue
        if chan_norm(ch) in protected:
            problems.append(f"nudge for {ch}: protected channel, the bot never sends there; "
                            "skipped")
            continue
        if chan_norm(ch) in seen:
            problems.append(f"nudge for {ch}: a channel can have only one; skipped")
            continue
        rule = {**mod.NUDGE_DEFAULTS, **n, "channel": ch,
                "enabled": n.get("enabled", True) is not False}
        rule["text"] = str(rule.get("text") or "").strip()
        if not rule["text"]:
            problems.append(f"nudge for {ch}: empty text; skipped")
            continue
        region = str(rule.get("region") or "").strip()
        if region not in ("", "*"):
            from .mesh.frames import canonical_region, region_key
            try:
                region_key(region)
                region = canonical_region(region)
            except ValueError:
                problems.append(f"nudge for {ch}: region {region!r} has no key; using the "
                                "companion default")
                region = ""
        rule["region"] = region
        what = f"nudge for {ch}:"
        _number(rule, "per_sender", mod.NUDGE_DEFAULTS["per_sender"], *mod.PER_SENDER_RANGE,
                what + " per_sender", problems, integer=True)
        _number(rule, "per_channel", mod.NUDGE_DEFAULTS["per_channel"],
                *mod.PER_CHANNEL_RANGE, what + " per_channel", problems, integer=True)
        _number(rule, "window_h", mod.NUDGE_DEFAULTS["window_h"], *mod.WINDOW_H_RANGE,
                what + " window_h", problems)
        seen.add(chan_norm(ch))
        nudges.append(rule)
    cfg["nudges"] = nudges


MESSAGE_TEXT_DAYS_RANGE = (0, 30)
USAGE_SENDER_DAYS_RANGE = (0, 366)
USAGE_SENDER_DAYS_DEFAULT = 366


def _validate_privacy(cfg: Dict[str, Any], problems: List[str]) -> None:
    """privacy.message_text_days: how many days the text of received messages is kept,
    0-30. 0 (the default) keeps no text at all: messages are still counted (sender,
    time, channel, hops) for !me, !stats and the usage charts, but their words are
    never stored. Only !lastmsg needs text.

    privacy.usage_sender_days: how many days a requester's name is kept on the
    usage and nudge records, 0-366 (366, the default, keeps it as long as the
    record). Older rows keep their counts for the charts, without the name."""
    p = cfg.get("privacy")
    if not isinstance(p, dict):
        if p is not None:
            problems.append("privacy must be an object; using the defaults")
        p = {}
    out: Dict[str, Any] = {"message_text_days": p.get("message_text_days", 0)}
    _number(out, "message_text_days", 0, *MESSAGE_TEXT_DAYS_RANGE,
            "privacy.message_text_days", problems, integer=True)
    out["usage_sender_days"] = p.get("usage_sender_days", USAGE_SENDER_DAYS_DEFAULT)
    _number(out, "usage_sender_days", USAGE_SENDER_DAYS_DEFAULT, *USAGE_SENDER_DAYS_RANGE,
            "privacy.usage_sender_days", problems, integer=True)
    cfg["privacy"] = out


ADVERT_MODES = ("off", "zero_hop", "flood")
ADVERT_DEFAULTS = {"mode": "flood", "interval_h": 24}
ADVERT_INTERVAL_H_RANGE = (6, 168)


def _validate_adverts(cfg: Dict[str, Any], problems: List[str]) -> None:
    """adverts: the bot advertises itself on a schedule so people can add it as
    a contact. mode is off, zero_hop (direct neighbours) or flood (the whole
    mesh); interval_h is 6-168 hours between adverts (24 by default)."""
    a = cfg.get("adverts")
    if not isinstance(a, dict):
        if a is not None:
            problems.append("adverts must be an object; using the defaults")
        a = {}
    mode = a.get("mode", ADVERT_DEFAULTS["mode"])
    if mode not in ADVERT_MODES:
        problems.append("adverts.mode must be off, zero_hop or flood (got %r); using %s"
                        % (mode, ADVERT_DEFAULTS["mode"]))
        mode = ADVERT_DEFAULTS["mode"]
    out: Dict[str, Any] = {"mode": mode,
                           "interval_h": a.get("interval_h", ADVERT_DEFAULTS["interval_h"])}
    _number(out, "interval_h", ADVERT_DEFAULTS["interval_h"], *ADVERT_INTERVAL_H_RANGE,
            "adverts.interval_h", problems)
    cfg["adverts"] = out


def _validate_discovery(cfg: Dict[str, Any], problems: List[str]) -> None:
    """discovery: enabled, corescope (bools), admins (hex keys of 12+ digits),
    names (hashtag channel names). Bad entries are reported and dropped."""
    from .mesh.discovery import valid_name

    d = cfg.get("discovery")
    if not isinstance(d, dict):
        if d is not None:
            problems.append("discovery must be an object; using the defaults")
        d = {}
    out: Dict[str, Any] = {}
    for key in ("enabled", "corescope"):
        v = d.get(key, True)
        if not isinstance(v, bool):
            problems.append(f"discovery.{key} must be true or false (got {v!r}); using true")
            v = True
        out[key] = v
    admins = []
    for a in _str_list(d.get("admins")):
        a = a.lower()
        if len(a) >= 12 and len(a) <= 64 and all(c in "0123456789abcdef" for c in a):
            admins.append(a)
        else:
            problems.append(f"discovery.admins: {a!r} is not a public key (hex, 12+ digits); "
                            "skipped")
    out["admins"] = admins
    names = []
    for n in _str_list(d.get("names")):
        if valid_name(n):
            names.append(valid_name(n))
        else:
            problems.append(f"discovery.names: {n!r} is not a channel name (#name); skipped")
    out["names"] = names
    cfg["discovery"] = out


ZONE_RE = re.compile(r"^[A-Z]{2}[CZ][0-9]{3}$")
ZONES_MAX = 30
ZONE_NAME_MAX = 60
CONTACT_MAX = 100
SEVERITIES = ("Extreme", "Severe", "Moderate", "Minor")
_NAME_OK = re.compile(r"[^A-Za-z0-9 ,.;:/()'&-]")


def _clean_name(raw: Any) -> str:
    """A zone name as it can go on air (services/nws.py clean): accents become their
    base letters ("Doña Ana" -> "Dona Ana"), then only ASCII letters, digits, space
    and ,.;:/()'&- are kept."""
    t = unicodedata.normalize("NFKD", str(raw if raw is not None else ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = _NAME_OK.sub(" ", t)
    return " ".join(t.split())[:ZONE_NAME_MAX].strip()


def _validate_weather(cfg: Dict[str, Any], problems: List[str]) -> None:
    """weather.contact and weather.alerts. Bad values fall back to the defaults."""
    from .engine.bot import chan_norm
    from .mesh.frames import region_key

    w = cfg.get("weather")
    if not isinstance(w, dict):
        if w is not None:
            problems.append("weather must be an object; using the defaults")
        w = {}
    cfg["weather"] = w
    contact = w.get("contact")
    if contact is None:
        contact = ""
    if not isinstance(contact, str):
        problems.append("weather.contact must be text; using none")
        contact = ""
    elif any(unicodedata.category(c).startswith("C") for c in contact):
        problems.append("weather.contact must not contain line breaks or control characters; "
                        "using none")
        contact = ""
    elif len(contact) > CONTACT_MAX:
        problems.append(f"weather.contact is {len(contact)} characters; at most {CONTACT_MAX}; "
                        "using none")
        contact = ""
    w["contact"] = contact

    a = w.get("alerts")
    if not isinstance(a, dict):
        if a is not None:
            problems.append("weather.alerts must be an object; using the defaults")
        a = {}
    w["alerts"] = a
    if not isinstance(a.get("enabled"), bool):
        if a.get("enabled") is not None:
            problems.append(f"weather.alerts.enabled must be true or false (got "
                            f"{a.get('enabled')!r}); using false")
        a["enabled"] = False
    if not isinstance(a.get("include_own_position"), bool):
        if a.get("include_own_position") is not None:
            problems.append("weather.alerts.include_own_position must be true or false "
                            f"(got {a.get('include_own_position')!r}); using true")
        a["include_own_position"] = True

    ch = a.get("channel")
    ch = "" if ch is None else ch
    if not isinstance(ch, str):
        problems.append("weather.alerts.channel must be a slot name; using none")
        ch = ""
    ch = ch.strip()
    protected = _str_list((cfg.get("scope") or {}).get("protected_channels"))
    if ch.isdigit():
        problems.append("weather.alerts.channel must be a slot name, not a number; using none")
        ch = ""
    elif ch and any(channel_matches(p, ch) or chan_norm(p) == chan_norm(ch)
                    for p in protected):
        problems.append(f"weather.alerts.channel {ch}: protected channel, the bot never sends "
                        "there; using none")
        ch = ""
    a["channel"] = ch

    region = a.get("region")
    region = "" if region is None else region
    if not isinstance(region, str):
        problems.append("weather.alerts.region must be a #name; using none")
        region = ""
    region = region.strip()
    if region == "*" or (region and not region.startswith("#")):
        problems.append(f"weather.alerts.region {region!r} must be empty or a #name; using none")
        region = ""
    elif region:
        try:
            region_key(region)
        except ValueError:
            problems.append(f"weather.alerts.region {region!r} has no key; using none")
            region = ""
    a["region"] = region

    raw = a.get("zones")
    if raw is not None and not isinstance(raw, list):
        problems.append("weather.alerts.zones must be a list; ignored")
        raw = []
    zones, seen = [], set()
    for i, z in enumerate(raw or [], 1):
        if isinstance(z, str):
            z = {"code": z, "name": z}
        if not isinstance(z, dict):
            problems.append(f"weather.alerts.zones #{i}: not a zone; skipped")
            continue
        code = str(z.get("code") or "").strip().upper()
        if not ZONE_RE.match(code):
            problems.append(f"weather.alerts.zones #{i}: {_clean_name(code)!r} is not a zone "
                            "code (like TXC113 or TXZ104); skipped")
            continue
        if code in seen:
            continue
        if len(zones) >= ZONES_MAX:
            problems.append(f"weather.alerts.zones: at most {ZONES_MAX}; the rest are skipped")
            break
        seen.add(code)
        zones.append({"code": code, "name": _clean_name(z.get("name")) or code})
    a["zones"] = zones

    sev = a.get("severities")
    if sev is None:
        sev = []
    elif not isinstance(sev, list):
        problems.append("weather.alerts.severities must be a list; using the defaults")
        sev = []
    good = [s for s in SEVERITIES if s in {str(x).strip().title() for x in sev}]
    if len(good) != len({str(x).strip().title() for x in sev}) and sev:
        problems.append("weather.alerts.severities: only Extreme, Severe, Moderate and Minor "
                        "count; using the defaults")
        good = []
    a["severities"] = good or ["Extreme", "Severe"]
    a["events"] = _alert_events(a.get("events"), problems)
    _number(a, "max_per_hour", 4, 1, 12, "weather.alerts.max_per_hour", problems, integer=True)


def _alert_events(raw: Any, problems: List[str]) -> List[str]:
    """weather.alerts.events: official NWS event names, matched without regard
    to case or spacing and stored as NWS writes them, sorted. Empty = the
    severities decide."""
    from .services.nws_events import EVENTS

    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append("weather.alerts.events must be a list of event names; using none "
                        "(the severities decide)")
        return []
    canon = {" ".join(e.split()).lower(): e for e in EVENTS}
    out, bad = set(), 0
    for x in raw:
        name = canon.get(" ".join(x.split()).lower()) if isinstance(x, str) else None
        if name is None:
            bad += 1
        else:
            out.add(name)
    if bad:
        problems.append(f"weather.alerts.events: {bad} not an NWS event name; skipped"
                        + ("" if out else " (none left, so the severities decide)"))
    return sorted(out)


SAT_ALIASES_MAX = 50
SAT_ALIAS_LEN = 24


def _validate_satellites(cfg: Dict[str, Any], problems: List[str]) -> None:
    """satellites (!sat): pass search settings and the sysop's short names.
    Alias names are stored normalised (lowercase, no spaces, dashes or
    underscores), the form !sat looks them up in."""
    from .services.satellites import NORAD_MAX, norm

    s = cfg.get("satellites")
    if not isinstance(s, dict):
        if s is not None:
            problems.append("satellites must be an object; using the defaults")
        s = {}
    cfg["satellites"] = s
    _number(s, "min_elevation_deg", 10, 0, 60, "satellites.min_elevation_deg", problems,
            integer=True)
    _number(s, "hours", 48, 6, 72, "satellites.hours", problems, integer=True)
    raw = s.get("aliases")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        problems.append("satellites.aliases must be an object of name: NORAD number; ignored")
        raw = {}
    out: Dict[str, int] = {}
    for k, v in raw.items():
        name = norm(k)
        if not name or len(name) > SAT_ALIAS_LEN or not name.isalnum() or not name.isascii():
            problems.append(f"satellites.aliases: {_clean_name(str(k))!r} is not a short name "
                            f"(letters and digits, at most {SAT_ALIAS_LEN}); skipped")
            continue
        try:
            if isinstance(v, bool):
                raise ValueError
            n = int(str(v).strip())
        except (TypeError, ValueError):
            n = 0
        if not 0 < n <= NORAD_MAX:
            problems.append(f"satellites.aliases.{name}: {v!r} is not a NORAD number; skipped")
            continue
        if len(out) >= SAT_ALIASES_MAX:
            problems.append(f"satellites.aliases: at most {SAT_ALIASES_MAX}; the rest are skipped")
            break
        out[name] = n
    s["aliases"] = out


def _validate_notify(cfg: Dict[str, Any], problems: List[str]) -> None:
    """notify: destinations (channel slots, admin DMs by public key, webhooks),
    each notification's settings, quiet hours and the hourly cap. Bad
    destinations are reported and skipped; a bad setting falls back to the
    shipped one."""
    from .engine.bot import chan_norm
    from .engine.notify import (EVERY_S_RANGE, MAX_PER_HOUR, MAX_PER_HOUR_RANGE, NOTICES,
                                QUIET_MODES, WEBHOOK_PER_HOUR, notice_defaults, text_problem)
    from .mesh.frames import canonical_region, region_key
    from .services.webhook import FORMATS as WEBHOOK_FORMATS, NAME_MAX, check_url, host_of

    n = cfg.get("notify")
    if n is None:
        n = {}
    elif not isinstance(n, dict):
        problems.append("notify must be an object; ignored")
        n = {}
    protected = {chan_norm(c) for c in _str_list((cfg.get("scope") or {}).get(
        "protected_channels"))}
    # A notification is sent only to the slot with exactly this name, case
    # aside (hub._send_notify): '#openbot' and a private 'openbot' are two
    # destinations, and 'bot' is not '#bot'. ``known`` is for telling the
    # operator when a name only nearly matches a configured channel.
    known = {str(c.get("name") or "").strip().lower()
             for c in cfg.get("channels") or [] if isinstance(c, dict)}
    known |= {str(j).strip().lower() for j in cfg.get("join") or [] if isinstance(j, str)}
    known.discard("")

    raw = n.get("targets")
    if raw is not None and not isinstance(raw, list):
        problems.append("notify.targets must be a list; ignored")
        raw = []
    targets, seen = [], set()
    for i, t in enumerate(raw or [], 1):
        kind = t.get("kind") if isinstance(t, dict) else None
        if kind == "channel":
            ch = str(t.get("channel") or "").strip()
            if not ch:
                problems.append(f"notify target #{i}: no channel; skipped")
                continue
            if ch.isdigit():
                problems.append(f"notify target #{i}: channel must be a slot name, not a "
                                "number; skipped")
                continue
            if chan_norm(ch) in protected:
                problems.append(f"notify target {ch}: protected channel, the bot never sends "
                                "there; skipped")
                continue
            region = str(t.get("region") or "").strip()
            if region not in ("", "*"):
                try:
                    region_key(region)
                    region = canonical_region(region)
                except ValueError:
                    problems.append(f"notify target {ch}: region {region!r} has no key; using "
                                    "the companion default")
                    region = ""
            key = ("channel", ch.lower())
            entry = {"kind": "channel", "channel": ch, "region": region}
            near = sorted(k for k in known if chan_norm(k) == chan_norm(ch))
            if ch.lower() not in known and near and ("channel", ch.lower()) not in seen:
                problems.append(f"notify target {ch}: no channel is named exactly that; "
                                f"{near[0]} is a different channel, and a notification "
                                f"for {ch} is not sent to it")
        elif kind == "dm":
            pk = str(t.get("pubkey") or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", pk):
                problems.append(f"notify target #{i}: admin key {pk[:16]!r} must be the "
                                "contact's full 64-hex public key; skipped")
                continue
            name = str(t.get("name") or "").strip()[:32]
            key = ("dm", pk)
            entry = {"kind": "dm", "pubkey": pk, "name": name}
        elif kind == "webhook":
            # The URL is a secret (it carries the token): problems name the target
            # by its label or position, never the address.
            name = str(t.get("name") or "").strip()[:NAME_MAX]
            who = name or f"#{i}"
            url = check_url(t.get("url"))
            if url is None:
                problems.append(f"notify webhook {who}: url must be an https:// address with a "
                                "host, no user:password@, and at most 500 characters; skipped")
                continue
            fmt = t.get("format", "generic")
            if fmt not in WEBHOOK_FORMATS:
                problems.append(f"notify webhook {who}: format must be one of "
                                f"{', '.join(WEBHOOK_FORMATS)}; using generic")
                fmt = "generic"
            key = ("webhook", url)
            entry = {"kind": "webhook", "name": name or host_of(url)[:NAME_MAX], "url": url,
                     "format": fmt}
        else:
            problems.append(f"notify target #{i}: kind must be channel, dm or webhook (got "
                            f"{kind if isinstance(t, dict) else t!r}); skipped")
            continue
        if key in seen:
            label = f" ({entry['name']})" if entry["kind"] == "webhook" else ""
            problems.append(f"notify target #{i}{label}: listed twice; skipped")
            continue
        seen.add(key)
        who = entry.get("channel") or entry.get("name") or f"#{i}"
        entry["id"] = t.get("id")
        default = t.get("default")
        if default is not None and not isinstance(default, bool):
            # "false" or 0 must not make a destination take everything
            problems.append(f"notify target {who}: default must be true or false "
                            f"(got {default!r}); not a default destination")
            default = False
        entry["default"] = default is not False
        entry["max_per_hour"] = t.get("max_per_hour")
        if kind == "webhook":       # its own cap always applies; 0 is not "none"
            _number(entry, "max_per_hour", WEBHOOK_PER_HOUR, 1, MAX_PER_HOUR_RANGE[1],
                    f"notify target {who}: max_per_hour", problems, integer=True)
        else:
            _number(entry, "max_per_hour", 0, 0, MAX_PER_HOUR_RANGE[1],
                    f"notify target {who}: max_per_hour", problems, integer=True)
        targets.append(entry)
    # Every destination has an id, which a notification's ``to`` refers to. One
    # that is missing, malformed or taken gets the first free ``tN``: never an
    # id some notification still names (targets rewritten by a script, say),
    # which would send that notification to a destination nobody picked for it.
    named = {str(x) for r in (n.get("notices") or {}).values() if isinstance(r, dict)
             and isinstance(r.get("to"), list) for x in r["to"]} \
        if isinstance(n.get("notices"), dict) else set()
    ids = set()
    for t in targets:
        tid = t["id"]
        if isinstance(tid, str) and re.fullmatch(r"[a-z0-9_-]{1,16}", tid) and tid not in ids:
            ids.add(tid)
        else:
            t["id"] = None
    for t in targets:
        if t["id"] is None:
            k = 1
            while f"t{k}" in ids or f"t{k}" in named:
                k += 1
            t["id"] = f"t{k}"
            ids.add(t["id"])

    raw_n = n.get("notices")
    if raw_n is not None and not isinstance(raw_n, dict):
        problems.append("notify.notices must be an object; ignored")
        raw_n = {}
    raw_n = raw_n or {}
    for k in raw_n:
        if k not in NOTICES:
            problems.append(f"notify.notices.{k}: no such notification; ignored")
    notices: Dict[str, Any] = {}
    for k, notice in NOTICES.items():
        s, r = notice_defaults(notice), raw_n.get(k)
        what = f"notify.notices.{k}"
        if r is None:
            r = {}
        elif not isinstance(r, dict):
            problems.append(f"{what} must be an object; ignored")
            r = {}
        s["enabled"] = r.get("enabled") is True
        to = r.get("to")
        if to is not None and not isinstance(to, list):
            # as for an id that is gone: never on to the default destinations
            problems.append(f"{what}.to must be a list of destination ids"
                            + ("; the notification is switched off" if s["enabled"] else ""))
            s["enabled"] = False
            to = []
        to = [str(x) for x in to or []]
        s["to"] = [x for x in dict.fromkeys(to) if x in ids]
        gone = [x for x in dict.fromkeys(to) if x not in ids]
        if gone:
            # Never fall back to the default destinations: that could put an
            # ops notice on a channel the operator did not choose for it.
            off = not s["to"] and s["enabled"]
            problems.append(f"{what}.to: no destination {', '.join(map(repr, gone))}"
                            + ("; the notification is switched off" if off else "; skipped"))
            if not s["to"]:
                s["enabled"] = False
        s["max_per_hour"] = r.get("max_per_hour", notice.per_hour)
        _number(s, "max_per_hour", notice.per_hour, 0, MAX_PER_HOUR_RANGE[1],
                f"{what}.max_per_hour", problems, integer=True)
        if notice.every_s is not None:
            s["every_s"] = r.get("every_s", notice.every_s)
            _number(s, "every_s", notice.every_s, *EVERY_S_RANGE, f"{what}.every_s", problems,
                    integer=True)
        quiet = r.get("quiet", "hold")
        if quiet not in QUIET_MODES:
            problems.append(f"{what}.quiet must be one of {', '.join(QUIET_MODES)} "
                            f"(got {quiet!r}); using hold")
            quiet = "hold"
        s["quiet"] = quiet
        text = r.get("text", "")
        if not isinstance(text, str):
            problems.append(f"{what}.text must be text; using the shipped wording")
            text = ""
        text = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", text).split())
        why = text_problem(k, text) if text else None
        if why:
            problems.append(f"{what}.text {why}; using the shipped wording")
            text = ""
        s["text"] = text
        notices[k] = s

    q = n.get("quiet_hours")
    quiet_hours = {"enabled": False, "start": "22:00", "end": "07:00"}
    if q is not None and not isinstance(q, dict):
        problems.append("notify.quiet_hours must be an object; ignored")
    elif q:
        times = []
        for key in ("start", "end"):
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(q.get(key) or "").strip())
            times.append("%02d:%s" % (int(m.group(1)), m.group(2))
                         if m and int(m.group(1)) <= 23 and int(m.group(2)) <= 59 else None)
        if None in times:
            problems.append("notify.quiet_hours: start and end must be times like 22:00; "
                            "quiet hours are off")
        elif times[0] == times[1]:
            problems.append("notify.quiet_hours: start and end are the same; quiet hours "
                            "are off")
            quiet_hours.update(start=times[0], end=times[1])
        else:
            quiet_hours = {"enabled": q.get("enabled") is True, "start": times[0],
                           "end": times[1]}

    out = {"targets": targets, "notices": notices, "max_per_hour": n.get("max_per_hour"),
           "quiet_hours": quiet_hours}
    _number(out, "max_per_hour", MAX_PER_HOUR, *MAX_PER_HOUR_RANGE, "notify.max_per_hour",
            problems, integer=True)
    on_air = sum(1 for t in targets if t["kind"] != "webhook")   # webhooks use no airtime
    if out["max_per_hour"] < on_air:
        problems.append(f"notify.max_per_hour ({out['max_per_hour']}) is below the number of "
                        f"channel and DM destinations ({on_air}); a test message goes to all "
                        f"of them, so using {on_air}")
        out["max_per_hour"] = on_air
    cfg["notify"] = out


# Shipped commands that were off before 2.4.0, when the rest shipped on. Since
# 2.4.0 every command ships off (but !openbots, see engine/bot.py).
OFF_BEFORE_2_4 = ("wx", "alerts", "sat", "joke", "airtime")

# Built-in commands a config saved before ``commands_offered`` existed has
# already been offered: the 1.9.0 defaults. Anything newer is added once.
BASELINE_COMMANDS = ("path", "ping", "mpath", "seen", "whois", "stats", "wx", "help", "about",
                     "region", "me")


def offer_new_commands(cfg: Dict[str, Any], dflt: Mapping[str, Any]
                       ) -> Tuple[Dict[str, Any], List[str]]:
    """Add the shipped commands this config hasn't been offered yet; returns
    (config, ids added). A saved ``commands`` list replaces the defaults, so
    without this a new built-in command never reaches an existing install.
    ``commands_offered`` records every built-in id offered, so one the
    operator deleted stays deleted. The page applies the same rule and saves
    the record."""
    shipped = [c for c in dflt.get("commands") or [] if isinstance(c, dict) and c.get("id")]
    offered = cfg.get("commands_offered")
    # A config without the record predates 2.0: until 2.4.0 it was given each new
    # built-in switched on, every time it loaded, so it keeps getting them that way.
    legacy = not isinstance(offered, list)
    if legacy:
        offered = list(BASELINE_COMMANDS)
    cmds = cfg.get("commands")
    if not isinstance(cmds, list):
        return cfg, []
    have = {str(c.get("id")) for c in cmds if isinstance(c, dict)}
    added = []
    for c in shipped:
        if c["id"] not in offered and c["id"] not in have:
            c = copy.deepcopy(c)
            if legacy:
                c["enabled"] = c["id"] not in OFF_BEFORE_2_4
            cmds.append(c)
            added.append(c["id"])
    cfg["commands_offered"] = sorted(set(map(str, offered)) | {c["id"] for c in shipped})
    return cfg, added


# One-time upgrades of saved settings, recorded in ``upgrades_applied`` so each
# runs once: a value the operator sets again afterwards is theirs to keep.
PACKET_UPGRADE = "max_packet_bytes_160"
OLD_PACKET_DEFAULT = 99
NEW_PACKET_DEFAULT = 160
# 2.16.0: ``dm: true`` answers DMs even when the command is off on channels.
# Before, it did nothing on a command switched off, so such a command loses it.
DM_SWITCH_UPGRADE = "dm_switch_2_16"
# 2.18.0: !mpath is gone. Its command, any command whose reply used {mpath}
# (it would now send the token as text), and corescope.mpath_wait_s go.
MPATH_REMOVED = "mpath_removed_2_18"
# Notifications had five switches (``notify.events``); each notification now has
# its own (``notify.notices``). One that was covered by a switch that was on
# starts on, so the bot sends what it sent before.
NOTIFY_PER_NOTICE = "notify_per_notice"


def apply_upgrades(cfg: Dict[str, Any], raw: Any) -> Dict[str, Any]:
    """Before 2.14.0 the largest packet defaulted to 99 bytes, which split
    most replies into parts. A saved config still at exactly 99 moves to 160,
    once. Before 2.16.0 ``dm: true`` did nothing on a command switched off;
    now it answers DMs, so such a command gets ``dm: null`` once. In 2.18.0
    !mpath was removed: its command, any command using ``{mpath}`` and
    ``corescope.mpath_wait_s`` are dropped once. The five notification
    switches (``notify.events``) become one switch per notification
    (``notify.notices``) once. The page applies the same rules and saves the
    record."""
    done = raw.get("upgrades_applied") if isinstance(raw, dict) else None
    done = [str(x) for x in done] if isinstance(done, list) else []
    if PACKET_UPGRADE not in done:
        limits = cfg.get("limits")
        v = limits.get("max_packet_bytes") if isinstance(limits, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == OLD_PACKET_DEFAULT:
            limits["max_packet_bytes"] = NEW_PACKET_DEFAULT
            logger.info("largest packet raised from %d to %d bytes (new default)",
                        OLD_PACKET_DEFAULT, NEW_PACKET_DEFAULT)
        done.append(PACKET_UPGRADE)
    if DM_SWITCH_UPGRADE not in done:
        cmds = cfg.get("commands")
        for c in cmds if isinstance(cmds, list) else []:
            if isinstance(c, dict) and c.get("enabled") is False and c.get("dm") is True:
                c["dm"] = None
                logger.info("command %s stays off in DMs too (it was off)", c.get("id"))
        done.append(DM_SWITCH_UPGRADE)
    if MPATH_REMOVED not in done:
        cmds = cfg.get("commands")
        if isinstance(cmds, list):
            gone = [c for c in cmds if isinstance(c, dict) and (
                c.get("id") == "mpath" or "{mpath" in str(c.get("reply") or ""))]
            for c in gone:
                cmds.remove(c)
                logger.info("command %s removed: !mpath is no longer part of OpenBot",
                            c.get("id"))
        cs = cfg.get("corescope")
        if isinstance(cs, dict):
            cs.pop("mpath_wait_s", None)
        done.append(MPATH_REMOVED)
    if NOTIFY_PER_NOTICE not in done:
        from .engine.notify import NOTICES

        n = cfg.get("notify")
        saved = raw.get("notify") if isinstance(raw, dict) else None
        ev = n.get("events") if isinstance(n, dict) else None
        if isinstance(ev, dict) and not (isinstance(saved, dict) and "notices" in saved):
            notices = n.get("notices") if isinstance(n.get("notices"), dict) else {}
            for k, notice in NOTICES.items():
                s = notices.get(k) if isinstance(notices.get(k), dict) else {}
                s["enabled"] = ev.get(notice.legacy) is True
                notices[k] = s
            n["notices"] = notices
            logger.info("notification switches moved to one per notification")
        done.append(NOTIFY_PER_NOTICE)
    cfg["upgrades_applied"] = done
    return cfg


def load(path: Path) -> Tuple[Dict[str, Any], List[str]]:
    raw = read_json(path)
    dflt = defaults()
    cfg = deep_merge(dflt, raw)
    # Before the command offer and the upgrades, which read these sections.
    shape_problems: List[str] = []
    _check_shapes(cfg, shape_problems)
    if isinstance(raw, dict) and raw and "commands" not in raw:
        # A saved config without a command list has run on the shipped commands
        # as they were: keep them on, so an upgrade doesn't switch them off.
        for c in cfg.get("commands") or []:
            if isinstance(c, dict):
                c["enabled"] = c.get("id") not in OFF_BEFORE_2_4
    if isinstance(raw, dict) and "commands" in raw:
        cfg, added = offer_new_commands(cfg, dflt)
        if added:
            logger.info("built-in commands new since this config was saved: %s",
                        ", ".join(added))
    # last, after the command list is settled, in the same order as the page (core.js)
    cfg = apply_upgrades(cfg, raw)
    cfg, problems = validate(cfg)
    return cfg, shape_problems + problems
