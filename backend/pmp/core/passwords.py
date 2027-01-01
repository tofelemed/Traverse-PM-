"""Which new passwords are refused (decision 5.1, ASVS 6.2.4, NIST SP 800-63B §5.1.1.2).

Length matters more than character classes, so there is no rule about digits or symbols.
What is refused is what a guesser tries first: a common word with digits around it, one
character or a short piece repeated, and runs along the alphabet, the digits or the keyboard.
PMP has no list of leaked passwords: plants often have no internet, and a list ages.
"""

from __future__ import annotations

from itertools import pairwise

MIN_PASSWORD = 12
MAX_PASSWORD = 128  # ASVS 6.2.9: at least 64 allowed
MIN_DIFFERENT = 5  # characters
MIN_PIECES = 4  # a run such as "4567", "qwer" or "aaa" counts as one piece

# Words of passwords that guessers try first, and those of this field.
_COMMON = frozenset(
    """
    access account admin administrator alert april asset august autumn change changeme company
    compressor control december default demo dragon engineer equipment factory february football
    friday guest hello iloveyou industrial is january july june letmein login machine
    maintenance manager march master may monday monitor monkey my new november october operator
    our passphrase password passwort plant platform please pmp predictive princess production
    pump qwerty refinery reliability root saturday secret security september service shadow
    shutdown spring summer sunday sunshine superman superuser support system temp temporary test
    the this thursday tuesday turbine user valve vibration viewer wednesday welcome winter your
    """.split()  # noqa: SIM905  (a list of words reads better than 90 strings)
)
_LOOKALIKES = str.maketrans("0134578@$!", "oleastbasi")
_RUNS = (
    "abcdefghijklmnopqrstuvwxyz",
    "01234567890",
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "qwertzuiop",
    "azertyuiop",
    *("1qaz", "2wsx", "3edc", "4rfv", "5tgb", "6yhn", "7ujm"),
)


def _neighbours() -> frozenset[str]:
    pairs = set()
    for run in _RUNS:
        for a, b in pairwise(run):
            pairs |= {a + b, b + a}
    return frozenset(pairs)


_NEXT_TO = _neighbours()


def _pieces(text: str) -> int:
    """How many runs the text is made of; a random text has nearly one for each character."""
    return 1 + sum(1 for a, b in pairwise(text) if a != b and a + b not in _NEXT_TO)


def _only_common_words(letters: str) -> bool:
    """Whether the letters are common words and nothing else, such as "passwordadmin"."""
    reached = {0}
    for end in range(1, len(letters) + 1):
        if any(letters[start:end] in _COMMON for start in reached):
            reached.add(end)
    return len(letters) in reached


def weakness(username: str, password: str) -> str | None:
    """Why the password is refused, in words for the person choosing it; None: accepted."""
    if len(password) < MIN_PASSWORD:
        return f"Passwords need at least {MIN_PASSWORD} characters"
    if len(password) > MAX_PASSWORD:
        return f"Passwords may have at most {MAX_PASSWORD} characters"
    text = password.casefold()
    if username.strip().casefold() in text:
        return "A password may not contain the username"
    repeated = (text + text).find(text, 1) < len(text)
    if repeated or len(set(text)) < MIN_DIFFERENT or _pieces(text) < MIN_PIECES:
        return "This password is easy to guess: it repeats itself or follows a sequence"
    plain = "".join(c for c in text if c.isalpha())
    inner = text.strip("0123456789 !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
    disguised = "".join(c for c in inner.translate(_LOOKALIKES) if c.isalpha())
    if _only_common_words(plain) or _only_common_words(disguised):
        return "This password is easy to guess: it has only common words, digits or symbols"
    return None
