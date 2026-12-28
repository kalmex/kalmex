import pytest

from services.agent import sensitive


@pytest.mark.parametrize('prefix', ['Account', 'חשבון', 'Mon compte', 'Mi cuenta es'])
@pytest.mark.parametrize('number', ['ES91 2100 0418 4502 0005 1332', '4111111111111111',
                                    '123456782', '12-345-678901', '123-45-6789'])
def test_mask_by_shape(prefix, number):
    value = prefix + ' ' + number
    assert sensitive.mask(value, 'What is my account number?') == prefix + ' ••••' + number[-4:]
    assert sensitive.mask(value, number) == value


@pytest.mark.parametrize('value', ['total 1,250.00 EUR', '123456 EUR', '$123456', '123456.78',
                                   '+972 54 123 4567', '054-1234567', '2026-12-09'])
def test_amount_or_phone(value):
    assert sensitive.mask(value) == value
