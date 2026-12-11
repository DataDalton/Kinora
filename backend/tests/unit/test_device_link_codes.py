"""User codes, device code hashing and device names of TV sign-in links."""

import hashlib

from app.core import device_links as links

SAMSUNG_TV = (
    "Mozilla/5.0 (SMART-TV; LINUX; Tizen 7.0) AppleWebKit/537.36 (KHTML, like Gecko) "
    "SamsungBrowser/5.0 Chrome/94.0.4606.31 TV Safari/537.36"
)
LG_TV = "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/108.0 Safari/537.36"
FIRE_TV = "Mozilla/5.0 (Linux; Android 9; AFTKA Build/PS7633) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def test_user_codes_use_only_the_alphabet_without_look_alike_characters():
    for lookAlike in "0O1IL5SZBAEU":
        assert lookAlike not in links.USER_CODE_ALPHABET
    codes = {links.newUserCode() for _ in range(200)}
    assert len(codes) > 190
    for code in codes:
        assert len(code) == links.USER_CODE_LENGTH
        assert set(code) <= set(links.USER_CODE_ALPHABET)


def test_typed_codes_are_normalized_and_bad_ones_refused():
    code = "CDFG2346"
    assert links.normalizeUserCode("cdfg-2346") == code
    assert links.normalizeUserCode(" cdfg 2346 ") == code
    assert links.normalizeUserCode(links.formatUserCode(code)) == code
    assert links.formatUserCode(code) == "CDFG-2346"
    assert links.normalizeUserCode("CDFG234") is None
    assert links.normalizeUserCode("CDFG2340") is None
    assert links.normalizeUserCode("") is None
    assert links.normalizeUserCode(None) is None


def test_device_codes_are_stored_as_sha256():
    assert links.hashDeviceCode("abc") == hashlib.sha256(b"abc").hexdigest()
    assert len(links.hashDeviceCode("abc")) == 64


def test_device_names_prefer_the_sent_name_then_the_tv_then_the_browser():
    assert links.deviceNameFor("  Living   room TV ", SAMSUNG_TV) == "Living room TV"
    assert links.deviceNameFor(None, SAMSUNG_TV) == "Samsung TV"
    assert links.deviceNameFor("", LG_TV) == "LG TV"
    assert links.deviceNameFor(None, FIRE_TV) == "Fire TV"
    assert links.deviceNameFor(None, CHROME_WINDOWS) == "Chrome on Windows computer"
    assert links.deviceNameFor(None, None) == "Unknown device"
    assert len(links.deviceNameFor("x" * 500, None)) == links.DEVICE_NAME_MAX_LENGTH
