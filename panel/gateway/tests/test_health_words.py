"""Which words of a health check may stand on a wall (C-04 to C-06). Every value here is made up."""

from __future__ import annotations

import time

import pytest

from panel_gateway.health_words import tells_secret, words


@pytest.mark.parametrize("text", [
    "Made-up Side Door", "Hall Lamp 2", "MX1800", "off", "104ms", "58%", "12% (critical ≤15%)", "Bücherei · Süd",
    "voice-parakeet-0.6b-v2 · 18ms", "toucan, 54 voices · 12ms", "timeout (partial failure)", "Expected 'on', got 'off'",
    "14/18 event sensors available (3 on disabled channels or expected-offline devices)", "Waiting for recovery... 45s/300s",
    "STT/TTS ok", "retry at 14:55", "at 09:05:30", "next restart allowed 2031-12-16T09:05:00", "Cap reached: 3/3 restarts in 24h",
    "Error: Connection refused", "Discovery failed: ClientConnectorError",
    "The made-up printer was offline. Restarted its plug; it came back at 05:16.",
])
def test_plain_words_pass_unchanged(text: str) -> None:
    assert words(text, 200) == text


@pytest.mark.parametrize(("text", "shown"), [
    ("See http://192.0.2.7:3000/d/abc for more", "See … for more"), ("wss://made.example/x down", "… down"),
    ("www.made.example", None), ("192.0.2.7", None), ("Ping 192.0.2.7 timeout", "Ping … timeout"), ("(192.0.2.7) down", "down"),
    ("2001:db8::7 down", "… down"), ("fe80::1ff:fe23:4567:890a", None), ("02:00:5e:10:00:0a", None), ("02-00-5E-10-00-0A lost", "… lost"),
    ("made-up-host:8123 down", "… down"), ("printer.lan gone", "… gone"), ("mail house@made.example", "mail …"),
    ("/config/made.yaml missing", "… missing"), ("Check made.yaml, please", "Check …, please"), ("C:\\made\\up", None), ("~/made", None),
    ("config/made/up broken", "… broken"),
    ("token=abc123 used", "… used"), ("Password: made-up", None), ("api_key: 'made up'", None), ("Authorization: Bearer abc", None),
    ("sent Bearer abcdefgh1", "sent …"), ("client_secret=made", None),
    ("ghp_abcdefghij0123456789abcdefghij", None), ("a1b2c3d4-1111-2222-3333-444455556666", None), ("id 0123456789ab", "id …"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3", None), ("object at 0x7f3a5c", "object at …"), ("x" * 70, None),
    ("a, 192.0.2.7, 192.0.2.8, 192.0.2.9", "a, …"),
    ("192-0-2-7", None), ("192.0.2.x", None), ("192.0.2/24", None), ("１９２.０.２.７", None), ("made．example", None), ("made。example", None),
    ("02.00.5e.10.00.0a", None), ("AA BB CC DD EE FF lost", "… lost"),
    ("grafana.k8s", None), ("printer.iot1", None), ("made.example-1", None),
    ("passcode: 4821", None), ("PIN: 4821", None), ("psk: hunter2", None), ("key=abc123def", None), ("auth=abc123", None),
    ("access_key=AKIA1234", None), ("sk-ant-api03-abcdEFGH", None), ("xoxb-1234-5678-abc", None),
    ("MadePool(host='made', port=443) down", "… down"),
])
def test_addresses_links_paths_and_secrets_are_left_out(text: str, shown: str | None) -> None:
    assert words(text, 200) == shown


@pytest.mark.parametrize("text", [
    "Password is hunter2", "password: correct horse battery", "Changed the wifi password to swordfish", "ｐａｓｓｗｏｒｄ is swordfish",
    "Sent Bearer abcdefghi",
    # One of the words, and digits or a word that mixes both, in any order.
    "token abcdef12345", "PIN: 4821", "4711 is the PIN", "the pin for the front door is now ４７１１", "door code 4711", "Access Code 47-11",
    "unlock code changed to 4 7 1 1", "CODES (4711)", "Try 4711, it is the new combination", "use hunter2 as password", "pass hunter2", "PW hunter2",
    "psk hunter2", "access_key AKIA1234", "wifi-key2 hunter2", "The new passphrase for the plug works: h2o", "secret abc-1",
    # Harmless, and hidden all the same.
    "Exit code 137, restarted it", "Changed the code on 2031-12-16", "The token expired, back after 5m",
])
def test_a_note_that_seems_to_tell_a_secret_is_known(text: str) -> None:
    assert tells_secret(text)


@pytest.mark.parametrize("text", [
    "Restarted the plug at 05:16. The token expired, so I renewed it.", "The keypad was offline for 300 seconds", "The monkey took 300 bananas",
    "Pinned the fan to 400", "Password reset by hand", "Passed 4711 on, decoded h264", "The printer was out of paper",
    "Moved talos-made-01 and made-7d9f8b6c5-xk2lp", "Attempt 2 of 3 with the new key",
])
def test_an_ordinary_note_is_no_secret(text: str) -> None:
    assert not tells_secret(text)


@pytest.mark.parametrize("text", ["talos-made-01", "made-7d9f8b6c5-xk2lp", "Cannot connect to host nas", "1.31.5", "1.31.x", "v2.0.1-rc1", "2031-12-16"])
def test_the_bare_name_of_a_machine_and_a_version_stay(text: str) -> None:
    assert words(text, 200) == text


@pytest.mark.parametrize(("text", "shown"), [
    ("Newest event 52s ago (binary_sensor.made_up_door_contact)", "Newest event 52s ago (made up door contact)"),
    ("switch.plug did not turn back on", "plug did not turn back on"), ("custom.made_up", "made up"),
    ("Freshest: guest_spa_light_2 updated 4855s ago", "Freshest: guest spa light 2 updated 4855s ago"),
    ("hall_sensor_x2_presence", "hall sensor x2 presence"),
])
def test_an_entity_reads_as_words(text: str, shown: str) -> None:
    assert words(text, 200) == shown


@pytest.mark.parametrize(("text", "shown"), [
    ("Error: MadePool(host='192.0.2.7', port=80): Max retries (Caused by <x object at 0x7f>: [Errno 111] Connection refused)",
     "Error: connection refused"),
    ("Error: Cannot connect to host made.lan:80 ssl:default [Connect call failed]", "Error: cannot connect"),
    ("publish failed: [Errno 113] No route to host", "publish failed: not reachable"),
    ("error reading state: {'made': 'up'}", "error reading state"),
    ("Repair error: https://made.example/api timed out (attempt 2; retry at 14:55)", "Repair error: timed out (attempt 2; retry at 14:55)"),
])
def test_an_exception_keeps_its_reason_only(text: str, shown: str) -> None:
    assert words(text, 200) == shown


def test_nothing_hides_or_turns_the_text_and_it_has_an_end() -> None:
    assert words("a\u202eb\x00c\nd\u200be", 200) == "a b c d e"
    assert words("one two three", 8) == "one two…" and words("one two", 7) == "one two"
    nothing: tuple[object, ...] = (None, 5, True, [], {}, b"text", "", "  ", "…", "()", "—")
    assert all(words(raw, 200) is None for raw in nothing)
    # A text that is cut before it is read never ends in half an address.
    assert "192" not in (words("ab " * 664 + "x 192.0.2.7 y", 5000) or "")


def test_no_text_takes_long() -> None:
    # Far above what a wall needs, for patterns that would take seconds if one of them ran away.
    parts = ("a", "a.", "_a", "a_", "a-", "1:", "(", "token", "error ", "failed ", "…", "\"'", "a@", "0", "a=", "code ", "pass ", "1 ", "is ", "as a ", "sensor.a_", "a/", "key ", "a( =", "0a ", "\ufdfa")
    started = time.process_time()
    for part in parts:
        words(part * 5000, 200)
        words((part * 30)[:60] + " " + part * 5000, 200)
        tells_secret(part * 5000)
        tells_secret((part + " ") * 5000)
    assert time.process_time() - started < 2
