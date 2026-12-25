"""When the power of a Proxmox host may be cut, and when never.

Pure functions over the samples Prometheus has. Nothing here reads a clock, asks anybody or switches
anything. They all follow one principle: missing, old or doubtful data is never a reason to cut the
power. For the host itself it means "unknown"; for everything around it, it means "hold".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Dict, Iterable, List, Sequence

from providers.prometheus import Series

#: Proxmox and Ceph are read once a minute or more often. A value older than this is old, and a
#: pause longer than this between two values is a hole: one missed reading passes, two do not.
MAX_AGE_S = 150

#: How far the clock of Prometheus may be ahead of ours.
CLOCK_TOLERANCE_S = 30

ONLINE, OFFLINE, UNKNOWN = "online", "offline", "unknown"

HOUR = 3600
DAY = 24 * HOUR


@dataclass(frozen=True)
class NodeStatus:
    """What Proxmox says about one node, as far as we know."""

    state: str
    #: Offline without a break since then (unix time).
    since: float = 0
    #: How many readings in a row say offline.
    samples: int = 0
    #: When the newest reading was made.
    newest: float = 0
    #: Why the state is unknown.
    detail: str = ""


def _fresh(at: float, now: float) -> bool:
    return -CLOCK_TOLERANCE_S <= now - at <= MAX_AGE_S


def _node_series(series: Iterable[Series], node: str) -> List[Series]:
    return [one for one in series if one.labels.get("id") == f"node/{node}" and one.samples]


def node_status(series: Iterable[Series], node: str, now: float) -> NodeStatus:
    """Whether *node* is online, and if not, since when without a break.

    The break is what matters: a hole in the data, or a value that is neither 0 nor 1, ends the
    offline time just as an "online" does. There is normally one series per node. After a restart of
    the exporter there can be two, and as long as one of them says online, the node is online.
    """
    found = _node_series(series, node)
    if not found:
        return NodeStatus(UNKNOWN, detail=f"no data about {node}")
    newest = max(one.samples[-1][0] for one in found)
    if newest - now > CLOCK_TOLERANCE_S:
        return NodeStatus(UNKNOWN, newest=newest, detail="the time of the data is in the future")
    if not _fresh(newest, now):
        return NodeStatus(UNKNOWN, newest=newest, detail=f"no new data for {span(now - newest)}")

    current = [one.samples[-1][1] for one in found if _fresh(one.samples[-1][0], now)]
    if any(value == 1 for value in current):
        return NodeStatus(ONLINE, newest=newest)
    if any(value != 0 for value in current):
        return NodeStatus(UNKNOWN, newest=newest, detail="the data makes no sense")

    since, count = newest, 0
    for at, value in sorted((sample for one in found for sample in one.samples), reverse=True):
        if value != 0 or since - at > MAX_AGE_S:
            break
        since, count = at, count + 1
    return NodeStatus(OFFLINE, since=since, samples=count, newest=newest)


def other_nodes_hold(series: Sequence[Series], node: str, others: Collection[str], now: float) -> List[str]:
    """Why the rest of the cluster does not allow it: one reason per node that is not surely online.

    A node that Prometheus knows and nobody has configured counts as well, so a new one is never
    overlooked. Two series that disagree about a node are not "surely online".
    """
    ids = [one.labels.get("id", "") for one in series]
    known = {name.removeprefix("node/") for name in ids if name.startswith("node/")}
    held = []
    for name in sorted((set(others) | known) - {node}):
        says = {node_status([one], name, now).state for one in _node_series(series, name)}
        if OFFLINE in says:
            held.append(f"{name} is offline too")
        elif ONLINE not in says:
            held.append(f"the state of {name} is not known")
    return held


def ceph_hold(series: Iterable[Series], own_osds: Collection[str], now: float) -> List[str]:
    """Why the storage cluster does not allow it.

    The disks (OSDs) in *own_osds* go down with the host, and with it off they stay down: that is the
    price of the repair. Any other disk that is down and still "in" may hold the only other copy of
    something. One that is also "out" does not count: Ceph has given it up and copied its data.

    When two series disagree, for a moment after the manager of Ceph has moved, the worse one counts.
    """
    health: List[float] = []
    up: Dict[str, List[float]] = {}
    is_in: Dict[str, List[float]] = {}
    for one in series:
        name = one.labels.get("__name__")
        found = {"ceph_osd_up": up, "ceph_osd_in": is_in}.get(name or "")
        values = health if name == "ceph_health_status" else None
        if found is not None:
            values = found.setdefault(one.labels.get("ceph_daemon", ""), [])
        if values is not None and one.samples and _fresh(one.samples[-1][0], now):
            values.append(one.samples[-1][1])

    held = []
    if 2 in health:
        held.append("Ceph reports an error")
    elif not health or any(value not in (0, 1) for value in health):
        held.append("the state of Ceph is not known")

    if not up or set(up) != set(is_in):
        return held + ["the state of the Ceph disks is not known"]
    if missing := sorted(set(own_osds) - set(up)):
        return held + [f"Ceph does not know {', '.join(missing)}"]
    copies_elsewhere = False
    for osd in sorted(set(up) - set(own_osds), key=lambda name: (len(name), name)):
        if not up[osd] or not is_in[osd]:
            held.append(f"the state of {osd} is not known")
        elif all(value == 1 for value in up[osd]):
            copies_elsewhere = True
        elif any(value != 0 for value in is_in[osd]):
            held.append(f"{osd} is down as well")
    if not copies_elsewhere and not held:
        held.append("no Ceph disk is up on another server")
    return held


def limit_hold(attempts: Collection[int], now: float, min_interval_s: float, max_per_24h: int) -> str:
    """Why it is too early for another automatic power cycle; empty when it is not."""
    ages = [now - at for at in attempts]
    if any(age < min_interval_s for age in ages):
        return f"the last power cycle was {span(min(ages))} ago, and there must be {min_interval_s / HOUR:g} h between two"
    if sum(age < DAY for age in ages) >= max_per_24h:
        return f"{max_per_24h} power cycles within 24 h are the limit"
    return ""


def span(seconds: float) -> str:
    """A length of time in words."""
    minutes = int(seconds // 60)
    return f"{max(0, minutes)} min" if minutes < 120 else f"{minutes // 60} h"
