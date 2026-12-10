import pytest

from nfe_bridge.documents import (
    InvalidAccessKey,
    build_access_key,
    cnpj_check_digits,
    format_cnpj,
    is_valid_cnpj,
    parse_access_key,
)


@pytest.mark.parametrize("cnpj", ["90.000.009/0001-95", "90000009000195", "90000001000129"])
def test_valid_cnpj(cnpj):
    assert is_valid_cnpj(cnpj)


@pytest.mark.parametrize("cnpj", ["90.000.009/0001-96", "00000000000000", "9000000900019", "", None, "abc"])
def test_invalid_cnpj(cnpj):
    assert not is_valid_cnpj(cnpj)


def test_check_digits_and_format():
    assert cnpj_check_digits("900000090001") == "95"
    assert format_cnpj("90000009000195") == "90.000.009/0001-95"


def test_access_key_round_trip():
    key = build_access_key("35", "2611", "90000009000195", "55", 1, 1234, "1", "12345678")
    parts = parse_access_key(key)
    assert len(key) == 44
    assert parts.issuer_cnpj == "90000009000195"
    assert parts.number == 1234 and parts.series == 1 and parts.model == "55"
    assert parts.year_month == "2611"


def test_access_key_wrong_check_digit():
    key = build_access_key("35", "2611", "90000009000195", "55", 1, 1234, "1", "12345678")
    tampered = key[:-1] + str((int(key[-1]) + 1) % 10)
    with pytest.raises(InvalidAccessKey):
        parse_access_key(tampered)


def test_access_key_wrong_length():
    with pytest.raises(InvalidAccessKey):
        parse_access_key("123")
