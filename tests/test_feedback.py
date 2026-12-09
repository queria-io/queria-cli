
from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import auth, feedback


def _server(status: int, body: bytes = b"", *, received: list | None = None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            if received is not None:
                received.append(
                    {
                        "authorization": self.headers.get("Authorization"),
                        "user_agent": self.headers.get("User-Agent"),
                        "raw": raw,
                        "body": json.loads(raw),
                    }
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(
        target=functools.partial(httpd.serve_forever, poll_interval=0.01),
        daemon=True,
    ).start()
    return httpd


@pytest.fixture()
def endpoint(monkeypatch: pytest.MonkeyPatch):
    received: list[dict] = []
    state = {"httpd": None}

    def start(status: int = 201, body: bytes = b'{"id": "fb-1"}'):
        if state["httpd"] is not None:
            state["httpd"].shutdown()
        httpd = _server(status, body, received=received)
        state["httpd"] = httpd
        url = f"http://127.0.0.1:{httpd.server_port}/feedback"
        monkeypatch.setenv("QUERIA_FEEDBACK_URL", url)
        return url

    yield start, received
    if state["httpd"] is not None:
        state["httpd"].shutdown()


def _payload(**overrides) -> dict:
    payload = feedback.build_payload(
        "dataset_request",
        "市区町村別の待機児童数が欲しい",
        submitted_via="human",
        frontend="cli",
        version="0.14.0",
    )
    payload.update(overrides)
    return payload


class TestScrubCheck:
    def test_accepts_an_ordinary_report(self):
        assert feedback.scrub_check("estat の人口テーブルに2025年がない") is None

    def test_rejects_empty(self):
        assert feedback.scrub_check("   \n ") is not None

    def test_rejects_over_the_length_limit(self):
        assert feedback.scrub_check("あ" * 4001) is not None
        assert feedback.scrub_check("あ" * 4000) is None

    def test_rejects_the_configured_token_verbatim(self):
        auth.set_token("supersecrettokenvalue")
        reason = feedback.scrub_check("it fails with supersecrettokenvalue set")
        assert reason is not None
        assert "token" in reason

    def test_rejects_anything_shaped_like_a_queria_token(self):
        assert feedback.scrub_check("tried qk_abcdefghij0123456789xyz") is not None

    def test_rejects_other_credentials(self):
        assert feedback.scrub_check("key AKIAIOSFODNN7EXAMPLE broke") is not None
        assert feedback.scrub_check("-----BEGIN RSA PRIVATE KEY-----") is not None


class TestBuildPayloadAndPreview:
    def test_rejects_an_unknown_kind(self):
        with pytest.raises(feedback.FeedbackError, match="unknown kind"):
            feedback.build_payload(
                "whatever", "x", submitted_via="human", frontend="cli", version="1"
            )

    def test_omits_dataset_when_empty(self):
        assert "dataset" not in _payload()
        payload = feedback.build_payload(
            "dataset_request",
            "x",
            submitted_via="human",
            frontend="cli",
            version="1",
            dataset="estat",
        )
        assert payload["dataset"] == "estat"

    def test_preview_shows_every_field_and_the_endpoint(self, endpoint):
        start, _ = endpoint
        url = start()
        payload = _payload()
        rendered = feedback.preview(payload)
        assert url in rendered
        for key, value in payload.items():
            assert key in rendered
            if key != "message":
                assert str(value) in rendered
        assert payload["message"] in rendered


class TestSubmit:
    def test_sends_the_exact_payload_and_returns_the_id(self, endpoint):
        start, received = endpoint
        start()
        assert feedback.submit(_payload()) == "fb-1"
        assert len(received) == 1
        assert received[0]["body"] == _payload()
        assert received[0]["user_agent"] == "queria-cli/0.14.0"

    def test_sends_japanese_unescaped_to_stay_under_the_body_cap(self, endpoint):
        start, received = endpoint
        start()
        feedback.submit(_payload())
        assert "待機児童".encode() in received[0]["raw"]

    def test_attaches_the_token_so_the_server_can_attribute_it(self, endpoint):
        start, received = endpoint
        start()
        auth.set_token("qk_configuredtoken")
        feedback.submit(_payload())
        assert received[0]["authorization"] == "Bearer qk_configuredtoken"

    def test_sends_anonymously_without_a_token(self, endpoint):
        start, received = endpoint
        start()
        feedback.submit(_payload())
        assert received[0]["authorization"] is None

    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (429, "too many"),
            (503, "temporarily"),
            (400, "kind"),
        ],
    )
    def test_surfaces_the_endpoint_error_instead_of_failing_silently(
        self, endpoint, status, expected
    ):
        start, _ = endpoint
        body = json.dumps(
            {"error": {"code": "x", "message": f"{expected} detail from server"}}
        ).encode()
        start(status, body)
        with pytest.raises(feedback.FeedbackError, match=expected):
            feedback.submit(_payload())

    def test_reports_an_unreachable_endpoint(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("QUERIA_FEEDBACK_URL", "http://127.0.0.1:1/feedback")
        with pytest.raises(feedback.FeedbackError, match="could not reach"):
            feedback.submit(_payload())

    def test_accepts_a_response_without_a_parseable_id(self, endpoint):
        start, _ = endpoint
        start(201, b"")
        assert feedback.submit(_payload()) == ""

    def test_is_not_gated_by_the_telemetry_opt_out(
        self, endpoint, monkeypatch: pytest.MonkeyPatch
    ):
        start, received = endpoint
        start()
        monkeypatch.setenv("QUERIA_NO_TELEMETRY", "1")
        monkeypatch.setenv("DO_NOT_TRACK", "1")
        feedback.submit(_payload())
        assert len(received) == 1
