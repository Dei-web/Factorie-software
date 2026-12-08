"""Reglas del proxy de salida, sin Docker ni Internet."""

import asyncio
import importlib.util

import pytest
from pydantic import ValidationError

from harness.execution.policy import RuntimePolicy
from harness.execution.runtime import IMAGE_DIR

spec = importlib.util.spec_from_file_location("factorie_proxy", IMAGE_DIR / "proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("pypi.org", True), ("a.pypi.org", False), ("evilpypi.org", False), ("pypi.org.evil.com", False),
        ("raw.gh.com", True), ("a.b.gh.com", True), ("gh.com", False), ("evilgh.com", False), ("", False),
    ],
)
def test_domain_matching(host, expected):
    assert proxy.is_allowed(host, ["pypi.org", "*.gh.com"]) is expected


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.1", "172.17.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1"]
)
def test_private_addresses_are_rejected(address):
    assert not proxy.is_public(address)
    assert proxy.is_public("151.101.0.223")


def _request(tmp_path, monkeypatch, data: bytes, address="10.0.0.5") -> bytes:
    async def resolve(host):
        return [address]

    monkeypatch.setattr(proxy, "resolve", resolve)

    async def scenario():
        path = str(tmp_path / "p.sock")
        server = await asyncio.start_unix_server(proxy.Proxy(["pypi.org"]).handle, path)
        async with server:
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(data)
            writer.write_eof()
            answer = await asyncio.wait_for(reader.read(), 5)
            writer.close()
            return answer

    return asyncio.run(scenario())


def test_allowed_name_pointing_to_private_address_is_denied(tmp_path, monkeypatch):
    answer = _request(tmp_path, monkeypatch, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n")
    assert b" 403 " in answer and b"direccion publica" in answer


@pytest.mark.parametrize("line", [b"GET http://pypi.org/ HTTP/1.1", b"CONNECT pypi.org:22 HTTP/1.1", b"CONNECT x HTTP/1.1", b"", b"\xff"])
def test_everything_else_is_denied(tmp_path, monkeypatch, line):
    assert b" 403 " in _request(tmp_path, monkeypatch, line + b"\r\n\r\n")


def test_truncated_request_closes_without_answer(tmp_path, monkeypatch):
    assert _request(tmp_path, monkeypatch, b"CONNECT pypi") == b""


@pytest.mark.parametrize("domain", ["*", "*.com:443", "https://pypi.org", "10.0.0.1", "--flag", "a b.com", ""])
def test_invalid_domains_are_rejected(domain):
    with pytest.raises(ValidationError):
        RuntimePolicy(allowed_domains=[domain])
