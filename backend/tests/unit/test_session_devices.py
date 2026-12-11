"""Device, browser and system names read from User-Agent headers, and session id parsing."""

import pytest

from app.core.sessions import describeUserAgent, parseSessionId

CHROME_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
EDGE_WINDOWS = CHROME_WINDOWS + " Edg/131.0.0.0"
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
SAFARI_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Safari/605.1.15"
)
SAFARI_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Mobile/15E148 Safari/604.1"
)
CHROME_IPAD = (
    "Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1"
)
CHROME_ANDROID_PHONE = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)
SAMSUNG_TABLET = (
    "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) "
    "SamsungBrowser/26.0 Chrome/122.0.0.0 Safari/537.36"
)
CHROMEBOOK = (
    "Mozilla/5.0 (X11; CrOS x86_64 15917.71.0) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@pytest.mark.parametrize(
    "agent, browser, system, device",
    [
        (CHROME_WINDOWS, "Chrome", "Windows", "Windows computer"),
        (EDGE_WINDOWS, "Edge", "Windows", "Windows computer"),
        (FIREFOX_LINUX, "Firefox", "Linux", "Linux computer"),
        (SAFARI_MAC, "Safari", "macOS", "Mac"),
        (SAFARI_IPHONE, "Safari", "iOS", "iPhone"),
        (CHROME_IPAD, "Chrome", "iPadOS", "iPad"),
        (CHROME_ANDROID_PHONE, "Chrome", "Android", "Android phone"),
        (SAMSUNG_TABLET, "Samsung Internet", "Android", "Android tablet"),
        (CHROMEBOOK, "Chrome", "ChromeOS", "Chromebook"),
        ("curl/8.5.0", "App or script", "Unknown system", "Unknown device"),
        (None, "Unknown browser", "Unknown system", "Unknown device"),
    ],
)
def test_user_agents_read_as_plain_names(agent, browser, system, device):
    assert describeUserAgent(agent) == {"browser": browser, "os": system, "deviceName": device}


def test_session_ids_parse_only_from_uuid_text():
    assert parseSessionId("0F8FAD5B-D9CB-469F-A165-70867728950E") == "0f8fad5b-d9cb-469f-a165-70867728950e"
    assert parseSessionId("not-a-uuid") is None
    assert parseSessionId(None) is None
    assert parseSessionId(12) is None
