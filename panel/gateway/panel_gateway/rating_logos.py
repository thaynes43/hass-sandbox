"""The logos beside a film's ratings: the pictures of the media dashboard's own card, 40 pixels high.

They are part of this build and come from ``appdaemon/apps/media_dashboard_app/icons``. A score picks one of
them here, by the card's rule: Rotten Tomatoes calls 60 % and more fresh.
"""

from __future__ import annotations

from base64 import b64decode

FRESH = 60


def rating_logo(source: str, score: str) -> bytes | None:
    """The PNG for one rating as the browser shows it, or ``None`` for a source without a logo."""
    rotten = source in ("critics", "audience") and score.isascii() and score.isdigit() and int(score[:4]) < FRESH
    data = _LOGOS.get(source + "-rotten" if rotten else source) if source.isalpha() else None
    return None if data is None else b64decode(data)


_LOGOS = {
    "tmdb": (
        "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"
        "rkJggg=="
    ),
    "imdb": (
        "iVBORw0KGgoAAAANSUhEUgAAAE8AAAAoCAMAAACIG1dWAAABhWlDQ1BJQ0MgUHJvZmlsZQAAeJx9kT1Iw0AcxV9TtSItRewg4pCh"
        "OlkQFXGUKhbBQmkrtOpgcumH0KQhSXFxFFwLDn4sVh1cnHV1cBUEwQ8QRycnRRcp8X9JoUWMB8f9eHfvcfcOEBoVpppd44CqWUY6"
        "ERdz+RUx8IoAQgijB/0SM/VkZiELz/F1Dx9f72I8y/vcnyOkFEwG+ETiWaYbFvE68fSmpXPeJ46wsqQQnxOPGXRB4keuyy6/cS45"
        "LPDMiJFNzxFHiMVSB8sdzMqGSjxFHFVUjfKFnMsK5y3OaqXGWvfkLwwWtOUM12kOI4FFJJGCCBk1bKACCzFaNVJMpGk/7uEfcvwp"
        "csnk2gAjxzyqUCE5fvA/+N2tWZyccJOCcaD7xbY/RoDALtCs2/b3sW03TwD/M3Cltf3VBjDzSXq9rUWPgPA2cHHd1uQ94HIHGHzS"
        "JUNyJD9NoVgE3s/om/LAwC3Qt+r21trH6QOQpa6WboCDQ2C0RNlrHu/u7ezt3zOt/n4AIF5yhptRUgAAAAB4UExURfbHAAEAAP7U"
        "AOa6AKWFAEU4AC4lAJd6ABsVALuXACEbAGtWAN6zAAAAAGFOAP//APfIAPbHANKpAHlhAFZFAPK1APXFAPfIAIZsAMKcAP8AAP/l"
        "ADwxAJ6AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAM8nlkYAAAAodFJOU/7///////////////8A/wFU1////wqJrP//"
        "Af///wAAAAAAAAAAAAA8WIGfAAAB6klEQVR42q2XCbKCMAxAQ0oXrGUrKqj//tf8XRGsiKONM06amjdpCUkEpZpGndpLB79Id2lP"
        "FqRAma+2A4TfBKFrTWgKrk1zhjxybporNOqMmXh4Vg2oFvJJq+DkHgR6eWi4sK7sOJ9mvfKP5QQ+vLGW5qMB+tqJrEsAIoPOAaba"
        "LqTmvJyIg7hdWU/rAOHiNllhRRCsiiA1Qh91BsiLh4j6aHl+wZcR4gV83lHvt+AZxqxTwLJYyqE3vINT/1Ynjlmc8gqC4yavGDZ4"
        "sM3rUac8RufdwDPnTR7LS96EMuVVt2CsIq/EUlLJyS6PI0155UOJ8cngusfTID7hxR8NuMOTpPiEF4HsXXw2HalNPyH2eBIHn0Lk"
        "DW8wQFEGZef+Qqq/5cm74dmL1h/zxFseDYfmeXg6pl55yMMLXmLKxAtpw3qR5/5CqaIkE89zDCgTLxTYMRcP794r13nDS1SlPP4d"
        "z9fm/plX3cav3jfvL8gzj1eHp3qqb/pFAUx4la9Bz7xFN4j1avigXkl0CUjxuMGjcz+ayyUuO1zCI8zV3A3eol+ObHncLvTzhOcs"
        "/BVPMKqtc+D1IJlgmsR+7ucNcrRijVGxlrgx261OIAyLcQuBzONjG+ahTGLmodzzWu55Mve8m3sez/x/4R8W6x8qRdYGZAAAAABJ"
        "RU5ErkJggg=="
    ),
    "critics": (
        "iVBORw0KGgoAAAANSUhEUgAAACcAAAAoCAMAAABKKxPSAAABhGlDQ1BJQ0MgUHJvZmlsZQAAeJx9kT1Iw0AcxV9TtSItImYQcchQ"
        "nSyIijhKFYtgobQVWnUwufQLmjQkKS6OgmvBwY/FqoOLs64OroIg+AHi6OSk6CIl/i8ptIj14Lgf7+497t4BQr3MNKtrAtB020zG"
        "olImuyoFXtEDEQOYRUhmlhFPLabRcXzdw8fXuwjP6nzuzxFScxYDfBLxHDNMm3iDeGbTNjjvE4usKKvE58TjJl2Q+JHrisdvnAsu"
        "CzxTNNPJeWKRWCq0sdLGrGhqxNPEYVXTKV/IeKxy3uKslauseU/+wmBOX0lxneYIYlhCHAlIUFBFCWXYiNCqk2IhSfvRDv5h158g"
        "l0KuEhg5FlCBBtn1g//B726t/NSklxSMAt0vjvMxCgR2gUbNcb6PHadxAvifgSu95a/UgdlP0mstLXwE9G8DF9ctTdkDLneAoSdD"
        "NmVX8tMU8nng/Yy+KQsM3gJ9a15vzX2cPgBp6mr5Bjg4BMYKlL3e4d297b39e6bZ3w+nSnK8Jdv8MAAAAHhQTFRFZGoeALAjBY4s"
        "FXEVDpAsklgYNHwl+yIDzEMQAP//qgAAqlUAtksT+jIKAAAAAJMt/wAADYsq/i0I+TEJ+TEI+TEJ/38A+jEJ+jEJAJIsAH8AAJEs"
        "AP8AAZEt/1UAAIsv/ykGAJYvAJEtAJMttksT9zkH+jIJAJMs7NPGXgAAACh0Uk5T5gZZA+Ll6C3qAwMDrf4A/AHx/JAxsAJu1HAC"
        "ywGrAxIODVOP5BBSK5nUzjMAAAF+SURBVHjazZTploMgDIWjXWchgKKCS93t+7/hEFtbW23Lz7nnqCCfN0EggDMZH1Pc2Eaa4pNg"
        "auR4zjivcwt5NeIrLq+9csu5wY2xeHG2361xHt3SjGd1wUnGq9MVLsfStEXbcp6NWDm+Tb2Fn+FzZY0xzbnEWXDi8rLY8qVk4aOI"
        "536lafw2e2Dk+Gi/8OfOUcZNsbCD3W73q1DM8muy+fhWyj10LLBiLEEhLlzqX732HUWTzI6OyEUhxoK4fGPGbCSwQHLJ4UbcwBNx"
        "MR4YO3ZHspFkt9BgcwQhempTnADIdEVKxCAwuvW7jgVrXIQxoLr3g1WKDG1+EfusEKFywJjuYXDhmILQiUsgcuLCf8+5zjdx4gZQ"
        "TlwFlXZbX3QJbPeLcNgItP9ODobjfo5Pn35hQufDXr3+MIkTcfbAKf0Wu5xftMfzoN8FFVPd+Mb+xfJpNbpN9cU21cpsdFJdy9BU"
        "J8lbhY/Ro6SnnJ7qPdlXQxiNrNZhoihzMQ3/AdivWdE5N5HQAAAAAElFTkSuQmCC"
    ),
    "critics-rotten": (
        "iVBORw0KGgoAAAANSUhEUgAAACkAAAAoCAMAAABU4iNhAAABhGlDQ1BJQ0MgUHJvZmlsZQAAeJx9kT1Iw0AcxV9TtSItImYQcchQ"
        "nSyIijhKFYtgobQVWnUwufQLmjQkKS6OgmvBwY/FqoOLs64OroIg+AHi6OSk6CIl/i8ptIj14Lgf7+497t4BQr3MNKtrAtB020zG"
        "olImuyoFXtEDEQOYRUhmlhFPLabRcXzdw8fXuwjP6nzuzxFScxYDfBLxHDNMm3iDeGbTNjjvE4usKKvE58TjJl2Q+JHrisdvnAsu"
        "CzxTNNPJeWKRWCq0sdLGrGhqxNPEYVXTKV/IeKxy3uKslauseU/+wmBOX0lxneYIYlhCHAlIUFBFCWXYiNCqk2IhSfvRDv5h158g"
        "l0KuEhg5FlCBBtn1g//B726t/NSklxSMAt0vjvMxCgR2gUbNcb6PHadxAvifgSu95a/UgdlP0mstLXwE9G8DF9ctTdkDLneAoSdD"
        "NmVX8tMU8nng/Yy+KQsM3gJ9a15vzX2cPgBp6mr5Bjg4BMYKlL3e4d297b39e6bZ3w+nSnK8Jdv8MAAAAHhQTFRFCchVAAAACtNZ"
        "AP8ACchUCcZTAP9/CchVCchUAKpVCcdUCcdUAH9/CsdUAL8/A7lRAP9VA9hXAH8AAMxmAJlmAKoAB79PAL9/AMwzAP//AAAAAAAA"
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAjO1RfAAAACh0Uk5T/QD+AbAuAs5SA45tAhQEDQMHAgUFAyAEBQEA"
        "AAAAAAAAAAAAAAAAAGzgv1QAAAIaSURBVHjafVXZluwgCARxN5ql527//6MX1EST6WlOP6gpEYqCBpzNRK2jx7cG14qWEkGxQVwX"
        "+oQ8MCqopiL++oC0aOCyjPQzMmBSF9LwxXa6hY2+IfVAet6y9XDtB2TzyTiTks8N+v71GueBv7WQwS8sDWm3EALh8fd0qnRjLTt1"
        "BmMFGc7cce9QZqnIwXXTreKTOJYY/YqWH0wjoRtrcgD8VQrjOAmy6K8wC424VeJHwPcN57vgq6WV2f+fiYuGHMHghmRze2xb5scV"
        "H+C0TbiXQpIvhxKMg3t1YToworu2dDOOuRCW/OAbok8doc6YxPQuvMCltZrWdE22TjdlU+OT/agb4jRtXl3kre4Hrj6+ATMZAiK7"
        "Xaqr5czePaAqLetTycuLBYKrvkM54z3QjKQmkYL++b6wRrZ0OGeEuzE5r0Z/Syv6vWm36bMkBz+YlCsmk6smIWsFH0w0D9GI6pK6"
        "O3mzBGmQMNddgb7WTt9de5x32mBXkHK5i3oQMQO/cO8qYBflDlVxKFmvGMpyIm15zdphEbBXdfafJXq1mnIfHxS2mRYHEhozoTO3"
        "0dSP3IAH5qEFpWHB4lMyMjK4WdIVC5FcvKDKQ59PRLX2I7T2Bsumh0NQR992qmREVocY/3wlNu4EswRnn6aOLZmL2Zj1Nr3l/MqI"
        "kz9nbdUct9wNyV9TJU1qtIy/CktPn3XaR+10XPHfc87/B6v7EDJKXZU0AAAAAElFTkSuQmCC"
    ),
    "audience": (
        "iVBORw0KGgoAAAANSUhEUgAAAB4AAAAoCAMAAADezbogAAAAeFBMVEX62h/32NXvq6XYKRrXJRf96wvvoiLZMSPiYVbWJxXuXCP5"
        "0x/iWyzog3v50h//rQDywb2yGRn/amr///9/AACqVQB/fwC2bW3uliT+/f350yAAAADaNij66ujYKRr/AADdRjfYKyjVFwfjOSrl"
        "dWztl4/gV0v42dbQ1CvyAAAAKHRSTlP14u6hZAvnz+wiF2ns6KID5AMFAQIDAgda+/4A+ez2AvH4/P/s9Oveajd59wAAAg5JREFU"
        "eNp1lImWoyAQRRFQcM/SPTOERYxG//8P+wEa7ZmeOklY7quiiiVEJ8vxyfOuqztSh942TXZa5b2uySNYneQHrnTePTp8k3V1vvGI"
        "e4SFI3kclvdVwkPfa4Q9swdBAtXbO6+/wShAghCQoa//ct3sj9aDJv+sursXrIR3/5Nn4iPLCS/IfwSkmTgRDfCPAkKMIGJskv8R"
        "hCRYmIkRNpkgwHDnoUeKwo8bNuNofFMc1jSYMyZg3iwOPUjGMJN6sXWL54RL+/JxOCW6t55a4NJYpaTzkDjnth/v3ayUNSUpRabU"
        "60mVXSmdjZkpXa1qny+lMlGSm6ABtyrYxZk1diT0irI70Qw6+pRxljqTxc7iLgHjQFkbvJZv2HqHdubAHElkzttzcGtiwhEv+xCy"
        "8YRRF3Co7IRjcESLdQUsQLz7hteQSyaGiLOQ6brhKKNPJETFDXftzlDi/LxEbHaMcl5MD2SIhbdhGw78CpvWJszbbYw1zxhlRyxD"
        "NHrGMdjC9Sf51KXcFjvwjEytL6N3KHwNB3isvaBOKzaMyqyT227FvfdQZRu+MmAjj71ODc4LdeMlMgRObm8s44FcwwPWJRZeDjcV"
        "lsqkqPRHeMA3zXEpz96ZWxpX6V/pfX/oSkzTnNmQOTQXOU2sQtjt+V/1by6cm6Q0RvrJOcbvmHz/9UB4rTgT4SILxqs0BfsCHBNo"
        "7Wj3efkAAAAASUVORK5CYII="
    ),
    "audience-rotten": (
        "iVBORw0KGgoAAAANSUhEUgAAADUAAAAoCAMAAABpcEIHAAAAeFBMVEUfn1ASok7V7d1Ls3OY06710yAQmUUA/QH74xMCfxS238YW"
        "aDQQmkYBfHl0xJIGlDpgvIMHjjv50x+WpikSnTsGlj1dqzn30h9TeSoA/39Xx2O1wipLtHhcuYuqqlWZzMz/AAD///8AAAD9/v0R"
        "m0YXWS/50yADlToWFXRyAAAAKHRSTlPqGt3u4epcARcC4+eiAuOk59ed2BV021njAg3eEQsDBQEBAPv4/f38ph7iYQAAAnFJREFU"
        "eNqdln23myAMxoOKoqK19u62u3u5G431+3/DJSACarudPef0j/bkR8KTAAWzVVXVrMp9E0KUJGG6OAai8E5Q9Pr1O4V/OZ0AWVqY"
        "r3uqEvXy6+8fH4Kjz+czIkBuKQB4M9WGqqq1GAqfZ47O+yLL7vfMpjojaNHtcgla/WQXH/qiaCh8UT7Tj9PUIpZGpJQoZ1q8sIun"
        "sqmmiTEQoUZgEzTC/Vg9pWqZmgDK4COY2pSwg7KsKPrcWWGhqQUd7asyAtFVljVNwcHg3J5J6FNNE2K8r04D9P2Qc/AchF6eOkcl"
        "gimXZW0ksHL2MSPdh9kXyH4EF8Fobs7QUyA5vnGRfIdAaeMnB94Ai/szQSiQqdp7D6X34m/UhGGqiIKnUIYxBbBOPmgcnlJNSpH1"
        "ix3walvFDKsZh1SWqiEVzRBZSA2LKHytJFcZU/Mzbak4FzV5Lzsk8JT6PzdeOp9SSb/yF/2KKZ6N2s8GvJwNiCZK/1ynl85k8w9z"
        "2LbJzHdU4sEZWU+Ko25SXi5SGbWeSj7C7jzm/jx6ioajvV0u0yTlQ5IIU44SlsD05LtrtMgR3yn4cns4jWq9bcgPnjy+aIY8XDTL"
        "Eu/yEUmOtkqg6xCwT5xrLG4LoKyPRFQlFUl3lBHH88H5KfU3mXKcjG7sirH+0EOajk2JvDel+J4njC4qdiB9GZaOyS1mlHuJomfI"
        "noGBG+gGGHfJpFpeomqZ5Q+G+ckD246BUh/sbFQQnlcRXtdPzqxPGmbbfUtF6Ai7x7zuOn+dC06tNZx4LmTg5I7yqKhF9M4bcx1H"
        "NbqOyesxFf+J8A/kL/oodR2v1OU/JczeyfX2rJEAAAAASUVORK5CYII="
    ),
}
