"""Render the static, script-free activation pages for the connected Panel.

Every page is one self-contained document: no JavaScript, no external assets or
fonts, no inline ``style`` or event attributes, and a single ``<style>`` block
whose content is exactly :data:`STYLE`. A Content-Security-Policy can therefore
allow the styles with :data:`STYLE_CSP_SOURCE` alone.

The pages carry no room or Home Assistant data. A pairing code is only ever
rendered as text in ``manager`` mode and never placed in a URL.
"""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Final

__all__ = ["MODES", "STYLE", "STYLE_CSP_SOURCE", "render_activation"]

MODES: Final[tuple[str, ...]] = ("display", "legacy", "manager", "paired")

# Everyday role tokens (panel/client/src/styles/app.css): flat fills only, and the
# press scale is the only transition. Content is top-aligned so an on-screen
# keyboard covering the lower half of a 1920 x 1080 display leaves the code
# field and its button visible.
STYLE: Final[str] = """
:root {
  color-scheme: light dark;
  --canvas: #eff1eb;
  --surface: #ffffff;
  --high: #e4eae4;
  --ink: #192d29;
  --muted: #4f635f;
  --line: #d5dfd9;
  --primary: #006958;
  --on-primary: #ffffff;
  --selected: #bcefe0;
  --on-selected: #004d40;
  --error: #ffdad6;
  --on-error: #861c19;
  --font: Roboto, Arial, system-ui, sans-serif;
  --control: 16px;
  --card: 28px;
  --pill: 999px;
  --tap: 72px;
  --press: 90ms;
}
@media (prefers-color-scheme: dark) {
  :root {
    --canvas: #101817;
    --surface: #1c2726;
    --high: #2c3a38;
    --ink: #ecf2ed;
    --muted: #b4c5bf;
    --line: #40504c;
    --primary: #81d9c3;
    --on-primary: #00382e;
    --selected: #174d42;
    --on-selected: #aff5df;
    --error: #652929;
    --on-error: #ffdad6;
  }
}
* {
  box-sizing: border-box;
}
html {
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}
body {
  margin: 0;
  min-height: 100vh;
  background: var(--canvas);
  color: var(--ink);
  font: 400 20px/28px var(--font);
  font-variant-numeric: tabular-nums;
}
main {
  width: 100%;
  max-width: 640px;
  margin: 0 auto;
  padding: clamp(16px, 4vh, 40px) 20px 40px;
}
h1,
h2,
p {
  margin: 0;
}
h1 {
  font: 600 clamp(30px, 6vw, 44px)/1.15 var(--font);
  letter-spacing: -0.5px;
}
h2,
label,
summary {
  font: 600 20px/24px var(--font);
}
.lede {
  margin-top: 8px;
  color: var(--muted);
}
.hint {
  color: var(--muted);
  font: 400 18px/24px var(--font);
}
.alert {
  margin-top: 16px;
  padding: 16px 20px;
  border: 2px solid var(--on-error);
  border-radius: var(--control);
  background: var(--error);
  color: var(--on-error);
  font-weight: 600;
}
.card {
  margin-top: 16px;
  border: 1px solid var(--line);
  border-radius: var(--card);
  background: var(--surface);
}
.card {
  padding: 24px;
}
details.card {
  padding: 0;
}
.body {
  padding: 0 24px 24px;
}
form,
.stack {
  display: grid;
  gap: 12px;
  margin: 0;
}
.stack + form {
  margin-top: 24px;
  padding-top: 24px;
  border-top: 1px solid var(--line);
}
input {
  display: block;
  width: 100%;
  min-height: var(--tap);
  padding: 0 20px;
  border: 2px solid var(--muted);
  border-radius: var(--control);
  background: var(--surface);
  color: var(--ink);
  font: 600 24px/32px var(--font);
}
input[name="code"] {
  padding-left: calc(20px + 0.3em);
  font-size: 40px;
  letter-spacing: 0.3em;
  text-align: center;
}
input:focus {
  border-color: var(--primary);
}
button,
.action {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  min-height: var(--tap);
  margin: 0;
  padding: 8px 24px;
  border: 2px solid transparent;
  border-radius: var(--pill);
  background: var(--primary);
  color: var(--on-primary);
  font: 600 24px/28px var(--font);
  text-align: center;
  text-decoration: none;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
  transition: transform var(--press) ease-out;
}
.quiet {
  background: var(--high);
  color: var(--ink);
}
button:active,
.action:active {
  transform: scale(0.98);
}
main > .action {
  margin-top: 16px;
}
summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: var(--tap);
  padding: 0 24px;
  border-radius: var(--card);
  list-style: none;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}
summary::-webkit-details-marker {
  display: none;
}
summary::after {
  content: "";
  flex: none;
  width: 12px;
  height: 12px;
  margin: 0 6px 6px 0;
  border-right: 3px solid var(--muted);
  border-bottom: 3px solid var(--muted);
  transform: rotate(45deg);
}
details[open] > summary::after {
  margin-bottom: -6px;
  transform: rotate(-135deg);
}
.code {
  padding: 16px 0 16px 0.18em;
  border-radius: var(--control);
  background: var(--selected);
  color: var(--on-selected);
  font: 600 clamp(44px, 14vw, 88px)/1.1 var(--font);
  letter-spacing: 0.18em;
  text-align: center;
  -webkit-user-select: all;
  user-select: all;
}
:focus-visible {
  outline: 4px solid var(--ink);
  outline-offset: 3px;
}
@media (max-width: 480px) {
  main {
    padding-right: 12px;
    padding-left: 12px;
  }
  .card {
    padding: 20px;
  }
  details.card {
    padding: 0;
  }
  .body {
    padding: 0 20px 20px;
  }
  summary {
    padding: 0 20px;
  }
}
@media (min-width: 1600px) and (min-height: 900px) {
  :root {
    --tap: 88px;
  }
  main {
    max-width: 760px;
  }
  body {
    font-size: 24px;
    line-height: 32px;
  }
  h2,
  label,
  summary {
    font-size: 24px;
    line-height: 28px;
  }
  .hint {
    font-size: 20px;
    line-height: 28px;
  }
  button,
  .action,
  input {
    font-size: 28px;
  }
  input[name="code"] {
    font-size: 48px;
  }
}
@media (prefers-reduced-motion: reduce) {
  button,
  .action {
    transition: none;
  }
  button:active,
  .action:active {
    transform: none;
  }
}
"""

