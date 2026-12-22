import pytest

from goway_lib.callers import caller_address, counted_as


@pytest.mark.parametrize(
    ("headers", "peer", "address"),
    [
        ({"x-forwarded-for": "6.6.6.6, 84.54.70.1"}, "10.0.0.2", "84.54.70.1"),
        ({"x-forwarded-for": "84.54.70.1"}, "10.0.0.2", "84.54.70.1"),
        ({}, "84.54.70.1", "84.54.70.1"),
        ({}, None, "unknown"),
    ],
)
def test_the_address_is_the_one_our_proxy_added(headers, peer, address):
    assert caller_address(headers, peer) == address


@pytest.mark.parametrize(
    ("address", "counted"),
    [
        ("84.54.70.1", "84.54.70.1"),
        ("::ffff:84.54.70.1", "84.54.70.1"),
        ("2a02:26f0:1:2:3:4:5:6", "2a02:26f0:1:2::/64"),
        ("unknown", "unknown"),
    ],
)
def test_an_ipv6_subscriber_is_one_caller(address, counted):
    assert counted_as(address) == counted
