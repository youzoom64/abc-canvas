from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from typing import Any
from urllib.parse import quote, urlencode


DEFAULT_API_BASE = "http://127.0.0.1:7891"
DEFAULT_FILE = "project.powan"
APP_ROOT = Path(__file__).resolve().parent
START_SCRIPT_PATH = APP_ROOT / "start_abc_canvas.bat"
LAUNCH_LOG_PATH = APP_ROOT / "logs" / "abc_canvas_launcher.log"
LAST_CANVAS_PATH = APP_ROOT / "setting" / "last_canvas.json"


class ToolError(RuntimeError):
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="ABC Canvas エージェントモード操作ツール")
    parser.add_argument(
        "operation",
        choices=(
            "create-child-agent",
            "create-child",
            "create-child-agents",
            "create-children",
            "fork-codex-thread",
            "fork-external-agent",
            "fork-codex-thread-root",
            "fork-root-agent",
            "fork-codex-threads-batch",
            "create-project-with-forked-root",
            "create-forked-project",
            "open-canvas",
            "command-child-agent",
            "command-child-agents",
            "command-children",
            "ask-parent",
            "ask_parent",
            "reply-child",
            "reply_child",
            "delete-child-agent",
            "delete-child-agents",
            "delete-children",
            "delete-agent",
            "delete-root-agent",
            "arrange-world",
            "archive-world",
            "restore-world",
            "list-archives",
            "show-archived",
            "message-agent",
            "talk-agent",
            "stop-child-agent",
            "stop-child-agents",
            "stop-children",
            "list-tasks",
            "get-task",
            "accept-task",
            "return-task",
            "followup-task",
            "set-user-achievement",
            "clear-user-achievement",
            "list-task-archives",
            "restore-task",
            "get-task-archive-settings",
            "set-task-archive-delay",
            "list-reports",
            "collect-reports",
            "read-report",
        ),
    )
    parser.add_argument("--api-base", default=os.environ.get("ABC_CANVAS_API_BASE", DEFAULT_API_BASE))
    parser.add_argument("--project", default=os.environ.get("ABC_POWAN_PROJECT", ""))
    parser.add_argument("--file", default=os.environ.get("ABC_POWAN_FILE", DEFAULT_FILE))
    parser.add_argument("--node-id", default=os.environ.get("ABC_POWAN_NODE_ID", ""))
    parser.add_argument("--json", dest="json_path", default="")
    parser.add_argument("--stdin-json", action="store_true")
    parser.add_argument("--title", default="")
    parser.add_argument("--body", default="")
    parser.add_argument("--role", default="")
    parser.add_argument("--powan-kind", default="")
    parser.add_argument("--code-language", default="")
    parser.add_argument("--code", default="")
    parser.add_argument("--design", default="")
    parser.add_argument("--source-thread-id", default="")
    parser.add_argument("--source-label", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--reasoning-effort", default="")
    parser.add_argument("--sandbox", default="")
    parser.add_argument("--delete-descendants", action="store_true")
    parser.add_argument("--reason", default="")
    parser.add_argument("--no-recursive", action="store_true")
    parser.add_argument("--message", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--task-project", default="")
    parser.add_argument("--status", default="open")
    parser.add_argument("--read-state", default="unread")
    parser.add_argument("--user-achievement", default="all")
    parser.add_argument("--query", default="")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--archive-delay-seconds", type=int, default=None)
    parser.add_argument("--no-wait", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=30.0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--schema", action="store_true")
    args = parser.parse_args()

    operation = canonical_operation(args.operation)
    if args.schema:
        print(json.dumps(operation_schema(operation), ensure_ascii=False, indent=2))
        return 0

    try:
        payload = request_payload(args)
        result = dispatch(args, operation, payload)
    except ToolError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, indent=2))
    return 0


def canonical_operation(operation: str) -> str:
    if operation in {"create-child", "create-child-agents", "create-children"}:
        return "create-child-agent"
    if operation == "fork-external-agent":
        return "fork-codex-thread"
    if operation == "fork-root-agent":
        return "fork-codex-thread-root"
    if operation == "create-project-with-forked-root":
        return "create-forked-project"
    if operation == "delete-root-agent":
        return "delete-agent"
    if operation == "talk-agent":
        return "message-agent"
    if operation in {"command-child-agent", "command-children"}:
        return "command-child-agents"
    if operation == "ask_parent":
        return "ask-parent"
    if operation == "reply_child":
        return "reply-child"
    if operation in {"delete-child-agent", "delete-children"}:
        return "delete-child-agents"
    if operation in {"stop-child-agent", "stop-children"}:
        return "stop-child-agents"
    return operation


def operation_schema(operation: str) -> dict[str, Any]:
    if operation == "open-canvas":
        return {
            "操作": "ABC Canvasが止まっていれば起動し、準備完了を待ってブラウザで開く。",
            "入力": {
                "API URL": DEFAULT_API_BASE,
                "プロジェクト": "最後に開いたプロジェクト。初回だけ指定する。",
                "ファイル": DEFAULT_FILE,
                "起動待ち秒数": 30,
                "ブラウザを開かない": False,
            },
        }
    if operation == "fork-codex-thread":
        return {
            "操作": "外部で動いているCodexスレッドをforkし、現在のエージェントの直属の子として取り込む。",
            "入力": {
                "元スレッドID": "019f...",
                "由来名": "Codex 5.6 Sol",
                "名前": "forkした子エージェント名",
                "任務": "任務・担当内容",
                "役職": "planner / architect / research / dev / review / qa / docs / ops / pm",
                "モデル": "gpt-5.6-sol",
                "推論強度": "xhigh",
                "権限": {"sandbox": "danger-full-access"},
            },
        }
    if operation == "fork-codex-thread-root":
        return {
            "操作": "外部Codexスレッドをforkし、プロジェクトの最上位エージェントとして作る。",
            "入力": {
                "プロジェクト": "既存プロジェクト名",
                "元スレッドID": "019f...",
                "由来名": "Codex 5.6 Sol",
                "名前": "最上位エージェント名",
                "任務": "任務・担当内容",
                "モデル": "gpt-5.6-sol",
                "推論強度": "xhigh",
                "権限": {"sandbox": "danger-full-access"},
            },
        }
    if operation == "fork-codex-threads-batch":
        return {
            "操作": "1回のAPI操作で複数のCodexスレッドを並列forkし、最上位または同じ親の子として作る。",
            "入力": {
                "共通プロジェクト": "子batchでは必須。root batchでは各項目へ指定可能。",
                "親ID": "--node-id指定時は全件をその親の子にする。省略時は各項目のparentId、未指定なら最上位。",
                "元スレッドID": "$env:CODEX_THREAD_ID またはJSONのsourceThreadId",
                "最大同時数": "maxConcurrency。1〜8、既定4。",
                "冪等キー": "idempotencyKey。同じ要求の再送による重複作成を防ぐ。",
                "役割固定": "injectRoleLock。初回messageの先頭へ担当本人であることを自動挿入。",
                "agents": [
                    {
                        "project": "既存プロジェクト名",
                        "file": "project.powan",
                        "parentId": None,
                        "title": "担当名",
                        "body": "担当内容",
                        "role": "developer",
                        "model": "gpt-5.6-sol",
                        "reasoningEffort": "xhigh",
                        "permissions": {"sandbox": "danger-full-access", "canCreateAgents": False},
                        "message": "任意の初回指示",
                    }
                ],
            },
            "入力方法": "--json <path> または --stdin-json。",
        }
    if operation == "create-forked-project":
        return {
            "操作": "新規プロジェクトを作り、外部Codexスレッドのforkを最初の最上位エージェントにする。",
            "入力": {
                "プロジェクト": "新規プロジェクト名",
                "元スレッドID": "019f...",
                "由来名": "Codex 5.6 Sol",
                "名前": "最上位エージェント名",
            },
        }
    if operation == "delete-agent":
        return {
            "操作": "最上位を含むエージェントを削除する。子孫がいる場合は子孫削除を明示する。",
            "入力": {
                "対象ID": "node-...",
                "子孫も削除": False,
                "理由": "",
            },
        }
    if operation == "arrange-world":
        return {
            "操作": "最上位の世界、または指定エージェント内の世界をAPIで整列する。",
            "入力": {
                "プロジェクト": "対象プロジェクト名",
                "対象ID": "空なら最上位の世界、指定時はそのエージェント内の世界",
                "再帰": True,
            },
        }
    if operation == "message-agent":
        return {
            "操作": "エージェントへユーザー発言として話しかけ、Canvasの会話パネルへ同じ表示を出す。",
            "入力": {
                "対象ID": "node-...",
                "メッセージ": "話しかける内容",
                "返答を待つ": True,
                "Canvasへ表示": True,
            },
        }
    if operation in {"archive-world", "restore-world", "show-archived"}:
        return {
            "操作": {
                "archive-world": "最上位世界と全子孫を削除せずアーカイブする。",
                "restore-world": "アーカイブ済みの最上位世界と全子孫を通常表示へ戻す。",
                "show-archived": "アーカイブ済み世界の保存情報と子孫IDを取得する。",
            }[operation],
            "入力": {"プロジェクト": "対象プロジェクト名", "対象ID": "最上位または配下のnode ID"},
        }
    if operation == "list-archives":
        return {
            "操作": "対象プロジェクトのアーカイブ済み・自動アーカイブ保留中の最上位世界を取得する。",
            "入力": {"プロジェクト": "対象プロジェクト名", "file": "project.powan"},
        }
    if operation == "list-tasks":
        return {
            "操作": "全プロジェクト横断の指示台帳を取得する。",
            "入力": {"状態": "open / all / queued / running / completed_unreviewed / failed / cancelled / accepted / returned", "task-project": "任意。空なら全プロジェクト", "件数": 200},
        }
    if operation == "get-task":
        return {"操作": "指示台帳の単件詳細、会話、実行結果、判定履歴を取得する。", "入力": {"task-id": "task-..."}}
    if operation == "accept-task":
        return {"操作": "成果を達成として収受する。", "入力": {"task-id": "task-...", "理由": "判定理由"}}
    if operation == "return-task":
        return {"操作": "成果を未達として差し戻し、必要なら同時に追加指示する。", "入力": {"task-id": "task-...", "理由": "未達理由", "メッセージ": "任意の追加指示"}}
    if operation == "followup-task":
        return {"操作": "同じ担当と会話へ、元taskと関連付けた追加指示を送る。", "入力": {"task-id": "task-...", "メッセージ": "追加指示", "返答を待つ": False}}
    if operation in {"set-user-achievement", "clear-user-achievement"}:
        return {
            "操作": "ユーザー本人の最終達成チェックを設定する。既読とCodex成果判定は変更しない。",
            "入力": {"task-id": "task-...", "由来名": "操作者表示。既定はCanvasユーザー"},
            "設定値": operation == "set-user-achievement",
        }
    if operation == "list-task-archives":
        return {
            "操作": "タスクのアーカイブを100件単位で取得する。",
            "入力": {"task-project": "任意", "query": "任意", "page": 1, "limit": 100},
        }
    if operation == "restore-task":
        return {
            "操作": "アーカイブ済みタスクを通常一覧へ戻す。ユーザー達成は維持する。",
            "入力": {"task-id": "task-...", "由来名": "操作者表示"},
        }
    if operation in {"get-task-archive-settings", "set-task-archive-delay"}:
        return {
            "操作": "タスク自動アーカイブ猶予を取得または設定する。",
            "入力": {"archive-delay-seconds": "3600 / 21600 / 86400 / 259200 / -1"},
        }
    if operation == "list-reports":
        return {
            "操作": "報告受信箱を取得する。既読は現在のCodexスレッド単位で判定し、状態は変更しない。",
            "入力": {
                "元スレッドID": "$env:CODEX_THREAD_ID（省略時は環境変数）",
                "既読状態": "unread / read / all",
                "状態": "all / completed_unreviewed / failed / cancelled / accepted / returned",
                "task-project": "任意。空なら全プロジェクト",
                "検索": "任意",
                "件数": 200,
            },
        }
    if operation == "collect-reports":
        return {
            "操作": "現在のCodexが発行した未読報告を一括取得し、取得成功した報告だけを既読にする。タスクの達成判定は変更しない。",
            "入力": {
                "元スレッドID": "$env:CODEX_THREAD_ID（必須。固定値を使わない）",
                "状態": "all / completed_unreviewed / failed / cancelled / accepted / returned",
                "task-project": "任意。空なら全プロジェクト",
                "由来名": "既読者表示。既定はCodex",
                "件数": 500,
            },
        }
    if operation == "read-report":
        return {
            "操作": "単一taskの報告本文を取得し、取得成功した報告を現在のCodexスレッドだけ既読にする。ユーザー既読とタスクの達成判定は変更しない。",
            "入力": {
                "task-id": "task-...",
                "由来名": "既読者表示。既定はCodex",
                "元スレッドID": "$env:CODEX_THREAD_ID（既読者のスレッド記録）",
            },
        }
    if operation == "ask-parent":
        return {
            "操作": "作業完了報告とは別に、直属の親エージェントへ質問・相談を送る。",
            "入力": {
                "メッセージ": "親へ聞きたいこと・相談したいこと",
            },
        }
    if operation == "reply-child":
        return {
            "操作": "直属の子エージェントからの質問・相談へ返答する。",
            "入力": {
                "子ID": "node-...",
                "メッセージ": "子への返答",
            },
        }
    if operation == "command-child-agents":
        return {
            "操作": "直属の子エージェントへ指示を送り、子の結果を親への報告として残す。受付後すぐ終了する。",
            "入力": {
                "子一覧": [
                    {
                        "子ID": "node-...",
                        "指示": "子に実行させる内容",
                        "期待する出力": "親へ戻してほしい結果の形",
                        "期限": "",
                        "優先度": "normal",
                    }
                ],
                "共通指示": "",
                "親を自動再開": False,
            },
        }
    if operation == "delete-child-agents":
        return {
            "操作": "直属の子エージェントを削除する。子孫がいる場合は子孫も削除を明示する。",
            "入力": {
                "子一覧": [{"子ID": "node-..."}],
                "子孫も削除": False,
                "理由": "",
            },
        }
    if operation == "stop-child-agents":
        return {
            "操作": "直属の子エージェントの実行中作業を停止する。子一覧が空なら直属の子全員を止める。",
            "入力": {
                "子一覧": [{"子ID": "node-..."}],
                "全員": False,
                "理由": "",
            },
        }
    if operation != "create-child-agent":
        raise ToolError(f"未知の操作です: {operation}")
    return {
        "操作": "現在のエージェントの直属の子を1つ以上作る。",
        "入力": {
            "子一覧": [
                {
                    "名前": "子エージェント名",
                    "任務": "任務・担当内容",
                    "役職": "planner / architect / research / dev / review / qa / docs / ops / pm",
                    "種類": "nerve / organ",
                    "コード言語": "",
                    "コード": "",
                    "設計": "",
                    "権限": {"canCreateAgents": False},
                }
            ]
        },
    }


def request_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload = normalize_payload_keys(load_payload(args))
    if args.title:
        payload["title"] = args.title
    if args.body:
        payload["body"] = args.body
    if args.role:
        payload["role"] = args.role
    if args.powan_kind:
        payload["powanKind"] = args.powan_kind
    if args.code_language:
        payload["codeLanguage"] = args.code_language
    if args.code:
        payload["code"] = args.code
    if args.design:
        payload["designMarkdown"] = args.design
    if args.source_thread_id:
        payload["sourceThreadId"] = args.source_thread_id
    if args.source_label:
        payload["sourceLabel"] = args.source_label
    if args.model:
        payload["model"] = args.model
    if args.reasoning_effort:
        payload["reasoningEffort"] = args.reasoning_effort
    if args.sandbox:
        permissions = payload.get("permissions") if isinstance(payload.get("permissions"), dict) else {}
        payload["permissions"] = {**permissions, "sandbox": args.sandbox}
    if args.delete_descendants:
        payload["deleteDescendants"] = True
    if args.reason:
        payload["reason"] = args.reason
    if args.no_recursive:
        payload["recursive"] = False
    if args.message:
        payload["text"] = args.message
    if args.no_wait:
        payload["waitForReply"] = False
    return payload


def normalize_payload_keys(payload: dict[str, Any]) -> dict[str, Any]:
    aliases = {
        "名前": "title",
        "子エージェント名": "title",
        "任務": "body",
        "担当": "body",
        "担当内容": "body",
        "本文": "body",
        "役職": "role",
        "種類": "powanKind",
        "コード言語": "codeLanguage",
        "コード": "code",
        "設計": "designMarkdown",
        "子一覧": "children",
        "子エージェント一覧": "children",
        "フォーク一覧": "agents",
        "エージェント一覧": "agents",
        "子ID": "childId",
        "対象ID": "nodeId",
        "親へ質問": "message",
        "質問": "message",
        "相談": "message",
        "返答": "message",
        "返信": "message",
        "指示": "instruction",
        "命令": "instruction",
        "メッセージ": "message",
        "期待する出力": "expectedOutput",
        "期限": "deadline",
        "優先度": "priority",
        "戻し先": "returnTo",
        "共通指示": "instruction",
        "親を自動再開": "autoContinueParent",
        "子孫も削除": "deleteDescendants",
        "全員": "all",
        "理由": "reason",
        "元スレッドID": "sourceThreadId",
        "由来名": "sourceLabel",
        "モデル": "model",
        "推論強度": "reasoningEffort",
        "権限": "permissions",
        "最大同時数": "maxConcurrency",
        "冪等キー": "idempotencyKey",
        "役割固定": "injectRoleLock",
        "既読状態": "readState",
        "検索": "query",
    }
    clean = dict(payload)
    for source, target in aliases.items():
        if target not in clean and source in clean:
            clean[target] = clean[source]
    children = clean.get("children")
    if isinstance(children, list):
        clean["children"] = [
            normalize_payload_keys(child)
            for child in children
            if isinstance(child, dict)
        ]
    agents = clean.get("agents")
    if isinstance(agents, list):
        clean["agents"] = [
            normalize_payload_keys(agent)
            for agent in agents
            if isinstance(agent, dict)
        ]
    return clean


def load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.json_path:
        return parse_json_payload(read_text_file(args.json_path), f"--json {args.json_path}")
    if args.stdin_json:
        return parse_json_payload(sys.stdin.read(), "--stdin-json")
    return {}


def parse_json_payload(text: str, source: str) -> dict[str, Any]:
    try:
        payload = json.loads(str(text or "").lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise ToolError(f"{source} のJSON読み取りに失敗しました: {exc}") from exc
    if not isinstance(payload, dict):
        raise ToolError(f"{source} のJSONはオブジェクトにしてください")
    return payload


def read_text_file(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return handle.read()


def dispatch(args: argparse.Namespace, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    if operation == "open-canvas":
        return open_canvas(
            args.api_base,
            project=str(args.project or "").strip(),
            file=str(args.file or DEFAULT_FILE).strip(),
            wait_seconds=float(args.wait_seconds),
            open_browser=not bool(args.no_browser),
        )
    if operation in {"list-reports", "collect-reports", "read-report"}:
        issuer_thread_id = str(
            payload.get("issuerThreadId")
            or payload.get("sourceThreadId")
            or getattr(args, "source_thread_id", "")
            or os.environ.get("CODEX_THREAD_ID", "")
        ).strip()
        reader_label = str(payload.get("readerLabel") or getattr(args, "source_label", "") or "Codex").strip() or "Codex"
        if operation == "read-report":
            if not issuer_thread_id:
                raise ToolError("read-report には source-thread-id または CODEX_THREAD_ID が必要です")
            task_id = str(getattr(args, "task_id", "") or payload.get("taskId") or "").strip()
            if not task_id:
                raise ToolError("read-report には task-id が必要です")
            response = request_json(
                args.api_base,
                "POST",
                f"/api/management/v1/reports/{quote(task_id, safe='')}/read",
                {"readerLabel": reader_label, "readerThreadId": issuer_thread_id},
            )
            return {"operation": operation, **response}
        project_filter = str(getattr(args, "task_project", "") or payload.get("project") or "").strip()
        requested_status = payload.get("status")
        if requested_status in {None, ""}:
            requested_status = getattr(args, "status", "all")
            if requested_status == "open":
                requested_status = "all"
        status = str(requested_status or "all").strip() or "all"
        limit = max(1, min(int(payload.get("limit") or getattr(args, "limit", 200) or 200), 1000))
        if operation == "list-reports":
            if not issuer_thread_id:
                raise ToolError("list-reports には source-thread-id または CODEX_THREAD_ID が必要です")
            params = {
                "read": str(payload.get("readState") or getattr(args, "read_state", "unread") or "unread").strip(),
                "readScope": "codex",
                "readerThreadId": issuer_thread_id,
                "status": status,
                "limit": limit,
            }
            if issuer_thread_id:
                params["issuerThreadId"] = issuer_thread_id
            if project_filter:
                params["project"] = project_filter
            query = str(payload.get("query") or getattr(args, "query", "") or "").strip()
            if query:
                params["query"] = query
            response = request_json(args.api_base, "GET", f"/api/management/v1/reports?{urlencode(params)}", {})
            return {"operation": operation, **response}
        if not issuer_thread_id:
            raise ToolError("collect-reports には source-thread-id または CODEX_THREAD_ID が必要です")
        response = request_json(
            args.api_base,
            "POST",
            "/api/management/v1/reports/collect",
            {
                "issuerThreadId": issuer_thread_id,
                "project": project_filter,
                "status": status,
                "limit": limit,
                "readerLabel": reader_label,
                "readerThreadId": issuer_thread_id,
            },
        )
        return {"operation": operation, **response}
    if operation in {
        "list-tasks",
        "get-task",
        "accept-task",
        "return-task",
        "followup-task",
        "set-user-achievement",
        "clear-user-achievement",
        "list-task-archives",
        "restore-task",
        "get-task-archive-settings",
        "set-task-archive-delay",
    }:
        task_id = str(args.task_id or payload.get("taskId") or "").strip()
        issuer_thread_id = str(
            payload.get("reviewerThreadId")
            or payload.get("issuerThreadId")
            or args.source_thread_id
            or os.environ.get("CODEX_THREAD_ID", "")
        ).strip()
        reviewer_label = str(payload.get("reviewerLabel") or args.source_label or "Codex").strip() or "Codex"
        if operation == "get-task-archive-settings":
            response = request_json(args.api_base, "GET", "/api/management/v1/task-archive-settings", {})
            return {"operation": operation, **response}
        if operation == "set-task-archive-delay":
            delay = payload.get("delaySeconds")
            if delay is None:
                delay = args.archive_delay_seconds
            if delay is None:
                raise ToolError("archive-delay-seconds が必要です")
            response = request_json(
                args.api_base,
                "POST",
                "/api/management/v1/task-archive-settings",
                {"delaySeconds": int(delay), "actorLabel": reviewer_label},
            )
            return {"operation": operation, **response}
        if operation == "list-task-archives":
            params = {
                "status": "all",
                "view": "archive",
                "limit": max(1, min(int(payload.get("limit") or args.limit or 100), 100)),
                "page": max(1, int(payload.get("page") or args.page or 1)),
                "query": str(payload.get("query") or args.query or "").strip(),
            }
            project_filter = str(args.task_project or payload.get("project") or "").strip()
            if project_filter:
                params["project"] = project_filter
            response = request_json(args.api_base, "GET", f"/api/management/v1/tasks?{urlencode(params)}", {})
            return {"operation": operation, **response}
        if operation == "list-tasks":
            status = str(payload.get("status") or args.status or "open").strip() or "open"
            params = {
                "status": status,
                "limit": max(1, min(int(payload.get("limit") or args.limit or 200), 1000)),
                "userAchievement": str(
                    payload.get("userAchievement")
                    or getattr(args, "user_achievement", "all")
                    or "all"
                ).strip(),
            }
            project_filter = str(args.task_project or payload.get("project") or "").strip()
            if project_filter:
                params["project"] = project_filter
            if issuer_thread_id:
                params["readerThreadId"] = issuer_thread_id
            response = request_json(args.api_base, "GET", f"/api/management/v1/tasks?{urlencode(params)}", {})
            return {"operation": operation, **response}
        if not task_id:
            raise ToolError("task-id が必要です")
        encoded_task_id = quote(task_id, safe="")
        if operation == "get-task":
            suffix = f"?{urlencode({'readerThreadId': issuer_thread_id})}" if issuer_thread_id else ""
            response = request_json(args.api_base, "GET", f"/api/management/v1/tasks/{encoded_task_id}{suffix}", {})
            return {"operation": operation, **response}
        if operation in {"set-user-achievement", "clear-user-achievement"}:
            response = request_json(
                args.api_base,
                "POST",
                f"/api/management/v1/tasks/{encoded_task_id}/user-achievement",
                {
                    "achieved": operation == "set-user-achievement",
                    "actorLabel": reviewer_label or "Canvasユーザー",
                    "actorThreadId": issuer_thread_id,
                },
            )
            return {"operation": operation, **response}
        if operation == "restore-task":
            response = request_json(
                args.api_base,
                "POST",
                f"/api/management/v1/tasks/{encoded_task_id}/restore",
                {"actorLabel": reviewer_label, "reason": str(payload.get("reason") or args.reason or "")},
            )
            return {"operation": operation, **response}
        reason = str(payload.get("reason") or args.reason or "").strip()
        if operation == "accept-task":
            response = request_json(
                args.api_base,
                "POST",
                f"/api/management/v1/tasks/{encoded_task_id}/accept",
                {"reviewerLabel": reviewer_label, "reviewerThreadId": issuer_thread_id, "reason": reason},
            )
            return {"operation": operation, **response}
        message = str(payload.get("text") or payload.get("message") or args.message or "").strip()
        if operation == "return-task":
            if not reason:
                raise ToolError("reason が必要です")
            response = request_json(
                args.api_base,
                "POST",
                f"/api/management/v1/tasks/{encoded_task_id}/return",
                {
                    "reviewerLabel": reviewer_label,
                    "reviewerThreadId": issuer_thread_id,
                    "reason": reason,
                    "followupText": message,
                    "waitForReply": bool(payload.get("waitForReply", False)),
                    "displayInCanvas": True,
                },
            )
            return {"operation": operation, **response}
        if not message:
            raise ToolError("message が必要です")
        response = request_json(
            args.api_base,
            "POST",
            f"/api/management/v1/tasks/{encoded_task_id}/followups",
            {
                "text": message,
                "reviewerLabel": reviewer_label,
                "reviewerThreadId": issuer_thread_id,
                "waitForReply": bool(payload.get("waitForReply", False)),
                "displayInCanvas": True,
            },
        )
        return {"operation": operation, **response}
    if operation == "fork-codex-threads-batch":
        body = dict(payload)
        if args.project and not str(body.get("project") or "").strip():
            body["project"] = str(args.project).strip()
        if args.file and not str(body.get("file") or "").strip():
            body["file"] = str(args.file).strip()
        if args.source_thread_id and not str(body.get("sourceThreadId") or "").strip():
            body["sourceThreadId"] = str(args.source_thread_id).strip()
        if args.source_label and not str(body.get("sourceLabel") or "").strip():
            body["sourceLabel"] = str(args.source_label).strip()
        agents = body.get("agents")
        if not isinstance(agents, list) or not agents:
            raise ToolError("agents が必要です。--json または --stdin-json で複数仕様を渡してください")
        node_id = str(args.node_id or body.pop("nodeId", "") or "").strip()
        if node_id:
            if not str(body.get("project") or "").strip():
                raise ToolError("子batchでは project が必要です")
            path = f"/api/management/v1/agents/{quote(node_id, safe='')}/fork-batch"
        else:
            path = "/api/management/v1/agents/fork-batch"
        response = request_json(args.api_base, "POST", path, body)
        return summarize_fork_batch_response(response)
    project = str(args.project or payload.pop("project", "") or "").strip()
    file = str(args.file or payload.pop("file", DEFAULT_FILE) or DEFAULT_FILE).strip()
    node_id = str(args.node_id or payload.pop("nodeId", "") or "").strip()
    if not project:
        raise ToolError("project が必要です")
    if operation in {"fork-codex-thread-root", "create-forked-project"}:
        source_thread_id = str(payload.get("sourceThreadId") or "").strip()
        if not source_thread_id:
            raise ToolError("sourceThreadId が必要です")
        body = {
            "project": project,
            "file": file,
            **payload,
            "sourceThreadId": source_thread_id,
        }
        path = (
            "/api/management/v1/projects/fork-root"
            if operation == "create-forked-project"
            else "/api/management/v1/agents/fork-root"
        )
        response = request_json(args.api_base, "POST", path, body)
        return summarize_external_fork_response(response, operation=operation)
    if operation == "delete-agent":
        if not node_id:
            raise ToolError("node-id が必要です")
        response = request_json(
            args.api_base,
            "DELETE",
            f"/api/management/v1/agents/{node_id}",
            {
                "project": project,
                "file": file,
                "deleteDescendants": bool_value(payload.get("deleteDescendants")),
                "reason": str(payload.get("reason") or ""),
            },
        )
        return summarize_delete_agent_response(response)
    if operation == "arrange-world":
        response = request_json(
            args.api_base,
            "POST",
            "/api/management/v1/worlds/arrange",
            {
                "project": project,
                "file": file,
                "parentId": node_id or None,
                "recursive": bool(payload.get("recursive", True)),
            },
        )
        return summarize_arrange_world_response(response)
    if operation == "list-archives":
        response = request_json(
            args.api_base,
            "GET",
            f"/api/management/v1/archives?{urlencode({'project': project, 'file': file})}",
            {},
        )
        return {"operation": operation, **response}
    if operation == "show-archived":
        if not node_id:
            raise ToolError("node-id が必要です")
        response = request_json(
            args.api_base,
            "GET",
            f"/api/management/v1/archives/{quote(node_id, safe='')}?{urlencode({'project': project, 'file': file})}",
            {},
        )
        return {"operation": operation, **response}
    if operation in {"archive-world", "restore-world"}:
        if not node_id:
            raise ToolError("node-id が必要です")
        response = request_json(
            args.api_base,
            "POST",
            f"/api/management/v1/worlds/{quote(node_id, safe='')}/{'archive' if operation == 'archive-world' else 'restore'}",
            {
                "project": project,
                "file": file,
                "actorLabel": str(args.source_label or payload.get("actorLabel") or "Codex").strip() or "Codex",
                "reason": str(payload.get("reason") or args.reason or "").strip(),
            },
        )
        return {"operation": operation, **response}
    if operation == "message-agent":
        if not node_id:
            raise ToolError("node-id が必要です")
        text = str(payload.get("text") or payload.get("message") or "").strip()
        if not text:
            raise ToolError("message が必要です")
        response = request_json(
            args.api_base,
            "POST",
            f"/api/management/v1/agents/{node_id}/messages",
            {
                "project": project,
                "file": file,
                "text": text,
                "waitForReply": bool(payload.get("waitForReply", True)),
                "displayInCanvas": True,
                "issuerThreadId": str(payload.get("issuerThreadId") or os.environ.get("CODEX_THREAD_ID", "")).strip(),
                "issuerKind": str(payload.get("issuerKind") or "codex").strip() or "codex",
                "issuerLabel": str(payload.get("issuerLabel") or payload.get("sourceLabel") or "Codex").strip() or "Codex",
                "parentTaskId": str(payload.get("parentTaskId") or "").strip() or None,
            },
        )
        conversation_id = response.get("displayedConversationId") or response.get("conversationId")
        browser_result = activate_or_open_canvas_tab(
            args.api_base,
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation_id) if conversation_id is not None else None,
            activation=response.get("canvasTab") if isinstance(response.get("canvasTab"), dict) else None,
        )
        result = summarize_message_agent_response(response)
        result.update(
            {
                "canvasUrl": browser_result["url"],
                "browserOpened": bool(browser_result["browserOpened"]),
                "tabReused": bool(browser_result["tabReused"]),
                "targetTabId": str(browser_result.get("targetTabId") or ""),
            }
        )
        return result
    if not node_id:
        raise ToolError("node-id が必要です")
    if operation == "fork-codex-thread":
        source_thread_id = str(payload.get("sourceThreadId") or "").strip()
        if not source_thread_id:
            raise ToolError("sourceThreadId が必要です")
        body = {
            "project": project,
            "file": file,
            **payload,
            "sourceThreadId": source_thread_id,
        }
        response = request_json(
            args.api_base,
            "POST",
            f"/api/management/v1/agents/{node_id}/fork",
            body,
        )
        return summarize_external_fork_response(response)
    if operation == "delete-child-agents":
        body = child_agent_targets_body(project, file, payload)
        body["deleteDescendants"] = bool_value(payload.get("deleteDescendants"))
        body["reason"] = str(payload.get("reason") or "")
        response = request_json(args.api_base, "POST", f"/api/ai/agents/{node_id}/actions/delete-child-agents", body)
        return summarize_delete_child_agents_response(response)
    if operation == "stop-child-agents":
        body = child_agent_targets_body(project, file, payload, allow_empty=True)
        body["all"] = bool_value(payload.get("all")) or not body["children"]
        body["reason"] = str(payload.get("reason") or "")
        response = request_json(args.api_base, "POST", f"/api/ai/agents/{node_id}/actions/stop-child-agents", body)
        return summarize_stop_child_agents_response(response)
    if operation == "command-child-agents":
        body = command_children_body(project, file, payload)
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/agent-command-children", body)
        return summarize_command_child_agents_response(response)
    if operation == "ask-parent":
        body = agent_conversation_body(project, file, payload)
        response = request_json(args.api_base, "POST", f"/api/ai/agents/{node_id}/actions/ask-parent", body)
        return summarize_ask_parent_response(response)
    if operation == "reply-child":
        body = agent_conversation_body(project, file, payload)
        body["childId"] = str(payload.get("childId") or payload.get("targetId") or payload.get("nodeId") or "").strip()
        if not body["childId"]:
            raise ToolError("子ID が必要です")
        response = request_json(args.api_base, "POST", f"/api/ai/agents/{node_id}/actions/reply-child", body)
        return summarize_reply_child_response(response)
    if operation != "create-child-agent":
        raise ToolError(f"未知の操作です: {operation}")
    body = {
        "project": project,
        "file": file,
        "title": str(payload.get("title") or ""),
        "body": str(payload.get("body") or ""),
        "role": str(payload.get("role") or ""),
        "powanKind": str(payload.get("powanKind") or ""),
        "codeLanguage": str(payload.get("codeLanguage") or ""),
        "code": str(payload.get("code") or ""),
        "designMarkdown": str(payload.get("designMarkdown") or ""),
    }
    children = payload.get("children")
    if isinstance(children, list) and children:
        body["children"] = [
            {
                "title": str(child.get("title") or ""),
                "body": str(child.get("body") or ""),
                "role": str(child.get("role") or ""),
                "powanKind": str(child.get("powanKind") or ""),
                "codeLanguage": str(child.get("codeLanguage") or ""),
                "code": str(child.get("code") or ""),
                "designMarkdown": str(child.get("designMarkdown") or ""),
            }
            for child in children
            if isinstance(child, dict)
        ]
    response = request_json(args.api_base, "POST", f"/api/ai/agents/{node_id}/actions/create-child-agent", body)
    return summarize_create_child_agent_response(response)


def launcher_log(event: str, **fields: Any) -> None:
    LAUNCH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "event": event,
        **fields,
    }
    with LAUNCH_LOG_PATH.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def canvas_server_ready(api_base: str) -> bool:
    request = urllib.request.Request(
        api_base.rstrip("/") + "/api/projects",
        method="GET",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=1.0) as response:
            return 200 <= int(response.status) < 300
    except (OSError, urllib.error.URLError):
        return False


def save_last_canvas_target(project: str, file: str) -> None:
    LAST_CANVAS_PATH.parent.mkdir(parents=True, exist_ok=True)
    LAST_CANVAS_PATH.write_text(
        json.dumps({"project": project, "file": file}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_last_canvas_target() -> tuple[str, str]:
    if not LAST_CANVAS_PATH.exists():
        return "", DEFAULT_FILE
    try:
        payload = json.loads(LAST_CANVAS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "", DEFAULT_FILE
    if not isinstance(payload, dict):
        return "", DEFAULT_FILE
    return (
        str(payload.get("project") or "").strip(),
        str(payload.get("file") or DEFAULT_FILE).strip() or DEFAULT_FILE,
    )


def canvas_document_ready(api_base: str, project: str, file: str) -> bool:
    query = urlencode({"project": project})
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/api/doc/{quote(file, safe='')}?{query}",
        method="GET",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=2.0) as response:
            return 200 <= int(response.status) < 300
    except (OSError, urllib.error.URLError):
        return False


def canvas_target_url(
    api_base: str,
    *,
    project: str,
    file: str,
    node_id: str = "",
    conversation_id: int | None = None,
) -> str:
    params: dict[str, Any] = {"project": project, "file": file}
    if str(node_id or "").strip():
        params["node"] = str(node_id).strip()
    if conversation_id is not None:
        params["conversationId"] = int(conversation_id)
    return str(api_base or DEFAULT_API_BASE).rstrip("/") + "/canvas?" + urlencode(params)


def request_canvas_tab_activation(
    api_base: str,
    *,
    project: str,
    file: str,
    node_id: str = "",
    conversation_id: int | None = None,
) -> dict[str, Any]:
    try:
        return request_json(
            api_base,
            "POST",
            "/api/canvas-tabs/open",
            {
                "project": project,
                "file": file,
                "nodeId": str(node_id or "").strip(),
                "conversationId": conversation_id,
            },
        )
    except ToolError as exc:
        launcher_log("canvas-tab-reuse-unavailable", project=project, file=file, error=str(exc))
        return {"status": "unavailable", "reused": False, "error": str(exc)}


def activate_or_open_canvas_tab(
    api_base: str,
    *,
    project: str,
    file: str,
    node_id: str = "",
    conversation_id: int | None = None,
    activation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = activation or request_canvas_tab_activation(
        api_base,
        project=project,
        file=file,
        node_id=node_id,
        conversation_id=conversation_id,
    )
    url = canvas_target_url(
        api_base,
        project=project,
        file=file,
        node_id=node_id,
        conversation_id=conversation_id,
    )
    if bool(result.get("reused")):
        return {
            "url": url,
            "browserOpened": False,
            "tabReused": True,
            "targetTabId": str(result.get("targetTabId") or ""),
            "duplicateTabIds": list(result.get("duplicateTabIds") or []),
        }
    browser_opened = bool(webbrowser.open(url, new=2))
    if not browser_opened:
        raise ToolError(f"ブラウザでABC Canvasを開けませんでした: {url}")
    return {
        "url": url,
        "browserOpened": True,
        "tabReused": False,
        "targetTabId": "",
        "duplicateTabIds": list(result.get("duplicateTabIds") or []),
    }


def open_canvas(
    api_base: str,
    *,
    project: str,
    file: str,
    wait_seconds: float,
    open_browser: bool,
) -> dict[str, Any]:
    clean_api_base = str(api_base or DEFAULT_API_BASE).rstrip("/")
    target_project = str(project or "").strip()
    target_file = str(file or DEFAULT_FILE).strip() or DEFAULT_FILE
    if not target_project:
        target_project, target_file = load_last_canvas_target()
    if not target_project:
        raise ToolError("実Canvasを開くには初回だけ --project を指定してください")
    canvas_url = canvas_target_url(clean_api_base, project=target_project, file=target_file)
    wait_seconds = max(1.0, float(wait_seconds))
    server_started = False
    launcher_pid: int | None = None

    launcher_log(
        "open-canvas-requested",
        apiBase=clean_api_base,
        project=target_project,
        file=target_file,
        openBrowser=open_browser,
    )
    if not canvas_server_ready(clean_api_base):
        if not START_SCRIPT_PATH.exists():
            raise ToolError(f"起動スクリプトがありません: {START_SCRIPT_PATH}")
        if os.name != "nt":
            raise ToolError("ABC Canvasの自動起動はWindowsで実行してください")
        try:
            process = subprocess.Popen(
                ["cmd.exe", "/c", str(START_SCRIPT_PATH)],
                cwd=str(APP_ROOT),
                creationflags=(
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                ),
            )
        except OSError as exc:
            launcher_log("open-canvas-start-failed", error=repr(exc))
            raise ToolError(f"ABC Canvasを起動できませんでした: {exc}") from exc
        server_started = True
        launcher_pid = int(process.pid)
        launcher_log("open-canvas-started", launcherPid=launcher_pid, startScript=str(START_SCRIPT_PATH))

        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if canvas_server_ready(clean_api_base):
                break
            time.sleep(0.25)
        else:
            launcher_log("open-canvas-timeout", waitSeconds=wait_seconds, launcherPid=launcher_pid)
            raise ToolError(
                f"ABC Canvasの起動確認が{wait_seconds:g}秒でタイムアウトしました。ログ: {LAUNCH_LOG_PATH}"
            )

    if not canvas_document_ready(clean_api_base, target_project, target_file):
        raise ToolError(f"実Canvasが見つかりません: {target_project} / {target_file}")
    save_last_canvas_target(target_project, target_file)

    browser_opened = False
    tab_reused = False
    target_tab_id = ""
    duplicate_tab_ids: list[str] = []
    if open_browser:
        browser_result = activate_or_open_canvas_tab(
            clean_api_base,
            project=target_project,
            file=target_file,
        )
        browser_opened = bool(browser_result["browserOpened"])
        tab_reused = bool(browser_result["tabReused"])
        target_tab_id = str(browser_result.get("targetTabId") or "")
        duplicate_tab_ids = list(browser_result.get("duplicateTabIds") or [])

    launcher_log(
        "open-canvas-ready",
        url=canvas_url,
        serverStarted=server_started,
        launcherPid=launcher_pid,
        browserOpened=browser_opened,
        tabReused=tab_reused,
        targetTabId=target_tab_id,
    )
    return {
        "status": "ready",
        "operation": "open-canvas",
        "url": canvas_url,
        "project": target_project,
        "file": target_file,
        "serverStarted": server_started,
        "launcherPid": launcher_pid,
        "browserOpened": browser_opened,
        "tabReused": tab_reused,
        "targetTabId": target_tab_id,
        "duplicateTabIds": duplicate_tab_ids,
        "log": str(LAUNCH_LOG_PATH),
        "message": (
            "既存の同一プロジェクトタブを再利用しました。"
            if tab_reused
            else "ABC Canvasを起動し、ブラウザで開きました。"
            if open_browser
            else "ABC Canvasの起動を確認しました。"
        ),
    }


def agent_conversation_body(project: str, file: str, payload: dict[str, Any]) -> dict[str, Any]:
    message = str(payload.get("message") or "").strip()
    if not message:
        raise ToolError("メッセージ が必要です")
    return {
        "project": project,
        "file": file,
        "message": message,
    }


def command_children_body(project: str, file: str, payload: dict[str, Any]) -> dict[str, Any]:
    children = payload.get("children")
    if not isinstance(children, list) or not children:
        raise ToolError("子一覧 が必要です")
    instructions = []
    for index, child in enumerate(children, start=1):
        if not isinstance(child, dict):
            continue
        child_id = str(child.get("childId") or "").strip()
        if not child_id:
            raise ToolError(f"{index}件目: 子ID が必要です")
        instruction = compose_child_instruction(child)
        if not instruction:
            raise ToolError(f"{index}件目: 指示 が必要です")
        instructions.append(
            {
                "childId": child_id,
                "instruction": instruction,
            }
        )
    if not instructions:
        raise ToolError("有効な子指示がありません")
    return {
        "project": project,
        "file": file,
        "instruction": str(payload.get("instruction") or ""),
        "instructions": instructions,
        "includeMeaningTree": False,
        "continueAfterChildReplies": False,
        "autoContinueParent": bool(payload.get("autoContinueParent")),
    }


def child_agent_targets_body(
    project: str,
    file: str,
    payload: dict[str, Any],
    *,
    allow_empty: bool = False,
) -> dict[str, Any]:
    children = payload.get("children")
    if not isinstance(children, list):
        children = []
    targets: list[dict[str, Any]] = []
    for index, child in enumerate(children, start=1):
        if not isinstance(child, dict):
            continue
        child_id = str(
            child.get("childId")
            or child.get("targetId")
            or child.get("nodeId")
            or child.get("id")
            or ""
        ).strip()
        title = str(child.get("title") or "").strip()
        body = str(child.get("body") or "").strip()
        if not (child_id or title or body):
            if allow_empty:
                continue
            raise ToolError(f"{index}件目: 子ID が必要です")
        targets.append({"childId": child_id, "title": title, "body": body})
    if not targets and not allow_empty:
        raise ToolError("子一覧 が必要です")
    return {
        "project": project,
        "file": file,
        "children": targets,
    }


def bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "はい", "する"}
    return bool(value)


def compose_child_instruction(child: dict[str, Any]) -> str:
    message = str(child.get("instruction") or child.get("message") or "").strip()
    expected_output = str(child.get("expectedOutput") or "").strip()
    deadline = str(child.get("deadline") or "").strip()
    priority = str(child.get("priority") or "").strip()
    return_to = str(child.get("returnTo") or "").strip()
    lines = [message] if message else []
    if expected_output:
        lines.extend(["", f"期待する出力: {expected_output}"])
    if priority:
        lines.append(f"優先度: {priority}")
    if deadline:
        lines.append(f"期限: {deadline}")
    if return_to:
        lines.append(f"戻し先: {return_to}")
    lines.extend(["", "完了したら、結果を親へ報告してください。"])
    return "\n".join(lines).strip()


def summarize_create_child_agent_response(response: dict[str, Any]) -> dict[str, Any]:
    children = response.get("children") if isinstance(response.get("children"), list) else []
    clean_children = [
        {
            "nodeId": child.get("id") or child.get("nodeId") or "",
            "childId": child.get("id") or child.get("nodeId") or "",
            "title": child.get("title") or "",
            "role": child.get("role") or "",
            "powanKind": child.get("powanKind") or "",
            "permissions": child.get("permissions") if isinstance(child.get("permissions"), dict) else {},
            "workspace": child.get("workspace") if isinstance(child.get("workspace"), dict) else {},
        }
        for child in children
        if isinstance(child, dict)
    ]
    payload = {
        "status": "completed",
        "operation": "create-child-agent",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "parent": response.get("parent") if isinstance(response.get("parent"), dict) else {},
        "count": len(clean_children),
        "children": clean_children,
        "child": clean_children[0] if clean_children else {},
        "autoArrange": response.get("autoArrange") if isinstance(response.get("autoArrange"), dict) else {},
        "arrangedCount": int(response.get("arrangedCount") or 0),
        "nextAction": "report_result_and_stop",
        "message": format_create_child_agent_message(clean_children),
    }
    return payload


def summarize_ask_parent_response(response: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "completed",
        "operation": "ask-parent",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "source": response.get("source") or "agent-ask-parent",
        "from": response.get("from") if isinstance(response.get("from"), dict) else {},
        "to": response.get("to") if isinstance(response.get("to"), dict) else {},
        "conversationId": response.get("conversationId"),
        "messageId": response.get("messageId"),
        "pendingId": response.get("pendingId"),
        "queuedParentCodex": bool(response.get("queuedParentCodex")),
        "nextAction": "report_acceptance_and_stop",
        "message": str(response.get("message") or "親エージェントへ質問・相談を送信しました。Codexを正常終了します。"),
    }


def summarize_reply_child_response(response: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "completed",
        "operation": "reply-child",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "source": response.get("source") or "agent-reply-child",
        "from": response.get("from") if isinstance(response.get("from"), dict) else {},
        "to": response.get("to") if isinstance(response.get("to"), dict) else {},
        "conversationId": response.get("conversationId"),
        "messageId": response.get("messageId"),
        "pendingId": response.get("pendingId"),
        "queuedChildCodex": bool(response.get("queuedChildCodex")),
        "nextAction": "report_acceptance_and_stop",
        "message": str(response.get("message") or "子エージェントへ返答を送信しました。Codexを正常終了します。"),
    }


def summarize_command_child_agents_response(response: dict[str, Any]) -> dict[str, Any]:
    results = response.get("results") if isinstance(response.get("results"), list) else []
    sent_children: list[dict[str, Any]] = []
    skipped_children: list[dict[str, Any]] = []
    failed_children: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        child = {
            "nodeId": item.get("nodeId") or "",
            "childId": item.get("nodeId") or "",
            "title": item.get("meaning") or "",
            "status": item.get("status") or "",
            "instruction": item.get("instruction") or "",
        }
        status = str(item.get("status") or "")
        if status in {"accepted", "completed"}:
            sent_children.append(child)
        elif status == "skipped":
            skipped_children.append({**child, "skipReason": item.get("skipReason") or ""})
        else:
            failed_children.append({**child, "error": item.get("error") or ""})
    detached = bool(response.get("detached"))
    payload = {
        "status": "accepted" if detached else "completed",
        "operation": "command-child-agents",
        "detached": detached,
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "dispatchSessionId": response.get("dispatchSessionId") or "",
        "dispatchIntervalMs": response.get("dispatchIntervalMs"),
        "continueAfterChildReplies": bool(response.get("continueAfterChildReplies")),
        "parent": response.get("parent") if isinstance(response.get("parent"), dict) else {},
        "sent": len(sent_children),
        "skipped": len(skipped_children),
        "failed": len(failed_children),
        "sentChildren": sent_children,
        "skippedChildren": skipped_children,
        "failedChildren": failed_children,
        "nextAction": "report_acceptance_and_stop",
        "message": format_command_child_agents_message(
            dispatch_session_id=str(response.get("dispatchSessionId") or ""),
            sent_children=sent_children,
            skipped_children=skipped_children,
            failed_children=failed_children,
        ),
    }
    return payload


def summarize_delete_child_agents_response(response: dict[str, Any]) -> dict[str, Any]:
    deleted = response.get("deleted") if isinstance(response.get("deleted"), list) else []
    clean_deleted = [
        {
            "nodeId": item.get("nodeId") or "",
            "childId": item.get("nodeId") or "",
            "title": item.get("title") or "",
            "descendantCount": int(item.get("descendantCount") or 0),
        }
        for item in deleted
        if isinstance(item, dict)
    ]
    return {
        "status": "completed",
        "operation": "delete-child-agents",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "parent": response.get("parent") if isinstance(response.get("parent"), dict) else {},
        "deleted": len(clean_deleted),
        "deletedChildren": clean_deleted,
        "archivedIds": response.get("archivedIds") if isinstance(response.get("archivedIds"), list) else [],
        "nextAction": "report_result_and_stop",
        "message": format_delete_child_agents_message(clean_deleted),
    }


def summarize_stop_child_agents_response(response: dict[str, Any]) -> dict[str, Any]:
    targets = response.get("targets") if isinstance(response.get("targets"), list) else []
    results = response.get("results") if isinstance(response.get("results"), list) else []
    clean_targets = [
        {
            "nodeId": item.get("nodeId") or "",
            "childId": item.get("nodeId") or "",
            "title": item.get("title") or "",
        }
        for item in targets
        if isinstance(item, dict)
    ]
    return {
        "status": "completed",
        "operation": "stop-child-agents",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "parent": response.get("parent") if isinstance(response.get("parent"), dict) else {},
        "targetCount": int(response.get("targetCount") or len(clean_targets)),
        "runningCount": int(response.get("runningCount") or 0),
        "cancelledRuns": int(response.get("cancelledRuns") or 0),
        "pendingCancelled": int(response.get("pendingCancelled") or 0),
        "dispatchesCancelled": int(response.get("dispatchesCancelled") or 0),
        "killedPids": response.get("killedPids") if isinstance(response.get("killedPids"), list) else [],
        "targets": clean_targets,
        "results": results,
        "nextAction": "report_result_and_stop",
        "message": format_stop_child_agents_message(response, clean_targets),
    }


def summarize_external_fork_response(
    response: dict[str, Any],
    *,
    operation: str = "fork-codex-thread",
) -> dict[str, Any]:
    child = response.get("agent") if isinstance(response.get("agent"), dict) else response.get("child")
    child = child if isinstance(child, dict) else {}
    fork = response.get("fork") if isinstance(response.get("fork"), dict) else {}
    return {
        "status": str(response.get("status") or "forked"),
        "operation": operation,
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "projectCreated": bool(response.get("projectCreated")),
        "parentId": response.get("parentId") or "",
        "childId": child.get("id") or "",
        "child": child,
        "conversationId": response.get("conversationId"),
        "autoArrange": response.get("autoArrange") if isinstance(response.get("autoArrange"), dict) else {},
        "arrangedCount": int(response.get("arrangedCount") or 0),
        "sourceThreadId": fork.get("sourceThreadId") or "",
        "threadId": fork.get("threadId") or "",
        "message": (
            f"Codexスレッドをforkし、最上位エージェント「{child.get('title') or child.get('id') or '名称未設定'}」を作成しました。"
            if operation != "fork-codex-thread"
            else f"Codexスレッドをforkし、子エージェント「{child.get('title') or child.get('id') or '名称未設定'}」を作成しました。"
        ),
    }


def summarize_fork_batch_response(response: dict[str, Any]) -> dict[str, Any]:
    results = response.get("results") if isinstance(response.get("results"), list) else []
    auto_arrange = response.get("autoArrange") if isinstance(response.get("autoArrange"), dict) else {}
    return {
        "status": str(response.get("status") or "completed"),
        "operation": "fork-codex-threads-batch",
        "batchId": str(response.get("batchId") or ""),
        "replayed": bool(response.get("replayed")),
        "maxConcurrency": int(response.get("maxConcurrency") or 0),
        "requestedCount": int(response.get("requestedCount") or len(results)),
        "succeededCount": int(response.get("succeededCount") or 0),
        "failedCount": int(response.get("failedCount") or 0),
        "forkedCount": int(response.get("forkedCount") or 0),
        "durationMs": int(response.get("durationMs") or 0),
        "results": results,
        "autoArrange": auto_arrange,
        "arrangedCount": int(auto_arrange.get("arrangedCount") or 0),
        "message": (
            f"{int(response.get('succeededCount') or 0)}体のCodexを一括forkしました。"
            if int(response.get("failedCount") or 0) == 0
            else (
                f"Codex一括forkは{int(response.get('succeededCount') or 0)}体成功、"
                f"{int(response.get('failedCount') or 0)}体失敗です。"
            )
        ),
    }


def summarize_delete_agent_response(response: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": str(response.get("status") or "deleted"),
        "operation": "delete-agent",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "agentId": response.get("agentId") or "",
        "archivedIds": response.get("archivedIds") if isinstance(response.get("archivedIds"), list) else [],
        "deletedDescendantCount": int(response.get("deletedDescendantCount") or 0),
        "remainingCount": int(response.get("remainingCount") or 0),
        "rootIds": response.get("rootIds") if isinstance(response.get("rootIds"), list) else [],
        "message": "エージェントを削除しました。",
    }


def summarize_arrange_world_response(response: dict[str, Any]) -> dict[str, Any]:
    arranged = response.get("arranged") if isinstance(response.get("arranged"), list) else []
    return {
        "status": str(response.get("status") or "arranged"),
        "operation": "arrange-world",
        "project": response.get("project") or "",
        "file": response.get("file") or "",
        "worldParentId": response.get("worldParentId"),
        "worldParentIds": response.get("worldParentIds") if isinstance(response.get("worldParentIds"), list) else [],
        "recursive": bool(response.get("recursive")),
        "sharedCore": str(response.get("sharedCore") or ""),
        "arrangedCount": int(response.get("arrangedCount") or len(arranged)),
        "arrangedIds": response.get("arrangedIds") if isinstance(response.get("arrangedIds"), list) else [],
        "arranged": arranged,
        "message": "この世界を整列しました。",
    }


def summarize_message_agent_response(response: dict[str, Any]) -> dict[str, Any]:
    assistant_message = response.get("assistantMessage") if isinstance(response.get("assistantMessage"), dict) else {}
    return {
        "status": str(response.get("status") or "accepted"),
        "operation": "message-agent",
        "agentId": response.get("agentId") or "",
        "requestId": response.get("requestId") or "",
        "taskId": response.get("taskId") or response.get("requestId") or "",
        "task": response.get("task") if isinstance(response.get("task"), dict) else {},
        "conversationId": response.get("conversationId") or response.get("displayedConversationId"),
        "displayInCanvas": bool(response.get("displayInCanvas")),
        "assistantMessage": assistant_message,
        "message": "エージェントへ送信し、Canvasの会話パネルへ表示しました。",
    }


def format_create_child_agent_message(children: list[dict[str, Any]]) -> str:
    lines = [f"子エージェント作成を完了しました。作成: {len(children)}件。Codexを正常終了します。"]
    if children:
        lines.extend(["", "作成した子:"])
        for child in children:
            label = str(child.get("title") or child.get("childId") or "名前のないエージェント").strip()
            lines.append(f"- {label or '名前のないエージェント'}")
    return "\n".join(lines).strip()


def format_delete_child_agents_message(deleted_children: list[dict[str, Any]]) -> str:
    lines = [f"子エージェント削除を完了しました。削除: {len(deleted_children)}件。Codexを正常終了します。"]
    if deleted_children:
        lines.extend(["", "削除した子:"])
        for child in deleted_children:
            label = str(child.get("title") or child.get("childId") or "名前のないエージェント").strip()
            suffix = ""
            if int(child.get("descendantCount") or 0):
                suffix = f" 子孫{int(child.get('descendantCount') or 0)}件込み"
            lines.append(f"- {label or '名前のないエージェント'}{suffix}")
    return "\n".join(lines).strip()


def format_stop_child_agents_message(response: dict[str, Any], targets: list[dict[str, Any]]) -> str:
    lines = [
        "子エージェントの作業停止を完了しました。",
        "",
        f"対象: {int(response.get('targetCount') or len(targets))}件",
        f"実行中: {int(response.get('runningCount') or 0)}件",
        f"停止した実行: {int(response.get('cancelledRuns') or 0)}件",
        f"待機指示の取消: {int(response.get('pendingCancelled') or 0)}件",
        f"子指示の取消: {int(response.get('dispatchesCancelled') or 0)}件",
        "Codexを正常終了します。",
    ]
    killed_pids = response.get("killedPids") if isinstance(response.get("killedPids"), list) else []
    if killed_pids:
        lines.append(f"終了したPID: {', '.join(str(pid) for pid in killed_pids)}")
    if targets:
        lines.extend(["", "対象の子:"])
        for child in targets:
            label = str(child.get("title") or child.get("childId") or "名前のないエージェント").strip()
            lines.append(f"- {label or '名前のないエージェント'}")
    return "\n".join(lines).strip()


def format_command_child_agents_message(
    *,
    dispatch_session_id: str,
    sent_children: list[dict[str, Any]],
    skipped_children: list[dict[str, Any]],
    failed_children: list[dict[str, Any]],
) -> str:
    lines = [
        "子エージェントへの指示を受け付けました。",
        "",
        f"一括指示ID: {dispatch_session_id or '-'}",
        f"送信: {len(sent_children)}件",
        f"対象外: {len(skipped_children)}件",
        f"失敗: {len(failed_children)}件",
    ]
    if sent_children:
        lines.extend(["", "送信先:"])
        for child in sent_children:
            label = str(child.get("title") or child.get("childId") or "名前のないエージェント").strip()
            lines.append(f"- {label or '名前のないエージェント'}")
    return "\n".join(lines).strip()


def request_json(api_base: str, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = api_base.rstrip("/") + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ToolError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ToolError(f"通信に失敗しました: {exc}") from exc
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(f"返答JSONの読み取りに失敗しました: {exc}: {text[:500]}") from exc
    if not isinstance(parsed, dict):
        raise ToolError("返答JSONはオブジェクトではありません")
    return parsed


if __name__ == "__main__":
    raise SystemExit(main())