# The exact source expression for ``style-src``: the hash covers STYLE as it is
# emitted, with nothing added between the <style> tags.
STYLE_CSP_SOURCE: Final[str] = (
    "'sha256-"
    + base64.b64encode(hashlib.sha256(STYLE.encode("utf-8")).digest()).decode("ascii")
    + "'"
)

_CODE = re.compile(r"[0-9]{6}")

_HEAD: Final[str] = (
    "<!doctype html>\n"
    '<html lang="en">\n'
    "<head>\n"
    '<meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    '<meta name="color-scheme" content="light dark">\n'
    "<title>Activate panel</title>\n"
    "<style>" + STYLE + "</style>\n"
    "</head>\n"
    "<body>\n"
    "<main>\n"
)
_TAIL: Final[str] = "</main>\n</body>\n</html>\n"

_CODE_FORM: Final[str] = (
    '<form method="post" action="/activate" autocomplete="off">\n'
    '<label for="code">Pairing code</label>\n'
    '<input id="code" name="code" type="password" inputmode="numeric"'
    ' pattern="[0-9]{6}" minlength="6" maxlength="6" required'
    ' autocomplete="one-time-code" enterkeyhint="go"'
    ' title="Six digits" autofocus>\n'
    "<button>Pair display</button>\n"
    "</form>\n"
)
_CREATE_FORM: Final[str] = (
    '<form method="post" action="/activate">\n'
    "{hint}"
    '<button{quiet} name="create" value="1">Create code</button>\n'
    "</form>\n"
)


