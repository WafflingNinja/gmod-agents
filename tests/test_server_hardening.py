"""HTTP hardening: auth fail-open, Origin/Host/Content-Type checks, framing."""

import http.client
import json
import socket
import threading

import pytest

from daemon.config import ConfigError
from daemon.server import Daemon, make_handler, serve


@pytest.fixture
def srv(make_cfg, monkeypatch):
    servers = []

    def _start(token=None):
        if token:
            monkeypatch.setenv("T_TOKEN", token)
        d = Daemon(make_cfg(server={"token_env": "T_TOKEN"} if token else {}), seed=1)
        httpd = serve(d, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return httpd.server_address[1]

    yield _start
    for s in servers:
        s.shutdown()
        s.server_close()


def call(port, method="GET", path="/v1/health", body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Content-Type": "application/json"} if method == "POST" else {}
    h.update(headers or {})
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read()
    conn.close()
    return r.status, json.loads(data)


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", ""])
def test_non_loopback_without_token_refuses(make_cfg, host):
    d = Daemon(make_cfg(), seed=1)
    with pytest.raises(ConfigError, match="token"):
        serve(d, host, 0)


def test_non_loopback_with_token_starts(make_cfg, monkeypatch):
    monkeypatch.setenv("T_TOKEN", "s3cret")
    d = Daemon(make_cfg(server={"token_env": "T_TOKEN"}), seed=1)
    httpd = serve(d, "0.0.0.0", 0)
    httpd.server_close()


def test_loopback_without_token_works(srv):
    assert call(srv())[0] == 200


def test_post_requires_json_content_type(srv):
    port = srv()
    assert call(port, "POST", "/v1/hello", "{}", {"Content-Type": "text/plain"})[0] == 415
    assert call(port, "POST", "/v1/hello", "{}", {"Content-Type": "application/json; charset=utf-8"})[0] == 200


def test_origin_header_rejected(srv):
    assert call(srv(), headers={"Origin": "http://evil.example"})[0] == 403


@pytest.mark.parametrize("host", ["evil.example", "evil.example:80", "127.0.0.1:1", "localhost"])
def test_bad_host_header_rejected(srv, host):
    assert call(srv(), headers={"Host": host})[0] == 403


def test_good_host_headers_accepted(srv):
    port = srv()
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
        assert call(port, headers={"Host": host})[0] == 200


def test_negative_content_length_is_400(srv):
    assert call(srv(), "POST", "/v1/hello", "{}", {"Content-Length": "-5"})[0] == 400


def test_handler_has_socket_timeout():
    assert make_handler(None).timeout == 10


def test_rejected_request_closes_connection(srv):
    port = srv(token="tok")
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(b"POST /v1/sync HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n"
              b"Content-Length: 20\r\n\r\n{\"bots\":{}}" % port)  # body incomplete, no token
    data = b""
    while chunk := s.recv(4096):
        data += chunk  # ends only if the server closed the connection
    s.close()
    assert data.startswith(b"HTTP/1.1 401")
    assert b"close" in data.lower()
