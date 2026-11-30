from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_presets import agent_preset, agent_role_catalog, normalize_agent_role
from document_mode import document_uses_agent_mode


DEFAULT_CODE_LIMIT = 12000
POWAN_KIND_DEFAULT = "nerve"
SUMMARY_MESSAGE_PREFIX = "これまでの会話の要約:"
DEFAULT_RECENT_MESSAGE_LIMIT = 12
MESSAGE_TEXT_LIMIT = 4000
SUMMARY_TEXT_LIMIT = 12000
COMMAND_CHAIN_DISABLED = True


def powan_kind(node: dict[str, Any] | None) -> str:
    if not node:
        return ""
    value = str(node.get("powanKind") or "").strip()
    if value in {"organ", "臓器"}:
        return "organ"
    return POWAN_KIND_DEFAULT


def build_powan_context(
    *,
    project: str,
    document_name: str,
    document: dict[str, Any],
    node_id: str,
    conversation: dict[str, Any] | None = None,
    messages: list[dict[str, Any]] | None = None,
    materialized_files: dict[str, dict[str, Any]] | None = None,
    user_text: str | None = None,
    incoming_message: dict[str, Any] | None = None,
    code_limit: int = DEFAULT_CODE_LIMIT,
    include_meaning_tree: bool = False,
    include_direct_child_code: bool = False,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    nodes = valid_nodes(document)
    node = find_node(nodes, node_id)
    parent = find_node(nodes, node.get("parent")) if node else None
    children = direct_children(nodes, node_id)
    files_by_id = materialized_files or {}
    agent_mode = document_uses_agent_mode(document)
    context = {
        "globalDepth": global_depth(nodes, node_id),
        "powan": summarize_powan_for_prompt(node, code_limit=code_limit, files=files_by_id.get(str((node or {}).get("id") or ""))),
        "parent": summarize_powan_for_prompt(parent, code_limit=code_limit, files=files_by_id.get(str((parent or {}).get("id") or ""))),
        "children": [
            summarize_powan_for_prompt(
                child,
                code_limit=code_limit,
                files=files_by_id.get(str(child.get("id") or "")),
            )
            for child in children
        ],
        "incomingMessage": incoming_message or default_incoming_message(user_text or ""),
    }
    current_files = files_by_id.get(str(node_id or ""))
    if current_files:
        context["files"] = current_files
    conversation_summary = summarize_conversation_for_prompt(conversation)
    if conversation_summary:
        context["conversation"] = conversation_summary
    include_bootstrap_summary = not bool((conversation or {}).get("codexThreadId"))
    incoming_to = context["incomingMessage"].get("to") if isinstance(context["incomingMessage"].get("to"), dict) else {}
    incoming_message_id = incoming_to.get("messageId")
    prompt_messages = [
        message
        for message in (messages or [])
        if incoming_message_id is None or message.get("id") != incoming_message_id
    ]
    if not agent_mode:
        message_context = summarize_messages_for_prompt(prompt_messages, include_summary=include_bootstrap_summary)
        if message_context.get("conversationSummary"):
            handoff_summary = message_context["conversationSummary"]
            context["conversationSummary"] = handoff_summary
            context.setdefault("conversation", {})["summary"] = handoff_summary
            context["conversation"]["summaryPending"] = bool(message_context.get("conversationSummaryPending"))
        if message_context.get("recentMessages"):
            context["recentMessages"] = message_context["recentMessages"]
    origin_chain = incoming_origin_chain(incoming_message or {})
    if origin_chain:
        context["originChain"] = origin_chain
    if agent_mode:
        context["mode"] = "agent"
        context["agent"] = build_agent_identity(node)
    context["actions"] = build_action_context(
        node=node,
        children=children,
        origin_chain=origin_chain,
        incoming_message=context["incomingMessage"],
        code_write_mode=include_direct_child_code,
        agent_mode=agent_mode,
    )
    if include_meaning_tree:
        context["meaningTree"] = build_meaning_tree_text(document, node_id)
    if include_direct_child_code:
        context["codeWriteMode"] = True
        context["directChildCode"] = summarize_direct_child_code_for_prompt(children, code_limit=code_limit, materialized_files=files_by_id)
    clean_attachments = summarize_attachments_for_prompt(attachments or [])
    if clean_attachments:
        context["attachments"] = clean_attachments
    return context


def summarize_conversation_for_prompt(conversation: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(conversation, dict):
        return {}
    summary: dict[str, Any] = {}
    for key in ("id", "title", "codexThreadId", "active", "createdAt", "updatedAt"):
        value = conversation.get(key)
        if value not in (None, ""):
            summary[key] = value
    return summary


def summarize_messages_for_prompt(messages: list[dict[str, Any]], *, include_summary: bool = False) -> dict[str, Any]:
    clean_messages: list[dict[str, Any]] = []
    conversation_summary = ""
    conversation_summary_pending = False
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "").strip() or "unknown"
        text = str(message.get("text") or "").strip()
        if not text:
            continue
        if role == "system" and text.startswith(SUMMARY_MESSAGE_PREFIX):
            conversation_summary = text.replace(SUMMARY_MESSAGE_PREFIX, "", 1).strip()
            conversation_summary_pending = True
            continue
        if conversation_summary_pending and role == "assistant":
            conversation_summary_pending = False
        clean_messages.append(
            {
                "id": message.get("id"),
                "role": role,
                "text": limit_text(text, MESSAGE_TEXT_LIMIT),
                "createdAt": message.get("createdAt") or "",
            }
        )
    result: dict[str, Any] = {
        "recentMessages": clean_messages[-DEFAULT_RECENT_MESSAGE_LIMIT:],
    }
    if include_summary or conversation_summary_pending:
        result["conversationSummary"] = limit_text(conversation_summary, SUMMARY_TEXT_LIMIT)
        result["conversationSummaryPending"] = conversation_summary_pending
    return result


def default_incoming_message(text: str) -> dict[str, Any]:
    return {
        "kind": "operator_message",
        "source": "user",
        "from": {
            "kind": "operator",
            "id": None,
            "name": "ユーザー",
        },
        "body": text,
        "allowedAction": "may_command_children",
        "systemInstruction": "これはユーザーからポワンへの入力です。発話主体と実行範囲はincomingMessageを正として扱ってください。",
    }


def valid_nodes(document: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = document.get("nodes") or []
    return [node for node in nodes if isinstance(node, dict) and not is_archived(node)]


def is_archived(node: dict[str, Any] | None) -> bool:
    return bool(node and node.get("archived"))


def find_node(nodes: list[dict[str, Any]], node_id: str | None) -> dict[str, Any] | None:
    if not node_id:
        return None
    for node in nodes:
        if str(node.get("id")) == str(node_id):
            return node
    return None


def direct_children(nodes: list[dict[str, Any]], node_id: str | None) -> list[dict[str, Any]]:
    if not node_id:
        return []
    return [node for node in nodes if str(node.get("parent")) == str(node_id)]


def global_depth(nodes: list[dict[str, Any]], node_id: str | None) -> int:
    node = find_node(nodes, node_id)
    if not node:
        return 0
    node_by_id = {str(item.get("id")): item for item in nodes if item.get("id") is not None}
    depth = 0
    seen: set[str] = set()
    current = node
    while current.get("parent"):
        parent_id = str(current.get("parent"))
        if parent_id in seen:
            break
        parent = node_by_id.get(parent_id)
        if not parent:
            break
        seen.add(parent_id)
        depth += 1
        current = parent
    return depth


def summarize_powan(
    node: dict[str, Any] | None,
    *,
    code_limit: int = DEFAULT_CODE_LIMIT,
    include_visual: bool = True,
) -> dict[str, Any]:
    if not node:
        return {}
    code = str(node.get("code") or "")
    design = str(node.get("designMarkdown") or "")
    summary: dict[str, Any] = {
        "id": node.get("id"),
        "meaning": meaning_text(node),
        "title": node.get("title") or "",
        "body": node.get("body") or "",
        "powanKind": powan_kind(node),
        "codeLanguage": node.get("codeLanguage") or "auto",
        "hasCode": bool(code.strip()),
        "hasDesign": bool(design.strip()),
        "code": limit_text(code, code_limit),
        "parent": node.get("parent"),
        "children": list(node.get("children") or []),
    }
    if include_visual:
        summary["layout"] = deepcopy(node.get("layout") or {})
        summary["style"] = deepcopy(node.get("style") or {})
    if is_archived(node):
        summary["archived"] = True
        summary["archivedAt"] = node.get("archivedAt")
        summary["archivedParent"] = node.get("archivedParent")
    return summary


def summarize_powan_for_prompt(
    node: dict[str, Any] | None,
    *,
    code_limit: int = DEFAULT_CODE_LIMIT,
    files: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not node:
        return blank_prompt_powan()
    code = str(node.get("code") or "")
    design = str(node.get("designMarkdown") or "")
    payload = {
        "id": node.get("id"),
        "meaning": meaning_text(node),
        "title": node.get("title") or "",
        "body": node.get("body") or "",
        "powanKind": powan_kind(node),
        "codeLanguage": node.get("codeLanguage") or "",
        "hasCode": bool(code.strip()),
        "hasDesign": bool(design.strip()),
    }
    role = normalize_agent_role(node.get("role"))
    if role:
        payload["role"] = role
    permissions = node.get("permissions") if isinstance(node.get("permissions"), dict) else {}
    payload["permissions"] = {
        "canCreateAgents": bool(permissions.get("canCreateAgents", False)),
    }
    if files:
        payload["files"] = files
    return payload


def summarize_direct_child_code_for_prompt(
    children: list[dict[str, Any]],
    *,
    code_limit: int = DEFAULT_CODE_LIMIT,
    materialized_files: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    files_by_id = materialized_files or {}
    for child in children:
        code = str(child.get("code") or "")
        if not code.strip():
            continue
        item = {
            "meaning": meaning_text(child),
            "title": child.get("title") or "",
            "body": child.get("body") or "",
            "powanKind": powan_kind(child),
            "codeLanguage": child.get("codeLanguage") or "",
            "code": limit_text(code, code_limit),
        }
        files = files_by_id.get(str(child.get("id") or ""))
        if files:
            item["files"] = files
        items.append(item)
    return items


def incoming_origin_chain(incoming_message: dict[str, Any]) -> list[dict[str, Any]]:
    value = incoming_message.get("originChain") if isinstance(incoming_message, dict) else []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


TOOL_CMD = "python .agents/skills/abc-powan/scripts/abc_powan_tool.py"
AGENT_TOOL_CMD = "python .agents/skills/abc-agent/scripts/abc_agent_tool.py"


def child_agent_creation_decision(incoming_message: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(incoming_message, dict):
        return {
            "matched": False,
            "reason": "incoming_message_not_object",
            "allowedAction": "",
            "bodyType": type(incoming_message).__name__,
            "textPreview": "",
            "createWordMatched": False,
            "targetWordMatched": False,
    }
    body = incoming_message.get("body")
    allowed_action = str(incoming_message.get("allowedAction") or "")
    kind = str(incoming_message.get("kind") or "")
    source = str(incoming_message.get("source") or "")
    if allowed_action != "may_command_children":
        return {
            "matched": False,
            "reason": "allowed_action_not_commandable",
            "allowedAction": allowed_action,
            "kind": kind,
            "source": source,
            "bodyType": type(body).__name__,
            "textPreview": str(body if isinstance(body, str) else "")[:200],
            "createWordMatched": False,
            "targetWordMatched": False,
        }
    if kind != "operator_message" or source != "user":
        return {
            "matched": False,
            "reason": "not_operator_input",
            "allowedAction": allowed_action,
            "kind": kind,
            "source": source,
            "bodyType": type(body).__name__,
            "textPreview": str(body if isinstance(body, str) else "")[:200],
            "createWordMatched": False,
            "targetWordMatched": False,
        }
    text = str(body if isinstance(body, str) else "").strip().lower()
    return {
        "matched": True,
        "reason": "allowed_action_may_command_children",
        "allowedAction": allowed_action,
        "kind": kind,
        "source": source,
        "bodyType": type(body).__name__,
        "textPreview": text[:200],
        "createWordMatched": None,
        "targetWordMatched": None,
    }


def wants_child_agent_creation(incoming_message: dict[str, Any] | None) -> bool:
    return bool(child_agent_creation_decision(incoming_message).get("matched"))


OPERATION_CATALOG = [
    "set-meaning: 自分の意味を決める・直す",
    "write-code: 自分(target:self)や対象(targets)のコードを保存",
    "write-design: 設計Markdownを保存",
    "inspect-powan: 任意ポワンの意味・状態・コード・設計を調べる",
    "archive-child / restore-child: 子をしまう・戻す",
]

SCHEMA_HINT = f"{TOOL_CMD} <操作名> --schema で引数JSONの形を確認できる"


def action_template(purpose: str, operation: str, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "purpose": purpose,
        "command": f"{TOOL_CMD} {operation} --stdin-json",
        "json": body,
    }


def incoming_workflow_stage(incoming_message: dict[str, Any] | None) -> str:
    if not isinstance(incoming_message, dict):
        return ""
    body = incoming_message.get("body")
    if isinstance(body, dict) and body.get("task") == "origin-workflow":
        return str(body.get("stage") or "").strip()
    # 自動継続やparent-followupはbodyが平文のため、originWorkflow / allowedAction からも判定する
    workflow = incoming_message.get("originWorkflow")
    if isinstance(workflow, dict) and str(workflow.get("stage") or "").strip():
        return str(workflow.get("stage") or "").strip()
    allowed = str(incoming_message.get("allowedAction") or "")
    if allowed.startswith("origin_workflow_"):
        return allowed.removeprefix("origin_workflow_").replace("_", "-")
    return ""


def incoming_requires_judgement(incoming_message: dict[str, Any] | None) -> bool:
    if not isinstance(incoming_message, dict):
        return False
    if str(incoming_message.get("allowedAction") or "") == "must_judge_origin_report":
        return True
    return isinstance(incoming_message.get("requiredJudgement"), dict)


def powan_action_state(
    node: dict[str, Any] | None,
    children: list[dict[str, Any]],
    incoming_message: dict[str, Any] | None,
    code_write_mode: bool,
    agent_mode: bool = False,
) -> str:
    if isinstance(incoming_message, dict) and str(incoming_message.get("allowedAction") or "") == "read_only":
        return "read-only"
    if incoming_requires_judgement(incoming_message):
        return "judge"
    if COMMAND_CHAIN_DISABLED:
        if code_write_mode:
            return "write-own-code"
        if not node or not str(node.get("title") or node.get("body") or "").strip():
            return "unnamed"
        return "implement"
    stage = incoming_workflow_stage(incoming_message)
    if stage in {"assess", "request-plan"}:
        return "workflow-report"
    if stage == "run-phase":
        return "workflow-run-phase"
    if code_write_mode:
        return "write-own-code"
    if not node or not str(node.get("title") or node.get("body") or "").strip():
        return "unnamed"
    if agent_mode:
        if children:
            return "orchestrate"
        preset = agent_preset(node.get("role"))
        if (preset or {}).get("output") == "team":
            return "decompose"
        return "implement"
    if powan_kind(node) == "organ":
        return "implement"
    if not children:
        return "decompose"
    return "orchestrate"


def build_agent_identity(node: dict[str, Any] | None) -> dict[str, Any]:
    role = normalize_agent_role((node or {}).get("role"))
    preset = agent_preset(role)
    if preset:
        return {
            "role": role,
            "label": preset["label"],
            "mission": preset["mission"],
            "guide": preset["guide"],
        }
    return {
        "role": role,
        "label": "",
        "mission": "",
        "guide": "",
    }


def delegate_instruction_rows(children: list[dict[str, Any]], *, workflow: bool = False) -> list[dict[str, Any]]:
    rows = []
    for child in children:
        row: dict[str, Any] = {
            "childId": str(child.get("id") or ""),
            "title": str(child.get("title") or ""),
            "instruction": "",
            "skip": False,
        }
        if workflow:
            row["role"] = ""
            row["successCriteria"] = ""
        rows.append(row)
    return rows


def build_action_context(
    *,
    node: dict[str, Any] | None,
    children: list[dict[str, Any]],
    origin_chain: list[dict[str, Any]],
    incoming_message: dict[str, Any] | None,
    code_write_mode: bool,
    agent_mode: bool = False,
) -> dict[str, Any]:
    state = powan_action_state(node, children, incoming_message, code_write_mode, agent_mode)
    if agent_mode:
        permissions = node.get("permissions") if isinstance((node or {}).get("permissions"), dict) else {}
        can_create_agents = bool(permissions.get("canCreateAgents", False))
        actions = {
            "state": state,
            "guide": "",
            "templates": {},
            "otherOperations": {},
            "schemaHint": "",
            "commandChainDisabled": True,
            "agentToolsEmpty": True,
            "permissions": {"canCreateAgents": can_create_agents},
        }
        if wants_child_agent_creation(incoming_message) and can_create_agents:
            actions["templates"] = {
                "createChildAgent": {
                    "purpose": "現在のエージェントの直属の子を1つ以上作る。",
                    "command": f"{AGENT_TOOL_CMD} create-child-agent --stdin-json",
                    "json": {
                        "子一覧": [
                            {
                                "名前": "子エージェント名",
                                "任務": "任務・担当内容",
                                "役職": "planner / architect / research / dev / review / qa / docs / ops / pm",
                                "種類": "nerve / organ",
                            }
                        ],
                    },
                },
                "commandChildAgents": {
                    "purpose": "直属の子エージェントへ指示を送り、子の結果を親への報告として残す。コマンドは受付後すぐ終了する。",
                    "command": f"{AGENT_TOOL_CMD} command-child-agents --stdin-json",
                    "json": {
                        "子一覧": [
                            {
                                "子ID": "node-...",
                                "指示": "子に実行させる内容",
                                "期待する出力": "親へ戻してほしい結果の形",
                                "期限": "",
                                "優先度": "normal",
                            }
                        ],
                    },
                },
                "deleteChildAgents": {
                    "purpose": "直属の子エージェントを削除する。子孫がいる場合は子孫も削除を明示する。",
                    "command": f"{AGENT_TOOL_CMD} delete-child-agents --stdin-json",
                    "json": {
                        "子一覧": [
                            {
                                "子ID": "node-...",
                            }
                        ],
                        "子孫も削除": False,
                        "理由": "",
                    },
                },
                "stopChildAgents": {
                    "purpose": "直属の子エージェントの実行中作業を停止する。子一覧が空なら直属の子全員を止める。",
                    "command": f"{AGENT_TOOL_CMD} stop-child-agents --stdin-json",
                    "json": {
                        "子一覧": [
                            {
                                "子ID": "node-...",
                            }
                        ],
                        "全員": False,
                        "理由": "",
                    },
                },
            }
            actions["schemaHint"] = f"{AGENT_TOOL_CMD} <操作名> --schema"
            actions["agentToolsEmpty"] = False
            actions["roleCatalog"] = agent_role_catalog()
        elif wants_child_agent_creation(incoming_message):
            actions["guide"] = "このポワンには子ポワンを作成する権限がありません。自分で作成せず、ユーザーへ権限変更を依頼してください。"
        return actions
    preset = agent_preset((node or {}).get("role")) if agent_mode else None
    templates: dict[str, Any] = {}
    guide = ""

    if state == "read-only":
        guide = "確認と要約だけを行う。保存・委譲はしない。"
    elif state == "judge":
        guide = (
            "下流報告の判定だけを行う。incomingMessage の requiredJudgement を読み、指定されたJSONだけを本文として返す。"
            "報告の真偽が疑わしい時は inspect-powan で対象の実コード・状態を確認してから判定する。委譲・保存はしない。"
        )
        templates["inspect"] = action_template(
            "報告内容が事実か、対象ポワンの実コード・状態で裏取りする",
            "inspect-powan",
            {"includeSelf": False, "targets": [{"targetId": "報告元の子ID"}], "include": ["meaning", "status", "code_summary"]},
        )
    elif state == "workflow-report":
        guide = "調査・報告だけを行い、指定されたJSON形式で返答する。実装・保存・委譲は禁止。"
        templates["inspect"] = action_template(
            "自分や配下の意味・状態・コード・設計を調べる",
            "inspect-powan",
            {"includeSelf": True, "targets": [], "include": ["meaning", "status", "code_summary"]},
        )
    elif state == "workflow-run-phase":
        guide = "指定PHASEだけを実行する。自分の実装は write-code target=self。下流へ分担する時だけ delegate を使い、子ごとに role と successCriteria を分ける。"
        templates["writeCode"] = action_template(
            "自分のコードを保存する",
            "write-code",
            {"target": "self", "codeLanguage": "", "code": ""},
        )
        if children:
            templates["delegate"] = action_template(
                "このPHASEを下流へ分担する時だけ使う。1回だけ実行し、対象外の子は skip:true",
                "delegate",
                {
                    "mode": "run-phase",
                    "objective": "",
                    "phase": {"id": "", "title": "", "goal": ""},
                    "instructions": delegate_instruction_rows(children, workflow=True),
                    "originChain": origin_chain,
                },
            )
    elif state == "unnamed":
        if agent_mode:
            guide = "まだ担当が決まっていない。上位の指示と自分の役職（role）に沿って、担当（title / body）を決めて保存する。"
            templates["setMeaning"] = action_template(
                "自分の担当と役職を保存する",
                "set-meaning",
                {"title": "担当名", "body": "任務の説明", "role": "root|planner|architect|research|dev|review|qa|docs|ops|pm", "powanKind": "nerve|organ"},
            )
        else:
            guide = "まだ意味が決まっていない。ユーザーに浮かんだイメージを聞き、意味が決まったら保存する。"
            templates["setMeaning"] = action_template(
                "自分の意味を保存する",
                "set-meaning",
                {"title": "", "body": "", "powanKind": "nerve|organ"},
            )
    elif state == "write-own-code":
        guide = "directChildCode の直下コードを材料に、自分のコードを書いて保存する。"
        templates["writeCode"] = action_template(
            "自分のコードを保存する",
            "write-code",
            {"target": "self", "codeLanguage": "", "code": ""},
        )
    elif state == "implement":
        if agent_mode and (preset or {}).get("output") != "code":
            mission = (preset or {}).get("mission", "任務未定義")
            guide = f"あなたの任務: {mission} 成果は write-design で文書として保存し、事実だけを報告する。"
            templates["writeDesign"] = action_template(
                "自分の成果文書（計画・調査・レビュー所見など）を保存する",
                "write-design",
                {"includeSelf": True, "designMarkdown": ""},
            )
        elif agent_mode:
            mission = (preset or {}).get("mission", "割り当てられた範囲を実装する")
            guide = f"あなたの任務: {mission} コードは write-code target=self で保存し、動作確認した事実だけを報告する。"
            templates["writeCode"] = action_template(
                "自分のコードを保存する",
                "write-code",
                {"target": "self", "codeLanguage": "", "code": ""},
            )
        else:
            guide = "自分は臓器ポワン。300〜500行目安でコードを書いて保存する。まだ大きすぎるなら nerve へ変えて分解してよい。"
            templates["writeCode"] = action_template(
                "自分のコードを保存する",
                "write-code",
                {"target": "self", "codeLanguage": "", "code": ""},
            )
    elif state == "decompose":
        if agent_mode:
            guide = (
                "目的に必要な役職の部下エージェントを編成する。"
                "各部下に title（担当名）、body（任務）、role（roleCatalog から選択）を入れる。コードを書く部下（dev/ops）は powanKind を organ にする。"
            )
            templates["createTree"] = action_template(
                "部下エージェントをまとめて作る。深い組織は children の入れ子で",
                "create-tree",
                {"children": [{"title": "担当名", "body": "任務", "role": "dev", "powanKind": "organ", "children": []}]},
            )
        else:
            guide = "自分の意味を構成する子ポワンへ分解する。コードとして書ける粒度（300〜500行目安）は organ、まだ分けられる意味は nerve。"
            templates["createTree"] = action_template(
                "子ポワンをまとめて作る。深い階層は children の入れ子で",
                "create-tree",
                {"children": [{"title": "", "body": "", "powanKind": "nerve|organ", "children": []}]},
            )
    else:  # orchestrate
        if agent_mode:
            guide = (
                "部下を持つ上位エージェントとして、指示を部下へ渡して分業させる。"
                "軽い指示は mode=chat。作業を確実に進める時は mode を assess → plan → run-phase の順で使う（objective 必須、run-phase は phase と役割分担も）。"
                "部下が足りなければ create-tree で追加できる。"
            )
        else:
            guide = (
                "子ポワンを持つ神経ポワンとして、指示を子へ渡して分業させる。"
                "軽い指示は mode=chat。作業を確実に進める時は mode を assess → plan → run-phase の順で使う（objective 必須、run-phase は phase と役割分担も）。"
            )
        templates["delegate"] = action_template(
            "子へ指示を渡す。1回だけ実行し、対象外の子は skip:true。孫や別枝へは instructions の代わりに targets:[{targetId|title|path}]",
            "delegate",
            {
                "mode": "chat",
                "instruction": "",
                "instructions": delegate_instruction_rows(children),
                "originChain": origin_chain,
            },
        )

    actions: dict[str, Any] = {
        "state": state,
        "guide": guide,
        "templates": templates,
        "otherOperations": OPERATION_CATALOG,
        "schemaHint": SCHEMA_HINT,
    }
    if COMMAND_CHAIN_DISABLED:
        if agent_mode and "createTree" not in actions["templates"]:
            actions["templates"]["createTree"] = action_template(
                "子エージェントを作成する。作成だけを行い、子への実行指示はまだ出さない",
                "create-tree",
                {"children": [{"title": "担当名", "body": "任務の説明", "role": "dev", "powanKind": "organ", "children": []}]},
            )
        actions["commandChainDisabled"] = True
        actions["guide"] = (
            "子エージェントの作成はできる。子への委譲、assess/plan/run-phase はまだ使わず、"
            "実行指示は出さない。"
        )
        actions["templates"].pop("delegate", None)
    if agent_mode:
        actions["roleCatalog"] = agent_role_catalog()
    return actions


def build_meaning_tree_text(document: dict[str, Any], current_node_id: str | None) -> str:
    nodes = valid_nodes(document)
    if not nodes:
        return "（ポワンなし）"

    node_by_id: dict[str, dict[str, Any]] = {}
    for node in nodes:
        node_id = str(node.get("id") or "")
        if node_id:
            node_by_id[node_id] = node

    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        parent_id = str(node.get("parent") or "")
        if parent_id and parent_id in node_by_id and parent_id != node_id:
            children_by_parent.setdefault(parent_id, []).append(node)
        else:
            roots.append(node)

    lines: list[str] = []
    visited: set[str] = set()
    current_id = str(current_node_id or "")

    def walk(node: dict[str, Any], depth: int) -> None:
        node_id = str(node.get("id") or "")
        if node_id and node_id in visited:
            return
        if node_id:
            visited.add(node_id)
        marker = " ここがあなた！" if node_id and node_id == current_id else ""
        lines.append(f"{'  ' * depth}- {meaning_tree_label(node)}{marker}")
        for child in children_by_parent.get(node_id, []):
            walk(child, depth + 1)

    for root in roots:
        walk(root, 0)

    for node in nodes:
        node_id = str(node.get("id") or "")
        if node_id and node_id not in visited:
            walk(node, 0)

    return "\n".join(lines)


def meaning_tree_label(node: dict[str, Any]) -> str:
    label = str(node.get("title") or node.get("body") or "").strip()
    return label or "名前のないポワン"


def summarize_attachments_for_prompt(attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for attachment in attachments[:20]:
        if not isinstance(attachment, dict):
            continue
        summary: dict[str, Any] = {}
        for key in ("kind", "source", "name", "mime", "size", "path", "relativePath", "url", "host"):
            value = attachment.get(key)
            if value not in (None, ""):
                summary[key] = value
        summary["pathAvailable"] = bool(summary.get("path"))
        if summary:
            summaries.append(summary)
    return summaries


def blank_prompt_powan() -> dict[str, Any]:
    return {
        "meaning": "",
        "title": "",
        "body": "",
        "powanKind": "",
        "codeLanguage": "",
        "hasCode": False,
        "hasDesign": False,
    }


def meaning_text(node: dict[str, Any]) -> str:
    return str(node.get("body") or node.get("title") or "").strip()


def limit_text(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... truncated {len(text) - limit} chars ..."
