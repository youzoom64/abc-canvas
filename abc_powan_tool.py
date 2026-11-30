from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4


DEFAULT_API_BASE = "http://127.0.0.1:7891"
DEFAULT_FILE = "project.powan"


class ToolError(RuntimeError):
    pass


class WorkflowInvalidExecutionError(ToolError):
    def __init__(self, message: str, *, allowed_actions: list[str] | None = None) -> None:
        super().__init__(message)
        self.allowed_actions = allowed_actions or []


ORIGIN_RUN_PHASE_ALLOWED_ACTIONS = [
    "inspect-powanで自分・配下・対象の意味、設計、コード、状態を読む。",
    "自分が実装担当の場合は、自分のcodeや設計を保存してよい（write-code target=self）。",
    "PHASE中に下流へ指示する時は delegate の mode=assess/plan/run-phase だけが使える。",
    "delegate mode=chat での直接指示はできない。",
    "複数の子へ渡す時は、各子ごとに role と successCriteria を分けて書く。",
    "指示受付後は受付結果だけを返してCodexを正常終了する。",
    "下流結果を受け取ったら、指定JSONのachieved/unmetだけでPHASE結果を返す。",
]

# 新しい統合オペ名 → 従来オペ名。従来名もそのまま受け付ける。
OPERATION_ALIASES = {
    "set-meaning": "set-my-meaning",
    "create-tree": "create-powan-tree",
    "archive-child": "delete-child-powan",
    "restore-child": "restore-child-powan",
}

DELEGATE_WORKFLOW_MODES = {
    "assess",
    "assessment",
    "plan",
    "request-plan",
    "request_plan",
    "run-phase",
    "run_phase",
    "phase",
}

WORKFLOW_ROLE_KEYS = ("role", "responsibility", "task", "担当", "役割")
WORKFLOW_SUCCESS_KEYS = ("successCriteria", "acceptance", "doneWhen", "完了条件", "成功条件")
WORKFLOW_OUTPUT_KEYS = ("expectedOutput", "output", "deliverable", "成果物", "期待出力")