def _token_form(*, quiet: bool) -> str:
    button = '<button class="quiet">' if quiet else "<button>"
    return (
        '<form method="post" action="/activate" autocomplete="off">\n'
        '<label for="token">Display token</label>\n'
        '<input id="token" name="token" type="password" maxlength="43" required'
        ' autocomplete="off" autocapitalize="none" spellcheck="false">\n'
        f"{button}Activate</button>\n"
        "</form>\n"
    )


def _alert(message: str, *, error: bool) -> str:
    return f'<p class="alert" role="alert">{message}</p>\n' if error else ""


def _display(*, error: bool) -> str:
    # After a failed attempt the computer setup opens too, so both inputs are
    # reachable without another tap.
    opened = " open" if error else ""
    return (
        "<h1>Pair this display</h1>\n"
        '<p class="lede">Enter the six-digit code from a signed-in computer.'
        " To get one, open this page there and choose Create code.</p>\n"
        + _alert("That did not work. Check the code or token and try again.", error=error)
        + '<section class="card">\n'
        + _CODE_FORM
        + "</section>\n"
        + f'<details class="card"{opened}>\n'
        + "<summary>Computer setup</summary>\n"
        + '<div class="body">\n'
        + _token_form(quiet=True)
        + "</div>\n"
        + "</details>\n"
    )


def _legacy(*, error: bool) -> str:
    return (
        "<h1>Activate panel</h1>\n"
        '<p class="lede">Enter the display token for this computer.</p>\n'
        + _alert("That did not work. Check the token and try again.", error=error)
        + '<section class="card">\n'
        + _token_form(quiet=False)
        + "</section>\n"
    )


def _manager(*, error: bool, code: str | None) -> str:
    alert = _alert("That did not work. Try again.", error=error)
    if code is None:
        card = _CREATE_FORM.format(hint="", quiet="")
        lede = "Create a code, then enter it on the display you want to pair."
    else:
        card = (
            '<div class="stack">\n'
            "<h2>Pairing code</h2>\n"
            f'<p class="code" translate="no">{code}</p>\n'
            '<p class="hint">This code works once and expires in five minutes.</p>\n'
            "</div>\n"
        ) + _CREATE_FORM.format(
            hint='<p class="hint">Creating a new code replaces this one.</p>\n',
            quiet=' class="quiet"',
        )
        lede = "Enter this code on the display you want to pair."
    return (
        "<h1>Pair a display</h1>\n"
        f'<p class="lede">{lede}</p>\n'
        + alert
        + '<section class="card">\n'
        + card
        + "</section>\n"
        + '<a class="action quiet" href="/">Home</a>\n'
    )


def _paired(*, error: bool) -> str:
    return (
        "<h1>Already paired</h1>\n"
        '<p class="lede">This browser is already paired with the panel.</p>\n'
        + _alert("That did not work. Try again.", error=error)
        + '<a class="action" href="/">Open dashboard</a>\n'
    )


def render_activation(*, mode: str, error: bool = False, code: str | None = None) -> str:
    """Return the complete activation document for ``mode``.

    ``code`` is rendered only in ``manager`` mode and must be exactly six ASCII
    digits; any other mode ignores it. Unknown modes and malformed codes raise
    ``ValueError`` without echoing the value.
    """
    if mode == "display":
        body = _display(error=error)
    elif mode == "legacy":
        body = _legacy(error=error)
    elif mode == "manager":
        if code is not None and _CODE.fullmatch(code) is None:
            raise ValueError("code must be exactly six digits")
        body = _manager(error=error, code=code)
    elif mode == "paired":
        body = _paired(error=error)
    else:
        raise ValueError("unknown activation mode")
    return _HEAD + body + _TAIL
