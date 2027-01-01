"""Password rules and hashing (FR-SEC-01, decision 5.1)."""

from __future__ import annotations

import pytest

from pmp.core import UserError, check_password
from pmp.core.users import _verify, hash_password


@pytest.mark.parametrize(
    ("password", "problem"),
    [
        ("short-pw", "at least 12"),
        ("x" * 129, "at most 128"),  # ASVS 2.1.2
        ("xx-alice-pass-xx", "username"),
        ("XXALICEXXXXXXX", "username"),
        ("x" * 128, "repeats itself"),
        ("abcabcabcabcabc", "repeats itself"),
        ("123456789012", "follows a sequence"),
        ("qwertyuiop12", "follows a sequence"),
        ("1qaz2wsx3edc", "follows a sequence"),
        ("password1234", "common words"),
        ("P@ssw0rd2026!", "common words"),
        ("Welcome2026!!", "common words"),
        ("the pump is my password", "common words"),
    ],
)
def test_weak_passwords_are_refused(password: str, problem: str) -> None:
    with pytest.raises(UserError, match=problem):
        check_password("alice", password)


@pytest.mark.parametrize(
    "password", ["correct horse battery", "Kettle-Orbit-71", "tk8#Lq0vR2m!", "mnbt" * 31 + "axyz"]
)
def test_a_long_or_random_password_is_fine(password: str) -> None:
    check_password("alice", password)


def test_hashes_are_argon2id_and_salted() -> None:
    first, second = hash_password("correct horse battery"), hash_password("correct horse battery")
    assert first.startswith("$argon2id$")
    assert first != second
    assert _verify(first, "correct horse battery")
    assert not _verify(first, "wrong horse battery")
    assert not _verify("not a hash", "anything")
