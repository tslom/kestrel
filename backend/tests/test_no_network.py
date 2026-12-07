import re
import socket
import urllib.request

import pytest

from conftest import NO_NETWORK


def test_an_outbound_fetch_is_refused_with_the_fix_in_the_message():
    with pytest.raises(OSError, match="no network in tests"):
        urllib.request.urlopen("https://example.com", timeout=2)


def test_a_raw_connect_to_another_machine_is_refused():
    with socket.socket() as s, pytest.raises(OSError, match=re.escape(NO_NETWORK)):
        s.connect(("93.184.216.34", 443))


def test_loopback_still_resolves():
    assert socket.getaddrinfo("localhost", 80)
