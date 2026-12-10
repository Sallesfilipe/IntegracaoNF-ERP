"""Validation of Brazilian fiscal identifiers: CNPJ and the 44-digit NF-e access key."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NON_DIGITS = re.compile(r"\D")


def only_digits(value: str | None) -> str:
    return _NON_DIGITS.sub("", value or "")


# --------------------------------------------------------------------------- CNPJ

_CNPJ_W1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
_CNPJ_W2 = (6,) + _CNPJ_W1


def _mod11_digit(digits: str, weights: tuple[int, ...]) -> int:
    rest = sum(int(d) * w for d, w in zip(digits, weights, strict=True)) % 11
    return 0 if rest < 2 else 11 - rest


def cnpj_check_digits(base12: str) -> str:
    """Return the two check digits for the first 12 digits of a CNPJ."""
    base12 = only_digits(base12)
    if len(base12) != 12:
        raise ValueError("CNPJ base must have 12 digits")
    d1 = _mod11_digit(base12, _CNPJ_W1)
    d2 = _mod11_digit(base12 + str(d1), _CNPJ_W2)
    return f"{d1}{d2}"


def is_valid_cnpj(value: str | None) -> bool:
    digits = only_digits(value)
    if len(digits) != 14 or digits == digits[0] * 14:
        return False
    return digits[12:] == cnpj_check_digits(digits[:12])


def format_cnpj(value: str) -> str:
    d = only_digits(value)
    if len(d) != 14:
        return value
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


# --------------------------------------------------------------------- access key


def access_key_check_digit(first43: str) -> int:
    """Mod-11 check digit of the NF-e access key (weights 2..9 from right to left)."""
    if len(first43) != 43 or not first43.isdigit():
        raise ValueError("access key body must have 43 digits")
    total, weight = 0, 2
    for d in reversed(first43):
        total += int(d) * weight
        weight = 2 if weight == 9 else weight + 1
    rest = total % 11
    return 0 if rest < 2 else 11 - rest


@dataclass(frozen=True)
class AccessKey:
    """The parts of a 44-digit NF-e access key."""

    value: str
    state_code: str      # cUF  (2)
    year_month: str      # AAMM (4)
    issuer_cnpj: str     # CNPJ (14)
    model: str           # mod  (2) - 55 = NF-e, 65 = NFC-e
    series: int          # serie (3)
    number: int          # nNF  (9)
    emission_type: str   # tpEmis (1)
    random_code: str     # cNF  (8)
    check_digit: int     # cDV  (1)


class InvalidAccessKey(ValueError):
    pass


def parse_access_key(value: str) -> AccessKey:
    key = only_digits(value)
    if len(key) != 44:
        raise InvalidAccessKey(f"a chave deve ter 44 dígitos (tem {len(key)})")
    if int(key[43]) != access_key_check_digit(key[:43]):
        raise InvalidAccessKey("dígito verificador da chave não confere")
    return AccessKey(
        value=key,
        state_code=key[0:2],
        year_month=key[2:6],
        issuer_cnpj=key[6:20],
        model=key[20:22],
        series=int(key[22:25]),
        number=int(key[25:34]),
        emission_type=key[34],
        random_code=key[35:43],
        check_digit=int(key[43]),
    )


def build_access_key(state_code: str, year_month: str, issuer_cnpj: str, model: str,
                     series: int, number: int, emission_type: str, random_code: str) -> str:
    """Assemble a valid access key (used by tests and the sample generator)."""
    body = (f"{state_code:0>2}{year_month:0>4}{only_digits(issuer_cnpj):0>14}{model:0>2}"
            f"{series:03d}{number:09d}{emission_type}{random_code:0>8}")
    return body + str(access_key_check_digit(body))
