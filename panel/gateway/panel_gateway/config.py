"""Explicit gateway configuration. Nothing here has a usable default."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from panel_gateway.policy import Policy

if TYPE_CHECKING:
    from panel_gateway.lan_controls import LanControls

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")


class ConfigError(ValueError):
    pass


def token_digest(token: str) -> str:
    """SHA-256 of a display session token; configuration stores only digests."""
    return hashlib.sha256(token.encode()).hexdigest()


def env_token(name: str) -> Callable[[], str]:
    """Read a credential from the named environment variable at the time it is needed."""
    if not _ENV_NAME.match(name):
        raise ConfigError("invalid env var name")

    def read() -> str:
        value = os.environ.get(name, "")
        if not value:
            raise ConfigError(f"{name} is empty")
        return value

    return read


@dataclass(frozen=True)
class DisplayIdentity:
    display_id: str
    profile_id: str


@dataclass(frozen=True)
class Limits:
    max_message_bytes: int = 4096
    max_sessions: int = 16
    max_sessions_per_display: int = 2
    hello_timeout: float = 5.0
    heartbeat_interval: float = 5.0
    heartbeat_timeout: float = 15.0
    # A door or lock command that may be older than this is refused. A display gives up its link after
    # 8 s without a frame and says so, and from then on nothing may move. The rest over the interval
    # is what a slow display may take to answer a heartbeat before an honest press is refused.
    command_age: float = 7.0
    # The same for a display that says how long ago it read our last heartbeat. Then its age is known
    # but for the time those two frames took: a display that is busy for a second is far from it.
    press_age: float = 3.0
    inbound_burst: int = 40
    inbound_per_second: float = 20.0
    command_burst: int = 5
    command_per_second: float = 2.0
    command_queue: int = 8
    dedup_per_display: int = 256
    service_timeout: float = 5.0
    confirm_timeout: float = 3.0
    telemetry_min_interval: float = 10.0
    attempt_timeout: float = 5.0
    ping_interval: float = 5.0
    ping_timeout: float = 5.0
    backoff_cap: float = 2.0
    max_upstream_message_bytes: int = 1 << 20


@dataclass(frozen=True)
class GatewayConfig:
    policy: Policy
    displays: Mapping[str, DisplayIdentity]
    allowed_origins: frozenset[str]
    ha_url: str
    ha_token: Callable[[], str]
    limits: Limits = field(default_factory=Limits)
    # Only for a private gateway whose sole ingress overwrites forwarding headers.
    lan_displays: Mapping[str, DisplayIdentity] = field(default_factory=dict)
    lan_controls: LanControls | None = None
    photo_settings: bool = False
    card_actions: bool = False
    # Log how long each view change took, in the house and on the display, and how a page left.
    time_views: bool = False
    # The displays that chime for a kitchen timer without anyone turning the sound on.
    chime_displays: frozenset[str] = frozenset()
    # And the device tracker that reports the address of one more, so a new lease moves the chime with it.
    chime_tracker: str | None = None
    # The program that keeps the board, and its token. Without an address the board is the one of AppDaemon.
    board_url: str = ""
    board_token: Callable[[], str] = str

    def via_ingress(self, forwarded: list[str]) -> DisplayIdentity | None:
        if len(forwarded) != 1:
            return None
        return self.lan_displays.get(forwarded[0])

    def __post_init__(self) -> None:
        url = urlsplit(self.ha_url)
        if url.scheme not in ("ws", "wss") or url.path != "/api/websocket":
            raise ConfigError("ha_url must be ws(s)://host/api/websocket")
        if url.username or url.password or url.query or url.fragment:
            raise ConfigError("ha_url must not carry credentials or parameters")
        if not self.allowed_origins or not all(_ORIGIN.match(o) for o in self.allowed_origins):
            raise ConfigError("allowed_origins must list exact origins")
        if type(self.card_actions) is not bool or (self.card_actions and self.lan_controls is None):
            raise ConfigError("Card actions require the LAN controls profile")
        if self.board_url:
            at = urlsplit(self.board_url)
            if at.scheme != "http" or not at.hostname or at.path not in ("", "/") or at.username or at.password or at.query or at.fragment:
                raise ConfigError("The board needs an address like http://host:port")
            if not self.card_actions:
                raise ConfigError("The board program requires card actions")
            if not re.fullmatch(r"[\x21-\x7e]{20,4096}", self.board_token()):
                raise ConfigError("The board program requires its token")
        if type(self.photo_settings) is not bool or (self.photo_settings and self.lan_controls is None):
            raise ConfigError("Photo settings require explicit LAN display controls")
        if self.lan_controls is not None:
            from panel_gateway.lan_controls import LanControls

            if type(self.lan_controls) is not LanControls or not self.lan_controls.matches(self.policy, self.lan_displays):
                raise ConfigError("LAN controls require the compiled policy and address map")
        if self.lan_displays:
            if self.displays or (self.policy.actions and self.lan_controls is None):
                raise ConfigError("LAN admission requires an exclusively read-only address map")
            private = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
            for address in self.lan_displays:
                try:
                    ip = IPv4Address(address)
                except ValueError:
                    raise ConfigError("expected a single private IPv4 address per display") from None
                if str(ip) != address or not any(ip in network for network in private):
                    raise ConfigError("expected a single private IPv4 address per display")
        elif not self.displays or not all(_HEX64.match(d) for d in self.displays):
            raise ConfigError("displays must be keyed by session token digests")
