from __future__ import annotations

import functools
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import api, auth, chat, cli

CONVERSATION = "11111111-1111-4111-8111-111111111111"


class _ChatStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.calls.append(("GET", self.path, {}))
        self._json(200, {"conversations": [{"id": CONVERSATION, "title": "人口", "updated_at": "2026-11-14T00:00:00.000Z"}]})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length)) if length else {}
        self.server.calls.append(("POST", self.path, body))
        if self.path == "/api/conversations":
            self._json(201, {"id": CONVERSATION})
            return
        if self.server.refuse:
            self._json(403, {"error": {"code": "insufficient_scope", "message": "reports:write"}})
            return
        data = "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in self.server.events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(data.encode())

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


ANSWER = [
    {"type": "tool", "name": "search_catalog"},
    {"type": "text", "text": "日野市の人口です。"},
    {"type": "table", "table": {"title": "人口", "columns": ["year", "population"], "rows": [[2020, 186000]]}},
    {"type": "artifact", "artifact": {"report": "d1", "view": "dashboard", "title": "日野市の人口", "url": "/dashboards/d1", "revision": "1"}},
    {"type": "done"},
]


@pytest.fixture
def chat_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _ChatStub)
    server.calls = []
    server.events = ANSWER
    server.refuse = False
    thread = threading.Thread(target=functools.partial(server.serve_forever, poll_interval=0.01), daemon=True)
    thread.start()
    monkeypatch.setenv(api.ENV_API_URL, f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("QUERIA_TOKEN", "qk_testtoken123")
    yield server
    server.shutdown()
    server.server_close()


def _run(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    return exc.value.code


def test_one_question_streams_the_answer_and_the_saved_dashboard(chat_api, capsys) -> None:
    assert _run(["chat", "日野市の人口は？"]) == 0
    out, err = capsys.readouterr()
    assert "日野市の人口です。" in out
    assert "186000" in out
    assert f"Dashboard: 日野市の人口\n{api.base_url()}/dashboards/d1" in out
    assert "· search_catalog" in err and "search_catalog" not in out
    assert f"/chat/{CONVERSATION}" in err
    assert chat_api.calls[0] == ("POST", "/api/conversations", {"kind": "chat"})
    assert chat_api.calls[1] == ("POST", f"/api/conversations/{CONVERSATION}/messages", {"content": "日野市の人口は？"})
    assert auth.last_chat() == CONVERSATION


def test_continue_asks_in_the_last_conversation(chat_api, capsys) -> None:
    auth.set_last_chat(CONVERSATION)
    assert _run(["chat", "-c", "--model", "m1", "年齢別に"]) == 0
    assert chat_api.calls == [
        ("POST", f"/api/conversations/{CONVERSATION}/messages", {"content": "年齢別に", "model": "m1"})
    ]


def test_continue_without_an_earlier_conversation_fails(chat_api, capsys) -> None:
    assert _run(["chat", "-c", "続き"]) == 1
    assert "no earlier conversation" in capsys.readouterr().err


def test_json_prints_each_event_with_its_time(chat_api, capsys) -> None:
    assert _run(["chat", "--format", "jsonl", "質問"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[0]["type"] == "conversation" and lines[0]["id"] == CONVERSATION
    assert [e["type"] for e in lines[1:]] == ["tool", "text", "table", "artifact", "done"]
    assert all("elapsed_ms" in e for e in lines)


def test_a_refusal_in_the_stream_fails_with_its_message(chat_api, capsys) -> None:
    chat_api.events = [{"type": "refused", "code": "allowance"}]
    assert _run(["chat", "質問"]) == 1
    assert "weekly credit allowance" in capsys.readouterr().err


def test_a_token_without_the_permission_is_refused(chat_api, capsys) -> None:
    chat_api.refuse = True
    assert _run(["chat", "質問"]) == 1
    assert "reports:write" in capsys.readouterr().err


def test_the_question_can_come_from_stdin(chat_api, capsys, monkeypatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("パイプの質問\n"))
    assert _run(["chat"]) == 0
    assert chat_api.calls[1][2] == {"content": "パイプの質問"}


def test_list_shows_the_conversations(chat_api, capsys) -> None:
    assert _run(["chat", "--list", "--format", "csv"]) == 0
    assert CONVERSATION in capsys.readouterr().out
    assert chat_api.calls == [("GET", "/api/conversations?kind=chat", {})]


def test_answer_reports_the_first_failure() -> None:
    events = iter([{"type": "text", "text": "a"}, {"type": "error", "code": "too_many_rounds"}])
    seen: list[str] = []
    failure = chat.answer(events, lambda e, t: seen.append(e["type"]), clock=lambda: 0.0)
    assert seen == ["text", "error"]
    assert failure == chat.REFUSALS["too_many_rounds"]


def test_paragraphs_of_an_answer_are_kept_apart(chat_api, capsys) -> None:
    chat_api.events = [
        {"type": "text", "text": "調べます。"},
        {"type": "tool", "name": "query"},
        {"type": "text", "text": "人口は 18 万人です。"},
        {"type": "done"},
    ]
    assert _run(["chat", "質問"]) == 0
    assert "調べます。\n人口は 18 万人です。\n" in capsys.readouterr().out


def test_an_answer_cut_off_before_it_ends_fails(chat_api, capsys) -> None:
    chat_api.events = [{"type": "text", "text": "途中"}]
    assert _run(["chat", "質問"]) == 1
    assert "cut off" in capsys.readouterr().err


def test_resume_refuses_what_is_not_a_conversation_id(chat_api, capsys) -> None:
    assert _run(["chat", "-r", "typo", "質問"]) == 1
    assert "not a conversation ID" in capsys.readouterr().err
    assert chat_api.calls == []


def test_a_new_token_forgets_the_last_conversation() -> None:
    auth.set_last_chat(CONVERSATION)
    auth.set_token("qk_othertoken456")
    assert auth.last_chat() is None


def test_a_report_saved_twice_is_printed_once_and_failures_go_to_stderr(chat_api, capsys) -> None:
    saved = ANSWER[3]
    chat_api.events = [
        saved,
        {"type": "tool_error", "name": "create_report", "error": "invalid block"},
        {**saved, "artifact": {**saved["artifact"], "revision": "2"}},
        {"type": "done"},
    ]
    assert _run(["chat", "質問"]) == 0
    out, err = capsys.readouterr()
    assert out.count("/dashboards/d1") == 1
    assert "· create_report failed: invalid block" in err
