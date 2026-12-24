"""Every command a policy carries in any gateway test must be one that the client accepts.

The client drops a grant whose command it does not know, without a word, and the key then never
appears. So this looks at each policy the tests compile, whatever switch it is behind, and needs
no list of its own. A new command goes into ``KNOWN_ACTION`` in ``client/src/core/protocol.ts``.
"""

from __future__ import annotations

import re
from pathlib import Path

from panel_gateway.policy import Policy

_PROTOCOL = Path(__file__).resolve().parents[2] / "client/src/core/protocol.ts"
(KNOWN,) = re.findall(r"^const KNOWN_ACTION = /\\\.\((.+)\)\$/$", _PROTOCOL.read_text(encoding="utf-8"), re.MULTILINE)
_ITEM = re.compile(r"item_[0-9a-f]{24}\.(.+)")
_check = Policy.__post_init__


def unknown_to_the_client(action_ids: object) -> set[str]:
    names = {match[1] for match in map(_ITEM.fullmatch, action_ids) if match}  # type: ignore[call-overload]
    return {name for name in names if not re.fullmatch(KNOWN, name)}


def _checked(self: Policy) -> None:
    _check(self)
    unknown = unknown_to_the_client(self.actions)
    assert not unknown, f"KNOWN_ACTION in client/src/core/protocol.ts lacks {sorted(unknown)}: their keys would never appear"


Policy.__post_init__ = _checked  # type: ignore[method-assign]
