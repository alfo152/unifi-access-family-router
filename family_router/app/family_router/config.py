"""Configuration loading and validation.

The same nested structure is used for the standalone YAML file and for the
Home Assistant add-on options (``/data/options.json``).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "AccessConfig",
    "Config",
    "ConfigError",
    "DoorConfig",
    "FamilyConfig",
    "HomebridgeConfig",
    "MatchConfig",
    "MqttConfig",
    "UnlockConfig",
    "load_config",
    "parse_config",
]

_SLUG_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_HEX_RE = re.compile(r"^[0-9A-F]+$")
_TOPIC_FORBIDDEN = ("+", "#", "\x00")
_LOG_LEVELS = ("debug", "info", "warning", "error")
_MAX_DOORS = 10


class ConfigError(ValueError):
    """Raised when the configuration is missing or invalid."""


@dataclass(frozen=True)
class AccessConfig:
    """Connection to the UniFi Access API on the console (port 12445)."""

    host: str
    token: str
    port: int = 12445
    tls_fingerprint: str = ""
    verify_ssl: bool = False
    ca_file: str = ""


@dataclass(frozen=True)
class MatchConfig:
    """How a ring event is recognised as being for this family.

    ``directory_names`` is the main rule: the name of the intercom directory
    entry the visitor pressed, read from the Access system log. ``room_ids``
    is kept for old configurations only: on a real G3 Intercom it changes on
    every call, so it cannot identify an entry.
    """

    directory_names: tuple[str, ...] = ()
    room_ids: tuple[str, ...] = ()
    door_guard_ids: tuple[str, ...] = ()
    device_ids: tuple[str, ...] = ()
    ring_all: bool = False
    #: ring anyway when a notified call's entry cannot be read from the system
    #: log (e.g. after an Access update): a wrong ring instead of a missed one
    ring_when_unknown: bool = False

    @property
    def is_empty(self) -> bool:
        return not (
            self.ring_all or self.directory_names or self.room_ids or self.door_guard_ids
        )


@dataclass(frozen=True)
class FamilyConfig:
    id: str
    name: str
    match: MatchConfig = field(default_factory=MatchConfig)
    #: True when no rule was configured and ``name`` is used as the entry name
    directory_from_name: bool = False


@dataclass(frozen=True)
class MqttConfig:
    host: str
    port: int = 1883
    username: str = ""
    password: str = ""
    tls: bool = False
    tls_insecure: bool = False
    base_topic: str = "access_family_router"
    discovery: bool = True
    discovery_prefix: str = "homeassistant"
    client_id: str = ""
    keepalive: int = 30


@dataclass(frozen=True)
class HomebridgeConfig:
    enabled: bool = False
    topic_prefix: str = "unifi/protect"
    camera_mac: str = ""


@dataclass(frozen=True)
class DoorConfig:
    """A door this family may unlock from Home Assistant / Apple Home.

    ``key`` is the slug used in MQTT topics and entity IDs. The empty key is
    the single door of the original ``unlock.door_id`` option, which keeps
    its original topics (``<base>/unlock/set``) and entity (``Unlock``).
    """

    key: str
    name: str
    door_id: str


@dataclass(frozen=True)
class UnlockConfig:
    enabled: bool = False
    doors: tuple[DoorConfig, ...] = ()
    actor_name: str = ""
    cooldown_seconds: float = 3.0
    relock_seconds: float = 5.0

    @property
    def door_id(self) -> str:
        """The first door ID (kept for the single-door configuration)."""

        return self.doors[0].door_id if self.doors else ""


@dataclass(frozen=True)
class Config:
    access: AccessConfig
    family: FamilyConfig
    mqtt: MqttConfig
    homebridge: HomebridgeConfig = field(default_factory=HomebridgeConfig)
    unlock: UnlockConfig = field(default_factory=UnlockConfig)
    learn_mode: bool = False
    call_timeout_seconds: float = 60.0
    #: seconds between system log checks for calls without a notification
    #: (entries that ring only Intercom Viewers); 0 turns the check off
    log_poll_seconds: float = 10.0
    log_level: str = "info"


# --------------------------------------------------------------------------
# helpers


def _section(raw: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = raw.get(name)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError(f"'{name}' must be a mapping")
    return value


def _str(section: Mapping[str, Any], key: str, where: str, default: str = "") -> str:
    value = section.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ConfigError(f"'{where}.{key}' must be a string")
    return str(value).strip()


def _bool(section: Mapping[str, Any], key: str, where: str, default: bool) -> bool:
    value = section.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no", "off", "0", ""):
        return False
    raise ConfigError(f"'{where}.{key}' must be true or false")


def _int(
    section: Mapping[str, Any], key: str, where: str, default: int, lo: int, hi: int
) -> int:
    value = section.get(key, default)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ConfigError(f"'{where}.{key}' must be a whole number")
    try:
        number = int(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"'{where}.{key}' must be a whole number") from exc
    if not lo <= number <= hi:
        raise ConfigError(f"'{where}.{key}' must be between {lo} and {hi}")
    return number


def _float(
    section: Mapping[str, Any],
    key: str,
    where: str,
    default: float,
    lo: float,
    hi: float,
) -> float:
    value = section.get(key, default)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ConfigError(f"'{where}.{key}' must be a number")
    try:
        number = float(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"'{where}.{key}' must be a number") from exc
    if not lo <= number <= hi:
        raise ConfigError(f"'{where}.{key}' must be between {lo:g} and {hi:g}")
    return number


def _str_list(section: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = section.get(key)
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        items = [part for part in re.split(r"[,\s]+", value) if part]
    elif isinstance(value, (list, tuple)):
        items = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (str, int)):
                raise ConfigError(f"'{where}.{key}' must be a list of strings")
            text = str(item).strip()
            if text:
                items.append(text)
    else:
        raise ConfigError(f"'{where}.{key}' must be a list of strings")
    unique: list[str] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    return tuple(unique)


def _slugify(text: str) -> str:
    # "Città" -> "citta": fold accents before dropping other characters
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", folded.lower()).strip("_")
    return slug[:40].rstrip("_")


def _parse_doors(value: Any) -> tuple[DoorConfig, ...]:
    """Parse ``unlock.doors``.

    Each item is either a mapping ``{name, door_id, id?}`` (YAML/JSON) or a
    string ``"Name=door_id"`` (Home Assistant add-on options, which only
    offer a list of strings at this depth).
    """

    if value is None or value == "":
        return ()
    if not isinstance(value, (list, tuple)):
        raise ConfigError("'unlock.doors' must be a list")
    doors: list[DoorConfig] = []
    for index, item in enumerate(value, start=1):
        where = f"unlock.doors[{index}]"
        if isinstance(item, str):
            if not item.strip():
                continue
            if "=" not in item:
                raise ConfigError(
                    f"'{where}' must look like \"Name=door_id\" (got {item.strip()[:60]!r})"
                )
            name, door_id = (part.strip() for part in item.rsplit("=", 1))
            key = ""
        elif isinstance(item, Mapping):
            name = _str(item, "name", where)
            door_id = _str(item, "door_id", where)
            key = _str(item, "id", where)
        else:
            raise ConfigError(f"'{where}' must be \"Name=door_id\" or a mapping")
        if not name:
            raise ConfigError(f"'{where}' needs a name")
        if not door_id:
            raise ConfigError(f"'{where}' ({name}) needs a door_id")
        if any(ch.isspace() for ch in door_id) or "/" in door_id:
            raise ConfigError(f"'{where}' ({name}): invalid door_id {door_id[:60]!r}")
        key = key or _slugify(name)
        if not key or not _SLUG_RE.match(key):
            raise ConfigError(
                f"'{where}' ({name}): the name must contain letters or digits "
                "(or set an 'id' made of a-z, 0-9 and '_')"
            )
        if any(d.key == key for d in doors):
            raise ConfigError(f"two doors share the name/id '{key}' in 'unlock.doors'")
        if any(d.door_id == door_id for d in doors):
            raise ConfigError(f"door_id {door_id[:60]!r} is listed twice in 'unlock.doors'")
        doors.append(DoorConfig(key=key, name=name, door_id=door_id))
    if len(doors) > _MAX_DOORS:
        raise ConfigError(f"'unlock.doors' supports at most {_MAX_DOORS} doors")
    return tuple(doors)


def _check_topic(value: str, where: str) -> str:
    value = value.strip().strip("/")
    if not value:
        raise ConfigError(f"'{where}' must not be empty")
    if any(ch in value for ch in _TOPIC_FORBIDDEN):
        raise ConfigError(f"'{where}' must not contain '+', '#' or NUL")
    if "//" in value:
        raise ConfigError(f"'{where}' must not contain empty levels ('//')")
    return value


def normalize_mac(value: str) -> str:
    """Return a MAC address as 12 upper-case hex characters (HBUP format)."""

    cleaned = re.sub(r"[\s:\-.]", "", value).upper()
    if len(cleaned) != 12 or not _HEX_RE.match(cleaned):
        raise ConfigError(
            "'homebridge.camera_mac' must be a MAC address such as "
            "AA:BB:CC:DD:EE:FF (12 hex characters)"
        )
    return cleaned


def normalize_fingerprint(value: str) -> str:
    """Return a SHA-256 certificate fingerprint as 64 upper-case hex chars."""

    if not value:
        return ""
    # accepts "AB:CD:..", "abcd..", "SHA256=AB:.." and the OpenSSL output
    # "sha256 Fingerprint=AB:CD:.."
    if "=" in value:
        value = value.rsplit("=", 1)[1]
    cleaned = re.sub(r"[\s:]", "", value).upper()
    if len(cleaned) != 64 or not _HEX_RE.match(cleaned):
        raise ConfigError(
            "'access.tls_fingerprint' must be a SHA-256 fingerprint "
            "(64 hex characters, colons allowed)"
        )
    return cleaned


# --------------------------------------------------------------------------
# parsing


def parse_config(
    raw: Mapping[str, Any], env: Mapping[str, str] | None = None
) -> Config:
    """Validate a raw mapping and build a :class:`Config`.

    ``env`` provides optional overrides (``FAMILY_ROUTER_ACCESS_TOKEN`` and,
    when ``mqtt.host`` is empty, ``MQTT_HOST``/``MQTT_PORT``/``MQTT_USERNAME``/
    ``MQTT_PASSWORD`` as provided by the Home Assistant Supervisor).
    """

    if not isinstance(raw, Mapping):
        raise ConfigError("the configuration must be a mapping")
    env = env if env is not None else {}

    learn_mode = _bool(raw, "learn_mode", "root", False)
    log_level = _str(raw, "log_level", "root", "info").lower()
    if log_level not in _LOG_LEVELS:
        raise ConfigError(f"'log_level' must be one of: {', '.join(_LOG_LEVELS)}")
    call_timeout = _float(raw, "call_timeout_seconds", "root", 60.0, 5.0, 600.0)
    log_poll = _float(raw, "log_poll_seconds", "root", 10.0, 0.0, 60.0)
    if 0 < log_poll < 3:
        raise ConfigError("'log_poll_seconds' must be 0 (off) or at least 3")

    # access ---------------------------------------------------------------
    a = _section(raw, "access")
    host = _str(a, "host", "access")
    if not host:
        raise ConfigError("'access.host' is required (IP or name of the UniFi console)")
    if "/" in host or " " in host:
        raise ConfigError("'access.host' must be a host name or IP, without 'https://'")
    token = env.get("FAMILY_ROUTER_ACCESS_TOKEN", "").strip() or _str(a, "token", "access")
    if not token:
        raise ConfigError("'access.token' is required (UniFi Access API token)")
    access = AccessConfig(
        host=host,
        token=token,
        port=_int(a, "port", "access", 12445, 1, 65535),
        tls_fingerprint=normalize_fingerprint(_str(a, "tls_fingerprint", "access")),
        verify_ssl=_bool(a, "verify_ssl", "access", False),
        ca_file=_str(a, "ca_file", "access"),
    )
    if access.ca_file and not Path(access.ca_file).is_file():
        raise ConfigError(f"'access.ca_file' not found: {access.ca_file}")

    # family ---------------------------------------------------------------
    f = _section(raw, "family")
    name = _str(f, "name", "family")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ConfigError("'family.name' must not contain control characters (new lines, tabs...)")
    family_id = _str(f, "id", "family") or _slugify(name)
    if not name and family_id:
        name = family_id
    if not family_id:
        raise ConfigError("'family.name' (or 'family.id') is required")
    if not _SLUG_RE.match(family_id):
        raise ConfigError(
            "'family.id' may only contain lower-case letters, digits and '_' "
            "(max 40 characters)"
        )
    # Match rules may be nested under "family.match" (YAML) or placed directly
    # under "family" (Home Assistant add-on options, one nesting level only).
    keys = (
        "directory_names",
        "room_ids",
        "door_guard_ids",
        "device_ids",
        "ring_all",
        "ring_when_unknown",
    )
    flat = {k: f[k] for k in keys if k in f}
    m = {**flat, **_section(f, "match")}
    match = MatchConfig(
        directory_names=_str_list(m, "directory_names", "family.match"),
        room_ids=_str_list(m, "room_ids", "family.match"),
        door_guard_ids=_str_list(m, "door_guard_ids", "family.match"),
        device_ids=_str_list(m, "device_ids", "family.match"),
        ring_all=_bool(m, "ring_all", "family.match", False),
        ring_when_unknown=_bool(m, "ring_when_unknown", "family.match", False),
    )
    directory_from_name = False
    if match.is_empty:
        # Simplest setup: the family name is the name of its directory entry.
        match = replace(match, directory_names=(name,))
        directory_from_name = True
    family = FamilyConfig(
        id=family_id, name=name, match=match, directory_from_name=directory_from_name
    )

    # mqtt -----------------------------------------------------------------
    q = _section(raw, "mqtt")
    mqtt_host = _str(q, "host", "mqtt")
    mqtt_port = _int(q, "port", "mqtt", 1883, 1, 65535)
    mqtt_user = _str(q, "username", "mqtt")
    mqtt_pass = _str(q, "password", "mqtt")
    if not mqtt_host and env.get("MQTT_HOST"):
        mqtt_host = env["MQTT_HOST"].strip()
        mqtt_port = _int(env, "MQTT_PORT", "env", 1883, 1, 65535)
        mqtt_user = env.get("MQTT_USERNAME", "").strip()
        mqtt_pass = env.get("MQTT_PASSWORD", "").strip()
    if not mqtt_host:
        raise ConfigError("'mqtt.host' is required (the family's own MQTT broker)")
    mqtt = MqttConfig(
        host=mqtt_host,
        port=mqtt_port,
        username=mqtt_user,
        password=mqtt_pass,
        tls=_bool(q, "tls", "mqtt", False),
        tls_insecure=_bool(q, "tls_insecure", "mqtt", False),
        base_topic=_check_topic(
            _str(q, "base_topic", "mqtt", "access_family_router"), "mqtt.base_topic"
        ),
        discovery=_bool(q, "discovery", "mqtt", True),
        discovery_prefix=_check_topic(
            _str(q, "discovery_prefix", "mqtt", "homeassistant"), "mqtt.discovery_prefix"
        ),
        client_id=_str(q, "client_id", "mqtt") or f"access-family-router-{family_id}",
        keepalive=_int(q, "keepalive", "mqtt", 30, 5, 600),
    )
    if mqtt.password and not mqtt.username:
        raise ConfigError("'mqtt.password' is set but 'mqtt.username' is empty")
    if len(mqtt.client_id.encode("utf-8")) > 65535:
        raise ConfigError("'mqtt.client_id' is too long")

    # homebridge -----------------------------------------------------------
    h = _section(raw, "homebridge")
    hb_enabled = _bool(h, "enabled", "homebridge", False)
    hb_mac = _str(h, "camera_mac", "homebridge")
    homebridge = HomebridgeConfig(
        enabled=hb_enabled,
        topic_prefix=_check_topic(
            _str(h, "topic_prefix", "homebridge", "unifi/protect"), "homebridge.topic_prefix"
        ),
        camera_mac=normalize_mac(hb_mac) if (hb_enabled or hb_mac) else "",
    )

    # unlock ---------------------------------------------------------------
    u = _section(raw, "unlock")
    unlock_enabled = _bool(u, "enabled", "unlock", False)
    doors: tuple[DoorConfig, ...] = ()
    if unlock_enabled:
        # Doors are only read when unlock is on, so a half-filled door list
        # never blocks the router while unlock is off.
        single_door = _str(u, "door_id", "unlock")
        doors = _parse_doors(u.get("doors"))
        if single_door and doors:
            raise ConfigError(
                "use either 'unlock.door_id' (one door) or 'unlock.doors' (one or more), "
                "not both"
            )
        if single_door:
            doors = (DoorConfig(key="", name="", door_id=single_door),)
    unlock = UnlockConfig(
        enabled=unlock_enabled,
        doors=doors,
        actor_name=_str(u, "actor_name", "unlock") or f"{name} (family router)",
        cooldown_seconds=_float(u, "cooldown_seconds", "unlock", 3.0, 0.0, 60.0),
        relock_seconds=_float(u, "relock_seconds", "unlock", 5.0, 1.0, 60.0),
    )
    if unlock.enabled and not unlock.doors:
        raise ConfigError(
            "'unlock.doors' (or 'unlock.door_id') is required when unlock is enabled "
            "(learn mode or 'python -m family_router --list-doors' shows the door IDs)"
        )

    return Config(
        access=access,
        family=family,
        mqtt=mqtt,
        homebridge=homebridge,
        unlock=unlock,
        learn_mode=learn_mode,
        call_timeout_seconds=call_timeout,
        log_poll_seconds=log_poll,
        log_level=log_level,
    )


def load_config(
    path: str | os.PathLike[str],
    env: Mapping[str, str] | None = None,
    *,
    force_learn: bool = False,
) -> Config:
    """Load a YAML (``.yaml``/``.yml``) or JSON configuration file.

    ``force_learn`` turns learn mode on regardless of the file content.
    """

    file = Path(path)
    if not file.is_file():
        raise ConfigError(f"configuration file not found: {file}")
    text = file.read_text(encoding="utf-8")
    if file.suffix.lower() == ".json":
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid JSON in {file}: {exc}") from exc
    else:
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - depends on image
            raise ConfigError(
                "PyYAML is required for YAML files; install it or use JSON"
            ) from exc
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ConfigError(f"invalid YAML in {file}: {exc}") from exc
    if raw is None:
        raise ConfigError(f"configuration file is empty: {file}")
    if not isinstance(raw, Mapping):
        raise ConfigError(f"the configuration in {file} must be a mapping")
    if force_learn:
        raw = {**raw, "learn_mode": True}
    return parse_config(raw, env if env is not None else os.environ)
