from __future__ import annotations

import hashlib
import json
from pathlib import Path

import app
from codex_bridge import CodexPowanBridge


def _written_entry(path: Path) -> dict:
    line = path.read_text(encoding="utf-8").splitlines()[-1]
    return json.loads(line)["entry"]


def test_server_log_persistence_replaces_content_with_metadata(monkeypatch, tmp_path: Path) -> None:
    log_path = tmp_path / "server.jsonl"
    monkeypatch.setattr(app, "LOG_ROOT", tmp_path)
    monkeypatch.setattr(app, "CLIENT_LOG_PATH", log_path)
    secret = "prompt body must never be written"

    app.write_log_entries(
        [
            {
                "level": "error",
                "action": "codex-test-event",
                "project": "ログ検証",
                "runId": 42,
                "runtimeState": "failed",
                "textPreview": secret,
                "stderr": f"RuntimeError: {secret}",
                "request": {"instruction": secret, "status": "running"},
            }
        ]
    )

    raw = log_path.read_text(encoding="utf-8")
    assert secret not in raw
    entry = _written_entry(log_path)
    assert entry["action"] == "codex-test-event"
    assert entry["runId"] == 42
    assert entry["runtimeState"] == "failed"
    assert entry["textPreview"] == {
        "type": "str",
        "length": len(secret),
        "sha256": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
    }
    assert entry["stderr"]["exceptionType"] == "RuntimeError"
    assert entry["request"]["type"] == "dict"


def test_client_log_endpoint_never_persists_arbitrary_details(monkeypatch, tmp_path: Path) -> None:
    log_path = tmp_path / "client.jsonl"
    monkeypatch.setattr(app, "LOG_ROOT", tmp_path)
    monkeypatch.setattr(app, "CLIENT_LOG_PATH", log_path)
    secret = "arbitrary browser detail"

    result = app.write_client_logs(
        app.ClientLogBatch(
            entries=[
                {
                    "level": "error",
                    "action": "client-unhandled-error",
                    "source": "project-page",
                    "projectName": "ログ検証",
                    "nodeId": "node-123",
                    "connectionState": "disconnected",
                    "message": secret,
                    "error": {"name": "TypeError", "message": secret, "stack": secret},
                    "arbitrary": {"title": secret},
                }
            ]
        )
    )

    assert result == {"written": 1}
    raw = log_path.read_text(encoding="utf-8")
    assert secret not in raw
    entry = _written_entry(log_path)
    assert entry["action"] == "client-unhandled-error"
    assert entry["source"] == "client"
    assert entry["clientSource"] == "project-page"
    assert entry["nodeId"] == "node-123"
    assert entry["connectionState"] == "disconnected"
    assert entry["message"]["length"] == len(secret)
    assert entry["error"]["exceptionType"] == "TypeError"
    assert entry["arbitrary"]["title"]["sha256"] == hashlib.sha256(secret.encode("utf-8")).hexdigest()


def test_console_preview_prints_fingerprint_not_body(capsys) -> None:
    secret = "console prompt body"
    app.print_server_event("error", "codex-console-test", {"message": secret, "textPreview": secret})
    output = capsys.readouterr().out
    assert "codex-console-test" in output
    assert "length=" in output
    assert secret not in output


def test_structured_log_keeps_only_allowlisted_operational_categories_readable() -> None:
    sanitized = app.sanitize_structured_log_entry(
        {
            "consumer": "projection",
            "pendingConsumers": ["projection", "report", "display"],
            "dependency": "projection",
            "displayPolicy": "suppress",
            "terminalDisposition": "committed",
            "consumerDisposition": "final_report_persisted",
            "errors": [{"consumer": "display", "error": "RuntimeError: secret body"}],
        }
    )

    assert sanitized["consumer"] == "projection"
    assert sanitized["pendingConsumers"] == ["projection", "report", "display"]
    assert sanitized["dependency"] == "projection"
    assert sanitized["displayPolicy"] == "suppress"
    assert sanitized["terminalDisposition"] == "committed"
    assert sanitized["consumerDisposition"] == "final_report_persisted"
    # Error collections can contain arbitrary exception bodies and therefore
    # stay opaque even though the top-level operational category is readable.
    assert sanitized["errors"]["type"] == "list"


def test_structured_log_redacts_unknown_category_values_and_content() -> None:
    secret = "ghp_SECRET_TOKEN"
    sanitized = app.sanitize_structured_log_entry(
        {
            "consumer": secret,
            "pendingConsumers": [secret],
            "displayPolicy": "SECRET",
            "consumerDisposition": "secret",
            "text": secret,
            "prompt": secret,
            "output": secret,
            "error": f"RuntimeError: {secret}",
        },
        client_entry=True,
    )

    serialized = json.dumps(sanitized, ensure_ascii=False)
    assert secret not in serialized
    assert "SECRET" not in serialized
    assert sanitized["consumer"]["type"] == "str"
    assert sanitized["pendingConsumers"][0]["type"] == "str"
    assert sanitized["displayPolicy"]["type"] == "str"
    assert sanitized["consumerDisposition"]["type"] == "str"
    assert sanitized["error"]["exceptionType"] == "RuntimeError"


def test_codex_bridge_logs_incoming_body_and_non_json_stdout_as_metadata(tmp_path: Path) -> None:
    events: list[tuple[str, str, dict]] = []
    bridge = CodexPowanBridge(lambda level, action, details: events.append((level, action, details)))
    secret_body = "incoming message body"
    secret_stdout = "raw non-json stdout"
    bridge.prompt_payload = lambda **_kwargs: {
        "incomingMessage": {"body": secret_body},
        "actions": {},
    }
    bridge.render_prompt = lambda _payload: "rendered prompt"
    bridge.active_run_conflicts = lambda **_kwargs: True

    bridge.run(
        project_root=tmp_path,
        project="project",
        document_name="document.powan",
        document={},
        node_id="node-1",
        user_text="",
        conversation={},
        messages=[],
    )
    bridge.handle_codex_stdout_line(secret_stdout, tool_env=None, on_event=None)

    context = next(details for _level, action, details in events if action == "codex-context-actions-built")
    assert "incomingBodyPreview" not in context
    assert context["incomingBodyType"] == "str"
    assert context["incomingBodyLength"] == len(secret_body)
    assert context["incomingBodySha256"] == hashlib.sha256(secret_body.encode("utf-8")).hexdigest()
    non_json = next(details for _level, action, details in events if action == "codex-exec-non-json-stdout")
    assert "linePreview" not in non_json
    assert non_json["lineType"] == "str"
    assert non_json["lineLength"] == len(secret_stdout)
    assert non_json["lineSha256"] == hashlib.sha256(secret_stdout.encode("utf-8")).hexdigest()
    assert secret_body not in json.dumps(events, ensure_ascii=False)
    assert secret_stdout not in json.dumps(events, ensure_ascii=False)