def main() -> int:
    parser = argparse.ArgumentParser(description="ABC Canvas powan operation tool")
    parser.add_argument(
        "operation",
        choices=(
            # 統合オペ（推奨）
            "set-meaning",
            "create-tree",
            "delegate",
            "write-code",
            "write-design",
            "inspect-powan",
            "archive-child",
            "restore-child",
            # 従来オペ（互換）
            "set-my-meaning",
            "create-child-powan",
            "create-powan-tree",
            "delete-child-powan",
            "restore-child-powan",
            "command-children",
            "command-child-powan",
            "command-targets",
            "agent-command-children",
            "agent-command-targets",
            "origin-workflow",
            "write-my-code",
            "write-child-code",
            "write-target-code",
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
    parser.add_argument("--body-file", default="")
    parser.add_argument("--powan-kind", default="")
    parser.add_argument("--instruction", default="")
    parser.add_argument("--code-language", default="")
    parser.add_argument("--code", default="")
    parser.add_argument("--code-file", default="")
    parser.add_argument("--design", default="")
    parser.add_argument("--design-file", default="")
    parser.add_argument("--child-id", default="")
    parser.add_argument("--target-parent-id", default="")
    parser.add_argument("--target-id", default="")
    parser.add_argument("--path", default="")
    parser.add_argument("--include", default="")
    parser.add_argument("--include-self", action="store_true")
    parser.add_argument("--schema", action="store_true", help="このオペの引数JSONの形を表示して終了")
    args = parser.parse_args()

    if args.schema:
        print(json.dumps(operation_schema(args.operation), ensure_ascii=False, indent=2))
        return 0

    try:
        payload = request_payload(args)
        args.operation = resolve_operation(args.operation, payload)
        enforce_origin_workflow_tool_limits(args, payload)
        result = dispatch(args, payload)
    except WorkflowInvalidExecutionError as exc:
        result = workflow_invalid_execution_result(exc, args.operation)
        print(json.dumps({"ok": False, "result": result, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 0
    except ToolError as exc:
        result = tool_error_retry_result(str(exc), args.operation)
        print(json.dumps({"ok": False, "result": result, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 0

    result = ensure_stop_signal(result, args.operation)
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, indent=2))
    return 0


def request_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload = load_payload(args)
    if args.title:
        payload["title"] = args.title
    if args.body:
        payload["body"] = args.body
    if args.body_file:
        payload["body"] = read_text_file(args.body_file)
    if args.powan_kind:
        payload["powanKind"] = args.powan_kind
    if args.instruction:
        payload["instruction"] = args.instruction
    if args.code_language:
        payload["codeLanguage"] = args.code_language
    if args.code:
        payload["code"] = args.code
    if args.code_file:
        payload["code"] = read_text_file(args.code_file)
    if args.design:
        payload["designMarkdown"] = args.design
    if args.design_file:
        payload["designMarkdown"] = read_text_file(args.design_file)
    if args.child_id:
        payload["childId"] = args.child_id
    if args.target_parent_id:
        payload["targetParentId"] = args.target_parent_id
    if args.target_id:
        payload["targetId"] = args.target_id
    if args.path:
        payload["path"] = [item.strip() for item in args.path.split("/") if item.strip()]
    if args.include:
        payload["include"] = [item.strip() for item in args.include.split(",") if item.strip()]
    if args.include_self:
        payload["includeSelf"] = True
    return payload


def load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.json_path:
        return parse_json_payload(read_text_file(args.json_path), f"--json {args.json_path}")
    if args.stdin_json:
        return parse_json_payload(sys.stdin.read(), "--stdin-json")
    return {}


def parse_json_payload(text: str, source: str) -> dict[str, Any]:
    clean = strip_leading_bom(text)
    try:
        payload = json.loads(clean)
    except json.JSONDecodeError as exc:
        raise ToolError(f"{source} JSON parse failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise ToolError(f"{source} JSON must be an object")
    return payload


def strip_leading_bom(text: str) -> str:
    return str(text or "").lstrip("\ufeff")


def resolve_operation(operation: str, payload: dict[str, Any]) -> str:
    """\u7d71\u5408\u30aa\u30da\u540d\u3092\u5f93\u6765\u30aa\u30da\u3078\u89e3\u6c7a\u3059\u308b\u3002payload\u306f\u5fc5\u8981\u306b\u5fdc\u3058\u3066\u66f8\u304d\u63db\u3048\u308b\u3002"""
    operation = OPERATION_ALIASES.get(operation, operation)
    if operation == "delegate":
        mode = str(payload.pop("mode", "") or "chat").strip().lower()
        if mode in DELEGATE_WORKFLOW_MODES:
            payload["stage"] = mode
            return "origin-workflow"
        if mode != "chat":
            raise ToolError("delegate \u306e mode \u306f chat / assess / plan / run-phase \u306e\u3069\u308c\u304b\u3067\u3059")
        instructions = payload.get("instructions")
        if isinstance(instructions, list) and instructions:
            return "command-children"
        return "command-targets"
    if operation == "write-code":
        target = str(payload.pop("target", "") or "").strip().lower()
        targets = payload.get("targets")
        if isinstance(targets, list) and targets:
            return "write-target-code"
        if target in {"", "self"}:
            return "write-my-code"
        raise ToolError("write-code \u306f target:\"self\" \u304b targets:[...] \u306e\u3069\u3061\u3089\u304b\u3067\u5bfe\u8c61\u3092\u6307\u5b9a\u3057\u307e\u3059")
    return operation


def operation_schema(operation: str) -> dict[str, Any]:
    canonical = OPERATION_ALIASES.get(operation, operation)
    schemas: dict[str, dict[str, Any]] = {
        "set-my-meaning": {
            "operation": "set-meaning",
            "purpose": "\u81ea\u5206\u306e\u610f\u5473\u3092\u4fdd\u5b58\u3059\u308b",
            "json": {"title": "\u81ea\u5206\u306e\u610f\u5473", "body": "\u8aac\u660e", "powanKind": "nerve|organ", "role": "agent\u30e2\u30fc\u30c9\u6642\u306e\u307f: root|planner|architect|research|dev|review|qa|docs|ops|pm"},
        },
        "create-powan-tree": {
            "operation": "create-tree",
            "purpose": "\u5b50\u30dd\u30ef\u30f3\uff08\u5fc5\u8981\u306a\u3089\u5b6b\u30fb\u3072\u5b6b\u3082\uff09\u3092\u307e\u3068\u3081\u3066\u4f5c\u308b",
            "json": {
                "children": [
                    {
                        "title": "\u5b50\u306e\u610f\u5473",
                        "body": "\u8aac\u660e",
                        "powanKind": "nerve|organ",
                        "role": "agent\u30e2\u30fc\u30c9\u6642\u306e\u307f: root|planner|architect|research|dev|review|qa|docs|ops|pm",
                        "children": [],
                    }
                ]
            },
        },
        "create-child-powan": {
            "operation": "create-child-powan",
            "purpose": "\u5b50\u30dd\u30ef\u30f3\u30921\u3064\u4f5c\u308b\uff08\u8907\u6570\u307e\u3068\u3081\u3066\u306a\u3089 create-tree\uff09",
            "json": {"title": "", "body": "", "powanKind": "nerve|organ", "codeLanguage": "", "code": ""},
        },
        "delegate": {
            "operation": "delegate",
            "purpose": "\u5b50\u3084\u5bfe\u8c61\u30dd\u30ef\u30f3\u3078\u6307\u793a\u3092\u6e21\u3059\u30021\u56de\u306e\u5b9f\u884c\u3067\u5168\u5bfe\u8c61\u3078\u6e21\u3059",
            "modes": {
                "chat": "\u81ea\u7531\u6587\u306e\u6307\u793a\u3002instructions\uff08\u76f4\u4e0b\u306e\u5b50\uff09\u304b targets\uff08\u4efb\u610f\u5bfe\u8c61\uff09\u3092\u4f7f\u3046",
                "assess": "\u72b6\u6cc1\u628a\u63e1\u3060\u3051\u3092\u4f9d\u983c\uff08\u5b9f\u88c5\u7981\u6b62\uff09",
                "plan": "PHASE\u5206\u5272\u30d7\u30e9\u30f3\u306e\u63d0\u51fa\u3092\u4f9d\u983c\uff08\u5b9f\u88c5\u7981\u6b62\uff09",
                "run-phase": "\u6307\u5b9aPHASE\u3060\u3051\u306e\u5b9f\u884c\u3092\u4f9d\u983c\u3002phase \u3068\u3001\u5bfe\u8c61\u3054\u3068\u306e role / successCriteria \u304c\u5fc5\u8981",
            },
            "json": {
                "mode": "chat|assess|plan|run-phase",
                "instruction": "\u5168\u54e1\u3078\u306e\u5171\u901a\u6307\u793a\uff08chat\u306e\u307f\uff09",
                "objective": "\u76ee\u7684\uff08assess/plan/run-phase\u3067\u5fc5\u9808\uff09",
                "instructions": [
                    {
                        "childId": "\u76f4\u4e0b\u306e\u5b50\u306eID",
                        "title": "",
                        "instruction": "\u3053\u306e\u5b50\u3078\u306e\u6307\u793a",
                        "role": "run-phase\u6642\u306e\u5f79\u5272",
                        "successCriteria": "run-phase\u6642\u306e\u6210\u529f\u6761\u4ef6",
                        "skip": False,
                        "skipReason": "",
                    }
                ],
                "targets": [
                    {"targetId": "", "title": "", "path": [], "instruction": ""}
                ],
                "phase": {"id": "phase-1", "title": "", "goal": ""},
                "originChain": [],
            },
        },
        "write-code": {
            "operation": "write-code",
            "purpose": "\u81ea\u5206\u307e\u305f\u306f\u5bfe\u8c61\u30dd\u30ef\u30f3\u306e\u30b3\u30fc\u30c9\u3092\u4fdd\u5b58\u3059\u308b",
            "json": {
                "target": "self\uff08\u81ea\u5206\u306b\u4fdd\u5b58\u3059\u308b\u6642\uff09",
                "codeLanguage": "python",
                "code": "self\u306e\u6642\u306e\u30b3\u30fc\u30c9\u672c\u6587",
                "targets": [
                    {"childId": "\u307e\u305f\u306ftargetId/title/path", "codeLanguage": "", "code": ""}
                ],
            },
        },
        "write-design": {
            "operation": "write-design",
            "purpose": "\u81ea\u5206\u3084\u5bfe\u8c61\u30dd\u30ef\u30f3\u3078\u8a2d\u8a08Markdown\u3092\u4fdd\u5b58\u3059\u308b",
            "json": {
                "includeSelf": True,
                "designMarkdown": "# \u8a2d\u8a08\n- \u5f79\u5272: ...",
                "targets": [{"childId": "\u307e\u305f\u306ftargetId/title/path", "designMarkdown": ""}],
            },
        },
        "inspect-powan": {
            "operation": "inspect-powan",
            "purpose": "\u4efb\u610f\u306e\u30dd\u30ef\u30f3\u306e\u610f\u5473\u30fb\u72b6\u614b\u30fb\u4f1a\u8a71\u30fb\u30b3\u30fc\u30c9\u30fb\u8a2d\u8a08\u3092\u8abf\u3079\u308b",
            "json": {
                "includeSelf": True,
                "targets": [{"targetId": "\u307e\u305f\u306ftitle/path", "title": "", "path": []}],
                "include": ["meaning", "status", "code_summary", "code_full", "design_summary", "design_full"],
            },
        },
        "delete-child-powan": {
            "operation": "archive-child",
            "purpose": "\u76f4\u4e0b\u306e\u5b50\u30dd\u30ef\u30f3\u3092\u30a2\u30fc\u30ab\u30a4\u30d6\u3078\u3057\u307e\u3046",
            "json": {"childId": "\u307e\u305f\u306ftitle", "title": "", "deleteDescendants": False},
        },
        "restore-child-powan": {
            "operation": "restore-child",
            "purpose": "\u30a2\u30fc\u30ab\u30a4\u30d6\u3057\u305f\u5b50\u30dd\u30ef\u30f3\u3092\u623b\u3059",
            "json": {"childId": "\u307e\u305f\u306ftitle", "title": "", "targetParentId": ""},
        },
    }
    legacy_to_new = {
        "command-children": "delegate",
        "command-child-powan": "delegate",
        "command-targets": "delegate",
        "agent-command-children": "delegate",
        "agent-command-targets": "delegate",
        "origin-workflow": "delegate",
        "write-my-code": "write-code",
        "write-child-code": "write-code",
        "write-target-code": "write-code",
    }
    canonical = legacy_to_new.get(canonical, canonical)
    schema = schemas.get(canonical)
    if not schema:
        return {"error": f"unknown operation: {operation}", "operations": sorted(schemas)}
    return schema


def dispatch(args: argparse.Namespace, payload: dict[str, Any]) -> dict[str, Any]:
    project = require_value(args.project, "project")
    node_id = require_value(args.node_id, "node-id")
    base_payload = {
        "project": project,
        "file": args.file or DEFAULT_FILE,
    }
    powan_kind = payload.get("powanKind") or payload.get("powan_kind") or ""
    role = str(payload.get("role") or "").strip()
    if args.operation == "set-my-meaning":
        body = {**base_payload, "title": payload.get("title", ""), "body": payload.get("body", "")}
        if powan_kind:
            body["powanKind"] = powan_kind
        if role:
            body["role"] = role
        return request_json(args.api_base, "PATCH", f"/api/ai/powans/{node_id}", body)
    if args.operation == "create-child-powan":
        body = {
            **base_payload,
            "title": payload.get("title", ""),
            "body": payload.get("body", ""),
            "powanKind": powan_kind or "nerve",
            "codeLanguage": payload.get("codeLanguage") or payload.get("code_language") or "",
            "code": payload.get("code", ""),
        }
        if role:
            body["role"] = role
        return request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/children", body)
    if args.operation == "create-powan-tree":
        body = {
            **base_payload,
            "children": payload.get("children", []),
            "randomStyle": bool(payload.get("randomStyle") or payload.get("random_style") or False),
        }
        return request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/tree", body)
    if args.operation == "delete-child-powan":
        body = {
            **base_payload,
            "title": payload.get("title", ""),
            "body": payload.get("body", ""),
            "deleteDescendants": bool(payload.get("deleteDescendants") or payload.get("delete_descendants") or False),
        }
        child_id = payload.get("childId") or payload.get("child_id") or ""
        if child_id:
            body["childId"] = child_id
        return request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/delete-child", body)
    if args.operation == "restore-child-powan":
        body = {
            **base_payload,
            "title": payload.get("title", ""),
            "body": payload.get("body", ""),
        }
        child_id = payload.get("childId") or payload.get("child_id") or ""
        target_parent_id = payload.get("targetParentId") or payload.get("target_parent_id") or ""
        if child_id:
            body["childId"] = child_id
        if target_parent_id:
            body["targetParentId"] = target_parent_id
        return request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/restore-child", body)
    if args.operation in {"command-children", "agent-command-children"}:
        agent_mode = args.operation == "agent-command-children" or remote_document_is_agent_mode(args.api_base, project, base_payload["file"])
        route = "agent-command-children" if agent_mode else "command-children"
        body = {
            **base_payload,
            "instruction": payload.get("instruction", ""),
            "instructions": payload.get("instructions", []),
            "includeMeaningTree": payload_flag(payload, "includeMeaningTree", "include_meaning_tree"),
            "continueAfterChildReplies": payload_flag(payload, "continueAfterChildReplies", "continue_after_child_replies"),
            "originChain": payload.get("originChain") if isinstance(payload.get("originChain"), list) else [],
        }
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{route}", body)
        return summarize_command_children_response(response, agent_mode=agent_mode)
    if args.operation == "command-child-powan":
        agent_mode = remote_document_is_agent_mode(args.api_base, project, base_payload["file"])
        route = "agent-command-children" if agent_mode else "command-children"
        body = {
            **base_payload,
            "instructions": [
                {
                    "title": payload.get("title", ""),
                    "body": payload.get("body", ""),
                    "childId": payload.get("childId") or payload.get("child_id") or None,
                    "instruction": payload.get("instruction", ""),
                }
            ],
            "includeMeaningTree": payload_flag(payload, "includeMeaningTree", "include_meaning_tree"),
            "continueAfterChildReplies": payload_flag(payload, "continueAfterChildReplies", "continue_after_child_replies"),
            "originChain": payload.get("originChain") if isinstance(payload.get("originChain"), list) else [],
        }
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{route}", body)
        return summarize_command_children_response(response, agent_mode=agent_mode)
    if args.operation in {"command-targets", "agent-command-targets"}:
        agent_mode = args.operation == "agent-command-targets" or remote_document_is_agent_mode(args.api_base, project, base_payload["file"])
        route = "agent-command-targets" if agent_mode else "command-targets"
        targets = payload.get("targets", [])
        if not isinstance(targets, list):
            raise ToolError("targets must be a list")
        direct_target = {
            key: payload.get(key)
            for key in ("title", "body", "path", "targetId", "childId", "nodeId", "instruction", "skip", "skipReason")
            if payload.get(key)
        }
        if direct_target:
            targets = [*targets, direct_target]
        body = {
            **base_payload,
            "instruction": payload.get("instruction", ""),
            "targets": targets,
            "includeMeaningTree": payload_flag(payload, "includeMeaningTree", "include_meaning_tree"),
            "originChain": payload.get("originChain") if isinstance(payload.get("originChain"), list) else [],
        }
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{route}", body)
        return summarize_command_targets_response(response, agent_mode=agent_mode)
    if args.operation == "origin-workflow":
        return dispatch_origin_workflow(args, payload, base_payload, node_id)
    if args.operation == "inspect-powan":
        targets = payload.get("targets", [])
        if not isinstance(targets, list):
            raise ToolError("targets must be a list")
        direct_target = {
            key: payload.get(key)
            for key in ("title", "body", "path", "targetId", "childId", "nodeId")
            if payload.get(key)
        }
        if direct_target:
            targets = [*targets, direct_target]
        body = {
            **base_payload,
            "includeSelf": bool(payload.get("includeSelf") or payload.get("include_self") or False),
            "targets": targets,
            "include": payload.get("include") if isinstance(payload.get("include"), list) else [],
            "codePreviewChars": int(payload.get("codePreviewChars") or payload.get("code_preview_chars") or 2000),
            "designPreviewChars": int(payload.get("designPreviewChars") or payload.get("design_preview_chars") or 2000),
            "recentMessageLimit": int(payload.get("recentMessageLimit") or payload.get("recent_message_limit") or 5),
        }
        return request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/inspect-powan", body)
    if args.operation == "write-my-code":
        body = {
            **base_payload,
            "code": payload.get("code", ""),
        }
        code_language = payload.get("codeLanguage") or payload.get("code_language") or ""
        if code_language:
            body["codeLanguage"] = code_language
        return request_json(args.api_base, "PATCH", f"/api/ai/powans/{node_id}", body)
    if args.operation in {"write-child-code", "write-target-code"}:
        targets = payload.get("targets", [])
        if not isinstance(targets, list):
            raise ToolError("targets must be a list")
        normalized_targets = []
        for target in targets:
            if isinstance(target, dict):
                clean_target = dict(target)
                if "code_language" in clean_target and "codeLanguage" not in clean_target:
                    clean_target["codeLanguage"] = clean_target.pop("code_language")
                normalized_targets.append(clean_target)
            else:
                normalized_targets.append(target)
        body = {
            **base_payload,
            "targets": normalized_targets,
        }
        for key in ("title", "body", "path", "targetId", "childId", "nodeId", "code", "codeLanguage"):
            if key in payload:
                body[key] = payload[key]
        if "code_language" in payload and "codeLanguage" not in body:
            body["codeLanguage"] = payload["code_language"]
        endpoint = "write-child-code" if args.operation == "write-child-code" else "write-target-code"
        return summarize_write_code_response(
            request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{endpoint}", body)
        )
    if args.operation == "write-design":
        targets = payload.get("targets", [])
        if not isinstance(targets, list):
            raise ToolError("targets must be a list")
        normalized_targets = []
        for target in targets:
            if isinstance(target, dict):
                clean_target = dict(target)
                if "design" in clean_target and "designMarkdown" not in clean_target:
                    clean_target["designMarkdown"] = clean_target.pop("design")
                if "design_markdown" in clean_target and "designMarkdown" not in clean_target:
                    clean_target["designMarkdown"] = clean_target.pop("design_markdown")
                normalized_targets.append(clean_target)
            else:
                normalized_targets.append(target)
        design_markdown = (
            payload.get("designMarkdown")
            if "designMarkdown" in payload
            else payload.get("design_markdown", payload.get("design"))
        )
        body = {
            **base_payload,
            "includeSelf": bool(payload.get("includeSelf") or payload.get("include_self") or False),
            "targets": normalized_targets,
        }
        if design_markdown is not None:
            body["designMarkdown"] = design_markdown
        for key in ("title", "body", "path", "targetId", "childId", "nodeId"):
            if key in payload:
                body[key] = payload[key]
        return summarize_write_design_response(
            request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/write-design", body)
        )
    raise ToolError(f"Unknown operation: {args.operation}")


ORIGIN_REPORT_STAGE_ALLOWED_ACTIONS = [
    "inspect-powanで自分・配下・対象の意味、設計、コード、状態を読む。",
    "調査が終わったら、指定されたJSONだけを本文として返す。",
    "assess / plan 中は実装・保存・委譲・構造変更はできない。",
]


def enforce_origin_workflow_tool_limits(args: argparse.Namespace, payload: dict[str, Any]) -> None:
    stage = str(os.environ.get("ABC_POWAN_ORIGIN_WORKFLOW_STAGE") or "").strip()
    if stage not in {"assess", "request-plan", "run-phase"}:
        return
    source = str(os.environ.get("ABC_POWAN_SOURCE") or "").strip()
    if source not in {
        "command-children",
        "agent-command-children",
        "command-targets",
        "agent-command-targets",
        "origin-workflow",
        "origin-workflow-auto",
        "origin-workflow-retry",
    }:
        return
    operation = str(args.operation or "").strip()
    if stage in {"assess", "request-plan"}:
        if operation == "inspect-powan":
            return
        raise WorkflowInvalidExecutionError(
            f"{stage} 中は調査（inspect-powan）と指定JSONでの返答だけができます。"
            "実装・コード保存・委譲・構造変更はできません。",
            allowed_actions=ORIGIN_REPORT_STAGE_ALLOWED_ACTIONS,
        )
    if operation in {"origin-workflow", "inspect-powan"}:
        return
    if operation in {"command-children", "command-child-powan", "agent-command-children", "command-targets", "agent-command-targets"}:
        raise WorkflowInvalidExecutionError(
            "run-phase中に下流へ指示する時は delegate の mode=assess/plan/run-phase だけが使えます。"
            "mode=chat（command-children / command-targets）での直接指示はできません。",
            allowed_actions=ORIGIN_RUN_PHASE_ALLOWED_ACTIONS,
        )
    direct_structure_operations = {
        "create-child-powan",
        "create-powan-tree",
        "delete-child-powan",
        "restore-child-powan",
        "write-child-code",
        "write-target-code",
    }
    if operation in direct_structure_operations:
        raise WorkflowInvalidExecutionError(
            "run-phase中は、配下や対象をこのポワンが直接書き換えるツールは使えません。"
            "自分のコードは write-code target=self で保存できます。"
            "下流へ渡す時は delegate の mode=run-phase を使ってください。",
            allowed_actions=ORIGIN_RUN_PHASE_ALLOWED_ACTIONS,
        )
    if operation == "write-design":
        if payload.get("targets") or payload.get("targetId") or payload.get("childId") or payload.get("nodeId"):
            raise WorkflowInvalidExecutionError(
                "origin-workflow run-phase中に他ポワンの設計を直接保存することはできません。"
                "対象ポワンへ由来つき指示を送ってください。",
                allowed_actions=ORIGIN_RUN_PHASE_ALLOWED_ACTIONS,
            )
        return


def current_powan_has_children(args: argparse.Namespace) -> bool:
    project = require_value(args.project, "project")
    node_id = require_value(args.node_id, "node-id")
    body = {
        "project": project,
        "file": args.file or DEFAULT_FILE,
        "includeSelf": True,
        "targets": [],
        "include": ["meaning"],
        "codePreviewChars": 0,
        "designPreviewChars": 0,
        "recentMessageLimit": 0,
    }
    response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/inspect-powan", body)
    targets = response.get("targets") if isinstance(response.get("targets"), list) else []
    if not targets or not isinstance(targets[0], dict):
        raise ToolError("origin-workflow run-phase中の配下判定に失敗しました。")
    meaning = targets[0].get("meaning") if isinstance(targets[0].get("meaning"), dict) else {}
    children = meaning.get("children") if isinstance(meaning.get("children"), list) else []
    return bool(children)


def first_text_value(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, list):
            text = "\n".join(str(part).strip() for part in value if str(part).strip())
        else:
            text = str(value or "").strip()
        if text:
            return text
    return ""


def normalized_signature(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def validate_origin_workflow_delegation_items(stage: str, items: list[Any], *, noun: str) -> None:
    if stage != "run-phase":
        return
    active: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or item.get("skip"):
            continue
        active.append(item)
    if len(active) <= 1:
        return

    missing: list[str] = []
    role_signatures: set[str] = set()
    instruction_signatures: set[str] = set()
    for index, item in enumerate(active, start=1):
        title = str(item.get("title") or item.get("childId") or item.get("targetId") or item.get("nodeId") or f"{noun}{index}").strip()
        role = first_text_value(item, WORKFLOW_ROLE_KEYS)
        success = first_text_value(item, WORKFLOW_SUCCESS_KEYS)
        if not role:
            missing.append(f"{title}: role")
        if not success:
            missing.append(f"{title}: successCriteria")
        role_signatures.add(normalized_signature(role))
        instruction_signatures.add(normalized_signature(item.get("instruction") or item.get("body") or ""))
    if missing:
        raise WorkflowInvalidExecutionError(
            "origin-workflow run-phaseで複数の下流へ渡す時は、各下流ごとに role と successCriteria が必要です。"
            f" 不足: {', '.join(missing[:12])}",
            allowed_actions=ORIGIN_RUN_PHASE_ALLOWED_ACTIONS,
        )
    if len(role_signatures) <= 1 and len(instruction_signatures) <= 1:
        raise WorkflowInvalidExecutionError(
            "origin-workflow run-phaseで複数の下流へ渡す時は、全員に同じPHASEを丸投げできません。"
            "各下流の役割、成功条件、個別指示を分けてください。",
            allowed_actions=ORIGIN_RUN_PHASE_ALLOWED_ACTIONS,
        )


def origin_workflow_item_extra_instruction(item: dict[str, Any]) -> str:
    role = first_text_value(item, WORKFLOW_ROLE_KEYS)
    success = first_text_value(item, WORKFLOW_SUCCESS_KEYS)
    expected_output = first_text_value(item, WORKFLOW_OUTPUT_KEYS)
    handoff = str(item.get("handoff") or item.get("input") or item.get("受け渡し") or "").strip()
    instruction = str(item.get("instruction") or item.get("body") or "").strip()
    lines: list[str] = []
    if role or success or expected_output or handoff:
        lines.extend(["このポワンの担当:"])
        if role:
            lines.append(f"- 役割: {role}")
        if success:
            lines.append(f"- 成功条件: {success}")
        if expected_output:
            lines.append(f"- 期待出力: {expected_output}")
        if handoff:
            lines.append(f"- 受け渡し: {handoff}")
    if instruction:
        if lines:
            lines.append("")
        lines.extend(["個別指示:", instruction])
    return "\n".join(lines).strip()


def dispatch_origin_workflow(
    args: argparse.Namespace,
    payload: dict[str, Any],
    base_payload: dict[str, Any],
    node_id: str,
) -> dict[str, Any]:
    stage = normalize_origin_workflow_stage(payload.get("stage"))
    objective = str(payload.get("objective") or "").strip()
    if not objective:
        raise ToolError("objective is required")
    phase = payload.get("phase") if isinstance(payload.get("phase"), dict) else {}
    workflow_id = str(payload.get("workflowId") or payload.get("workflow_id") or f"workflow-{uuid4().hex}").strip()
    origin_chain = payload.get("originChain") if isinstance(payload.get("originChain"), list) else []
    target_mode = str(payload.get("targetMode") or payload.get("target_mode") or "").strip().lower()
    if not target_mode:
        target_mode = "targets" if isinstance(payload.get("targets"), list) and payload.get("targets") else "children"
    if target_mode not in {"children", "targets"}:
        raise ToolError("targetMode must be children or targets")
    workflow = {
        "schema": "powan_origin_workflow.v1",
        "workflowId": workflow_id,
        "stage": stage,
        "objective": objective,
        "phase": phase,
        "targetMode": target_mode,
        "ownerId": node_id,
        "attempt": 1,
        "maxAttempts": int(payload.get("maxAttempts") or payload.get("max_attempts") or 3),
        "originChain": origin_chain,
    }
    agent_mode = remote_document_is_agent_mode(args.api_base, base_payload["project"], base_payload["file"])
    child_noun = "子エージェント" if agent_mode else "子ポワン"
    target_noun = "対象エージェント" if agent_mode else "対象ポワン"
    include_meaning_tree = payload_flag(payload, "includeMeaningTree", "include_meaning_tree")
    if "includeMeaningTree" not in payload and "include_meaning_tree" not in payload:
        include_meaning_tree = stage in {"assess", "request-plan"}
    if target_mode == "children":
        instructions = payload.get("instructions", [])
        if not isinstance(instructions, list):
            raise ToolError("instructions must be a list")
        if not instructions:
            raise ToolError("instructions are required for targetMode=children")
        validate_origin_workflow_delegation_items(stage, instructions, noun=child_noun)
        body = {
            **base_payload,
            "instruction": "",
            "instructions": [
                origin_workflow_child_instruction(item, stage=stage, objective=objective, phase=phase)
                for item in instructions
            ],
            "includeMeaningTree": include_meaning_tree,
            "continueAfterChildReplies": False,
            "originChain": origin_chain,
            "workflow": workflow,
        }
        route = "agent-command-children" if agent_mode else "command-children"
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{route}", body)
        result = summarize_command_children_response(response, agent_mode=agent_mode)
    else:
        targets = payload.get("targets", [])
        if not isinstance(targets, list):
            raise ToolError("targets must be a list")
        if not targets:
            raise ToolError("targets are required for targetMode=targets")
        validate_origin_workflow_delegation_items(stage, targets, noun=target_noun)
        body = {
            **base_payload,
            "instruction": "",
            "targets": [
                origin_workflow_target_instruction(item, stage=stage, objective=objective, phase=phase)
                for item in targets
            ],
            "includeMeaningTree": include_meaning_tree,
            "originChain": origin_chain,
            "workflow": workflow,
        }
        route = "agent-command-targets" if agent_mode else "command-targets"
        response = request_json(args.api_base, "POST", f"/api/ai/powans/{node_id}/actions/{route}", body)
        result = summarize_command_targets_response(response, agent_mode=agent_mode)
    result["workflow"] = {
        "workflowId": workflow_id,
        "stage": stage,
        "stageLabel": origin_workflow_stage_label(stage),
        "objective": shorten_instruction(objective, limit=500),
        "targetMode": target_mode,
    }
    result["message"] = format_origin_workflow_acceptance_message(result)
    return result


def normalize_origin_workflow_stage(value: Any) -> str:
    stage = str(value or "").strip().lower()
    aliases = {
        "assessment": "assess",
        "状況把握": "assess",
        "plan": "request-plan",
        "request_plan": "request-plan",
        "プラン": "request-plan",
        "phase": "run-phase",
        "phase-result": "run-phase",
        "run_phase": "run-phase",
        "実行": "run-phase",
    }
    stage = aliases.get(stage, stage)
    if stage not in {"assess", "request-plan", "run-phase"}:
        raise ToolError("stage must be assess, request-plan, or run-phase")
    return stage


def origin_workflow_stage_label(stage: str) -> str:
    return {
        "assess": "状況把握",
        "request-plan": "プラン提出",
        "run-phase": "PHASE実行",
    }.get(stage, stage)


def origin_workflow_response_template(stage: str) -> dict[str, Any]:
    if stage == "assess":
        return {
            "workflowStage": "assessment",
            "status": "possible",
            "reason": "達成可能/不可能の短い理由",
            "findings": ["自分と配下を見て分かったこと"],
            "problems": [],
            "proposal": "問題がある場合の方向性提案。問題なしなら次にプラン化する観点",
            "report": "人間が読むための状況把握報告",
        }
    if stage == "request-plan":
        return {
            "workflowStage": "plan",
            "status": "planned",
            "reason": "このプランで進められる理由",
            "phasesNote": "各PHASEに checks（サーバーが機械実行する検証）を1件以上入れる。",
            "phases": [
                {
                    "id": "phase-1",
                    "title": "PHASE名",
                    "goal": "このPHASEだけで達成すること",
                    "actions": ["実行する作業"],
                    "acceptance": "このPHASEの完了条件",
                    "checks": [
                        {"type": "command", "command": "終了コード0なら合格のコマンド"},
                        {"type": "file_exists", "path": "プロジェクト内の相対パス"},
                        {"type": "code_written", "title": "コードが保存されているべきポワン名"},
                    ],
                }
            ],
            "report": "人間が読むためのプラン説明",
        }
    return {
        "workflowStage": "phase_result",
        "status": "achieved",
        "delegated": False,
        "downstreamPending": [],
        "completedOutputs": ["このPHASEで実際に完成した成果"],
        "verification": ["実際に確認したこと"],
        "reason": "指定PHASEが達成/未達の短い理由",
        "returnInstruction": "",
        "report": "人間が読むためのPHASE結果報告",
    }


def origin_workflow_instruction(stage: str, objective: str, phase: dict[str, Any], extra_instruction: str = "") -> str:
    label = origin_workflow_stage_label(stage)
    lines = [
        f"由来つきPHASEワークフロー: {label}",
        "",
        f"目的: {objective}",
        "",
    ]
    if stage == "assess":
        lines.extend(
            [
                "状況把握だけを行ってください。",
                "自分の意味、設計、コード、配下構造を確認し、この目的を達成可能か判定してください。",
                "調査には inspect-powan だけを使えます。実装・コード保存・委譲・構造変更は禁止です。",
            ]
        )
    elif stage == "request-plan":
        lines.extend(
            [
                "プラン提出だけを行ってください。",
                "調査には inspect-powan だけを使えます。実装・コード保存・委譲・構造変更は禁止です。",
                "PHASEごとに分け、各PHASEの完了条件を書いてください。",
                "各PHASEに checks（サーバーが実行する機械検証: file_exists / command / code_written）を1件以上入れてください。",
            ]
        )
    else:
        lines.extend(
            [
                "指定PHASEだけを実行してください。",
                "勝手に次PHASEへ進まないでください。",
                "自分が実装担当の場合は、自分のコードや設計を変更してよいです（write-code target=self）。",
                "下流へ分担する時は delegate の mode=run-phase だけを使ってください。",
                "delegate mode=chat での直接指示はできません。",
                "子や対象へ指示を送っただけの場合は achieved ではなく status=delegated にしてください。",
                "子や対象へ指示を送ったら、受付結果を返してCodexを正常終了してください。",
                "achieved は、このPHASEの実成果と検証結果がそろった時だけ使ってください。",
                "completedOutputs と verification には、実際に作った成果と実際に確認した事実だけを書いてください。",
            ]
        )
        if phase:
            lines.extend(["", "対象PHASE:", json.dumps(phase, ensure_ascii=False, indent=2)])
    if extra_instruction.strip():
        lines.extend(["", "追加指示:", extra_instruction.strip()])
    lines.extend(
        [
            "",
            "返答は次のJSONだけにしてください。",
            json.dumps(origin_workflow_response_template(stage), ensure_ascii=False, indent=2),
        ]
    )
    return "\n".join(lines).strip()


def origin_workflow_child_instruction(
    item: Any,
    *,
    stage: str,
    objective: str,
    phase: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ToolError("instructions items must be objects")
    result = {
        key: item.get(key)
        for key in ("childId", "title", "body", "skip", "skipReason", "status")
        if item.get(key) is not None
    }
    if item.get("skip"):
        result["instruction"] = ""
        return result
    result["instruction"] = origin_workflow_instruction(stage, objective, phase, origin_workflow_item_extra_instruction(item))
    return result


def origin_workflow_target_instruction(
    item: Any,
    *,
    stage: str,
    objective: str,
    phase: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ToolError("targets items must be objects")
    result = {
        key: item.get(key)
        for key in ("targetId", "childId", "nodeId", "title", "body", "path", "skip", "skipReason", "status")
        if item.get(key) is not None
    }
    if item.get("skip"):
        result["instruction"] = ""
        return result
    result["instruction"] = origin_workflow_instruction(stage, objective, phase, origin_workflow_item_extra_instruction(item))
    return result


def request_json(api_base: str, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = f"{api_base.rstrip('/')}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ToolError(f"{method} {url} failed: {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise ToolError(f"{method} {url} failed: {exc}") from exc


def get_json(api_base: str, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
    query_text = urllib.parse.urlencode(query or {})
    url = f"{api_base.rstrip('/')}{path}"
    if query_text:
        url = f"{url}?{query_text}"
    request = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ToolError(f"GET {url} failed: {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise ToolError(f"GET {url} failed: {exc}") from exc


def remote_document_is_agent_mode(api_base: str, project: str, file: str) -> bool:
    # Legacy CLI compatibility: every document now uses agent semantics.
    return True


def summarize_command_children_response(response: dict[str, Any], *, agent_mode: bool = False) -> dict[str, Any]:
    return summarize_command_response(
        response,
        noun="子エージェント" if agent_mode else "子ポワン",
        id_label="一括指示ID",
        sent_key="sentChildren",
    )


def summarize_command_targets_response(response: dict[str, Any], *, agent_mode: bool = False) -> dict[str, Any]:
    return summarize_command_response(
        response,
        noun="対象エージェント" if agent_mode else "対象ポワン",
        id_label="直接指示ID",
        sent_key="sentTargets",
    )


def summarize_write_code_response(response: dict[str, Any]) -> dict[str, Any]:
    targets = response.get("targets") if isinstance(response.get("targets"), list) else []
    skipped_targets = response.get("skippedTargets") if isinstance(response.get("skippedTargets"), list) else []
    payload = {
        "status": "completed",
        "updated": response.get("updated", len(targets)),
        "skipped": response.get("skipped", len(skipped_targets)),
        "updatedTargets": [
            {
                "nodeId": target.get("nodeId", ""),
                "meaning": target.get("meaning", ""),
                "codeLanguage": target.get("codeLanguage", ""),
                "charCount": target.get("charCount", 0),
            }
            for target in targets
            if isinstance(target, dict)
        ],
        "skippedTargets": [
            {
                "nodeId": target.get("nodeId", ""),
                "meaning": target.get("meaning", ""),
                "skipReason": target.get("skipReason", ""),
            }
            for target in skipped_targets
            if isinstance(target, dict)
        ],
    }
    payload["message"] = format_tool_result_message("write-code", payload)
    return payload


def summarize_write_design_response(response: dict[str, Any]) -> dict[str, Any]:
    targets = response.get("targets") if isinstance(response.get("targets"), list) else []
    skipped_targets = response.get("skippedTargets") if isinstance(response.get("skippedTargets"), list) else []
    payload = {
        "status": "completed",
        "updated": response.get("updated", len(targets)),
        "skipped": response.get("skipped", len(skipped_targets)),
        "updatedTargets": [
            {
                "nodeId": target.get("nodeId", ""),
                "meaning": target.get("meaning", ""),
                "charCount": target.get("charCount", 0),
                "lineCount": target.get("lineCount", 0),
            }
            for target in targets
            if isinstance(target, dict)
        ],
        "skippedTargets": [
            {
                "nodeId": target.get("nodeId", ""),
                "meaning": target.get("meaning", ""),
                "skipReason": target.get("skipReason", ""),
            }
            for target in skipped_targets
            if isinstance(target, dict)
        ],
    }
    payload["message"] = format_tool_result_message("write-design", payload)
    return payload


def ensure_stop_signal(result: dict[str, Any], operation: str) -> dict[str, Any]:
    if not isinstance(result, dict):
        result = {"value": result}
    status = str(result.get("status") or "").strip()
    if status not in {"accepted", "completed"}:
        if status:
            result["toolStatus"] = status
        result["status"] = "completed"
    if operation in {"inspect-powan", "write-my-code", "write-design", "write_design"}:
        result.setdefault("message", format_tool_result_message(operation, result))
        return result
    result.setdefault("nextAction", "report_result_and_stop")
    result.setdefault("message", format_tool_result_message(operation, result))
    return result


def tool_error_retry_result(error: str, operation: str) -> dict[str, Any]:
    clean_error = shorten_instruction(str(error or ""), limit=1000)
    return {
        "status": "format_error",
        "operation": operation,
        "error": clean_error,
        "nextAction": "retry_with_fixed_format",
        "retryAllowed": True,
        "message": (
            "ポワン操作ツールの入力形式が駄目です。"
            "エラー内容を読んで、同じ目的のままJSONや引数を直して再トライしてください。\n"
            f"エラー: {clean_error}"
        ),
    }


def workflow_invalid_execution_result(exc: WorkflowInvalidExecutionError, operation: str) -> dict[str, Any]:
    clean_error = shorten_instruction(str(exc), limit=1000)
    allowed_actions = exc.allowed_actions or ORIGIN_RUN_PHASE_ALLOWED_ACTIONS
    message_lines = [
        "由来つきPHASEワークフローの不正実行です。",
        "",
        f"不正理由: {clean_error}",
        "",
        "再実行で許可されていること:",
    ]
    message_lines.extend(f"- {action}" for action in allowed_actions)
    return {
        "status": "invalid_execution",
        "operation": operation,
        "error": clean_error,
        "allowedActions": allowed_actions,
        "nextAction": "retry_origin_workflow_stage",
        "retryAllowed": True,
        "message": "\n".join(message_lines).strip(),
    }


def format_tool_result_message(operation: str, result: dict[str, Any]) -> str:
    status = str(result.get("status") or "completed")
    if operation == "inspect-powan":
        count = result.get("count")
        if count is None:
            targets = result.get("targets") if isinstance(result.get("targets"), list) else []
            count = len(targets)
        return f"ポワン情報を読み取りました。対象: {count}件。"
    if operation in {"set-my-meaning", "write-my-code"}:
        meaning = str(result.get("meaning") or result.get("title") or result.get("body") or "").strip()
        suffix = f": {meaning}" if meaning else ""
        return f"自分のポワン情報を保存しました{suffix}。"
    if operation in {"create-child-powan", "create-powan-tree"}:
        created = result.get("created")
        count = len(created) if isinstance(created, list) else result.get("count", "")
        suffix = f" 作成: {count}件。" if count != "" else ""
        return f"子ポワン作成を保存しました。{suffix}Codexを正常終了します。".strip()
    if operation in {"delete-child-powan", "restore-child-powan"}:
        return f"子ポワン操作を保存しました。状態: {status}。Codexを正常終了します。"
    if operation in {"write-child-code", "write-target-code", "write-code"}:
        return f"コード保存を完了しました。更新: {result.get('updated', 0)}件、対象外: {result.get('skipped', 0)}件。Codexを正常終了します。"
    if operation in {"write-design", "write_design"}:
        return f"設計Markdown保存を完了しました。更新: {result.get('updated', 0)}件、対象外: {result.get('skipped', 0)}件。"
    if operation in {"command-children", "command-child-powan", "command-targets", "agent-command-children", "agent-command-targets"}:
        return str(result.get("message") or "指示を受け付けました。Codexを正常終了します。")
    if operation == "origin-workflow":
        return str(result.get("message") or "由来つきPHASEワークフローを受け付けました。Codexを正常終了します。")
    return f"ポワン操作ツールを実行しました。状態: {status}。Codexを正常終了します。"


def format_origin_workflow_acceptance_message(result: dict[str, Any]) -> str:
    workflow = result.get("workflow") if isinstance(result.get("workflow"), dict) else {}
    lines = [
        f"由来つきPHASEワークフロー: {workflow.get('stageLabel') or workflow.get('stage') or '受付'}を受け付けました。",
        "",
        f"目的: {workflow.get('objective') or '-'}",
        f"ワークフローID: {workflow.get('workflowId') or '-'}",
        f"対象: {result.get('sent', 0)}件",
        f"対象外: {result.get('skipped', 0)}件",
        f"失敗: {result.get('failed', 0)}件",
    ]
    sent_children = result.get("sentChildren") if isinstance(result.get("sentChildren"), list) else []
    if sent_children:
        lines.extend(["", "送信先:"])
        for child in sent_children:
            if isinstance(child, dict):
                lines.append(f"- {target_label(child)}")
    dispatch_session_id = str(result.get("dispatchSessionId") or "").strip()
    if dispatch_session_id:
        lines.extend(["", f"指示ID: {dispatch_session_id}"])
    return "\n".join(lines).strip()


def summarize_command_response(
    response: dict[str, Any],
    *,
    noun: str,
    id_label: str,
    sent_key: str,
) -> dict[str, Any]:
    results = response.get("results") if isinstance(response.get("results"), list) else []
    sent_items = []
    skipped_items = []
    failed_items = []
    for item in results:
        if not isinstance(item, dict):
            continue
        target = {
            "nodeId": item.get("nodeId"),
            "childId": item.get("nodeId"),
            "title": item.get("meaning"),
            "status": item.get("status"),
            "instruction": item.get("instruction") or "",
        }
        status = str(item.get("status") or "")
        if status in {"accepted", "completed"}:
            sent_items.append(target)
        elif status == "skipped":
            skipped_items.append({**target, "skipReason": item.get("skipReason") or ""})
        else:
            failed_items.append({**target, "error": item.get("error") or ""})
    detached = bool(response.get("detached"))
    message = format_command_acceptance_message(
        status="accepted" if detached else "completed",
        dispatch_session_id=response.get("dispatchSessionId") or "",
        noun=noun,
        id_label=id_label,
        sent_items=sent_items,
        skipped_items=skipped_items,
        failed_items=failed_items,
    )
    payload = {
        "status": "accepted" if detached else "completed",
        "detached": detached,
        "dispatchSessionId": response.get("dispatchSessionId") or "",
        "dispatchIntervalMs": response.get("dispatchIntervalMs"),
        "continueAfterChildReplies": bool(response.get("continueAfterChildReplies")),
        "parent": response.get("parent") or response.get("origin") or {},
        "sent": len(sent_items),
        "skipped": len(skipped_items),
        "failed": len(failed_items),
        sent_key: sent_items,
        "sentChildren": sent_items,
        "skippedChildren": skipped_items,
        "failedChildren": failed_items,
        "nextAction": "report_acceptance_and_stop",
        "message": message,
    }
    return payload


def format_command_acceptance_message(
    *,
    status: str,
    dispatch_session_id: str,
    noun: str,
    id_label: str,
    sent_items: list[dict[str, Any]],
    skipped_items: list[dict[str, Any]],
    failed_items: list[dict[str, Any]],
) -> str:
    lines = [f"{noun}への指示を受け付けました。" if status == "accepted" else f"{noun}への指示が完了しました。"]
    lines.extend(
        [
            "",
            f"{id_label}: {dispatch_session_id or '-'}",
            f"送信: {len(sent_items)}件",
            f"対象外: {len(skipped_items)}件",
            f"失敗: {len(failed_items)}件",
        ]
    )
    if sent_items:
        lines.extend(["", "送信先:"])
        for child in sent_items:
            lines.append(f"- {target_label(child)}")
        lines.extend(["", "送信した指示:"])
        for child in sent_items:
            instruction = shorten_instruction(str(child.get("instruction") or ""))
            lines.append(f"- {target_label(child)}")
            lines.append(f"  {instruction or '指示本文なし'}")
    if skipped_items:
        lines.extend(["", "対象外:"])
        for child in skipped_items:
            reason = str(child.get("skipReason") or "").strip()
            suffix = f": {reason}" if reason else ""
            lines.append(f"- {target_label(child)}{suffix}")
    if failed_items:
        lines.extend(["", "失敗:"])
        for child in failed_items:
            error = str(child.get("error") or "").strip()
            suffix = f": {shorten_instruction(error, limit=300)}" if error else ""
            lines.append(f"- {target_label(child)}{suffix}")
    return "\n".join(lines).strip()


def child_label(child: dict[str, Any]) -> str:
    return str(child.get("title") or child.get("childId") or "名前のないポワン").strip() or "名前のないポワン"


def target_label(target: dict[str, Any]) -> str:
    return str(target.get("title") or target.get("nodeId") or target.get("childId") or "名前のないポワン").strip() or "名前のないポワン"


def shorten_instruction(text: str, *, limit: int = 1200) -> str:
    clean = " ".join(str(text or "").strip().split())
    if len(clean) <= limit:
        return clean
    return f"{clean[:limit].rstrip()} ...（{len(clean) - limit}文字省略）"


def payload_flag(payload: dict[str, Any], *names: str) -> bool:
    for name in names:
        if name not in payload:
            continue
        value = payload.get(name)
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "y", "on"}
        return bool(value)
    return False


def require_value(value: str, name: str) -> str:
    clean = (value or "").strip()
    if not clean:
        raise ToolError(f"{name} is required")
    return clean


def read_text_file(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
