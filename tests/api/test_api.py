
from __future__ import annotations

import pytest

from queria import api, core


def client(queria_api) -> api.Client:
    return api.Client("qk_testtoken123")


def test_a_dataset_name_separates_words_with_underscores() -> None:
    assert api.validate_name("sales_2026") == "sales_2026"
    assert api.validate_name("e_stat") == "e_stat"
    for bad in ("sales-2026", "Sales", "2sales", "s", "", "a" * 64):
        with pytest.raises(api.ApiError, match="not a usable dataset name"):
            api.validate_name(bad)


def test_a_handle_separates_words_the_other_way() -> None:
    assert api.validate_handle("alice-corp") == "alice-corp"
    for bad in ("alice_corp", "Alice", "2alice", "a", "", "a" * 64):
        with pytest.raises(api.ApiError, match="not a usable handle"):
            api.validate_handle(bad)


def test_a_slug_is_handle_then_name() -> None:
    assert api.parse_slug("alice/sales") == ("alice", "sales")
    with pytest.raises(api.ApiError, match="<handle>/<name>"):
        api.parse_slug("sales")


def test_a_public_url_carries_the_datasets_marker() -> None:
    assert (
        api.public_url("https://data.queria.io", "alice", "sales")
        == "https://data.queria.io/datasets/alice/sales"
    )
    assert (
        api.public_url("https://data.queria.io/", "alice", "sales")
        == "https://data.queria.io/datasets/alice/sales"
    )


def test_datasets_are_listed_and_found_by_name(queria_api) -> None:
    connected = client(queria_api)
    (dataset,) = connected.list_datasets()
    assert dataset.slug == "alice/sales"
    assert connected.find_dataset("nothing_here") is None


def test_a_client_without_a_token_is_refused() -> None:
    with pytest.raises(api.ApiError, match="queria login"):
        api.Client("")


def test_an_unreachable_api_is_reported_plainly(
    monkeypatch: pytest.MonkeyPatch, waits
) -> None:
    monkeypatch.setenv(api.ENV_API_URL, "http://127.0.0.1:1")
    with pytest.raises(api.ApiError, match="could not reach"):
        api.Client("qk_token").list_datasets()


def test_creating_in_your_own_account_sends_no_owner(queria_api) -> None:
    client("").create_dataset("sales_2027")
    _, body = queria_api.calls[-1]
    assert "owner" not in body


def test_creating_in_an_org_sends_the_handle(queria_api) -> None:
    client("").create_dataset("sales_2027", owner="queria")
    _, body = queria_api.calls[-1]
    assert body["owner"] == "queria"


def test_a_name_in_two_of_your_accounts_is_refused(queria_api) -> None:
    queria_api.datasets = [
        {**queria_api.datasets[0], "handle": "alice", "full_name": "alice/sales"},
        {**queria_api.datasets[0], "handle": "queria", "full_name": "queria/sales"},
    ]
    with pytest.raises(api.AmbiguousDatasetError) as caught:
        client("").find_dataset("sales")
    assert "alice/sales" in str(caught.value)
    assert "queria/sales" in str(caught.value)


def test_one_match_still_resolves(queria_api) -> None:
    assert client("").find_dataset("sales").slug == "alice/sales"
    assert client("").find_dataset("nothing_here") is None


@pytest.fixture
def waits(monkeypatch) -> list[float]:
    waited: list[float] = []
    monkeypatch.setattr(api, "_sleep", waited.append)
    return waited


def _posts(queria_api, suffix: str) -> int:
    return sum(1 for path, _ in queria_api.calls if path.endswith(suffix))


def test_a_server_that_keeps_failing_ends_it_after_the_last_attempt(
    queria_api, waits
) -> None:
    queria_api.transient_failures = {"/api/datasets": 99}

    with pytest.raises(api.ApiError) as raised:
        client(queria_api).find_dataset("sales")

    assert raised.value.status == 503
    assert len(queria_api.gets) == api.TRANSIENT_ATTEMPTS
    assert len(waits) == api.TRANSIENT_ATTEMPTS - 1


def test_a_lookup_is_sent_again_after_a_server_error(queria_api, waits) -> None:
    queria_api.transient_failures = {"/api/datasets": 1}

    assert client(queria_api).find_dataset("sales") is not None
    assert waits == [api.TRANSIENT_BACKOFF_S]


def test_a_reply_that_is_not_json_is_not_sent_again(waits) -> None:
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    accepted: list[int] = []

    def answer() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(65536)
            accepted.append(1)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nnope")
            conn.close()

    threading.Thread(target=answer, daemon=True).start()
    try:
        answered = api.Client("qk_testtoken123", url=f"http://127.0.0.1:{port}")
        with pytest.raises(api.ApiError, match="did not return JSON"):
            answered.list_datasets()
    finally:
        server.close()

    assert len(accepted) == 1
    assert waits == []


def test_a_request_that_is_not_safe_to_repeat_is_sent_once(
    queria_api, waits
) -> None:
    queria_api.transient_failures = {"/api/datasets": 1}

    with pytest.raises(api.ApiError) as raised:
        client(queria_api).create_dataset("new_one")

    assert raised.value.status == 503
    assert _posts(queria_api, "/api/datasets") == 1
    assert waits == []


def test_a_server_that_cannot_be_reached_is_tried_again(
    monkeypatch, waits
) -> None:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    unreachable = api.Client("qk_testtoken123", url=f"http://127.0.0.1:{port}")

    with pytest.raises(api.ApiError) as raised:
        unreachable.list_datasets()

    assert raised.value.status is None
    assert len(waits) == api.TRANSIENT_ATTEMPTS - 1


def test_a_server_that_hangs_up_before_answering_is_tried_again(
    monkeypatch, waits
) -> None:
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    accepted: list[int] = []

    def hang_up() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(65536)
            accepted.append(1)
            conn.close()

    threading.Thread(target=hang_up, daemon=True).start()
    try:
        hung_up = api.Client("qk_testtoken123", url=f"http://127.0.0.1:{port}")
        with pytest.raises(api.ApiError) as raised:
            hung_up.list_datasets()
    finally:
        server.close()

    assert raised.value.status is None
    assert len(accepted) == api.TRANSIENT_ATTEMPTS


def test_extra_headers_go_out_with_each_request(
    queria_api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(core.ENV_EXTRA_HEADERS, "X-Proxy-Id: abc\n\nX-Proxy-Key: a:b ")
    client(queria_api).list_datasets()
    sent = {k.lower(): v for k, v in queria_api.headers_seen[-1].items()}
    assert sent.get("x-proxy-id") == "abc"
    assert sent.get("x-proxy-key") == "a:b"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("X-Proxy-Id: a\nx-proxy-id: b", "more than once"),
        ("Content-Length: 0", "set by the HTTP client"),
    ],
)
def test_an_extra_header_urllib_would_drop_or_misuse_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str, message: str
) -> None:
    monkeypatch.setenv(core.ENV_EXTRA_HEADERS, value)
    with pytest.raises(ValueError, match=message):
        core.extra_headers()


def test_an_extra_header_cannot_replace_the_token(
    queria_api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(core.ENV_EXTRA_HEADERS, "authorization: Bearer proxy")
    client(queria_api).list_datasets()
    sent = {k.lower(): v for k, v in queria_api.headers_seen[-1].items()}
    assert sent.get("authorization") == "Bearer qk_testtoken123"


@pytest.mark.parametrize(
    "line", ["X Proxy Id: abc", "X-Proxy-Id: 日本語", ": abc", "X-Proxy-Id abc"]
)
def test_a_malformed_extra_header_is_an_api_error_before_any_request(
    queria_api, monkeypatch: pytest.MonkeyPatch, line: str
) -> None:
    monkeypatch.setenv(core.ENV_EXTRA_HEADERS, line)
    before = len(queria_api.headers_seen)
    with pytest.raises(api.ApiError, match=core.ENV_EXTRA_HEADERS):
        client(queria_api).list_datasets()
    assert len(queria_api.headers_seen) == before


def test_extra_headers_do_not_follow_a_redirect_to_another_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import functools
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[dict[str, str]] = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append({k.lower(): v for k, v in self.headers.items()})
            body = b'{"datasets": []}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    target = HTTPServer(("127.0.0.1", 0), Target)

    class Redirect(Target):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header(
                "Location", f"http://127.0.0.1:{target.server_address[1]}{self.path}"
            )
            self.send_header("Content-Length", "0")
            self.end_headers()

    origin = HTTPServer(("127.0.0.1", 0), Redirect)
    for server in (target, origin):
        threading.Thread(
            target=functools.partial(server.serve_forever, poll_interval=0.01),
            daemon=True,
        ).start()
    try:
        monkeypatch.setenv(core.ENV_EXTRA_HEADERS, "CF-Access-Client-Secret: s3cret")
        api.Client(
            "", url=f"http://127.0.0.1:{origin.server_address[1]}", anonymous=True
        ).list_datasets()
    finally:
        for server in (target, origin):
            server.shutdown()
            server.server_close()
    assert seen and "cf-access-client-secret" not in seen[-1]
