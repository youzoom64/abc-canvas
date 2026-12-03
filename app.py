from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import quote, unquote, urljoin
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from abc_discord_bridge import AbcDiscordBridge, normalize_discord_channel_id
from agent_presets import normalize_agent_role
from ai_api import AI_WRITE_LOCK, AiWorkspace, CreatePowanRequest, create_ai_router, normalize_powan_kind
from canvas_tabs import CanvasTabRegistry
from codex_bridge import CodexPowanBridge
from document_mode import (
    AGENT_MODE,
    LEGACY_POWAN_MODE,
    document_uses_agent_mode,
    normalize_document_mode,
    normalize_document_payload,
)
from managed_file_ops import ManagedFileOps
from powan_arrangement import SHARED_ARRANGEMENT_CORE, arrange_worlds
from powan_store import PowanStore
from rule_resolver import resolve_rules
from task_ledger import OPEN_TASK_STATUSES, TASK_STATUSES, TaskLedger
from work_directives_bridge import WorkDirectiveBridge
from model_selection import AvailableModels, unsupported_model
from world_archive import (
    archive_world,
    auto_archive_for_achievement,
    list_archives,
    performance_snapshot as world_archive_performance_snapshot,
    reevaluate_pending_archives,
    restore_world,
    show_archived,
)
from project_scaffold import (
    AGENTS_MD_LOCK_RELATIVE,
    agents_md_lock_status,
    agents_md_locked,
    ensure_project_scaffold,
    set_agents_md_lock,
)


APP_ROOT = Path(__file__).resolve().parent
STATIC_ROOT = APP_ROOT / "static"
DATA_ROOT = APP_ROOT / "data"
POWAN_WORK_ROOT = APP_ROOT / "powan_work"
CODEX_WORKSPACE_ROOT = APP_ROOT / ".codex_powan_workspaces"
AGENT_CODEX_WORKSPACE_ROOT = APP_ROOT / ".agent_codex_workspaces"
SETTING_ROOT = APP_ROOT / "setting"
DEFAULT_SOUND_ROOT = SETTING_ROOT / "sound"
SETTINGS_PATH = SETTING_ROOT / "settings.json"
SKIN_MANIFEST_URL_ENV = "ABC_CANVAS_SKIN_MANIFEST_URL"
DEFAULT_SKIN_MANIFEST_URL = os.environ.get(SKIN_MANIFEST_URL_ENV, "").strip()
SKIN_MANIFEST_TIMEOUT_SEC = 8
LOG_ROOT = Path(os.environ.get("ABC_CANVAS_LOG_ROOT") or (APP_ROOT / "logs"))
CLIENT_LOG_PATH = Path(os.environ.get("ABC_CANVAS_LOG_PATH") or (LOG_ROOT / "abc_canvas.log"))
RESTART_LOG_PATH = LOG_ROOT / "abc_canvas_restart.log"
START_SCRIPT_PATH = APP_ROOT / "start_abc_canvas.bat"
AGENT_PROCESS_WATCH_REGISTRY_PATH = Path(os.environ.get("ABC_PROCESS_WATCH_REGISTRY") or (DATA_ROOT / "process-watch.json"))
AGENT_PROCESS_WATCH_UPDATE_SCRIPT = Path(os.environ.get("ABC_PROCESS_WATCH_UPDATE_SCRIPT") or (APP_ROOT / "integrations" / "update-status.ps1"))
DEFAULT_FILE = "project.powan"
CODEX_WORKSPACE_SYNC_LOCK = threading.RLock()
SOUND_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}
INLINE_IMAGE_MAX_BYTES = 25 * 1024 * 1024
IMAGE_MIME_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
DEFAULT_CONVERSATION_SOUND_VOLUME = 0.55
DEFAULT_INPUT_SOUND_VOLUME = 0.55
DEFAULT_AUTO_SUMMARY_ENABLED = True
DEFAULT_AUTO_SUMMARY_TURNS = 50
MIN_AUTO_SUMMARY_TURNS = 2
MAX_AUTO_SUMMARY_TURNS = 500
DEFAULT_CODEX_SANDBOX = "workspace-write"
CODEX_SANDBOXES = {"read-only", "workspace-write", "danger-full-access"}
DEFAULT_CODEX_MODEL = ""
DEFAULT_CODEX_REASONING_EFFORT = "low"
CODEX_REASONING_EFFORTS = {"", "none", "minimal", "low", "medium", "high", "xhigh"}
CODEX_REASONING_EFFORT_ALIASES = {
    "very_high": "xhigh",
    "very-high": "xhigh",
}
DEFAULT_DISCORD_TOKEN_ENV = "DISCORD_BOT_TOKEN"
DEFAULT_DISCORD_MESSAGE_LIMIT = 1900
MANAGEMENT_API_PREFIX = "/api/management/v1"
DEFAULT_AGENT_PERMISSIONS = {
    "sandbox": "",
    "canCreateAgents": False,
    "canCommandAgents": True,
    "canManageAgents": True,
}
DEFAULT_ARRANGE_SPACING = 1.0
DEFAULT_ARRANGE_SIZE = 1.0
MIN_ARRANGE_SPACING = 0.3
MAX_ARRANGE_SPACING = 3.0
MIN_ARRANGE_SIZE = 0.3
MAX_ARRANGE_SIZE = 2.5
TITLE_FONT_FAMILIES = {
    "",
    "Dela Gothic One",
    "Hachi Maru Pop",
    "Klee One",
    "RocknRoll One",
    "New Tegomin",
    "Train One",
    "DotGothic16",
    "Reggae One",
    "Yuji Syuku",
    "Yuji Boku",
    "Mochiy Pop One",
    "Kaisei HarunoUmi",
    "Shippori Antique",
    "Stick",
    "Rampart One",
    "Zen Antique",
    "Mochiy Pop P One",
    "Zen Kurenaido",
    "Yusei Magic",
}
DEFAULT_TITLE_FONT_FAMILY = ""
DEFAULT_TITLE_FONT_SCALE = 1.0
MIN_TITLE_FONT_SCALE = 0.5
MAX_TITLE_FONT_SCALE = 2.0
DEFAULT_TITLE_OUTLINE_COLOR = "#ffffff"
DEFAULT_TITLE_OUTLINE_WIDTH = 1.5
MIN_TITLE_OUTLINE_WIDTH = 0.0
MAX_TITLE_OUTLINE_WIDTH = 6.0
DEFAULT_TITLE_SHADOW_COLOR = "#ffffff"
DEFAULT_TITLE_SHADOW_BLUR = 4.0
MIN_TITLE_SHADOW_BLUR = 0.0
MAX_TITLE_SHADOW_BLUR = 18.0
MIN_TITLE_SHADOW_OFFSET = -12.0
MAX_TITLE_SHADOW_OFFSET = 12.0
LOCAL_EVENT_SKINS = (
    {
        "name": "default-cloud",
        "label": "Default Cloud",
        "value": "default-cloud",
        "previewUrl": "",
        "description": "ローカルfallback: ABC Canvas標準の雲スキン",
    },
    {
        "name": "soft-bubble",
        "label": "Soft Bubble",
        "value": "soft-bubble",
        "previewUrl": "",
        "description": "ローカルfallback: 丸く柔らかいイベント表示用スキン",
    },
    {
        "name": "sharp-burst",
        "label": "Sharp Burst",
        "value": "sharp-burst",
        "previewUrl": "",
        "description": "ローカルfallback: 強調イベント向けのバースト系スキン",
    },
)
WORKSPACE_SIZE = 10000
WORKSPACE_ORIGIN_X = 5000
WORKSPACE_ORIGIN_Y = 5000
DEFAULT_NODE_WIDTH = 280
DEFAULT_NODE_HEIGHT = 160
CONSOLE_TEXT_PREVIEW_CHARS = 30
LOG_LEVEL_NAMES = ("trace", "debug", "info", "warn", "error", "fatal")
ORIGIN_CHAIN_SCHEMA = "powan_origin_chain.v1"
ORIGIN_JUDGEMENT_SCHEMA = "powan_origin_judgement.v1"
ORIGIN_JUDGEMENT_MAX_ATTEMPTS = 3
ORIGIN_WORKFLOW_SCHEMA = "powan_origin_workflow.v1"
ORIGIN_WORKFLOW_MAX_ATTEMPTS = 3
INSPECT_POWAN_INCLUDE_OPTIONS = {
    "meaning",
    "status",
    "code_summary",
    "code_full",
    "design_summary",
    "design_full",
    "all",
}
DEFAULT_CONSOLE_LOG_LEVELS = ("info", "warn", "error")
POWAN_WORK_EVENT_LIMIT = 500
POWAN_COLOR_PALETTE = [
    {"color": "#fff1b8", "accent": "#d8b500"},
    {"color": "#ffe1ef", "accent": "#ef6ea8"},
    {"color": "#dcf7ff", "accent": "#34a6cf"},
    {"color": "#e5f8c8", "accent": "#7db83f"},
    {"color": "#efe3ff", "accent": "#9b72df"},
    {"color": "#ffe7c7", "accent": "#ef9a3c"},
    {"color": "#dff7ec", "accent": "#42b883"},
    {"color": "#e2ecff", "accent": "#5f8fe8"},
]

POWAN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
CODEX_WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
AGENT_CODEX_WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
SETTING_ROOT.mkdir(parents=True, exist_ok=True)
DEFAULT_SOUND_ROOT.mkdir(parents=True, exist_ok=True)
LOG_ROOT.mkdir(parents=True, exist_ok=True)
FILE_OPS = ManagedFileOps()

POWAN_WORK_EVENTS: list[dict[str, Any]] = []
POWAN_WORK_EVENT_SEQUENCE = 0
POWAN_WORK_EVENT_LOCK = threading.Lock()
COMMAND_CHILDREN_ACTIVE_LOCK = threading.Lock()
COMMAND_CHILDREN_ACTIVE_KEYS: set[str] = set()
ORIGIN_GATE_RELEASED_LOCK = threading.Lock()
ORIGIN_GATE_RELEASED_KEYS: set[str] = set()
PENDING_CODEX_DRAIN_LOCK = threading.Lock()
PENDING_CODEX_DRAIN_KEYS: set[str] = set()
CONVERSATION_EVENT_SUBSCRIBERS_LOCK = threading.Lock()
CONVERSATION_EVENT_SUBSCRIBERS: set[queue.Queue[dict[str, Any]]] = set()
LEGACY_CONVERSATION_EVENT_SUBSCRIBERS: set[queue.Queue[dict[str, Any]]] = set()
LEGACY_CONVERSATION_EVENT_STREAM_LIMIT = 2
APP_SETTINGS_LOCK = threading.RLock()
LOG_WRITE_LOCK = threading.Lock()


LOG_CONTENT_DESCRIPTOR_KEYS = frozenset({"type", "length", "sha256"})
LOG_SAFE_IDENTITY_KEYS = frozenset(
    {
        "action",
        "level",
        "source",
        "clientSource",
        "serverTime",
        "clientTime",
        "project",
        "projectName",
        "file",
        "documentName",
        "appRoot",
        "workspace",
        "path",
        "model",
        "reason",
        "role",
        "terminalCandidate",
        "exceptionType",
    }
)
LOG_SAFE_TOKEN_SUFFIXES = (
    "id",
    "ids",
    "state",
    "status",
    "event",
    "type",
    "kind",
    "mode",
    "source",
    "version",
    "protocol",
    "candidate",
)
LOG_SAFE_CATEGORY_VALUES = {
    "consumer": frozenset({"projection", "report", "display"}),
    "pendingconsumers": frozenset({"projection", "report", "display"}),
    "dependency": frozenset({"projection", "report", "display"}),
    "displaypolicy": frozenset({"publish", "suppress"}),
    "terminaldisposition": frozenset({"candidate", "superseded", "committed"}),
    "consumerdisposition": frozenset(
        {
            "projected",
            "superseded_by_relinked_continuation",
            "interim_acceptance_intentionally_skipped",
            "final_report_persisted",
            "displayed",
        }
    ),
}
LOG_CONTENT_KEY_SUFFIXES = (
    "preview",
    "stdout",
    "stderr",
    "stack",
    "traceback",
    "prompt",
    "instruction",
    "body",
    "content",
    "output",
    "response",
    "request",
    "payload",
)
LOG_CONTENT_KEYS = frozenset(
    {
        "text",
        "message",
        "detail",
        "error",
        "exception",
        "raw",
        "code",
        "design",
    }
)


def _log_serialized_value(value: Any) -> tuple[str, bytes]:
    if isinstance(value, bytes):
        return "bytes", value
    if isinstance(value, str):
        return "str", value.encode("utf-8", errors="replace")
    try:
        serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        serialized = str(value)
    return type(value).__name__, serialized.encode("utf-8", errors="replace")


def _log_exception_type(value: Any) -> str:
    if isinstance(value, BaseException):
        return type(value).__name__
    if isinstance(value, dict):
        candidate = str(value.get("exceptionType") or value.get("name") or value.get("type") or "").strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,127}", candidate):
            return candidate
    text = str(value or "")
    match = re.search(r"(?:^|[\s:(])([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Timeout))(?=[:(\s]|$)", text)
    return str(match.group(1) or "") if match else ""


def log_content_descriptor(value: Any, *, include_exception_type: bool = False) -> dict[str, Any]:
    value_type, encoded = _log_serialized_value(value)
    descriptor: dict[str, Any] = {
        "type": value_type,
        "length": len(encoded.decode("utf-8", errors="replace")) if value_type != "bytes" else len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }
    if include_exception_type:
        exception_type = _log_exception_type(value)
        if exception_type:
            descriptor["exceptionType"] = exception_type
    return descriptor


def _is_log_content_descriptor(value: Any) -> bool:
    return isinstance(value, dict) and LOG_CONTENT_DESCRIPTOR_KEYS.issubset(value.keys()) and isinstance(value.get("sha256"), str)


def _normalized_log_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key or "").casefold())


def _is_log_content_key(key: Any) -> bool:
    normalized = _normalized_log_key(key)
    if normalized in LOG_CONTENT_KEYS:
        return True
    if "error" in normalized and not normalized.endswith(("type", "length", "sha256", "count", "state", "status")):
        return True
    return normalized.endswith(LOG_CONTENT_KEY_SUFFIXES)


def _is_safe_log_token(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.:@/\\-]{1,256}", value))


def _is_safe_log_string(key: Any, value: str, *, client_entry: bool) -> bool:
    raw_key = str(key or "")
    normalized = _normalized_log_key(raw_key)
    allowed_category_values = LOG_SAFE_CATEGORY_VALUES.get(normalized)
    if allowed_category_values is not None:
        return value in allowed_category_values
    if raw_key in {"action", "project", "projectName", "file", "documentName"}:
        return "\n" not in value and "\r" not in value and len(value) <= 512
    if raw_key in LOG_SAFE_IDENTITY_KEYS:
        return _is_safe_log_token(value)
    if normalized.endswith(LOG_SAFE_TOKEN_SUFFIXES):
        return _is_safe_log_token(value)
    if not client_entry and raw_key in {"command", "codexSandbox", "codexModel", "codexReasoningEffort"}:
        return _is_safe_log_token(value)
    return False


def sanitize_structured_log_value(
    value: Any,
    *,
    key: Any = "",
    client_entry: bool = False,
    depth: int = 0,
) -> Any:
    if _is_log_content_descriptor(value):
        return dict(value)
    if _is_log_content_key(key):
        return log_content_descriptor(value, include_exception_type=True)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if _is_safe_log_string(key, value, client_entry=client_entry) else log_content_descriptor(value)
    if isinstance(value, BaseException):
        return log_content_descriptor(value, include_exception_type=True)
    if depth >= 5:
        return log_content_descriptor(value)
    if isinstance(value, dict):
        return {
            str(item_key): sanitize_structured_log_value(
                item_value,
                key=item_key,
                client_entry=client_entry,
                depth=depth + 1,
            )
            for item_key, item_value in list(value.items())[:160]
        }
    if isinstance(value, (list, tuple, set)):
        return [
            sanitize_structured_log_value(item, key=key, client_entry=client_entry, depth=depth + 1)
            for item in list(value)[:160]
        ]
    return log_content_descriptor(value)


def sanitize_structured_log_entry(entry: dict[str, Any], *, client_entry: bool = False) -> dict[str, Any]:
    return {
        str(key): sanitize_structured_log_value(value, key=key, client_entry=client_entry)
        for key, value in list(entry.items())[:240]
    }


def write_log_entries(entries: list[dict[str, Any]]) -> int:
    if not entries:
        return 0
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    server_time = datetime.now().isoformat(timespec="milliseconds")
    safe_entries = [sanitize_structured_log_entry(entry) for entry in entries]
    lines = [
        json.dumps(
            {
                "serverTime": server_time,
                "entry": entry,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for entry in safe_entries
    ]
    CLIENT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_WRITE_LOCK:
        with CLIENT_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return len(lines)


def compact_console_text(value: Any, limit: int = CONSOLE_TEXT_PREVIEW_CHARS) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def console_preview_text(details: dict[str, Any] | None) -> str:
    if not details:
        return ""
    for key in ("textPreview", "instructionPreview", "error", "detail"):
        value = details.get(key)
        if value is not None and value != "":
            descriptor = value if _is_log_content_descriptor(value) else log_content_descriptor(
                value,
                include_exception_type=key in {"error", "detail"},
            )
            return f"{key}[length={descriptor['length']},sha256={descriptor['sha256'][:12]}]"
    return ""


def normalize_console_log_levels(value: Any) -> list[str]:
    if not isinstance(value, list):
        return list(DEFAULT_CONSOLE_LOG_LEVELS)
    values = {str(item).lower() for item in value}
    levels = [level for level in LOG_LEVEL_NAMES if level in values]
    return levels or list(DEFAULT_CONSOLE_LOG_LEVELS)


def current_console_log_levels() -> list[str]:
    if not SETTINGS_PATH.exists():
        return list(DEFAULT_CONSOLE_LOG_LEVELS)
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return list(DEFAULT_CONSOLE_LOG_LEVELS)
    return normalize_console_log_levels(data.get("consoleLogLevels"))


def should_print_server_event(level: str, details: dict[str, Any] | None) -> bool:
    return level.lower() in set(current_console_log_levels())


def print_server_event(level: str, action: str, details: dict[str, Any] | None) -> None:
    preview = console_preview_text(details)
    suffix = f' "{preview}"' if preview else ""
    print(f"{datetime.now().isoformat(timespec='seconds')} {level.upper()} {action}{suffix}", flush=True)


def log_server_event(level: str, action: str, details: dict[str, Any] | None = None) -> None:
    write_log_entries(
        [
            {
                "level": level,
                "action": action,
                "source": "server",
                "pid": os.getpid(),
                **(details or {}),
            }
        ]
    )
    if should_print_server_event(level, details):
        print_server_event(level, action, details)


log_server_event("info", "server-startup", {"appRoot": str(APP_ROOT)})


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: dict[str, Any]):
        response = await super().get_response(path, scope)
        if str(path or "").lower().endswith((".js", ".mjs")):
            response.headers["Content-Type"] = "application/javascript; charset=utf-8"
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


def no_cache_file(path: Path) -> FileResponse:
    return FileResponse(
        path,
        headers={
            "Cache-Control": "no-store, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


def conversation_sse_frame(payload: dict[str, Any]) -> str:
    return f"event: conversation-message\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


def publish_conversation_message(payload: dict[str, Any]) -> None:
    with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
        subscribers = list(CONVERSATION_EVENT_SUBSCRIBERS)
    for subscriber in subscribers:
        try:
            subscriber.put_nowait(payload)
        except queue.Full:
            try:
                subscriber.get_nowait()
            except queue.Empty:
                pass
            try:
                subscriber.put_nowait(payload)
            except queue.Full:
                pass


app = FastAPI(title="ABC Canvas")


@app.get("/api/launcher/status")
def launcher_status() -> dict[str, str]:
    return {"application": "ABC Canvas", "root": str(APP_ROOT)}
app.mount("/static", NoCacheStaticFiles(directory=STATIC_ROOT), name="static")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    log_server_event(
        "warn",
        "request-validation-error",
        {
            "method": request.method,
            "path": request.url.path,
            "errors": exc.errors(),
        },
    )
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


class AbcDocument(BaseModel):
    version: int = 1
    mode: str = AGENT_MODE
    canvas: dict[str, Any] = Field(default_factory=dict)
    nodes: list[dict[str, Any]] = Field(default_factory=list)


class ProjectCreateRequest(BaseModel):
    name: str


class LocalPathOpenRequest(BaseModel):
    path: str


class ProjectAgentsMdLockRequest(BaseModel):
    project: str
    locked: bool = True
    reason: str = ""


class ClientLogBatch(BaseModel):
    entries: list[dict[str, Any]] = Field(default_factory=list)


class ShutdownRequest(BaseModel):
    reason: str = "frontend"


class RestartRequest(BaseModel):
    reason: str = "frontend"
    visibleConsole: bool | None = None


class SoundFolderRequest(BaseModel):
    soundRoot: str


class ConversationSoundRequest(BaseModel):
    conversationSound: str = ""


class ConversationSoundVolumeRequest(BaseModel):
    conversationSoundVolume: float


class InputSoundRequest(BaseModel):
    inputSound: str = ""


class InputSoundVolumeRequest(BaseModel):
    inputSoundVolume: float


class ConversationAutoSummaryRequest(BaseModel):
    enabled: bool
    turns: int


class CodexSandboxRequest(BaseModel):
    codexSandbox: str


class CodexModelSettingsRequest(BaseModel):
    codexModel: str = ""
    codexReasoningEffort: str = ""


class ConversationModelPreferenceRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    nodeId: str
    model: str
    reasoningEffort: str = ""


class DiscordSettingsRequest(BaseModel):
    enabled: bool = False
    tokenEnv: str = DEFAULT_DISCORD_TOKEN_ENV
    channelId: str = ""
    project: str = ""
    file: str = DEFAULT_FILE
    targetNodeId: str = ""
    messageLimit: int = DEFAULT_DISCORD_MESSAGE_LIMIT
    ignoredThreadIds: list[str] = Field(default_factory=list)


class ArrangeSettingsRequest(BaseModel):
    arrangeSpacing: float
    arrangeSize: float
    arrangeResizeParents: bool = True
    arrangeRecursive: bool = True
    arrangeChildSpacing: float | None = None
    arrangeChildSize: float | None = None
    arrangeNestedChildSize: float | None = None
    arrangeWorldParentSpacing: float | None = None
    arrangeWorldParentSize: float | None = None
    nestedLayerScale: float | None = None


class ConsoleLogSettingsRequest(BaseModel):
    consoleLogLevels: list[str] = Field(default_factory=list)


class RestartVisibleConsoleSettingsRequest(BaseModel):
    restartVisibleConsole: bool = True


class DarkModeSettingsRequest(BaseModel):
    darkMode: bool = False


class TitleStyleSettingsRequest(BaseModel):
    titleFontFamily: str = DEFAULT_TITLE_FONT_FAMILY
    titleFontScale: float = DEFAULT_TITLE_FONT_SCALE
    titleOutlineEnabled: bool = False
    titleOutlineColor: str = DEFAULT_TITLE_OUTLINE_COLOR
    titleOutlineWidth: float = DEFAULT_TITLE_OUTLINE_WIDTH
    titleShadowEnabled: bool = True
    titleShadowColor: str = DEFAULT_TITLE_SHADOW_COLOR
    titleShadowBlur: float = DEFAULT_TITLE_SHADOW_BLUR
    titleShadowX: float = 0.0
    titleShadowY: float = 1.0


class ConversationMessageRequest(BaseModel):
    role: str = "user"
    text: str


class PowanCodexRequest(BaseModel):
    text: str
    includeMeaningTree: bool = False
    includeDirectChildCode: bool = False
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    conversationId: int | None = None


class ChildCommandRequest(BaseModel):
    title: str = ""
    body: str = ""
    childId: str | None = None
    instruction: str = ""
    skip: bool = False
    skipReason: str = ""
    status: str = ""


class CommandChildrenRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    instruction: str = ""
    instructions: list[ChildCommandRequest] = Field(default_factory=list)
    bulkHistoryId: str = ""
    includeMeaningTree: bool = False
    continueAfterChildReplies: bool = False
    autoContinueParent: bool = False
    originChain: list[dict[str, Any]] = Field(default_factory=list)
    workflow: dict[str, Any] = Field(default_factory=dict)


class AskParentRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    message: str = ""


class ReplyChildRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    childId: str = ""
    message: str = ""


class TargetCommandRequest(BaseModel):
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)
    instruction: str = ""
    skip: bool = False
    skipReason: str = ""
    status: str = ""


class CommandTargetsRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    instruction: str = ""
    targets: list[TargetCommandRequest] = Field(default_factory=list)
    includeMeaningTree: bool = False
    originChain: list[dict[str, Any]] = Field(default_factory=list)
    workflow: dict[str, Any] = Field(default_factory=dict)


class ChildAgentSpec(BaseModel):
    title: str = ""
    body: str = ""
    role: str = ""
    powanKind: str = ""
    codeLanguage: str = ""
    code: str = ""
    designMarkdown: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)


class CreateChildAgentRequest(ChildAgentSpec):
    project: str
    file: str = DEFAULT_FILE
    children: list[ChildAgentSpec] = Field(default_factory=list)


class ForkChildAgentRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    title: str = ""
    body: str = ""
    role: str = ""
    powanKind: str = ""
    codeLanguage: str = ""
    code: str = ""
    designMarkdown: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)


class ChildAgentTargetSpec(BaseModel):
    childId: str | None = None
    targetId: str | None = None
    nodeId: str | None = None
    title: str = ""
    body: str = ""


class DeleteChildAgentsRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    children: list[ChildAgentTargetSpec] = Field(default_factory=list)
    deleteDescendants: bool = False
    reason: str = ""


class StopChildAgentsRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    children: list[ChildAgentTargetSpec] = Field(default_factory=list)
    all: bool = False
    reason: str = ""


class RestoreConversationPowanRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    parentId: str | None = None


class InspectPowanTarget(BaseModel):
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)


class InspectPowanRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    includeSelf: bool = False
    targets: list[InspectPowanTarget] = Field(default_factory=list)
    include: list[str] = Field(default_factory=list)
    codePreviewChars: int = 2000
    designPreviewChars: int = 2000
    recentMessageLimit: int = 5


class WriteCodeTargetRequest(BaseModel):
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)
    code: str | None = None
    codeLanguage: str | None = None
    skip: bool = False
    skipReason: str = ""
    status: str = ""


class WriteCodeRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)
    code: str | None = None
    codeLanguage: str | None = None
    targets: list[WriteCodeTargetRequest] = Field(default_factory=list)


class WriteDesignTargetRequest(BaseModel):
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)
    self: bool = False
    designMarkdown: str | None = None
    skip: bool = False
    skipReason: str = ""
    status: str = ""


class WriteDesignRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    title: str = ""
    body: str = ""
    targetId: str | None = None
    childId: str | None = None
    nodeId: str | None = None
    path: list[str] = Field(default_factory=list)
    includeSelf: bool = False
    designMarkdown: str | None = None
    targets: list[WriteDesignTargetRequest] = Field(default_factory=list)


class BulkCommandHistoryMessage(BaseModel):
    role: str = "system"
    text: str = ""
    createdAt: str = ""


class BulkCommandHistoryRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    id: str
    targetIds: list[str] = Field(default_factory=list)
    targetNames: list[str] = Field(default_factory=list)
    messages: list[BulkCommandHistoryMessage] = Field(default_factory=list)
    createdAt: str = ""
    updatedAt: str = ""


class ManagementAgentSpec(BaseModel):
    title: str = ""
    body: str = ""
    role: str = ""
    parentId: str | None = None
    powanKind: str = "nerve"
    codeLanguage: str = ""
    code: str = ""
    designMarkdown: str = ""
    model: str = ""
    reasoningEffort: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)


class ManagementCreateAgentsRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    parentId: str | None = None
    agents: list[ManagementAgentSpec] = Field(default_factory=list)


class ManagementAgentPatch(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    title: str | None = None
    body: str | None = None
    role: str | None = None
    parentId: str | None = None
    powanKind: str | None = None
    codeLanguage: str | None = None
    code: str | None = None
    designMarkdown: str | None = None
    model: str | None = None
    reasoningEffort: str | None = None
    permissions: dict[str, Any] | None = None


class ManagementAgentMessageRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    text: str
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    conversationId: int | None = None
    includeMeaningTree: bool = False
    includeDirectChildCode: bool = False
    waitForReply: bool = True
    displayInCanvas: bool = True
    issuerThreadId: str = ""
    issuerKind: str = "codex"
    issuerLabel: str = "Codex管理API"
    parentTaskId: str | None = None
    targetPaths: list[str] = Field(default_factory=list)
    workType: str = ""
    changeType: str = ""
    ruleMode: str = "shadow"
    registerWorkDirective: bool = False
    workDirectiveMode: str = "shadow"
    completionCondition: str = ""


class ManagementForkAgentRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    sourceThreadId: str
    sourceLabel: str = "Codex"
    title: str = ""
    body: str = ""
    role: str = ""
    powanKind: str = "nerve"
    model: str = ""
    reasoningEffort: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)


class ManagementForkBatchItem(BaseModel):
    project: str = ""
    file: str = ""
    parentId: str | None = None
    sourceThreadId: str = ""
    sourceLabel: str = ""
    title: str = ""
    body: str = ""
    role: str = ""
    powanKind: str = "nerve"
    model: str = ""
    reasoningEffort: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)
    message: str = ""
    injectRoleLock: bool | None = None


class ManagementForkBatchRequest(BaseModel):
    project: str = ""
    file: str = DEFAULT_FILE
    parentId: str | None = None
    sourceThreadId: str = ""
    sourceLabel: str = "Codex"
    model: str = ""
    reasoningEffort: str = ""
    permissions: dict[str, Any] = Field(default_factory=dict)
    agents: list[ManagementForkBatchItem] = Field(default_factory=list)
    maxConcurrency: int = 4
    idempotencyKey: str = ""
    injectRoleLock: bool = True
    issuerThreadId: str = ""
    issuerKind: str = "codex"
    issuerLabel: str = "Codex管理API"
    startWaitSeconds: float = 1.5


class ManagementDeleteAgentRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    deleteDescendants: bool = False
    reason: str = ""


class ManagementArrangeWorldRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    parentId: str | None = None
    recursive: bool = True
    spacing: float | None = None
    worldSizeScale: float | None = None
    nestedSizeScale: float | None = None


class CanvasTabRegisterRequest(BaseModel):
    tabId: str
    project: str
    file: str = DEFAULT_FILE


class CanvasTabOpenRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    nodeId: str = ""
    conversationId: int | None = None


class ManagementSessionRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    action: str = "new"
    conversationId: int | None = None
    title: str = ""


class ManagementCancelRunRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    reason: str = "management api requested cancellation"


class ManagementReconcileRunRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE


class ManagementTaskDecisionRequest(BaseModel):
    reviewerLabel: str = "Codex管理API"
    reviewerThreadId: str = ""
    reason: str = ""


class ManagementTaskReturnRequest(ManagementTaskDecisionRequest):
    followupText: str = ""
    waitForReply: bool = False
    displayInCanvas: bool = True
    registerWorkDirective: bool = False
    workDirectiveMode: str = "shadow"
    completionCondition: str = ""


class ManagementTaskFollowupRequest(BaseModel):
    text: str
    reviewerLabel: str = "Codex管理API"
    reviewerThreadId: str = ""
    waitForReply: bool = False
    displayInCanvas: bool = True
    registerWorkDirective: bool = False
    workDirectiveMode: str = "shadow"
    completionCondition: str = ""


class ManagementTaskCancelRequest(BaseModel):
    reason: str = "task ledger requested cancellation"


class ManagementTaskUserAchievementRequest(BaseModel):
    achieved: bool
    actorLabel: str = "Canvasユーザー"
    actorThreadId: str = ""


class ManagementTaskArchiveRequest(BaseModel):
    actorLabel: str = "Canvasユーザー"
    reason: str = ""


class ManagementTaskArchiveSettingsRequest(BaseModel):
    delaySeconds: int = 24 * 60 * 60
    actorLabel: str = "Canvasユーザー"


class ManagementRuleResolveRequest(BaseModel):
    targetPaths: list[str] = Field(default_factory=list)
    workType: str = ""
    changeType: str = ""
    mode: str = "shadow"


class ManagementRuleEvidenceRequest(BaseModel):
    checkId: str
    status: str = "passed"
    note: str = ""
    artifacts: list[str] = Field(default_factory=list)


class ManagementWorldArchiveRequest(BaseModel):
    project: str
    file: str = DEFAULT_FILE
    actorLabel: str = "Canvasユーザー"
    reason: str = ""


class ManagementReportReadRequest(BaseModel):
    readerLabel: str = "Codex"
    readerThreadId: str = ""


class ManagementReportBulkReadRequest(ManagementReportReadRequest):
    taskIds: list[str] = Field(default_factory=list)


class ManagementReportUserReadRequest(BaseModel):
    readerLabel: str = "Canvasユーザー"
    userId: str = "local-user"


class ManagementReportBulkUserReadRequest(ManagementReportUserReadRequest):
    taskIds: list[str] = Field(default_factory=list)


class ManagementReportCollectRequest(ManagementReportReadRequest):
    issuerThreadId: str
    project: str = ""
    status: str = "all"
    limit: int = 500


class DiscordBindingRequest(BaseModel):
    channelId: str
    threadId: str = ""
    userId: str = ""
    project: str
    file: str = DEFAULT_FILE
    agentId: str
    enabled: bool = True


def base_model_payload(model: BaseModel) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json")
    return model.dict()


def record_api_action_safely(
    *,
    project: str,
    file: str,
    node_id: str | None,
    action: str,
    status: str,
    request_payload: dict[str, Any] | list[Any] | None = None,
    response_payload: dict[str, Any] | list[Any] | None = None,
    error_text: str = "",
) -> None:
    try:
        STORE.record_api_action(
            project,
            file,
            node_id,
            action,
            status,
            request_payload=request_payload,
            response_payload=response_payload,
            error_text=error_text,
        )
    except Exception as exc:
        log_server_event(
            "error",
            "powan-api-action-log-failed",
            {
                "project": project,
                "file": file,
                "nodeId": node_id,
                "action": action,
                "status": status,
                "error": repr(exc),
                "request": request_payload or {},
                "response": response_payload or {},
            },
        )


def conversation_attachment_lines(attachments: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for attachment in attachments[:20]:
        if not isinstance(attachment, dict):
            continue
        kind = str(attachment.get("kind") or "file")
        name = str(attachment.get("name") or attachment.get("host") or attachment.get("url") or "attachment")
        path = str(attachment.get("path") or "")
        url = str(attachment.get("url") or "")
        if path:
            lines.append(f"- {kind}: {name}\n  path: {path}")
        elif url:
            lines.append(f"- {kind}: {name}\n  url: {url}")
        else:
            lines.append(f"- {kind}: {name}\n  path: （ブラウザから取得できない）")
    return lines


def conversation_record_text(text: str, attachments: list[dict[str, Any]]) -> str:
    parts = []
    clean_text = text.strip()
    if clean_text:
        parts.append(clean_text)
    attachment_lines = conversation_attachment_lines(attachments)
    if attachment_lines:
        parts.append("添付:\n" + "\n".join(attachment_lines))
    return "\n\n".join(parts) or "添付を渡す"


def windows_process_summary(pid: int) -> dict[str, Any] | None:
    if os.name != "nt":
        return None
    script = (
        f"$p = Get-CimInstance Win32_Process -Filter \"ProcessId = {pid}\"; "
        "if ($p) { "
        "[pscustomobject]@{ProcessId=$p.ProcessId;ParentProcessId=$p.ParentProcessId;Name=$p.Name;CommandLine=$p.CommandLine} | ConvertTo-Json -Compress "
        "}"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


def should_shutdown_parent(pid: int) -> bool:
    info = windows_process_summary(pid)
    if not info:
        return False
    name = str(info.get("Name") or "").lower()
    command = str(info.get("CommandLine") or "").lower()
    return "python" in name and "uvicorn" in command and "app:app" in command and ("7891" in command or "abc_canvas" in command)


def should_shutdown_batch_shell(pid: int) -> bool:
    info = windows_process_summary(pid)
    if not info:
        return False
    name = str(info.get("Name") or "").lower()
    command = str(info.get("CommandLine") or "").lower()
    return name == "cmd.exe" and "start_abc_canvas.bat" in command


def shutdown_target_pids() -> list[int]:
    pids = [os.getpid()]
    parent_pid = os.getppid()
    if parent_pid and parent_pid not in pids and should_shutdown_parent(parent_pid):
        pids.append(parent_pid)
        parent_info = windows_process_summary(parent_pid) or {}
        grandparent_pid = int(parent_info.get("ParentProcessId") or 0)
        if grandparent_pid and grandparent_pid not in pids and should_shutdown_batch_shell(grandparent_pid):
            pids.append(grandparent_pid)
    return pids


def shutdown_later(pids: list[int]) -> None:
    time.sleep(0.35)
    log_server_event("info", "shutdown-execute", {"targetPids": pids})
    managed_server = getattr(app.state, "launcher_server", None)
    if managed_server is not None:
        managed_server.should_exit = True
        return
    if os.name == "nt":
        args = ["taskkill"]
        for pid in pids:
            args.extend(["/PID", str(pid)])
        args.extend(["/T", "/F"])
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    os._exit(0)


def restart_helper_code() -> str:
    return r"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

app_root = Path(os.environ["ABC_CANVAS_RESTART_ROOT"])
python_exe = os.environ.get("ABC_CANVAS_RESTART_PYTHON") or sys.executable
log_path = os.environ.get("ABC_CANVAS_RESTART_LOG")
start_script = Path(os.environ.get("ABC_CANVAS_RESTART_START_SCRIPT") or "")
visible_console = os.environ.get("ABC_CANVAS_RESTART_VISIBLE_CONSOLE") == "1"


def helper_log(action, **details):
    if not log_path:
        return
    entry = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "action": action,
        **details,
    }
    try:
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


try:
    helper_log("restart-helper-start", appRoot=str(app_root), python=python_exe, visibleConsole=visible_console)
    deadline = time.time() + 12
    port_busy = True
    while time.time() < deadline:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.2)
        try:
            port_busy = sock.connect_ex(("127.0.0.1", 7891)) == 0
        finally:
            sock.close()
        if not port_busy:
            helper_log("restart-helper-port-free")
            break
        time.sleep(0.25)
    if port_busy:
        helper_log("restart-helper-port-wait-timeout")
    time.sleep(0.25)
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if visible_console and os.name == "nt" and start_script.exists():
        process = subprocess.Popen(
            [str(start_script)],
            cwd=str(app_root),
            env=env,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
        helper_log("restart-helper-visible-cmd-started", pid=process.pid, startScript=str(start_script))
    else:
        flags = 0
        if os.name == "nt":
            flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
            )
        process = subprocess.Popen(
            [python_exe, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "7891", "--no-access-log"],
            cwd=str(app_root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        helper_log("restart-helper-hidden-uvicorn-started", pid=process.pid)
except Exception as exc:
    helper_log("restart-helper-error", error=repr(exc))
    raise
"""


def launch_restart_helper(visible_console: bool = False) -> int | None:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["ABC_CANVAS_RESTART_ROOT"] = str(APP_ROOT)
    env["ABC_CANVAS_RESTART_PYTHON"] = sys.executable
    env["ABC_CANVAS_RESTART_LOG"] = str(RESTART_LOG_PATH)
    env["ABC_CANVAS_RESTART_START_SCRIPT"] = str(START_SCRIPT_PATH)
    env["ABC_CANVAS_RESTART_VISIBLE_CONSOLE"] = "1" if visible_console else "0"
    flags = 0
    if os.name == "nt":
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    log_server_event(
        "info",
        "restart-helper-launch",
        {
            "python": sys.executable,
            "appRoot": str(APP_ROOT),
            "restartLog": str(RESTART_LOG_PATH),
            "visibleConsole": bool(visible_console),
            "startScript": str(START_SCRIPT_PATH),
        },
    )
    try:
        process = subprocess.Popen(
            [sys.executable, "-c", restart_helper_code()],
            cwd=str(APP_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
    except OSError as exc:
        log_server_event(
            "error",
            "restart-helper-launch-failed",
            {"error": str(exc), "restartLog": str(RESTART_LOG_PATH), "visibleConsole": bool(visible_console)},
        )
        return None
    log_server_event(
        "info",
        "restart-helper-launched",
        {"helperPid": process.pid, "restartLog": str(RESTART_LOG_PATH), "visibleConsole": bool(visible_console)},
    )
    return process.pid


def kill_pids_later(pids: list[int], *, tree: bool) -> None:
    time.sleep(0.35)
    if os.name == "nt":
        args = ["taskkill"]
        for pid in pids:
            args.extend(["/PID", str(pid)])
        if tree:
            args.append("/T")
        args.append("/F")
        log_server_event("info", "restart-kill-targets", {"targetPids": pids, "tree": tree})
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    os._exit(0)


def restart_later(pids: list[int], visible_console: bool = False) -> None:
    helper_pid = launch_restart_helper(visible_console=visible_console)
    if helper_pid is None:
        log_server_event(
            "error",
            "restart-aborted",
            {"reason": "helper launch failed", "targetPids": pids, "visibleConsole": bool(visible_console)},
        )
        return
    log_server_event(
        "info",
        "restart-kill-old-server",
        {"helperPid": helper_pid, "targetPids": pids, "visibleConsole": bool(visible_console)},
    )
    kill_pids_later(pids, tree=False)


def safe_project_name(name: str) -> str:
    candidate = name.strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="Project name is required")
    if Path(candidate).name != candidate or any(part in candidate for part in ("/", "\\")):
        raise HTTPException(status_code=400, detail="Invalid project name")
    invalid_chars = set('<>:"|?*')
    if any(char in invalid_chars or ord(char) < 32 for char in candidate):
        raise HTTPException(status_code=400, detail="Invalid project name")
    if candidate in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid project name")
    return candidate


def safe_powan_name(name: str) -> str:
    safe_name = Path(name).name
    if not safe_name.endswith(".powan"):
        safe_name += ".powan"
    if safe_name in {".powan", "..powan"}:
        raise HTTPException(status_code=400, detail="Invalid powan file name")
    return safe_name


def project_root(name: str) -> Path:
    safe_name = safe_project_name(name)
    path = (POWAN_WORK_ROOT / safe_name).resolve()
    if POWAN_WORK_ROOT.resolve() not in path.parents and path != POWAN_WORK_ROOT.resolve():
        raise HTTPException(status_code=400, detail="Invalid project path")
    return path


def powan_path(project: str, name: str = DEFAULT_FILE) -> Path:
    root = project_root(project)
    path = (root / safe_powan_name(name)).resolve()
    if root not in path.parents and path != root:
        raise HTTPException(status_code=400, detail="Invalid file path")
    return path


def safe_attachment_stem(name: str) -> str:
    stem = Path(name or "clipboard").stem.strip() or "clipboard"
    invalid_chars = set('<>:"/\\|?*')
    cleaned = "".join("_" if char in invalid_chars or ord(char) < 32 else char for char in stem)
    cleaned = " ".join(cleaned.split()).strip(" .")
    return (cleaned or "clipboard")[:80]


def split_image_data_url(data_url: str) -> tuple[str, bytes]:
    header, separator, encoded = data_url.partition(",")
    if not separator or not header.lower().startswith("data:image/") or ";base64" not in header.lower():
        raise HTTPException(status_code=400, detail="Invalid image data")
    mime = header[5:].split(";", 1)[0].lower()
    if mime not in IMAGE_MIME_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported image type")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid image data") from exc
    if len(raw) > INLINE_IMAGE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Image is too large")
    return mime, raw


def save_inline_image_attachment(project: str, attachment: dict[str, Any], data_url: str) -> dict[str, Any]:
    mime, raw = split_image_data_url(data_url)
    root = project_root(project).resolve()
    attachment_root = (root / "data" / "attachments").resolve()
    if root not in attachment_root.parents and attachment_root != root:
        raise HTTPException(status_code=400, detail="Invalid attachment path")
    attachment_root.mkdir(parents=True, exist_ok=True)
    stem = safe_attachment_stem(str(attachment.get("name") or "clipboard"))
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{timestamp}_{uuid4().hex[:10]}_{stem}{IMAGE_MIME_EXTENSIONS[mime]}"
    path = (attachment_root / filename).resolve()
    if attachment_root not in path.parents:
        raise HTTPException(status_code=400, detail="Invalid attachment path")
    path.write_bytes(raw)
    relative_path = path.relative_to(root).as_posix()
    next_attachment = dict(attachment)
    next_attachment.pop("imageDataUrl", None)
    next_attachment.update(
        {
            "kind": "image",
            "source": str(next_attachment.get("source") or "clipboard"),
            "name": str(next_attachment.get("name") or filename),
            "mime": mime,
            "size": len(raw),
            "path": str(path),
            "relativePath": relative_path,
            "pathAvailable": True,
        }
    )
    log_server_event(
        "info",
        "conversation-inline-image-saved",
        {
            "project": safe_project_name(project),
            "name": next_attachment["name"],
            "relativePath": relative_path,
            "size": len(raw),
        },
    )
    return next_attachment


def materialize_conversation_attachments(project: str, attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    materialized: list[dict[str, Any]] = []
    for attachment in attachments[:20]:
        if not isinstance(attachment, dict):
            continue
        next_attachment = dict(attachment)
        data_url = str(next_attachment.get("imageDataUrl") or "")
        if data_url:
            next_attachment = save_inline_image_attachment(project, next_attachment, data_url)
        else:
            next_attachment.pop("imageDataUrl", None)
        next_attachment["pathAvailable"] = bool(next_attachment.get("path"))
        materialized.append(next_attachment)
    return materialized


def safe_sound_name(name: str) -> str:
    safe_name = Path(name).name
    if safe_name != name or not safe_name:
        raise HTTPException(status_code=400, detail="Invalid sound file name")
    if Path(safe_name).suffix.lower() not in SOUND_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported sound file")
    return safe_name


def resolve_sound_root(value: str | None) -> Path:
    raw = str(value or "").strip()
    path = DEFAULT_SOUND_ROOT if not raw else Path(raw).expanduser()
    if not path.is_absolute():
        path = APP_ROOT / path
    return path.resolve()


def ensure_sound_root(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Sound folder cannot be created: {exc}") from exc
    if not path.is_dir():
        raise HTTPException(status_code=400, detail="Sound root is not a folder")
    return path


def clamp_sound_volume(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_CONVERSATION_SOUND_VOLUME
    return min(1.0, max(0.0, number))


def clamp_auto_summary_turns(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = DEFAULT_AUTO_SUMMARY_TURNS
    return min(MAX_AUTO_SUMMARY_TURNS, max(MIN_AUTO_SUMMARY_TURNS, number))


def clamp_arrange_spacing(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_ARRANGE_SPACING
    return min(MAX_ARRANGE_SPACING, max(MIN_ARRANGE_SPACING, number))


def clamp_arrange_size(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_ARRANGE_SIZE
    return min(MAX_ARRANGE_SIZE, max(MIN_ARRANGE_SIZE, number))


def clamp_nested_layer_scale(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.5
    return min(1.0, max(0.3, number))


def normalize_title_font_family(value: Any) -> str:
    clean = str(value or "").strip()
    return clean if clean in TITLE_FONT_FAMILIES else DEFAULT_TITLE_FONT_FAMILY


def normalize_hex_color(value: Any, fallback: str = "#ffffff") -> str:
    clean = str(value or "").strip().lower()
    if len(clean) == 7 and clean.startswith("#") and all(char in "0123456789abcdef" for char in clean[1:]):
        return clean
    return fallback


def clamp_title_font_scale(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_TITLE_FONT_SCALE
    return min(MAX_TITLE_FONT_SCALE, max(MIN_TITLE_FONT_SCALE, number))


def clamp_title_outline_width(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_TITLE_OUTLINE_WIDTH
    return min(MAX_TITLE_OUTLINE_WIDTH, max(MIN_TITLE_OUTLINE_WIDTH, number))


def clamp_title_shadow_blur(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_TITLE_SHADOW_BLUR
    return min(MAX_TITLE_SHADOW_BLUR, max(MIN_TITLE_SHADOW_BLUR, number))


def clamp_title_shadow_offset(value: Any, fallback: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    return min(MAX_TITLE_SHADOW_OFFSET, max(MIN_TITLE_SHADOW_OFFSET, number))


def normalize_codex_sandbox(value: Any) -> str:
    sandbox = str(value or "").strip()
    return sandbox if sandbox in CODEX_SANDBOXES else DEFAULT_CODEX_SANDBOX


def normalize_codex_model(value: Any) -> str:
    model = str(value or "").strip()
    return model[:120]


def normalize_codex_reasoning_effort(value: Any) -> str:
    effort = str(value or "").strip().lower()
    effort = CODEX_REASONING_EFFORT_ALIASES.get(effort, effort)
    return effort if effort in CODEX_REASONING_EFFORTS else DEFAULT_CODEX_REASONING_EFFORT


def normalize_agent_permissions(value: Any, *, strict: bool = False) -> dict[str, Any]:
    data = value if isinstance(value, dict) else {}
    sandbox = str(data.get("sandbox") or "").strip()
    if sandbox and sandbox not in CODEX_SANDBOXES:
        if strict:
            raise HTTPException(status_code=400, detail="permissions.sandbox is invalid")
        sandbox = ""
    return {
        "sandbox": sandbox,
        "canCreateAgents": bool(data.get("canCreateAgents", DEFAULT_AGENT_PERMISSIONS["canCreateAgents"])),
        "canCommandAgents": bool(data.get("canCommandAgents", True)),
        "canManageAgents": bool(data.get("canManageAgents", True)),
    }


def agent_permission_enabled(node: dict[str, Any], permission: str) -> bool:
    permissions = normalize_agent_permissions(node.get("permissions"))
    return bool(permissions.get(permission, True))


def require_agent_permission(node: dict[str, Any], permission: str) -> None:
    if not agent_permission_enabled(node, permission):
        if permission == "canCreateAgents":
            raise HTTPException(status_code=403, detail="このポワンには子ポワンを作成する権限がありません")
        raise HTTPException(status_code=403, detail=f"Agent permission denied: {permission}")


def normalize_discord_message_limit(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = DEFAULT_DISCORD_MESSAGE_LIMIT
    return min(2000, max(300, number))


def normalize_discord_settings(value: Any) -> dict[str, Any]:
    data = value if isinstance(value, dict) else {}
    project = str(data.get("project") or "").strip()
    file = str(data.get("file") or DEFAULT_FILE).strip() or DEFAULT_FILE
    if not file.endswith(".powan"):
        file = f"{file}.powan"
    return {
        "enabled": bool(data.get("enabled", False)),
        "tokenEnv": DEFAULT_DISCORD_TOKEN_ENV,
        "channelId": normalize_discord_channel_id(data.get("channelId") or ""),
        "project": project,
        "file": Path(file).name,
        "targetNodeId": str(data.get("targetNodeId") or "").strip(),
        "messageLimit": normalize_discord_message_limit(data.get("messageLimit")),
        "ignoredThreadIds": list(dict.fromkeys(
            thread_id
            for thread_id in (
                normalize_discord_channel_id(item)
                for item in (data.get("ignoredThreadIds") if isinstance(data.get("ignoredThreadIds"), list) else [])
            )
            if thread_id
        )),
    }


def discord_binding_selector_key(binding: dict[str, Any]) -> str:
    return "\n".join(
        [
            normalize_discord_channel_id(binding.get("channelId") or ""),
            normalize_discord_channel_id(binding.get("threadId") or ""),
            str(binding.get("userId") or "").strip(),
        ]
    )


def normalize_discord_binding(value: Any) -> dict[str, Any] | None:
    data = value if isinstance(value, dict) else {}
    channel_id = normalize_discord_channel_id(data.get("channelId") or "")
    if not channel_id:
        return None
    thread_id = normalize_discord_channel_id(data.get("threadId") or "")
    user_id = str(data.get("userId") or "").strip()
    project = str(data.get("project") or "").strip()
    file = Path(str(data.get("file") or DEFAULT_FILE).strip() or DEFAULT_FILE).name
    if not file.endswith(".powan"):
        file = f"{file}.powan"
    agent_id = str(data.get("agentId") or data.get("targetNodeId") or "").strip()
    selector_key = "\n".join([channel_id, thread_id, user_id])
    binding_id = str(data.get("id") or "").strip()
    if not binding_id:
        binding_id = f"binding-{hashlib.sha1(selector_key.encode('utf-8')).hexdigest()[:12]}"
    return {
        "id": binding_id,
        "channelId": channel_id,
        "threadId": thread_id,
        "userId": user_id,
        "project": project,
        "file": file,
        "agentId": agent_id,
        "enabled": bool(data.get("enabled", True)),
        "createdAt": str(data.get("createdAt") or ""),
        "updatedAt": str(data.get("updatedAt") or ""),
    }


def normalize_discord_bindings(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else []
    by_selector: dict[str, dict[str, Any]] = {}
    for item in items[:500]:
        binding = normalize_discord_binding(item)
        if binding is not None:
            by_selector[discord_binding_selector_key(binding)] = binding
    return list(by_selector.values())


def stable_for_signature(value: Any) -> Any:
    if isinstance(value, list):
        return [stable_for_signature(item) for item in value]
    if isinstance(value, dict):
        return {key: stable_for_signature(value[key]) for key in sorted(value)}
    return value


def document_signature(document: dict[str, Any]) -> str:
    stable_json = json.dumps(stable_for_signature(document), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(stable_json.encode("utf-8")).hexdigest()


def powershell_single_quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def pick_sound_folder_with_explorer(initial_path: Path) -> Path | None:
    if os.name != "nt":
        raise HTTPException(status_code=400, detail="Folder picker is only supported on Windows")
    script = f"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class ModernFolderPicker
{{
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    private static extern void SHCreateItemFromParsingName(
        [MarshalAs(UnmanagedType.LPWStr)] string pszPath,
        IntPtr pbc,
        ref Guid riid,
        [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);

    [ComImport]
    [Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")]
    private class FileOpenDialogRCW
    {{
    }}

    [ComImport]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    [Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
    private interface IShellItem
    {{
        void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
        void GetParent(out IShellItem ppsi);
        void GetDisplayName(SIGDN sigdnName, [MarshalAs(UnmanagedType.LPWStr)] out string ppszName);
        void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        void Compare(IShellItem psi, uint hint, out int piOrder);
    }}

    private enum SIGDN : uint
    {{
        FILESYSPATH = 0x80058000
    }}

    [Flags]
    private enum FOS : uint
    {{
        PICKFOLDERS = 0x20,
        FORCEFILESYSTEM = 0x40,
        NOCHANGEDIR = 0x8,
        PATHMUSTEXIST = 0x800
    }}

    [ComImport]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    [Guid("D57C7288-D4AD-4768-BE02-9D969532D960")]
    private interface IFileOpenDialog
    {{
        [PreserveSig]
        int Show(IntPtr parent);
        void SetFileTypes(uint cFileTypes, IntPtr rgFilterSpec);
        void SetFileTypeIndex(uint iFileType);
        void GetFileTypeIndex(out uint piFileType);
        void Advise(IntPtr pfde, out uint pdwCookie);
        void Unadvise(uint dwCookie);
        void SetOptions(FOS fos);
        void GetOptions(out FOS pfos);
        void SetDefaultFolder(IShellItem psi);
        void SetFolder(IShellItem psi);
        void GetFolder(out IShellItem ppsi);
        void GetCurrentSelection(out IShellItem ppsi);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string pszText);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
        void GetResult(out IShellItem ppsi);
        void AddPlace(IShellItem psi, uint fdap);
        void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string pszDefaultExtension);
        void Close(int hr);
        void SetClientGuid(ref Guid guid);
        void ClearClientData();
        void SetFilter(IntPtr pFilter);
        void GetResults(out IntPtr ppenum);
        void GetSelectedItems(out IntPtr ppsai);
    }}

    public static string Pick(string title, string initialPath)
    {{
        IFileOpenDialog dialog = (IFileOpenDialog)new FileOpenDialogRCW();
        FOS options;
        dialog.GetOptions(out options);
        dialog.SetOptions(options | FOS.PICKFOLDERS | FOS.FORCEFILESYSTEM | FOS.PATHMUSTEXIST | FOS.NOCHANGEDIR);
        dialog.SetTitle(title);
        dialog.SetOkButtonLabel("このフォルダを使う");
        if (!String.IsNullOrWhiteSpace(initialPath) && System.IO.Directory.Exists(initialPath))
        {{
            Guid shellItemGuid = new Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE");
            IShellItem folder;
            SHCreateItemFromParsingName(initialPath, IntPtr.Zero, ref shellItemGuid, out folder);
            dialog.SetFolder(folder);
        }}
        int hr = dialog.Show(IntPtr.Zero);
        const int errorCancelled = unchecked((int)0x800704C7);
        if (hr == errorCancelled)
        {{
            return "";
        }}
        if (hr != 0)
        {{
            Marshal.ThrowExceptionForHR(hr);
        }}
        IShellItem result;
        dialog.GetResult(out result);
        string path;
        result.GetDisplayName(SIGDN.FILESYSPATH, out path);
        return path ?? "";
    }}
}}
"@
[ModernFolderPicker]::Pick('ABC Canvas サウンドフォルダ', {powershell_single_quoted(str(initial_path))})
"""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=408, detail="Folder picker timed out") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Folder picker failed: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Folder picker failed").strip()
        raise HTTPException(status_code=500, detail=detail)
    selected = result.stdout.strip()
    if not selected:
        return None
    return Path(selected).resolve()


def load_app_settings() -> dict[str, Any]:
    data: dict[str, Any] = {}
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log_server_event("warn", "settings-load-failed", {"message": str(exc)})
            data = {}
    try:
        sound_root = ensure_sound_root(resolve_sound_root(str(data.get("soundRoot") or "")))
    except HTTPException:
        sound_root = ensure_sound_root(DEFAULT_SOUND_ROOT.resolve())
    return {
        "soundRoot": str(sound_root),
        "conversationSound": str(data.get("conversationSound") or ""),
        "conversationSoundVolume": clamp_sound_volume(data.get("conversationSoundVolume", DEFAULT_CONVERSATION_SOUND_VOLUME)),
        "inputSound": str(data.get("inputSound") or ""),
        "inputSoundVolume": clamp_sound_volume(data.get("inputSoundVolume", DEFAULT_INPUT_SOUND_VOLUME)),
        "autoSummaryEnabled": bool(data.get("autoSummaryEnabled", DEFAULT_AUTO_SUMMARY_ENABLED)),
        "autoSummaryTurns": clamp_auto_summary_turns(data.get("autoSummaryTurns", DEFAULT_AUTO_SUMMARY_TURNS)),
        "codexSandbox": normalize_codex_sandbox(data.get("codexSandbox", DEFAULT_CODEX_SANDBOX)),
        "codexModel": normalize_codex_model(data.get("codexModel", DEFAULT_CODEX_MODEL)),
        "conversationModelPreferences": data.get("conversationModelPreferences") if isinstance(data.get("conversationModelPreferences"), dict) else {},
        "codexReasoningEffort": normalize_codex_reasoning_effort(data.get("codexReasoningEffort", DEFAULT_CODEX_REASONING_EFFORT)),
        "discord": normalize_discord_settings(data.get("discord")),
        "discordBindings": normalize_discord_bindings(data.get("discordBindings")),
        "titleFontFamily": normalize_title_font_family(data.get("titleFontFamily", DEFAULT_TITLE_FONT_FAMILY)),
        "titleFontScale": clamp_title_font_scale(data.get("titleFontScale", DEFAULT_TITLE_FONT_SCALE)),
        "titleOutlineEnabled": bool(data.get("titleOutlineEnabled", False)),
        "titleOutlineColor": normalize_hex_color(data.get("titleOutlineColor", "#ffffff"), "#ffffff"),
        "titleOutlineWidth": clamp_title_outline_width(data.get("titleOutlineWidth", DEFAULT_TITLE_OUTLINE_WIDTH)),
        "titleShadowEnabled": bool(data.get("titleShadowEnabled", True)),
        "titleShadowColor": normalize_hex_color(data.get("titleShadowColor", "#ffffff"), "#ffffff"),
        "titleShadowBlur": clamp_title_shadow_blur(data.get("titleShadowBlur", DEFAULT_TITLE_SHADOW_BLUR)),
        "titleShadowX": clamp_title_shadow_offset(data.get("titleShadowX", 0.0), 0.0),
        "titleShadowY": clamp_title_shadow_offset(data.get("titleShadowY", 1.0), 1.0),
        "arrangeSpacing": clamp_arrange_spacing(data.get("arrangeSpacing", DEFAULT_ARRANGE_SPACING)),
        "arrangeSize": clamp_arrange_size(data.get("arrangeSize", DEFAULT_ARRANGE_SIZE)),
        "arrangeResizeParents": bool(data.get("arrangeResizeParents", True)),
        "arrangeRecursive": bool(data.get("arrangeRecursive", True)),
        "arrangeChildSpacing": clamp_arrange_spacing(data.get("arrangeChildSpacing", data.get("arrangeSpacing", DEFAULT_ARRANGE_SPACING))),
        "arrangeChildSize": clamp_arrange_size(data.get("arrangeChildSize", data.get("arrangeSize", DEFAULT_ARRANGE_SIZE))),
        "arrangeNestedChildSize": clamp_arrange_size(data.get("arrangeNestedChildSize", data.get("arrangeSize", DEFAULT_ARRANGE_SIZE))),
        "arrangeWorldParentSpacing": clamp_arrange_spacing(data.get("arrangeWorldParentSpacing", data.get("arrangeSpacing", DEFAULT_ARRANGE_SPACING))),
        "arrangeWorldParentSize": clamp_arrange_size(data.get("arrangeWorldParentSize", data.get("arrangeSize", DEFAULT_ARRANGE_SIZE))),
        "nestedLayerScale": clamp_nested_layer_scale(data.get("nestedLayerScale", 0.5)),
        "restartVisibleConsole": bool(data.get("restartVisibleConsole", True)),
        "darkMode": bool(data.get("darkMode", False)),
        "consoleLogLevels": normalize_console_log_levels(data.get("consoleLogLevels")),
    }


def save_app_settings(settings: dict[str, Any]) -> None:
    SETTING_ROOT.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def current_sound_root() -> Path:
    return ensure_sound_root(Path(load_app_settings()["soundRoot"]))


def list_sound_files(sound_root: Path) -> list[dict[str, str]]:
    return [
        {"name": path.name, "url": f"/api/settings/sounds/{path.name}"}
        for path in sorted(sound_root.iterdir(), key=lambda item: item.name.lower())
        if path.is_file() and path.suffix.lower() in SOUND_EXTENSIONS
    ]


def clean_event_skin_text(value: Any, fallback: str = "", limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    if len(text) > limit:
        return text[:limit].rstrip()
    return text


def fetch_event_skin_manifest(url: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "abc-canvas-event-skins/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=SKIN_MANIFEST_TIMEOUT_SEC) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            raw = response.read(1024 * 1024)
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc.reason or exc)) from exc
    try:
        return json.loads(raw.decode(charset, errors="replace"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid skin manifest JSON: {exc}") from exc


def event_skin_manifest_items(manifest: Any) -> list[Any]:
    if isinstance(manifest, list):
        return manifest
    if not isinstance(manifest, dict):
        return []
    for key in ("skins", "items", "entries"):
        value = manifest.get(key)
        if isinstance(value, list):
            return value
    return []


def normalize_event_skin_item(item: Any, index: int, base_url: str = "") -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    value = clean_event_skin_text(item.get("value") or item.get("id") or item.get("name"), limit=120)
    label = clean_event_skin_text(item.get("label") or item.get("title") or item.get("name") or value, limit=120)
    name = clean_event_skin_text(item.get("name") or item.get("id") or value or label, limit=120)
    if not value:
        value = name or f"skin-{index + 1}"
    if not name:
        name = value
    if not label:
        label = name
    preview_url = clean_event_skin_text(
        item.get("previewUrl") or item.get("preview_url") or item.get("preview") or item.get("image") or item.get("url"),
        limit=2000,
    )
    if preview_url and base_url and not preview_url.startswith(("data:", "http://", "https://")):
        preview_url = urljoin(base_url, preview_url)
    return {
        "name": name,
        "label": label,
        "previewUrl": preview_url,
        "value": value,
        "description": clean_event_skin_text(item.get("description") or item.get("summary"), limit=300),
    }


def normalize_event_skins(manifest: Any, base_url: str = "") -> list[dict[str, str]]:
    skins: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(event_skin_manifest_items(manifest)):
        skin = normalize_event_skin_item(item, index, base_url)
        if not skin:
            continue
        key = skin["value"]
        if key in seen:
            continue
        seen.add(key)
        skins.append(skin)
    return skins


def local_event_skins() -> list[dict[str, str]]:
    return [dict(item) for item in LOCAL_EVENT_SKINS]


def event_skin_payload() -> dict[str, Any]:
    source_url = DEFAULT_SKIN_MANIFEST_URL
    if not source_url:
        return {
            "ok": True,
            "source": "local-fallback",
            "sourceUrl": "",
            "sourceEnv": SKIN_MANIFEST_URL_ENV,
            "message": f"{SKIN_MANIFEST_URL_ENV} is not set; using local fallback skins.",
            "skins": local_event_skins(),
        }
    try:
        manifest = fetch_event_skin_manifest(source_url)
        skins = normalize_event_skins(manifest, source_url)
    except RuntimeError as exc:
        log_server_event("warn", "event-skin-manifest-fetch-failed", {"url": source_url, "message": str(exc)})
        return {
            "ok": False,
            "source": "manifest",
            "sourceUrl": source_url,
            "sourceEnv": SKIN_MANIFEST_URL_ENV,
            "message": str(exc),
            "skins": [],
        }
    return {
        "ok": True,
        "source": "manifest",
        "sourceUrl": source_url,
        "sourceEnv": SKIN_MANIFEST_URL_ENV,
        "message": "" if skins else "Skin manifest loaded, but no skins were found.",
        "skins": skins,
    }


def setting_payload() -> dict[str, Any]:
    settings = load_app_settings()
    sound_root = ensure_sound_root(Path(settings["soundRoot"]))
    sounds = list_sound_files(sound_root)
    if settings["conversationSound"] and not any(sound["name"] == settings["conversationSound"] for sound in sounds):
        settings["conversationSound"] = ""
        save_app_settings(settings)
    if settings["inputSound"] and not any(sound["name"] == settings["inputSound"] for sound in sounds):
        settings["inputSound"] = ""
        save_app_settings(settings)
    return {
        "soundRoot": settings["soundRoot"],
        "defaultSoundRoot": str(DEFAULT_SOUND_ROOT.resolve()),
        "conversationSound": settings["conversationSound"],
        "conversationSoundVolume": settings["conversationSoundVolume"],
        "inputSound": settings["inputSound"],
        "inputSoundVolume": settings["inputSoundVolume"],
        "autoSummaryEnabled": settings["autoSummaryEnabled"],
        "autoSummaryTurns": settings["autoSummaryTurns"],
        "codexSandbox": settings["codexSandbox"],
        "codexModel": settings["codexModel"],
        "codexReasoningEffort": settings["codexReasoningEffort"],
        "discord": settings["discord"],
        "discordBindings": settings["discordBindings"],
        "discordStatus": ABC_DISCORD_BRIDGE.status() if ABC_DISCORD_BRIDGE is not None else {},
        "titleFontFamily": settings["titleFontFamily"],
        "titleFontScale": settings["titleFontScale"],
        "titleOutlineEnabled": settings["titleOutlineEnabled"],
        "titleOutlineColor": settings["titleOutlineColor"],
        "titleOutlineWidth": settings["titleOutlineWidth"],
        "titleShadowEnabled": settings["titleShadowEnabled"],
        "titleShadowColor": settings["titleShadowColor"],
        "titleShadowBlur": settings["titleShadowBlur"],
        "titleShadowX": settings["titleShadowX"],
        "titleShadowY": settings["titleShadowY"],
        "arrangeSpacing": settings["arrangeSpacing"],
        "arrangeSize": settings["arrangeSize"],
        "arrangeResizeParents": settings["arrangeResizeParents"],
        "arrangeRecursive": settings["arrangeRecursive"],
        "arrangeChildSpacing": settings["arrangeChildSpacing"],
        "arrangeChildSize": settings["arrangeChildSize"],
        "arrangeNestedChildSize": settings["arrangeNestedChildSize"],
        "arrangeWorldParentSpacing": settings["arrangeWorldParentSpacing"],
        "arrangeWorldParentSize": settings["arrangeWorldParentSize"],
        "nestedLayerScale": settings["nestedLayerScale"],
        "restartVisibleConsole": settings["restartVisibleConsole"],
        "darkMode": settings["darkMode"],
        "consoleLogLevels": settings["consoleLogLevels"],
        "sounds": sounds,
    }


def random_powan_style() -> dict[str, Any]:
    pair = random.choice(POWAN_COLOR_PALETTE)
    return {
        "shape": "cloud",
        "color": pair["color"],
        "accent": pair["accent"],
        "glow": True,
        "blur": True,
        "motion": "soft",
    }


def default_powan_style() -> dict[str, Any]:
    return {
        "shape": "cloud",
        "color": "#ffffff",
        "accent": "#8ddcff",
        "glow": True,
        "blur": True,
        "motion": "soft",
    }


def blank_document(random_color: bool = False) -> dict[str, Any]:
    return {
        "version": 1,
        "mode": AGENT_MODE,
        "canvas": {
            "background": "#e8f8ff",
            "workspace": {
                "version": 1,
                "width": WORKSPACE_SIZE,
                "height": WORKSPACE_SIZE,
                "origin": {
                    "x": WORKSPACE_ORIGIN_X,
                    "y": WORKSPACE_ORIGIN_Y,
                },
            },
        },
        "nodes": [
            {
                "id": f"node-{uuid4().hex[:10]}",
                "title": "rootエージェント",
                "body": "",
                "role": "root",
                "code": "",
                "parent": None,
                "children": [],
                "permissions": dict(DEFAULT_AGENT_PERMISSIONS),
                "style": random_powan_style() if random_color else default_powan_style(),
                "layout": {
                    "x": WORKSPACE_ORIGIN_X - DEFAULT_NODE_WIDTH // 2,
                    "y": WORKSPACE_ORIGIN_Y - DEFAULT_NODE_HEIGHT // 2,
                    "width": DEFAULT_NODE_WIDTH,
                    "height": DEFAULT_NODE_HEIGHT,
                },
            }
        ],
    }


def ensure_project(project: str) -> Path:
    return STORE.ensure_project(project)


STORE = PowanStore(POWAN_WORK_ROOT, DEFAULT_FILE, blank_document, log_server_event)
CANVAS_TABS = CanvasTabRegistry()
STORE.on_conversation_message = publish_conversation_message
TASK_LEDGER = TaskLedger(DATA_ROOT / "task_ledger.db", log_server_event)
WORK_DIRECTIVES = WorkDirectiveBridge()
AGENT_FEATURES_ENABLED = True
CODEX_STARTUP_RESUME_ENABLED = False
if CODEX_STARTUP_RESUME_ENABLED:
    STORE.recover_interrupted_work(reason="server-startup")
CODEX_BRIDGE = CodexPowanBridge(log_server_event)
AVAILABLE_MODELS = AvailableModels(lambda: CODEX_BRIDGE.list_models(project_root=APP_ROOT))


def conversation_model_key(project: str, file: str, node_id: str) -> str:
    return json.dumps([STORE.safe_project_name(project), STORE.safe_powan_name(file), node_id], ensure_ascii=False)


@app.post("/api/codex/preferences")
def save_conversation_model_preference(request: ConversationModelPreferenceRequest) -> dict[str, str]:
    document_node(STORE.load_document(request.project, request.file), request.nodeId)
    model = AVAILABLE_MODELS.choose(request.model)
    effort = AVAILABLE_MODELS.reasoning(model, request.reasoningEffort)
    preference = {"model": model, "reasoningEffort": effort}
    key = conversation_model_key(request.project, request.file, request.nodeId)
    with APP_SETTINGS_LOCK:
        settings = load_app_settings()
        settings["conversationModelPreferences"][key] = preference
        save_app_settings(settings)
        if load_app_settings()["conversationModelPreferences"].get(key) != preference:
            raise HTTPException(status_code=500, detail="モデル・推論設定の保存結果を確認できません")
    return preference


@app.get("/api/codex/models")
def available_codex_models(requested: str = "", reasoningEffort: str = "", project: str = "", file: str = DEFAULT_FILE, nodeId: str = "") -> dict[str, Any]:
    try:
        models = AVAILABLE_MODELS.catalog()
        settings = load_app_settings()
        preference = settings["conversationModelPreferences"].get(conversation_model_key(project, file, nodeId), {}) if project and nodeId else {}
        configured = normalize_codex_model(preference.get("model") or requested or settings.get("codexModel"))
        selected = AVAILABLE_MODELS.choose(configured)
        if not requested and configured != selected:
            settings["codexModel"] = selected
            save_app_settings(settings)
        runs = STORE.list_agent_runs(project, file) if project and nodeId else []
        node_runs = [r for r in runs if r.get("powanId") == nodeId]
        last = next((r for r in node_runs if r.get("status") == "completed"), None)
        active = next((r for r in node_runs if r.get("status") in {"running", "starting"}), None)
        return {"models": models, "selectedModel": selected, "selectedReasoningEffort": AVAILABLE_MODELS.reasoning(selected, preference.get("reasoningEffort") or reasoningEffort or settings.get("codexReasoningEffort", "")), "configuredModel": configured,
                "autoChanged": configured != selected, "lastUsedModel": (last or {}).get("codexModel", ""),
                "runningModel": (active or {}).get("codexModel", ""),
                "runningReasoningEffort": (active or {}).get("codexReasoningEffort", ""),
                "lastReasoningEffort": (last or {}).get("codexReasoningEffort", "")}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"モデルを取得できません: {exc}") from exc
ABC_DISCORD_BRIDGE: AbcDiscordBridge | None = None


app.include_router(create_ai_router(STORE, DEFAULT_FILE, log_server_event, load_app_settings))


@app.get("/")
def index() -> FileResponse:
    return no_cache_file(STATIC_ROOT / "project.html")


@app.get("/canvas")
def canvas() -> FileResponse:
    return no_cache_file(STATIC_ROOT / "index.html")


@app.get("/settings")
def settings_page() -> FileResponse:
    return no_cache_file(STATIC_ROOT / "settings.html")


def existing_project_root(project: str) -> tuple[str, Path]:
    name = STORE.safe_project_name(project)
    root = STORE.project_root(name)
    if not root.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return name, root


@app.get("/api/projects")
def list_projects() -> dict[str, list[dict[str, Any]]]:
    projects = [
        {
            "name": path.name,
            "path": str(path),
            "agentsMdLocked": agents_md_locked(path),
        }
        for path in sorted(POWAN_WORK_ROOT.iterdir(), key=lambda item: item.name)
        if path.is_dir()
    ]
    return {"projects": projects}


@app.post("/api/projects")
def create_project(request: ProjectCreateRequest) -> dict[str, str]:
    name = STORE.safe_project_name(request.name)
    root = ensure_project(name)
    return {
        "name": name,
        "root": str(root),
        "file": DEFAULT_FILE,
    }


@app.get("/api/projects/agents-md-lock")
def get_project_agents_md_lock(project: str) -> dict[str, Any]:
    name, root = existing_project_root(project)
    return {
        "project": name,
        **agents_md_lock_status(root),
    }


@app.post("/api/projects/agents-md-lock")
def save_project_agents_md_lock(request: ProjectAgentsMdLockRequest) -> dict[str, Any]:
    name, root = existing_project_root(request.project)
    changed = set_agents_md_lock(root, bool(request.locked), request.reason, FILE_OPS)
    status = agents_md_lock_status(root)
    try:
        document_mode = STORE.document_mode(name, DEFAULT_FILE)
    except Exception:
        document_mode = AGENT_MODE
    workspace_root = codex_workspace_root(name, document_mode)
    if workspace_root.exists():
        changed.extend(sync_locked_agents_md_to_workspace(root, workspace_root, bool(status["locked"])))
    log_server_event(
        "info",
        "agents-md-lock-updated",
        {
            "project": name,
            "locked": bool(status["locked"]),
            "changed": [str(path) for path in changed],
        },
    )
    return {
        "project": name,
        **status,
        "changed": [str(path) for path in changed],
    }


@app.post("/api/projects/open")
def open_project_root(request: ProjectCreateRequest) -> dict[str, str]:
    name = STORE.safe_project_name(request.name)
    root = ensure_project(name)
    subprocess.Popen(["explorer", str(root)])
    return {
        "status": "opened",
        "name": name,
        "root": str(root),
    }


@app.get("/api/local-path/image")
def local_path_image(path: str) -> FileResponse:
    raw = str(path).strip().strip("\"'")
    image = Path(raw).expanduser()
    if not image.is_absolute() or raw.startswith(("\\\\", "//")):
        raise HTTPException(status_code=400, detail="An absolute local image path is required")
    if not image.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    types = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp", ".avif": "image/avif"}
    mime = types.get(image.suffix.lower())
    if not mime:
        raise HTTPException(status_code=415, detail="Unsupported image type")
    try:
        with image.open("rb") as source:
            header = source.read(32)
    except OSError as exc:
        raise HTTPException(status_code=403, detail="Cannot read image") from exc
    valid = {
        "image/png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": header.startswith(b"\xff\xd8\xff"),
        "image/gif": header.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": header.startswith(b"RIFF") and header[8:12] == b"WEBP",
        "image/bmp": header.startswith(b"BM"),
        "image/avif": header[4:8] == b"ftyp" and (b"avif" in header[8:] or b"avis" in header[8:]),
    }[mime]
    if not valid:
        raise HTTPException(status_code=415, detail="File is not a supported image")
    return FileResponse(image, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"})


@app.post("/api/local-path/open")
def open_local_path(request: LocalPathOpenRequest) -> dict[str, str]:
    raw_path = str(request.path or "").strip().strip("\"'")
    if not raw_path:
        raise HTTPException(status_code=400, detail="Path is required")
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        raise HTTPException(status_code=400, detail="Only absolute local paths can be opened")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Path does not exist: {raw_path}")
    try:
        if path.is_dir():
            subprocess.Popen(["explorer", str(path)])
            action = "open-directory"
        else:
            subprocess.Popen(f'explorer /select,"{path}"')
            action = "select-file"
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to open path: {exc}") from exc
    return {
        "status": "opened",
        "path": str(path),
        "kind": "directory" if path.is_dir() else "file",
        "action": action,
    }


@app.get("/api/files")
def list_files(project: str) -> dict[str, list[str]]:
    return {"files": STORE.list_documents(project)}


@app.get("/api/powan-git-history")
def list_powan_git_history(project: str, file: str = DEFAULT_FILE, limit: int = 50) -> dict[str, Any]:
    safe_project = STORE.safe_project_name(project)
    document_name = STORE.safe_powan_name(file)
    history_root = STORE.project_root(safe_project) / ".powan_history"
    snapshot_rel = (Path("documents") / f"{Path(document_name).stem}.semantic.json").as_posix()
    safe_limit = max(1, min(int(limit or 50), 200))
    if not (history_root / ".git").exists():
        return {
            "project": safe_project,
            "file": document_name,
            "historyExists": False,
            "commits": [],
        }
    result = subprocess.run(
        [
            "git",
            "log",
            f"--max-count={safe_limit}",
            "--date=iso-strict",
            "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%B%x1e",
            "--",
            snapshot_rel,
        ],
        cwd=history_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise HTTPException(status_code=500, detail=result.stderr.strip() or result.stdout.strip() or "git log failed")
    commits: list[dict[str, Any]] = []
    for raw_record in result.stdout.split("\x1e"):
        record = raw_record.strip()
        if not record:
            continue
        parts = record.split("\x1f", 4)
        if len(parts) < 5:
            continue
        sha, short_sha, author, date, message = parts
        clean_message = message.strip()
        subject = clean_message.splitlines()[0] if clean_message else short_sha
        commits.append(
            {
                "sha": sha,
                "shortSha": short_sha,
                "author": author,
                "date": date,
                "subject": subject,
                "message": clean_message,
            }
        )
    return {
        "project": safe_project,
        "file": document_name,
        "historyExists": True,
        "snapshot": snapshot_rel,
        "commits": commits,
    }


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return setting_payload()


@app.post("/api/settings/sound-folder")
def save_sound_folder(request: SoundFolderRequest) -> dict[str, Any]:
    settings = load_app_settings()
    sound_root = ensure_sound_root(resolve_sound_root(request.soundRoot))
    sounds = list_sound_files(sound_root)
    settings["soundRoot"] = str(sound_root)
    if settings["conversationSound"] and not any(sound["name"] == settings["conversationSound"] for sound in sounds):
        settings["conversationSound"] = ""
    if settings["inputSound"] and not any(sound["name"] == settings["inputSound"] for sound in sounds):
        settings["inputSound"] = ""
    save_app_settings(settings)
    log_server_event("info", "sound-folder-updated", {"soundRoot": settings["soundRoot"]})
    return setting_payload()


@app.post("/api/settings/sound-folder/pick")
def pick_sound_folder() -> dict[str, Any]:
    settings = load_app_settings()
    selected = pick_sound_folder_with_explorer(Path(settings["soundRoot"]))
    if selected is None:
        log_server_event("info", "sound-folder-pick-cancelled", {"soundRoot": settings["soundRoot"]})
        payload = setting_payload()
        payload["cancelled"] = True
        return payload
    sound_root = ensure_sound_root(selected)
    sounds = list_sound_files(sound_root)
    settings["soundRoot"] = str(sound_root)
    if settings["conversationSound"] and not any(sound["name"] == settings["conversationSound"] for sound in sounds):
        settings["conversationSound"] = ""
    if settings["inputSound"] and not any(sound["name"] == settings["inputSound"] for sound in sounds):
        settings["inputSound"] = ""
    save_app_settings(settings)
    log_server_event("info", "sound-folder-picked", {"soundRoot": settings["soundRoot"]})
    payload = setting_payload()
    payload["cancelled"] = False
    return payload


@app.post("/api/settings/conversation-sound")
def save_conversation_sound(request: ConversationSoundRequest) -> dict[str, Any]:
    settings = load_app_settings()
    sound_root = ensure_sound_root(Path(settings["soundRoot"]))
    sound_name = request.conversationSound.strip()
    if sound_name:
        safe_name = safe_sound_name(sound_name)
        path = (sound_root / safe_name).resolve()
        if sound_root.resolve() not in path.parents or not path.exists() or not path.is_file():
            raise HTTPException(status_code=400, detail="Sound file not found")
        sound_name = safe_name
    settings["conversationSound"] = sound_name
    save_app_settings(settings)
    log_server_event("info", "conversation-sound-updated", {"conversationSound": sound_name})
    return setting_payload()


@app.post("/api/settings/conversation-sound-volume")
def save_conversation_sound_volume(request: ConversationSoundVolumeRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["conversationSoundVolume"] = clamp_sound_volume(request.conversationSoundVolume)
    save_app_settings(settings)
    log_server_event("info", "conversation-sound-volume-updated", {"volume": settings["conversationSoundVolume"]})
    return setting_payload()


@app.post("/api/settings/input-sound")
def save_input_sound(request: InputSoundRequest) -> dict[str, Any]:
    settings = load_app_settings()
    sound_root = ensure_sound_root(Path(settings["soundRoot"]))
    sound_name = request.inputSound.strip()
    if sound_name:
        safe_name = safe_sound_name(sound_name)
        path = (sound_root / safe_name).resolve()
        if sound_root.resolve() not in path.parents or not path.exists() or not path.is_file():
            raise HTTPException(status_code=400, detail="Sound file not found")
        sound_name = safe_name
    settings["inputSound"] = sound_name
    save_app_settings(settings)
    log_server_event("info", "input-sound-updated", {"inputSound": sound_name})
    return setting_payload()


@app.post("/api/settings/input-sound-volume")
def save_input_sound_volume(request: InputSoundVolumeRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["inputSoundVolume"] = clamp_sound_volume(request.inputSoundVolume)
    save_app_settings(settings)
    log_server_event("info", "input-sound-volume-updated", {"volume": settings["inputSoundVolume"]})
    return setting_payload()


@app.post("/api/settings/conversation-auto-summary")
def save_conversation_auto_summary(request: ConversationAutoSummaryRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["autoSummaryEnabled"] = bool(request.enabled)
    settings["autoSummaryTurns"] = clamp_auto_summary_turns(request.turns)
    save_app_settings(settings)
    log_server_event(
        "info",
        "conversation-auto-summary-updated",
        {
            "enabled": settings["autoSummaryEnabled"],
            "turns": settings["autoSummaryTurns"],
        },
    )
    return setting_payload()


@app.post("/api/settings/codex-sandbox")
def save_codex_sandbox(request: CodexSandboxRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["codexSandbox"] = normalize_codex_sandbox(request.codexSandbox)
    save_app_settings(settings)
    log_server_event("info", "codex-sandbox-updated", {"codexSandbox": settings["codexSandbox"]})
    return setting_payload()


@app.post("/api/settings/codex-model")
def save_codex_model_settings(request: CodexModelSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["codexModel"] = normalize_codex_model(request.codexModel)
    settings["codexReasoningEffort"] = normalize_codex_reasoning_effort(request.codexReasoningEffort)
    save_app_settings(settings)
    log_server_event(
        "info",
        "codex-model-settings-updated",
        {
            "codexModel": settings["codexModel"],
            "codexReasoningEffort": settings["codexReasoningEffort"],
        },
    )
    return setting_payload()


@app.post("/api/settings/discord")
def save_discord_settings(request: DiscordSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["discord"] = normalize_discord_settings(base_model_payload(request))
    save_app_settings(settings)
    bridge_status = ABC_DISCORD_BRIDGE.apply_settings(settings) if ABC_DISCORD_BRIDGE is not None else {}
    log_server_event(
        "info",
        "discord-settings-updated",
        {
            "enabled": settings["discord"]["enabled"],
            "channelId": settings["discord"]["channelId"],
            "project": settings["discord"]["project"],
            "file": settings["discord"]["file"],
            "targetNodeId": settings["discord"]["targetNodeId"],
            "bridgeStatus": bridge_status,
        },
    )
    return setting_payload()


@app.get("/api/settings/discord/status")
def get_discord_status() -> dict[str, Any]:
    return ABC_DISCORD_BRIDGE.status() if ABC_DISCORD_BRIDGE is not None else {"running": False, "status": "unavailable"}


@app.post("/api/settings/title-style")
def save_title_style_settings(request: TitleStyleSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["titleFontFamily"] = normalize_title_font_family(request.titleFontFamily)
    settings["titleFontScale"] = clamp_title_font_scale(request.titleFontScale)
    settings["titleOutlineEnabled"] = bool(request.titleOutlineEnabled)
    settings["titleOutlineColor"] = normalize_hex_color(request.titleOutlineColor, "#ffffff")
    settings["titleOutlineWidth"] = clamp_title_outline_width(request.titleOutlineWidth)
    settings["titleShadowEnabled"] = bool(request.titleShadowEnabled)
    settings["titleShadowColor"] = normalize_hex_color(request.titleShadowColor, "#ffffff")
    settings["titleShadowBlur"] = clamp_title_shadow_blur(request.titleShadowBlur)
    settings["titleShadowX"] = clamp_title_shadow_offset(request.titleShadowX, 0.0)
    settings["titleShadowY"] = clamp_title_shadow_offset(request.titleShadowY, 1.0)
    save_app_settings(settings)
    log_server_event(
        "info",
        "title-style-settings-updated",
        {
            "font": settings["titleFontFamily"],
            "scale": settings["titleFontScale"],
            "outline": settings["titleOutlineEnabled"],
            "shadow": settings["titleShadowEnabled"],
        },
    )
    return setting_payload()


@app.post("/api/settings/arrange")
def save_arrange_settings(request: ArrangeSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["arrangeSpacing"] = clamp_arrange_spacing(request.arrangeSpacing)
    settings["arrangeSize"] = clamp_arrange_size(request.arrangeSize)
    settings["arrangeResizeParents"] = bool(request.arrangeResizeParents)
    settings["arrangeRecursive"] = bool(request.arrangeRecursive)
    settings["arrangeChildSpacing"] = clamp_arrange_spacing(request.arrangeChildSpacing if request.arrangeChildSpacing is not None else request.arrangeSpacing)
    settings["arrangeChildSize"] = clamp_arrange_size(request.arrangeChildSize if request.arrangeChildSize is not None else request.arrangeSize)
    settings["arrangeNestedChildSize"] = clamp_arrange_size(request.arrangeNestedChildSize if request.arrangeNestedChildSize is not None else request.arrangeSize)
    settings["arrangeWorldParentSpacing"] = clamp_arrange_spacing(
        request.arrangeWorldParentSpacing if request.arrangeWorldParentSpacing is not None else request.arrangeSpacing
    )
    settings["arrangeWorldParentSize"] = clamp_arrange_size(request.arrangeWorldParentSize if request.arrangeWorldParentSize is not None else request.arrangeSize)
    settings["nestedLayerScale"] = clamp_nested_layer_scale(request.nestedLayerScale if request.nestedLayerScale is not None else 0.5)
    save_app_settings(settings)
    log_server_event(
        "info",
        "arrange-settings-updated",
        {
            "resizeParents": settings["arrangeResizeParents"],
            "recursive": settings["arrangeRecursive"],
            "childSpacing": settings["arrangeChildSpacing"],
            "childSize": settings["arrangeChildSize"],
            "nestedSize": settings["arrangeNestedChildSize"],
            "worldSpacing": settings["arrangeWorldParentSpacing"],
            "worldSize": settings["arrangeWorldParentSize"],
            "nestedLayerScale": settings["nestedLayerScale"],
        },
    )
    return setting_payload()


@app.post("/api/settings/console-log-levels")
def save_console_log_levels(request: ConsoleLogSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["consoleLogLevels"] = normalize_console_log_levels(request.consoleLogLevels)
    save_app_settings(settings)
    levels = ",".join(settings["consoleLogLevels"])
    log_server_event(
        "info",
        "console-log-levels-updated",
        {
            "message": f"console log levels updated: {levels}",
            "consoleLogLevels": settings["consoleLogLevels"],
            "console": True,
        },
    )
    return setting_payload()


@app.post("/api/settings/restart-visible-console")
def save_restart_visible_console(request: RestartVisibleConsoleSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["restartVisibleConsole"] = bool(request.restartVisibleConsole)
    save_app_settings(settings)
    log_server_event("info", "restart-visible-console-updated", {"restartVisibleConsole": settings["restartVisibleConsole"]})
    return setting_payload()


@app.post("/api/settings/dark-mode")
def save_dark_mode_settings(request: DarkModeSettingsRequest) -> dict[str, Any]:
    settings = load_app_settings()
    settings["darkMode"] = bool(request.darkMode)
    save_app_settings(settings)
    log_server_event("info", "dark-mode-updated", {"darkMode": settings["darkMode"]})
    return setting_payload()


@app.get("/api/settings/sounds")
def list_sounds() -> dict[str, list[dict[str, str]]]:
    return {"sounds": list_sound_files(current_sound_root())}


@app.get("/api/settings/event-skins")
def list_event_skins() -> dict[str, Any]:
    return event_skin_payload()


@app.get("/api/settings/sounds/{name}")
def get_sound(name: str) -> FileResponse:
    safe_name = safe_sound_name(name)
    sound_root = current_sound_root()
    path = (sound_root / safe_name).resolve()
    if sound_root.resolve() not in path.parents or not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="Sound file not found")
    return FileResponse(path)


@app.get("/api/doc/{name}")
def load_doc(name: str, project: str) -> dict[str, Any]:
    data = STORE.load_document(project, name)
    return AbcDocument.model_validate(data).model_dump()


@app.post("/api/doc/{name}")
def save_doc(
    name: str,
    document: AbcDocument,
    project: str,
    x_abc_document_snapshot: str | None = Header(default=None),
) -> dict[str, str]:
    document_name = STORE.safe_powan_name(name)
    client_snapshot = unquote(x_abc_document_snapshot) if x_abc_document_snapshot is not None else None
    try:
        current_document = STORE.load_document(project, document_name)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        current_document = None
    if current_document is not None and not client_snapshot:
        log_server_event(
            "warn",
            "save-document-missing-snapshot-rejected",
            {
                "message": f"save rejected: missing snapshot {document_name}",
                "project": STORE.safe_project_name(project),
                "file": document_name,
                "clientNodes": len(document.nodes),
                "serverNodes": len(current_document.get("nodes") or []),
                "console": True,
            },
        )
        raise HTTPException(status_code=428, detail="Document snapshot is required")
    if current_document is not None:
        current_snapshot = document_signature(current_document)
        if current_snapshot != client_snapshot:
            log_server_event(
                "warn",
                "save-document-stale-rejected",
                {
                    "message": f"save rejected: stale snapshot {document_name}",
                    "project": STORE.safe_project_name(project),
                    "file": document_name,
                    "clientNodes": len(document.nodes),
                    "serverNodes": len(current_document.get("nodes") or []),
                    "console": True,
                },
            )
            raise HTTPException(status_code=409, detail="Document changed on server")
    payload = document.model_dump()
    normalize_document_payload(payload)
    STORE.save_document(project, document_name, payload, write_export=True)
    log_server_event(
        "info",
        "save-document-persist-complete",
        {
            "message": f"document persisted: {document_name}, {len(payload.get('nodes') or [])} nodes",
            "project": STORE.safe_project_name(project),
            "file": document_name,
            "nodeCount": len(payload.get("nodes") or []),
            "console": True,
        },
    )
    return {
        "status": "saved",
        "project": STORE.safe_project_name(project),
        "file": document_name,
        "snapshot": document_signature(payload),
    }


@app.delete("/api/doc/{name}")
def delete_doc(name: str, project: str) -> dict[str, Any]:
    result = STORE.delete_document(project, name)
    log_server_event(
        "info",
        "delete-document-complete",
        {
            "message": f"document deleted: {result['file']}",
            "project": result["project"],
            "file": result["file"],
            "deletedFile": result.get("deletedFile"),
            "console": True,
        },
    )
    return result


@app.post("/api/doc")
def create_doc(project: str, random_color: bool = False) -> dict[str, str]:
    ensure_project(project)
    name = f"canvas-{uuid4().hex[:8]}.powan"
    STORE.save_document(project, name, blank_document(random_color=random_color), write_export=True)
    return {"project": STORE.safe_project_name(project), "file": name}


class DocumentModeRequest(BaseModel):
    project: str
    mode: str = AGENT_MODE


@app.post("/api/doc/{name}/mode")
def set_document_mode(name: str, request: DocumentModeRequest) -> dict[str, Any]:
    requested_mode = str(request.mode or "").strip().lower()
    if requested_mode not in {"", LEGACY_POWAN_MODE, AGENT_MODE}:
        raise HTTPException(status_code=400, detail="ABC Canvas uses agent mode")
    document = STORE.load_document(request.project, name)
    document["mode"] = AGENT_MODE
    nodes = document.get("nodes") if isinstance(document.get("nodes"), list) else []
    root_node = next((node for node in nodes if isinstance(node, dict) and not node.get("parent")), None)
    if isinstance(root_node, dict) and not str(root_node.get("title") or "").strip():
        root_node["title"] = "rootエージェント"
    STORE.save_document(request.project, name, document)
    effective_mode = normalize_document_mode(requested_mode)
    safe_project = STORE.safe_project_name(request.project)
    project_root_path = STORE.project_root(safe_project)
    workspace_root = codex_workspace_root(safe_project, effective_mode)
    agents_locked = agents_md_locked(project_root_path)
    changed_agents = []
    changed_agents.extend(ensure_project_scaffold(project_root_path, effective_mode, FILE_OPS))
    changed_agents.extend(ensure_project_scaffold(workspace_root, effective_mode, FILE_OPS, lock_agents_md=agents_locked))
    changed_agents.extend(sync_locked_agents_md_to_workspace(project_root_path, workspace_root, agents_locked))
    log_server_event(
        "info",
        "document-mode-changed",
        {
            "message": f"document mode set: {name} -> {effective_mode}",
            "project": safe_project,
            "file": STORE.safe_powan_name(name),
            "mode": effective_mode,
            "agentsChanged": [str(path) for path in changed_agents],
            "console": True,
        },
    )
    return {
        "project": safe_project,
        "file": STORE.safe_powan_name(name),
        "mode": effective_mode,
        "requestedMode": requested_mode or AGENT_MODE,
        "legacyRequestNormalized": requested_mode in {"", LEGACY_POWAN_MODE},
        "agentsChanged": [str(path) for path in changed_agents],
    }


def ensure_powan_exists(project: str, file: str, node_id: str) -> None:
    document = STORE.load_document(project, file)
    if not any(str(node.get("id")) == node_id for node in document.get("nodes") or []):
        raise HTTPException(status_code=404, detail="Powan not found")


def codex_workspace_base(document_mode: str = AGENT_MODE) -> Path:
    return AGENT_CODEX_WORKSPACE_ROOT


def codex_workspace_root(project: str, document_mode: str = AGENT_MODE) -> Path:
    safe_project = STORE.safe_project_name(project)
    digest = hashlib.sha1(safe_project.encode("utf-8")).hexdigest()[:12]
    return (codex_workspace_base(document_mode) / f"{safe_project}-{digest}").resolve()


def safe_agent_workspace_name(node_id: str) -> str:
    clean = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in str(node_id or "").strip())
    return clean[:120].strip("._-") or "agent"


def agent_workspace_root(workspace_root: Path) -> Path:
    return workspace_root / ".agent_workspace"


def remove_tree_under(parent: Path, target: Path) -> None:
    parent_resolved = parent.resolve()
    target_resolved = target.resolve()
    if target_resolved != parent_resolved and parent_resolved not in target_resolved.parents:
        raise HTTPException(status_code=400, detail="Invalid cleanup path")
    try:
        FILE_OPS.remove_path(target_resolved)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"managed cleanup failed: {exc}") from exc


def agent_workspace_file_map(workspace_root: Path, document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    agents_root = agent_workspace_root(workspace_root) / "agents"
    result: dict[str, dict[str, Any]] = {}
    for node in document_nodes(document):
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            continue
        node_dir = agents_root / safe_agent_workspace_name(node_id)
        result[node_id] = {
            "workspace": {
                "schema": "abc_canvas_agent_workspace/v1",
                "nodeDir": str(node_dir),
                "agent": str(node_dir / "AGENT.md"),
                "manifest": str(node_dir / "manifest.json"),
                "work": str(node_dir / "work"),
                "inbox": str(node_dir / "inbox"),
                "outbox": str(node_dir / "outbox"),
                "artifacts": str(node_dir / "artifacts"),
            }
        }
    return result


def ensure_agent_workspace(workspace_root: Path, document: dict[str, Any], *, project: str, file: str) -> None:
    root = agent_workspace_root(workspace_root)
    agents_root = root / "agents"
    FILE_OPS.ensure_dir(agents_root)
    nodes = document_nodes(document)
    active_names: set[str] = set()
    for node in nodes:
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            continue
        agent_name = safe_agent_workspace_name(node_id)
        active_names.add(agent_name)
        node_dir = agents_root / agent_name
        FILE_OPS.ensure_dir(node_dir)
        for child_name in ("work", "inbox", "outbox", "artifacts"):
            FILE_OPS.ensure_dir(node_dir / child_name)
        title = str(node.get("title") or "").strip()
        body = str(node.get("body") or "").strip()
        role = str(node.get("role") or "").strip()
        agent_text = "\n".join(
            [
                f"# {title or node_id}",
                "",
                f"- id: {node_id}",
                f"- role: {role or '-'}",
                f"- parent: {str(node.get('parent') or '') or '-'}",
                "",
                body or "任務はまだ空です。",
                "",
            ]
        )
        FILE_OPS.write_text_if_changed(node_dir / "AGENT.md", agent_text)
        manifest = {
            "schema": "abc_canvas_agent_workspace/v1",
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "id": node_id,
            "title": title,
            "body": body,
            "role": role,
            "parentId": str(node.get("parent") or "") or None,
            "dirs": {
                "work": "work/",
                "inbox": "inbox/",
                "outbox": "outbox/",
                "artifacts": "artifacts/",
            },
        }
        FILE_OPS.write_text_if_changed(node_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    for existing in agents_root.iterdir():
        if not existing.is_dir() or existing.name in active_names:
            continue
        manifest_path = existing / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(manifest, dict) and manifest.get("schema") == "abc_canvas_agent_workspace/v1":
            remove_tree_under(agents_root, existing)
    root_manifest = {
        "schema": "abc_canvas_agent_workspace_root/v1",
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "agentCount": len(active_names),
        "agents": sorted(active_names),
    }
    FILE_OPS.write_text_if_changed(root / "manifest.json", json.dumps(root_manifest, ensure_ascii=False, indent=2) + "\n")


def sync_locked_agents_md_to_workspace(source_root: Path, workspace_root: Path, locked: bool) -> list[Path]:
    changed: list[Path] = []
    workspace_lock = workspace_root / AGENTS_MD_LOCK_RELATIVE
    if locked:
        source_lock = source_root / AGENTS_MD_LOCK_RELATIVE
        if source_lock.exists():
            changed.extend(FILE_OPS.copy_file_if_changed(source_lock, workspace_lock))
        source_agents_md = source_root / "AGENTS.md"
        if source_agents_md.exists():
            changed.extend(FILE_OPS.copy_file_if_changed(source_agents_md, workspace_root / "AGENTS.md"))
    elif workspace_lock.exists():
        changed.extend(FILE_OPS.remove_path(workspace_lock))
    return changed


def sync_codex_workspace(project: str) -> Path:
    with CODEX_WORKSPACE_SYNC_LOCK:
        source_root = STORE.project_root(project)
        document_mode = AGENT_MODE
        try:
            default_document = STORE.load_document(project, DEFAULT_FILE)
        except Exception:
            default_document = {}
        workspace_root = codex_workspace_root(project, document_mode)
        workspace_parent = codex_workspace_base(document_mode).resolve()
        if workspace_parent not in workspace_root.parents and workspace_root != workspace_parent:
            raise HTTPException(status_code=400, detail="Invalid Codex workspace path")
        agents_locked = agents_md_locked(source_root)
        FILE_OPS.ensure_dir(workspace_root)
        ensure_project_scaffold(workspace_root, document_mode, FILE_OPS, lock_agents_md=agents_locked)
        sync_locked_agents_md_to_workspace(source_root, workspace_root, agents_locked)
        stale_config = workspace_root / ".codex" / "config.toml"
        if stale_config.exists():
            FILE_OPS.remove_path(stale_config)

        for forbidden_name in (DEFAULT_FILE, "powan.db"):
            forbidden_path = workspace_root / forbidden_name
            if forbidden_path.exists():
                FILE_OPS.remove_path(forbidden_path)

        ensure_agent_workspace(workspace_root, default_document, project=project, file=DEFAULT_FILE)

        FILE_OPS.write_text_if_changed(
            workspace_root / ".abc_canvas_workspace.json",
            json.dumps(
                {
                    "project": STORE.safe_project_name(project),
                    "realProjectRoot": str(source_root),
                    "note": "Codex用の隔離作業場所です。Canvas状態はAPIツール経由で保存します。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
    return workspace_root


def codex_result_already_running(result: Any) -> bool:
    return int(getattr(result, "returncode", 0) or 0) == 409 and "already running" in str(getattr(result, "stderr", "")).lower()


DEAD_CODEX_RUN_ERROR = "Codexプロセスが見つかりません。DBの作業中状態だけが残っていたため失敗にしました。"
CODEX_CANCEL_ALL_REASON = "ユーザーがCodex全部切るを押しました。"
CODEX_STALL_SECONDS = max(120, int(os.environ.get("ABC_CODEX_STALL_SECONDS", "300")))
CODEX_START_GRACE_SECONDS = max(5, int(os.environ.get("ABC_CODEX_START_GRACE_SECONDS", "30")))
CODEX_STATE_MONITOR_INTERVAL_SECONDS = max(1.0, float(os.environ.get("ABC_CODEX_STATE_MONITOR_SECONDS", "2")))
CODEX_STATE_COORDINATOR_LOCK = threading.RLock()
CODEX_STATE_MONITOR_TARGETS_LOCK = threading.Lock()
CODEX_STATE_MONITOR_TARGETS: set[tuple[str, str]] = set()


def register_codex_state_monitor_target(project: str, file: str) -> None:
    target = (STORE.safe_project_name(project), STORE.safe_powan_name(file))
    with CODEX_STATE_MONITOR_TARGETS_LOCK:
        CODEX_STATE_MONITOR_TARGETS.add(target)


def terminal_event_iso(value: Any) -> str:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value)).astimezone().isoformat(timespec="milliseconds")
    clean = str(value or "").strip()
    return clean or datetime.now().astimezone().isoformat(timespec="milliseconds")


def codex_terminal_status(event_kind: str) -> str:
    return {
        "turn.completed": "completed",
        "turn.failed": "failed",
        "turn.cancelled": "cancelled",
        "turn.timeout": "failed",
    }.get(str(event_kind or "").strip(), "failed")


def codex_run_projection_payload(
    run: dict[str, Any],
    *,
    workflow_acceptance: bool = False,
) -> dict[str, Any]:
    """Translate raw run state into the durable Canvas projection shape."""
    runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
    run_status = str(run.get("status") or "")
    terminal = run_status in {"completed", "failed", "cancelled"}
    preserve_workflow_acceptance = bool(
        workflow_acceptance
        and run_status == "completed"
        and str(run.get("delegatedTaskId") or "").strip()
        and bool(run.get("earlyCompleted"))
        and str(run.get("earlyCompleteReason") or "")
        == "command_children_accepted"
    )
    runtime_state = run_status if terminal else str(runtime.get("runtimeState") or run_status)
    process_running_value = runtime.get("processRunning")
    if process_running_value is None:
        process_running = bool(
            run.get("pid")
            and run_status in {"starting", "running", "retrying", "recovery", "finalizing", "stalled"}
        )
    else:
        process_running = bool(process_running_value)
    if terminal:
        process_running = False
    connection_state = "stopped" if terminal else str(runtime.get("connectionState") or "").strip()
    if not connection_state and process_running:
        connection_state = "connected"
    projection = {
        **run,
        "runtimeState": runtime_state,
        "connectionState": connection_state,
        "processRunning": process_running,
        "heartbeatAt": run.get("heartbeatAt") or runtime.get("heartbeatAt"),
        "stalledAt": run.get("stalledAt") or runtime.get("stalledAt"),
        "statusReason": run.get("statusReason") or runtime.get("statusReason") or "",
    }
    # Only a typed delegated task can keep an early-completed parent active
    # while child work returns.  Pre-contract rows have the same compatibility
    # flags but no durable task lineage; projecting those as active creates a
    # permanent queued/running monitor target around an already-completed run.
    if terminal and not preserve_workflow_acceptance:
        projection["earlyCompleted"] = False
        projection["earlyCompleteReason"] = ""
    return projection


def apply_codex_state_observation(
    *,
    project: str,
    file: str,
    run_id: int | None,
    observation: dict[str, Any],
    source: str,
    task_id: str = "",
) -> dict[str, Any]:
    """Persist one Codex observation, then project its revision to Canvas DB.

    Every bridge callback, monitor decision and terminal fallback enters here.
    The PowanStore CAS is the first-terminal-wins authority; task_ledger.db is
    updated from the committed snapshot only, never from a PID read directly.
    """
    clean_source = str(source or "codex-state-coordinator")
    state_event = str(observation.get("stateEvent") or "process.heartbeat").strip()
    attempt_no = max(1, int(observation.get("attemptNo") or 1))
    terminal_event = str(observation.get("terminalEvent") or "").strip()
    terminal_candidate = str(observation.get("terminalCandidate") or "").strip()
    runtime_state = str(observation.get("runtimeState") or "").strip()
    clean_task_id = str(task_id or observation.get("taskId") or "").strip()
    expected_revision = (
        int(observation["expectedRevision"])
        if observation.get("expectedRevision") is not None
        else None
    )

    if run_id is None or int(run_id) <= 0:
        if not clean_task_id:
            raise ValueError("Task-only Codex observations require task_id")
        task_status = str(observation.get("taskStatus") or "").strip()
        if not task_status:
            task_status = "failed" if state_event in {"monitor.missing", "dispatch.failed"} else "stalled"
        task_result = TASK_LEDGER.apply_task_state_observation(
            clean_task_id,
            source=clean_source,
            expected_revision=expected_revision,
            task_status=task_status,
            runtime_state=runtime_state or ("failed" if task_status == "failed" else "stalled"),
            connection_state=str(observation.get("connectionState") or ("stopped" if task_status == "failed" else "disconnected")),
            process_running=bool(observation.get("processRunning")),
            pid=int(observation["pid"]) if observation.get("pid") is not None else None,
            heartbeat_at=(
                terminal_event_iso(observation.get("heartbeatAt"))
                if "heartbeatAt" in observation
                else None
            ),
            stalled_at=(
                terminal_event_iso(observation.get("stalledAt"))
                if observation.get("stalledAt") is not None
                else None
            ),
            status_reason=str(observation.get("statusReason") or observation.get("errorText") or ""),
            error_text=str(observation.get("errorText") or ""),
        )
        before_task = task_result.get("before") if isinstance(task_result.get("before"), dict) else {}
        after_task = task_result.get("after") if isinstance(task_result.get("after"), dict) else {}
        log_server_event(
            "info" if bool(task_result.get("applied")) else "warn",
            "codex-state-transition-applied" if bool(task_result.get("applied")) else "codex-state-transition-rejected",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "runId": None,
                "taskId": clean_task_id,
                "attemptNo": attempt_no,
                "source": clean_source,
                "stateEvent": state_event,
                "terminalCandidate": terminal_candidate,
                "terminalEvent": terminal_event,
                "revision": task_result.get("revision"),
                "applied": bool(task_result.get("applied")),
                "reason": str(task_result.get("reason") or ""),
                "before": {
                    "status": before_task.get("status"),
                    "runtimeState": before_task.get("runtimeState"),
                    "connectionState": before_task.get("connectionState"),
                    "processRunning": before_task.get("processRunning"),
                    "pid": before_task.get("pid"),
                },
                "after": {
                    "status": after_task.get("status"),
                    "runtimeState": after_task.get("runtimeState"),
                    "connectionState": after_task.get("connectionState"),
                    "processRunning": after_task.get("processRunning"),
                    "pid": after_task.get("pid"),
                },
                "processPid": after_task.get("pid"),
                "processRunning": after_task.get("processRunning"),
                "outputLength": len(str(observation.get("outputText") or "")),
                "errorLength": len(str(observation.get("errorText") or "")),
            },
        )
        return task_result
    status = {
        "run.registered": "starting",
        "process.started": "running",
        "process.heartbeat": "running",
        "attempt.terminal": "finalizing",
        "attempt.superseded": "recovery",
        "run.retrying": "retrying",
        "monitor.stalled": "stalled",
        "monitor.reconnected": "running",
        "monitor.disconnected": "stalled" if runtime_state == "stalled" else "running",
        "monitor.missing": "failed",
        "cancel.requested": "cancelled",
        "run.terminal": codex_terminal_status(terminal_event),
    }.get(state_event, runtime_state or None)
    attempt_state = {
        "run.registered": "starting",
        "process.started": "running",
        "process.heartbeat": "running",
        "attempt.terminal": "finalizing",
        "attempt.superseded": "recovery",
        "run.retrying": "retrying",
        "monitor.stalled": "stalled",
        "monitor.reconnected": "running",
        "monitor.disconnected": "stalled" if runtime_state == "stalled" else "running",
        "monitor.missing": "failed",
        "cancel.requested": "cancelled",
        "run.terminal": codex_terminal_status(terminal_event),
    }.get(state_event, status)
    if state_event == "monitor.missing" and not terminal_event:
        terminal_event = "turn.failed"
        terminal_candidate = terminal_candidate or terminal_event
    if state_event == "cancel.requested" and not terminal_event:
        terminal_event = "turn.cancelled"
        terminal_candidate = terminal_candidate or terminal_event
    runtime_updates = {
        str(key): value
        for key, value in observation.items()
        if str(key) not in {
            "outputText",
            "errorText",
            "recoveryFingerprint",
            "expectedRevision",
            "taskId",
        }
    }
    if state_event == "process.started":
        runtime_updates.setdefault("connectionState", "connected")
        runtime_updates.setdefault("processRunning", True)
    elif state_event in {"run.terminal", "monitor.missing", "cancel.requested"}:
        runtime_updates["connectionState"] = "stopped"
        runtime_updates["processRunning"] = False
    elif state_event == "monitor.disconnected":
        runtime_updates["connectionState"] = "disconnected"
    transition_kwargs: dict[str, Any] = {
        "source": clean_source,
        "attempt_no": attempt_no,
        "status": status,
        "attempt_state": attempt_state,
        "runtime_updates": runtime_updates,
    }
    optional_fields = {
        "thread_id": "threadId",
        "resumed": "resumed",
        "pid": "pid",
        "process_creation_marker": "processCreationMarker",
        "output_path": "outputPath",
        "output_state": "outputState",
        "output_text": "outputText",
        "error_text": "errorText",
        "recovery_fingerprint": "recoveryFingerprint",
        "display_policy": "displayPolicy",
    }
    for argument_name, observation_name in optional_fields.items():
        if observation_name in observation:
            transition_kwargs[argument_name] = observation.get(observation_name)
    if state_event == "attempt.superseded" and observation.get("sourceThreadId"):
        # This event closes attempt 1; the replacement thread belongs to the
        # run.retrying/attempt 2 observation that follows it.
        transition_kwargs["thread_id"] = observation.get("sourceThreadId")
    if "heartbeatAt" in observation:
        transition_kwargs["heartbeat_at"] = terminal_event_iso(observation.get("heartbeatAt"))
    if "stalledAt" in observation:
        transition_kwargs["stalled_at"] = terminal_event_iso(observation.get("stalledAt"))
    if "statusReason" in observation:
        transition_kwargs["status_reason"] = str(observation.get("statusReason") or "")
    if "processRunning" in observation:
        transition_kwargs["process_running"] = bool(observation.get("processRunning"))
    if state_event in {"process.started", "process.heartbeat", "monitor.reconnected"}:
        transition_kwargs["process_running"] = True
    elif state_event in {
        "attempt.superseded",
        "run.retrying",
        "run.terminal",
        "monitor.missing",
        "cancel.requested",
    }:
        transition_kwargs["process_running"] = False
    if state_event == "process.started":
        transition_kwargs["attempt_started_at"] = terminal_event_iso(observation.get("heartbeatAt"))
    if terminal_candidate:
        transition_kwargs["terminal_candidate_event"] = terminal_candidate
        transition_kwargs["terminal_candidate_at"] = terminal_event_iso(observation.get("terminalEventAt"))
    if state_event == "attempt.terminal":
        transition_kwargs["terminal_disposition"] = "candidate"
        transition_kwargs["attempt_finished_at"] = terminal_event_iso(observation.get("terminalEventAt"))
    elif state_event == "attempt.superseded":
        transition_kwargs["terminal_disposition"] = "superseded"
    if terminal_event:
        transition_kwargs["terminal_event"] = terminal_event
        transition_kwargs["terminal_at"] = terminal_event_iso(observation.get("terminalEventAt"))
        transition_kwargs["terminal_disposition"] = "committed"

    with CODEX_STATE_COORDINATOR_LOCK:
        current = STORE.get_agent_run(project, int(run_id))
        if current is None:
            raise HTTPException(status_code=404, detail="Agent run not found")
        source_revision = (
            expected_revision
            if expected_revision is not None
            else int(current.get("stateRevision") or 0)
        )
        # One observation is bound to one source revision.  Never replay an
        # old monitor decision against a newer snapshot after CAS rejection.
        result = STORE.apply_codex_state_transition(
            project,
            int(run_id),
            expected_revision=source_revision,
            **transition_kwargs,
        )
        committed_run = result.get("run") if isinstance(result.get("run"), dict) else current
        if committed_run is None:
            raise RuntimeError(f"Codex state transition lost run {int(run_id)}")

    # The synchronous Bridge acknowledgement is the PowanStore commit above.
    # Canvas projection/report/display are repairable consumers and must never
    # turn a committed terminal observation into a process failure.
    projected_run = codex_run_projection_payload(committed_run)
    projected_task: dict[str, Any] | None = None
    projection_error = ""
    projection_applied = False
    terminal_reconciliation: dict[str, Any] | None = None
    if str(committed_run.get("terminalEvent") or ""):
        terminal_reconciliation = reconcile_terminal_consumers(
            project,
            str(committed_run.get("documentName") or file),
            run_id=int(run_id),
            source=f"{clean_source}:terminal",
        )
        projected_task = TASK_LEDGER.find_by_run(STORE.safe_project_name(project), int(run_id))
        terminal_errors = [
            error
            for item in terminal_reconciliation.get("results", [])
            if isinstance(item, dict)
            for error in item.get("errors", [])
            if isinstance(error, dict) and error.get("consumer") == "projection"
        ]
        if terminal_errors:
            projection_error = str(terminal_errors[0].get("error") or "terminal projection pending")
        projection_applied = any(
            str(item.get("projection") or "") in {"acknowledged", "already_acknowledged"}
            for item in terminal_reconciliation.get("results", [])
            if isinstance(item, dict)
        )
    else:
        try:
            projected_task = TASK_LEDGER.apply_run_projection(
                STORE.safe_project_name(project),
                projected_run,
                source=clean_source,
            )
            projection_applied = projected_task is not None
        except Exception as exc:
            projection_error = repr(exc)
            log_server_event(
                "error",
                "codex-state-projection-failed",
                {
                    "project": STORE.safe_project_name(project),
                    "file": STORE.safe_powan_name(file),
                    "runId": int(run_id),
                    "source": clean_source,
                    "stateEvent": state_event,
                    "revision": result.get("revision"),
                    "error": projection_error,
                },
            )
    log_server_event(
        "info" if bool(result.get("applied")) else "warn",
        "codex-state-transition-applied" if bool(result.get("applied")) else "codex-state-transition-rejected",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "runId": int(run_id),
            "taskId": (projected_task or {}).get("taskId") or clean_task_id or None,
            "attemptNo": attempt_no,
            "source": clean_source,
            "stateEvent": state_event,
            "terminalCandidate": terminal_candidate,
            "terminalEvent": terminal_event,
            "expectedRevision": source_revision,
            "revision": result.get("revision"),
            "applied": bool(result.get("applied")),
            "reason": str(result.get("reason") or ""),
            "before": result.get("before"),
            "after": result.get("after"),
            "processPid": projected_run.get("pid"),
            "processRunning": projected_run.get("processRunning"),
            "projectionApplied": projection_applied,
            "projectionError": bool(projection_error),
            "outputLength": len(str(observation.get("outputText") or "")),
            "errorLength": len(str(observation.get("errorText") or "")),
        },
    )
    return {
        **result,
        "task": projected_task,
        "projectionError": projection_error,
        "terminalReconciliation": terminal_reconciliation,
    }


def require_codex_bridge_observation_ack(
    observation: dict[str, Any],
    transition: dict[str, Any],
) -> dict[str, Any]:
    """Reject Bridge cleanup unless the observation is durably represented."""
    if bool(transition.get("applied")):
        return {**transition, "accepted": True}
    state_event = str(observation.get("stateEvent") or "")
    run = transition.get("run") if isinstance(transition.get("run"), dict) else {}
    attempt = transition.get("attempt") if isinstance(transition.get("attempt"), dict) else {}
    committed_terminal = str(run.get("terminalEvent") or "")
    candidate = str(attempt.get("terminalCandidateEvent") or "")
    expected_terminal = str(observation.get("terminalEvent") or "")
    expected_candidate = str(observation.get("terminalCandidate") or "")
    equivalent = False
    if state_event == "run.terminal":
        # First-terminal-wins is a successful durable acknowledgement even
        # when this late bridge callback observed a different terminal.  The
        # application must branch from ``run.terminalEvent``, never from the
        # superseded callback result.
        equivalent = bool(committed_terminal)
    elif state_event == "attempt.terminal":
        equivalent = bool(expected_candidate and candidate == expected_candidate)
    elif state_event == "attempt.superseded":
        equivalent = (
            candidate == expected_candidate
            and str(attempt.get("terminalDisposition") or "") == "superseded"
        )
    elif state_event == "run.retrying":
        equivalent = int(attempt.get("attemptNo") or 0) >= int(observation.get("attemptNo") or 1)
    elif state_event == "process.started":
        equivalent = (
            int(attempt.get("pid") or 0) == int(observation.get("pid") or 0)
            and str(run.get("status") or "") in {
                "running",
                "retrying",
                "recovery",
                "finalizing",
                "completed",
                "failed",
                "cancelled",
            }
        )
    elif state_event == "process.heartbeat":
        equivalent = bool(committed_terminal) or int(attempt.get("pid") or 0) == int(observation.get("pid") or 0)
    if equivalent:
        return {
            **transition,
            "accepted": True,
            "observationSuperseded": bool(
                state_event == "run.terminal"
                and expected_terminal
                and committed_terminal != expected_terminal
            ),
        }
    raise RuntimeError(
        "Codex runtime observation was not durably acknowledged "
        f"(event={state_event}, reason={transition.get('reason')}, revision={transition.get('revision')})"
    )


def cancel_codex_run_state(
    *,
    project: str,
    file: str,
    run: dict[str, Any],
    reason: str,
    pid: int | None = None,
    source: str = "user-cancel",
) -> dict[str, Any]:
    attempts = STORE.list_codex_run_attempts(project, int(run["id"]))
    attempt_no = max([int(item.get("attemptNo") or 1) for item in attempts] or [1])
    transition = apply_codex_state_observation(
        project=project,
        file=file,
        run_id=int(run["id"]),
        observation={
            "stateEvent": "cancel.requested",
            "runtimeState": "cancelled",
            "attemptNo": attempt_no,
            "terminalCandidate": "turn.cancelled",
            "terminalEvent": "turn.cancelled",
            "terminalEventAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "pid": int(pid) if pid is not None else run.get("pid"),
            "processRunning": False,
            "outputPath": run.get("outputPath") or "",
            "outputState": run.get("outputState") or "empty",
            "outputText": run.get("outputText") or "",
            "errorText": str(reason or "cancelled"),
            "statusReason": str(reason or "cancelled"),
        },
        source=source,
    )
    return transition.get("run") if isinstance(transition.get("run"), dict) else run


def codex_run_cancel_is_committed(run: dict[str, Any] | None) -> bool:
    return bool(
        isinstance(run, dict)
        and str(run.get("status") or "").strip() == "cancelled"
        and str(run.get("terminalEvent") or "").strip() == "turn.cancelled"
    )


def recorded_agent_run_pid(run: dict[str, Any]) -> int | None:
    runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
    value = run.get("pid") if run.get("pid") is not None else runtime.get("pid")
    if value is None:
        return None
    try:
        clean_pid = int(value)
    except (TypeError, ValueError):
        return None
    return clean_pid if clean_pid > 0 else None


def fail_unstarted_codex_task(
    *,
    project: str,
    file: str,
    task: dict[str, Any] | None,
    error_text: str,
    source: str,
) -> dict[str, Any] | None:
    """Fail only a task that never obtained a durable agent_run.

    Once a run exists, its central raw state is authoritative and projection
    repair must not be overwritten by an exception handler.
    """
    if not isinstance(task, dict):
        return None
    run_id = int(task.get("agentRunId") or 0)
    if run_id > 0 and STORE.get_agent_run(project, run_id) is not None:
        return task
    transition = apply_codex_state_observation(
        project=project,
        file=file,
        run_id=None,
        task_id=str(task.get("taskId") or ""),
        observation={
            "stateEvent": "dispatch.failed",
            "runtimeState": "failed",
            "taskStatus": "failed",
            "expectedRevision": int(task.get("runtimeSourceRevision") or 0),
            "terminalCandidate": "turn.failed",
            "terminalEvent": "turn.failed",
            "terminalEventAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "processRunning": False,
            "connectionState": "stopped",
            "errorText": str(error_text or "Codex dispatch failed"),
            "statusReason": str(error_text or "Codex dispatch failed"),
        },
        source=source,
    )
    return transition.get("task") if isinstance(transition.get("task"), dict) else task


def sync_terminal_task_report(project: str, run: dict[str, Any]) -> dict[str, Any] | None:
    # The caller has already projected the committed run revision.  Report
    # synchronization must not become a second execution-state writer.
    task = TASK_LEDGER.find_by_run(STORE.safe_project_name(project), int(run["id"]))
    if task is None:
        return None
    output_text = str(run.get("outputText") or "")
    error_text = str(run.get("errorText") or "")
    if task.get("status") in {"completed_unreviewed", "failed", "cancelled"} and (output_text or error_text):
        TASK_LEDGER.sync_report(
            task["taskId"],
            report_text=output_text,
            error_text=error_text,
            report_status=str(task.get("status") or ""),
            completed_at=task.get("completedAt"),
        )
        task = TASK_LEDGER.get_task(task["taskId"]) or task
    try:
        reevaluate_pending_archives(STORE, TASK_LEDGER, task["project"], task["file"])
    except Exception as exc:
        log_server_event(
            "error",
            "world-archive-pending-reevaluate-failed",
            {
                "project": task.get("project"),
                "file": task.get("file"),
                "taskId": task.get("taskId"),
                "error": repr(exc),
            },
        )
    return task


def terminal_consumer_process_is_active(
    project: str,
    file: str,
    run: dict[str, Any],
) -> bool:
    """Return true only when the bridge or the recorded process owns this run."""
    run_id = int(run["id"])
    live_info = CODEX_BRIDGE.active_run_info(
        project=STORE.safe_project_name(project),
        document_name=STORE.safe_powan_name(file),
        node_id=str(run.get("powanId") or ""),
        run_id=run_id,
    )
    if live_info is not None:
        return True
    runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
    pid = int(run.get("pid") or runtime.get("pid") or 0)
    marker = str(
        run.get("processCreationMarker")
        or runtime.get("processCreationMarker")
        or ""
    ).strip()
    if pid <= 0 or not marker or not CODEX_BRIDGE.is_pid_running(pid):
        return False
    snapshot = CODEX_BRIDGE.process_snapshot(pid)
    return str(snapshot.get("creationMarker") or "").strip() == marker


def terminal_consumer_recovery_display(
    consumer: dict[str, Any],
) -> dict[str, Any] | None:
    """Build the last-resort display from raw durable terminal output/error."""
    run = consumer.get("run") if isinstance(consumer.get("run"), dict) else {}
    terminal_event = str(consumer.get("terminalEvent") or run.get("terminalEvent") or "")
    output_text = str(run.get("outputText") or "").strip()
    output_path = str(run.get("outputPath") or "").strip()
    if not output_text and output_path:
        try:
            output_text = Path(output_path).read_text(encoding="utf-8").strip()
        except OSError:
            output_text = ""
    error_text = str(run.get("errorText") or run.get("statusReason") or "").strip()
    if terminal_event == "turn.completed":
        if not output_text:
            return None
        return {
            "role": "assistant",
            "text": output_text,
            "source": "codex-terminal-recovery",
            "kind": "assistant_reply",
            "metadata": {"recoveredFromRawTerminal": True},
        }
    if terminal_event == "turn.cancelled":
        head = "Codex実行を中止しました。"
        kind = "codex_cancelled"
    elif terminal_event == "turn.timeout":
        head = "Codex実行が時間切れになりました。"
        kind = "codex_timeout"
    else:
        head = "Codex実行に失敗しました。"
        kind = "codex_failed"
    detail = limit_prompt_text(error_text, 2000)
    return {
        "role": "system",
        "text": f"{head}\n{detail}" if detail else head,
        "source": "codex-terminal-recovery",
        "kind": kind,
        "metadata": {"recoveredFromRawTerminal": True},
    }


def terminal_consumer_receiver_label(project: str, file: str, run: dict[str, Any]) -> str:
    try:
        document = STORE.load_document(project, file)
        node = document_node(document, str(run.get("powanId") or ""))
        return mode_node_label(node, agent_mode=document_is_agent_mode(document))
    except Exception:
        return "名前のないポワン"


def is_workflow_acceptance_candidate(run: dict[str, Any]) -> bool:
    return bool(
        str(run.get("status") or "") == "completed"
        and str(run.get("delegatedTaskId") or "").strip()
        and bool(run.get("earlyCompleted"))
        and str(run.get("earlyCompleteReason") or "") == "command_children_accepted"
    )


def is_workflow_acceptance_terminal(
    project: str,
    file: str,
    run: dict[str, Any],
    task: dict[str, Any] | None,
) -> bool:
    """Return true only for the current, typed TaskLedger owner of the run."""
    if not is_workflow_acceptance_candidate(run) or task is None:
        return False
    return bool(
        str(task.get("taskId") or "")
        == str(run.get("delegatedTaskId") or "").strip()
        and str(task.get("project") or "") == STORE.safe_project_name(project)
        and str(task.get("file") or "") == STORE.safe_powan_name(file)
        and str(task.get("agentId") or "") == str(run.get("powanId") or "")
        and int(task.get("agentRunId") or 0) == int(run.get("id") or 0)
    )


def task_relink_supersedes_workflow_acceptance(
    project: str,
    file: str,
    run: dict[str, Any],
    task: dict[str, Any] | None,
) -> bool:
    if not is_workflow_acceptance_candidate(run) or task is None:
        return False
    if str(task.get("project") or "") != STORE.safe_project_name(project):
        return False
    if str(task.get("file") or "") != STORE.safe_powan_name(file):
        return False
    if str(task.get("agentId") or "") != str(run.get("powanId") or ""):
        return False
    delegated_task_id = str(run.get("delegatedTaskId") or "").strip()
    if not delegated_task_id or str(task.get("taskId") or "") != delegated_task_id:
        return False
    target_run_id = int(task.get("agentRunId") or 0)
    initial_run_id = int(run.get("id") or 0)
    if target_run_id <= 0 or target_run_id == initial_run_id:
        return False
    current_run = run
    seen: set[int] = set()
    for _ in range(20):
        current_run_id = int(current_run.get("id") or 0)
        if current_run_id <= 0 or current_run_id in seen:
            return False
        seen.add(current_run_id)
        dispatch_session_id = child_dispatch_session_id_from_run(current_run)
        if not dispatch_session_id:
            return False
        continuation = STORE.child_return_run_for_dispatch(
            project,
            file,
            parent_id=str(task.get("agentId") or ""),
            conversation_id=int(task.get("conversationId") or run.get("conversationId") or 0),
            dispatch_session_id=dispatch_session_id,
        )
        if not continuation:
            return False
        continuation_id = int(continuation.get("id") or 0)
        if continuation_id == target_run_id:
            return True
        if not is_workflow_acceptance_candidate(continuation):
            return False
        current_run = continuation
    return False


def workflow_acceptance_task(
    project: str,
    file: str,
    run: dict[str, Any],
) -> tuple[dict[str, Any] | None, bool]:
    if not is_workflow_acceptance_candidate(run):
        return None, False
    linked = TASK_LEDGER.find_by_run(STORE.safe_project_name(project), int(run["id"]))
    if is_workflow_acceptance_terminal(project, file, run, linked):
        return linked, False
    task_id = str(run.get("delegatedTaskId") or "").strip()
    candidate = TASK_LEDGER.get_task(task_id) if task_id else None
    if is_workflow_acceptance_terminal(project, file, run, candidate):
        return candidate, False
    if task_relink_supersedes_workflow_acceptance(project, file, run, candidate):
        return candidate, True
    return None, False


def require_terminal_task_projection(
    task: dict[str, Any] | None,
    run: dict[str, Any],
    target_revision: int,
) -> dict[str, Any]:
    if task is None:
        raise RuntimeError("terminal run has no linked task projection")
    if is_workflow_acceptance_terminal(
        str(task.get("project") or ""),
        str(task.get("file") or ""),
        run,
        task,
    ):
        projection = codex_run_projection_payload(
            run,
            workflow_acceptance=True,
        )
        task_status = str(task.get("status") or "")
        if task_status not in {"running", "stalled", "cancelled"}:
            raise RuntimeError(
                f"workflow acceptance task has invalid status {task_status}"
            )
        if (
            str(task.get("runtimeState") or "") != "completed"
            or bool(task.get("processRunning"))
            or str(task.get("connectionState") or "") != "stopped"
            or str(projection.get("runtimeState") or "") != "completed"
            or bool(projection.get("processRunning"))
            or str(projection.get("connectionState") or "") != "stopped"
        ):
            raise RuntimeError("workflow acceptance projection is not durably stopped")
        projected_revision = int(task.get("runtimeSourceRevision") or 0)
        if projected_revision != int(target_revision):
            raise RuntimeError(
                f"workflow acceptance revision {projected_revision} does not equal {int(target_revision)}"
            )
        return task
    run_status = str(run.get("status") or "")
    expected_statuses = {
        "completed": {"completed_unreviewed", "accepted", "returned"},
        "failed": {"failed"},
        "cancelled": {"cancelled"},
    }.get(run_status, set())
    task_status = str(task.get("status") or "")
    if not expected_statuses or task_status not in expected_statuses:
        raise RuntimeError(
            "terminal task projection is not terminal "
            f"(runStatus={run_status}, taskStatus={task_status})"
        )
    projected_revision = int(task.get("runtimeSourceRevision") or 0)
    if projected_revision < int(target_revision):
        raise RuntimeError(
            f"task projection revision {projected_revision} is behind {int(target_revision)}"
        )
    return task


def reconcile_terminal_consumers(
    project: str,
    file: str,
    *,
    run_id: int | None = None,
    source: str = "codex-terminal-reconcile",
    display: dict[str, Any] | None = None,
    recover_display: bool = False,
) -> dict[str, Any]:
    """Drain the durable terminal outbox without creating another state writer.

    Projection, report and display acknowledgements live on the committed
    terminal revision.  A failed consumer remains pending for a later monitor
    pass.  Application callers may provide the transformed final display;
    monitor/startup callers only fall back to raw output after the run is no
    longer owned by the bridge or its recorded process.
    """
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    if run_id is not None:
        item = STORE.get_terminal_consumer(project, int(run_id))
        consumers = [item] if isinstance(item, dict) else []
    else:
        consumers = STORE.list_pending_terminal_consumers(project, safe_file, limit=2000)
    results: list[dict[str, Any]] = []
    for consumer in consumers:
        current_run = consumer.get("run") if isinstance(consumer.get("run"), dict) else {}
        current_run_id = int(consumer.get("runId") or current_run.get("id") or 0)
        target_revision = int(consumer.get("targetRevision") or current_run.get("stateRevision") or 0)
        document_name = STORE.safe_powan_name(
            str(consumer.get("documentName") or current_run.get("documentName") or safe_file)
        )
        pending = set(str(value) for value in (consumer.get("pendingConsumers") or []))
        projection_acknowledged = int(consumer.get("projectionRevision") or 0) >= target_revision
        workflow_task, workflow_superseded = workflow_acceptance_task(
            project,
            document_name,
            current_run,
        )
        workflow_acceptance = workflow_task is not None
        item_result: dict[str, Any] = {
            "runId": current_run_id,
            "revision": target_revision,
            "projection": (
                "already_acknowledged" if not consumer.get("projectionPending") else "pending"
            ),
            "report": "already_acknowledged" if not consumer.get("reportPending") else "pending",
            "display": (
                str(consumer.get("displayState") or "not-pending")
                if not consumer.get("displayPending")
                else "pending"
            ),
            "message": None,
            "errors": [],
        }

        if "projection" in pending:
            try:
                linked_task = (
                    workflow_task
                    if workflow_acceptance
                    else TASK_LEDGER.find_by_run(safe_project, current_run_id)
                )
                if linked_task is None:
                    raise RuntimeError("terminal run has no linked task projection")
                if workflow_superseded:
                    projected_task = linked_task
                    projection_reason = "superseded_by_relinked_continuation"
                else:
                    projected_task = TASK_LEDGER.apply_run_projection(
                        safe_project,
                        codex_run_projection_payload(
                            current_run,
                            workflow_acceptance=workflow_acceptance,
                        ),
                        source=f"{source}:projection",
                    )
                    require_terminal_task_projection(projected_task, current_run, target_revision)
                    projection_reason = "projected"
                if workflow_acceptance:
                    workflow_task = projected_task
                acknowledgement = STORE.acknowledge_terminal_consumer(
                    project,
                    current_run_id,
                    "projection",
                    expected_revision=target_revision,
                )
                if not acknowledgement.get("applied") and acknowledgement.get("reason") != "already_acknowledged":
                    raise RuntimeError(f"projection acknowledgement failed: {acknowledgement}")
                item_result["projection"] = str(acknowledgement.get("reason") or "acknowledged")
                projection_acknowledged = True
                log_server_event(
                    "info",
                    "codex-terminal-consumer-committed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "projection",
                        "taskId": linked_task.get("taskId"),
                        "workflowAcceptance": workflow_acceptance,
                        "consumerDisposition": projection_reason,
                        "source": source,
                    },
                )
            except Exception as exc:
                item_result["projection"] = "pending"
                item_result["errors"].append({"consumer": "projection", "error": repr(exc)})
                log_server_event(
                    "error",
                    "codex-terminal-consumer-failed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "projection",
                        "source": source,
                        "error": repr(exc),
                    },
                )

        if "report" in pending and projection_acknowledged:
            try:
                if workflow_acceptance:
                    linked_task = workflow_task
                    if linked_task is None:
                        raise RuntimeError("workflow acceptance has no durable task lineage")
                    if not workflow_superseded:
                        require_terminal_task_projection(
                            linked_task,
                            current_run,
                            target_revision,
                        )
                    report_disposition = "interim_acceptance_intentionally_skipped"
                else:
                    linked_task = TASK_LEDGER.find_by_run(safe_project, current_run_id)
                    require_terminal_task_projection(linked_task, current_run, target_revision)
                    linked_task = sync_terminal_task_report(project, current_run)
                    require_terminal_task_projection(linked_task, current_run, target_revision)
                    output_text = str(current_run.get("outputText") or "")
                    error_text = str(current_run.get("errorText") or "")
                    if output_text or error_text:
                        report = TASK_LEDGER.get_report(str(linked_task.get("taskId") or ""))
                        if report is None:
                            raise RuntimeError("terminal report was not persisted")
                        if (
                            str(report.get("reportText") or "") != output_text
                            or str(report.get("reportError") or "") != error_text
                        ):
                            raise RuntimeError("terminal report content does not match committed run")
                    report_disposition = "final_report_persisted"
                acknowledgement = STORE.acknowledge_terminal_consumer(
                    project,
                    current_run_id,
                    "report",
                    expected_revision=target_revision,
                )
                if not acknowledgement.get("applied") and acknowledgement.get("reason") != "already_acknowledged":
                    raise RuntimeError(f"report acknowledgement failed: {acknowledgement}")
                item_result["report"] = str(acknowledgement.get("reason") or "acknowledged")
                log_server_event(
                    "info",
                    "codex-terminal-consumer-committed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "report",
                        "taskId": linked_task.get("taskId"),
                        "workflowAcceptance": workflow_acceptance,
                        "consumerDisposition": report_disposition,
                        "source": source,
                    },
                )
            except Exception as exc:
                item_result["report"] = "pending"
                item_result["errors"].append({"consumer": "report", "error": repr(exc)})
                log_server_event(
                    "error",
                    "codex-terminal-consumer-failed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "report",
                        "source": source,
                        "error": repr(exc),
                    },
                )
        elif "report" in pending:
            item_result["report"] = "pending"
            log_server_event(
                "warn",
                "codex-terminal-consumer-deferred",
                {
                    "project": safe_project,
                    "file": document_name,
                    "runId": current_run_id,
                    "revision": target_revision,
                    "consumer": "report",
                    "dependency": "projection",
                    "source": source,
                },
            )

        display_request = display if run_id is not None and int(run_id) == current_run_id else None
        if (
            "display" in pending
            and display_request is None
            and recover_display
            and not terminal_consumer_process_is_active(project, document_name, current_run)
        ):
            display_request = terminal_consumer_recovery_display(consumer)
        if "display" in pending and isinstance(display_request, dict):
            try:
                if not projection_acknowledged:
                    raise RuntimeError("terminal display requires acknowledged projection")
                terminal_event = str(
                    consumer.get("terminalEvent") or current_run.get("terminalEvent") or ""
                )
                expected_kind = {
                    "turn.completed": "assistant_reply",
                    "turn.failed": "codex_failed",
                    "turn.cancelled": "codex_cancelled",
                    "turn.timeout": "codex_timeout",
                }.get(terminal_event)
                display_kind = str(display_request.get("kind") or "")
                display_role = str(display_request.get("role") or "system")
                expected_role = "assistant" if terminal_event == "turn.completed" else "system"
                if not expected_kind or display_kind != expected_kind or display_role != expected_role:
                    raise RuntimeError(
                        "terminal display contract mismatch "
                        f"(event={terminal_event}, kind={display_kind}, role={display_role}, "
                        f"expectedKind={expected_kind}, expectedRole={expected_role})"
                    )
                if workflow_acceptance:
                    linked_task = workflow_task
                    if linked_task is None:
                        raise RuntimeError("workflow acceptance display has no durable task lineage")
                    if not workflow_superseded:
                        linked_task = require_terminal_task_projection(
                            linked_task,
                            current_run,
                            target_revision,
                        )
                else:
                    linked_task = TASK_LEDGER.find_by_run(safe_project, current_run_id)
                    linked_task = require_terminal_task_projection(
                        linked_task,
                        current_run,
                        target_revision,
                    )
                display_result = STORE.commit_terminal_display_once(
                    project,
                    document_name,
                    current_run_id,
                    expected_revision=target_revision,
                    role=str(display_request.get("role") or "system"),
                    text=str(display_request.get("text") or ""),
                    source=str(display_request.get("source") or source),
                    kind=str(display_request.get("kind") or "run_terminal_final"),
                    task_id=str((linked_task or {}).get("taskId") or ""),
                    metadata=(
                        display_request.get("metadata")
                        if isinstance(display_request.get("metadata"), dict)
                        else None
                    ),
                )
                if display_result.get("displayState") not in {"ready", "suppressed"}:
                    raise RuntimeError(f"terminal display commit failed: {display_result}")
                item_result["display"] = str(display_result.get("reason") or "displayed")
                item_result["message"] = display_result.get("message")
                log_server_event(
                    "info",
                    "codex-terminal-consumer-committed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "nodeId": current_run.get("powanId"),
                        "conversationId": current_run.get("conversationId"),
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "display",
                        "displayPolicy": consumer.get("displayPolicy"),
                        "displayState": display_result.get("displayState"),
                        "workflowAcceptance": workflow_acceptance,
                        "consumerDisposition": (
                            "superseded_by_relinked_continuation"
                            if workflow_superseded
                            else "displayed"
                        ),
                        "messageId": (display_result.get("message") or {}).get("id"),
                        "created": bool(display_result.get("created")),
                        "source": source,
                    },
                )
                if display_result.get("created") and isinstance(display_result.get("message"), dict):
                    display_message = display_result["message"]
                    display_kind = str(display_message.get("kind") or display_request.get("kind") or "")
                    display_source = str(display_message.get("source") or display_request.get("source") or source)
                    if conversation_event_should_discord(display_kind, source=display_source):
                        fanout_powan_conversation_text_to_discord(
                            project=project,
                            file=document_name,
                            node_id=str(current_run.get("powanId") or ""),
                            receiver_label=str(
                                display_request.get("receiverLabel")
                                or terminal_consumer_receiver_label(project, document_name, current_run)
                            ),
                            text=str(display_message.get("text") or ""),
                            reason=f"conversation-event:{display_kind}",
                        )
            except Exception as exc:
                item_result["display"] = "pending"
                item_result["errors"].append({"consumer": "display", "error": repr(exc)})
                log_server_event(
                    "error",
                    "codex-terminal-consumer-failed",
                    {
                        "project": safe_project,
                        "file": document_name,
                        "runId": current_run_id,
                        "revision": target_revision,
                        "consumer": "display",
                        "source": source,
                        "error": repr(exc),
                    },
                )
        elif "display" in pending:
            item_result["display"] = "pending"
        results.append(item_result)
    return {
        "project": safe_project,
        "file": safe_file,
        "consumerCount": len(results),
        "errorCount": sum(len(item["errors"]) for item in results),
        "results": results,
    }


def terminal_reconciliation_message(result: dict[str, Any]) -> dict[str, Any] | None:
    for item in result.get("results", []):
        if isinstance(item, dict) and isinstance(item.get("message"), dict):
            return item["message"]
    return None


def finalize_agent_run_state(
    *,
    project: str,
    file: str,
    run_id: int,
    status: str,
    terminal_event: str,
    prompt_payload: dict[str, Any],
    output_text: str = "",
    error_text: str = "",
) -> dict[str, Any]:
    current = STORE.get_agent_run(project, int(run_id))
    if current is None:
        raise HTTPException(status_code=404, detail="Agent run not found")
    runtime = current.get("runtime") if isinstance(current.get("runtime"), dict) else {}
    attempts = STORE.list_codex_run_attempts(project, int(run_id))
    attempt_no = max(
        [int(item.get("attemptNo") or 1) for item in attempts]
        or [int(runtime.get("attemptNo") or 1)]
    )
    existing_terminal = str(current.get("terminalEvent") or "").strip()
    if existing_terminal and existing_terminal != str(terminal_event or "").strip():
        log_server_event(
            "warn",
            "codex-state-transition-rejected",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "runId": int(run_id),
                "taskId": (TASK_LEDGER.find_by_run(STORE.safe_project_name(project), int(run_id)) or {}).get("taskId"),
                "attemptNo": attempt_no,
                "source": "application-finalize",
                "stateEvent": "run.terminal",
                "terminalCandidate": terminal_event,
                "terminalEvent": terminal_event,
                "revision": current.get("stateRevision"),
                "applied": False,
                "reason": "first-terminal-already-committed",
                "before": {"status": current.get("status"), "terminal": existing_terminal},
                "after": {"status": current.get("status"), "terminal": existing_terminal},
                "pid": current.get("pid"),
                "processRunning": False,
                "outputLength": len(output_text),
                "errorLength": len(error_text),
            },
        )
        full_run = current
    elif (
        existing_terminal
        and str(current.get("outputText") or "") == str(output_text or "")
        and str(current.get("errorText") or "") == str(error_text or "")
        and str(current.get("status") or "") == str(status or "")
    ):
        full_run = current
    else:
        observation = {
            "stateEvent": "run.terminal",
            "runtimeState": status,
            "attemptNo": attempt_no,
            "terminalCandidate": terminal_event,
            "terminalEvent": terminal_event,
            "terminalEventAt": current.get("terminalAt") or datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "outputPath": str(current.get("outputPath") or runtime.get("outputPath") or ""),
            "outputState": "ready" if output_text else "empty",
            "outputText": output_text,
            "errorText": error_text,
            "processCreationMarker": str(
                current.get("processCreationMarker") or runtime.get("processCreationMarker") or ""
            ),
            "threadId": str(prompt_payload.get("threadId") or current.get("threadId") or ""),
            "resumed": bool(prompt_payload.get("resumed")),
            "earlyCompleted": bool(prompt_payload.get("earlyCompleted")),
            "earlyCompleteReason": str(prompt_payload.get("earlyCompleteReason") or ""),
            "logicalCompleted": bool(prompt_payload.get("logicalCompleted")),
            "statusReason": error_text if status in {"failed", "cancelled"} else "",
        }
        transition = apply_codex_state_observation(
            project=project,
            file=file,
            run_id=int(run_id),
            observation=observation,
            source="application-finalize",
        )
        full_run = transition.get("run") if isinstance(transition.get("run"), dict) else current
    # Terminal projection/report are drained by the single outbox reconciler.
    # The application supplies the final transformed display through that same
    # reconciler after this function returns.
    return full_run


def terminate_owned_agent_run_process(run: dict[str, Any], pid: int) -> dict[str, Any]:
    """Stop only the process that can be tied to this exact recorded run."""
    clean_pid = int(pid)
    runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
    recorded_pid = run.get("pid") if run.get("pid") is not None else runtime.get("pid")
    marker = str(run.get("processCreationMarker") or runtime.get("processCreationMarker") or "").strip()
    if recorded_pid is None or int(recorded_pid) != clean_pid or not marker:
        return {
            "pid": clean_pid,
            "treeKill": False,
            "ownershipVerified": False,
            "reason": "missing-recorded-pid-marker",
            "recordedPid": int(recorded_pid) if recorded_pid is not None else None,
            "expectedCreationMarker": marker,
        }
    if not CODEX_BRIDGE.is_pid_running(clean_pid):
        return {
            "pid": clean_pid,
            "alreadyExited": True,
            "ownershipVerified": False,
            "expectedCreationMarker": marker,
        }
    return CODEX_BRIDGE.terminate_owned_pid(clean_pid, marker)

def reconcile_running_agent_runs(
    project: str,
    file: str,
    *,
    node_id: str | None = None,
    conversation_id: int | None = None,
    startup: bool = False,
) -> list[dict[str, Any]]:
    """Run one explicit/background state-monitor pass for a document.

    The monitor observes bridge/PID state, but every mutation enters
    apply_codex_state_observation. Canvas reads only the task-ledger projection.
    """
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    # Terminal consumer debt is independent from active execution.  Drain it
    # before inspecting bridge/PID state so a completed run can be repaired
    # even when neither the task nor the process remains active.
    reconcile_terminal_consumers(
        project,
        safe_file,
        source="codex-state-monitor:terminal-outbox",
        recover_display=True,
    )
    active_tasks = TASK_LEDGER.list_tasks(
        statuses=["queued", "running", "stalled"],
        project=safe_project,
        document_name=safe_file,
        limit=2000,
    )
    runs_by_id: dict[int, dict[str, Any]] = {}
    tasks_by_run: dict[int, dict[str, Any]] = {}

    def task_matches(task: dict[str, Any]) -> bool:
        if node_id and str(task.get("agentId") or "") != str(node_id):
            return False
        if conversation_id is not None and int(task.get("conversationId") or 0) != int(conversation_id):
            return False
        return True

    def observe_orphan_task(task: dict[str, Any], reason: str, source: str) -> None:
        apply_codex_state_observation(
            project=project,
            file=safe_file,
            run_id=None,
            task_id=str(task.get("taskId") or ""),
            observation={
                "stateEvent": "monitor.missing",
                "runtimeState": "failed",
                "taskStatus": "failed",
                "expectedRevision": int(task.get("runtimeSourceRevision") or 0),
                "terminalCandidate": "turn.failed",
                "terminalEvent": "turn.failed",
                "terminalEventAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "pid": task.get("pid"),
                "processRunning": False,
                "connectionState": "stopped",
                "errorText": reason,
                "statusReason": reason,
            },
            source=source,
        )

    for task in active_tasks:
        if not task_matches(task):
            continue
        run_id = int(task.get("agentRunId") or 0)
        if run_id <= 0:
            if str(task.get("status") or "") == "queued" and not startup:
                continue
            observe_orphan_task(
                task,
                "Server restarted before the delegated task was linked to an agent run"
                if startup
                else "Running task has no linked agent run",
                "codex-state-monitor:unlinked-task",
            )
            continue
        run = STORE.get_agent_run(project, run_id)
        if run is None:
            observe_orphan_task(
                task,
                "Linked agent run no longer exists",
                "codex-state-monitor:missing-run",
            )
            continue
        runs_by_id[run_id] = run
        tasks_by_run[run_id] = task

    # Internal Codex work such as conversation summarization has no delegated
    # task. It still receives the same raw-state monitoring and terminal rules.
    for run in STORE.list_running_agent_runs(project, safe_file):
        if node_id and str(run.get("powanId") or "") != str(node_id):
            continue
        if conversation_id is not None and int(run.get("conversationId") or 0) != int(conversation_id):
            continue
        runs_by_id.setdefault(int(run["id"]), run)

    for run_id, initial_run in list(runs_by_id.items()):
        run = STORE.get_agent_run(project, run_id) or initial_run
        task = tasks_by_run.get(run_id)
        runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
        raw_status = str(run.get("status") or "").strip().lower()
        if raw_status in {"completed", "failed", "cancelled"}:
            # A legacy row may already have a terminal raw status while its
            # pre-contract terminal_event column is empty.  Terminal DB truth
            # must only be projected; it must never be reinterpreted as a
            # missing process and sent through another terminal transition.
            if task is not None:
                try:
                    TASK_LEDGER.apply_run_projection(
                        safe_project,
                        codex_run_projection_payload(
                            run,
                            workflow_acceptance=is_workflow_acceptance_terminal(
                                safe_project,
                                safe_file,
                                run,
                                task,
                            ),
                        ),
                        source="codex-state-monitor:raw-terminal-projection",
                    )
                except Exception as exc:
                    log_server_event(
                        "error",
                        "codex-state-monitor-terminal-projection-failed",
                        {
                            "project": safe_project,
                            "file": safe_file,
                            "runId": run_id,
                            "taskId": task.get("taskId"),
                            "error": repr(exc),
                        },
                    )
            continue
        # A top-level terminalEvent is the committed first-terminal-wins fact.
        # Its consumer debt was already drained at the start of this pass, so
        # never replay the nested runtime compatibility copy as a new
        # observation.  Doing so would increment stateRevision and recreate
        # the same outbox debt on every monitor pass (notably for workflow
        # acceptance tasks that intentionally remain active).
        if str(run.get("terminalEvent") or "").strip():
            continue
        legacy_terminal = str(runtime.get("terminalEvent") or "").strip()
        if legacy_terminal:
            output_path = str(run.get("outputPath") or runtime.get("outputPath") or "").strip()
            output_text = str(run.get("outputText") or "")
            if not output_text and output_path:
                try:
                    output_text = Path(output_path).read_text(encoding="utf-8").strip()
                except OSError:
                    output_text = ""
            apply_codex_state_observation(
                project=project,
                file=safe_file,
                run_id=run_id,
                observation={
                    "stateEvent": "run.terminal",
                    "runtimeState": codex_terminal_status(legacy_terminal),
                    "attemptNo": int(runtime.get("attemptNo") or 1),
                    "expectedRevision": int(run.get("stateRevision") or 0),
                    "terminalCandidate": legacy_terminal,
                    "terminalEvent": legacy_terminal,
                    "terminalEventAt": runtime.get("terminalEventAt"),
                    "outputPath": output_path,
                    "outputState": "ready" if output_text else (run.get("outputState") or "empty"),
                    "outputText": output_text,
                    "errorText": run.get("errorText") or "",
                    "processRunning": False,
                },
                source="codex-state-monitor:legacy-terminal",
            )
            continue

        attempts = STORE.list_codex_run_attempts(project, run_id)
        latest_attempt = attempts[-1] if attempts else None
        attempt_no = max(
            1,
            int((latest_attempt or {}).get("attemptNo") or runtime.get("attemptNo") or 1),
        )
        candidate = str((latest_attempt or {}).get("terminalCandidateEvent") or "").strip()
        current_revision = int(run.get("stateRevision") or 0)
        live_info = CODEX_BRIDGE.active_run_info(
            project=safe_project,
            document_name=safe_file,
            node_id=str(run.get("powanId") or (task or {}).get("agentId") or ""),
            run_id=run_id,
        )
        if live_info is not None:
            # The registry is ahead of process.started for a few milliseconds.
            # Never synthesize attempt identity before the Bridge persists it.
            if latest_attempt is None:
                try:
                    TASK_LEDGER.apply_run_projection(
                        safe_project,
                        codex_run_projection_payload(run),
                        source="codex-state-monitor:bridge-starting",
                    )
                except Exception as exc:
                    log_server_event(
                        "error",
                        "codex-state-monitor-starting-projection-failed",
                        {"project": safe_project, "file": safe_file, "runId": run_id, "error": repr(exc)},
                    )
                continue
            observed_process = bool(live_info.get("processRunning"))
            observed_pid = live_info.get("pid") or run.get("pid")
            if (
                str(run.get("status") or "") == "stalled"
                or str(runtime.get("connectionState") or "") != "connected"
                or bool(runtime.get("processRunning")) != observed_process
                or (observed_pid and int(run.get("pid") or 0) != int(observed_pid))
            ):
                apply_codex_state_observation(
                    project=project,
                    file=safe_file,
                    run_id=run_id,
                    observation={
                        "stateEvent": "monitor.reconnected",
                        "runtimeState": "running",
                        "attemptNo": attempt_no,
                        "expectedRevision": current_revision,
                        "pid": int(observed_pid) if observed_pid else None,
                        "processRunning": observed_process,
                        "connectionState": "connected",
                        "heartbeatAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                        "statusReason": "",
                    },
                    source="codex-state-monitor:bridge-active",
                )
            else:
                try:
                    TASK_LEDGER.apply_run_projection(
                        safe_project,
                        codex_run_projection_payload(run),
                        source="codex-state-monitor:bridge-active-idempotent",
                    )
                except Exception as exc:
                    log_server_event(
                        "error",
                        "codex-state-monitor-idempotent-projection-failed",
                        {"project": safe_project, "file": safe_file, "runId": run_id, "error": repr(exc)},
                    )
            continue

        try:
            created = datetime.fromisoformat(str(run.get("createdAt") or ""))
            now_value = datetime.now().astimezone()
            if created.tzinfo is None:
                created = created.replace(tzinfo=now_value.tzinfo)
            run_age_seconds = max(0.0, (now_value - created).total_seconds())
        except (TypeError, ValueError):
            run_age_seconds = CODEX_START_GRACE_SECONDS + 1

        pid = int(run.get("pid") or (latest_attempt or {}).get("pid") or 0)
        expected_marker = str(
            run.get("processCreationMarker")
            or (latest_attempt or {}).get("processCreationMarker")
            or runtime.get("processCreationMarker")
            or ""
        ).strip()
        verified_pid_alive = False
        if pid > 0 and expected_marker and CODEX_BRIDGE.is_pid_running(pid):
            snapshot = CODEX_BRIDGE.process_snapshot(pid)
            verified_pid_alive = str(snapshot.get("creationMarker") or "").strip() == expected_marker
            if not verified_pid_alive:
                log_server_event(
                    "warn",
                    "codex-state-monitor-process-identity-mismatch",
                    {
                        "project": safe_project,
                        "file": safe_file,
                        "runId": run_id,
                        "taskId": (task or {}).get("taskId"),
                        "processPid": pid,
                        "expectedMarker": expected_marker,
                        "observedMarker": str(snapshot.get("creationMarker") or ""),
                    },
                )
        if verified_pid_alive:
            cutoff = (
                datetime.now().astimezone() - timedelta(seconds=CODEX_STALL_SECONDS)
            ).isoformat(timespec="milliseconds")
            last_activity = str(run.get("heartbeatAt") or run.get("updatedAt") or run.get("createdAt") or "")
            stalled = bool(last_activity and last_activity < cutoff)
            state_event = "monitor.stalled" if stalled else "monitor.disconnected"
            reason = (
                f"PIDは一致していますが、{CODEX_STALL_SECONDS}秒以上、heartbeatまたはCodex進捗がありません。"
                if stalled
                else "Codexプロセスは一致していますが、現在のABCキャンバスとは接続されていません。"
            )
            if (
                str(runtime.get("connectionState") or "") != "disconnected"
                or not bool(runtime.get("processRunning"))
                or (stalled and str(run.get("status") or "") != "stalled")
            ):
                apply_codex_state_observation(
                    project=project,
                    file=safe_file,
                    run_id=run_id,
                    observation={
                        "stateEvent": state_event,
                        "runtimeState": "stalled" if stalled else str(run.get("status") or "running"),
                        "attemptNo": attempt_no,
                        "expectedRevision": current_revision,
                        "pid": pid,
                        "processCreationMarker": expected_marker,
                        "processRunning": True,
                        "connectionState": "disconnected",
                        "heartbeatAt": run.get("heartbeatAt") or runtime.get("heartbeatAt"),
                        "stalledAt": datetime.now().astimezone().isoformat(timespec="milliseconds") if stalled else None,
                        "statusReason": reason,
                    },
                    source=f"codex-state-monitor:{state_event}",
                )
            continue

        if str(run.get("status") or "") == "finalizing" and candidate:
            output_path = str(run.get("outputPath") or runtime.get("outputPath") or "").strip()
            output_text = ""
            if output_path:
                try:
                    output_text = Path(output_path).read_text(encoding="utf-8").strip()
                except OSError:
                    output_text = ""
            apply_codex_state_observation(
                project=project,
                file=safe_file,
                run_id=run_id,
                observation={
                    "stateEvent": "run.terminal",
                    "runtimeState": codex_terminal_status(candidate),
                    "attemptNo": attempt_no,
                    "expectedRevision": current_revision,
                    "terminalCandidate": candidate,
                    "terminalEvent": candidate,
                    "terminalEventAt": (latest_attempt or {}).get("terminalCandidateAt"),
                    "outputPath": output_path,
                    "outputState": "ready" if output_text else "empty",
                    "outputText": output_text,
                    "errorText": "" if candidate == "turn.completed" else f"Codex emitted {candidate} before monitor recovery.",
                    "processRunning": False,
                },
                source="codex-state-monitor:terminal-candidate-recovery",
            )
            continue

        if run_age_seconds <= CODEX_START_GRACE_SECONDS and str(run.get("status") or "") in {"starting", "running"}:
            try:
                TASK_LEDGER.apply_run_projection(
                    safe_project,
                    codex_run_projection_payload(run),
                    source="codex-state-monitor:start-grace",
                )
            except Exception as exc:
                log_server_event(
                    "error",
                    "codex-state-monitor-grace-projection-failed",
                    {"project": safe_project, "file": safe_file, "runId": run_id, "error": repr(exc)},
                )
            continue

        transition = apply_codex_state_observation(
            project=project,
            file=safe_file,
            run_id=run_id,
            observation={
                "stateEvent": "monitor.missing",
                "runtimeState": "failed",
                "attemptNo": attempt_no,
                "expectedRevision": current_revision,
                "terminalCandidate": "turn.failed",
                "terminalEvent": "turn.failed",
                "terminalEventAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "processRunning": False,
                "errorText": DEAD_CODEX_RUN_ERROR,
                "statusReason": DEAD_CODEX_RUN_ERROR,
            },
            source="codex-state-monitor:process-missing",
        )
        failed = transition.get("run") if isinstance(transition.get("run"), dict) else run
        if str(failed.get("status") or "") == "failed":
            STORE.fail_child_command_dispatches_for_run(
                project,
                str(failed.get("documentName") or safe_file),
                str(failed.get("powanId") or (task or {}).get("agentId") or ""),
                int(failed["conversationId"]) if failed.get("conversationId") is not None else None,
                DEAD_CODEX_RUN_ERROR,
            )
    # A monitor decision above may have committed a terminal after the first
    # outbox pass.  Drain that newly-created debt now; display recovery still
    # refuses to run while the bridge or its verified process is active.
    reconcile_terminal_consumers(
        project,
        safe_file,
        source="codex-state-monitor:terminal-outbox-final",
        recover_display=True,
    )
    return actual_active_agent_runs(
        safe_project,
        safe_file,
        node_id=node_id,
        conversation_id=conversation_id,
    )
def live_conversation_payload(
    project: str,
    file: str,
    node_id: str,
    conversation_id: int | None = None,
    *,
    limit: int | None = None,
    before_message_id: int | None = None,
) -> dict[str, Any]:
    if conversation_id is None:
        resolved_conversation_id = STORE.active_conversation_id(project, file, node_id)
    else:
        payload = STORE.conversation_messages_by_id(project, file, node_id, conversation_id)
        resolved_conversation_id = int(payload["conversationId"])
    active_run = next(
        iter(actual_active_agent_runs(
            project,
            file,
            node_id=node_id,
            conversation_id=resolved_conversation_id,
        )),
        None,
    )
    payload = STORE.conversation_messages_by_id(
        project,
        file,
        node_id,
        resolved_conversation_id,
        limit=limit,
        before_message_id=before_message_id,
    )
    payload["activeRun"] = active_run
    return payload


def powan_label_from_document(document: dict[str, Any], node_id: str | None) -> str:
    if not node_id:
        return "ユーザー"
    for node in document.get("nodes") or []:
        if isinstance(node, dict) and str(node.get("id") or "") == str(node_id):
            return str(node.get("title") or node.get("body") or "名前のないポワン").strip() or "名前のないポワン"
    return "名前のないポワン"


def powan_work_message(status: str, sender_label: str, receiver_label: str, source: str) -> str:
    status_labels = {
        "received": "受信",
        "working": "作業中",
        "completed": "完了",
        "delegated": "委譲",
        "failed": "失敗",
        "cancelled": "キャンセル",
    }
    return f"{sender_label} -> {receiver_label} / {status_labels.get(status, status)}"


def limit_prompt_text(text: Any, limit: int = 12000) -> str:
    value = str(text or "")
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    return f"{value[:limit]}\n... truncated {len(value) - limit} chars ..."


COMMAND_CHILD_SOURCES = {"command-children", "agent-command-children"}
COMMAND_TARGET_SOURCES = {"command-targets", "agent-command-targets"}
COMMAND_RETURN_SOURCES = {"command-child-return", "agent-command-child-return"}
AGENT_CONVERSATION_SOURCES = {"agent-ask-parent", "agent-reply-child"}
CHILD_COMMAND_SESSION_PATTERN = re.compile(r"\bchildcmd-[0-9a-f]{16,64}\b", re.IGNORECASE)


def delegated_task_id_from_run(run: dict[str, Any] | None) -> str:
    return str((run or {}).get("delegatedTaskId") or "").strip()


def pending_item_delegated_task_id(item: dict[str, Any]) -> str:
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    command_children = payload.get("commandChildren") if isinstance(payload.get("commandChildren"), dict) else {}
    return str(payload.get("taskId") or command_children.get("delegatedTaskId") or "").strip()


def incoming_kind_for_source(source: str) -> str:
    if source == "agent-ask-parent":
        return "child_question"
    if source == "agent-reply-child":
        return "parent_reply"
    if source in COMMAND_CHILD_SOURCES or source in COMMAND_TARGET_SOURCES:
        return "parent_command"
    if source in {"origin-workflow-retry", "origin-workflow-auto"}:
        return "parent_command"
    if source in COMMAND_RETURN_SOURCES:
        return "child_replies"
    if source in {"origin-report-judgement", "origin-report-judgement-retry"}:
        return "origin_report_judgement"
    if source in {"origin-report-promoted", "origin-report-unmet"}:
        return "origin_report"
    return "operator_message"


def incoming_allowed_action(source: str, *, continue_after_child_replies: bool = False) -> str:
    if source in {"origin-report-judgement", "origin-report-judgement-retry"}:
        return "must_judge_origin_report"
    if source == "agent-ask-parent":
        return "reply_child"
    if source == "agent-reply-child":
        return "continue_after_parent_reply"
    if source in COMMAND_RETURN_SOURCES and not continue_after_child_replies:
        return "read_only"
    return "may_command_children"


def route_nouns(agent_mode: bool = False) -> dict[str, str]:
    if agent_mode:
        return {
            "unit": "エージェント",
            "parent": "親エージェント",
            "child": "子エージェント",
            "target": "対象エージェント",
            "origin": "由来元エージェント",
            "downstream": "下流エージェント",
            "unnamed": "名前のないエージェント",
            "skill_tool": ".agents/skills/abc-agent/SKILL.md",
            "child_bundle": "子エージェント一括返答",
            "target_direct": "対象エージェント直接指示",
        }
    return {
        "unit": "ポワン",
        "parent": "親ポワン",
        "child": "子ポワン",
        "target": "対象ポワン",
        "origin": "由来元ポワン",
        "downstream": "下流ポワン",
        "unnamed": "名前のないポワン",
        "skill_tool": ".agents/skills/abc-powan/TOOL.md",
        "child_bundle": "子ポワン一括返答",
        "target_direct": "対象ポワン直接指示",
    }


def document_is_agent_mode(document: dict[str, Any]) -> bool:
    return document_uses_agent_mode(document)


def mode_node_label(node: dict[str, Any] | None, *, agent_mode: bool = False) -> str:
    fallback = route_nouns(agent_mode)["unnamed"]
    if not node:
        return fallback
    return str(node.get("title") or node.get("body") or fallback).strip() or fallback


def incoming_from_payload(source: str, sender_node_id: str | None, sender_label: str, *, agent_mode: bool = False) -> dict[str, Any]:
    if source == "agent-ask-parent":
        return {
            "kind": "child_agent",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source == "agent-reply-child":
        return {
            "kind": "parent_agent",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source in COMMAND_CHILD_SOURCES:
        return {
            "kind": "parent_agent" if agent_mode else "parent_powan",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source == "origin-workflow-auto":
        return {
            "kind": "origin_workflow",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source in COMMAND_TARGET_SOURCES:
        return {
            "kind": "origin_agent" if agent_mode else "origin_powan",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source in COMMAND_RETURN_SOURCES:
        return {
            "kind": "child_agent_bundle" if agent_mode else "child_powan_bundle",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source in {"origin-report-judgement", "origin-report-judgement-retry", "origin-report-promoted", "origin-report-unmet"}:
        return {
            "kind": "origin_route",
            "id": sender_node_id,
            "name": sender_label,
        }
    if source == "origin-workflow-retry":
        return {
            "kind": "origin_workflow",
            "id": sender_node_id,
            "name": sender_label,
        }
    return {
        "kind": "operator",
        "id": None,
        "name": "ユーザー",
    }


def incoming_system_instruction(kind: str, allowed_action: str, *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    if kind == "child_question":
        return "これは子エージェントから親エージェントへの質問・相談です。allowedAction=reply_child の範囲で、必要なら reply-child で直属の子へ返答してください。作業命令や完了報告フローとは混ぜないでください。"
    if kind == "parent_reply":
        return "これは親エージェントから子エージェントへの質問返答です。allowedAction=continue_after_parent_reply の範囲で返答を読み、自分に必要な作業だけ続けてください。作業完了報告として扱わないでください。"
    if kind == "parent_command":
        return f"これは上位または{nouns['origin']}からこの{nouns['unit']}への命令です。from.kind と body と originChain を見て処理してください。"
    if kind == "child_replies":
        if allowed_action == "may_command_children":
            return f"これは{nouns['child']}から{nouns['parent']}へ戻った返答通知です。commandChildren.continueAfterChildReplies=true により、必要なら子返答後も delegate で子への指示を続けられます。"
        return f"これは{nouns['child']}から{nouns['parent']}へ戻った返答通知です。allowedAction=read_only の範囲で、返答内容の確認と要約だけを行ってください。"
    if kind == "origin_report_judgement":
        return "これは由来つき報告の判定です。requiredJudgement を読み、指定されたJSONだけを返してください。"
    if kind == "origin_report":
        return "これは由来つき作業の上流または下流から届いた報告です。originChain を維持して処理してください。"
    return f"これはユーザーからこの{nouns['unit']}への入力です。"


def build_incoming_message_payload(
    *,
    source: str,
    text: str,
    sender_node_id: str | None,
    sender_label: str,
    receiver_node_id: str,
    receiver_label: str,
    conversation_id: int,
    user_message_id: int | None,
    continue_after_child_replies: bool = False,
    command_children_context: dict[str, Any] | None = None,
    agent_mode: bool = False,
) -> dict[str, Any]:
    kind = incoming_kind_for_source(source)
    allowed_action = incoming_allowed_action(
        source,
        continue_after_child_replies=continue_after_child_replies,
    )
    payload: dict[str, Any] = {
        "kind": kind,
        "source": "user" if kind == "operator_message" else source,
        "from": incoming_from_payload(source, sender_node_id, sender_label, agent_mode=agent_mode),
        "to": {
            "kind": "agent" if agent_mode else "powan",
            "id": receiver_node_id,
            "name": receiver_label,
            "conversationId": conversation_id,
            "messageId": user_message_id,
        },
        "body": text,
        "allowedAction": allowed_action,
        "systemInstruction": incoming_system_instruction(kind, allowed_action, agent_mode=agent_mode),
    }
    if command_children_context is not None:
        payload["commandChildren"] = {
            **command_children_context,
            "continueAfterChildReplies": bool(continue_after_child_replies),
        }
    if kind == "child_replies":
        payload["childReplies"] = []
    return payload


def child_reply_payloads(results: list[dict[str, Any]], *, agent_mode: bool = False) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    nouns = route_nouns(agent_mode)
    for result in results:
        assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
        agent_run = result.get("agentRun") if isinstance(result.get("agentRun"), dict) else None
        replies.append(
            {
                "from": {
                    "kind": "child_agent" if agent_mode else "child_powan",
                    "id": result.get("nodeId"),
                    "name": str(result.get("meaning") or nouns["unnamed"]),
                },
                "status": str(result.get("status") or "unknown"),
                "conversationId": result.get("conversationId"),
                "dispatchSessionId": result.get("dispatchSessionId"),
                "dispatchId": result.get("dispatchId"),
                "assistantMessageId": assistant_message.get("id") if assistant_message else None,
                "agentRunId": agent_run.get("id") if agent_run else None,
                "text": limit_prompt_text((assistant_message or {}).get("text") or "", 12000),
                "error": limit_prompt_text(result.get("error") or "", 4000),
            }
        )
    return replies


def child_result_should_return_to_parent(result: dict[str, Any]) -> bool:
    workflow_validation = result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {}
    if workflow_validation.get("required") and not workflow_validation.get("valid", True):
        return False
    if workflow_validation_waits_for_downstream(workflow_validation):
        return False
    if str(result.get("status") or "") == "delegated":
        return False
    if result.get("earlyCompleted") and str(result.get("earlyCompleteReason") or "") == "command_children_accepted":
        return False
    return True


def child_return_incoming_message(
    *,
    parent_id: str,
    parent_label: str,
    parent_conversation_id: int,
    parent_message_id: int | None,
    parent_text: str,
    results: list[dict[str, Any]],
    continue_after_child_replies: bool = False,
    dispatch_session_id: str = "",
    agent_mode: bool = False,
) -> dict[str, Any]:
    nouns = route_nouns(agent_mode)
    return_source = "agent-command-child-return" if agent_mode else "command-child-return"
    payload = build_incoming_message_payload(
        source=return_source,
        text=parent_text,
        sender_node_id=str(results[0].get("nodeId") or "") if len(results) == 1 else None,
        sender_label=nouns["child_bundle"],
        receiver_node_id=parent_id,
        receiver_label=parent_label,
        conversation_id=parent_conversation_id,
        user_message_id=parent_message_id,
        continue_after_child_replies=continue_after_child_replies,
        command_children_context={
            "dispatchSessionId": dispatch_session_id,
        },
        agent_mode=agent_mode,
    )
    payload["childReplies"] = child_reply_payloads(results, agent_mode=agent_mode)
    return payload


def normalize_origin_chain(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    chain: list[dict[str, Any]] = []
    for raw in value[:50]:
        if not isinstance(raw, dict):
            continue
        from_node = raw.get("from") if isinstance(raw.get("from"), dict) else {}
        to_node = raw.get("to") if isinstance(raw.get("to"), dict) else {}
        from_id = str(raw.get("fromId") or from_node.get("id") or "").strip()
        to_id = str(raw.get("toId") or to_node.get("id") or "").strip()
        if not from_id or not to_id:
            continue
        chain.append(
            {
                "schema": ORIGIN_CHAIN_SCHEMA,
                "fromId": from_id,
                "fromName": str(raw.get("fromName") or from_node.get("name") or "").strip(),
                "toId": to_id,
                "toName": str(raw.get("toName") or to_node.get("name") or "").strip(),
                "dispatchSessionId": str(raw.get("dispatchSessionId") or "").strip(),
                "dispatchId": raw.get("dispatchId"),
                "instruction": limit_prompt_text(raw.get("instruction") or "", 4000),
            }
        )
    return chain


def origin_hop(
    *,
    from_id: str,
    from_name: str,
    to_id: str,
    to_name: str,
    dispatch_session_id: str = "",
    dispatch_id: Any = None,
    instruction: str = "",
) -> dict[str, Any]:
    return {
        "schema": ORIGIN_CHAIN_SCHEMA,
        "fromId": str(from_id or "").strip(),
        "fromName": str(from_name or "").strip(),
        "toId": str(to_id or "").strip(),
        "toName": str(to_name or "").strip(),
        "dispatchSessionId": str(dispatch_session_id or "").strip(),
        "dispatchId": dispatch_id,
        "instruction": limit_prompt_text(instruction, 4000),
    }


def append_origin_hop(chain: Any, hop: dict[str, Any]) -> list[dict[str, Any]]:
    clean_chain = normalize_origin_chain(chain)
    if hop.get("fromId") and hop.get("toId"):
        clean_chain.append(hop)
    return clean_chain


def origin_upstream(chain: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not chain:
        return None
    hop = chain[-1]
    upstream_id = str(hop.get("fromId") or "").strip()
    if not upstream_id:
        return None
    return {
        "id": upstream_id,
        "name": str(hop.get("fromName") or "名前のないポワン").strip() or "名前のないポワン",
        "originChain": chain[:-1],
    }


def build_downstream_origin_reports(
    *,
    base_chain: list[dict[str, Any]],
    parent_id: str,
    parent_label: str,
    results: list[dict[str, Any]],
    dispatch_session_id: str,
) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    for result in results:
        child_id = str(result.get("nodeId") or "").strip()
        if not child_id:
            continue
        child_label = str(result.get("meaning") or "名前のないポワン").strip() or "名前のないポワン"
        assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
        report_text = str((assistant_message or {}).get("text") or result.get("error") or "").strip()
        report_chain = append_origin_hop(
            base_chain,
            origin_hop(
                from_id=parent_id,
                from_name=parent_label,
                to_id=child_id,
                to_name=child_label,
                dispatch_session_id=dispatch_session_id,
                dispatch_id=result.get("dispatchId"),
                instruction=str(result.get("instruction") or ""),
            ),
        )
        reports.append(
            {
                "childId": child_id,
                "childName": child_label,
                "status": str(result.get("status") or "unknown"),
                "conversationId": result.get("conversationId"),
                "dispatchSessionId": dispatch_session_id,
                "dispatchId": result.get("dispatchId"),
                "originChain": report_chain,
                "workflowValidation": result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {},
                "reportText": limit_prompt_text(report_text, 12000),
            }
        )
    return reports


def failed_origin_workflow_validation(workflow_value: Any, error_text: Any) -> dict[str, Any]:
    workflow = normalize_origin_workflow_context(workflow_value)
    if not workflow:
        return {}
    stage = str(workflow.get("stage") or "")
    clean_error = limit_prompt_text(error_text or "実行開始に失敗しました。", 4000)
    decision = {
        "stage": stage,
        "status": "unmet",
        "reason": "下流ポワンのCodex実行開始またはワークスペース展開に失敗しました。",
        "returnInstruction": (
            "実行開始に失敗しています。自分の作業ファイルと設計を確認し、"
            "同じPHASEを最初からやり直してください。子へ渡す場合は役割ごとに分解して送ってください。"
        ),
        "report": f"下流ポワンの実行開始に失敗しました。\n\n{clean_error}",
        "raw": {
            "status": "unmet",
            "error": clean_error,
        },
    }
    return {
        "required": True,
        "valid": True,
        "workflowId": workflow.get("workflowId"),
        "stage": stage,
        "workflow": workflow,
        "decision": decision,
    }


def origin_judgement_template() -> dict[str, Any]:
    return {
        "status": "achieved",
        "reason": "判定理由",
        "returnInstruction": "",
        "returnTargets": [],
        "directionProposal": "この判定者として次にどう進めるべきかの方向性提案",
        "report": "人間にそのまま見せる自由文の報告本文",
    }


def origin_assess_judgement_template() -> dict[str, Any]:
    return {
        "status": "possible",
        "reason": "可/不可の判定理由",
        "nextInstruction": "possible の時に次へ渡す具体的な指示。blocked の時は空でよい",
        "returnInstruction": "blocked の時に子へ戻す具体的な差し戻し指示。possible の時は空でよい",
        "returnTargets": [],
        "report": "人間にそのまま見せる自由文の判定報告本文",
    }


def origin_judgement_response_template(required_judgement: dict[str, Any]) -> dict[str, Any]:
    if str(required_judgement.get("judgementMode") or "") == "workflow_assess":
        return origin_assess_judgement_template()
    return origin_judgement_template()


def origin_judgement_objectives(required_judgement: dict[str, Any]) -> list[str]:
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list):
        return []
    objectives: list[str] = []
    seen: set[str] = set()
    for report in reports:
        if not isinstance(report, dict):
            continue
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
        objective = str(workflow.get("objective") or "").strip()
        if not objective or objective in seen:
            continue
        seen.add(objective)
        objectives.append(limit_prompt_text(objective, 1200))
    return objectives


def origin_judgement_text(
    *,
    report_text: str,
    required_judgement: dict[str, Any],
) -> str:
    attempt = int(required_judgement.get("attempt") or 1)
    max_attempts = int(required_judgement.get("maxAttempts") or ORIGIN_JUDGEMENT_MAX_ATTEMPTS)
    validation_error = str(required_judgement.get("validationError") or "").strip()
    if str(required_judgement.get("judgementMode") or "") == "workflow_assess":
        lines = [
            "由来つきワークフローの状況把握報告が戻りました。",
            "この報告を読んで、次へ進めるなら possible、差し戻すなら blocked で判定してください。",
            "",
            f"判定試行: {attempt}/{max_attempts}",
        ]
    else:
        lines = [
            "由来つき報告が戻りました。",
            "この報告を読んで、達成なら上流へ、未達なら下流へ返します。",
            "",
            f"判定試行: {attempt}/{max_attempts}",
        ]
    objectives = origin_judgement_objectives(required_judgement)
    if objectives:
        lines.extend(["", "元の要望:"])
        for index, objective in enumerate(objectives[:5], start=1):
            lines.append(f"{index}. {objective}")
        if len(objectives) > 5:
            lines.append(f"...他 {len(objectives) - 5} 件")
        lines.extend(
            [
                "",
                "この下流報告が元の要望に合っているか判断してください。",
                "元の要望に合っていない、または不足がある場合は未達として差し戻してください。",
            ]
        )
    if validation_error:
        lines.extend(["", "前回のJSONが不正でした。", validation_error])
    downstream_reports = required_judgement.get("downstreamReports")
    reports = downstream_reports if isinstance(downstream_reports, list) else []
    if str(required_judgement.get("judgementMode") or "") == "workflow_assess":
        lines.extend(
            [
                "",
                "status は possible か blocked のどちらかです。",
                "possible の時は nextInstruction に、次のプラン作成へ渡す具体的な指示を書いてください。",
                "blocked の時は returnInstruction に、子へ戻す具体的な差し戻し指示を書いてください。",
                "blocked の時は returnTargets に、差し戻しが必要な下流ポワンだけを書いてください。",
                "returnTargets は [{\"childId\":\"下流ポワンID\", \"reason\":\"この子へ戻す理由\"}] の形です。",
                "report には人間が読むための自由文報告を書いてください。",
                "",
                "--- 判定対象の下流返答 ---",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "status は achieved か unmet のどちらかです。",
                "unmet の時だけ returnInstruction に下流への具体的な差し戻し指示を書いてください。",
                "unmet の時は returnTargets に、差し戻しが必要な下流ポワンだけを書いてください。",
                "達成済み、または追加作業不要の下流ポワンは returnTargets に入れないでください。",
                "returnTargets は [{\"childId\":\"下流ポワンID\", \"reason\":\"この子へ戻す理由\"}] の形です。",
                "directionProposal には、判定者自身として次にどう進めるべきかを書いてください。",
                "report には人間が読むための自由文報告を書いてください。",
                "達成時の report には、何が終わったか、誰が何を担当したか、成果の要点を具体的に含めてください。",
                "未達時の report には、何が足りないか、誰へ何を戻すか、次に必要なことを具体的に含めてください。",
                "reason は短い判定根拠、directionProposal は今後の進め方、report はそのまま会話に表示する本文です。",
                "",
                "--- 差し戻し対象に使える下流返答 ---",
            ]
        )
    response_template = origin_judgement_response_template(required_judgement)
    if reports:
        for report in reports[:20]:
            if not isinstance(report, dict):
                continue
            child_id = str(report.get("childId") or "").strip()
            child_name = str(report.get("childName") or child_id or "名前のないポワン").strip()
            status_label = origin_result_status_label(report.get("status"))
            summary = compact_origin_report_text(report.get("reportText"), 320)
            lines.append(f"- childId: {child_id}")
            lines.append(f"  childName: {child_name}")
            lines.append(f"  status: {status_label}")
            if summary:
                lines.append(f"  report: {summary}")
            report_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
            report_decision = report_validation.get("decision") if isinstance(report_validation.get("decision"), dict) else {}
            server_verification = report_decision.get("serverVerification") if isinstance(report_decision.get("serverVerification"), dict) else {}
            if server_verification.get("required"):
                results = server_verification.get("results") or []
                passed_count = sum(1 for item in results if item.get("passed"))
                lines.append(
                    f"  サーバー機械検証: {'合格' if server_verification.get('passed') else '不合格'}（{passed_count}/{len(results)}）— この結果は実行済みの事実です"
                )
        if len(reports) > 20:
            lines.append(f"- 他 {len(reports) - 20} 件")
    else:
        lines.append("- 下流返答なし")
    lines.extend(
        [
            "",
            "返答は次のJSONだけにしてください。",
            json.dumps(response_template, ensure_ascii=False, indent=2),
            "",
            "--- 報告本文 ---",
            report_text.strip(),
        ]
    )
    return "\n".join(lines).strip()


def build_required_origin_judgement(
    *,
    judge_id: str,
    judge_label: str,
    origin_chain: list[dict[str, Any]],
    downstream_reports: list[dict[str, Any]],
    report_text: str,
    dispatch_session_id: str = "",
    attempt: int = 1,
    validation_error: str = "",
    previous_output: str = "",
    judgement_mode: str = "",
) -> dict[str, Any]:
    return {
        "schema": ORIGIN_JUDGEMENT_SCHEMA,
        "required": True,
        "attempt": int(attempt),
        "maxAttempts": ORIGIN_JUDGEMENT_MAX_ATTEMPTS,
        "judge": {
            "id": judge_id,
            "name": judge_label,
        },
        "upstream": origin_upstream(origin_chain),
        "originChain": normalize_origin_chain(origin_chain),
        "downstreamReports": downstream_reports,
        "dispatchSessionId": dispatch_session_id,
        "reportText": limit_prompt_text(report_text, 16000),
        "validationError": validation_error,
        "previousOutput": limit_prompt_text(previous_output, 4000),
        "judgementMode": str(judgement_mode or "").strip(),
        "responseFormat": origin_assess_judgement_template() if str(judgement_mode or "").strip() == "workflow_assess" else origin_judgement_template(),
    }


def attach_origin_judgement(
    incoming: dict[str, Any],
    *,
    required_judgement: dict[str, Any],
) -> dict[str, Any]:
    incoming["kind"] = "origin_report_judgement"
    incoming["allowedAction"] = "must_judge_origin_report"
    incoming["systemInstruction"] = incoming_system_instruction("origin_report_judgement", "must_judge_origin_report")
    incoming["originChain"] = normalize_origin_chain(required_judgement.get("originChain"))
    incoming["requiredJudgement"] = required_judgement
    return incoming


def strip_json_code_fence(text: str) -> str:
    clean = str(text or "").replace("\ufeff", "").strip()
    if not clean:
        return ""
    lines = clean.splitlines()
    if lines and lines[0].strip().lower() in {"json", "javascript", "js"}:
        clean = "\n".join(lines[1:]).strip()
        lines = clean.splitlines()
    if clean.startswith("```"):
        fence_end = clean.find("\n```", 3)
        if fence_end >= 0:
            fenced = clean[:fence_end].splitlines()
            return "\n".join(fenced[1:]).replace("\ufeff", "").strip()
        if len(lines) >= 2:
            return "\n".join(lines[1:]).replace("\ufeff", "").strip()
    fence_start = clean.find("```")
    if fence_start >= 0:
        fence_end = clean.find("\n```", fence_start + 3)
        if fence_end >= 0:
            fenced = clean[fence_start:fence_end].splitlines()
            if len(fenced) >= 2:
                return "\n".join(fenced[1:]).replace("\ufeff", "").strip()
    return clean


def loads_generated_json(text: str) -> Any:
    clean = strip_json_code_fence(text)
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for index, char in enumerate(clean):
            if char not in "{[":
                continue
            try:
                payload, _ = decoder.raw_decode(clean[index:])
                return payload
            except json.JSONDecodeError:
                continue
        raise


def normalize_origin_return_targets(value: Any) -> list[dict[str, str]]:
    if value is None or value == "":
        return []
    raw_items = value if isinstance(value, list) else [value]
    targets: list[dict[str, str]] = []
    for item in raw_items:
        if isinstance(item, dict):
            child_id = str(
                item.get("childId")
                or item.get("child_id")
                or item.get("targetId")
                or item.get("target_id")
                or item.get("nodeId")
                or item.get("id")
                or ""
            ).strip()
            child_name = str(
                item.get("childName")
                or item.get("child_name")
                or item.get("targetName")
                or item.get("target_name")
                or item.get("name")
                or item.get("title")
                or ""
            ).strip()
            reason = str(item.get("reason") or item.get("why") or item.get("instruction") or "").strip()
        else:
            child_id = str(item or "").strip()
            child_name = child_id
            reason = ""
        if child_id or child_name:
            targets.append(
                {
                    "childId": child_id,
                    "childName": child_name,
                    "reason": reason,
                }
            )
    return targets


def origin_return_target_label(target: dict[str, Any]) -> str:
    return str(target.get("childName") or target.get("childId") or "対象不明").strip()


def origin_return_target_matches_report(target: dict[str, Any], report: dict[str, Any]) -> bool:
    target_values = [
        str(target.get("childId") or "").strip(),
        str(target.get("childName") or "").strip(),
    ]
    report_values = [
        str(report.get("childId") or "").strip(),
        str(report.get("childName") or "").strip(),
    ]
    target_values = [value.casefold() for value in target_values if value]
    report_values = [value.casefold() for value in report_values if value]
    return any(target_value == report_value for target_value in target_values for report_value in report_values)


def select_origin_unmet_return_reports(
    reports: list[Any],
    decision: dict[str, Any],
) -> list[dict[str, Any]]:
    targets = decision.get("returnTargets")
    if not isinstance(targets, list) or not targets:
        return []
    selected: list[dict[str, Any]] = []
    for report in reports:
        if not isinstance(report, dict):
            continue
        matched_target = next(
            (target for target in targets if isinstance(target, dict) and origin_return_target_matches_report(target, report)),
            None,
        )
        if not matched_target:
            continue
        selected_report = dict(report)
        target_reason = str(matched_target.get("reason") or "").strip()
        if target_reason:
            selected_report["returnTargetReason"] = target_reason
        selected.append(selected_report)
    return selected


def validate_origin_return_targets(decision: dict[str, Any], required_judgement: dict[str, Any]) -> str:
    if decision.get("status") != "unmet":
        return ""
    reports_value = required_judgement.get("downstreamReports")
    reports = reports_value if isinstance(reports_value, list) else []
    targets = decision.get("returnTargets")
    if not isinstance(targets, list) or not targets:
        return "status が unmet の時は returnTargets に差し戻し対象の childId または childName を少なくとも1件入れてください。"
    if not reports:
        return "returnTargets が指定されていますが、差し戻し対象になる下流返答がありません。"
    unmatched = [
        origin_return_target_label(target)
        for target in targets
        if isinstance(target, dict) and not any(
            isinstance(report, dict) and origin_return_target_matches_report(target, report)
            for report in reports
        )
    ]
    if unmatched:
        return f"returnTargets に下流返答へ存在しない対象があります: {', '.join(unmatched)}。"
    if not select_origin_unmet_return_reports(reports, decision):
        return "returnTargets がどの下流返答にも一致しません。childId か childName を正確に指定してください。"
    return ""


def validate_origin_achieved_without_blockers(decision: dict[str, Any], required_judgement: dict[str, Any]) -> str:
    if decision.get("status") != "achieved":
        return ""
    reports_value = required_judgement.get("downstreamReports")
    reports = reports_value if isinstance(reports_value, list) else []
    blockers: list[str] = []
    for report in reports:
        if not isinstance(report, dict):
            continue
        status = str(report.get("status") or "").strip().lower()
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        if status in {"failed", "cancelled", "unmet", "delegated"} or workflow_validation_waits_for_downstream(workflow_validation):
            blockers.append(str(report.get("childName") or report.get("childId") or "下流ポワン").strip())
    if blockers:
        return (
            "失敗・未達・下流待ちの下流返答が残っているため achieved にはできません。"
            f"未達として returnTargets に戻す対象だけを書いてください: {', '.join(blockers[:12])}"
        )
    return ""


def parse_origin_assess_judgement_response(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    raw_status = str(payload.get("status") or payload.get("decision") or "").strip().lower()
    status_aliases = {
        "possible": "possible",
        "ok": "possible",
        "can": "possible",
        "可能": "possible",
        "可": "possible",
        "blocked": "blocked",
        "impossible": "blocked",
        "not_possible": "blocked",
        "not-possible": "blocked",
        "不可": "blocked",
        "不可能": "blocked",
    }
    status = status_aliases.get(raw_status, "")
    if not status:
        return None, "status は possible または blocked にしてください。"
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        return None, "reason が空です。"
    next_instruction = str(payload.get("nextInstruction") or payload.get("next_instruction") or "").strip()
    return_instruction = str(
        payload.get("returnInstruction")
        or payload.get("return_instruction")
        or payload.get("instruction")
        or ""
    ).strip()
    if status == "possible" and not next_instruction:
        return None, "status が possible の時は nextInstruction が必要です。"
    if status == "blocked" and not return_instruction:
        return None, "status が blocked の時は returnInstruction が必要です。"
    return_targets = normalize_origin_return_targets(
        payload.get("returnTargets")
        or payload.get("return_targets")
        or payload.get("returnTarget")
        or payload.get("return_target")
        or payload.get("targets")
        or payload.get("target")
    )
    if status == "blocked" and not return_targets:
        return None, "status が blocked の時は returnTargets に差し戻し対象の childId または childName を少なくとも1件入れてください。"
    if status == "possible":
        return_targets = []
    report = str(payload.get("report") or payload.get("humanReport") or payload.get("message") or "").strip()
    if len(report) < 20:
        return None, "report が短すぎます。人間に見せる判定報告を書いてください。"
    return {
        "status": status,
        "reason": reason,
        "nextInstruction": next_instruction,
        "returnInstruction": return_instruction,
        "returnTargets": return_targets,
        "directionProposal": next_instruction or return_instruction,
        "report": report,
        "raw": payload,
    }, ""


def parse_origin_judgement_response(text: str, required_judgement: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    clean = strip_json_code_fence(text)
    if not clean:
        return None, "返答が空です。"
    try:
        payload = loads_generated_json(clean)
    except json.JSONDecodeError as exc:
        return None, f"JSONとして読めません: {exc}"
    if not isinstance(payload, dict):
        return None, "JSONの最上位がobjectではありません。"
    if str((required_judgement or {}).get("judgementMode") or "") == "workflow_assess":
        return parse_origin_assess_judgement_response(payload)
    raw_status = str(payload.get("status") or payload.get("decision") or "").strip().lower()
    status_aliases = {
        "achieved": "achieved",
        "complete": "achieved",
        "completed": "achieved",
        "done": "achieved",
        "達成": "achieved",
        "完了": "achieved",
        "unmet": "unmet",
        "incomplete": "unmet",
        "not_achieved": "unmet",
        "not-achieved": "unmet",
        "未達": "unmet",
        "差し戻し": "unmet",
    }
    status = status_aliases.get(raw_status, "")
    if not status:
        return None, "status は achieved または unmet にしてください。"
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        return None, "reason が空です。"
    return_instruction = str(
        payload.get("returnInstruction")
        or payload.get("return_instruction")
        or payload.get("instruction")
        or ""
    ).strip()
    if status == "unmet" and not return_instruction:
        return None, "status が unmet の時は returnInstruction が必要です。"
    return_targets = normalize_origin_return_targets(
        payload.get("returnTargets")
        or payload.get("return_targets")
        or payload.get("returnTarget")
        or payload.get("return_target")
        or payload.get("targets")
        or payload.get("target")
    )
    if status == "unmet" and not return_targets:
        return None, "status が unmet の時は returnTargets に差し戻し対象の childId または childName を少なくとも1件入れてください。"
    if status == "achieved":
        return_targets = []
    direction_proposal = str(
        payload.get("directionProposal")
        or payload.get("direction_proposal")
        or payload.get("nextDirection")
        or payload.get("next_direction")
        or payload.get("proposal")
        or ""
    ).strip()
    if not direction_proposal:
        return None, "directionProposal が空です。判定者として次にどう進めるべきかを書いてください。"
    if len(direction_proposal) < 12:
        return None, "directionProposal が短すぎます。次の進め方が分かる文で書いてください。"
    report = str(
        payload.get("report")
        or payload.get("humanReport")
        or payload.get("finalReport")
        or payload.get("message")
        or ""
    ).strip()
    if not report:
        return None, "report が空です。人間に見せる自由文報告を書いてください。"
    if len(report) < 20:
        return None, "report が短すぎます。成果や不足点を人間が読める自由文で具体的に書いてください。"
    if compact_origin_report_text(report, 10000) == compact_origin_report_text(reason, 10000):
        return None, "report は reason のコピーではなく、読ませるための具体的な報告本文にしてください。"
    return {
        "status": status,
        "reason": reason,
        "returnInstruction": return_instruction,
        "returnTargets": return_targets,
        "directionProposal": direction_proposal,
        "report": report,
        "raw": payload,
    }, ""


def compact_origin_report_text(text: Any, limit: int = 220) -> str:
    clean = " ".join(line.strip() for line in str(text or "").splitlines() if line.strip())
    if len(clean) <= limit:
        return clean
    return f"{clean[:limit]}..."


def origin_result_status_label(status: Any) -> str:
    value = str(status or "").strip().lower()
    labels = {
        "achieved": "達成",
        "completed": "完了",
        "complete": "完了",
        "done": "完了",
        "delegated": "委譲",
        "accepted": "受付",
        "unmet": "未達",
        "failed": "失敗",
        "cancelled": "キャンセル",
    }
    return labels.get(value, str(status or "不明"))


def render_origin_judgement_decision_message(
    *,
    decision: dict[str, Any],
    required_judgement: dict[str, Any],
    receiver_label: str,
) -> str:
    achieved = decision.get("status") == "achieved"
    title = "達成" if achieved else "未達"
    judge = required_judgement.get("judge") if isinstance(required_judgement.get("judge"), dict) else {}
    judge_label = str(judge.get("name") or receiver_label or "名前のないポワン").strip()
    upstream = required_judgement.get("upstream") if isinstance(required_judgement.get("upstream"), dict) else None
    downstream_reports = required_judgement.get("downstreamReports")
    reports = downstream_reports if isinstance(downstream_reports, list) else []
    report_text = str(decision.get("report") or "").strip()
    lines = [
        f"由来つき作業: {title}",
        "",
        f"判定者: {judge_label}",
    ]
    if achieved:
        upstream_label = str((upstream or {}).get("name") or "").strip()
        lines.append(f"上げ先: {upstream_label or 'ここで完了'}")
    else:
        target_reports = select_origin_unmet_return_reports(reports, decision)
        return_targets = [
            str(report.get("childName") or report.get("childId") or "").strip()
            for report in target_reports
            if isinstance(report, dict)
        ]
        if not return_targets:
            return_targets = [
                origin_return_target_label(target)
                for target in decision.get("returnTargets", [])
                if isinstance(target, dict)
            ]
        return_targets = [target for target in return_targets if target]
        lines.append(f"差し戻し先: {', '.join(return_targets) if return_targets else '下流ポワン'}")

    if report_text:
        lines.extend(["", "報告:", report_text])

    direction_proposal = str(decision.get("directionProposal") or "").strip()
    if direction_proposal:
        lines.extend(["", "方向性提案:", direction_proposal])

    if reports:
        lines.extend(["", "下流からの返答:"])
        for report in reports[:10]:
            if not isinstance(report, dict):
                continue
            child_label = str(report.get("childName") or report.get("childId") or "名前のないポワン").strip()
            status_label = origin_result_status_label(report.get("status"))
            lines.append(f"- {child_label}: {status_label}")
            summary = compact_origin_report_text(report.get("reportText"), 260)
            if summary:
                lines.append(f"  {summary}")
        if len(reports) > 10:
            lines.append(f"- 他 {len(reports) - 10} 件")
    else:
        previous_report_text = compact_origin_report_text(required_judgement.get("reportText"), 320)
        lines.extend(["", "下流からの返答:", f"- {previous_report_text or '報告本文なし'}"])

    reason_label = "判定理由" if achieved else "未達理由"
    lines.extend(["", f"{reason_label}:", str(decision.get("reason") or "").strip()])
    return_instruction = str(decision.get("returnInstruction") or "").strip()
    if not achieved and return_instruction:
        lines.extend(["", "差し戻し指示:", return_instruction])
    return "\n".join(lines).strip()


def origin_judgement_assistant_display_text(
    *,
    raw_text: str,
    incoming_message: dict[str, Any],
    receiver_label: str,
) -> str:
    required = incoming_message.get("requiredJudgement") if isinstance(incoming_message.get("requiredJudgement"), dict) else {}
    if not required.get("required"):
        return raw_text
    decision, _ = parse_origin_judgement_response(raw_text, required)
    if not decision:
        return raw_text
    return render_origin_judgement_decision_message(
        decision=decision,
        required_judgement=required,
        receiver_label=receiver_label,
    )


def normalize_origin_workflow_context(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    workflow_id = str(value.get("workflowId") or value.get("workflow_id") or "").strip()
    stage = str(value.get("stage") or "").strip().lower()
    objective = str(value.get("objective") or "").strip()
    if not workflow_id or stage not in {"assess", "request-plan", "run-phase"} or not objective:
        return {}
    attempt = int(value.get("attempt") or 1)
    max_attempts = int(value.get("maxAttempts") or value.get("max_attempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    phase = value.get("phase") if isinstance(value.get("phase"), dict) else {}
    phases = value.get("phases") if isinstance(value.get("phases"), list) else []
    try:
        phase_index = int(value.get("phaseIndex") if value.get("phaseIndex") is not None else value.get("phase_index") or 0)
    except (TypeError, ValueError):
        phase_index = 0
    origin_chain = normalize_origin_chain(value.get("originChain"))
    return {
        "schema": ORIGIN_WORKFLOW_SCHEMA,
        "workflowId": workflow_id,
        "stage": stage,
        "objective": limit_prompt_text(objective, 4000),
        "phase": phase,
        "phases": phases,
        "phaseIndex": max(0, phase_index),
        "targetMode": str(value.get("targetMode") or value.get("target_mode") or "").strip(),
        "ownerId": str(value.get("ownerId") or value.get("owner_id") or "").strip(),
        "attempt": max(1, attempt),
        "maxAttempts": max(1, min(10, max_attempts)),
        "originChain": origin_chain,
    }


def origin_workflow_stage_label(stage: str) -> str:
    return {
        "assess": "状況把握",
        "request-plan": "プラン提出",
        "run-phase": "PHASE実行",
    }.get(str(stage or ""), str(stage or "workflow"))


def origin_workflow_expected_response_template(workflow: dict[str, Any]) -> dict[str, Any]:
    stage = str(workflow.get("stage") or "")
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
            "phasesNote": "phases は1件～10件程度の配列。各PHASEに checks（サーバーが機械実行する検証）を1件以上入れる。",
            "phases": [
                {
                    "id": "phase-1",
                    "title": "最初のPHASE名",
                    "goal": "このPHASEだけで達成すること",
                    "actions": ["実行する作業"],
                    "acceptance": "このPHASEの完了条件",
                    "checks": [
                        {"type": "command", "command": "終了コード0なら合格のコマンド"},
                        {"type": "file_exists", "path": "プロジェクト内の相対パス"},
                        {"type": "code_written", "title": "コードが保存されているべきポワン名"},
                    ],
                },
                {
                    "id": "phase-2",
                    "title": "次のPHASE名",
                    "goal": "このPHASEだけで達成すること",
                    "actions": ["実行する作業"],
                    "acceptance": "このPHASEの完了条件",
                    "checks": [
                        {"type": "command", "command": "終了コード0なら合格のコマンド"},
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


def origin_workflow_task_body(
    *,
    stage: str,
    objective: str,
    instruction: str,
    phase: dict[str, Any] | None = None,
    phase_index: int | None = None,
    phase_count: int | None = None,
    extra_instruction: str = "",
) -> dict[str, Any]:
    clean_stage = str(stage or "").strip()
    rules: list[str]
    if clean_stage == "assess":
        rules = [
            "状況把握だけを行う",
            "自分の意味、設計、コード、配下構造を確認する（調査は inspect-powan だけを使う）",
            "この目的を達成可能か判定する",
            "実装・コード保存・委譲・構造変更はしない",
        ]
    elif clean_stage == "request-plan":
        rules = [
            "プラン提出だけを行う",
            "実装・コード保存・委譲・構造変更はしない（調査は inspect-powan だけ）",
            "PHASEごとに分け、各PHASEの完了条件を書く",
            "各PHASEに checks（サーバーが実行する機械検証: file_exists / command / code_written）を1件以上入れる",
        ]
    else:
        rules = [
            "指定PHASEだけを実行する",
            "勝手に次PHASEへ進まない",
            "自分が実装担当の場合は、自分のコードや設計を変更してよい（write-code target=self）",
            "下流へ分担する時は delegate の mode=run-phase だけを使う",
            "統括役とその実行下請けの両方へ、同じPHASEを同時に送らない（統括役に渡すなら実行はその配下に任せる）",
            "delegate mode=chat での直接指示はしない",
            "子や対象へ指示を送っただけの場合は achieved ではなく status=delegated にする",
            "指示を送ったら、受付結果だけを返して終了する",
            "achieved は、このPHASEの実成果と検証結果がそろった時だけ使う",
            "completedOutputs と verification には、実際に作った成果と実際に確認した事実だけを書く",
        ]
    body: dict[str, Any] = {
        "task": "origin-workflow",
        "stage": clean_stage,
        "objective": objective,
        "instruction": instruction,
        "rules": rules,
    }
    if phase:
        body["phase"] = phase
    if phase_index is not None and phase_count is not None and phase_count > 0:
        body["phasePosition"] = {"index": phase_index, "count": phase_count}
    if extra_instruction.strip():
        body["extraInstruction"] = extra_instruction.strip()
    return body


PHASE_CHECK_TYPES = {"file_exists", "command", "code_written"}
PHASE_CHECK_LIMIT = 10
PHASE_CHECK_EXAMPLE = (
    '[{"type":"command","command":"サーバーが実行して終了コード0なら合格のコマンド"},'
    '{"type":"file_exists","path":"プロジェクト内の相対パス"},'
    '{"type":"code_written","title":"コードが保存されているべきポワン名"}]'
)


def normalize_phase_checks(raw_checks: Any, phase_label: str) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(raw_checks, list) or not raw_checks:
        return [], (
            f"{phase_label} には checks（サーバーが機械実行する検証）を1件以上入れてください。"
            f"形: {PHASE_CHECK_EXAMPLE}"
        )
    normalized: list[dict[str, Any]] = []
    for index, check in enumerate(raw_checks[:PHASE_CHECK_LIMIT], start=1):
        if not isinstance(check, dict):
            return [], f"{phase_label} checks[{index}] がobjectではありません。"
        check_type = str(check.get("type") or "").strip()
        if check_type not in PHASE_CHECK_TYPES:
            return [], f"{phase_label} checks[{index}] の type は file_exists / command / code_written のどれかにしてください。"
        if check_type == "file_exists":
            path = str(check.get("path") or "").strip()
            if not path:
                return [], f"{phase_label} checks[{index}] (file_exists) には path が必要です。"
            normalized.append({"type": check_type, "path": path})
        elif check_type == "command":
            command = str(check.get("command") or "").strip()
            if not command:
                return [], f"{phase_label} checks[{index}] (command) には command が必要です。"
            entry: dict[str, Any] = {"type": check_type, "command": command}
            cwd = str(check.get("cwd") or "").strip()
            if cwd:
                entry["cwd"] = cwd
            normalized.append(entry)
        else:
            target_keys = {
                key: check.get(key)
                for key in ("targetId", "childId", "title", "path")
                if check.get(key)
            }
            if not target_keys:
                return [], f"{phase_label} checks[{index}] (code_written) には targetId / title / path のどれかが必要です。"
            entry = {"type": check_type, **target_keys}
            try:
                min_chars = int(check.get("minChars") or 0)
            except (TypeError, ValueError):
                min_chars = 0
            if min_chars > 0:
                entry["minChars"] = min_chars
            normalized.append(entry)
    return normalized, ""


def parse_origin_workflow_response(text: str, workflow: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    stage = str(workflow.get("stage") or "")
    clean = strip_json_code_fence(text)
    if not clean:
        return None, "返答が空です。"
    try:
        payload = loads_generated_json(clean)
    except json.JSONDecodeError as exc:
        return None, f"JSONとして読めません: {exc}"
    if not isinstance(payload, dict):
        return None, "JSONの最上位がobjectではありません。"
    raw_status = str(payload.get("status") or "").strip().lower()
    status_aliases = {
        "possible": "possible",
        "can": "possible",
        "ok": "possible",
        "可能": "possible",
        "達成可能": "possible",
        "blocked": "blocked",
        "impossible": "blocked",
        "not_possible": "blocked",
        "not-possible": "blocked",
        "問題あり": "blocked",
        "不可能": "blocked",
        "planned": "planned",
        "plan": "planned",
        "計画": "planned",
        "achieved": "achieved",
        "completed": "achieved",
        "done": "achieved",
        "達成": "achieved",
        "完了": "achieved",
        "delegated": "delegated",
        "waiting": "delegated",
        "pending": "delegated",
        "sent": "delegated",
        "委譲": "delegated",
        "下流待ち": "delegated",
        "unmet": "unmet",
        "incomplete": "unmet",
        "未達": "unmet",
    }
    status = status_aliases.get(raw_status, "")
    reason = str(payload.get("reason") or "").strip()
    report = str(payload.get("report") or payload.get("humanReport") or payload.get("message") or "").strip()
    if not reason:
        return None, "reason が空です。"
    if len(report) < 20:
        return None, "report が短すぎます。人間に読ませる報告本文を書いてください。"
    if stage == "assess":
        if status not in {"possible", "blocked"}:
            return None, "状況把握の status は possible または blocked にしてください。"
        findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
        problems = payload.get("problems") if isinstance(payload.get("problems"), list) else []
        proposal = str(payload.get("proposal") or payload.get("directionProposal") or "").strip()
        if not findings and not problems:
            return None, "findings または problems を少なくとも1件入れてください。"
        if status == "blocked" and not proposal:
            return None, "blocked の時は proposal に方向性提案を書いてください。"
        return {
            "stage": "assess",
            "status": status,
            "reason": reason,
            "findings": findings,
            "problems": problems,
            "proposal": proposal,
            "report": report,
            "raw": payload,
        }, ""
    if stage == "request-plan":
        if status != "planned":
            return None, "プラン提出の status は planned にしてください。"
        phases = payload.get("phases")
        if not isinstance(phases, list) or not phases:
            return None, "phases は1件～10件程度の配列にしてください。"
        normalized_phases: list[dict[str, Any]] = []
        for index, phase in enumerate(phases, start=1):
            if not isinstance(phase, dict):
                return None, f"phases[{index}] がobjectではありません。"
            phase_id = str(phase.get("id") or f"phase-{index}").strip()
            title = str(phase.get("title") or "").strip()
            goal = str(phase.get("goal") or "").strip()
            acceptance = str(phase.get("acceptance") or phase.get("doneWhen") or "").strip()
            if not title or not goal:
                return None, f"phases[{index}] には title と goal が必要です。"
            if not acceptance:
                return None, f"phases[{index}] には acceptance が必要です。"
            checks, checks_error = normalize_phase_checks(phase.get("checks"), f"phases[{index}]")
            if checks_error:
                return None, checks_error
            actions = phase.get("actions") if isinstance(phase.get("actions"), list) else []
            normalized_phases.append(
                {
                    "id": phase_id,
                    "title": title,
                    "goal": goal,
                    "actions": actions,
                    "acceptance": acceptance,
                    "checks": checks,
                }
            )
        return {
            "stage": "request-plan",
            "status": status,
            "reason": reason,
            "phases": normalized_phases,
            "report": report,
            "raw": payload,
        }, ""
    if stage == "run-phase":
        if status not in {"achieved", "unmet", "delegated"}:
            return None, "PHASE結果の status は achieved、unmet、delegated のどれかにしてください。"
        return_instruction = str(
            payload.get("returnInstruction")
            or payload.get("return_instruction")
            or payload.get("instruction")
            or ""
        ).strip()
        downstream_pending = payload.get("downstreamPending") if isinstance(payload.get("downstreamPending"), list) else []
        delegated_flag = bool(payload.get("delegated") or payload.get("waitingForChildren") or downstream_pending)
        if status == "achieved" and delegated_flag:
            status = "delegated"
        completed_outputs = payload.get("completedOutputs") if isinstance(payload.get("completedOutputs"), list) else []
        verification = payload.get("verification") if isinstance(payload.get("verification"), list) else []
        if status == "unmet" and not return_instruction:
            return None, "unmet の時は returnInstruction に次の差し戻し指示を書いてください。"
        if status == "achieved" and not completed_outputs and not verification:
            return None, "achieved は「送信できた」ではなくPHASE実成果です。completedOutputs または verification を入れてください。子へ渡しただけなら status=delegated にしてください。"
        return {
            "stage": "run-phase",
            "status": status,
            "reason": reason,
            "returnInstruction": return_instruction,
            "report": report,
            "delegated": status == "delegated" or delegated_flag,
            "downstreamPending": downstream_pending,
            "completedOutputs": completed_outputs,
            "verification": verification,
            "raw": payload,
        }, ""
    return None, "originWorkflow.stage が不正です。"


def workflow_session_status_after_response(workflow: dict[str, Any], decision: dict[str, Any]) -> str:
    stage = str(workflow.get("stage") or "")
    status = str(decision.get("status") or "").strip()
    validation = {
        "required": True,
        "valid": True,
        "workflowId": workflow.get("workflowId"),
        "stage": stage,
        "workflow": workflow,
        "decision": decision,
    }
    if stage == "assess":
        return "assessed-possible" if status == "possible" else "assessed-blocked"
    if stage == "request-plan":
        return "planned" if status == "planned" else "accepted"
    if stage == "run-phase":
        if status == "delegated":
            return "delegated-waiting"
        if status == "unmet":
            return "phase-unmet"
        if next_origin_workflow_step(validation):
            return "phase-achieved"
        if str(decision.get("returnInstruction") or "").strip():
            return "waiting-parent-followup"
        return "completed"
    return "accepted"


def render_origin_workflow_display(decision: dict[str, Any], workflow: dict[str, Any], receiver_label: str) -> str:
    stage = str(workflow.get("stage") or "")
    title = origin_workflow_stage_label(stage)
    status = str(decision.get("status") or "")
    lines = [
        f"由来つきPHASEワークフロー: {title}",
        "",
        f"担当: {receiver_label}",
        f"状態: {status}",
        f"目的: {workflow.get('objective') or ''}",
        "",
        "報告:",
        str(decision.get("report") or "").strip(),
        "",
        f"理由: {decision.get('reason') or ''}",
    ]
    if stage == "assess":
        findings = decision.get("findings") if isinstance(decision.get("findings"), list) else []
        problems = decision.get("problems") if isinstance(decision.get("problems"), list) else []
        proposal = str(decision.get("proposal") or "").strip()
        if findings:
            lines.extend(["", "確認できたこと:"])
            lines.extend(f"- {item}" for item in findings[:10])
        if problems:
            lines.extend(["", "問題点:"])
            lines.extend(f"- {item}" for item in problems[:10])
        if proposal:
            lines.extend(["", "方向性提案:", proposal])
    elif stage == "request-plan":
        phases = decision.get("phases") if isinstance(decision.get("phases"), list) else []
        if phases:
            lines.extend(["", "PHASE:"])
            for phase in phases[:20]:
                if not isinstance(phase, dict):
                    continue
                lines.append(f"- {phase.get('id') or ''}: {phase.get('title') or ''}")
                lines.append(f"  goal: {phase.get('goal') or ''}")
                lines.append(f"  acceptance: {phase.get('acceptance') or ''}")
    elif stage == "run-phase":
        phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
        if phase:
            lines.extend(["", "対象PHASE:", f"{phase.get('id') or ''}: {phase.get('title') or phase.get('goal') or ''}"])
        if status == "delegated":
            downstream_pending = decision.get("downstreamPending") if isinstance(decision.get("downstreamPending"), list) else []
            lines.extend(["", "状態:", "下流ポワンへ渡して待機中。まだ上流へ達成として戻しません。"])
            if downstream_pending:
                lines.extend(["", "待機中の下流:"])
                lines.extend(f"- {item}" for item in downstream_pending[:20])
        completed_outputs = decision.get("completedOutputs") if isinstance(decision.get("completedOutputs"), list) else []
        verification = decision.get("verification") if isinstance(decision.get("verification"), list) else []
        if completed_outputs:
            lines.extend(["", "成果:"])
            lines.extend(f"- {item}" for item in completed_outputs[:20])
        if verification:
            lines.extend(["", "確認:"])
            lines.extend(f"- {item}" for item in verification[:20])
        server_verification = decision.get("serverVerification") if isinstance(decision.get("serverVerification"), dict) else {}
        if server_verification.get("required"):
            results = server_verification.get("results") or []
            passed_count = sum(1 for item in results if item.get("passed"))
            lines.extend(["", f"サーバー機械検証: {'合格' if server_verification.get('passed') else '不合格'}（{passed_count}/{len(results)}）"])
            lines.extend(format_verification_result_lines(server_verification)[:10])
        return_instruction = str(decision.get("returnInstruction") or "").strip()
        if return_instruction:
            lines.extend(["", "差し戻し指示:", return_instruction])
    return "\n".join(lines).strip()


def origin_workflow_instruction_text(
    *,
    stage: str,
    objective: str,
    phase: dict[str, Any] | None = None,
    phase_index: int | None = None,
    phase_count: int | None = None,
    extra_instruction: str = "",
) -> str:
    clean_stage = str(stage or "").strip()
    label = origin_workflow_stage_label(clean_stage)
    lines = [
        f"由来つきPHASEワークフロー: {label}",
        "",
        f"目的: {objective}",
        "",
    ]
    if clean_stage == "assess":
        lines.extend(
            [
                "状況把握だけを行ってください。",
                "自分の意味、設計、コード、配下構造を確認し、この目的を達成可能か判定してください。",
                "ここでは実装・コード保存・子ポワン命令は禁止です。",
            ]
        )
    elif clean_stage == "request-plan":
        lines.extend(
            [
                "プラン提出だけを行ってください。",
                "実装・コード保存・子ポワン命令は禁止です。",
                "PHASEごとに分け、各PHASEの完了条件を書いてください。",
            ]
        )
    else:
        lines.extend(
            [
                "指定PHASEだけを実行してください。",
                "勝手に次PHASEへ進まないでください。",
                "自分が実装担当の場合は、自分のコードや設計を変更してよいです。",
                "PHASE中に下流へ指示する時は origin-workflow しか使えません。",
                "command-children / command-targets で直接指示してはいけません。",
                "下流へ分担する場合だけ、子ポワンへ origin-workflow で由来つき指示を送ってください。",
                "子や対象へ指示を送っただけの場合は achieved ではなく status=delegated にしてください。",
                "achieved は、このPHASEの実成果と検証結果がそろった時だけ使ってください。",
                "子や対象へ指示を送ったら、受付結果を返してCodexを正常終了してください。",
            ]
        )
        if phase_index is not None and phase_count is not None and phase_count > 0:
            lines.append(f"PHASE位置: {phase_index + 1}/{phase_count}")
        if phase:
            lines.extend(["", "対象PHASE:", json.dumps(phase, ensure_ascii=False, indent=2)])
    if extra_instruction.strip():
        lines.extend(["", "追加指示:", extra_instruction.strip()])
    lines.extend(
        [
            "",
            "返答は次のJSONだけにしてください。",
            json.dumps(
                origin_workflow_expected_response_template({"stage": clean_stage}),
                ensure_ascii=False,
                indent=2,
            ),
        ]
    )
    return "\n".join(lines).strip()


def origin_workflow_assistant_display_text(
    *,
    raw_text: str,
    incoming_message: dict[str, Any],
    receiver_label: str,
) -> str:
    workflow = normalize_origin_workflow_context(incoming_message.get("originWorkflow"))
    if not workflow:
        return raw_text
    decision, _ = parse_origin_workflow_response(raw_text, workflow)
    if not decision:
        return raw_text
    return render_origin_workflow_display(decision, workflow, receiver_label)


def origin_workflow_retry_text(
    *,
    workflow: dict[str, Any],
    validation_error: str,
    previous_output: str,
) -> str:
    attempt = int(workflow.get("attempt") or 1)
    max_attempts = int(workflow.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    lines = [
        "由来つきPHASEワークフローの返答JSON形式が不正でした。",
        "実装・追加調査・子ポワン命令は行わず、直前の作業結果を正しいJSONだけで返し直してください。",
        "",
        f"段階: {origin_workflow_stage_label(str(workflow.get('stage') or ''))}",
        f"目的: {workflow.get('objective') or ''}",
        f"再試行: {attempt}/{max_attempts}",
    ]
    phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
    if phase:
        lines.extend(["", "対象PHASE:", json.dumps(phase, ensure_ascii=False, indent=2)])
    lines.extend(
        [
            "",
            "形式エラー:",
            validation_error,
            "",
            "返答は次のJSON形式だけにしてください。",
            json.dumps(origin_workflow_expected_response_template(workflow), ensure_ascii=False, indent=2),
            "",
            "--- 前回出力 ---",
            limit_prompt_text(previous_output, 4000),
        ]
    )
    return "\n".join(lines).strip()


def origin_workflow_allowed_actions_lines(workflow: dict[str, Any]) -> list[str]:
    stage = str(workflow.get("stage") or "").strip()
    if stage == "assess":
        return [
            "inspect-powanで自分・配下・対象の意味、設計、コード、状態を読む。",
            "目的に対して達成可能かを判定し、指定JSONだけで返す。",
        ]
    if stage == "request-plan":
        return [
            "inspect-powanで自分・配下・対象の意味、設計、コード、状態を読む。",
            "PHASEごとの計画を作り、指定JSONだけで返す。",
        ]
    return [
        "inspect-powanで自分・配下・対象の意味、設計、コード、状態を読む。",
        "自分が実装担当の場合は、自分のcodeや設計を保存する。",
        "下流へ指示する時はorigin-workflowだけを使う。",
        "複数の子へ渡す時は、各子ごとに role と successCriteria を分けて書く。",
        "指示受付後は受付結果だけを返してCodexを正常終了する。",
        "下流結果を受け取ったら、指定JSONのachieved/unmetだけでPHASE結果を返す。",
    ]


def origin_workflow_invalid_execution_retry_text(
    *,
    workflow: dict[str, Any],
) -> str:
    attempt = int(workflow.get("attempt") or 1)
    max_attempts = int(workflow.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    lines = [
        "由来つきPHASEワークフローの不正実行を検出しました。",
        "この再実行では、次の許可事項だけを行ってください。",
        "",
        f"段階: {origin_workflow_stage_label(str(workflow.get('stage') or ''))}",
        f"目的: {workflow.get('objective') or ''}",
        f"再試行: {attempt}/{max_attempts}",
        "",
        "許可されていること:",
    ]
    lines.extend(f"- {item}" for item in origin_workflow_allowed_actions_lines(workflow))
    phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
    if phase:
        lines.extend(["", "対象PHASE:", json.dumps(phase, ensure_ascii=False, indent=2)])
    lines.extend(
        [
            "",
            "返答は次のJSON形式だけにしてください。",
            json.dumps(origin_workflow_expected_response_template(workflow), ensure_ascii=False, indent=2),
        ]
    )
    return "\n".join(lines).strip()


PHASE_CHECK_COMMAND_TIMEOUT_SECONDS = 180


def resolve_phase_check_path(root: Path, relative: str) -> Path | None:
    try:
        target = (root / relative).resolve()
    except OSError:
        return None
    root_resolved = root.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        return None
    return target


def run_phase_verification_checks(project: str, file: str, phase: dict[str, Any]) -> dict[str, Any]:
    checks = phase.get("checks") if isinstance(phase.get("checks"), list) else []
    if not checks:
        return {"required": False, "passed": True, "results": []}
    root = STORE.project_root(project)
    document: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    for check in checks[:PHASE_CHECK_LIMIT]:
        if not isinstance(check, dict):
            continue
        check_type = str(check.get("type") or "")
        entry: dict[str, Any] = {"type": check_type, "passed": False, "detail": ""}
        try:
            if check_type == "file_exists":
                relative = str(check.get("path") or "")
                entry["target"] = relative
                target = resolve_phase_check_path(root, relative)
                if target is None:
                    entry["detail"] = "プロジェクト外のパスは検証できません"
                elif target.exists():
                    entry["passed"] = True
                    entry["detail"] = "存在確認OK"
                else:
                    entry["detail"] = f"ファイルがありません: {relative}"
            elif check_type == "command":
                command = str(check.get("command") or "")
                entry["target"] = command
                cwd = root
                relative_cwd = str(check.get("cwd") or "").strip()
                if relative_cwd:
                    sub = resolve_phase_check_path(root, relative_cwd)
                    if sub is not None and sub.is_dir():
                        cwd = sub
                completed = subprocess.run(
                    command,
                    shell=True,
                    cwd=str(cwd),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=PHASE_CHECK_COMMAND_TIMEOUT_SECONDS,
                )
                output_tail = f"{completed.stdout or ''}\n{completed.stderr or ''}".strip()[-1200:]
                entry["exitCode"] = completed.returncode
                entry["passed"] = completed.returncode == 0
                entry["detail"] = output_tail or f"exit {completed.returncode}"
            elif check_type == "code_written":
                if document is None:
                    document = STORE.load_document(project, file)
                selector = {
                    key: check.get(key)
                    for key in ("targetId", "childId", "title", "path")
                    if check.get(key)
                }
                node = resolve_powan_target(document, "", selector)
                min_chars = max(1, int(check.get("minChars") or 1))
                code = str(node.get("code") or "").strip()
                entry["target"] = powan_label(node)
                entry["passed"] = len(code) >= min_chars
                entry["detail"] = (
                    f"コード{len(code)}文字を確認"
                    if entry["passed"]
                    else f"コードが保存されていません（{len(code)}文字 < {min_chars}文字）"
                )
            else:
                entry["detail"] = f"未知のcheck type: {check_type}"
        except subprocess.TimeoutExpired:
            entry["detail"] = f"コマンドがタイムアウトしました（{PHASE_CHECK_COMMAND_TIMEOUT_SECONDS}秒）"
        except HTTPException as exc:
            entry["detail"] = f"検証対象の解決に失敗: {exc.detail}"
        except Exception as exc:
            entry["detail"] = f"検証実行エラー: {exc!r}"
        results.append(entry)
    return {
        "required": True,
        "passed": bool(results) and all(item["passed"] for item in results),
        "results": results,
    }


def format_verification_result_lines(verification: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for item in verification.get("results") or []:
        mark = "OK" if item.get("passed") else "NG"
        target = str(item.get("target") or "")
        detail = compact_console_text(str(item.get("detail") or ""), 300)
        lines.append(f"- [{mark}] {item.get('type')} {target}: {detail}")
    return lines


def origin_workflow_verification_retry_text(
    *,
    workflow: dict[str, Any],
    verification: dict[str, Any],
) -> str:
    attempt = int(workflow.get("attempt") or 1)
    max_attempts = int(workflow.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
    lines = [
        "PHASEの機械検証に失敗しました。",
        "あなたの返答は achieved でしたが、サーバーが checks を実行した結果、合格していません。",
        "",
        f"目的: {workflow.get('objective') or ''}",
        f"再試行: {attempt}/{max_attempts}",
        "",
        "サーバー検証結果:",
    ]
    lines.extend(format_verification_result_lines(verification))
    if phase:
        lines.extend(["", "対象PHASE:", json.dumps(phase, ensure_ascii=False, indent=2)])
    lines.extend(
        [
            "",
            "原因を修正して同じPHASEを再実行し、完了後にもう一度PHASE結果JSONだけを返してください。",
            "検証はサーバーが再実行します。verification の文章だけでは合格になりません。",
            "",
            "返答は次のJSON形式だけにしてください。",
            json.dumps(origin_workflow_expected_response_template(workflow), ensure_ascii=False, indent=2),
        ]
    )
    return "\n".join(lines).strip()


def queue_origin_workflow_retry(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    incoming_message: dict[str, Any],
    workflow: dict[str, Any],
    validation_error: str,
    previous_output: str,
    retry_text: str | None = None,
    failure_label: str = "返答JSONが不正",
) -> bool:
    attempt = int(workflow.get("attempt") or 1) + 1
    max_attempts = int(workflow.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    workflow_id = str(workflow.get("workflowId") or "")
    owner_id = str(workflow.get("ownerId") or node_id)
    if attempt > max_attempts:
        conversation = STORE.active_conversation(project, file, node_id)
        emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation["id"]),
            kind="origin_workflow_format_failed",
            role="system",
            text=f"由来つきPHASEワークフローの{failure_label}が{max_attempts}回続いたため停止しました。\n{validation_error}",
            receiver_label=receiver_label,
            source="origin-workflow-retry",
            metadata={"workflowId": workflow_id},
        )
        STORE.upsert_workflow_session(
            project,
            file,
            workflow_id,
            owner_id,
            str(workflow.get("stage") or ""),
            "failed",
            str(workflow.get("objective") or ""),
            workflow,
        )
        STORE.record_workflow_event(
            project,
            file,
            workflow_id,
            node_id,
            str(workflow.get("stage") or ""),
            "retry-exhausted",
            "invalid",
            {"validationError": validation_error, "previousOutput": limit_prompt_text(previous_output, 1000)},
        )
        return False
    retry_workflow = {
        **workflow,
        "attempt": attempt,
        "validationError": validation_error,
        "previousOutput": limit_prompt_text(previous_output, 4000),
    }
    conversation = STORE.active_conversation(project, file, node_id)
    if retry_text is not None:
        text = retry_text
    else:
        text = origin_workflow_retry_text(
            workflow=retry_workflow,
            validation_error=validation_error,
            previous_output=previous_output,
        )
    message = emit_conversation_event(
        project=project,
        file=file,
        node_id=node_id,
        conversation_id=int(conversation["id"]),
        kind="origin_workflow_retry",
        role="user",
        text=text,
        receiver_label=receiver_label,
        source="origin-workflow-retry",
        metadata={"workflowId": workflow_id, "attempt": attempt},
    )
    from_payload = incoming_message.get("from") if isinstance(incoming_message.get("from"), dict) else {}
    incoming = build_incoming_message_payload(
        source="origin-workflow-retry",
        text=text,
        sender_node_id=str(from_payload.get("id") or "") or None,
        sender_label=str(from_payload.get("name") or "由来つきPHASEワークフロー"),
        receiver_node_id=node_id,
        receiver_label=receiver_label,
        conversation_id=int(conversation["id"]),
        user_message_id=int(message["id"]) if message.get("id") is not None else None,
    )
    incoming["originWorkflow"] = retry_workflow
    incoming["originChain"] = normalize_origin_chain(incoming_message.get("originChain") or workflow.get("originChain"))
    origin_route = incoming_message.get("originRoute") if isinstance(incoming_message.get("originRoute"), dict) else {}
    if origin_route:
        incoming["originRoute"] = origin_route
    STORE.queue_pending_codex_message(
        project,
        file,
        node_id,
        int(conversation["id"]),
        int(message["id"]),
        source="origin-workflow-retry",
        sender_id=str(from_payload.get("id") or "") or None,
        sender_label=str(from_payload.get("name") or "由来つきPHASEワークフロー"),
        payload=incoming,
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        node_id,
        str(workflow.get("stage") or ""),
        "retry-queued",
        "invalid",
        {"attempt": attempt, "validationError": validation_error},
    )
    schedule_pending_codex_drain(project, file, node_id, reason="origin-workflow-format-retry")
    return True


def queue_origin_workflow_invalid_execution_retry(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    incoming_message: dict[str, Any],
    workflow: dict[str, Any],
    invalid_reason: str,
) -> bool:
    attempt = int(workflow.get("attempt") or 1) + 1
    max_attempts = int(workflow.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
    workflow_id = str(workflow.get("workflowId") or "")
    owner_id = str(workflow.get("ownerId") or node_id)
    if attempt > max_attempts:
        conversation = STORE.active_conversation(project, file, node_id)
        emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation["id"]),
            kind="origin_workflow_invalid_execution_failed",
            role="system",
            text=f"由来つきPHASEワークフローの不正実行が{max_attempts}回続いたため停止しました。\n{limit_prompt_text(invalid_reason, 1000)}",
            receiver_label=receiver_label,
            source="origin-workflow-retry",
            metadata={"workflowId": workflow_id},
        )
        STORE.upsert_workflow_session(
            project,
            file,
            workflow_id,
            owner_id,
            str(workflow.get("stage") or ""),
            "invalid-execution-exhausted",
            str(workflow.get("objective") or ""),
            workflow,
        )
        STORE.record_workflow_event(
            project,
            file,
            workflow_id,
            node_id,
            str(workflow.get("stage") or ""),
            "invalid-execution-exhausted",
            "invalid",
            {"invalidReason": limit_prompt_text(invalid_reason, 1000)},
        )
        return False
    retry_workflow = {
        **workflow,
        "attempt": attempt,
        "invalidExecutionReason": limit_prompt_text(invalid_reason, 1000),
    }
    conversation = STORE.active_conversation(project, file, node_id)
    text = origin_workflow_invalid_execution_retry_text(
        workflow=retry_workflow,
    )
    message = emit_conversation_event(
        project=project,
        file=file,
        node_id=node_id,
        conversation_id=int(conversation["id"]),
        kind="origin_workflow_invalid_execution_retry",
        role="user",
        text=text,
        receiver_label=receiver_label,
        source="origin-workflow-retry",
        metadata={"workflowId": workflow_id, "attempt": attempt},
    )
    from_payload = incoming_message.get("from") if isinstance(incoming_message.get("from"), dict) else {}
    incoming = build_incoming_message_payload(
        source="origin-workflow-retry",
        text=text,
        sender_node_id=str(from_payload.get("id") or "") or None,
        sender_label=str(from_payload.get("name") or "由来つきPHASEワークフロー"),
        receiver_node_id=node_id,
        receiver_label=receiver_label,
        conversation_id=int(conversation["id"]),
        user_message_id=int(message["id"]) if message.get("id") is not None else None,
    )
    incoming["originWorkflow"] = retry_workflow
    incoming["originChain"] = normalize_origin_chain(incoming_message.get("originChain") or workflow.get("originChain"))
    origin_route = incoming_message.get("originRoute") if isinstance(incoming_message.get("originRoute"), dict) else {}
    if origin_route:
        incoming["originRoute"] = origin_route
    STORE.queue_pending_codex_message(
        project,
        file,
        node_id,
        int(conversation["id"]),
        int(message["id"]),
        source="origin-workflow-retry",
        sender_id=str(from_payload.get("id") or "") or None,
        sender_label=str(from_payload.get("name") or "由来つきPHASEワークフロー"),
        payload=incoming,
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        node_id,
        str(workflow.get("stage") or ""),
        "invalid-execution-retry-queued",
        "invalid",
        {"attempt": attempt, "invalidReason": limit_prompt_text(invalid_reason, 1000)},
    )
    schedule_pending_codex_drain(project, file, node_id, reason="origin-workflow-invalid-execution-retry")
    return True


def handle_origin_workflow_result(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    incoming_message: dict[str, Any],
    raw_text: str,
    early_complete_reason: str = "",
) -> dict[str, Any]:
    workflow = normalize_origin_workflow_context(incoming_message.get("originWorkflow"))
    if not workflow:
        return {"required": False, "valid": True}
    workflow_id = str(workflow.get("workflowId") or "")
    stage = str(workflow.get("stage") or "")
    owner_id = str(workflow.get("ownerId") or node_id)
    if str(early_complete_reason or "") == "origin_workflow_invalid_execution":
        requeued = queue_origin_workflow_invalid_execution_retry(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            incoming_message=incoming_message,
            workflow=workflow,
            invalid_reason=raw_text,
        )
        return {
            "required": True,
            "valid": False,
            "requeued": requeued,
            "validationError": "不正実行を検出しました。",
            "workflowId": workflow_id,
            "stage": stage,
        }
    decision, validation_error = parse_origin_workflow_response(raw_text, workflow)
    if not decision:
        requeued = queue_origin_workflow_retry(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            incoming_message=incoming_message,
            workflow=workflow,
            validation_error=validation_error,
            previous_output=raw_text,
        )
        return {
            "required": True,
            "valid": False,
            "requeued": requeued,
            "validationError": validation_error,
            "workflowId": workflow_id,
            "stage": stage,
        }
    if stage == "run-phase" and str(decision.get("status") or "") == "achieved":
        phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
        verification = run_phase_verification_checks(project, file, phase)
        if verification.get("required"):
            decision["serverVerification"] = verification
            STORE.record_workflow_event(
                project,
                file,
                workflow_id,
                node_id,
                stage,
                "server-verification",
                "passed" if verification.get("passed") else "failed",
                {"verification": verification},
            )
            log_server_event(
                "info" if verification.get("passed") else "warn",
                "origin-workflow-server-verification",
                {
                    "console": True,
                    "project": STORE.safe_project_name(project),
                    "file": STORE.safe_powan_name(file),
                    "nodeId": node_id,
                    "workflowId": workflow_id,
                    "passed": bool(verification.get("passed")),
                    "checkCount": len(verification.get("results") or []),
                },
            )
            if not verification.get("passed"):
                failure_summary = "PHASEの機械検証に失敗しました。\n" + "\n".join(
                    format_verification_result_lines(verification)
                )
                requeued = queue_origin_workflow_retry(
                    project=project,
                    file=file,
                    node_id=node_id,
                    receiver_label=receiver_label,
                    incoming_message=incoming_message,
                    workflow=workflow,
                    validation_error=failure_summary,
                    previous_output=raw_text,
                    retry_text=origin_workflow_verification_retry_text(
                        workflow={**workflow, "attempt": int(workflow.get("attempt") or 1) + 1},
                        verification=verification,
                    ),
                    failure_label="機械検証の失敗",
                )
                return {
                    "required": True,
                    "valid": False,
                    "requeued": requeued,
                    "validationError": failure_summary,
                    "workflowId": workflow_id,
                    "stage": stage,
                    "serverVerification": verification,
                }
    STORE.upsert_workflow_session(
        project,
        file,
        workflow_id,
        owner_id,
        stage,
        workflow_session_status_after_response(workflow, decision),
        str(workflow.get("objective") or ""),
        {
            **workflow,
            "decision": decision,
        },
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        node_id,
        stage,
        "response-accepted",
        str(decision.get("status") or ""),
        {"decision": decision},
    )
    return {
        "required": True,
        "valid": True,
        "workflowId": workflow_id,
        "stage": stage,
        "decision": decision,
        "workflow": workflow,
    }


def remember_powan_work_event(details: dict[str, Any]) -> dict[str, Any]:
    global POWAN_WORK_EVENT_SEQUENCE
    with POWAN_WORK_EVENT_LOCK:
        POWAN_WORK_EVENT_SEQUENCE += 1
        event = {
            "sequence": POWAN_WORK_EVENT_SEQUENCE,
            "time": datetime.now().isoformat(timespec="milliseconds"),
            **details,
        }
        POWAN_WORK_EVENTS.append(event)
        del POWAN_WORK_EVENTS[:-POWAN_WORK_EVENT_LIMIT]
        return event


def log_powan_work_status(
    status: str,
    *,
    project: str,
    file: str,
    source: str,
    receiver_id: str,
    receiver_label: str,
    sender_id: str | None = None,
    sender_label: str = "ユーザー",
    conversation_id: int | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    details: dict[str, Any] = {
        "console": True,
        "message": powan_work_message(status, sender_label, receiver_label, source),
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "source": source,
        "status": status,
        "from": {
            "id": sender_id,
            "meaning": sender_label,
        },
        "to": {
            "id": receiver_id,
            "meaning": receiver_label,
        },
    }
    if conversation_id is not None:
        details["conversationId"] = conversation_id
    if extra:
        details.update(extra)
    remember_powan_work_event(details)
    log_server_event("info", f"powan-work-{status}", details)


def remember_powan_batch_work_event(
    *,
    status: str,
    message: str,
    project: str,
    file: str,
    source: str,
    sender_id: str,
    sender_label: str,
    receiver_label: str,
    count: int,
    instruction: str,
    extra: dict[str, Any] | None = None,
) -> None:
    details: dict[str, Any] = {
        "console": True,
        "message": message,
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "source": source,
        "status": status,
        "from": {
            "id": sender_id,
            "meaning": sender_label,
        },
        "to": {
            "id": None,
            "meaning": receiver_label,
        },
        "count": count,
        "instructionMetadata": log_content_descriptor(instruction),
    }
    if extra:
        details.update(extra)
    remember_powan_work_event(details)


def pending_codex_drain_key(project: str, file: str, node_id: str) -> str:
    return f"{STORE.safe_project_name(project)}\n{STORE.safe_powan_name(file)}\n{node_id}"


def render_pending_codex_message_bundle(items: list[dict[str, Any]]) -> str:
    if len(items) == 1:
        return str(items[0].get("text") or "")
    parts = []
    for index, item in enumerate(items, start=1):
        parts.append(
            "\n".join(
                [
                    f"## {index}. 未処理メッセージ",
                    f"messageId: {item.get('messageId')}",
                    f"source: {item.get('source') or 'unknown'}",
                    "",
                    str(item.get("text") or ""),
                ]
            )
        )
    return "\n\n".join(parts)


def build_pending_codex_incoming_message(
    *,
    node_id: str,
    receiver_label: str,
    conversation_id: int,
    text: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    first = items[0]
    first_payload = first.get("payload") if isinstance(first.get("payload"), dict) else {}
    first_source = str(first.get("source") or first_payload.get("source") or "").strip()
    first_kind = str(first_payload.get("kind") or "").strip()
    if len(items) == 1 and (
        isinstance(first_payload.get("requiredJudgement"), dict)
        or isinstance(first_payload.get("originWorkflow"), dict)
        or first_kind == "origin_report"
        or first_source in {"origin-report-promoted", "origin-report-unmet"}
        or first_source in AGENT_CONVERSATION_SOURCES
    ):
        incoming = dict(first_payload)
        incoming["body"] = text
        if first_kind == "origin_report":
            incoming["operatorMessage"] = text
        to_payload = incoming.get("to") if isinstance(incoming.get("to"), dict) else {}
        incoming["to"] = {
            **to_payload,
            "kind": to_payload.get("kind") or "powan",
            "id": to_payload.get("id") or node_id,
            "name": to_payload.get("name") or receiver_label,
            "conversationId": int(first.get("conversationId") or conversation_id),
            "messageId": int(first["messageId"]) if first.get("messageId") is not None else None,
        }
        incoming["queuedMessages"] = [
            {
                "pendingId": first.get("id"),
                "messageId": first.get("messageId"),
                "source": first.get("source"),
                "senderId": first.get("senderId"),
                "senderLabel": first.get("senderLabel"),
            }
        ]
        delegated_task_id = pending_item_delegated_task_id(first)
        if delegated_task_id:
            incoming["taskId"] = delegated_task_id
            command_children = incoming.get("commandChildren") if isinstance(incoming.get("commandChildren"), dict) else {}
            incoming["commandChildren"] = {**command_children, "delegatedTaskId": delegated_task_id}
        return incoming
    continue_after_child_replies = any(
        bool((item.get("payload") or {}).get("commandChildren", {}).get("continueAfterChildReplies"))
        for item in items
    )
    agent_mode = any(
        str(((item.get("payload") or {}).get("to") or {}).get("kind") or "").strip() == "agent"
        or str((item.get("payload") or {}).get("source") or item.get("source") or "").strip().startswith("agent-")
        for item in items
        if isinstance(item, dict)
    )
    incoming = build_incoming_message_payload(
        source="agent-command-child-return" if agent_mode else "command-child-return",
        text=text,
        sender_node_id=str(first.get("senderId") or "") or None,
        sender_label=str(first.get("senderLabel") or "DB未処理メッセージ"),
        receiver_node_id=node_id,
        receiver_label=receiver_label,
        conversation_id=conversation_id,
        user_message_id=int(items[-1]["messageId"]) if items[-1].get("messageId") is not None else None,
        continue_after_child_replies=continue_after_child_replies,
        command_children_context={
            "pendingIds": [item.get("id") for item in items],
            "pendingMessageIds": [item.get("messageId") for item in items],
        },
        agent_mode=agent_mode,
    )
    delegated_task_ids = {
        task_id
        for task_id in (pending_item_delegated_task_id(item) for item in items)
        if task_id
    }
    dispatch_session_ids = {
        str(((item.get("payload") or {}).get("commandChildren") or {}).get("dispatchSessionId") or "").strip()
        for item in items
        if isinstance(item.get("payload"), dict)
    }
    dispatch_session_ids.discard("")
    if len(delegated_task_ids) == 1:
        delegated_task_id = next(iter(delegated_task_ids))
        incoming["taskId"] = delegated_task_id
        incoming["commandChildren"]["delegatedTaskId"] = delegated_task_id
    if len(dispatch_session_ids) == 1:
        incoming["commandChildren"]["dispatchSessionId"] = next(iter(dispatch_session_ids))
    child_replies: list[dict[str, Any]] = []
    for item in items:
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        for reply in payload.get("childReplies") or []:
            if isinstance(reply, dict):
                child_replies.append(reply)
    incoming["childReplies"] = child_replies
    incoming["queuedMessages"] = [
        {
            "pendingId": item.get("id"),
            "messageId": item.get("messageId"),
            "source": item.get("source"),
            "senderId": item.get("senderId"),
            "senderLabel": item.get("senderLabel"),
        }
        for item in items
    ]
    return incoming


def pending_item_requires_origin_judgement(item: dict[str, Any]) -> bool:
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    required = payload.get("requiredJudgement") if isinstance(payload.get("requiredJudgement"), dict) else {}
    return bool(required.get("required"))


def queue_origin_judgement_message(
    *,
    project: str,
    file: str,
    judge_id: str,
    judge_label: str,
    sender_id: str | None,
    sender_label: str,
    report_text: str,
    required_judgement: dict[str, Any],
    source: str,
    reason: str,
) -> dict[str, Any]:
    conversation = STORE.active_conversation(project, file, judge_id)
    text = origin_judgement_text(
        report_text=report_text,
        required_judgement=required_judgement,
    )
    message = emit_conversation_event(
        project=project,
        file=file,
        node_id=judge_id,
        conversation_id=int(conversation["id"]),
        kind="origin_report_judgement",
        role="user",
        text=text,
        receiver_label=judge_label,
        source=source,
        metadata={
            "originSchema": ORIGIN_JUDGEMENT_SCHEMA,
            "originAttempt": required_judgement.get("attempt"),
            "originReason": reason,
        },
    )
    incoming = build_incoming_message_payload(
        source=source,
        text=text,
        sender_node_id=sender_id,
        sender_label=sender_label,
        receiver_node_id=judge_id,
        receiver_label=judge_label,
        conversation_id=int(conversation["id"]),
        user_message_id=int(message["id"]) if message.get("id") is not None else None,
    )
    attach_origin_judgement(incoming, required_judgement=required_judgement)
    STORE.queue_pending_codex_message(
        project,
        file,
        judge_id,
        int(conversation["id"]),
        int(message["id"]),
        source=source,
        sender_id=sender_id,
        sender_label=sender_label,
        payload=incoming,
    )
    schedule_pending_codex_drain(project, file, judge_id, reason=reason)
    log_server_event(
        "info",
        "origin-report-judgement-queued",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "judgeId": judge_id,
            "judgeLabel": judge_label,
            "senderId": sender_id,
            "senderLabel": sender_label,
            "conversationId": int(conversation["id"]),
            "messageId": message.get("id"),
            "attempt": required_judgement.get("attempt"),
            "reason": reason,
            "upstream": required_judgement.get("upstream"),
            "downstreamCount": len(required_judgement.get("downstreamReports") or []),
        },
    )
    return {
        "conversation": conversation,
        "message": message,
        "incomingMessage": incoming,
    }


def queue_origin_judgement_retry(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    sender_id: str | None,
    sender_label: str,
    required_judgement: dict[str, Any],
    validation_error: str,
    previous_output: str,
) -> None:
    attempt = int(required_judgement.get("attempt") or 1) + 1
    max_attempts = int(required_judgement.get("maxAttempts") or ORIGIN_JUDGEMENT_MAX_ATTEMPTS)
    if attempt > max_attempts:
        conversation = STORE.active_conversation(project, file, node_id)
        emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation["id"]),
            kind="origin_report_judgement_failed",
            role="system",
            text=f"由来報告の判定JSONが{max_attempts}回不正だったため停止しました。\n{validation_error}",
            receiver_label=receiver_label,
            source="origin-report-judgement",
            metadata={"originSchema": ORIGIN_JUDGEMENT_SCHEMA},
        )
        log_server_event(
            "error",
            "origin-report-judgement-retry-exhausted",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "receiverLabel": receiver_label,
                "attempt": attempt - 1,
                "maxAttempts": max_attempts,
                "validationError": validation_error,
                "previousOutput": limit_prompt_text(previous_output, 1000),
            },
        )
        return
    retry_required = {
        **required_judgement,
        "attempt": attempt,
        "validationError": validation_error,
        "previousOutput": limit_prompt_text(previous_output, 4000),
    }
    queue_origin_judgement_message(
        project=project,
        file=file,
        judge_id=node_id,
        judge_label=receiver_label,
        sender_id=sender_id,
        sender_label=sender_label,
        report_text=str(required_judgement.get("reportText") or ""),
        required_judgement=retry_required,
        source="origin-report-judgement-retry",
        reason="origin-judgement-invalid-retry",
    )


def render_origin_promoted_report(
    *,
    judge_label: str,
    decision: dict[str, Any],
    report_text: str,
) -> str:
    decision_report = str(decision.get("report") or "").strip()
    lines = [
        f"{judge_label} が由来つき報告を達成として上流へ上げました。",
        "",
        "報告:",
        decision_report or "報告本文なし。",
        "",
        "方向性提案:",
        str(decision.get("directionProposal") or "").strip() or "方向性提案なし。",
        "",
        f"判定理由: {decision.get('reason') or ''}",
        "",
        "--- 下流からの報告 ---",
        report_text.strip(),
    ]
    return "\n".join(lines).strip()


def render_origin_unmet_instruction(
    *,
    judge_label: str,
    decision: dict[str, Any],
    report: dict[str, Any],
) -> str:
    lines = [
        f"上位ポワン「{judge_label}」から、由来つき作業の差し戻しです。",
        "",
        "--- 報告 ---",
        str(decision.get("report") or "").strip() or "報告本文なし。",
        "",
        "--- 方向性提案 ---",
        str(decision.get("directionProposal") or "").strip() or "方向性提案なし。",
        "",
        "--- 差し戻し指示 ---",
        str(decision.get("returnInstruction") or "").strip(),
    ]
    target_reason = str(report.get("returnTargetReason") or "").strip()
    if target_reason:
        lines.extend(["", "--- このポワンへの差し戻し理由 ---", target_reason])
    lines.extend(["", "--- 未達理由 ---", str(decision.get("reason") or "").strip()])
    report_text = str(report.get("reportText") or "").strip()
    if report_text:
        lines.extend(["", "--- 直前の報告 ---", report_text])
    return "\n".join(lines).strip()


def next_origin_workflow_step(workflow_validation: dict[str, Any]) -> dict[str, Any] | None:
    if not workflow_validation.get("required") or not workflow_validation.get("valid", True):
        return None
    workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
    decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
    if not workflow or not decision:
        return None
    stage = str(workflow.get("stage") or "")
    objective = str(workflow.get("objective") or "")
    if stage == "assess":
        report = str(decision.get("report") or "").strip()
        proposal = str(decision.get("proposal") or "").strip()
        extra = "\n\n".join(part for part in [report, proposal] if part)
        return {
            "stage": "request-plan",
            "objective": objective,
            "phase": {},
            "phases": [],
            "phaseIndex": 0,
            "extraInstruction": extra,
            "eventType": "auto-request-plan",
            "status": "queued-plan",
        }
    if stage == "request-plan":
        phases = decision.get("phases") if isinstance(decision.get("phases"), list) else []
        if not phases:
            return None
        first_phase = phases[0] if isinstance(phases[0], dict) else {}
        return {
            "stage": "run-phase",
            "objective": objective,
            "phase": first_phase,
            "phases": phases,
            "phaseIndex": 0,
            "extraInstruction": "提出済みプランに従って、まずこのPHASEだけ実行してください。",
            "eventType": "auto-run-phase",
            "status": "queued-phase",
        }
    return None


def workflow_validation_waits_for_downstream(workflow_validation: dict[str, Any]) -> bool:
    if not workflow_validation.get("required") or not workflow_validation.get("valid", True):
        return False
    workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
    decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
    return (
        str(workflow.get("stage") or "") == "run-phase"
        and str(decision.get("status") or "").strip() == "delegated"
    )


def queue_origin_workflow_step_to_worker(
    *,
    project: str,
    file: str,
    parent_id: str,
    parent_label: str,
    worker_id: str,
    worker_label: str,
    workflow_validation: dict[str, Any],
    step: dict[str, Any],
) -> bool:
    workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
    if not workflow:
        return False
    workflow_id = str(workflow.get("workflowId") or "")
    if not workflow_id:
        return False
    origin_chain = normalize_origin_chain(workflow.get("originChain"))
    if not origin_chain and parent_id and worker_id:
        origin_chain = [
            origin_hop(
                from_id=parent_id,
                from_name=parent_label,
                to_id=worker_id,
                to_name=worker_label,
                instruction=str(step.get("extraInstruction") or ""),
            )
        ]
    stage = str(step.get("stage") or "")
    phase = step.get("phase") if isinstance(step.get("phase"), dict) else {}
    phases = step.get("phases") if isinstance(step.get("phases"), list) else []
    phase_index = int(step.get("phaseIndex") or 0)
    event_type = str(step.get("eventType") or "auto-step-queued")
    # 同じ段階・PHASE・担当者への自動配布は1回だけ。
    # 古いworkflowValidationスナップショットの再処理で同じステップが何度も配られる
    # 「30秒ピンポン」ループを構造的に止める。やり直しは差し戻し(retry)経路が担う。
    already_queued = STORE.count_workflow_step_events(
        project,
        file,
        workflow_id,
        stage,
        event_type,
        worker_id,
        phase_index,
    )
    if already_queued > 0:
        log_server_event(
            "warn",
            "origin-workflow-auto-step-duplicate-skipped",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "workflowId": workflow_id,
                "stage": stage,
                "phaseIndex": phase_index,
                "workerId": worker_id,
                "workerLabel": worker_label,
                "eventType": event_type,
                "alreadyQueued": already_queued,
            },
        )
        return False
    workflow_payload = {
        **workflow,
        "stage": stage,
        "phase": phase,
        "phases": phases,
        "phaseIndex": phase_index,
        "originChain": origin_chain,
        "attempt": 1,
    }
    instruction = origin_workflow_instruction_text(
        stage=stage,
        objective=str(step.get("objective") or workflow.get("objective") or ""),
        phase=phase,
        phase_index=phase_index if stage == "run-phase" else None,
        phase_count=len(phases) if phases else None,
        extra_instruction=str(step.get("extraInstruction") or ""),
    )
    document = STORE.load_document(project, file)
    agent_mode = document_is_agent_mode(document)
    nouns = route_nouns(agent_mode)
    try:
        parent_node = document_node(document, parent_id)
        worker_node = document_node(document, worker_id)
        if str(worker_node.get("parent") or "") == str(parent_id):
            rendered_text = render_child_command(parent_node, worker_node, instruction, agent_mode=agent_mode)
        else:
            rendered_text = render_target_command(parent_node, worker_node, instruction, agent_mode=agent_mode)
    except Exception:
        rendered_text = "\n".join(
            [
                f"{nouns['origin']}「{parent_label}」から、あなたへの由来つきPHASEワークフロー継続指示です。",
                "",
                instruction,
            ]
        ).strip()
    conversation = STORE.active_conversation(project, file, worker_id)
    message = emit_conversation_event(
        project=project,
        file=file,
        node_id=worker_id,
        conversation_id=int(conversation["id"]),
        kind="origin_workflow_step",
        role="user",
        text=rendered_text,
        receiver_label=worker_label,
        source="origin-workflow-auto",
        metadata={
            "workflowId": workflow_id,
            "workflowStage": stage,
            "phaseIndex": phase_index,
        },
    )
    incoming = build_incoming_message_payload(
        source="origin-workflow-auto",
        text=rendered_text,
        sender_node_id=parent_id,
        sender_label=parent_label,
        receiver_node_id=worker_id,
        receiver_label=worker_label,
        conversation_id=int(conversation["id"]),
        user_message_id=int(message["id"]) if message.get("id") is not None else None,
    )
    incoming["originChain"] = origin_chain
    incoming["originRoute"] = {
        "kind": "origin_workflow_auto",
        "originChain": origin_chain,
        "reportBackOnComplete": True,
    }
    incoming["originWorkflow"] = workflow_payload
    STORE.queue_pending_codex_message(
        project,
        file,
        worker_id,
        int(conversation["id"]),
        int(message["id"]),
        source="origin-workflow-auto",
        sender_id=parent_id,
        sender_label=parent_label,
        payload=incoming,
    )
    STORE.upsert_workflow_session(
        project,
        file,
        workflow_id,
        parent_id,
        stage,
        str(step.get("status") or "queued"),
        str(step.get("objective") or workflow.get("objective") or ""),
        workflow_payload,
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        worker_id,
        stage,
        str(step.get("eventType") or "auto-step-queued"),
        str(step.get("status") or "queued"),
        {
            "parentId": parent_id,
            "parentLabel": parent_label,
            "workerId": worker_id,
            "workerLabel": worker_label,
            "phase": phase,
            "phaseIndex": phase_index,
            "phaseCount": len(phases),
            "messageId": message.get("id"),
        },
    )
    schedule_pending_codex_drain(project, file, worker_id, reason="origin-workflow-auto-step")
    log_server_event(
        "info",
        "origin-workflow-auto-step-queued",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "workflowId": workflow_id,
            "stage": stage,
            "phaseIndex": phase_index,
            "phaseCount": len(phases),
            "parentId": parent_id,
            "parentLabel": parent_label,
            "workerId": worker_id,
            "workerLabel": worker_label,
            "status": step.get("status"),
        },
    )
    return True


def queue_origin_workflow_continuation_from_result(
    *,
    project: str,
    file: str,
    parent_id: str,
    parent_label: str,
    result: dict[str, Any],
) -> bool:
    workflow_validation = result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {}
    step = next_origin_workflow_step(workflow_validation)
    if not step:
        return False
    worker_id = str(result.get("nodeId") or "").strip()
    if not worker_id:
        return False
    worker_label = str(result.get("meaning") or powan_label_from_document(STORE.load_document(project, file), worker_id)).strip() or "名前のないポワン"
    return queue_origin_workflow_step_to_worker(
        project=project,
        file=file,
        parent_id=parent_id,
        parent_label=parent_label,
        worker_id=worker_id,
        worker_label=worker_label,
        workflow_validation=workflow_validation,
        step=step,
    )


def route_origin_phase_achieved_next(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> bool:
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list) or not reports:
        return False
    queued = 0
    for report in reports:
        if not isinstance(report, dict):
            continue
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        if not workflow_validation.get("required") or not workflow_validation.get("valid", True):
            continue
        workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
        child_decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
        if str(workflow.get("stage") or "") != "run-phase":
            continue
        if str(child_decision.get("status") or "").strip() != "achieved":
            continue
        phases = workflow.get("phases") if isinstance(workflow.get("phases"), list) else []
        phase_index = int(workflow.get("phaseIndex") or 0)
        next_index = phase_index + 1
        if not phases or next_index >= len(phases):
            continue
        next_phase = phases[next_index] if isinstance(phases[next_index], dict) else {}
        next_validation = {
            **workflow_validation,
            "workflow": {
                **workflow,
                "stage": "run-phase",
                "phase": next_phase,
                "phases": phases,
                "phaseIndex": next_index,
                "attempt": 1,
            },
        }
        if queue_origin_workflow_step_to_worker(
            project=project,
            file=file,
            parent_id=node_id,
            parent_label=receiver_label,
            worker_id=str(report.get("childId") or ""),
            worker_label=str(report.get("childName") or "名前のないポワン"),
            workflow_validation=next_validation,
            step={
                "stage": "run-phase",
                "objective": str(workflow.get("objective") or ""),
                "phase": next_phase,
                "phases": phases,
                "phaseIndex": next_index,
                "extraInstruction": str(decision.get("directionProposal") or "").strip()
                or "親判定で前PHASEは達成です。プランに従って、このPHASEだけ実行してください。",
                "eventType": "parent-approved-run-next-phase",
                "status": "queued-phase",
            },
        ):
            queued += 1
    if queued:
        log_server_event(
            "info",
            "origin-workflow-phase-next-approved",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "parentId": node_id,
                "parentLabel": receiver_label,
                "queued": queued,
                "reason": decision.get("reason"),
            },
        )
        return True
    return False


def root_workflow_validation_from_required(required_judgement: dict[str, Any]) -> dict[str, Any]:
    if not required_judgement.get("required") or required_judgement.get("upstream"):
        return {}
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list):
        return {}
    for report in reports:
        if not isinstance(report, dict):
            continue
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        if (
            workflow_validation.get("required")
            and workflow_validation.get("valid", True)
            and workflow_validation.get("workflowId")
            and next_origin_workflow_step(workflow_validation)
        ):
            return workflow_validation
    return {}


def root_workflow_parent_followup_from_required(
    required_judgement: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not required_judgement.get("required") or required_judgement.get("upstream"):
        return None
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list):
        return None
    for report in reports:
        if not isinstance(report, dict):
            continue
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        if (
            not workflow_validation.get("required")
            or not workflow_validation.get("valid", True)
            or not workflow_validation.get("workflowId")
            or next_origin_workflow_step(workflow_validation)
        ):
            continue
        workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
        decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
        if str(workflow.get("stage") or "") != "run-phase":
            continue
        if str(decision.get("status") or "").strip() != "achieved":
            continue
        if not str(decision.get("returnInstruction") or "").strip():
            continue
        return report, workflow_validation
    return None


def workflow_wait_status_from_decision(workflow_validation: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    stage = str(workflow_validation.get("stage") or "")
    decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
    status = str(decision.get("status") or "").strip()
    payload: dict[str, Any] = {
        "workflowValidation": workflow_validation,
        "nextStage": "",
        "nextPhase": {},
    }
    if stage == "assess":
        payload["nextStage"] = "request-plan"
        return ("waiting-plan" if status == "possible" else "blocked-waiting-plan"), payload
    if stage == "request-plan":
        phases = decision.get("phases") if isinstance(decision.get("phases"), list) else []
        next_phase = phases[0] if phases and isinstance(phases[0], dict) else {}
        payload["nextStage"] = "run-phase"
        payload["nextPhase"] = next_phase
        payload["phaseCount"] = len(phases)
        return "waiting-phase", payload
    if stage == "run-phase":
        return "phase-achieved", payload
    return "waiting", payload


def hold_root_workflow_achieved(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> bool:
    workflow_validation = root_workflow_validation_from_required(required_judgement)
    if not workflow_validation:
        return False
    workflow_id = str(workflow_validation.get("workflowId") or "")
    stage = str(workflow_validation.get("stage") or "")
    if not workflow_id or not stage:
        return False
    reports = required_judgement.get("downstreamReports")
    matching_report = next(
        (
            report
            for report in reports
            if isinstance(report, dict)
            and report.get("workflowValidation") is workflow_validation
        ),
        None,
    ) if isinstance(reports, list) else None
    if isinstance(matching_report, dict):
        queued = queue_origin_workflow_continuation_from_result(
            project=project,
            file=file,
            parent_id=node_id,
            parent_label=receiver_label,
            result={
                "nodeId": str(matching_report.get("childId") or ""),
                "meaning": str(matching_report.get("childName") or "名前のないポワン"),
                "workflowValidation": workflow_validation,
            },
        )
        if queued:
            STORE.record_workflow_event(
                project,
                file,
                workflow_id,
                node_id,
                stage,
                "root-achieved-continued",
                "continued",
                {"judgeDecision": decision},
            )
            return True
    wait_status, wait_payload = workflow_wait_status_from_decision(workflow_validation)
    payload = {
        **wait_payload,
        "judgeDecision": decision,
        "heldAtRoot": True,
    }
    STORE.upsert_workflow_session(
        project,
        file,
        workflow_id,
        node_id,
        stage,
        wait_status,
        str(required_judgement.get("reportText") or ""),
        payload,
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        node_id,
        stage,
        "root-achieved-held",
        wait_status,
        payload,
    )
    log_server_event(
        "info",
        "origin-workflow-root-achieved-held",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "receiverLabel": receiver_label,
            "workflowId": workflow_id,
            "stage": stage,
            "status": wait_status,
            "nextStage": wait_payload.get("nextStage"),
            "nextPhase": wait_payload.get("nextPhase"),
            "reason": decision.get("reason"),
        },
    )
    return True


def should_suppress_root_workflow_judgement_display(incoming_message: dict[str, Any]) -> bool:
    required = incoming_message.get("requiredJudgement") if isinstance(incoming_message.get("requiredJudgement"), dict) else {}
    return bool(
        root_workflow_validation_from_required(required)
        or root_workflow_parent_followup_from_required(required)
    )


def queue_root_workflow_parent_followup(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> bool:
    match = root_workflow_parent_followup_from_required(required_judgement)
    if not match:
        return False
    report, workflow_validation = match
    workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
    child_decision = workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}
    workflow_id = str(workflow.get("workflowId") or "")
    if not workflow_id:
        return False
    return_instruction = str(child_decision.get("returnInstruction") or "").strip()
    if not return_instruction:
        return False
    child_label = str(report.get("childName") or report.get("childId") or "下流ポワン").strip()
    current_phase = workflow.get("phase") if isinstance(workflow.get("phase"), dict) else {}
    base_phase_id = str(current_phase.get("id") or "phase").strip() or "phase"
    phase_index = int(workflow.get("phaseIndex") or 0) + 1
    parent_phase = {
        "id": f"{base_phase_id}-parent-followup",
        "title": "親ポワン側の受け取り実装",
        "goal": return_instruction,
        "allowedScope": "この親ポワン自身の担当範囲だけ。必要なら子ポワンへ由来つき指示できます。勝手に別目的へ広げないでください。",
    }
    extra_instruction = "\n\n".join(
        part
        for part in [
            f"下流ポワン「{child_label}」のPHASEは達成済みです。",
            "ここからは親ポワン自身の担当作業です。",
            return_instruction,
            str(decision.get("directionProposal") or "").strip(),
        ]
        if part
    )
    workflow_payload = {
        **workflow,
        "stage": "run-phase",
        "phase": parent_phase,
        "phases": [],
        "phaseIndex": phase_index,
        "attempt": 1,
        "parentFollowup": True,
        "originChain": normalize_origin_chain(workflow.get("originChain")),
    }
    instruction = origin_workflow_instruction_text(
        stage="run-phase",
        objective=str(workflow.get("objective") or required_judgement.get("reportText") or ""),
        phase=parent_phase,
        phase_index=phase_index,
        phase_count=None,
        extra_instruction=extra_instruction,
    )
    conversation = STORE.active_conversation(project, file, node_id)
    message = emit_conversation_event(
        project=project,
        file=file,
        node_id=node_id,
        conversation_id=int(conversation["id"]),
        kind="origin_workflow_step",
        role="user",
        text=instruction,
        receiver_label=receiver_label,
        source="origin-workflow-auto",
        metadata={
            "workflowId": workflow_id,
            "workflowStage": "run-phase",
            "phaseIndex": phase_index,
            "parentFollowup": True,
        },
    )
    incoming = build_incoming_message_payload(
        source="origin-workflow-auto",
        text=instruction,
        sender_node_id=node_id,
        sender_label=receiver_label,
        receiver_node_id=node_id,
        receiver_label=receiver_label,
        conversation_id=int(conversation["id"]),
        user_message_id=int(message["id"]) if message.get("id") is not None else None,
    )
    incoming["originWorkflow"] = workflow_payload
    incoming["originChain"] = workflow_payload["originChain"]
    STORE.queue_pending_codex_message(
        project,
        file,
        node_id,
        int(conversation["id"]),
        int(message["id"]),
        source="origin-workflow-auto",
        sender_id=node_id,
        sender_label=receiver_label,
        payload=incoming,
    )
    STORE.upsert_workflow_session(
        project,
        file,
        workflow_id,
        node_id,
        "run-phase",
        "queued-parent-followup",
        str(workflow.get("objective") or ""),
        workflow_payload,
    )
    STORE.record_workflow_event(
        project,
        file,
        workflow_id,
        node_id,
        "run-phase",
        "root-parent-followup-queued",
        "queued-parent-followup",
        {
            "judgeDecision": decision,
            "childId": report.get("childId"),
            "childName": child_label,
            "phase": parent_phase,
            "messageId": message.get("id"),
        },
    )
    schedule_pending_codex_drain(project, file, node_id, reason="origin-workflow-root-parent-followup")
    log_server_event(
        "info",
        "origin-workflow-root-parent-followup-queued",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "receiverLabel": receiver_label,
            "workflowId": workflow_id,
            "childId": report.get("childId"),
            "childName": child_label,
            "phaseIndex": phase_index,
        },
    )
    return True


def queue_origin_worker_completion(
    *,
    project: str,
    file: str,
    worker_id: str,
    worker_label: str,
    origin_chain: list[dict[str, Any]],
    assistant_message: dict[str, Any],
    agent_run: dict[str, Any],
    workflow_validation: dict[str, Any] | None = None,
) -> None:
    full_chain = normalize_origin_chain(origin_chain)
    if not full_chain:
        return
    last_hop = full_chain[-1]
    upstream_id = str(last_hop.get("fromId") or "").strip()
    if not upstream_id:
        return
    document = STORE.load_document(project, file)
    upstream_label = powan_label_from_document(document, upstream_id)
    assistant_text = str(assistant_message.get("text") or "").strip()
    report_text = "\n".join(
        [
            f"下流ポワン「{worker_label}」から、差し戻し後の報告が戻りました。",
            "",
            assistant_text or "報告本文なし。",
        ]
    ).strip()
    downstream_reports = [
        {
            "childId": worker_id,
            "childName": worker_label,
            "status": "completed",
            "conversationId": assistant_message.get("conversationId"),
            "assistantMessageId": assistant_message.get("id"),
            "agentRunId": agent_run.get("id"),
            "originChain": full_chain,
            "workflowValidation": workflow_validation if isinstance(workflow_validation, dict) else {},
            "reportText": limit_prompt_text(assistant_text, 12000),
        }
    ]
    required = build_required_origin_judgement(
        judge_id=upstream_id,
        judge_label=upstream_label,
        origin_chain=full_chain[:-1],
        downstream_reports=downstream_reports,
        report_text=report_text,
        dispatch_session_id=str(last_hop.get("dispatchSessionId") or ""),
        judgement_mode="workflow_assess" if str((workflow_validation or {}).get("stage") or "") == "assess" else "",
    )
    queue_origin_judgement_message(
        project=project,
        file=file,
        judge_id=upstream_id,
        judge_label=upstream_label,
        sender_id=worker_id,
        sender_label=worker_label,
        report_text=report_text,
        required_judgement=required,
        source="origin-report-judgement",
        reason="origin-worker-complete",
    )
    log_server_event(
        "info",
        "origin-report-worker-completion-routed",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "workerId": worker_id,
            "workerLabel": worker_label,
            "upstreamId": upstream_id,
            "upstreamLabel": upstream_label,
            "originDepth": len(full_chain),
        },
    )


def queue_origin_worker_gate_bundle_completion(
    *,
    project: str,
    file: str,
    parent_id: str,
    parent_label: str,
    origin_chain: list[dict[str, Any]],
    dispatch_session_id: str,
    gate_status: dict[str, Any],
    workflow_validation: dict[str, Any] | None = None,
) -> None:
    reports = gate_status.get("reports") if isinstance(gate_status.get("reports"), list) else []
    report_lines = [
        "由来つき報告が戻りました。",
        "関所で同じ一括指示の報告がすべて揃ったため、まとめて返します。",
        "",
        f"一括指示ID: {dispatch_session_id}",
        f"到着: {gate_status.get('arrived')}/{gate_status.get('expected')}",
    ]
    downstream_reports: list[dict[str, Any]] = []
    base_chain = normalize_origin_chain(origin_chain)
    has_assess_workflow_report = False
    for report in reports:
        if not isinstance(report, dict):
            continue
        child_id = str(report.get("childId") or "").strip()
        if not child_id:
            continue
        child_name = str(report.get("childName") or child_id).strip()
        status = str(report.get("status") or "unknown").strip()
        report_text = str(report.get("reportText") or report.get("errorText") or "").strip()
        try:
            raw_report_payload = loads_generated_json(report_text)
        except (TypeError, json.JSONDecodeError):
            raw_report_payload = {}
        if isinstance(raw_report_payload, dict) and str(raw_report_payload.get("workflowStage") or "") == "assessment":
            has_assess_workflow_report = True
        report_lines.extend(
            [
                "",
                f"- 子ポワン: {child_name}",
                f"  childId: {child_id}",
                f"  status: {status}",
                f"  report: {compact_origin_report_text(report_text, 1200) or '報告本文なし'}",
            ]
        )
        report_chain = append_origin_hop(
            base_chain,
            origin_hop(
                from_id=parent_id,
                from_name=parent_label,
                to_id=child_id,
                to_name=child_name,
                dispatch_session_id=dispatch_session_id,
                dispatch_id=report.get("dispatchId"),
                instruction=str(report.get("instruction") or ""),
            ),
        )
        report_workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        downstream_reports.append(
            {
                "childId": child_id,
                "childName": child_name,
                "status": status,
                "conversationId": report.get("conversationId"),
                "dispatchSessionId": dispatch_session_id,
                "dispatchId": report.get("dispatchId"),
                "originChain": report_chain,
                "workflowValidation": report_workflow_validation or (workflow_validation if isinstance(workflow_validation, dict) else {}),
                "reportText": limit_prompt_text(report_text, 12000),
            }
        )
    report_text = "\n".join(report_lines).strip()
    required = build_required_origin_judgement(
        judge_id=parent_id,
        judge_label=parent_label,
        origin_chain=base_chain,
        downstream_reports=downstream_reports,
        report_text=report_text,
        dispatch_session_id=dispatch_session_id,
        judgement_mode="workflow_assess" if has_assess_workflow_report else "",
    )
    queue_origin_judgement_message(
        project=project,
        file=file,
        judge_id=parent_id,
        judge_label=parent_label,
        sender_id="",
        sender_label="子ポワン一括返答",
        report_text=report_text,
        required_judgement=required,
        source="origin-report-judgement",
        reason="origin-worker-gate-complete",
    )
    log_server_event(
        "info",
        "origin-worker-gate-bundle-routed",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "parentId": parent_id,
            "parentLabel": parent_label,
            "dispatchSessionId": dispatch_session_id,
            "arrived": gate_status.get("arrived"),
            "expected": gate_status.get("expected"),
            "reportCount": len(downstream_reports),
        },
    )


def route_origin_achieved(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> None:
    origin_chain = normalize_origin_chain(required_judgement.get("originChain"))
    upstream = origin_upstream(origin_chain)
    report_text = str(required_judgement.get("reportText") or "").strip()
    if route_origin_phase_achieved_next(
        project=project,
        file=file,
        node_id=node_id,
        receiver_label=receiver_label,
        required_judgement=required_judgement,
        decision=decision,
    ):
        return
    if not upstream:
        if hold_root_workflow_achieved(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            required_judgement=required_judgement,
            decision=decision,
        ):
            return
        if queue_root_workflow_parent_followup(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            required_judgement=required_judgement,
            decision=decision,
        ):
            return
        conversation = STORE.active_conversation(project, file, node_id)
        resolved_lines = [
            "由来つき報告を達成として完了しました。",
            "",
            "報告:",
            str(decision.get("report") or "").strip() or "報告本文なし。",
            "",
            "方向性提案:",
            str(decision.get("directionProposal") or "").strip() or "方向性提案なし。",
            "",
            f"判定理由: {decision.get('reason') or ''}",
        ]
        emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation["id"]),
            kind="origin_report_resolved",
            role="system",
            text="\n".join(resolved_lines).strip(),
            receiver_label=receiver_label,
            source="origin-report-judgement",
            metadata={"originSchema": ORIGIN_JUDGEMENT_SCHEMA},
        )
        log_server_event(
            "info",
            "origin-report-resolved-at-root",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "receiverLabel": receiver_label,
                "reason": decision.get("reason"),
            },
        )
        return
    promoted_text = render_origin_promoted_report(
        judge_label=receiver_label,
        decision=decision,
        report_text=report_text,
    )
    upstream_id = str(upstream.get("id") or "")
    upstream_label = str(upstream.get("name") or powan_label_from_document(STORE.load_document(project, file), upstream_id))
    downstream_reports = [
        {
            "childId": node_id,
            "childName": receiver_label,
            "status": "achieved",
            "originChain": origin_chain,
            "reportText": limit_prompt_text(promoted_text, 12000),
        }
    ]
    required = build_required_origin_judgement(
        judge_id=upstream_id,
        judge_label=upstream_label,
        origin_chain=normalize_origin_chain(upstream.get("originChain")),
        downstream_reports=downstream_reports,
        report_text=promoted_text,
        dispatch_session_id=str(required_judgement.get("dispatchSessionId") or ""),
    )
    queue_origin_judgement_message(
        project=project,
        file=file,
        judge_id=upstream_id,
        judge_label=upstream_label,
        sender_id=node_id,
        sender_label=receiver_label,
        report_text=promoted_text,
        required_judgement=required,
        source="origin-report-judgement",
        reason="origin-judgement-achieved-promote",
    )
    log_server_event(
        "info",
        "origin-report-promoted",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "fromId": node_id,
            "fromLabel": receiver_label,
            "toId": upstream_id,
            "toLabel": upstream_label,
            "originDepth": len(origin_chain),
            "reason": decision.get("reason"),
        },
    )


def route_origin_unmet(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> None:
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list) or not reports:
        log_server_event(
            "error",
            "origin-report-unmet-no-downstream",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "receiverLabel": receiver_label,
                "requiredJudgement": required_judgement,
            },
        )
        return
    target_reports = select_origin_unmet_return_reports(reports, decision)
    if not target_reports:
        log_server_event(
            "error",
            "origin-report-unmet-no-targets",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "receiverLabel": receiver_label,
                "returnTargets": decision.get("returnTargets"),
                "reason": decision.get("reason"),
            },
        )
        return
    document = STORE.load_document(project, file)
    queued = 0
    for report in target_reports:
        if not isinstance(report, dict):
            continue
        child_id = str(report.get("childId") or "").strip()
        if not child_id:
            continue
        child_label = str(report.get("childName") or powan_label_from_document(document, child_id)).strip() or "名前のないポワン"
        origin_chain = normalize_origin_chain(report.get("originChain"))
        unmet_text = render_origin_unmet_instruction(
            judge_label=receiver_label,
            decision=decision,
            report=report,
        )
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        workflow_context = normalize_origin_workflow_context(workflow_validation.get("workflow"))
        queue_source = "origin-report-unmet"
        workflow_payload: dict[str, Any] = {}
        if workflow_context and str(workflow_context.get("stage") or "") == "run-phase":
            attempt = int(workflow_context.get("attempt") or 1)
            max_attempts = int(workflow_context.get("maxAttempts") or ORIGIN_WORKFLOW_MAX_ATTEMPTS)
            if attempt >= max_attempts:
                # 差し戻しの繰り返し上限。これ以上回さずユーザーへエスカレーションする。
                judge_conversation = STORE.active_conversation(project, file, node_id)
                emit_conversation_event(
                    project=project,
                    file=file,
                    node_id=node_id,
                    conversation_id=int(judge_conversation["id"]),
                    kind="origin_workflow_return_exhausted",
                    role="system",
                    text=(
                        f"「{child_label}」への差し戻しが{max_attempts}回に達したため、このワークフローを停止しました。\n"
                        f"未達理由: {str(decision.get('reason') or '')}\n"
                        "人間の判断が必要です。指示を修正して再開してください。"
                    ),
                    receiver_label=receiver_label,
                    source="origin-report-unmet",
                    metadata={"workflowId": workflow_context.get("workflowId"), "childId": child_id},
                )
                STORE.record_workflow_event(
                    project,
                    file,
                    str(workflow_context.get("workflowId") or ""),
                    node_id,
                    "run-phase",
                    "return-exhausted",
                    "blocked",
                    {"childId": child_id, "attempt": attempt, "maxAttempts": max_attempts, "reason": decision.get("reason")},
                )
                log_server_event(
                    "warn",
                    "origin-report-unmet-return-exhausted",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "judgeId": node_id,
                        "childId": child_id,
                        "attempt": attempt,
                        "maxAttempts": max_attempts,
                    },
                )
                continue
            workflow_payload = {
                **workflow_context,
                "attempt": attempt + 1,
                "originChain": origin_chain,
            }
            phase = workflow_payload.get("phase") if isinstance(workflow_payload.get("phase"), dict) else {}
            phases = workflow_payload.get("phases") if isinstance(workflow_payload.get("phases"), list) else []
            phase_index = int(workflow_payload.get("phaseIndex") or 0)
            text = origin_workflow_instruction_text(
                stage="run-phase",
                objective=str(workflow_payload.get("objective") or ""),
                phase=phase,
                phase_index=phase_index if phases else None,
                phase_count=len(phases) if phases else None,
                extra_instruction=unmet_text,
            )
            queue_source = "origin-workflow-retry"
        else:
            text = unmet_text
        conversation = STORE.active_conversation(project, file, child_id)
        message = emit_conversation_event(
            project=project,
            file=file,
            node_id=child_id,
            conversation_id=int(conversation["id"]),
            kind="origin_workflow_retry" if workflow_payload else "origin_report_unmet",
            role="user",
            text=text,
            receiver_label=child_label,
            source=queue_source,
            metadata={
                "originSchema": ORIGIN_JUDGEMENT_SCHEMA,
                "judgeId": node_id,
                "judgeLabel": receiver_label,
                "workflowId": workflow_payload.get("workflowId") if workflow_payload else None,
                "workflowStage": workflow_payload.get("stage") if workflow_payload else None,
            },
        )
        incoming = build_incoming_message_payload(
            source=queue_source,
            text=text,
            sender_node_id=node_id,
            sender_label=receiver_label,
            receiver_node_id=child_id,
            receiver_label=child_label,
            conversation_id=int(conversation["id"]),
            user_message_id=int(message["id"]) if message.get("id") is not None else None,
        )
        incoming["originChain"] = origin_chain
        incoming["originRoute"] = {
            "kind": "unmet_return",
            "reportBackOnComplete": True,
            "originChain": origin_chain,
            "judge": {
                "id": node_id,
                "name": receiver_label,
            },
            "reason": decision.get("reason"),
        }
        if workflow_payload:
            incoming["originWorkflow"] = workflow_payload
        STORE.queue_pending_codex_message(
            project,
            file,
            child_id,
            int(conversation["id"]),
            int(message["id"]),
            source=queue_source,
            sender_id=node_id,
            sender_label=receiver_label,
            payload=incoming,
        )
        schedule_pending_codex_drain(project, file, child_id, reason="origin-judgement-unmet-return")
        queued += 1
    log_server_event(
        "info",
        "origin-report-unmet-routed",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "receiverLabel": receiver_label,
            "queued": queued,
            "targetCount": len(target_reports),
            "returnTargets": decision.get("returnTargets"),
            "reason": decision.get("reason"),
        },
    )


def route_origin_assess_possible(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    required_judgement: dict[str, Any],
    decision: dict[str, Any],
) -> None:
    reports = required_judgement.get("downstreamReports")
    if not isinstance(reports, list) or not reports:
        return
    routed_count = 0
    for report in reports:
        if not isinstance(report, dict):
            continue
        workflow_validation = report.get("workflowValidation") if isinstance(report.get("workflowValidation"), dict) else {}
        if (
            workflow_validation.get("required")
            and workflow_validation.get("valid", True)
            and str(workflow_validation.get("stage") or "") == "assess"
        ):
            workflow = normalize_origin_workflow_context(workflow_validation.get("workflow"))
            workflow_validation = {
                **workflow_validation,
                "decision": {
                    **(workflow_validation.get("decision") if isinstance(workflow_validation.get("decision"), dict) else {}),
                    "proposal": str(decision.get("nextInstruction") or ""),
                    "report": str(decision.get("report") or ""),
                },
                "workflow": workflow,
            }
            if queue_origin_workflow_continuation_from_result(
                project=project,
                file=file,
                parent_id=node_id,
                parent_label=receiver_label,
                result={
                    "nodeId": str(report.get("childId") or ""),
                    "meaning": str(report.get("childName") or "名前のないポワン"),
                    "workflowValidation": workflow_validation,
                },
            ):
                routed_count += 1
                log_server_event(
                    "info",
                    "origin-workflow-assess-possible-routed",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "parentId": node_id,
                        "parentLabel": receiver_label,
                        "childId": report.get("childId"),
                        "childName": report.get("childName"),
                        "reason": decision.get("reason"),
                    },
                )
    if not routed_count:
        log_server_event(
            "warning",
            "origin-workflow-assess-possible-no-route",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "parentId": node_id,
                "parentLabel": receiver_label,
                "reportCount": len(reports),
            },
        )


def handle_origin_judgement_result(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    group: list[dict[str, Any]],
    incoming_message: dict[str, Any],
    result: dict[str, Any],
) -> None:
    required = incoming_message.get("requiredJudgement") if isinstance(incoming_message.get("requiredJudgement"), dict) else {}
    if not required.get("required"):
        return
    assistant = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else {}
    assistant_text = str(result.get("assistantRawText") or (assistant or {}).get("text") or "").strip()
    decision, validation_error = parse_origin_judgement_response(assistant_text, required)
    sender_id = str(group[0].get("senderId") or "") or None
    sender_label = str(group[0].get("senderLabel") or "由来報告")
    if not decision:
        queue_origin_judgement_retry(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            sender_id=sender_id,
            sender_label=sender_label,
            required_judgement=required,
            validation_error=validation_error,
            previous_output=assistant_text,
        )
        return
    achieved_validation_error = validate_origin_achieved_without_blockers(decision, required)
    if achieved_validation_error:
        queue_origin_judgement_retry(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            sender_id=sender_id,
            sender_label=sender_label,
            required_judgement=required,
            validation_error=achieved_validation_error,
            previous_output=assistant_text,
        )
        return
    target_validation_error = validate_origin_return_targets(decision, required)
    if target_validation_error:
        queue_origin_judgement_retry(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            sender_id=sender_id,
            sender_label=sender_label,
            required_judgement=required,
            validation_error=target_validation_error,
            previous_output=assistant_text,
        )
        return
    log_server_event(
        "info",
        "origin-report-judgement-accepted",
        {
            "console": True,
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "receiverLabel": receiver_label,
            "status": decision.get("status"),
            "reason": decision.get("reason"),
            "pendingIds": [item.get("id") for item in group],
        },
    )
    if str(required.get("judgementMode") or "") == "workflow_assess" and decision["status"] == "possible":
        route_origin_assess_possible(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            required_judgement=required,
            decision=decision,
        )
    elif decision["status"] == "achieved":
        route_origin_achieved(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            required_judgement=required,
            decision=decision,
        )
    else:
        route_origin_unmet(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            required_judgement=required,
            decision=decision,
        )


def schedule_pending_codex_drain(project: str, file: str, node_id: str, reason: str = "pending-codex-drain") -> None:
    key = pending_codex_drain_key(project, file, node_id)
    with PENDING_CODEX_DRAIN_LOCK:
        if key in PENDING_CODEX_DRAIN_KEYS:
            return
        PENDING_CODEX_DRAIN_KEYS.add(key)
    threading.Thread(
        target=drain_pending_codex_messages,
        args=(project, file, node_id, key, reason),
        name=f"abc-pending-codex-{node_id}",
        daemon=True,
    ).start()


def schedule_all_pending_codex_drains(reason: str = "pending-codex-drain") -> int:
    if not AGENT_FEATURES_ENABLED:
        log_server_event("info", "pending-codex-drains-disabled", {"reason": reason})
        return 0
    targets = STORE.list_pending_codex_message_targets()
    for target in targets:
        schedule_pending_codex_drain(
            str(target["project"]),
            str(target["documentName"]),
            str(target["powanId"]),
            reason=reason,
        )
    if targets:
        log_server_event(
            "info",
            "pending-codex-drains-scheduled",
            {
                "console": True,
                "reason": reason,
                "targetCount": len(targets),
                "messageCount": sum(int(target.get("count") or 0) for target in targets),
            },
        )
    return len(targets)


def drain_pending_codex_messages(project: str, file: str, node_id: str, drain_key: str, reason: str) -> None:
    try:
        while True:
            if actual_active_agent_runs(project, file, node_id=node_id):
                time.sleep(1)
                continue
            items = STORE.claim_pending_codex_messages(project, file, node_id, limit=20)
            if not items:
                return
            groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
            for item in items:
                group_key = (int(item["conversationId"]), pending_item_delegated_task_id(item))
                groups.setdefault(group_key, []).append(item)
            for (conversation_id, group_task_id), group in groups.items():
                if any(pending_item_requires_origin_judgement(item) for item in group):
                    origin_items = [item for item in group if pending_item_requires_origin_judgement(item)]
                    process_item = origin_items[0]
                    requeue_ids = [
                        int(item["id"])
                        for item in group
                        if int(item["id"]) != int(process_item["id"])
                    ]
                    if requeue_ids:
                        STORE.finish_pending_codex_messages(
                            project,
                            requeue_ids,
                            "pending",
                            error_text="waiting for origin judgement item to finish",
                        )
                    group = [process_item]
                    conversation_id = int(process_item["conversationId"])
                pending_ids = [int(item["id"]) for item in group]
                receiver_label = powan_label_from_document(STORE.load_document(project, file), node_id)
                text = render_pending_codex_message_bundle(group)
                required_for_text = (
                    (group[0].get("payload") or {}).get("requiredJudgement")
                    if isinstance(group[0].get("payload"), dict)
                    else None
                )
                if isinstance(required_for_text, dict):
                    text = origin_judgement_text(
                        report_text=str(required_for_text.get("reportText") or text),
                        required_judgement=required_for_text,
                    )
                target_conversation_id = int(conversation_id)
                if not any(pending_item_requires_origin_judgement(item) for item in group):
                    active_conversation = STORE.active_conversation(project, file, node_id)
                    active_conversation_id = int(active_conversation["id"])
                    if active_conversation_id != int(conversation_id):
                        copied_message = STORE.append_conversation_message_to_conversation(
                            project,
                            file,
                            node_id,
                            active_conversation_id,
                            "user",
                            text,
                        )
                        group = [
                            {
                                **item,
                                "conversationId": active_conversation_id,
                                "messageId": int(copied_message["id"]),
                                "text": text,
                                "messageCreatedAt": copied_message.get("createdAt") or "",
                            }
                            for item in group
                        ]
                        target_conversation_id = active_conversation_id
                        log_server_event(
                            "info",
                            "pending-codex-message-moved-to-active-conversation",
                            {
                                "console": True,
                                "project": STORE.safe_project_name(project),
                                "file": STORE.safe_powan_name(file),
                                "nodeId": node_id,
                                "fromConversationId": int(conversation_id),
                                "toConversationId": active_conversation_id,
                                "pendingIds": pending_ids,
                                "messageId": int(copied_message["id"]),
                            },
                        )
                pre_message = {
                    "id": int(group[-1]["messageId"]),
                    "conversationId": int(target_conversation_id),
                    "role": group[-1].get("role") or "user",
                    "text": group[-1].get("text") or "",
                    "createdAt": group[-1].get("messageCreatedAt") or group[-1].get("createdAt") or "",
                }
                incoming_message = build_pending_codex_incoming_message(
                    node_id=node_id,
                    receiver_label=receiver_label,
                    conversation_id=int(conversation_id),
                    text=text,
                    items=group,
                )
                delegated_task_id = str(incoming_message.get("taskId") or group_task_id or "").strip() or None
                run_source = str(group[0].get("source") or "command-child-return")
                log_server_event(
                    "info",
                    "pending-codex-messages-dispatch",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "nodeId": node_id,
                        "conversationId": int(target_conversation_id),
                        "count": len(group),
                        "pendingIds": pending_ids,
                        "reason": reason,
                    },
                )
                try:
                    result = run_powan_codex_message(
                        node_id,
                        project=project,
                        file=file,
                        text=text,
                        include_meaning_tree=False,
                        include_direct_child_code=False,
                        attachments=[],
                        source=run_source,
                        sender_node_id=str(group[0].get("senderId") or "") or None,
                        sender_label_override=str(group[0].get("senderLabel") or "DB未処理メッセージ"),
                        pre_appended_user_message=pre_message,
                        incoming_message=incoming_message,
                        delegated_task_id=delegated_task_id,
                    )
                except HTTPException as exc:
                    if exc.status_code == 409:
                        STORE.finish_pending_codex_messages(project, pending_ids, "pending", error_text=str(exc.detail))
                        time.sleep(1)
                        break
                    STORE.finish_pending_codex_messages(project, pending_ids, "failed", error_text=str(exc.detail))
                    if delegated_task_id:
                        task = TASK_LEDGER.get_task(delegated_task_id)
                        if task and task.get("status") in {"queued", "running", "stalled"}:
                            fail_unstarted_codex_task(
                                project=project,
                                file=file,
                                task=task,
                                error_text=str(exc.detail),
                                source="child-continuation-dispatch-failed",
                            )
                except Exception as exc:
                    STORE.finish_pending_codex_messages(project, pending_ids, "failed", error_text=repr(exc))
                    if delegated_task_id:
                        task = TASK_LEDGER.get_task(delegated_task_id)
                        if task and task.get("status") in {"queued", "running", "stalled"}:
                            fail_unstarted_codex_task(
                                project=project,
                                file=file,
                                task=task,
                                error_text=repr(exc),
                                source="child-continuation-dispatch-crashed",
                            )
                else:
                    if isinstance(incoming_message.get("requiredJudgement"), dict):
                        handle_origin_judgement_result(
                            project=project,
                            file=file,
                            node_id=node_id,
                            receiver_label=receiver_label,
                            group=group,
                            incoming_message=incoming_message,
                            result=result,
                        )
                    STORE.finish_pending_codex_messages(project, pending_ids, "processed")
    finally:
        with PENDING_CODEX_DRAIN_LOCK:
            PENDING_CODEX_DRAIN_KEYS.discard(drain_key)


def short_codex_command(command: str) -> str:
    clean = " ".join(str(command or "").split())
    if len(clean) <= 220:
        return clean
    return f"{clean[:220]}..."


def is_child_command_execution(command: str) -> bool:
    clean = str(command or "")
    return (
        "command-children" in clean
        or "agent-command-children" in clean
        or '"instructions"' in clean
        or '\\"instructions\\"' in clean
    )


def is_target_command_execution(command: str) -> bool:
    clean = str(command or "")
    return "command-targets" in clean or "agent-command-targets" in clean


def codex_event_progress_text(event: dict[str, Any]) -> str:
    event_type = str(event.get("type") or "").strip()
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    item_type = str(item.get("type") or "").strip()
    if event_type == "item.started" and item_type == "command_execution":
        raw_command = str(item.get("command") or "")
        command = short_codex_command(raw_command)
        if is_target_command_execution(raw_command):
            return "対象ポワンへの直接指示を送信中..."
        if is_child_command_execution(raw_command):
            return "子ポワンへの指示を送信中..."
        return f"コマンド開始: `{compact_console_text(command, 30)}`" if command else "コマンド開始"
    if event_type == "item.completed" and item_type == "command_execution":
        raw_command = str(item.get("command") or "")
        command = short_codex_command(raw_command)
        exit_code = item.get("exit_code")
        output = strip_json_code_fence(str(item.get("aggregated_output") or ""))
        if output.startswith("{"):
            try:
                payload = loads_generated_json(output)
                result = payload.get("result") if isinstance(payload, dict) else None
                if isinstance(result, dict) and ("sent" in result or "skipped" in result or "dispatchSessionId" in result):
                    target_command = is_target_command_execution(raw_command) or isinstance(result.get("sentTargets"), list)
                    sent = result.get("sent")
                    skipped = result.get("skipped")
                    failed = result.get("failed")
                    status = result.get("status")
                    dispatch_session_id = result.get("dispatchSessionId")
                    sent_key = "sentTargets" if target_command else "sentChildren"
                    sent_children = result.get(sent_key) if isinstance(result.get(sent_key), list) else []
                    sent_names = [
                        str(child.get("title") or child.get("childId") or "").strip()
                        for child in sent_children
                        if isinstance(child, dict)
                    ]
                    label = "対象ポワンへの直接指示送信" if target_command else "子ポワンへの指示送信"
                    lines = [f"{label}: {status or 'accepted'}"]
                    if sent is not None:
                        lines.append(f"送信: {sent}件")
                    if skipped is not None:
                        lines.append(f"対象外: {skipped}件")
                    if failed is not None:
                        lines.append(f"失敗: {failed}件")
                    if sent_names:
                        lines.append(f"送信先: {', '.join(name for name in sent_names if name)}")
                    if dispatch_session_id:
                        lines.append(f"一括指示ID: {dispatch_session_id}")
                    return "\n".join(lines)
            except json.JSONDecodeError:
                pass
        head = "コマンド完了"
        if exit_code is not None:
            head += f" exit={exit_code}"
        if is_target_command_execution(raw_command):
            return f"対象ポワンへの直接指示送信完了 exit={exit_code}"
        if is_child_command_execution(raw_command):
            return f"子ポワンへの指示送信完了 exit={exit_code}"
        if command:
            head += f": `{compact_console_text(command, 30)}`"
        if output:
            return f"{head}\n出力: {compact_console_text(output, 30)}"
        return head
    if event_type in {"item.started", "item.completed"} and item_type == "file_change":
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        parts: list[str] = []
        for change in changes[:5]:
            if not isinstance(change, dict):
                continue
            path = str(change.get("path") or "").strip()
            kind = str(change.get("kind") or "").strip()
            if path:
                parts.append(f"{kind or 'change'} {path}")
        status = "開始" if event_type == "item.started" else "完了"
        return f"ファイル変更{status}: " + (", ".join(parts) if parts else "詳細なし")
    return ""


def conversation_event_should_discord(kind: str, source: str = "") -> bool:
    if source == "discord" and kind == "assistant_reply":
        return False
    return kind in {
        "assistant_reply",
        "codex_progress",
        "child_command_sent",
        "child_report_returned",
        "child_report_summary",
    }


def codex_failure_display_text(result: Any) -> str:
    details: list[str] = []
    for line in str(getattr(result, "stdout", "") or "").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get("item") if event.get("type") == "item.completed" else None
        if isinstance(item, dict) and item.get("type") == "error" and item.get("message"):
            details.append(str(item["message"]).strip())
        elif event.get("type") == "error" and (event.get("message") or event.get("error")):
            details.append(str(event.get("message") or event.get("error")).strip())
    if not details:
        stderr_lines = [line.strip() for line in str(getattr(result, "stderr", "") or "").splitlines() if line.strip()]
        details.extend(stderr_lines[-6:])
    unique_details = list(dict.fromkeys(detail for detail in details if detail))
    returncode = int(getattr(result, "returncode", 0) or 0)
    head = "Codex実行に失敗しました。"
    if returncode:
        head += f" (exit={returncode})"
    detail = limit_prompt_text("\n".join(unique_details), 2000)
    return f"{head}\n{detail}" if detail else head


def emit_conversation_event(
    *,
    project: str,
    file: str,
    node_id: str,
    conversation_id: int,
    kind: str,
    role: str,
    text: str,
    receiver_label: str,
    source: str = "",
    metadata: dict[str, Any] | None = None,
    run_id: int | None = None,
) -> dict[str, Any]:
    clean = str(text or "").strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Message text is required")
    message = STORE.append_conversation_message_to_conversation(
        project,
        file,
        node_id,
        int(conversation_id),
        role,
        clean,
        notify=False,
        source=source,
        kind=kind,
        run_id=run_id,
        metadata=metadata,
    )
    payload = {
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "nodeId": node_id,
        "conversationId": int(conversation_id),
        "messageId": message.get("id"),
        "kind": kind,
        "role": role,
        "source": source,
        "runId": int(run_id) if run_id is not None else None,
        "messageLength": len(clean),
        **(metadata or {}),
    }
    log_server_event("info", "conversation-event-emitted", payload)
    publish_conversation_message(
        {
            **payload,
            "message": {
                "id": message.get("id"),
                "role": role,
                "text": clean,
                "source": source,
                "kind": kind,
                "runId": int(run_id) if run_id is not None else None,
                "metadata": metadata or {},
            },
        }
    )
    if conversation_event_should_discord(kind, source=source):
        fanout_powan_conversation_text_to_discord(
            project=project,
            file=file,
            node_id=node_id,
            receiver_label=receiver_label,
            text=clean,
            reason=f"conversation-event:{kind}",
        )
    return message


def create_codex_progress_callback(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    conversation_id: int,
    run_id: int,
    task_id: str = "",
) -> Callable[[dict[str, Any]], None]:
    lock = threading.RLock()
    pending_agent_text = ""

    def append_progress(text: str) -> None:
        clean = str(text or "").strip()
        if not clean:
            return
        message = emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=int(conversation_id),
            kind="codex_progress",
            role="system",
            text=clean,
            receiver_label=receiver_label,
            source="codex-progress",
            metadata={
                "runId": int(run_id),
                **({"taskId": str(task_id)} if str(task_id).strip() else {}),
            },
            run_id=int(run_id),
        )
        log_server_event(
            "info",
            "codex-progress-message-appended",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": int(conversation_id),
                "runId": int(run_id),
                "taskId": str(task_id or ""),
                "messageId": message.get("id"),
                "messageLength": len(clean),
            },
        )

    def flush_pending_agent() -> None:
        nonlocal pending_agent_text
        if pending_agent_text:
            append_progress(pending_agent_text)
            pending_agent_text = ""

    def callback(event: dict[str, Any]) -> None:
        nonlocal pending_agent_text
        if not isinstance(event, dict):
            return
        event_type = str(event.get("type") or "").strip()
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        item_type = str(item.get("type") or "").strip()
        with lock:
            if event_type == "item.completed" and item_type == "agent_message":
                pending_agent_text = str(item.get("text") or "").strip()
                return
            if event_type in {"turn.completed", "turn.failed", "turn.cancelled", "turn.timeout"}:
                pending_agent_text = ""
                return
            progress = codex_event_progress_text(event)
            if progress:
                # A later command/file event proves that the held agent message
                # was commentary.  Bookkeeping events (for example todo-list
                # updates) do not: the held text may be the final answer and is
                # discarded by the terminal event above.
                flush_pending_agent()
                append_progress(progress)

    return callback


def run_powan_codex_message(
    node_id: str,
    *,
    project: str,
    file: str,
    text: str,
    include_meaning_tree: bool = False,
    include_direct_child_code: bool = False,
    attachments: list[dict[str, Any]] | None = None,
    source: str = "conversation",
    sender_node_id: str | None = None,
    sender_label_override: str | None = None,
    pre_appended_user_message: dict[str, Any] | None = None,
    incoming_message: dict[str, Any] | None = None,
    conversation_id: int | None = None,
    delegated_task_id: str | None = None,
) -> dict[str, Any]:
    document = STORE.load_document(project, file)
    current_node = next(
        (node for node in document.get("nodes") or [] if isinstance(node, dict) and str(node.get("id")) == node_id),
        None,
    )
    if current_node is None:
        raise HTTPException(status_code=404, detail="Powan not found")
    receiver_label = powan_label_from_document(document, node_id)
    sender_label = (
        sender_label_override
        or (powan_label_from_document(document, sender_node_id) if sender_node_id else "ユーザー")
    )
    materialized_attachments = materialize_conversation_attachments(project, attachments or [])
    if pre_appended_user_message is not None:
        user_message = pre_appended_user_message
        pre_appended_conversation_id = int(user_message.get("conversationId") or 0)
        if pre_appended_conversation_id <= 0:
            raise HTTPException(status_code=500, detail="Pre-appended user message is missing conversationId")
        conversation_payload = STORE.conversation_messages_by_id(project, file, node_id, pre_appended_conversation_id)
        conversation = conversation_payload["conversation"]
        messages = conversation_payload["messages"]
    else:
        if conversation_id is not None:
            conversation_payload = STORE.conversation_messages_by_id(project, file, node_id, int(conversation_id))
            conversation = conversation_payload["conversation"]
        else:
            conversation = STORE.active_conversation(project, file, node_id)
        resolved_conversation_id = int(conversation["id"])
        log_powan_work_status(
            "received",
            project=project,
            file=file,
            source=source,
            sender_id=sender_node_id,
            sender_label=sender_label,
            receiver_id=node_id,
            receiver_label=receiver_label,
            conversation_id=resolved_conversation_id,
            extra={
                "textMetadata": log_content_descriptor(text),
                "messageLength": len(text.strip()),
                "includeMeaningTree": bool(include_meaning_tree),
                "includeDirectChildCode": bool(include_direct_child_code),
                "attachmentCount": len(materialized_attachments),
            },
        )
        user_message = emit_conversation_event(
            project=project,
            file=file,
            node_id=node_id,
            conversation_id=resolved_conversation_id,
            kind="user_message",
            role="user",
            text=conversation_record_text(text, materialized_attachments),
            receiver_label=receiver_label,
            source=source,
        )
        log_server_event(
            "info",
            "powan-user-message-appended",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": resolved_conversation_id,
                "messageId": user_message.get("id"),
                "source": source,
                "senderNodeId": sender_node_id,
                "messageLength": len(text.strip()),
            },
        )
        messages = STORE.conversation_messages_by_id(project, file, node_id, resolved_conversation_id)["messages"]
    if not delegated_task_id and source == "conversation":
        direct_task = TASK_LEDGER.create_task(
            project=STORE.safe_project_name(project),
            document_name=STORE.safe_powan_name(file),
            agent_id=node_id,
            agent_name=receiver_label,
            instruction=text,
            issuer_kind="canvas-user",
            issuer_label=sender_label or "Canvasユーザー",
            conversation_id=int(conversation["id"]),
        )
        delegated_task_id = str(direct_task["taskId"])
        log_server_event(
            "info",
            "conversation-task-created",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": int(conversation["id"]),
                "messageId": user_message.get("id"),
                "taskId": delegated_task_id,
            },
        )
    if delegated_task_id:
        TASK_LEDGER.link_conversation(
            delegated_task_id,
            conversation_id=int(conversation["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
        )
    incoming_message_payload = (
        dict(incoming_message)
        if isinstance(incoming_message, dict)
        else build_incoming_message_payload(
            source=source,
            text=text,
            sender_node_id=sender_node_id,
            sender_label=sender_label,
            receiver_node_id=node_id,
            receiver_label=receiver_label,
            conversation_id=int(conversation["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
        )
    )
    if delegated_task_id:
        incoming_message_payload["taskId"] = delegated_task_id
    agent_mode = document_is_agent_mode(document)
    if not agent_mode:
        STORE.materialize_document_nodes(project, file, document)
    project_root_path = sync_codex_workspace(project)
    materialized_files = (
        agent_workspace_file_map(project_root_path, document)
        if agent_mode
        else STORE.materialized_file_map(project, file, document, workspace_root=project_root_path)
    )
    settings = load_app_settings()
    requested_codex_sandbox = normalize_codex_sandbox(settings.get("codexSandbox"))
    agent_permissions = normalize_agent_permissions(current_node.get("permissions"))
    agent_sandbox = str(agent_permissions.get("sandbox") or "").strip()
    codex_sandbox = normalize_codex_sandbox(agent_sandbox) if agent_sandbox else requested_codex_sandbox
    global_codex_model = normalize_codex_model(settings.get("codexModel"))
    agent_codex_model = normalize_codex_model(current_node.get("model"))
    preference = settings["conversationModelPreferences"].get(conversation_model_key(project, file, node_id), {})
    codex_model = preference.get("model") or agent_codex_model or global_codex_model
    try:
        codex_model = AVAILABLE_MODELS.choose(codex_model)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"使用できるモデルを確認できません: {exc}") from exc
    global_reasoning_effort = normalize_codex_reasoning_effort(settings.get("codexReasoningEffort"))
    agent_reasoning_raw = str(current_node.get("reasoningEffort") or "").strip()
    codex_reasoning_effort = (
        normalize_codex_reasoning_effort(agent_reasoning_raw)
        if agent_reasoning_raw
        else global_reasoning_effort
    )
    codex_reasoning_effort = AVAILABLE_MODELS.reasoning(codex_model, preference.get("reasoningEffort") or codex_reasoning_effort)
    previous_runs = STORE.list_agent_runs(project, file, limit=100)
    previous_run = next((r for r in previous_runs if r.get("powanId") == node_id and r.get("conversationId") == conversation["id"]), None)
    if previous_run and previous_run.get("codexModel") and previous_run["codexModel"] != codex_model:
        # Carry the conversation text into a new Codex thread when changing models.
        conversation = {**conversation, "codexThreadId": None}
    log_server_event(
        "info",
        "codex-exec-start",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "conversationId": conversation["id"],
            "source": source,
            "hasThread": bool(conversation.get("codexThreadId")),
            "messageLength": len(text.strip()),
            "includeMeaningTree": bool(include_meaning_tree),
            "includeDirectChildCode": bool(include_direct_child_code),
            "attachmentCount": len(materialized_attachments),
            "attachmentPathCount": sum(1 for attachment in materialized_attachments if isinstance(attachment, dict) and attachment.get("path")),
            "codexSandbox": codex_sandbox,
            "requestedCodexSandbox": requested_codex_sandbox,
            "codexModel": codex_model,
            "codexReasoningEffort": codex_reasoning_effort,
            "codexWorkspace": str(project_root_path),
        },
    )
    log_powan_work_status(
        "working",
        project=project,
        file=file,
        source=source,
        sender_id=sender_node_id,
        sender_label=sender_label,
        receiver_id=node_id,
        receiver_label=receiver_label,
        conversation_id=conversation["id"],
        extra={
            "textMetadata": log_content_descriptor(text),
            "hasThread": bool(conversation.get("codexThreadId")),
            "codexSandbox": codex_sandbox,
            "requestedCodexSandbox": requested_codex_sandbox,
            "codexModel": codex_model,
            "codexReasoningEffort": codex_reasoning_effort,
            "includeDirectChildCode": bool(include_direct_child_code),
        },
    )
    suppress_assistant_display = should_suppress_root_workflow_judgement_display(
        incoming_message_payload
    )
    run_payload = {
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "nodeId": node_id,
        "conversationId": conversation["id"],
        "threadId": conversation.get("codexThreadId"),
        "source": source,
        "userText": text,
        "includeMeaningTree": bool(include_meaning_tree),
        "includeDirectChildCode": bool(include_direct_child_code),
        "attachmentCount": len(materialized_attachments),
        "codexSandbox": codex_sandbox,
        "codexModel": codex_model,
        "codexReasoningEffort": codex_reasoning_effort,
        "incomingKind": incoming_message_payload.get("kind"),
        "incomingFrom": incoming_message_payload.get("from"),
        "allowedAction": incoming_message_payload.get("allowedAction"),
        "commandChildren": incoming_message_payload.get("commandChildren"),
        "originDepth": len(normalize_origin_chain(incoming_message_payload.get("originChain"))),
        "requiresOriginJudgement": bool(
            isinstance(incoming_message_payload.get("requiredJudgement"), dict)
            and incoming_message_payload.get("requiredJudgement", {}).get("required")
        ),
        "delegatedTaskId": delegated_task_id or "",
        "displayPolicy": "suppress" if suppress_assistant_display else "publish",
    }
    agent_run = STORE.start_agent_run(project, conversation["id"], node_id, run_payload)
    register_codex_state_monitor_target(project, file)
    state_task_id = str(delegated_task_id or "")
    if state_task_id:
        TASK_LEDGER.mark_running(
            state_task_id,
            conversation_id=int(conversation["id"]),
            agent_run_id=int(agent_run["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
        )
    else:
        state_task = TASK_LEDGER.create_task(
            project=STORE.safe_project_name(project),
            document_name=STORE.safe_powan_name(file),
            agent_id=node_id,
            agent_name=receiver_label,
            instruction=text,
            issuer_kind=str(source or "conversation"),
            issuer_label=str(sender_label or "Canvasユーザー"),
            conversation_id=int(conversation["id"]),
            status="running",
            agent_run_id=int(agent_run["id"]),
        )
        state_task_id = str(state_task["taskId"])
        TASK_LEDGER.mark_running(
            state_task_id,
            conversation_id=int(conversation["id"]),
            agent_run_id=int(agent_run["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
        )
    registered = apply_codex_state_observation(
        project=project,
        file=file,
        run_id=int(agent_run["id"]),
        task_id=state_task_id,
        observation={
            "stateEvent": "run.registered",
            "runtimeState": "starting",
            "attemptNo": 1,
            "processRunning": False,
            "connectionState": "starting",
            "statusReason": "Codex process launch is pending",
        },
        source="application:run-registered",
    )
    if isinstance(registered.get("run"), dict):
        agent_run = registered["run"]

    def record_process_started(pid: int) -> None:
        # run_codex immediately follows this compatibility callback with the
        # revisioned process.started observation.  Do not create a second
        # writer here (and do not guess the retry attempt number).
        log_server_event(
            "debug",
            "codex-process-start-callback-observed",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "runId": int(agent_run["id"]),
                "taskId": state_task_id,
                "processPid": int(pid),
                "source": "codex-bridge-compatibility-callback",
            },
        )

    def record_runtime_update(values: dict[str, Any]) -> dict[str, Any]:
        state_event = str(values.get("stateEvent") or "process.heartbeat").strip()
        transition = apply_codex_state_observation(
            project=project,
            file=file,
            run_id=int(agent_run["id"]),
            observation=dict(values),
            source=f"codex-bridge:{state_event}",
        )
        return require_codex_bridge_observation_ack(values, transition)

    def persist_recovered_thread(source_thread_id: str, replacement_thread_id: str) -> None:
        expected_thread_id = str(conversation.get("codexThreadId") or "").strip()
        if expected_thread_id != str(source_thread_id or "").strip():
            raise RuntimeError(
                "Codex resume recovery source thread changed before persistence "
                f"(expected={source_thread_id}, current={expected_thread_id})"
            )
        replaced = STORE.replace_conversation_codex_thread_id(
            project,
            int(conversation["id"]),
            str(source_thread_id),
            str(replacement_thread_id),
        )
        if not replaced:
            raise RuntimeError("Codex resume recovery could not atomically replace the conversation thread")
        conversation["codexThreadId"] = str(replacement_thread_id)

    try:
        result = CODEX_BRIDGE.run(
            project_root=project_root_path,
            project=STORE.safe_project_name(project),
            document_name=STORE.safe_powan_name(file),
            document=document,
            node_id=node_id,
            user_text=text,
            conversation=conversation,
            messages=messages,
            materialized_files=materialized_files,
            incoming_message=incoming_message_payload,
            include_meaning_tree=bool(include_meaning_tree),
            include_direct_child_code=bool(include_direct_child_code),
            attachments=materialized_attachments,
            codex_sandbox=codex_sandbox,
            codex_model=codex_model,
            codex_reasoning_effort=codex_reasoning_effort,
            agent_run_id=int(agent_run["id"]),
            on_process_started=record_process_started,
            on_runtime_update=record_runtime_update,
            on_thread_recovered=persist_recovered_thread,
            on_event=create_codex_progress_callback(
                project=project,
                file=file,
                node_id=node_id,
                receiver_label=receiver_label,
                conversation_id=int(conversation["id"]),
                run_id=int(agent_run["id"]),
                task_id=str(delegated_task_id or ""),
            ),
        )
    except Exception as exc:
        detail = f"Codex exec crashed before returning: {exc}"
        log_powan_work_status(
            "failed",
            project=project,
            file=file,
            source=source,
            sender_id=sender_node_id,
            sender_label=sender_label,
            receiver_id=node_id,
            receiver_label=receiver_label,
            conversation_id=conversation["id"],
            extra={
                "textMetadata": log_content_descriptor(text),
                "error": repr(exc),
            },
        )
        log_server_event(
            "error",
            "codex-exec-crashed",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": conversation["id"],
                "source": source,
                "error": repr(exc),
            },
        )
        failed_run = finalize_agent_run_state(
            project=project,
            file=file,
            run_id=int(agent_run["id"]),
            status="failed",
            terminal_event="turn.failed",
            prompt_payload={
                **run_payload,
                "crashed": True,
            },
            error_text=detail,
        )
        crash_terminal_event = str(failed_run.get("terminalEvent") or "turn.failed")
        if crash_terminal_event == "turn.completed":
            crash_display_text = origin_judgement_assistant_display_text(
                raw_text=str(failed_run.get("outputText") or ""),
                incoming_message=incoming_message_payload,
                receiver_label=receiver_label,
            )
            crash_display_text = origin_workflow_assistant_display_text(
                raw_text=crash_display_text,
                incoming_message=incoming_message_payload,
                receiver_label=receiver_label,
            )
            crash_role, crash_kind = "assistant", "assistant_reply"
        elif crash_terminal_event == "turn.cancelled":
            crash_display_text = "Codex実行を中止しました。"
            crash_role, crash_kind = "system", "codex_cancelled"
        elif crash_terminal_event == "turn.timeout":
            crash_display_text = "Codex実行が時間切れになりました。"
            crash_role, crash_kind = "system", "codex_timeout"
        else:
            crash_display_text = f"Codex実行を開始できませんでした。\n{limit_prompt_text(str(exc), 2000)}"
            crash_role, crash_kind = "system", "codex_failed"
        crash_reconciliation = reconcile_terminal_consumers(
            project,
            file,
            run_id=int(agent_run["id"]),
            source="application:crash-display",
            display={
                "role": crash_role,
                "text": crash_display_text,
                "source": source,
                "kind": crash_kind,
                "receiverLabel": receiver_label,
                "metadata": {
                    "failureStage": "start",
                    "runId": int(agent_run["id"]),
                    **({"taskId": delegated_task_id} if delegated_task_id else {}),
                },
            },
        )
        crash_message = terminal_reconciliation_message(crash_reconciliation)
        if crash_terminal_event == "turn.completed":
            return {
                "conversationId": conversation["id"],
                "codexThreadId": failed_run.get("threadId") or conversation.get("codexThreadId"),
                "userMessage": user_message,
                "assistantMessage": crash_message,
                "agentRun": failed_run,
            }
        if crash_terminal_event == "turn.cancelled":
            return {
                "conversationId": conversation["id"],
                "codexThreadId": failed_run.get("threadId") or conversation.get("codexThreadId"),
                "cancelled": True,
                "userMessage": user_message,
                "assistantMessage": crash_message,
                "agentRun": failed_run,
            }
        raise HTTPException(status_code=502, detail=detail) from exc
    if result.thread_id and result.thread_id != conversation.get("codexThreadId"):
        STORE.set_conversation_codex_thread_id(project, conversation["id"], result.thread_id)
    run_payload = {
        **run_payload,
        "threadId": result.thread_id,
        "resumed": result.resumed,
        "command": result.command,
        "durationMs": result.duration_ms,
        "earlyCompleted": bool(result.early_completed),
        "earlyCompleteReason": result.early_complete_reason,
        "terminalEvent": result.terminal_event,
        "logicalCompleted": bool(result.logical_completed),
        "terminalCleanupForced": bool(result.terminal_cleanup_forced),
        "resumeRecoveryAttempted": bool(result.resume_recovery_attempted),
        "resumeRecoverySourceThreadId": result.resume_recovery_source_thread_id,
        "resumeRecoveryThreadId": result.resume_recovery_thread_id,
    }
    if unsupported_model(result):
        AVAILABLE_MODELS.reject(codex_model)
    reported_terminal_event = str(result.terminal_event or "").strip()
    if reported_terminal_event not in {"turn.completed", "turn.failed", "turn.cancelled", "turn.timeout"}:
        if result.cancelled:
            reported_terminal_event = "turn.cancelled"
        elif result.returncode != 0 or not result.text:
            reported_terminal_event = "turn.failed"
        else:
            reported_terminal_event = "turn.completed"
    reported_status = codex_terminal_status(reported_terminal_event)
    agent_run = finalize_agent_run_state(
        project=project,
        file=file,
        run_id=int(agent_run["id"]),
        status=reported_status,
        terminal_event=reported_terminal_event,
        prompt_payload=run_payload,
        output_text=result.text,
        error_text=result.stderr[-4000:],
    )
    durable_terminal_event = str(agent_run.get("terminalEvent") or reported_terminal_event)
    durable_status = str(agent_run.get("status") or codex_terminal_status(durable_terminal_event))
    durable_output_text = str(agent_run.get("outputText") or result.text or "")

    if durable_terminal_event == "turn.cancelled" or durable_status == "cancelled":
        cancelled_reconciliation = reconcile_terminal_consumers(
            project,
            file,
            run_id=int(agent_run["id"]),
            source="application:cancelled-display",
            display={
                "role": "system",
                "text": "Codex実行を中止しました。",
                "source": source,
                "kind": "codex_cancelled",
                "receiverLabel": receiver_label,
                "metadata": {
                    "runId": int(agent_run["id"]),
                    **({"taskId": delegated_task_id} if delegated_task_id else {}),
                },
            },
        )
        cancelled_message = terminal_reconciliation_message(cancelled_reconciliation)
        log_server_event(
            "info",
            "codex-exec-cancelled",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": conversation["id"],
                "threadId": result.thread_id,
                "source": source,
                "durationMs": result.duration_ms,
            },
        )
        log_powan_work_status(
            "cancelled",
            project=project,
            file=file,
            source=source,
            sender_id=sender_node_id,
            sender_label=sender_label,
            receiver_id=node_id,
            receiver_label=receiver_label,
            conversation_id=conversation["id"],
            extra={
                "textMetadata": log_content_descriptor(text),
                "threadId": result.thread_id,
                "durationMs": result.duration_ms,
            },
        )
        schedule_pending_codex_drain(project, file, node_id, reason="codex-run-cancelled")
        return {
            "conversationId": conversation["id"],
            "codexThreadId": result.thread_id,
            "cancelled": True,
            "earlyCompleted": bool(result.early_completed),
            "earlyCompleteReason": result.early_complete_reason,
            "userMessage": user_message,
            "assistantMessage": cancelled_message,
            "agentRun": agent_run,
        }
    if durable_terminal_event in {"turn.failed", "turn.timeout"} or durable_status == "failed":
        failed_terminal_event = (
            durable_terminal_event
            if durable_terminal_event in {"turn.failed", "turn.timeout"}
            else "turn.failed"
        )
        log_server_event(
            "error",
            "codex-exec-failed",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": conversation["id"],
                "returncode": result.returncode,
                "source": source,
                "stderrMetadata": log_content_descriptor(result.stderr),
                "stdoutMetadata": log_content_descriptor(result.stdout),
            },
        )
        log_powan_work_status(
            "failed",
            project=project,
            file=file,
            source=source,
            sender_id=sender_node_id,
            sender_label=sender_label,
            receiver_id=node_id,
            receiver_label=receiver_label,
            conversation_id=conversation["id"],
            extra={
                "textMetadata": log_content_descriptor(text),
                "threadId": result.thread_id,
                "returncode": result.returncode,
                "durationMs": result.duration_ms,
            },
        )
        failed_display_kind = {
            "turn.cancelled": "codex_cancelled",
            "turn.timeout": "codex_timeout",
        }.get(failed_terminal_event, "codex_failed")
        failure_display_text = codex_failure_display_text(result)
        if reported_terminal_event != failed_terminal_event:
            consumer = STORE.get_terminal_consumer(project, int(agent_run["id"]))
            recovered_display = (
                terminal_consumer_recovery_display(consumer)
                if isinstance(consumer, dict)
                else None
            )
            if isinstance(recovered_display, dict):
                failure_display_text = str(recovered_display.get("text") or failure_display_text)
        reconcile_terminal_consumers(
            project,
            file,
            run_id=int(agent_run["id"]),
            source="application:failed-display",
            display={
                "role": "system",
                "text": failure_display_text,
                "source": source,
                "kind": failed_display_kind,
                "receiverLabel": receiver_label,
                "metadata": {
                    "returncode": result.returncode,
                    "failureStage": "run",
                    "runId": int(agent_run["id"]),
                    **({"taskId": delegated_task_id} if delegated_task_id else {}),
                },
            },
        )
        if codex_result_already_running(result):
            raise HTTPException(status_code=409, detail="Codex exec already running for this powan")
        raise HTTPException(status_code=502, detail="Codex exec failed")
    completed_terminal_event = durable_terminal_event or "turn.completed"
    assistant_display_text = origin_judgement_assistant_display_text(
        raw_text=durable_output_text,
        incoming_message=incoming_message_payload,
        receiver_label=receiver_label,
    )
    assistant_display_text = origin_workflow_assistant_display_text(
        raw_text=assistant_display_text,
        incoming_message=incoming_message_payload,
        receiver_label=receiver_label,
    )
    display_reconciliation = reconcile_terminal_consumers(
        project,
        file,
        run_id=int(agent_run["id"]),
        source="application:assistant-display",
        display={
            "role": "assistant",
            "text": assistant_display_text,
            "source": source,
            "kind": "assistant_reply",
            "receiverLabel": receiver_label,
            "metadata": {
                "runId": int(agent_run["id"]),
                "terminalEvent": completed_terminal_event,
                "usedModel": codex_model,
                **({"taskId": delegated_task_id} if delegated_task_id else {}),
            },
        },
    )
    committed_assistant_message = terminal_reconciliation_message(display_reconciliation)
    if suppress_assistant_display:
        assistant_message = {
            "id": None,
            "conversationId": int(conversation["id"]),
            "role": "assistant",
            "text": assistant_display_text,
        }
        log_server_event(
            "info",
            "origin-workflow-root-judgement-display-suppressed",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": int(conversation["id"]),
                "source": source,
            },
        )
    else:
        assistant_message = committed_assistant_message or {
            "id": None,
            "conversationId": int(conversation["id"]),
            "role": "assistant",
            "text": assistant_display_text,
        }
    workflow_validation = handle_origin_workflow_result(
        project=project,
        file=file,
        node_id=node_id,
        receiver_label=receiver_label,
        incoming_message=incoming_message_payload,
        raw_text=result.text,
        early_complete_reason=result.early_complete_reason,
    )
    log_server_event(
        "info",
        "codex-exec-complete",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "conversationId": conversation["id"],
            "threadId": result.thread_id,
            "resumed": result.resumed,
            "source": source,
            "durationMs": result.duration_ms,
            "outputLength": len(result.text),
            "displayLength": len(assistant_display_text),
            "resumeRecoveryAttempted": bool(result.resume_recovery_attempted),
            "resumeRecoverySourceThreadId": result.resume_recovery_source_thread_id,
        },
    )
    log_powan_work_status(
        "completed",
        project=project,
        file=file,
        source=source,
        sender_id=sender_node_id,
        sender_label=sender_label,
        receiver_id=node_id,
        receiver_label=receiver_label,
        conversation_id=conversation["id"],
        extra={
            "textMetadata": log_content_descriptor(text),
            "threadId": result.thread_id,
            "durationMs": result.duration_ms,
            "outputLength": len(result.text),
            "displayLength": len(assistant_display_text),
        },
    )
    origin_route = incoming_message_payload.get("originRoute") if isinstance(incoming_message_payload.get("originRoute"), dict) else {}
    if (
        origin_route.get("reportBackOnComplete")
        and not result.early_completed
        and workflow_validation.get("valid", True)
    ):
        parent_chain = normalize_origin_chain(origin_route.get("originChain") or incoming_message_payload.get("originChain"))
        upstream = origin_upstream(parent_chain)
        parent_id = str((upstream or {}).get("id") or "")
        parent_label = str((upstream or {}).get("name") or "名前のないポワン")
        gate_hop = parent_chain[-1] if parent_chain else {}
        gate_dispatch_session_id = str(gate_hop.get("dispatchSessionId") or "").strip()
        gate_dispatch_id = gate_hop.get("dispatchId")
        if (
            parent_id
            and gate_dispatch_session_id
            and gate_dispatch_id is not None
            and source in {"origin-report-unmet", "origin-workflow-retry"}
        ):
            # 差し戻し後の再報告。関所のdispatch行を最新の返答へ更新しないと、
            # 完了済み関所が古い報告のまま再束ねされ、判定→差し戻しが無限ループする。
            refreshed_status = "delegated" if workflow_validation_waits_for_downstream(workflow_validation) else "completed"
            try:
                STORE.mark_child_command_dispatch_replied(
                    project,
                    int(gate_dispatch_id),
                    refreshed_status,
                    assistant_message_id=int(assistant_message["id"]) if assistant_message.get("id") is not None else None,
                    agent_run_id=int(agent_run["id"]) if agent_run.get("id") is not None else None,
                    workflow_validation=workflow_validation if workflow_validation.get("required") else None,
                )
                log_server_event(
                    "info",
                    "origin-gate-dispatch-refreshed",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "workerId": node_id,
                        "workerLabel": receiver_label,
                        "dispatchSessionId": gate_dispatch_session_id,
                        "dispatchId": gate_dispatch_id,
                        "status": refreshed_status,
                    },
                )
            except (TypeError, ValueError) as exc:
                log_server_event(
                    "warn",
                    "origin-gate-dispatch-refresh-failed",
                    {
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "dispatchId": gate_dispatch_id,
                        "error": repr(exc),
                    },
                )
        if parent_id and gate_dispatch_session_id and source in COMMAND_CHILD_SOURCES:
            log_server_event(
                "info",
                "origin-worker-gate-deferred",
                {
                    "console": True,
                    "project": STORE.safe_project_name(project),
                    "file": STORE.safe_powan_name(file),
                    "workerId": node_id,
                    "workerLabel": receiver_label,
                    "parentId": parent_id,
                    "parentLabel": parent_label,
                    "dispatchSessionId": gate_dispatch_session_id,
                    "reason": "dispatch reply is marked after child codex returns",
                },
            )
            schedule_pending_codex_drain(project, file, node_id, reason="codex-run-completed")
            return {
                "conversationId": conversation["id"],
                "codexThreadId": result.thread_id,
                "earlyCompleted": bool(result.early_completed),
                "earlyCompleteReason": result.early_complete_reason,
                "workflowValidation": workflow_validation,
                "assistantRawText": result.text,
                "userMessage": user_message,
                "assistantMessage": assistant_message,
                "agentRun": agent_run,
                "originGateDeferred": True,
            }
        if parent_id and gate_dispatch_session_id:
            gate_status = STORE.child_command_gate_status(project, file, gate_dispatch_session_id)
            log_server_event(
                "info",
                "origin-worker-gate-check",
                {
                    "console": True,
                    "project": STORE.safe_project_name(project),
                    "file": STORE.safe_powan_name(file),
                    "workerId": node_id,
                    "workerLabel": receiver_label,
                    "parentId": parent_id,
                    "parentLabel": parent_label,
                    "dispatchSessionId": gate_dispatch_session_id,
                    "arrived": gate_status.get("arrived"),
                    "expected": gate_status.get("expected"),
                    "complete": bool(gate_status.get("complete")),
                },
            )
            if not gate_status.get("complete"):
                log_server_event(
                    "info",
                    "origin-worker-gate-held",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(project),
                        "file": STORE.safe_powan_name(file),
                        "workerId": node_id,
                        "workerLabel": receiver_label,
                        "parentId": parent_id,
                        "parentLabel": parent_label,
                        "dispatchSessionId": gate_dispatch_session_id,
                        "arrived": gate_status.get("arrived"),
                        "expected": gate_status.get("expected"),
                    },
                )
                schedule_pending_codex_drain(project, file, node_id, reason="codex-run-completed")
                return {
                    "conversationId": conversation["id"],
                    "codexThreadId": result.thread_id,
                    "earlyCompleted": bool(result.early_completed),
                    "earlyCompleteReason": result.early_complete_reason,
                    "workflowValidation": workflow_validation,
                    "assistantRawText": result.text,
                    "userMessage": user_message,
                    "assistantMessage": assistant_message,
                    "agentRun": agent_run,
                    "originGateHeld": True,
                }
            queue_origin_worker_gate_bundle_completion(
                project=project,
                file=file,
                parent_id=parent_id,
                parent_label=parent_label,
                origin_chain=normalize_origin_chain(upstream.get("originChain") if upstream else []),
                dispatch_session_id=gate_dispatch_session_id,
                gate_status=gate_status,
            )
            schedule_pending_codex_drain(project, file, node_id, reason="codex-run-completed")
            return {
                "conversationId": conversation["id"],
                "codexThreadId": result.thread_id,
                "earlyCompleted": bool(result.early_completed),
                "earlyCompleteReason": result.early_complete_reason,
                "workflowValidation": workflow_validation,
                "assistantRawText": result.text,
                "userMessage": user_message,
                "assistantMessage": assistant_message,
                "agentRun": agent_run,
                "originGateReleased": True,
            }
        continued = False
        if parent_id and workflow_validation.get("required"):
            continued = queue_origin_workflow_continuation_from_result(
                project=project,
                file=file,
                parent_id=parent_id,
                parent_label=parent_label,
                result={
                    "nodeId": node_id,
                    "meaning": receiver_label,
                    "assistantMessage": assistant_message,
                    "agentRun": agent_run,
                    "originChain": parent_chain,
                    "status": "completed",
                    "workflowValidation": workflow_validation,
                },
            )
        if not continued and not workflow_validation_waits_for_downstream(workflow_validation):
            queue_origin_worker_completion(
                project=project,
                file=file,
                worker_id=node_id,
                worker_label=receiver_label,
                origin_chain=parent_chain,
                assistant_message=assistant_message,
                agent_run=agent_run,
                workflow_validation=workflow_validation,
            )
    schedule_pending_codex_drain(project, file, node_id, reason="codex-run-completed")
    return {
        "usedModel": codex_model,
        "usedReasoningEffort": codex_reasoning_effort,
        "conversationId": conversation["id"],
        "codexThreadId": result.thread_id,
        "earlyCompleted": bool(result.early_completed),
        "earlyCompleteReason": result.early_complete_reason,
        "workflowValidation": workflow_validation,
        "assistantRawText": result.text,
        "userMessage": user_message,
        "assistantMessage": assistant_message,
        "agentRun": agent_run,
    }


def powan_label(node: dict[str, Any] | None) -> str:
    if not node:
        return "名前のないポワン"
    return str(node.get("title") or node.get("body") or "名前のないポワン").strip() or "名前のないポワン"


def document_nodes(document: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = document.get("nodes") or []
    return [node for node in nodes if isinstance(node, dict) and not node.get("archived")]


def document_node(document: dict[str, Any], node_id: str) -> dict[str, Any]:
    for node in document_nodes(document):
        if str(node.get("id") or "") == str(node_id):
            return node
    raise HTTPException(status_code=404, detail="Powan not found")


def document_direct_children(document: dict[str, Any], parent_id: str) -> list[dict[str, Any]]:
    return [node for node in document_nodes(document) if str(node.get("parent") or "") == str(parent_id)]


def document_all_node_by_id(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    nodes = document.get("nodes") if isinstance(document.get("nodes"), list) else []
    return {
        str(node.get("id") or ""): node
        for node in nodes
        if isinstance(node, dict) and str(node.get("id") or "").strip()
    }


def active_descendant_ids(document: dict[str, Any], root_ids: set[str]) -> set[str]:
    children_by_parent: dict[str, list[str]] = {}
    for node in document_nodes(document):
        node_id = str(node.get("id") or "").strip()
        parent_id = str(node.get("parent") or "").strip()
        if node_id and parent_id:
            children_by_parent.setdefault(parent_id, []).append(node_id)
    result: set[str] = set()
    stack = list(root_ids)
    while stack:
        current = stack.pop()
        for child_id in children_by_parent.get(current, []):
            if child_id in result or child_id in root_ids:
                continue
            result.add(child_id)
            stack.append(child_id)
    return result


def document_node_by_id(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(node.get("id") or ""): node
        for node in document_nodes(document)
        if str(node.get("id") or "").strip()
    }


def text_preview(value: str, limit: int = 48) -> str:
    clean = " ".join(str(value or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)].rstrip() + "…"


def normalize_child_agent_kind(value: str) -> str:
    clean = str(value or "").strip().lower()
    return "organ" if clean == "organ" else "nerve"


def child_agent_layout(parent: dict[str, Any], sibling_count: int) -> dict[str, int]:
    parent_layout = parent.get("layout") if isinstance(parent.get("layout"), dict) else {}
    base_x = int(parent_layout.get("x") or (WORKSPACE_ORIGIN_X - DEFAULT_NODE_WIDTH // 2))
    base_y = int(parent_layout.get("y") or (WORKSPACE_ORIGIN_Y - DEFAULT_NODE_HEIGHT // 2))
    offset = 48 + min(max(sibling_count, 0), 10) * 28
    return {
        "x": base_x + offset,
        "y": base_y + offset,
        "width": DEFAULT_NODE_WIDTH,
        "height": DEFAULT_NODE_HEIGHT,
    }


def root_restore_layout(sibling_count: int) -> dict[str, int]:
    offset = 56 + min(max(sibling_count, 0), 10) * 32
    return {
        "x": WORKSPACE_ORIGIN_X - DEFAULT_NODE_WIDTH // 2 + offset,
        "y": WORKSPACE_ORIGIN_Y - DEFAULT_NODE_HEIGHT // 2 + offset,
        "width": DEFAULT_NODE_WIDTH,
        "height": DEFAULT_NODE_HEIGHT,
    }


def normalize_restored_layout(raw_node: dict[str, Any], parent: dict[str, Any] | None, sibling_count: int) -> dict[str, Any]:
    raw_layout = raw_node.get("layout") if isinstance(raw_node.get("layout"), dict) else {}
    width = int(raw_layout.get("width") or DEFAULT_NODE_WIDTH)
    height = int(raw_layout.get("height") or DEFAULT_NODE_HEIGHT)
    if raw_layout.get("x") is not None and raw_layout.get("y") is not None:
        return {
            "x": int(raw_layout.get("x") or 0),
            "y": int(raw_layout.get("y") or 0),
            "width": width,
            "height": height,
        }
    if parent is not None:
        return child_agent_layout(parent, sibling_count)
    layout = root_restore_layout(sibling_count)
    layout["width"] = width
    layout["height"] = height
    return layout


def conversation_restore_title(source: dict[str, Any], raw_node: dict[str, Any], node_id: str) -> str:
    conversation = source.get("conversation") if isinstance(source.get("conversation"), dict) else {}
    for value in (
        raw_node.get("title"),
        source.get("powanTitle"),
        raw_node.get("body"),
        source.get("powanBody"),
        conversation.get("title"),
        conversation.get("firstUserText"),
        conversation.get("lastMessageText"),
    ):
        preview = text_preview(str(value or ""), 48)
        if preview:
            return preview
    return f"復元 {node_id}"


def restore_powan_from_conversation_response(
    node_id: str,
    conversation_id: int,
    request: RestoreConversationPowanRequest,
) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    action_name = "restore-conversation-powan"
    try:
        document = STORE.load_document(request.project, request.file)
        source = STORE.conversation_restore_source(request.project, request.file, node_id, conversation_id)
        nodes = document.setdefault("nodes", [])
        all_nodes = document_all_node_by_id(document)
        active_nodes_by_id = document_node_by_id(document)
        existing = all_nodes.get(node_id)
        raw_node = source.get("node") if isinstance(source.get("node"), dict) else {}
        requested_parent_id = str(request.parentId or "").strip()
        if requested_parent_id == node_id:
            requested_parent_id = ""
        if requested_parent_id and requested_parent_id not in active_nodes_by_id:
            raise HTTPException(status_code=404, detail="Restore parent not found")
        raw_parent_id = str(
            (existing or raw_node).get("archivedParent")
            or (existing or raw_node).get("parent")
            or ""
        ).strip()
        parent_id = requested_parent_id or (raw_parent_id if raw_parent_id in active_nodes_by_id else "")
        parent = active_nodes_by_id.get(parent_id) if parent_id else None
        sibling_count = len(document_direct_children(document, parent_id)) if parent_id else len([node for node in document_nodes(document) if not node.get("parent")])
        if existing is not None:
            restored_from = "archived" if existing.get("archived") else "existing"
            node = existing
        elif raw_node:
            restored_from = "powans"
            node = dict(raw_node)
            node["id"] = node_id
            nodes.append(node)
        else:
            restored_from = "conversation"
            node = {
                "id": node_id,
                "title": conversation_restore_title(source, raw_node, node_id),
                "body": str(source.get("powanBody") or "会話履歴から復元").strip(),
                "code": "",
                "codeLanguage": "",
                "children": [],
                "powanKind": "nerve",
                "style": default_powan_style(),
            }
            nodes.append(node)
        node["id"] = node_id
        node["title"] = str(node.get("title") or conversation_restore_title(source, raw_node, node_id))
        node["body"] = str(node.get("body") or source.get("powanBody") or "")
        node["code"] = str(node.get("code") or "")
        node["codeLanguage"] = str(node.get("codeLanguage") or "")
        node["powanKind"] = str(node.get("powanKind") or "nerve")
        node["style"] = node.get("style") if isinstance(node.get("style"), dict) else default_powan_style()
        node["layout"] = normalize_restored_layout(node, parent, sibling_count)
        if document_is_agent_mode(document):
            node["role"] = normalize_agent_role(node.get("role") or "")
            node["powanKind"] = normalize_child_agent_kind(str(node.get("powanKind") or "nerve"))
        active_child_ids = [
            child_id
            for child_id, child in active_nodes_by_id.items()
            if str(child.get("parent") or "") == node_id and child_id != node_id
        ]
        node["children"] = active_child_ids
        for key in ("archived", "archivedAt", "archivedParent"):
            node.pop(key, None)
        if parent_id:
            node["parent"] = parent_id
            parent_children = [str(child_id) for child_id in list(parent.get("children") or [])]
            if node_id not in parent_children:
                parent_children.append(node_id)
            parent["children"] = parent_children
        else:
            node["parent"] = None
        for other in nodes:
            if not isinstance(other, dict) or str(other.get("id") or "") == node_id:
                continue
            children = other.get("children")
            if isinstance(children, list):
                if str(other.get("id") or "") == parent_id:
                    continue
                other["children"] = [str(child_id) for child_id in children if str(child_id) != node_id]
        STORE.save_document(request.project, request.file, document, write_export=True)
        workspace_root = sync_codex_workspace(request.project) if document_is_agent_mode(document) else None
        response = {
            "status": "restored",
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "node": {
                "id": node_id,
                "title": str(node.get("title") or ""),
                "body": str(node.get("body") or ""),
                "parent": node.get("parent"),
                "powanKind": str(node.get("powanKind") or ""),
                "role": str(node.get("role") or ""),
            },
            "conversation": source.get("conversation"),
            "restoredFrom": restored_from,
            "workspaceRoot": str(workspace_root) if workspace_root is not None else "",
        }
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload=response,
        )
        log_server_event(
            "info",
            "conversation-powan-restored",
            {
                "project": response["project"],
                "file": response["file"],
                "nodeId": node_id,
                "conversationId": conversation_id,
                "restoredFrom": restored_from,
                "parentId": parent_id or None,
                "console": True,
            },
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


def child_agent_specs_from_request(request: CreateChildAgentRequest) -> list[ChildAgentSpec]:
    if request.children:
        return list(request.children)
    return [
        ChildAgentSpec(
            title=request.title,
            body=request.body,
            role=request.role,
            powanKind=request.powanKind,
            codeLanguage=request.codeLanguage,
            code=request.code,
            designMarkdown=request.designMarkdown,
            permissions=request.permissions,
        )
    ]


def make_child_agent_node(parent_id: str, parent: dict[str, Any], spec: ChildAgentSpec, sibling_index: int) -> dict[str, Any]:
    title = str(spec.title or "").strip()
    body = str(spec.body or "").strip()
    role = normalize_agent_role(spec.role)
    child_id = f"node-{uuid4().hex[:10]}"
    return {
        "id": child_id,
        "title": title,
        "body": body,
        "code": str(spec.code or ""),
        "codeLanguage": str(spec.codeLanguage or "").strip(),
        "designMarkdown": str(spec.designMarkdown or ""),
        "parent": parent_id,
        "children": [],
        "role": role,
        "powanKind": normalize_child_agent_kind(spec.powanKind),
        "permissions": normalize_agent_permissions(spec.permissions, strict=True),
        "style": default_powan_style(),
        "layout": child_agent_layout(parent, sibling_index),
    }


def child_agent_response_payload(child: dict[str, Any], workspace_root: Path, document: dict[str, Any]) -> dict[str, Any]:
    child_id = str(child.get("id") or "")
    return {
        "id": child_id,
        "title": str(child.get("title") or ""),
        "body": str(child.get("body") or ""),
        "role": str(child.get("role") or ""),
        "powanKind": str(child.get("powanKind") or ""),
        "permissions": normalize_agent_permissions(child.get("permissions")),
        "workspace": agent_workspace_file_map(workspace_root, document).get(child_id, {}).get("workspace", {}),
    }


def create_child_agent_response(node_id: str, request: CreateChildAgentRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    action_name = "create-child-agent"
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="この操作はエージェントモードだけで使えます")
        parent = document_node(document, node_id)
        require_agent_permission(parent, "canCreateAgents")
        specs = child_agent_specs_from_request(request)
        if not specs:
            raise HTTPException(status_code=400, detail="子エージェント指定が必要です")
        if len(specs) > 50:
            raise HTTPException(status_code=400, detail="一度に作れる子エージェントは50件までです")
        for index, spec in enumerate(specs, start=1):
            title = str(spec.title or "").strip()
            body = str(spec.body or "").strip()
            if not title and not body:
                raise HTTPException(status_code=400, detail=f"{index}件目: title または body が必要です")
        existing_children = document_direct_children(document, node_id)
        children = [
            make_child_agent_node(node_id, parent, spec, len(existing_children) + index)
            for index, spec in enumerate(specs)
        ]
        document.setdefault("nodes", []).extend(children)
        parent_children = list(parent.get("children") or [])
        for child in children:
            child_id = str(child.get("id") or "")
            if child_id and child_id not in parent_children:
                parent_children.append(child_id)
        parent["children"] = parent_children
        STORE.save_document(request.project, request.file, document, write_export=True)
        with AI_WRITE_LOCK:
            arrange_workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
            arrange_explorer = arrange_workspace.explorer(request.project, request.file)
            auto_arrange = auto_arrange_agent_groups(
                arrange_explorer,
                [node_id],
                source=action_name,
            )
            arrange_explorer.normalize_children()
            arrange_explorer.save(
                f"{action_name}-auto-arrange",
                {"createdIds": [str(child.get("id") or "") for child in children], "autoArrange": auto_arrange},
            )
            document = arrange_explorer.doc
            children = [arrange_explorer.node(str(child.get("id") or "")) for child in children]
        workspace_root = sync_codex_workspace(request.project)
        child_payloads = [
            child_agent_response_payload(child, workspace_root, document)
            for child in children
        ]
        response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "parent": {"id": node_id, "meaning": mode_node_label(parent, agent_mode=True)},
            "children": child_payloads,
            "child": child_payloads[0] if child_payloads else {},
            "autoArrange": auto_arrange,
            "arrangedCount": auto_arrange["arrangedCount"],
        }
        for child in children:
            log_powan_work_status(
                "completed",
                project=request.project,
                file=request.file,
                source=action_name,
                sender_id=node_id,
                sender_label=mode_node_label(parent, agent_mode=True),
                receiver_id=str(child.get("id") or ""),
                receiver_label=mode_node_label(child, agent_mode=True),
                extra={
                    "role": str(child.get("role") or ""),
                    "powanKind": str(child.get("powanKind") or ""),
                    "instruction": str(child.get("title") or child.get("body") or ""),
                    "batchCount": len(children),
                },
            )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload=response,
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


def fork_child_agent_spec(parent: dict[str, Any], request: ForkChildAgentRequest) -> ChildAgentSpec:
    parent_label = mode_node_label(parent, agent_mode=True)
    return ChildAgentSpec(
        title=str(request.title or "").strip() or f"{parent_label} fork",
        body=str(request.body or "").strip() or str(parent.get("body") or parent.get("title") or "").strip(),
        role=str(request.role or parent.get("role") or "").strip(),
        powanKind=str(request.powanKind or parent.get("powanKind") or "nerve").strip(),
        codeLanguage=str(request.codeLanguage or parent.get("codeLanguage") or "").strip(),
        code=str(request.code or ""),
        designMarkdown=str(request.designMarkdown or ""),
        permissions=request.permissions,
    )


def create_fork_child_agent_response(
    node_id: str,
    request: ForkChildAgentRequest,
    *,
    require_create_permission: bool = True,
) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    action_name = "fork-child-agent"
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="この操作はエージェントモードだけで使えます")
        parent = document_node(document, node_id)
        if require_create_permission:
            require_agent_permission(parent, "canCreateAgents")
        parent_conversation = STORE.active_conversation(request.project, request.file, node_id)
        source_thread_id = str(parent_conversation.get("codexThreadId") or "").strip()
        if not source_thread_id:
            raise HTTPException(status_code=409, detail="親エージェントのCodex thread idがないためforkできません")
        existing_children = document_direct_children(document, node_id)
        child = make_child_agent_node(
            node_id,
            parent,
            fork_child_agent_spec(parent, request),
            len(existing_children),
        )
        settings = load_app_settings()
        requested_codex_sandbox = normalize_codex_sandbox(settings.get("codexSandbox"))
        codex_model = normalize_codex_model(settings.get("codexModel"))
        project_root_path = sync_codex_workspace(request.project)
        fork_result = CODEX_BRIDGE.fork_thread(
            source_thread_id=source_thread_id,
            project_root=project_root_path,
            sandbox=requested_codex_sandbox,
            model=codex_model,
            approval_policy="never",
        )
        document.setdefault("nodes", []).append(child)
        parent_children = list(parent.get("children") or [])
        child_id = str(child.get("id") or "")
        if child_id and child_id not in parent_children:
            parent_children.append(child_id)
        parent["children"] = parent_children
        STORE.save_document(request.project, request.file, document, write_export=True)
        with AI_WRITE_LOCK:
            arrange_workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
            arrange_explorer = arrange_workspace.explorer(request.project, request.file)
            auto_arrange = auto_arrange_agent_groups(
                arrange_explorer,
                [node_id],
                source=action_name,
            )
            arrange_explorer.normalize_children()
            arrange_explorer.save(
                f"{action_name}-auto-arrange",
                {"childId": child_id, "autoArrange": auto_arrange},
            )
            document = arrange_explorer.doc
            parent = arrange_explorer.node(node_id)
            child = arrange_explorer.node(child_id)
        workspace_root = sync_codex_workspace(request.project)
        child_conversation_id = STORE.active_conversation_id(request.project, request.file, child_id)
        STORE.set_conversation_codex_thread_id(request.project, child_conversation_id, fork_result.thread_id)
        child_payload = child_agent_response_payload(child, workspace_root, document)
        child_payload["conversationId"] = child_conversation_id
        child_payload["codexThreadId"] = fork_result.thread_id
        response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "parent": {
                "id": node_id,
                "meaning": mode_node_label(parent, agent_mode=True),
                "conversationId": int(parent_conversation["id"]),
                "codexThreadId": source_thread_id,
            },
            "child": child_payload,
            "children": [child_payload],
            "autoArrange": auto_arrange,
            "arrangedCount": auto_arrange["arrangedCount"],
            "fork": {
                "sourceThreadId": source_thread_id,
                "threadId": fork_result.thread_id,
                "durationMs": fork_result.duration_ms,
            },
        }
        log_powan_work_status(
            "completed",
            project=request.project,
            file=request.file,
            source=action_name,
            sender_id=node_id,
            sender_label=mode_node_label(parent, agent_mode=True),
            receiver_id=child_id,
            receiver_label=mode_node_label(child, agent_mode=True),
            extra={
                "role": str(child.get("role") or ""),
                "powanKind": str(child.get("powanKind") or ""),
                "sourceThreadId": source_thread_id,
                "threadId": fork_result.thread_id,
            },
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload=response,
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise
    except Exception as exc:
        detail = str(exc)
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=detail,
        )
        log_server_event(
            "error",
            "agent-child-agent-fork-failed",
            {
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "error": detail,
            },
        )
        raise HTTPException(status_code=502, detail=detail) from exc


def resolve_direct_child_agent_targets(
    document: dict[str, Any],
    parent_id: str,
    selectors: list[ChildAgentTargetSpec],
    *,
    include_all_when_empty: bool = False,
) -> list[dict[str, Any]]:
    parent = document_node(document, parent_id)
    children = document_direct_children(document, parent_id)
    nouns = route_nouns(document_is_agent_mode(document))
    if include_all_when_empty and not selectors:
        return children
    if not selectors:
        raise HTTPException(status_code=400, detail=f"{nouns['child']}指定が必要です")
    by_id: dict[str, dict[str, Any]] = {}
    for selector in selectors:
        child = resolve_direct_child_powan_target(document, parent_id, selector)
        child_id = str(child.get("id") or "").strip()
        if child_id:
            by_id[child_id] = child
    if not by_id:
        raise HTTPException(status_code=400, detail=f"有効な{nouns['child']}指定がありません")
    return list(by_id.values())


def delete_child_agents_response(node_id: str, request: DeleteChildAgentsRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    action_name = "delete-child-agents"
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="この操作はエージェントモードだけで使えます")
        parent = document_node(document, node_id)
        require_agent_permission(parent, "canManageAgents")
        targets = resolve_direct_child_agent_targets(document, node_id, request.children)
        target_ids = {str(child.get("id") or "").strip() for child in targets if str(child.get("id") or "").strip()}
        descendants_by_target = {
            child_id: active_descendant_ids(document, {child_id})
            for child_id in target_ids
        }
        descendants: set[str] = set()
        for child_descendants in descendants_by_target.values():
            descendants.update(child_descendants)
        if descendants and not request.deleteDescendants:
            raise HTTPException(
                status_code=409,
                detail="子を持つエージェントは deleteDescendants=true を指定してください",
            )
        archive_ids = set(target_ids)
        if request.deleteDescendants:
            archive_ids.update(descendants)
        all_nodes = document_all_node_by_id(document)
        archived_at = datetime.now().isoformat(timespec="milliseconds")
        for archive_id in archive_ids:
            node = all_nodes.get(archive_id)
            if not node:
                continue
            node["archived"] = True
            node["archivedAt"] = archived_at
            node["archivedParent"] = node.get("parent")
        for node in all_nodes.values():
            children = node.get("children")
            if isinstance(children, list):
                node["children"] = [str(child_id) for child_id in children if str(child_id) not in archive_ids]
        parent["children"] = [child_id for child_id in list(parent.get("children") or []) if str(child_id) not in archive_ids]
        STORE.save_document(request.project, request.file, document, write_export=True)
        workspace_root = sync_codex_workspace(request.project)
        deleted = [
            {
                "nodeId": str(child.get("id") or ""),
                "title": mode_node_label(child, agent_mode=True),
                "descendantCount": len(descendants_by_target.get(str(child.get("id") or ""), set())),
            }
            for child in targets
        ]
        response = {
            "status": "completed",
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "parent": {"id": node_id, "meaning": mode_node_label(parent, agent_mode=True)},
            "deleted": deleted,
            "deletedCount": len(deleted),
            "archivedIds": sorted(archive_ids),
            "workspaceRoot": str(workspace_root),
        }
        log_server_event(
            "info",
            "agent-child-agents-deleted",
            {
                "console": True,
                "project": response["project"],
                "file": response["file"],
                "parentId": node_id,
                "deletedCount": len(deleted),
                "archivedIds": sorted(archive_ids),
                "deleteDescendants": bool(request.deleteDescendants),
                "reason": request.reason,
            },
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload=response,
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


def cancel_pending_codex_messages_for_nodes(project: str, document_name: str, node_ids: set[str], reason: str) -> int:
    if not node_ids:
        return 0
    safe_file = STORE.safe_powan_name(document_name)
    now = datetime.now().isoformat(timespec="milliseconds")
    placeholders = ",".join("?" for _ in node_ids)
    with STORE.session(project) as connection:
        cursor = connection.execute(
            f"""
            UPDATE pending_codex_messages
            SET status = 'cancelled',
                error_text = ?,
                processed_at = COALESCE(processed_at, ?),
                updated_at = ?
            WHERE document_name = ?
              AND powan_id IN ({placeholders})
              AND status IN ('pending', 'claimed')
            """,
            (reason, now, now, safe_file, *sorted(node_ids)),
        )
        count = int(cursor.rowcount or 0)
    if count:
        log_server_event(
            "info",
            "agent-child-pending-codex-cancelled",
            {
                "console": True,
                "project": STORE.safe_project_name(project),
                "file": safe_file,
                "nodeIds": sorted(node_ids),
                "count": count,
                "reason": reason,
            },
        )
    return count


def stop_child_agents_response(node_id: str, request: StopChildAgentsRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    action_name = "stop-child-agents"
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="この操作はエージェントモードだけで使えます")
        parent = document_node(document, node_id)
        require_agent_permission(parent, "canManageAgents")
        targets = resolve_direct_child_agent_targets(
            document,
            node_id,
            request.children,
            include_all_when_empty=bool(request.all) or not request.children,
        )
        target_ids = {str(child.get("id") or "").strip() for child in targets if str(child.get("id") or "").strip()}
        safe_project = STORE.safe_project_name(request.project)
        safe_file = STORE.safe_powan_name(request.file)
        reason = str(request.reason or "parent agent requested child work stop").strip()
        pending_cancelled = cancel_pending_codex_messages_for_nodes(request.project, safe_file, target_ids, reason)
        direct_cancelled_dispatches = STORE.cancel_child_command_dispatches_for_children(
            request.project,
            safe_file,
            target_ids,
            reason,
        )
        runs = [
            run
            for run in STORE.list_running_agent_runs(request.project, safe_file)
            if str(run.get("powanId") or "") in target_ids
        ]
        results: list[dict[str, Any]] = []
        killed_pids: set[int] = set()
        cancelled_runs = 0
        cancelled_dispatches = len(direct_cancelled_dispatches)
        for run in runs:
            child_id = str(run.get("powanId") or "")
            run_id = int(run.get("id") or 0)
            bridge_result = CODEX_BRIDGE.cancel(
                project=safe_project,
                document_name=safe_file,
                node_id=child_id,
                run_id=run_id,
            )
            bridge_cancelled = bool(bridge_result.get("cancelled"))
            recorded_pid = recorded_agent_run_pid(run)
            pid = bridge_result.get("pid") if bridge_cancelled else recorded_pid
            kill_info: dict[str, Any] = {}
            if pid is not None:
                clean_pid = int(pid)
                if bridge_cancelled:
                    kill_info = bridge_result
                    killed_pids.add(clean_pid)
                elif recorded_pid is not None:
                    kill_info = terminate_owned_agent_run_process(run, recorded_pid)
                if kill_info.get("ownershipVerified") and kill_info.get("treeKill"):
                    killed_pids.add(clean_pid)
            cancelled_run = cancel_codex_run_state(
                project=request.project,
                file=safe_file,
                run=run,
                reason=reason,
                pid=int(pid) if pid is not None else None,
                source="parent-agent-cancel",
            )
            cancelled_run = STORE.get_agent_run(request.project, run_id) or cancelled_run
            cancellation_confirmed = codex_run_cancel_is_committed(cancelled_run)
            if cancellation_confirmed:
                cancelled_runs += 1
            dispatches = (
                STORE.cancel_child_command_dispatches_for_run(
                    request.project,
                    safe_file,
                    child_id,
                    int(run["conversationId"]) if run.get("conversationId") is not None else None,
                    reason,
                )
                if cancellation_confirmed
                else []
            )
            cancelled_dispatches += len(dispatches)
            results.append(
                {
                    "runId": run_id,
                    "nodeId": child_id,
                    "conversationId": run.get("conversationId"),
                    "pid": int(pid) if pid is not None else None,
                    "bridge": bridge_result,
                    "kill": kill_info,
                    "status": cancelled_run.get("status"),
                    "terminalEvent": cancelled_run.get("terminalEvent"),
                    "run": cancelled_run,
                    "cancelledRun": cancellation_confirmed,
                    "cancelledDispatches": len(dispatches),
                }
            )
        response = {
            "status": "completed",
            "project": safe_project,
            "file": safe_file,
            "parent": {"id": node_id, "meaning": mode_node_label(parent, agent_mode=True)},
            "targetCount": len(targets),
            "targets": [
                {"nodeId": str(child.get("id") or ""), "title": mode_node_label(child, agent_mode=True)}
                for child in targets
            ],
            "runningCount": len(runs),
            "cancelledRuns": cancelled_runs,
            "pendingCancelled": pending_cancelled,
            "dispatchesCancelled": cancelled_dispatches,
            "killedPids": sorted(killed_pids),
            "results": results,
        }
        log_server_event(
            "info",
            "agent-child-agents-stop-requested",
            {
                "console": True,
                "project": safe_project,
                "file": safe_file,
                "parentId": node_id,
                "targetIds": sorted(target_ids),
                "runningCount": len(runs),
                "cancelledRuns": cancelled_runs,
                "pendingCancelled": pending_cancelled,
                "dispatchesCancelled": cancelled_dispatches,
                "killedPids": sorted(killed_pids),
                "reason": reason,
            },
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload=response,
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


def powan_path_nodes(document: dict[str, Any], node_id: str) -> list[dict[str, Any]]:
    nodes_by_id = document_node_by_id(document)
    path: list[dict[str, Any]] = []
    seen: set[str] = set()
    current = nodes_by_id.get(str(node_id))
    while current:
        current_id = str(current.get("id") or "")
        if not current_id or current_id in seen:
            break
        seen.add(current_id)
        path.append(current)
        parent_id = str(current.get("parent") or "")
        current = nodes_by_id.get(parent_id) if parent_id else None
    return list(reversed(path))


def powan_path_summary(document: dict[str, Any], node_id: str) -> dict[str, Any]:
    path = powan_path_nodes(document, node_id)
    return {
        "ids": [str(node.get("id") or "") for node in path],
        "names": [powan_label(node) for node in path],
    }


def target_selector_id(selector: Any) -> str:
    if isinstance(selector, BaseModel):
        selector = base_model_payload(selector)
    if not isinstance(selector, dict):
        return ""
    return str(
        selector.get("targetId")
        or selector.get("target_id")
        or selector.get("nodeId")
        or selector.get("node_id")
        or selector.get("childId")
        or selector.get("child_id")
        or selector.get("id")
        or ""
    ).strip()


def target_selector_path(selector: Any) -> list[str]:
    if isinstance(selector, BaseModel):
        selector = base_model_payload(selector)
    if not isinstance(selector, dict):
        return []
    path = selector.get("path")
    if isinstance(path, list):
        return [str(item).strip() for item in path if str(item).strip()]
    if isinstance(path, str):
        return [item.strip() for item in path.split("/") if item.strip()]
    return []


def target_selector_title(selector: Any) -> str:
    if isinstance(selector, BaseModel):
        selector = base_model_payload(selector)
    if not isinstance(selector, dict):
        return ""
    return str(selector.get("title") or "").strip()


def target_selector_body(selector: Any) -> str:
    if isinstance(selector, BaseModel):
        selector = base_model_payload(selector)
    if not isinstance(selector, dict):
        return ""
    return str(selector.get("body") or "").strip()


def resolve_powan_target(document: dict[str, Any], current_node_id: str, selector: Any) -> dict[str, Any]:
    nodes = [node for node in document_nodes(document) if not node.get("archived")]
    nodes_by_id = {str(node.get("id") or ""): node for node in nodes if str(node.get("id") or "").strip()}
    target_id = target_selector_id(selector)
    if target_id:
        target = nodes_by_id.get(target_id)
        if not target:
            raise HTTPException(status_code=404, detail=f"Target powan not found: {target_id}")
        return target

    path = target_selector_path(selector)
    if path:
        matches: list[dict[str, Any]] = []
        for node in nodes:
            node_id = str(node.get("id") or "")
            names = powan_path_summary(document, node_id)["names"]
            if names == path or names[-len(path) :] == path:
                matches.append(node)
        if not matches:
            raise HTTPException(status_code=404, detail=f"Target powan path not found: {'/'.join(path)}")
        if len(matches) > 1:
            raise HTTPException(status_code=409, detail=f"Multiple target powans matched path: {'/'.join(path)}")
        return matches[0]

    title = target_selector_title(selector)
    body = target_selector_body(selector)
    if title or body:
        matches = nodes
        if title:
            matches = [node for node in matches if str(node.get("title") or "").strip() == title]
        if body:
            matches = [node for node in matches if str(node.get("body") or "").strip() == body]
        if not matches:
            label = title or compact_console_text(body, 80)
            raise HTTPException(status_code=404, detail=f"Target powan not found: {label}")
        if len(matches) > 1:
            label = title or compact_console_text(body, 80)
            raise HTTPException(status_code=409, detail=f"Multiple target powans matched: {label}")
        return matches[0]

    if isinstance(selector, dict) and selector.get("self"):
        return document_node(document, current_node_id)
    raise HTTPException(status_code=400, detail="targetId, title, body, or path is required")


def resolve_direct_child_powan_target(document: dict[str, Any], parent_id: str, selector: Any) -> dict[str, Any]:
    children = document_direct_children(document, parent_id)
    if not children:
        raise HTTPException(status_code=400, detail="Child powans are required")
    children_by_id = {
        str(child.get("id") or ""): child
        for child in children
        if str(child.get("id") or "").strip()
    }
    target_id = target_selector_id(selector)
    if target_id:
        child = children_by_id.get(target_id)
        if not child:
            raise HTTPException(status_code=404, detail=f"Direct child powan not found: {target_id}")
        return child

    path = target_selector_path(selector)
    if path:
        target = resolve_powan_target(document, parent_id, selector)
        if str(target.get("parent") or "") != str(parent_id):
            raise HTTPException(status_code=400, detail=f"Target is not a direct child: {powan_label(target)}")
        return target

    title = target_selector_title(selector)
    body = target_selector_body(selector)
    if title or body:
        matches = children
        if title:
            matches = [child for child in matches if str(child.get("title") or "").strip() == title]
        if body:
            matches = [child for child in matches if str(child.get("body") or "").strip() == body]
        if not matches:
            label = title or compact_console_text(body, 80)
            raise HTTPException(status_code=404, detail=f"Direct child powan not found: {label}")
        if len(matches) > 1:
            label = title or compact_console_text(body, 80)
            raise HTTPException(status_code=409, detail=f"Multiple direct child powans matched: {label}")
        return matches[0]

    raise HTTPException(status_code=400, detail="childId, targetId, title, body, or path is required")


def write_code_skip_reason(item: WriteCodeTargetRequest) -> str:
    if item.skip:
        return item.skipReason.strip() or "skip=true"
    status = str(getattr(item, "status", "") or "").strip().lower()
    if status in {"skip", "skipped", "noop", "no-op", "none"}:
        return item.skipReason.strip() or f"status={status}"
    return ""


def write_code_request_items(request: WriteCodeRequest) -> list[WriteCodeTargetRequest]:
    items = list(request.targets)
    has_direct_selector = any(
        [
            bool(request.title.strip()),
            bool(request.body.strip()),
            bool(request.path),
            bool(request.targetId),
            bool(request.childId),
            bool(request.nodeId),
        ]
    )
    if has_direct_selector or (not items and (request.code is not None or request.codeLanguage is not None)):
        items.append(
            WriteCodeTargetRequest(
                title=request.title,
                body=request.body,
                targetId=request.targetId,
                childId=request.childId,
                nodeId=request.nodeId,
                path=request.path,
                code=request.code,
                codeLanguage=request.codeLanguage,
            )
        )
    return items


def write_code_jobs(
    document: dict[str, Any],
    node_id: str,
    request: WriteCodeRequest,
    *,
    direct_children_only: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    document_node(document, node_id)
    items = write_code_request_items(request)
    if not items:
        raise HTTPException(status_code=400, detail="targets are required")
    jobs_by_id: dict[str, dict[str, Any]] = {}
    skipped_by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        target = (
            resolve_direct_child_powan_target(document, node_id, item)
            if direct_children_only
            else resolve_powan_target(document, node_id, item)
        )
        target_id = str(target.get("id") or "")
        if not target_id:
            continue
        skip_reason = write_code_skip_reason(item)
        if skip_reason:
            jobs_by_id.pop(target_id, None)
            skipped_by_id[target_id] = {
                "nodeId": target_id,
                "meaning": powan_label(target),
                "skipReason": skip_reason,
            }
            continue
        code = item.code if item.code is not None else request.code
        if code is None:
            raise HTTPException(status_code=400, detail=f"code is required: {powan_label(target)}")
        code_language = item.codeLanguage if item.codeLanguage is not None else request.codeLanguage
        if target_id in jobs_by_id:
            raise HTTPException(status_code=409, detail=f"Duplicate code write target: {powan_label(target)}")
        jobs_by_id[target_id] = {
            "node": target,
            "nodeId": target_id,
            "meaning": powan_label(target),
            "code": code,
            "codeLanguage": str(code_language or "").strip(),
        }
    if not jobs_by_id:
        if skipped_by_id:
            return [], list(skipped_by_id.values())
        raise HTTPException(status_code=400, detail="code write target is required")
    return list(jobs_by_id.values()), list(skipped_by_id.values())


def write_design_skip_reason(item: WriteDesignTargetRequest) -> str:
    if item.skip:
        return item.skipReason.strip() or "skip=true"
    status = str(getattr(item, "status", "") or "").strip().lower()
    if status in {"skip", "skipped", "noop", "no-op", "none"}:
        return item.skipReason.strip() or f"status={status}"
    return ""


def write_design_request_items(request: WriteDesignRequest) -> list[WriteDesignTargetRequest]:
    items = list(request.targets)
    if request.includeSelf:
        items.insert(0, WriteDesignTargetRequest(self=True, designMarkdown=request.designMarkdown))
    has_direct_selector = any(
        [
            bool(request.title.strip()),
            bool(request.body.strip()),
            bool(request.path),
            bool(request.targetId),
            bool(request.childId),
            bool(request.nodeId),
        ]
    )
    if has_direct_selector or (not items and request.designMarkdown is not None):
        items.append(
            WriteDesignTargetRequest(
                title=request.title,
                body=request.body,
                targetId=request.targetId,
                childId=request.childId,
                nodeId=request.nodeId,
                path=request.path,
                designMarkdown=request.designMarkdown,
            )
        )
    return items


def resolve_design_target(document: dict[str, Any], node_id: str, item: WriteDesignTargetRequest) -> dict[str, Any]:
    if item.self:
        return document_node(document, node_id)
    return resolve_powan_target(document, node_id, item)


def write_design_jobs(
    document: dict[str, Any],
    node_id: str,
    request: WriteDesignRequest,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    document_node(document, node_id)
    items = write_design_request_items(request)
    if not items:
        raise HTTPException(status_code=400, detail="targets or includeSelf is required")
    jobs_by_id: dict[str, dict[str, Any]] = {}
    skipped_by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        target = resolve_design_target(document, node_id, item)
        target_id = str(target.get("id") or "")
        if not target_id:
            continue
        skip_reason = write_design_skip_reason(item)
        if skip_reason:
            jobs_by_id.pop(target_id, None)
            skipped_by_id[target_id] = {
                "nodeId": target_id,
                "meaning": powan_label(target),
                "skipReason": skip_reason,
            }
            continue
        design_markdown = item.designMarkdown if item.designMarkdown is not None else request.designMarkdown
        if design_markdown is None:
            raise HTTPException(status_code=400, detail=f"designMarkdown is required: {powan_label(target)}")
        if target_id in jobs_by_id:
            raise HTTPException(status_code=409, detail=f"Duplicate design target: {powan_label(target)}")
        jobs_by_id[target_id] = {
            "node": target,
            "nodeId": target_id,
            "meaning": powan_label(target),
            "designMarkdown": str(design_markdown),
        }
    if not jobs_by_id:
        if skipped_by_id:
            return [], list(skipped_by_id.values())
        raise HTTPException(status_code=400, detail="design target is required")
    return list(jobs_by_id.values()), list(skipped_by_id.values())


def normalize_inspect_include(value: Any, *, default: list[str] | None = None) -> set[str]:
    raw_items = value if isinstance(value, list) else []
    include = {str(item).strip() for item in raw_items if str(item).strip()}
    if not include:
        include = set(default or ["meaning", "status", "code_summary"])
    if "all" in include:
        include = {"meaning", "status", "code_summary", "code_full", "design_summary", "design_full"}
    unknown = include - INSPECT_POWAN_INCLUDE_OPTIONS
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown inspect include: {', '.join(sorted(unknown))}")
    return include


def powan_code_payload(node: dict[str, Any], *, include: set[str], preview_chars: int) -> dict[str, Any]:
    code = str(node.get("code") or "")
    preview_limit = max(0, min(int(preview_chars), 50000))
    lines = code.splitlines()
    payload = {
        "hasCode": bool(code.strip()),
        "codeLanguage": str(node.get("codeLanguage") or ""),
        "charCount": len(code),
        "lineCount": len(lines),
    }
    if "code_summary" in include:
        payload["preview"] = limit_prompt_text(code, preview_limit)
    if "code_full" in include:
        payload["code"] = code
    return payload


def powan_design_payload(node: dict[str, Any], *, include: set[str], preview_chars: int) -> dict[str, Any]:
    design = str(node.get("designMarkdown") or "")
    preview_limit = max(0, min(int(preview_chars), 50000))
    lines = design.splitlines()
    payload = {
        "hasDesign": bool(design.strip()),
        "charCount": len(design),
        "lineCount": len(lines),
    }
    if "design_summary" in include:
        payload["preview"] = limit_prompt_text(design, preview_limit)
    if "design_full" in include:
        payload["markdown"] = design
    return payload


def inspect_powan_payload(
    *,
    project: str,
    file: str,
    document: dict[str, Any],
    node: dict[str, Any],
    include: set[str],
    code_preview_chars: int,
    design_preview_chars: int,
    recent_message_limit: int,
) -> dict[str, Any]:
    node_id = str(node.get("id") or "")
    children = document_direct_children(document, node_id)
    payload: dict[str, Any] = {"id": node_id}
    if "meaning" in include:
        parent_id = str(node.get("parent") or "")
        payload["meaning"] = {
            "title": str(node.get("title") or ""),
            "body": str(node.get("body") or ""),
            "label": powan_label(node),
            "powanKind": str(node.get("powanKind") or "nerve"),
            "parent": (
                {"id": parent_id, "label": powan_label_from_document(document, parent_id)}
                if parent_id
                else None
            ),
            "children": [
                {
                    "id": str(child.get("id") or ""),
                    "label": powan_label(child),
                    "powanKind": str(child.get("powanKind") or "nerve"),
                    "hasCode": bool(str(child.get("code") or "").strip()),
                    "hasDesign": bool(str(child.get("designMarkdown") or "").strip()),
                }
                for child in children
            ],
            "path": powan_path_summary(document, node_id),
            "globalDepth": max(0, len(powan_path_nodes(document, node_id)) - 1),
            "archived": bool(node.get("archived")),
        }
    if "status" in include:
        workflow_state = next(
            (
                state
                for state in TASK_LEDGER.list_agent_states(
                    STORE.safe_project_name(project),
                    STORE.safe_powan_name(file),
                )
                if str(state.get("powanId") or "") == node_id
            ),
            None,
        )
        active_run = next(iter(actual_active_agent_runs(project, file, node_id=node_id)), None)
        snapshot = STORE.powan_conversation_snapshot(
            project,
            file,
            node_id,
            message_limit=recent_message_limit,
        )
        payload["status"] = {
            "activeRun": active_run,
            "workflowState": workflow_state,
            "conversation": snapshot.get("conversation"),
            "recentMessages": snapshot.get("messages") or [],
        }
    if "code_summary" in include or "code_full" in include:
        payload["code"] = powan_code_payload(node, include=include, preview_chars=code_preview_chars)
    if "design_summary" in include or "design_full" in include:
        payload["design"] = powan_design_payload(node, include=include, preview_chars=design_preview_chars)
    return payload


def resolve_discord_project(project: str) -> str:
    clean = str(project or "").strip()
    if clean:
        return STORE.safe_project_name(clean)
    raise RuntimeError("Discord project is required")


def discord_binding_matches_payload(binding: dict[str, Any], payload: dict[str, Any]) -> bool:
    if not bool(binding.get("enabled", True)):
        return False
    channel_id = normalize_discord_channel_id(payload.get("channelId") or "")
    thread_id = normalize_discord_channel_id(payload.get("threadId") or "")
    user_id = str(payload.get("authorId") or payload.get("userId") or "").strip()
    if normalize_discord_channel_id(binding.get("channelId") or "") != channel_id:
        return False
    binding_thread = normalize_discord_channel_id(binding.get("threadId") or "")
    binding_user = str(binding.get("userId") or "").strip()
    if binding_thread and binding_thread != thread_id:
        return False
    if binding_user and binding_user != user_id:
        return False
    return True


def resolve_discord_binding(payload: dict[str, Any]) -> dict[str, Any] | None:
    candidates = [
        binding
        for binding in load_app_settings().get("discordBindings") or []
        if discord_binding_matches_payload(binding, payload)
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda binding: (
            1 if str(binding.get("threadId") or "").strip() else 0,
            1 if str(binding.get("userId") or "").strip() else 0,
            str(binding.get("updatedAt") or ""),
        ),
        reverse=True,
    )
    return candidates[0]


def discord_message_has_binding(payload: dict[str, Any]) -> bool:
    try:
        return resolve_discord_binding(payload) is not None
    except Exception:
        return False


def discord_bindings_for_agent(project: str, file: str, node_id: str) -> list[dict[str, Any]]:
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    return [
        binding
        for binding in load_app_settings().get("discordBindings") or []
        if bool(binding.get("enabled", True))
        and str(binding.get("project") or "") == safe_project
        and STORE.safe_powan_name(str(binding.get("file") or DEFAULT_FILE)) == safe_file
        and str(binding.get("agentId") or "") == str(node_id)
    ]


def resolve_discord_target_powan(payload: dict[str, Any]) -> tuple[str, str, str, str]:
    binding = resolve_discord_binding(payload)
    target_payload = {
        **payload,
        **(
            {
                "project": binding.get("project"),
                "file": binding.get("file"),
                "targetNodeId": binding.get("agentId"),
            }
            if binding
            else {}
        ),
    }
    project = resolve_discord_project(str(target_payload.get("project") or ""))
    file = STORE.safe_powan_name(str(target_payload.get("file") or DEFAULT_FILE))
    document = STORE.load_document(project, file)
    target_node_id = str(target_payload.get("targetNodeId") or "").strip()
    if target_node_id:
        target_node = document_node(document, target_node_id)
    else:
        roots = [node for node in document_nodes(document) if not node.get("parent")]
        if not roots:
            raise RuntimeError("Discord target powan is missing")
        target_node = roots[0]
        target_node_id = str(target_node.get("id") or "")
    if not target_node_id:
        raise RuntimeError("Discord target powan id is missing")
    return project, file, target_node_id, mode_node_label(target_node, agent_mode=document_is_agent_mode(document))


def discord_target_matches_powan(project: str, file: str, node_id: str) -> bool:
    if discord_bindings_for_agent(project, file, node_id):
        return True
    settings = load_app_settings()
    discord_settings = dict(settings.get("discord") or {})
    if not bool(discord_settings.get("enabled")):
        return False
    try:
        target_project, target_file, target_node_id, _target_label = resolve_discord_target_powan(discord_settings)
    except Exception:
        return False
    return (
        STORE.safe_project_name(project) == target_project
        and STORE.safe_powan_name(file) == target_file
        and str(node_id) == str(target_node_id)
    )


def fanout_powan_conversation_text_to_discord(
    *,
    project: str,
    file: str,
    node_id: str,
    receiver_label: str,
    text: str,
    reason: str,
) -> None:
    clean = str(text or "").strip()
    if not clean or ABC_DISCORD_BRIDGE is None:
        return
    bindings = discord_bindings_for_agent(project, file, node_id)
    if not bindings and not discord_target_matches_powan(project, file, node_id):
        return
    content = f"**{receiver_label}**\n{clean}".strip()
    results: list[dict[str, Any]] = []
    destinations: set[str] = set()
    for binding in bindings:
        destination_id = normalize_discord_channel_id(binding.get("threadId") or binding.get("channelId") or "")
        if not destination_id or destination_id in destinations:
            continue
        destinations.add(destination_id)
        results.append(ABC_DISCORD_BRIDGE.send_message(destination_id, content, reason=reason))
    if not results:
        results.append(ABC_DISCORD_BRIDGE.send_configured_message(content, reason=reason))
    sent_count = sum(1 for result in results if result.get("sent"))
    log_server_event(
        "info" if sent_count else "warn",
        "discord-fanout-conversation-event",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "reason": reason,
            "bindingCount": len(bindings),
            "destinationCount": len(destinations),
            "sentCount": sent_count,
            "results": results,
        },
    )


def handle_discord_powan_message(payload: dict[str, Any]) -> dict[str, Any]:
    project, file, target_node_id, target_label = resolve_discord_target_powan(payload)
    content = str(payload.get("content") or "").strip()
    if not content:
        return {"ok": True, "reply": "", "displayName": target_label}
    if content.casefold() == "/cancel":
        result = CODEX_BRIDGE.cancel(
            project=project,
            document_name=file,
            node_id=target_node_id,
        )
        log_server_event(
            "info",
            "discord-codex-cancel",
            {
                "project": project,
                "file": file,
                "nodeId": target_node_id,
                "channelId": str(payload.get("channelId") or ""),
                "messageId": str(payload.get("messageId") or ""),
                **result,
            },
        )
        if result.get("cancelled"):
            reply = f"{target_label} の作業をキャンセルしました。"
        elif result.get("running"):
            reply = f"{target_label} のキャンセルを試しましたが止められませんでした。"
        else:
            reply = f"{target_label} は今作業していません。"
        return {
            "ok": True,
            "reply": reply,
            "displayName": target_label,
            "cancelled": bool(result.get("cancelled")),
            "running": bool(result.get("running")),
        }
    author_name = str(payload.get("authorName") or "Discord user")
    author_id = str(payload.get("authorId") or "")
    channel_id = str(payload.get("channelId") or "")
    message_id = str(payload.get("messageId") or "")
    incoming_message = {
        "kind": "operator_message",
        "source": "discord",
        "from": {
            "kind": "discord_user",
            "id": author_id,
            "name": author_name,
        },
        "to": {
            "kind": "powan",
            "id": target_node_id,
            "name": target_label,
        },
        "operatorMessage": content,
        "parentCommand": "",
        "childReplies": [],
        "body": content,
        "allowedAction": "may_command_children",
        "systemInstruction": "これはDiscordからこのポワンへの入力です。from.kind と本文を見て返答してください。",
        "discord": {
            "channelId": channel_id,
            "threadId": str(payload.get("threadId") or ""),
            "messageId": message_id,
        },
    }
    result = run_powan_codex_message(
        target_node_id,
        project=project,
        file=file,
        text=content,
        include_meaning_tree=False,
        include_direct_child_code=False,
        attachments=[],
        source="discord",
        sender_node_id=None,
        sender_label_override=author_name,
        incoming_message=incoming_message,
    )
    assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
    return {
        "ok": True,
        "reply": str((assistant_message or {}).get("text") or ""),
        "displayName": target_label,
        "conversationId": result.get("conversationId"),
        "agentRunId": (result.get("agentRun") or {}).get("id") if isinstance(result.get("agentRun"), dict) else None,
    }


ABC_DISCORD_BRIDGE = AbcDiscordBridge(
    root_dir=APP_ROOT,
    log_event=log_server_event,
    message_handler=handle_discord_powan_message,
    message_filter=discord_message_has_binding,
)


WORKFLOW_WATCHDOG_INTERVAL_SECONDS = max(30, int(os.environ.get("ABC_WATCHDOG_INTERVAL_SECONDS", "90")))
WORKFLOW_WATCHDOG_STARTED = threading.Event()
TASK_LEDGER_STARTUP_RECONCILE_STARTED = threading.Event()
CODEX_STATE_MONITOR_STARTED = threading.Event()


def codex_state_monitor_pass(*, startup: bool = False) -> dict[str, Any]:
    """Inspect bridge/PID state and write one durable DB projection per run."""
    tasks = TASK_LEDGER.list_tasks(
        statuses=["queued", "running", "stalled"],
        limit=2000,
    )
    before = {
        str(task.get("taskId") or ""): (
            task.get("status"),
            task.get("runtimeState"),
            task.get("connectionState"),
            bool(task.get("processRunning")),
            task.get("pid"),
            task.get("statusReason"),
        )
        for task in tasks
    }
    target_set = {
        (str(task.get("project") or ""), str(task.get("file") or DEFAULT_FILE))
        for task in tasks
        if str(task.get("project") or "").strip()
    }
    with CODEX_STATE_MONITOR_TARGETS_LOCK:
        target_set.update(CODEX_STATE_MONITOR_TARGETS)
    if startup and STORE.work_root.exists():
        for project_path in STORE.work_root.iterdir():
            if not project_path.is_dir() or not (project_path / "powan.db").is_file():
                continue
            try:
                for run in STORE.list_project_agent_runs(project_path.name, limit=20000):
                    if str(run.get("status") or "") in {
                        "starting",
                        "running",
                        "retrying",
                        "recovery",
                        "finalizing",
                        "stalled",
                    }:
                        target_set.add(
                            (
                                project_path.name,
                                STORE.safe_powan_name(str(run.get("documentName") or DEFAULT_FILE)),
                            )
                        )
                for consumer in STORE.list_pending_terminal_consumers(
                    project_path.name,
                    limit=2000,
                ):
                    target_set.add(
                        (
                            project_path.name,
                            STORE.safe_powan_name(
                                str(consumer.get("documentName") or DEFAULT_FILE)
                            ),
                        )
                    )
            except Exception as exc:
                log_server_event(
                    "error",
                    "codex-state-monitor-startup-scan-failed",
                    {"project": project_path.name, "error": repr(exc)},
                )
    targets = sorted(target_set)
    errors: list[dict[str, str]] = []
    for project, file in targets:
        try:
            reconcile_running_agent_runs(project, file, startup=startup)
            if (
                not STORE.list_running_agent_runs(project, file)
                and not STORE.list_pending_terminal_consumers(project, file, limit=1)
                and not TASK_LEDGER.list_tasks(
                    statuses=["queued", "running", "stalled"],
                    project=project,
                    document_name=file,
                    limit=1,
                )
            ):
                with CODEX_STATE_MONITOR_TARGETS_LOCK:
                    CODEX_STATE_MONITOR_TARGETS.discard((project, file))
        except Exception as exc:
            errors.append({"project": project, "file": file, "error": repr(exc)})
            log_server_event(
                "error",
                "codex-state-monitor-target-failed",
                {"project": project, "file": file, "source": "codex-state-monitor", "error": repr(exc)},
            )
    after_tasks = TASK_LEDGER.list_tasks(
        statuses=["queued", "running", "stalled", "completed_unreviewed", "failed", "cancelled"],
        limit=2000,
    )
    changed_count = sum(
        1
        for task in after_tasks
        if str(task.get("taskId") or "") in before
        and before[str(task.get("taskId") or "")]
        != (
            task.get("status"),
            task.get("runtimeState"),
            task.get("connectionState"),
            bool(task.get("processRunning")),
            task.get("pid"),
            task.get("statusReason"),
        )
    )
    return {
        "taskCount": len(tasks),
        "targetCount": len(targets),
        "repaired": changed_count,
        "errorCount": len(errors),
        "errors": errors,
    }


def codex_state_monitor_loop() -> None:
    while True:
        try:
            codex_state_monitor_pass()
        except Exception as exc:
            log_server_event("error", "codex-state-monitor-pass-failed", {"error": repr(exc)})
        time.sleep(CODEX_STATE_MONITOR_INTERVAL_SECONDS)


def start_codex_state_monitor() -> None:
    if not AGENT_FEATURES_ENABLED or CODEX_STATE_MONITOR_STARTED.is_set():
        return
    CODEX_STATE_MONITOR_STARTED.set()
    threading.Thread(
        target=codex_state_monitor_loop,
        name="abc-codex-state-monitor",
        daemon=True,
    ).start()
    log_server_event(
        "info",
        "codex-state-monitor-started",
        {"intervalSeconds": CODEX_STATE_MONITOR_INTERVAL_SECONDS, "source": "server-startup"},
    )


def process_due_task_archives(*, now: str | None = None, source: str = "periodic") -> dict[str, Any]:
    archived_tasks = TASK_LEDGER.archive_due_tasks(now=now)
    world_results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for task in archived_tasks:
        try:
            result = auto_archive_for_achievement(STORE, TASK_LEDGER, task)
            if isinstance(result, dict):
                world_results.append({"taskId": task["taskId"], **result})
        except Exception as exc:
            errors.append({"taskId": str(task.get("taskId") or ""), "error": repr(exc)})
            log_server_event(
                "error",
                "task-archive-world-hook-failed",
                {"source": source, "taskId": task.get("taskId"), "error": repr(exc)},
            )
    summary = {
        "source": source,
        "archivedCount": len(archived_tasks),
        "taskIds": [str(task.get("taskId") or "") for task in archived_tasks],
        "worldResults": world_results,
        "errors": errors,
    }
    if archived_tasks or errors:
        log_server_event("info" if not errors else "warn", "task-archive-catch-up", summary)
    return summary


def workflow_watchdog_pass() -> dict[str, Any]:
    """表示要求と独立して実行状態を台帳DBへ投影する。"""
    summary = {
        "drainTargets": 0,
        "checkedDocuments": 0,
        "deadRuns": 0,
        "ledgerChecked": 0,
        "ledgerRepaired": 0,
        "tasksArchived": 0,
    }
    try:
        backfill_management_tasks()
        ledger_summary = reconcile_task_ledger()
        summary["ledgerChecked"] = int(ledger_summary.get("checked") or 0)
        summary["ledgerRepaired"] = int(ledger_summary.get("repaired") or 0)
    except Exception as exc:
        log_server_event("error", "watchdog-ledger-reconcile-failed", {"error": repr(exc)})
    try:
        archive_summary = process_due_task_archives(source="periodic")
        summary["tasksArchived"] = int(archive_summary.get("archivedCount") or 0)
    except Exception as exc:
        log_server_event("error", "watchdog-task-archive-failed", {"error": repr(exc)})
    try:
        summary["drainTargets"] = schedule_all_pending_codex_drains(reason="watchdog")
    except Exception as exc:
        log_server_event("error", "watchdog-drain-failed", {"error": repr(exc)})
    if summary["deadRuns"] or summary["drainTargets"] or summary["ledgerRepaired"]:
        log_server_event("info", "watchdog-pass", {"console": True, **summary})
    return summary


def workflow_watchdog_loop() -> None:
    while True:
        time.sleep(WORKFLOW_WATCHDOG_INTERVAL_SECONDS)
        try:
            workflow_watchdog_pass()
        except Exception as exc:
            log_server_event("error", "watchdog-pass-failed", {"error": repr(exc)})


def start_workflow_watchdog() -> None:
    if not AGENT_FEATURES_ENABLED:
        return
    if WORKFLOW_WATCHDOG_STARTED.is_set():
        return
    WORKFLOW_WATCHDOG_STARTED.set()
    threading.Thread(target=workflow_watchdog_loop, name="abc-workflow-watchdog", daemon=True).start()
    log_server_event(
        "info",
        "watchdog-started",
        {"console": True, "intervalSeconds": WORKFLOW_WATCHDOG_INTERVAL_SECONDS},
    )


def task_ledger_startup_reconcile_pass() -> None:
    """Run startup maintenance off the FastAPI startup/request thread."""
    try:
        backfill_management_tasks(force=True)
        monitor_summary = codex_state_monitor_pass(startup=True)
        summary = reconcile_task_ledger(startup=True)
        log_server_event(
            "info",
            "task-ledger-startup-reconciled",
            {**summary, "stateMonitor": monitor_summary},
        )
        process_due_task_archives(source="startup")
    except Exception as exc:
        log_server_event("error", "task-ledger-startup-reconcile-failed", {"error": repr(exc)})


def schedule_task_ledger_startup_reconcile() -> None:
    if not AGENT_FEATURES_ENABLED or TASK_LEDGER_STARTUP_RECONCILE_STARTED.is_set():
        return
    TASK_LEDGER_STARTUP_RECONCILE_STARTED.set()
    threading.Thread(
        target=task_ledger_startup_reconcile_pass,
        name="abc-task-ledger-startup-reconcile",
        daemon=True,
    ).start()


def register_agent_process_watch() -> None:
    if not AGENT_PROCESS_WATCH_REGISTRY_PATH.exists():
        return
    entry = {
        "pid": os.getpid(),
        "name": "ABC Canvas",
        "purpose": "ABC Canvas local web app",
        "started_by": "ABC Canvas",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "running",
        "command_hint": str(START_SCRIPT_PATH),
        "log": str(CLIENT_LOG_PATH),
    }
    try:
        with AGENT_PROCESS_WATCH_REGISTRY_PATH.open("r", encoding="utf-8-sig") as handle:
            raw_items = json.load(handle)
        if isinstance(raw_items, dict) and "value" in raw_items:
            items = list(raw_items.get("value") or [])
        elif isinstance(raw_items, list):
            items = list(raw_items)
        else:
            items = []
        kept = [
            item
            for item in items
            if not (
                isinstance(item, dict)
                and (
                    item.get("name") == "ABC Canvas"
                    or str(item.get("command_hint") or "").lower() == str(START_SCRIPT_PATH).lower()
                )
            )
        ]
        kept.append(entry)
        with AGENT_PROCESS_WATCH_REGISTRY_PATH.open("w", encoding="utf-8") as handle:
            json.dump(kept, handle, ensure_ascii=False, indent=2)
        log_server_event("info", "agent-process-watch-registered", {"pid": os.getpid(), "registry": str(AGENT_PROCESS_WATCH_REGISTRY_PATH)})
        if AGENT_PROCESS_WATCH_UPDATE_SCRIPT.exists():
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(AGENT_PROCESS_WATCH_UPDATE_SCRIPT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except Exception as exc:
        log_server_event("warn", "agent-process-watch-register-failed", {"error": repr(exc), "registry": str(AGENT_PROCESS_WATCH_REGISTRY_PATH)})


@app.on_event("startup")
def start_discord_bridge() -> None:
    register_agent_process_watch()
    schedule_task_ledger_startup_reconcile()
    start_codex_state_monitor()
    if CODEX_STARTUP_RESUME_ENABLED:
        schedule_all_pending_codex_drains(reason="server-startup")
    start_workflow_watchdog()
    if ABC_DISCORD_BRIDGE is None:
        return
    ABC_DISCORD_BRIDGE.apply_settings(load_app_settings())


@app.on_event("shutdown")
def stop_discord_bridge() -> None:
    if ABC_DISCORD_BRIDGE is not None:
        ABC_DISCORD_BRIDGE.stop("server-shutdown")


def match_child_command_target(children: list[dict[str, Any]], item: ChildCommandRequest) -> dict[str, Any]:
    child_id = str(item.childId or "").strip()
    title = item.title.strip()
    body = item.body.strip()
    if child_id:
        matches = [child for child in children if str(child.get("id") or "") == child_id]
    else:
        if not title and not body:
            raise HTTPException(status_code=400, detail="child title or body is required")
        matches = children
        if title:
            matches = [child for child in matches if str(child.get("title") or "").strip() == title]
        if body:
            matches = [child for child in matches if str(child.get("body") or "").strip() == body]
    if not matches:
        raise HTTPException(status_code=404, detail="Child powan not found")
    if len(matches) > 1:
        raise HTTPException(status_code=409, detail="Multiple child powans matched")
    return matches[0]


def render_child_command(parent: dict[str, Any], child: dict[str, Any], instruction: str, *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    tool_line = (
        "必要な作業だけ実行し、完了したら結果を本文で親へ報告してください。"
        if agent_mode
        else f"必要な状態変更は `{nouns['skill_tool']}` の操作を使ってください。"
    )
    return f"""{nouns['parent']}「{mode_node_label(parent, agent_mode=agent_mode)}」から、あなたへの命令です。
あなたは{nouns['parent']}の直接の{nouns['child']}「{mode_node_label(child, agent_mode=agent_mode)}」として、この命令を実行してください。
{tool_line}

{instruction.strip()}
"""


def render_target_command(origin: dict[str, Any], target: dict[str, Any], instruction: str, *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    tool_line = (
        "必要な作業だけ実行し、完了したら結果を本文で返してください。"
        if agent_mode
        else f"必要な状態変更は `{nouns['skill_tool']}` の操作を使ってください。"
    )
    return f"""{nouns['origin']}「{mode_node_label(origin, agent_mode=agent_mode)}」から、あなたへの直接命令です。
あなたは{nouns['target']}「{mode_node_label(target, agent_mode=agent_mode)}」として、この命令を実行してください。
作業結果はツリー上の親ではなく、incomingMessage.originChain の由来へ戻ります。
{tool_line}

{instruction.strip()}
"""


def conversation_log_preview(text: str, limit: int = 1200) -> str:
    clean = str(text or "").strip()
    if len(clean) <= limit:
        return clean
    return f"{clean[:limit].rstrip()}\n\n... 省略 ({len(clean)}文字)"


def render_parent_child_command_log(
    *,
    parent_label: str,
    child_label: str,
    instruction: str,
    rendered_text: str,
    dispatch_session_id: str,
    dispatch_id: Any,
    agent_mode: bool = False,
) -> str:
    nouns = route_nouns(agent_mode)
    lines = [
        f"{nouns['parent']}「{parent_label}」から、{nouns['child']}「{child_label}」へ指示を送りました。",
        "",
        f"一括指示ID: {dispatch_session_id}",
    ]
    if dispatch_id is not None:
        lines.append(f"送信ID: {dispatch_id}")
    clean_instruction = str(instruction or "").strip()
    clean_rendered = str(rendered_text or "").strip()
    if clean_instruction:
        lines.extend(["", "--- 指示プレビュー ---", conversation_log_preview(clean_instruction)])
    elif clean_rendered:
        lines.extend(["", "--- 指示プレビュー ---", conversation_log_preview(clean_rendered)])
    return "\n".join(lines).strip()


def render_parent_target_command_log(
    *,
    origin_label: str,
    target_label: str,
    instruction: str,
    rendered_text: str,
    dispatch_session_id: str,
    dispatch_id: Any,
    agent_mode: bool = False,
) -> str:
    nouns = route_nouns(agent_mode)
    lines = [
        f"{nouns['origin']}「{origin_label}」から、{nouns['target']}「{target_label}」へ直接指示を送りました。",
        "",
        f"直接指示ID: {dispatch_session_id}",
    ]
    if dispatch_id is not None:
        lines.append(f"送信ID: {dispatch_id}")
    clean_instruction = str(instruction or "").strip()
    clean_rendered = str(rendered_text or "").strip()
    if clean_instruction:
        lines.extend(["", "--- 指示プレビュー ---", conversation_log_preview(clean_instruction)])
    elif clean_rendered:
        lines.extend(["", "--- 指示プレビュー ---", conversation_log_preview(clean_rendered)])
    return "\n".join(lines).strip()


def render_child_parent_return_log(parent_label: str, result: dict[str, Any], *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    child_label = str(result.get("meaning") or nouns["unnamed"]).strip() or nouns["unnamed"]
    status = str(result.get("status") or "").strip() or "unknown"
    dispatch_session_id = str(result.get("dispatchSessionId") or "").strip()
    dispatch_id = result.get("dispatchId")
    assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
    reply_text = str((assistant_message or {}).get("text") or "").strip()
    error_text = str(result.get("error") or "").strip()
    lines = [
        f"{nouns['child']}「{child_label}」から、{nouns['parent']}「{parent_label}」へ報告しました。",
        "",
        f"状態: {status}",
    ]
    if dispatch_session_id:
        lines.append(f"一括指示ID: {dispatch_session_id}")
    if dispatch_id is not None:
        lines.append(f"送信ID: {dispatch_id}")
    if reply_text:
        lines.extend(["", "--- 親へ返した報告 ---", reply_text])
    elif error_text:
        lines.extend(["", "--- エラー ---", error_text])
    else:
        lines.extend(["", "報告本文はありません。"])
    return "\n".join(lines).strip()


def render_child_return_message(parent_label: str, result: dict[str, Any], *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    child_label = str(result.get("meaning") or nouns["unnamed"]).strip() or nouns["unnamed"]
    status = str(result.get("status") or "").strip() or "unknown"
    dispatch_session_id = str(result.get("dispatchSessionId") or "").strip()
    dispatch_id = result.get("dispatchId")
    conversation_id = result.get("conversationId")
    assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
    reply_text = str((assistant_message or {}).get("text") or "").strip()
    error_text = str(result.get("error") or "").strip()
    lines = [
        f"{nouns['child']}「{child_label}」から、{nouns['parent']}「{parent_label}」へ返事が戻りました。",
        "",
        f"状態: {status}",
    ]
    if conversation_id is not None:
        lines.append(f"子会話ID: {conversation_id}")
    if dispatch_session_id:
        lines.append(f"一括指示ID: {dispatch_session_id}")
    if dispatch_id is not None:
        lines.append(f"送信ID: {dispatch_id}")
    if reply_text:
        lines.extend(["", f"--- {nouns['child']}の返事 ---", reply_text])
    elif error_text:
        lines.extend(["", "--- エラー ---", error_text])
    else:
        lines.extend(["", f"{nouns['child']}の返事本文はありません。"])
    return "\n".join(lines).strip()


def render_child_return_bundle_message(parent_label: str, results: list[dict[str, Any]], dispatch_session_id: str, *, agent_mode: bool = False) -> str:
    nouns = route_nouns(agent_mode)
    lines: list[str] = []
    for index, result in enumerate(results, start=1):
        child_label = str(result.get("meaning") or nouns["unnamed"]).strip() or nouns["unnamed"]
        status = str(result.get("status") or "").strip() or "unknown"
        conversation_id = result.get("conversationId")
        dispatch_id = result.get("dispatchId")
        assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
        reply_text = str((assistant_message or {}).get("text") or "").strip()
        error_text = str(result.get("error") or "").strip()
        lines.extend(["", f"## {index}. {child_label}", f"状態: {status}"])
        if conversation_id is not None:
            lines.append(f"子会話ID: {conversation_id}")
        if dispatch_id is not None:
            lines.append(f"送信ID: {dispatch_id}")
        if reply_text:
            lines.extend(["", reply_text])
        elif error_text:
            lines.extend(["", f"エラー: {error_text}"])
        else:
            lines.extend(["", "返事本文なし。"])
    return "\n".join(lines).strip()


def child_command_skip_reason(item: ChildCommandRequest) -> str:
    if item.skip:
        return item.skipReason.strip() or "skip=true"
    status = str(getattr(item, "status", "") or "").strip().lower()
    if status in {"skip", "skipped", "noop", "no-op", "none"}:
        return item.skipReason.strip() or f"status={status}"
    instruction = item.instruction.strip()
    if "今回の修正対象ではありません" in instruction:
        return "not target"
    if "作業不要" in instruction and "現状維持" in instruction:
        return "no work requested"
    return ""


def child_command_jobs(document: dict[str, Any], parent_id: str, request: CommandChildrenRequest, *, agent_mode: bool = False) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    parent = document_node(document, parent_id)
    children = document_direct_children(document, parent_id)
    nouns = route_nouns(agent_mode)
    if not children:
        raise HTTPException(status_code=400, detail=f"{nouns['child']} are required")
    common_instruction = request.instruction.strip()
    jobs_by_id: dict[str, dict[str, str]] = {}
    skipped_by_id: dict[str, dict[str, str]] = {}
    if common_instruction:
        for child in children:
            child_id = str(child.get("id") or "")
            if child_id:
                jobs_by_id[child_id] = {
                    "nodeId": child_id,
                    "meaning": mode_node_label(child, agent_mode=agent_mode),
                    "instruction": common_instruction,
                }
    for item in request.instructions:
        child = match_child_command_target(children, item)
        child_id = str(child.get("id") or "")
        if not child_id:
            continue
        skip_reason = child_command_skip_reason(item)
        if skip_reason:
            jobs_by_id.pop(child_id, None)
            skipped_by_id[child_id] = {
                "nodeId": child_id,
                "meaning": mode_node_label(child, agent_mode=agent_mode),
                "instruction": item.instruction.strip(),
                "skipReason": skip_reason,
            }
            continue
        individual_instruction = item.instruction.strip()
        if not individual_instruction and not common_instruction:
            raise HTTPException(status_code=400, detail="instruction is required")
        if child_id in jobs_by_id and not common_instruction:
            raise HTTPException(status_code=409, detail="Duplicate child command target")
        instruction = common_instruction
        if individual_instruction:
            instruction = f"{common_instruction}\n\n個別命令:\n{individual_instruction}".strip()
        jobs_by_id[child_id] = {
            "nodeId": child_id,
            "meaning": mode_node_label(child, agent_mode=agent_mode),
            "instruction": instruction,
        }
    if not jobs_by_id:
        if skipped_by_id:
            return [], list(skipped_by_id.values())
        raise HTTPException(status_code=400, detail="instruction or instructions is required")
    jobs: list[dict[str, str]] = []
    for child in children:
        child_id = str(child.get("id") or "")
        job = jobs_by_id.get(child_id)
        if job:
            jobs.append(
                {
                    **job,
                    "text": render_child_command(parent, child, job["instruction"], agent_mode=agent_mode),
                }
            )
    return jobs, list(skipped_by_id.values())


def target_command_skip_reason(item: TargetCommandRequest) -> str:
    if item.skip:
        return item.skipReason.strip() or "skip=true"
    status = str(getattr(item, "status", "") or "").strip().lower()
    if status in {"skip", "skipped", "noop", "no-op", "none"}:
        return item.skipReason.strip() or f"status={status}"
    instruction = item.instruction.strip()
    if "今回の修正対象ではありません" in instruction:
        return "not target"
    if "作業不要" in instruction and "現状維持" in instruction:
        return "no work requested"
    return ""


def command_target_jobs(document: dict[str, Any], origin_id: str, request: CommandTargetsRequest, *, agent_mode: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    origin = document_node(document, origin_id)
    common_instruction = request.instruction.strip()
    jobs_by_id: dict[str, dict[str, Any]] = {}
    skipped_by_id: dict[str, dict[str, Any]] = {}
    if not request.targets:
        raise HTTPException(status_code=400, detail="targets are required")
    for item in request.targets:
        target = resolve_powan_target(document, origin_id, item)
        target_id = str(target.get("id") or "")
        if not target_id:
            continue
        skip_reason = target_command_skip_reason(item)
        if skip_reason:
            skipped_by_id[target_id] = {
                "nodeId": target_id,
                "meaning": mode_node_label(target, agent_mode=agent_mode),
                "instruction": item.instruction.strip(),
                "skipReason": skip_reason,
            }
            jobs_by_id.pop(target_id, None)
            continue
        individual_instruction = item.instruction.strip()
        if not individual_instruction and not common_instruction:
            raise HTTPException(status_code=400, detail="instruction is required")
        if target_id in jobs_by_id:
            raise HTTPException(status_code=409, detail="Duplicate target command target")
        instruction = common_instruction
        if individual_instruction:
            instruction = f"{common_instruction}\n\n個別命令:\n{individual_instruction}".strip()
        jobs_by_id[target_id] = {
            "nodeId": target_id,
            "meaning": mode_node_label(target, agent_mode=agent_mode),
            "instruction": instruction,
            "text": render_target_command(origin, target, instruction, agent_mode=agent_mode),
        }
    if not jobs_by_id:
        if skipped_by_id:
            return [], list(skipped_by_id.values())
        raise HTTPException(status_code=400, detail="instruction or targets is required")
    return list(jobs_by_id.values()), list(skipped_by_id.values())


@app.get("/api/conversation-history")
def list_conversation_history(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    STORE.load_document(project, file)
    return STORE.list_document_conversation_sessions(project, file)


@app.get("/api/bulk-conversation-history")
def list_bulk_conversation_history(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    STORE.load_document(project, file)
    return STORE.list_bulk_command_sessions(project, file)


@app.post("/api/bulk-conversation-history")
def upsert_bulk_conversation_history(request: BulkCommandHistoryRequest) -> dict[str, Any]:
    STORE.load_document(request.project, request.file)
    return STORE.upsert_bulk_command_session(
        request.project,
        request.file,
        request.id,
        request.targetIds,
        request.targetNames,
        [base_model_payload(message) for message in request.messages],
        created_at=request.createdAt,
        updated_at=request.updatedAt,
    )


def conversation_event_stream_response(
    *,
    safe_project: str = "",
    safe_file: str = "",
    legacy: bool = False,
) -> StreamingResponse:
    subscriber: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=200)
    with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
        CONVERSATION_EVENT_SUBSCRIBERS.add(subscriber)
        if legacy:
            LEGACY_CONVERSATION_EVENT_SUBSCRIBERS.add(subscriber)

    def event_stream() -> Iterator[str]:
        try:
            yield ": connected\n\n"
            while True:
                try:
                    payload = subscriber.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                if safe_project and (payload.get("project") != safe_project or payload.get("file") != safe_file):
                    continue
                yield conversation_sse_frame(payload)
        finally:
            with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
                CONVERSATION_EVENT_SUBSCRIBERS.discard(subscriber)
                LEGACY_CONVERSATION_EVENT_SUBSCRIBERS.discard(subscriber)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/conversations/{node_id}")
def list_conversation_messages(
    node_id: str,
    project: str,
    file: str = DEFAULT_FILE,
    limit: int | None = None,
    before: int | None = None,
) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    return live_conversation_payload(project, file, node_id, limit=limit, before_message_id=before)


@app.get("/api/conversations/{node_id}/sessions")
def list_conversation_sessions(node_id: str, project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    return STORE.list_conversation_sessions(project, file, node_id)


@app.get("/api/conversations/{node_id}/sessions/{conversation_id}")
def get_conversation_session(
    node_id: str,
    conversation_id: int,
    project: str,
    file: str = DEFAULT_FILE,
    limit: int | None = None,
    before: int | None = None,
) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    return live_conversation_payload(project, file, node_id, conversation_id, limit=limit, before_message_id=before)


@app.post("/api/conversations/{node_id}/sessions/{conversation_id}/restore-powan")
def restore_conversation_powan(
    node_id: str,
    conversation_id: int,
    request: RestoreConversationPowanRequest,
) -> dict[str, Any]:
    return restore_powan_from_conversation_response(node_id, conversation_id, request)


def durable_state_has_active_execution(state: dict[str, Any]) -> bool:
    return str(state.get("runtimeState") or "") in {
        "starting",
        "running",
        "retrying",
        "recovery",
        "finalizing",
        "stalled",
    } and str(state.get("status") or "") in {"running", "stalled", "disconnected"}


def actual_active_agent_runs(
    project: str,
    file: str,
    *,
    node_id: str | None = None,
    conversation_id: int | None = None,
) -> list[dict[str, Any]]:
    """Read the durable Canvas execution projection from task_ledger.db.

    Process inspection belongs to the background Codex state monitor.  Canvas
    GET paths must never derive or mutate work state from a live PID/bridge
    lookup, otherwise two tabs can observe different state and a normal
    process cleanup can be misreported as a failure.
    """
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    clean_node_id = str(node_id or "").strip()
    return [
        state
        for state in TASK_LEDGER.list_agent_states(safe_project, safe_file)
        if durable_state_has_active_execution(state)
        and (not clean_node_id or str(state.get("powanId") or "") == clean_node_id)
        and (conversation_id is None or int(state.get("conversationId") or 0) == int(conversation_id))
    ]


def delegated_task_only_cancel_target(
    project: str,
    file: str,
    work_state: dict[str, Any],
) -> dict[str, Any] | None:
    """Build a task target only for an early-completed delegated parent."""
    task_id = str(work_state.get("taskId") or "").strip()
    if not task_id or str(work_state.get("taskStatus") or "") not in {"running", "stalled"}:
        return None
    task = TASK_LEDGER.get_task(task_id)
    if task is None or str(task.get("status") or "") not in {"running", "stalled"}:
        return None
    run_id = int(task.get("agentRunId") or 0)
    if run_id <= 0:
        return None
    run = STORE.get_agent_run(project, run_id)
    if run is None:
        return None
    if STORE.safe_powan_name(str(run.get("documentName") or DEFAULT_FILE)) != STORE.safe_powan_name(file):
        return None
    if str(run.get("status") or "") in {"running", "stalled"}:
        return None
    if not (
        bool(run.get("earlyCompleted"))
        and str(run.get("earlyCompleteReason") or "") == "command_children_accepted"
    ):
        return None
    return {
        "targetKind": "task",
        "targetId": task_id,
        "taskId": task_id,
        "powanId": str(task.get("agentId") or work_state.get("powanId") or ""),
        "conversationId": task.get("conversationId"),
        "activeRun": None,
        "taskState": work_state,
        "reason": "delegated-task-without-live-run",
    }


@app.get("/api/agent-runs/running")
def list_running_agent_runs(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    # The legacy URL remains, but displayed work state and actionable cancel
    # identity are intentionally separate contracts.
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    work_states = TASK_LEDGER.list_agent_states(safe_project, safe_file)
    for state in work_states:
        run_id = int(state.get("id") or 0)
        run = STORE.get_agent_run(safe_project, run_id) if run_id > 0 else None
        if run:
            state["codexModel"] = run.get("codexModel", "")
            state["codexReasoningEffort"] = run.get("codexReasoningEffort", "")
    active_runs = [
        state
        for state in work_states
        if durable_state_has_active_execution(state)
    ]
    cancel_targets: list[dict[str, Any]] = []
    for state in active_runs:
        run_id = int(state.get("id") or 0)
        task_id = str(state.get("taskId") or "").strip()
        target_kind = "run" if run_id > 0 and bool(state.get("processRunning")) else "task"
        target_id: int | str = run_id if target_kind == "run" else task_id
        if not target_id:
            continue
        cancel_targets.append(
            {
                "targetKind": target_kind,
                "targetId": target_id,
                "runId": run_id or None,
                "taskId": task_id,
                "powanId": str(state.get("powanId") or ""),
                "conversationId": state.get("conversationId"),
                "activeRun": state if target_kind == "run" else None,
                "taskState": state,
                "reason": "durable-runtime-projection",
            }
        )
    active_task_ids = {str(state.get("taskId") or "") for state in active_runs}
    for state in work_states:
        task_id = str(state.get("taskId") or "").strip()
        if (
            not task_id
            or task_id in active_task_ids
            or str(state.get("taskStatus") or "") not in {"running", "stalled"}
            or str(state.get("runtimeState") or "") not in {"completed", "failed", "cancelled"}
        ):
            continue
        cancel_targets.append(
            {
                "targetKind": "task",
                "targetId": task_id,
                "runId": int(state.get("id") or 0) or None,
                "taskId": task_id,
                "powanId": str(state.get("powanId") or ""),
                "conversationId": state.get("conversationId"),
                "activeRun": None,
                "taskState": state,
                "reason": "durable-workflow-without-active-run",
            }
        )
    return {
        "activeRuns": active_runs,
        "activeRunCount": len(active_runs),
        "workStates": work_states,
        "workStateCount": len(work_states),
        "cancelTargets": cancel_targets,
        "cancelTargetCount": len(cancel_targets),
        # Compatibility alias now follows execution truth, never workflow state.
        "runs": active_runs,
        "count": len(active_runs),
    }


@app.post("/api/agent-runs/cancel-all")
def cancel_all_agent_runs(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    document = STORE.load_document(project, file)
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    pending_cancelled = STORE.cancel_pending_codex_messages(project, safe_file, CODEX_CANCEL_ALL_REASON)
    runs = STORE.list_running_agent_runs(project, safe_file)
    results: list[dict[str, Any]] = []
    killed_pids: set[int] = set()
    cancelled_runs = 0
    cancelled_dispatches = 0
    for run in runs:
        node_id = str(run.get("powanId") or "").strip()
        run_id = int(run.get("id") or 0)
        if not node_id or not run_id:
            continue
        bridge_result = CODEX_BRIDGE.cancel(
            project=safe_project,
            document_name=safe_file,
            node_id=node_id,
            run_id=run_id,
        )
        bridge_cancelled = bool(bridge_result.get("cancelled"))
        recorded_pid = recorded_agent_run_pid(run)
        pid = bridge_result.get("pid") if bridge_cancelled else recorded_pid
        kill_info: dict[str, Any] = {}
        if pid is not None:
            clean_pid = int(pid)
            if bridge_cancelled:
                kill_info = bridge_result
                killed_pids.add(clean_pid)
            elif recorded_pid is not None:
                kill_info = terminate_owned_agent_run_process(run, recorded_pid)
                if kill_info.get("ownershipVerified") and kill_info.get("treeKill"):
                    killed_pids.add(clean_pid)
        cancelled_run = cancel_codex_run_state(
            project=project,
            file=safe_file,
            run=run,
            reason=CODEX_CANCEL_ALL_REASON,
            pid=int(pid) if pid is not None else None,
            source="cancel-all",
        )
        cancelled_run = STORE.get_agent_run(project, run_id) or cancelled_run
        cancellation_confirmed = codex_run_cancel_is_committed(cancelled_run)
        if cancellation_confirmed:
            cancelled_runs += 1
        dispatches = (
            STORE.cancel_child_command_dispatches_for_run(
                project,
                safe_file,
                node_id,
                int(run["conversationId"]) if run.get("conversationId") is not None else None,
                CODEX_CANCEL_ALL_REASON,
            )
            if cancellation_confirmed
            else []
        )
        cancelled_dispatches += len(dispatches)
        if cancellation_confirmed:
            receiver_label = powan_label_from_document(document, node_id)
            log_powan_work_status(
                "cancelled",
                project=project,
                file=safe_file,
                source="codex-cancel-all",
                sender_id=None,
                sender_label="ユーザー",
                receiver_id=node_id,
                receiver_label=receiver_label,
                conversation_id=int(run["conversationId"]) if run.get("conversationId") is not None else None,
                extra={
                    "runId": run_id,
                    "pid": int(pid) if pid is not None else None,
                    "killInfo": kill_info,
                    "textMetadata": log_content_descriptor(run.get("userText") or ""),
                },
            )
        results.append(
            {
                "runId": run_id,
                "nodeId": node_id,
                "conversationId": run.get("conversationId"),
                "pid": int(pid) if pid is not None else None,
                "bridge": bridge_result,
                "kill": kill_info,
                "status": cancelled_run.get("status"),
                "terminalEvent": cancelled_run.get("terminalEvent"),
                "run": cancelled_run,
                "cancelledRun": cancellation_confirmed,
                "cancelledDispatches": len(dispatches),
            }
        )
    time.sleep(0.25)
    pending_cancelled += STORE.cancel_pending_codex_messages(project, safe_file, CODEX_CANCEL_ALL_REASON)
    log_server_event(
        "info",
        "codex-cancel-all",
        {
            "console": True,
            "project": safe_project,
            "file": safe_file,
            "runCount": len(runs),
            "cancelledRuns": cancelled_runs,
            "killedPids": sorted(killed_pids),
            "pendingCancelled": pending_cancelled,
            "dispatchesCancelled": cancelled_dispatches,
        },
    )
    return {
        # This is the batch operation status.  Per-run cancellation truth is
        # reported from each committed DB row below.
        "status": "completed",
        "runCount": len(runs),
        "cancelledRuns": cancelled_runs,
        "killedPids": sorted(killed_pids),
        "pendingCancelled": pending_cancelled,
        "dispatchesCancelled": cancelled_dispatches,
        "results": results,
    }


@app.post("/api/conversations/{node_id}/messages")
def append_conversation_message(
    node_id: str,
    request: ConversationMessageRequest,
    project: str,
    file: str = DEFAULT_FILE,
) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    return STORE.append_conversation_message(
        project,
        file,
        node_id,
        request.role,
        request.text,
        source="external-api",
        kind="external_message",
        metadata={"transport": "conversation-message-api"},
    )


@app.post("/api/conversations/{node_id}/sessions")
def start_new_conversation_session(node_id: str, project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    conversation = STORE.start_new_conversation(project, file, node_id)
    payload = STORE.list_conversation_messages(project, file, node_id)
    log_server_event(
        "info",
        "conversation-session-started",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "conversationId": conversation["id"],
        },
    )
    return {
        "conversationId": conversation["id"],
        "conversation": conversation,
        "messages": payload["messages"],
    }


@app.post("/api/conversations/{node_id}/summarize")
def summarize_conversation(node_id: str, project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    messages = STORE.list_conversation_messages(project, file, node_id)["messages"]
    if not messages:
        conversation = STORE.start_new_conversation(project, file, node_id)
        return {
            "conversationId": conversation["id"],
            "conversation": conversation,
            "summary": "",
            "messages": [],
        }
    old_conversation = STORE.active_conversation(project, file, node_id)
    project_root_path = sync_codex_workspace(project)
    settings = load_app_settings()
    codex_model = normalize_codex_model(settings.get("codexModel"))
    codex_reasoning_effort = normalize_codex_reasoning_effort(settings.get("codexReasoningEffort"))
    log_server_event(
        "info",
        "conversation-summary-start",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            "conversationId": old_conversation["id"],
            "messageCount": len(messages),
            "codexModel": codex_model,
            "codexReasoningEffort": codex_reasoning_effort,
            "codexWorkspace": str(project_root_path),
        },
    )
    run_payload = {
        "type": "conversation-summary",
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "nodeId": node_id,
        "conversationId": old_conversation["id"],
        "messageCount": len(messages),
        "codexModel": codex_model,
        "codexReasoningEffort": codex_reasoning_effort,
        "displayPolicy": "suppress",
    }
    agent_run = STORE.start_agent_run(project, old_conversation["id"], node_id, run_payload)
    register_codex_state_monitor_target(project, file)
    summary_document = STORE.load_document(project, file)
    summary_node = document_node(summary_document, node_id)
    summary_task = TASK_LEDGER.create_task(
        project=STORE.safe_project_name(project),
        document_name=STORE.safe_powan_name(file),
        agent_id=node_id,
        agent_name=mode_node_label(summary_node, agent_mode=document_is_agent_mode(summary_document)),
        instruction=f"会話 {old_conversation['id']} を要約",
        issuer_kind="conversation-summary",
        issuer_label="ABCキャンバス",
        conversation_id=int(old_conversation["id"]),
        status="running",
        agent_run_id=int(agent_run["id"]),
    )
    summary_task_id = str(summary_task["taskId"])
    TASK_LEDGER.mark_running(
        summary_task_id,
        conversation_id=int(old_conversation["id"]),
        agent_run_id=int(agent_run["id"]),
    )
    registered = apply_codex_state_observation(
        project=project,
        file=file,
        run_id=int(agent_run["id"]),
        task_id=summary_task_id,
        observation={
            "stateEvent": "run.registered",
            "runtimeState": "starting",
            "attemptNo": 1,
            "processRunning": False,
            "connectionState": "starting",
            "statusReason": "Codex summary process launch is pending",
        },
        source="application:summary-run-registered",
    )
    if isinstance(registered.get("run"), dict):
        agent_run = registered["run"]

    def record_summary_process_started(pid: int) -> None:
        # The following revisioned process.started observation is the only
        # state writer.  This legacy callback is retained for diagnostics only.
        log_server_event(
            "debug",
            "codex-summary-process-start-callback-observed",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "runId": int(agent_run["id"]),
                "taskId": summary_task_id,
                "processPid": int(pid),
                "source": "codex-bridge-summary-compatibility-callback",
            },
        )

    def record_summary_runtime_update(values: dict[str, Any]) -> dict[str, Any]:
        state_event = str(values.get("stateEvent") or "process.heartbeat").strip()
        transition = apply_codex_state_observation(
            project=project,
            file=file,
            run_id=int(agent_run["id"]),
            observation=dict(values),
            source=f"codex-bridge-summary:{state_event}",
        )
        return require_codex_bridge_observation_ack(values, transition)

    try:
        result = CODEX_BRIDGE.summarize_conversation(
            project_root=project_root_path,
            project=STORE.safe_project_name(project),
            document_name=STORE.safe_powan_name(file),
            node_id=node_id,
            messages=messages,
            codex_model=codex_model,
            codex_reasoning_effort=codex_reasoning_effort,
            agent_run_id=int(agent_run["id"]),
            on_process_started=record_summary_process_started,
            on_runtime_update=record_summary_runtime_update,
        )
    except Exception as exc:
        detail = f"Codex exec crashed before summarizing: {exc}"
        finalize_agent_run_state(
            project=project,
            file=file,
            run_id=int(agent_run["id"]),
            status="failed",
            terminal_event="turn.failed",
            prompt_payload={
                **run_payload,
                "crashed": True,
            },
            error_text=detail,
        )
        log_server_event(
            "error",
            "conversation-summary-crashed",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "conversationId": old_conversation["id"],
                "error": repr(exc),
            },
        )
        schedule_pending_codex_drain(project, file, node_id, reason="conversation-summary-crashed")
        raise HTTPException(status_code=502, detail=detail) from exc
    try:
        if result.returncode != 0 or not result.text:
            failed_terminal_event = (
                result.terminal_event
                if result.terminal_event in {"turn.failed", "turn.cancelled", "turn.timeout"}
                else "turn.failed"
            )
            finalize_agent_run_state(
                project=project,
                file=file,
                run_id=int(agent_run["id"]),
                status="failed",
                terminal_event=failed_terminal_event,
                prompt_payload={
                    **run_payload,
                    "durationMs": result.duration_ms,
                    "inputChars": result.input_chars,
                    "turnCount": result.turn_count,
                    "retryCount": result.retry_count,
                    "trimmedChars": result.trimmed_chars,
                },
                output_text=result.text,
                error_text=result.stderr[-4000:],
            )
            log_server_event(
                "error",
                "conversation-summary-failed",
                {
                    "project": STORE.safe_project_name(project),
                    "file": STORE.safe_powan_name(file),
                    "nodeId": node_id,
                    "conversationId": old_conversation["id"],
                    "returncode": result.returncode,
                    "stderrMetadata": log_content_descriptor(result.stderr),
                },
            )
            if codex_result_already_running(result):
                raise HTTPException(status_code=409, detail="Codex exec already running for this powan")
            raise HTTPException(status_code=502, detail="Codex exec summary failed")
        finalize_agent_run_state(
            project=project,
            file=file,
            run_id=int(agent_run["id"]),
            status="completed",
            terminal_event=result.terminal_event or "turn.completed",
            prompt_payload={
                **run_payload,
                "durationMs": result.duration_ms,
                "inputChars": result.input_chars,
                "turnCount": result.turn_count,
                "retryCount": result.retry_count,
                "trimmedChars": result.trimmed_chars,
            },
            output_text=result.text,
            error_text=result.stderr[-4000:],
        )
        conversation = STORE.start_new_conversation(project, file, node_id, title="要約から再開", summary_text=result.text)
        payload = STORE.list_conversation_messages(project, file, node_id)
        log_server_event(
            "info",
            "conversation-summary-complete",
            {
                "project": STORE.safe_project_name(project),
                "file": STORE.safe_powan_name(file),
                "nodeId": node_id,
                "oldConversationId": old_conversation["id"],
                "conversationId": conversation["id"],
                "summaryLength": len(result.text),
                "inputChars": result.input_chars,
                "turnCount": result.turn_count,
                "retryCount": result.retry_count,
                "trimmedChars": result.trimmed_chars,
            },
        )
        return {
            "conversationId": conversation["id"],
            "conversation": conversation,
            "summary": result.text,
            "inputChars": result.input_chars,
            "turnCount": result.turn_count,
            "retryCount": result.retry_count,
            "trimmedChars": result.trimmed_chars,
            "messages": payload["messages"],
        }
    finally:
        schedule_pending_codex_drain(project, file, node_id, reason="conversation-summary-finished")


@app.post("/api/conversations/{node_id}/codex")
def talk_to_powan_with_codex(
    node_id: str,
    request: PowanCodexRequest,
    project: str,
    file: str = DEFAULT_FILE,
) -> dict[str, Any]:
    return run_powan_codex_message(
        node_id,
        project=project,
        file=file,
        text=request.text,
        include_meaning_tree=bool(request.includeMeaningTree),
        include_direct_child_code=bool(request.includeDirectChildCode),
        attachments=request.attachments,
        source="conversation",
        conversation_id=request.conversationId,
    )


def inspect_powan_response(
    node_id: str,
    request: InspectPowanRequest,
    *,
    default_include: list[str] | None = None,
    action_name: str = "inspect-powan",
) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    document = STORE.load_document(request.project, request.file)
    document_node(document, node_id)
    include = normalize_inspect_include(request.include, default=default_include)
    selectors: list[Any] = []
    if request.includeSelf:
        selectors.append({"targetId": node_id})
    selectors.extend(request.targets)
    if not selectors:
        selectors.append({"targetId": node_id})
    seen: set[str] = set()
    targets: list[dict[str, Any]] = []
    for selector in selectors:
        target = resolve_powan_target(document, node_id, selector)
        target_id = str(target.get("id") or "")
        if not target_id or target_id in seen:
            continue
        seen.add(target_id)
        targets.append(
            inspect_powan_payload(
                project=request.project,
                file=request.file,
                document=document,
                node=target,
                include=include,
                code_preview_chars=request.codePreviewChars,
                design_preview_chars=request.designPreviewChars,
                recent_message_limit=request.recentMessageLimit,
            )
        )
    response = {
        "project": STORE.safe_project_name(request.project),
        "file": STORE.safe_powan_name(request.file),
        "requester": {"id": node_id, "meaning": powan_label_from_document(document, node_id)},
        "include": sorted(include),
        "count": len(targets),
        "targets": targets,
    }
    record_api_action_safely(
        project=request.project,
        file=request.file,
        node_id=node_id,
        action=action_name,
        status="completed",
        request_payload=request_payload,
        response_payload={"count": len(targets), "include": sorted(include)},
    )
    return response


def write_code_response(
    node_id: str,
    request: WriteCodeRequest,
    *,
    direct_children_only: bool,
    action_name: str,
) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    try:
        document = STORE.load_document(request.project, request.file)
        document_node(document, node_id)
        jobs, skipped_jobs = write_code_jobs(
            document,
            node_id,
            request,
            direct_children_only=direct_children_only,
        )
        updated_targets: list[dict[str, Any]] = []
        for job in jobs:
            target = job["node"]
            target["code"] = job["code"]
            if job["codeLanguage"]:
                target["codeLanguage"] = job["codeLanguage"]
            updated_targets.append(
                {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "status": "updated",
                    "codeLanguage": str(target.get("codeLanguage") or ""),
                    "charCount": len(str(target.get("code") or "")),
                }
            )
        if updated_targets:
            STORE.save_document(request.project, request.file, document, write_export=True)
        response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "requester": {"id": node_id, "meaning": powan_label_from_document(document, node_id)},
            "updated": len(updated_targets),
            "skipped": len(skipped_jobs),
            "targets": updated_targets,
            "skippedTargets": skipped_jobs,
        }
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="completed",
            request_payload=request_payload,
            response_payload={
                "updated": len(updated_targets),
                "skipped": len(skipped_jobs),
                "targets": [
                    {"nodeId": target["nodeId"], "meaning": target["meaning"]}
                    for target in updated_targets
                ],
            },
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=action_name,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


def write_design_response(node_id: str, request: WriteDesignRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    try:
        document = STORE.load_document(request.project, request.file)
        document_node(document, node_id)
        jobs, skipped_jobs = write_design_jobs(document, node_id, request)
        updated_targets: list[dict[str, Any]] = []
        for job in jobs:
            target = job["node"]
            target["designMarkdown"] = job["designMarkdown"]
            design = str(target.get("designMarkdown") or "")
            updated_targets.append(
                {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "status": "updated",
                    "charCount": len(design),
                    "lineCount": len(design.splitlines()),
                }
            )
        if updated_targets:
            STORE.save_document(request.project, request.file, document, write_export=True)
        response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "requester": {"id": node_id, "meaning": powan_label_from_document(document, node_id)},
            "updated": len(updated_targets),
            "skipped": len(skipped_jobs),
            "targets": updated_targets,
            "skippedTargets": skipped_jobs,
        }
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="write-design",
            status="completed",
            request_payload=request_payload,
            response_payload={
                "updated": len(updated_targets),
                "skipped": len(skipped_jobs),
                "targets": [
                    {"nodeId": target["nodeId"], "meaning": target["meaning"]}
                    for target in updated_targets
                ],
            },
        )
        return response
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="write-design",
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise


@app.post("/api/ai/powans/{node_id}/actions/inspect-powan")
def inspect_powan(node_id: str, request: InspectPowanRequest) -> dict[str, Any]:
    return inspect_powan_response(node_id, request)


@app.post("/api/ai/powans/{node_id}/actions/write-design")
def write_design(node_id: str, request: WriteDesignRequest) -> dict[str, Any]:
    return write_design_response(node_id, request)


@app.post("/api/ai/powans/{node_id}/actions/write-child-code")
def write_child_code(node_id: str, request: WriteCodeRequest) -> dict[str, Any]:
    return write_code_response(
        node_id,
        request,
        direct_children_only=True,
        action_name="write-child-code",
    )


@app.post("/api/ai/powans/{node_id}/actions/write-target-code")
def write_target_code(node_id: str, request: WriteCodeRequest) -> dict[str, Any]:
    return write_code_response(
        node_id,
        request,
        direct_children_only=False,
        action_name="write-target-code",
    )


@app.post("/api/ai/agents/{node_id}/actions/create-child-agent")
def create_child_agent(node_id: str, request: CreateChildAgentRequest) -> dict[str, Any]:
    return create_child_agent_response(node_id, request)


@app.post("/api/ai/agents/{node_id}/actions/fork-child-agent")
def fork_child_agent(node_id: str, request: ForkChildAgentRequest) -> dict[str, Any]:
    return create_fork_child_agent_response(node_id, request)


@app.post("/api/ui/agents/{node_id}/actions/fork-child-agent")
def ui_fork_child_agent(node_id: str, request: ForkChildAgentRequest) -> dict[str, Any]:
    return create_fork_child_agent_response(node_id, request, require_create_permission=False)


@app.post("/api/ai/agents/{node_id}/actions/delete-child-agents")
def delete_child_agents(node_id: str, request: DeleteChildAgentsRequest) -> dict[str, Any]:
    return delete_child_agents_response(node_id, request)


@app.post("/api/ai/agents/{node_id}/actions/stop-child-agents")
def stop_child_agents(node_id: str, request: StopChildAgentsRequest) -> dict[str, Any]:
    return stop_child_agents_response(node_id, request)


def render_agent_ask_parent_message(child_label: str, parent_label: str, message: str) -> str:
    return (
        f"子エージェント「{child_label}」から親エージェント「{parent_label}」への質問・相談です。\n"
        "このメッセージは作業完了報告ではありません。\n\n"
        f"{message.strip()}"
    ).strip()


def render_agent_reply_child_message(parent_label: str, child_label: str, message: str) -> str:
    return (
        f"親エージェント「{parent_label}」から子エージェント「{child_label}」への返答です。\n"
        "このメッセージは新しい作業命令ではなく、親子会話への返答です。\n\n"
        f"{message.strip()}"
    ).strip()


@app.post("/api/ai/agents/{node_id}/actions/ask-parent")
def agent_ask_parent(node_id: str, request: AskParentRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    response_payload: dict[str, Any] = {}
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="Document mode requires agent")
        child = document_node(document, node_id)
        parent_id = str(child.get("parent") or "").strip()
        if not parent_id:
            raise HTTPException(status_code=400, detail="parent agent is required")
        parent = document_node(document, parent_id)
        message_text = str(request.message or "").strip()
        if not message_text:
            raise HTTPException(status_code=400, detail="message is required")
        child_label = mode_node_label(child, agent_mode=True)
        parent_label = mode_node_label(parent, agent_mode=True)
        conversation = STORE.active_conversation(request.project, request.file, parent_id)
        rendered_text = render_agent_ask_parent_message(child_label, parent_label, message_text)
        user_message = emit_conversation_event(
            project=request.project,
            file=request.file,
            node_id=parent_id,
            conversation_id=int(conversation["id"]),
            kind="agent_ask_parent",
            role="user",
            text=rendered_text,
            receiver_label=parent_label,
            source="agent-ask-parent",
            metadata={"senderId": node_id, "senderLabel": child_label},
        )
        incoming_message = build_incoming_message_payload(
            source="agent-ask-parent",
            text=rendered_text,
            sender_node_id=node_id,
            sender_label=child_label,
            receiver_node_id=parent_id,
            receiver_label=parent_label,
            conversation_id=int(conversation["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
            agent_mode=True,
        )
        pending = STORE.queue_pending_codex_message(
            request.project,
            request.file,
            parent_id,
            int(conversation["id"]),
            int(user_message["id"]),
            source="agent-ask-parent",
            sender_id=node_id,
            sender_label=child_label,
            payload=incoming_message,
        )
        schedule_pending_codex_drain(request.project, request.file, parent_id, reason="agent-ask-parent")
        response_payload = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "source": "agent-ask-parent",
            "from": {"id": node_id, "name": child_label},
            "to": {"id": parent_id, "name": parent_label},
            "conversationId": int(conversation["id"]),
            "messageId": int(user_message["id"]),
            "pendingId": int(pending["id"]),
            "incomingMessage": incoming_message,
            "queuedParentCodex": True,
            "message": "親エージェントへ質問・相談を送信しました。Codexを正常終了します。",
        }
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="agent-ask-parent",
            status="completed",
            request_payload=request_payload,
            response_payload=response_payload,
        )
        return response_payload
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="agent-ask-parent",
            status="failed",
            request_payload=request_payload,
            response_payload=response_payload,
            error_text=str(exc.detail),
        )
        raise


@app.post("/api/ai/agents/{node_id}/actions/reply-child")
def agent_reply_child(node_id: str, request: ReplyChildRequest) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    response_payload: dict[str, Any] = {}
    try:
        document = STORE.load_document(request.project, request.file)
        if not document_is_agent_mode(document):
            raise HTTPException(status_code=409, detail="Document mode requires agent")
        parent = document_node(document, node_id)
        child_id = str(request.childId or "").strip()
        if not child_id:
            raise HTTPException(status_code=400, detail="childId is required")
        child = next(
            (item for item in document_direct_children(document, node_id) if str(item.get("id") or "") == child_id),
            None,
        )
        if child is None:
            raise HTTPException(status_code=400, detail="childId must be a direct child agent")
        message_text = str(request.message or "").strip()
        if not message_text:
            raise HTTPException(status_code=400, detail="message is required")
        parent_label = mode_node_label(parent, agent_mode=True)
        child_label = mode_node_label(child, agent_mode=True)
        conversation = STORE.active_conversation(request.project, request.file, child_id)
        rendered_text = render_agent_reply_child_message(parent_label, child_label, message_text)
        user_message = emit_conversation_event(
            project=request.project,
            file=request.file,
            node_id=child_id,
            conversation_id=int(conversation["id"]),
            kind="agent_reply_child",
            role="user",
            text=rendered_text,
            receiver_label=child_label,
            source="agent-reply-child",
            metadata={"senderId": node_id, "senderLabel": parent_label},
        )
        incoming_message = build_incoming_message_payload(
            source="agent-reply-child",
            text=rendered_text,
            sender_node_id=node_id,
            sender_label=parent_label,
            receiver_node_id=child_id,
            receiver_label=child_label,
            conversation_id=int(conversation["id"]),
            user_message_id=int(user_message["id"]) if user_message.get("id") is not None else None,
            agent_mode=True,
        )
        pending = STORE.queue_pending_codex_message(
            request.project,
            request.file,
            child_id,
            int(conversation["id"]),
            int(user_message["id"]),
            source="agent-reply-child",
            sender_id=node_id,
            sender_label=parent_label,
            payload=incoming_message,
        )
        schedule_pending_codex_drain(request.project, request.file, child_id, reason="agent-reply-child")
        response_payload = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "source": "agent-reply-child",
            "from": {"id": node_id, "name": parent_label},
            "to": {"id": child_id, "name": child_label},
            "conversationId": int(conversation["id"]),
            "messageId": int(user_message["id"]),
            "pendingId": int(pending["id"]),
            "incomingMessage": incoming_message,
            "queuedChildCodex": True,
            "message": "子エージェントへ返答を送信しました。Codexを正常終了します。",
        }
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="agent-reply-child",
            status="completed",
            request_payload=request_payload,
            response_payload=response_payload,
        )
        return response_payload
    except HTTPException as exc:
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action="agent-reply-child",
            status="failed",
            request_payload=request_payload,
            response_payload=response_payload,
            error_text=str(exc.detail),
        )
        raise


@app.post("/api/ai/powans/{node_id}/actions/command-targets")
def command_target_powans(node_id: str, request: CommandTargetsRequest) -> dict[str, Any]:
    return command_target_powans_impl(node_id, request, agent_mode=False)


@app.post("/api/ai/powans/{node_id}/actions/agent-command-targets")
def agent_command_target_agents(node_id: str, request: CommandTargetsRequest) -> dict[str, Any]:
    return command_target_powans_impl(node_id, request, agent_mode=True)


def command_target_powans_impl(node_id: str, request: CommandTargetsRequest, *, agent_mode: bool) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    route_source = "agent-command-targets" if agent_mode else "command-targets"
    active_key = f"{STORE.safe_project_name(request.project)}\n{STORE.safe_powan_name(request.file)}\n{route_source}\n{node_id}"
    nouns = route_nouns(agent_mode)
    origin_label = nouns["unnamed"]
    origin_conversation_id = 0
    job_count = 0
    dispatch_session_id = ""
    release_active_key_in_finally = False
    try:
        document = STORE.load_document(request.project, request.file)
        actual_agent_mode = document_is_agent_mode(document)
        if actual_agent_mode != agent_mode:
            actual_nouns = route_nouns(actual_agent_mode)
            nouns = actual_nouns
            try:
                origin_label = mode_node_label(document_node(document, node_id), agent_mode=actual_agent_mode)
            except Exception:
                origin_label = actual_nouns["unnamed"]
            expected_route = "agent-command-targets" if actual_agent_mode else "command-targets"
            raise HTTPException(status_code=409, detail=f"Document mode requires {expected_route}")
        origin = document_node(document, node_id)
        if agent_mode:
            require_agent_permission(origin, "canCommandAgents")
        origin_label = mode_node_label(origin, agent_mode=agent_mode)
        request_origin_chain = normalize_origin_chain(request.originChain)
        workflow_context = normalize_origin_workflow_context(request.workflow)
        if workflow_context and not workflow_context.get("ownerId"):
            workflow_context = {**workflow_context, "ownerId": node_id}
        origin_conversation = STORE.active_conversation(request.project, request.file, node_id)
        origin_conversation_id = int(origin_conversation["id"])
        jobs, skipped_jobs = command_target_jobs(document, node_id, request, agent_mode=agent_mode)
        job_count = len(jobs)
        skipped_results = [
            {
                "nodeId": item["nodeId"],
                "meaning": item["meaning"],
                "instruction": item.get("instruction", ""),
                "renderedText": "",
                "status": "skipped",
                "skipReason": item.get("skipReason", ""),
            }
            for item in skipped_jobs
        ]
        if skipped_results and not jobs:
            response_payload = {
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "origin": {"id": node_id, "meaning": origin_label},
                "detached": False,
                "dispatchSessionId": "",
                "dispatchIntervalMs": 100,
                "results": skipped_results,
                "skippedCount": len(skipped_results),
            }
            record_api_action_safely(
                project=request.project,
                file=request.file,
                node_id=node_id,
                action=route_source,
                status="completed",
                request_payload=request_payload,
                response_payload=response_payload,
            )
            return response_payload

        with COMMAND_CHILDREN_ACTIVE_LOCK:
            if active_key in COMMAND_CHILDREN_ACTIVE_KEYS:
                record_api_action_safely(
                    project=request.project,
                    file=request.file,
                    node_id=node_id,
                    action=route_source,
                    status="failed",
                    request_payload=request_payload,
                    response_payload={
                        "message": "command-targets already running for this origin",
                    },
                    error_text="command-targets already running for this origin",
                )
                raise HTTPException(status_code=409, detail="command-targets already running for this origin")
            COMMAND_CHILDREN_ACTIVE_KEYS.add(active_key)
            release_active_key_in_finally = True

        dispatch_session_id = f"targetcmd-{uuid4().hex}"
        dispatch_interval_ms = 100
        worker_count = max(1, min(len(jobs), 8))
        STORE.create_child_command_session(
            request.project,
            request.file,
            dispatch_session_id,
            node_id,
            request.instruction,
            request_payload,
            len(jobs),
        )
        if workflow_context:
            STORE.upsert_workflow_session(
                request.project,
                request.file,
                str(workflow_context.get("workflowId") or ""),
                node_id,
                str(workflow_context.get("stage") or ""),
                "accepted",
                str(workflow_context.get("objective") or ""),
                request_payload,
            )
            STORE.record_workflow_event(
                request.project,
                request.file,
                str(workflow_context.get("workflowId") or ""),
                node_id,
                str(workflow_context.get("stage") or ""),
                "dispatch-accepted",
                "accepted",
                {"targetMode": "targets", "targetCount": len(jobs), "dispatchSessionId": dispatch_session_id},
            )
        start_message = f"{origin_label} -> {nouns['target']} {len(jobs)}件 / 直接命令受信"
        log_server_event(
            "info",
            "command-target-powans-start",
            {
                "console": True,
                "message": start_message,
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": origin_label,
                "count": len(jobs),
                "instructionMetadata": log_content_descriptor(request.instruction),
                "includeMeaningTree": bool(request.includeMeaningTree),
                "originDepth": len(request_origin_chain),
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "request": request_payload,
            },
        )
        remember_powan_batch_work_event(
            status="received",
            message=start_message,
            project=request.project,
            file=request.file,
            source=route_source,
            sender_id=node_id,
            sender_label=origin_label,
            receiver_label=f"{nouns['target']} {len(jobs)}件",
            count=len(jobs),
            instruction=request.instruction,
            extra={
                "includeMeaningTree": bool(request.includeMeaningTree),
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "originDepth": len(request_origin_chain),
            },
        )

        for job in jobs:
            target_conversation = STORE.active_conversation(request.project, request.file, job["nodeId"])
            log_powan_work_status(
                "received",
                project=request.project,
                file=request.file,
                source=route_source,
                sender_id=node_id,
                sender_label=origin_label,
                receiver_id=job["nodeId"],
                receiver_label=job["meaning"],
                conversation_id=target_conversation["id"],
                extra={
                    "textMetadata": log_content_descriptor(job["text"]),
                    "messageLength": len(job["text"].strip()),
                    "includeMeaningTree": bool(request.includeMeaningTree),
                    "includeDirectChildCode": False,
                    "attachmentCount": 0,
                    "preStored": True,
                },
            )
            user_message = STORE.append_conversation_message(
                request.project,
                request.file,
                job["nodeId"],
                "user",
                conversation_record_text(job["text"], []),
            )
            job["conversationId"] = target_conversation["id"]
            job["userMessage"] = user_message
            dispatch = STORE.record_child_command_dispatch(
                request.project,
                request.file,
                dispatch_session_id,
                node_id,
                job["nodeId"],
                job["meaning"],
                job["instruction"],
                job["text"],
                int(target_conversation["id"]),
                int(user_message["id"]),
            )
            job["dispatchId"] = dispatch["id"]
            job["originChain"] = append_origin_hop(
                request_origin_chain,
                origin_hop(
                    from_id=node_id,
                    from_name=origin_label,
                    to_id=job["nodeId"],
                    to_name=job["meaning"],
                    dispatch_session_id=dispatch_session_id,
                    dispatch_id=dispatch.get("id"),
                    instruction=job["instruction"],
                ),
            )
            if workflow_context:
                job["originWorkflow"] = workflow_context
            origin_log_message = emit_conversation_event(
                project=request.project,
                file=request.file,
                node_id=node_id,
                conversation_id=origin_conversation_id,
                kind="target_command_sent",
                role="system",
                text=render_parent_target_command_log(
                    origin_label=origin_label,
                    target_label=job["meaning"],
                    instruction=job["instruction"],
                    rendered_text=job["text"],
                    dispatch_session_id=dispatch_session_id,
                    dispatch_id=dispatch.get("id"),
                    agent_mode=agent_mode,
                ),
                receiver_label=origin_label,
                source=route_source,
                metadata={
                    "targetId": job["nodeId"],
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": dispatch.get("id"),
                },
            )
            log_server_event(
                "info",
                "command-target-origin-tab-log-appended",
                {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "originId": node_id,
                    "targetId": job["nodeId"],
                    "conversationId": origin_conversation_id,
                    "messageId": origin_log_message.get("id"),
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": dispatch.get("id"),
                },
            )
        STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "sent")

        def queue_failed_target_reports(results: list[dict[str, Any]]) -> None:
            failed_results = [
                result
                for result in results
                if str(result.get("status") or "") in {"failed", "cancelled"}
            ]
            if not failed_results:
                return
            report_lines = [f"{nouns['target']}への直接指示で失敗またはキャンセルがありました。", ""]
            downstream_reports: list[dict[str, Any]] = []
            for result in failed_results:
                target_id = str(result.get("nodeId") or "")
                target_label = str(result.get("meaning") or nouns["unnamed"]).strip() or nouns["unnamed"]
                error_text = str(result.get("error") or "").strip()
                report_lines.extend(
                    [
                        f"- {target_label}: {result.get('status') or 'failed'}",
                        f"  {compact_origin_report_text(error_text, 500) if error_text else '詳細なし'}",
                    ]
                )
                downstream_reports.append(
                    {
                        "childId": target_id,
                        "childName": target_label,
                        "status": str(result.get("status") or "failed"),
                        "conversationId": result.get("conversationId"),
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchId": result.get("dispatchId"),
                        "originChain": normalize_origin_chain(result.get("originChain")),
                        "workflowValidation": result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {},
                        "reportText": limit_prompt_text(error_text or "直接指示の実行に失敗しました。", 12000),
                    }
                )
            report_text = "\n".join(report_lines).strip()
            required = build_required_origin_judgement(
                judge_id=node_id,
                judge_label=origin_label,
                origin_chain=request_origin_chain,
                downstream_reports=downstream_reports,
                report_text=report_text,
                dispatch_session_id=dispatch_session_id,
            )
            queue_origin_judgement_message(
                project=request.project,
                file=request.file,
                judge_id=node_id,
                judge_label=origin_label,
                sender_id=str(failed_results[0].get("nodeId") or "") if len(failed_results) == 1 else None,
                sender_label=nouns["target_direct"],
                report_text=report_text,
                required_judgement=required,
                source="origin-report-judgement",
                reason="target-command-failed",
            )

        def release_origin_gate_after_target_reply(item: dict[str, Any]) -> bool:
            workflow_validation = item.get("workflowValidation") if isinstance(item.get("workflowValidation"), dict) else {}
            if workflow_validation and not workflow_validation.get("valid", True):
                return False
            if workflow_validation_waits_for_downstream(workflow_validation):
                return False
            if not dispatch_session_id:
                return False
            gate_status = STORE.child_command_gate_status(request.project, request.file, dispatch_session_id)
            log_server_event(
                "info",
                "origin-worker-gate-check",
                {
                    "console": True,
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "workerId": item.get("nodeId"),
                    "workerLabel": item.get("meaning"),
                    "parentId": node_id,
                    "parentLabel": origin_label,
                    "dispatchSessionId": dispatch_session_id,
                    "arrived": gate_status.get("arrived"),
                    "expected": gate_status.get("expected"),
                    "complete": bool(gate_status.get("complete")),
                },
            )
            if not gate_status.get("complete"):
                log_server_event(
                    "info",
                    "origin-worker-gate-held",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "workerId": item.get("nodeId"),
                        "workerLabel": item.get("meaning"),
                        "parentId": node_id,
                        "parentLabel": origin_label,
                        "dispatchSessionId": dispatch_session_id,
                        "arrived": gate_status.get("arrived"),
                        "expected": gate_status.get("expected"),
                    },
                )
                return False
            with ORIGIN_GATE_RELEASED_LOCK:
                if dispatch_session_id in ORIGIN_GATE_RELEASED_KEYS:
                    log_server_event(
                        "info",
                        "origin-worker-gate-release-skipped-duplicate",
                        {
                            "console": True,
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "workerId": item.get("nodeId"),
                            "workerLabel": item.get("meaning"),
                            "parentId": node_id,
                            "parentLabel": origin_label,
                            "dispatchSessionId": dispatch_session_id,
                        },
                    )
                    return False
                ORIGIN_GATE_RELEASED_KEYS.add(dispatch_session_id)
            queue_origin_worker_gate_bundle_completion(
                project=request.project,
                file=request.file,
                parent_id=node_id,
                parent_label=origin_label,
                origin_chain=request_origin_chain,
                dispatch_session_id=dispatch_session_id,
                gate_status=gate_status,
                workflow_validation=workflow_validation,
            )
            return True

        def run_job(index: int, job: dict[str, Any]) -> dict[str, Any]:
            delay_ms = dispatch_interval_ms * index
            if delay_ms:
                time.sleep(delay_ms / 1000)
            try:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_started(request.project, int(job["dispatchId"]))
                target_origin_chain = normalize_origin_chain(job.get("originChain"))
                target_incoming_message = build_incoming_message_payload(
                    source=route_source,
                    text=job["text"],
                    sender_node_id=node_id,
                    sender_label=origin_label,
                    receiver_node_id=job["nodeId"],
                    receiver_label=job["meaning"],
                    conversation_id=int(job.get("conversationId") or 0),
                    user_message_id=int((job.get("userMessage") or {}).get("id")) if isinstance(job.get("userMessage"), dict) and (job.get("userMessage") or {}).get("id") is not None else None,
                    agent_mode=agent_mode,
                )
                target_incoming_message["commandTargets"] = {
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                }
                target_incoming_message["originChain"] = target_origin_chain
                target_incoming_message["originRoute"] = {
                    "kind": "direct_target_command",
                    "originChain": target_origin_chain,
                    "reportBackOnComplete": True,
                }
                if isinstance(job.get("originWorkflow"), dict):
                    target_incoming_message["originWorkflow"] = {
                        **job["originWorkflow"],
                        "originChain": target_origin_chain,
                    }
                result = run_powan_codex_message(
                    job["nodeId"],
                    project=request.project,
                    file=request.file,
                    text=job["text"],
                    include_meaning_tree=bool(request.includeMeaningTree),
                    attachments=[],
                    source=route_source,
                    sender_node_id=node_id,
                    pre_appended_user_message=job.get("userMessage") if isinstance(job.get("userMessage"), dict) else None,
                    incoming_message=target_incoming_message,
                )
                delegated = bool(result.get("earlyCompleted")) and str(result.get("earlyCompleteReason") or "") == "command_children_accepted"
                run_status = "delegated" if delegated else "cancelled" if result.get("cancelled") else "completed"
                item = {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": run_status,
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": result.get("conversationId"),
                    "userMessage": result.get("userMessage"),
                    "assistantMessage": result.get("assistantMessage"),
                    "agentRun": result.get("agentRun"),
                    "originChain": target_origin_chain,
                    "earlyCompleted": bool(result.get("earlyCompleted")),
                    "earlyCompleteReason": str(result.get("earlyCompleteReason") or ""),
                    "workflowValidation": result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {},
                }
                if job.get("dispatchId") is not None:
                    assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
                    agent_run = result.get("agentRun") if isinstance(result.get("agentRun"), dict) else None
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        run_status,
                        int(assistant_message["id"]) if assistant_message and assistant_message.get("id") is not None else None,
                        int(agent_run["id"]) if agent_run and agent_run.get("id") is not None else None,
                        workflow_validation=item["workflowValidation"] if isinstance(item.get("workflowValidation"), dict) else {},
                    )
                item["originGateReleased"] = release_origin_gate_after_target_reply(item)
                return item
            except HTTPException as exc:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        "failed",
                        error_text=str(exc.detail),
                        workflow_validation=failed_origin_workflow_validation(job.get("originWorkflow"), exc.detail),
                    )
                return {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": "failed",
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": job.get("conversationId"),
                    "userMessage": job.get("userMessage"),
                    "originChain": normalize_origin_chain(job.get("originChain")),
                    "error": exc.detail,
                    "httpStatus": exc.status_code,
                    "workflowValidation": failed_origin_workflow_validation(job.get("originWorkflow"), exc.detail),
                }
            except Exception as exc:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        "failed",
                        error_text=repr(exc),
                        workflow_validation=failed_origin_workflow_validation(job.get("originWorkflow"), repr(exc)),
                    )
                return {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": "failed",
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": job.get("conversationId"),
                    "userMessage": job.get("userMessage"),
                    "originChain": normalize_origin_chain(job.get("originChain")),
                    "error": repr(exc),
                    "httpStatus": 500,
                    "workflowValidation": failed_origin_workflow_validation(job.get("originWorkflow"), repr(exc)),
                }

        def run_batch_detached() -> None:
            try:
                ordered_results: list[dict[str, Any] | None] = [None] * len(jobs)
                with ThreadPoolExecutor(max_workers=worker_count) as executor:
                    futures = {executor.submit(run_job, index, job): index for index, job in enumerate(jobs)}
                    for future in as_completed(futures):
                        index = futures[future]
                        ordered_results[index] = future.result()
                results = [result for result in ordered_results if result is not None]
                for result in results:
                    result.pop("httpStatus", None)
                failed_count = sum(1 for result in results if result.get("status") in {"failed", "cancelled"})
                delegated_count = sum(1 for result in results if result.get("status") == "delegated")
                if failed_count:
                    session_status = "failed"
                elif delegated_count:
                    session_status = "delegated"
                else:
                    session_status = "completed"
                response = {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "origin": {"id": node_id, "meaning": origin_label},
                    "detached": True,
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchIntervalMs": dispatch_interval_ms,
                    "results": results,
                }
                complete_message = f"{origin_label} -> {nouns['target']} {len(results)}件 / 直接命令完了"
                log_server_event(
                    "info",
                    "command-target-powans-complete",
                    {
                        "console": True,
                        "message": complete_message,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "nodeId": node_id,
                        "meaning": origin_label,
                        "count": len(results),
                        "failed": failed_count,
                        "delegated": delegated_count,
                        "sessionStatus": session_status,
                        "dispatchSessionId": dispatch_session_id,
                        "request": request_payload,
                        "response": response,
                    },
                )
                STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, session_status)
                remember_powan_batch_work_event(
                    status=session_status,
                    message=complete_message,
                    project=request.project,
                    file=request.file,
                    source=route_source,
                    sender_id=node_id,
                    sender_label=origin_label,
                    receiver_label=f"{nouns['target']} {len(results)}件",
                    count=len(results),
                    instruction=request.instruction,
                    extra={
                        "detached": True,
                        "failed": failed_count,
                        "delegated": delegated_count,
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchIntervalMs": dispatch_interval_ms,
                    },
                )
                queue_failed_target_reports(results)
            except Exception as exc:
                STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
                log_server_event(
                    "error",
                    "command-target-powans-failed",
                    {
                        "console": True,
                        "message": f"{origin_label} -> {nouns['target']} {job_count or ''}件 / 直接命令失敗",
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "nodeId": node_id,
                        "meaning": origin_label,
                        "error": repr(exc),
                    },
                )
            finally:
                with COMMAND_CHILDREN_ACTIVE_LOCK:
                    COMMAND_CHILDREN_ACTIVE_KEYS.discard(active_key)

        accepted_results = [
            {
                "nodeId": job["nodeId"],
                "meaning": job["meaning"],
                "instruction": job["instruction"],
                "renderedText": job["text"],
                "dispatchSessionId": dispatch_session_id,
                "dispatchId": job.get("dispatchId"),
                "conversationId": job.get("conversationId"),
                "userMessage": job.get("userMessage"),
                "status": "accepted",
            }
            for job in jobs
        ] + skipped_results
        accepted_response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "origin": {"id": node_id, "meaning": origin_label},
            "detached": True,
            "dispatchSessionId": dispatch_session_id,
            "dispatchIntervalMs": dispatch_interval_ms,
            "results": accepted_results,
            "skippedCount": len(skipped_results),
        }
        log_server_event(
            "info",
            "command-target-powans-accepted",
            {
                "console": True,
                "message": f"{origin_label} -> {nouns['target']} {len(jobs)}件 / 直接命令受付完了",
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": origin_label,
                "count": len(jobs),
                "skippedCount": len(skipped_results),
                "detached": True,
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "request": request_payload,
                "response": accepted_response,
            },
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="accepted",
            request_payload=request_payload,
            response_payload=accepted_response,
        )
        release_active_key_in_finally = False
        threading.Thread(
            target=run_batch_detached,
            name=f"abc-{route_source}-{node_id}",
            daemon=True,
        ).start()
        return accepted_response
    except HTTPException as exc:
        if dispatch_session_id:
            STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise
    except Exception as exc:
        if dispatch_session_id:
            STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=repr(exc),
        )
        raise
    finally:
        if release_active_key_in_finally:
            with COMMAND_CHILDREN_ACTIVE_LOCK:
                COMMAND_CHILDREN_ACTIVE_KEYS.discard(active_key)


@app.get("/api/powan-work-events")
def list_powan_work_events(
    project: str,
    file: str = DEFAULT_FILE,
    after: int = 0,
    conversationId: int | None = None,
) -> dict[str, Any]:
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    with POWAN_WORK_EVENT_LOCK:
        events = [
            event
            for event in POWAN_WORK_EVENTS
            if int(event.get("sequence") or 0) > after
            and event.get("project") == safe_project
            and event.get("file") == safe_file
            and (conversationId is None or event.get("conversationId") == conversationId)
        ]
        latest_sequence = POWAN_WORK_EVENT_SEQUENCE
    return {
        "events": events,
        "latestSequence": latest_sequence,
    }


@app.post("/api/ai/powans/{node_id}/actions/command-children")
def command_child_powans(node_id: str, request: CommandChildrenRequest) -> dict[str, Any]:
    return command_child_powans_impl(node_id, request, agent_mode=False)


@app.post("/api/ai/powans/{node_id}/actions/agent-command-children")
def agent_command_child_agents(node_id: str, request: CommandChildrenRequest) -> dict[str, Any]:
    return command_child_powans_impl(node_id, request, agent_mode=True)


def command_child_powans_impl(node_id: str, request: CommandChildrenRequest, *, agent_mode: bool) -> dict[str, Any]:
    request_payload = base_model_payload(request)
    route_source = "agent-command-children" if agent_mode else "command-children"
    return_source = "agent-command-child-return" if agent_mode else "command-child-return"
    active_keys: list[str] = []
    nouns = route_nouns(agent_mode)
    parent_label = nouns["unnamed"]
    parent_conversation_id = 0
    job_count = 0
    dispatch_session_id = ""
    parent_delegated_task_id = ""
    release_active_key_in_finally = False
    try:
        document = STORE.load_document(request.project, request.file)
        actual_agent_mode = document_is_agent_mode(document)
        if actual_agent_mode != agent_mode:
            actual_nouns = route_nouns(actual_agent_mode)
            nouns = actual_nouns
            try:
                parent_label = mode_node_label(document_node(document, node_id), agent_mode=actual_agent_mode)
            except Exception:
                parent_label = actual_nouns["unnamed"]
            expected_route = "agent-command-children" if actual_agent_mode else "command-children"
            raise HTTPException(status_code=409, detail=f"Document mode requires {expected_route}")
        parent = document_node(document, node_id)
        if agent_mode:
            require_agent_permission(parent, "canCommandAgents")
        parent_label = mode_node_label(parent, agent_mode=agent_mode)
        request_origin_chain = normalize_origin_chain(request.originChain)
        workflow_context = normalize_origin_workflow_context(request.workflow)
        if workflow_context and not workflow_context.get("ownerId"):
            workflow_context = {**workflow_context, "ownerId": node_id}
        parent_conversation = STORE.active_conversation(request.project, request.file, node_id)
        parent_conversation_id = int(parent_conversation["id"])
        active_parent_run = STORE.active_agent_run(
            request.project,
            request.file,
            node_id,
            parent_conversation_id,
        )
        candidate_task_id = delegated_task_id_from_run(active_parent_run)
        if candidate_task_id:
            candidate_task = TASK_LEDGER.get_task(candidate_task_id)
            if (
                candidate_task
                and candidate_task.get("status") == "running"
                and candidate_task.get("project") == STORE.safe_project_name(request.project)
                and candidate_task.get("file") == STORE.safe_powan_name(request.file)
                and candidate_task.get("agentId") == node_id
                and int(candidate_task.get("conversationId") or 0) == parent_conversation_id
            ):
                parent_delegated_task_id = candidate_task_id
                request_payload["delegatedTaskId"] = candidate_task_id
        jobs, skipped_jobs = child_command_jobs(document, node_id, request, agent_mode=agent_mode)
        job_count = len(jobs)
        skipped_results = [
            {
                "nodeId": item["nodeId"],
                "meaning": item["meaning"],
                "instruction": item.get("instruction", ""),
                "renderedText": "",
                "status": "skipped",
                "skipReason": item.get("skipReason", ""),
            }
            for item in skipped_jobs
        ]
        log_server_event(
            "info",
            "command-child-powans-jobs-prepared",
            {
                "console": True,
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": parent_label,
                "jobCount": job_count,
                "skippedCount": len(skipped_results),
                "originDepth": len(request_origin_chain),
                "jobs": [
                    {
                        "index": index,
                        "nodeId": job["nodeId"],
                        "meaning": job["meaning"],
                        "instructionLength": len(job["instruction"]),
                        "renderedTextLength": len(job["text"]),
                    }
                    for index, job in enumerate(jobs)
                ],
                "skipped": skipped_results,
            },
        )
        if skipped_results and not jobs:
            response_payload = {
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "parent": {
                    "id": node_id,
                    "meaning": parent_label,
                },
                "detached": False,
                "results": skipped_results,
            }
            log_server_event(
                "info",
                "command-child-powans-all-skipped",
                {
                    "console": True,
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "nodeId": node_id,
                    "meaning": parent_label,
                    "skippedCount": len(skipped_results),
                    "results": skipped_results,
                },
            )
            record_api_action_safely(
                project=request.project,
                file=request.file,
                node_id=node_id,
                action=route_source,
                status="completed",
                request_payload=request_payload,
                response_payload=response_payload,
            )
            return response_payload
        safe_project = STORE.safe_project_name(request.project)
        safe_file = STORE.safe_powan_name(request.file)
        candidate_active_keys = [
            f"{safe_project}\n{safe_file}\n{route_source}\n{node_id}\n{job['nodeId']}"
            for job in jobs
        ]
        with COMMAND_CHILDREN_ACTIVE_LOCK:
            blocked_child_ids = [
                job["nodeId"]
                for job, active_key in zip(jobs, candidate_active_keys)
                if active_key in COMMAND_CHILDREN_ACTIVE_KEYS
            ]
            if blocked_child_ids:
                error_text = "command-children already running for target child"
                log_server_event(
                    "warn",
                    "command-child-powans-duplicate-rejected",
                    {
                        "console": True,
                        "project": safe_project,
                        "file": safe_file,
                        "nodeId": node_id,
                        "message": error_text,
                        "blockedChildIds": blocked_child_ids,
                        "request": request_payload,
                    },
                )
                record_api_action_safely(
                    project=request.project,
                    file=request.file,
                    node_id=node_id,
                    action=route_source,
                    status="failed",
                    request_payload=request_payload,
                    response_payload={},
                    error_text=error_text,
                )
                raise HTTPException(status_code=409, detail=error_text)
            COMMAND_CHILDREN_ACTIVE_KEYS.update(candidate_active_keys)
            active_keys = candidate_active_keys
            release_active_key_in_finally = True
        dispatch_session_id = f"childcmd-{uuid4().hex}"
        dispatch_interval_ms = 100
        worker_count = max(1, len(jobs))
        STORE.create_child_command_session(
            request.project,
            request.file,
            dispatch_session_id,
            node_id,
            request.instruction,
            request_payload,
            len(jobs),
        )
        if workflow_context:
            STORE.upsert_workflow_session(
                request.project,
                request.file,
                str(workflow_context.get("workflowId") or ""),
                node_id,
                str(workflow_context.get("stage") or ""),
                "accepted",
                str(workflow_context.get("objective") or ""),
                request_payload,
            )
            STORE.record_workflow_event(
                request.project,
                request.file,
                str(workflow_context.get("workflowId") or ""),
                node_id,
                str(workflow_context.get("stage") or ""),
                "dispatch-accepted",
                "accepted",
                {"targetMode": "children", "targetCount": len(jobs), "dispatchSessionId": dispatch_session_id},
            )
        results: list[dict[str, Any]] = []
        start_message = f"{parent_label} -> {nouns['child']} {len(jobs)}件 / 一括命令受信"
        log_server_event(
            "info",
            "command-child-powans-start",
            {
                "console": True,
                "message": start_message,
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": parent_label,
                "count": len(jobs),
                "instructionMetadata": log_content_descriptor(request.instruction),
                "includeMeaningTree": bool(request.includeMeaningTree),
                "continueAfterChildReplies": bool(request.continueAfterChildReplies),
                "originDepth": len(request_origin_chain),
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "request": request_payload,
            },
        )
        remember_powan_batch_work_event(
            status="received",
            message=start_message,
            project=request.project,
            file=request.file,
            source=route_source,
            sender_id=node_id,
            sender_label=parent_label,
            receiver_label=f"{nouns['child']} {len(jobs)}件",
            count=len(jobs),
            instruction=request.instruction,
            extra={
                "includeMeaningTree": bool(request.includeMeaningTree),
                "continueAfterChildReplies": bool(request.continueAfterChildReplies),
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "originDepth": len(request_origin_chain),
            },
        )

        for job in jobs:
            child_conversation = STORE.active_conversation(request.project, request.file, job["nodeId"])
            log_powan_work_status(
                "received",
                project=request.project,
                file=request.file,
                source=route_source,
                sender_id=node_id,
                sender_label=parent_label,
                receiver_id=job["nodeId"],
                receiver_label=job["meaning"],
                conversation_id=child_conversation["id"],
                extra={
                    "textMetadata": log_content_descriptor(job["text"]),
                    "messageLength": len(job["text"].strip()),
                    "includeMeaningTree": bool(request.includeMeaningTree),
                    "includeDirectChildCode": False,
                    "attachmentCount": 0,
                    "preStored": True,
                },
            )
            user_message = STORE.append_conversation_message(
                request.project,
                request.file,
                job["nodeId"],
                "user",
                conversation_record_text(job["text"], []),
            )
            log_server_event(
                "info",
                "powan-user-message-appended",
                {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "nodeId": job["nodeId"],
                    "conversationId": child_conversation["id"],
                    "messageId": user_message.get("id"),
                    "source": route_source,
                    "senderNodeId": node_id,
                    "messageLength": len(job["text"].strip()),
                    "preStored": True,
                },
            )
            job["conversationId"] = child_conversation["id"]
            job["userMessage"] = user_message
            dispatch = STORE.record_child_command_dispatch(
                request.project,
                request.file,
                dispatch_session_id,
                node_id,
                job["nodeId"],
                job["meaning"],
                job["instruction"],
                job["text"],
                int(child_conversation["id"]),
                int(user_message["id"]),
            )
            job["dispatchId"] = dispatch["id"]
            job["originChain"] = append_origin_hop(
                request_origin_chain,
                origin_hop(
                    from_id=node_id,
                    from_name=parent_label,
                    to_id=job["nodeId"],
                    to_name=job["meaning"],
                    dispatch_session_id=dispatch_session_id,
                    dispatch_id=dispatch.get("id"),
                    instruction=job["instruction"],
                ),
            )
            if workflow_context:
                job["originWorkflow"] = workflow_context
            parent_log_message = emit_conversation_event(
                project=request.project,
                file=request.file,
                node_id=node_id,
                conversation_id=parent_conversation_id,
                kind="child_command_sent",
                role="system",
                text=render_parent_child_command_log(
                    parent_label=parent_label,
                    child_label=job["meaning"],
                    instruction=job["instruction"],
                    rendered_text=job["text"],
                    dispatch_session_id=dispatch_session_id,
                    dispatch_id=dispatch.get("id"),
                    agent_mode=agent_mode,
                ),
                receiver_label=parent_label,
                source=route_source,
                metadata={
                    "childId": job["nodeId"],
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": dispatch.get("id"),
                },
            )
            log_server_event(
                "info",
                "command-child-parent-tab-log-appended",
                {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "parentId": node_id,
                    "childId": job["nodeId"],
                    "conversationId": parent_conversation_id,
                    "messageId": parent_log_message.get("id"),
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": dispatch.get("id"),
                },
            )
        STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "sent")

        def append_parent_child_return_message(results: list[dict[str, Any]]) -> dict[str, Any] | None:
            reportable_results = list(results) if agent_mode else [result for result in results if child_result_should_return_to_parent(result)]
            if not agent_mode and dispatch_session_id and any(
                isinstance(result.get("workflowValidation"), dict)
                and result.get("workflowValidation", {}).get("required")
                for result in reportable_results
            ):
                log_server_event(
                    "info",
                    "command-child-return-skipped-origin-gate",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "parentLabel": parent_label,
                        "dispatchSessionId": dispatch_session_id,
                        "resultCount": len(reportable_results),
                        "reason": "origin workflow reports are bundled by gate",
                    },
                )
                return None
            if not agent_mode:
                remaining_results: list[dict[str, Any]] = []
                for result in reportable_results:
                    if queue_origin_workflow_continuation_from_result(
                        project=request.project,
                        file=request.file,
                        parent_id=node_id,
                        parent_label=parent_label,
                        result=result,
                    ):
                        continue
                    remaining_results.append(result)
                reportable_results = remaining_results
            if not reportable_results:
                log_server_event(
                    "info",
                    "command-child-return-skipped-delegated-only",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "parentLabel": parent_label,
                        "dispatchSessionId": dispatch_session_id,
                        "resultCount": len(results),
                    },
                )
                return None
            parent_text = render_child_return_bundle_message(parent_label, reportable_results, dispatch_session_id, agent_mode=agent_mode)
            if not parent_text:
                return None
            parent_message = emit_conversation_event(
                project=request.project,
                file=request.file,
                node_id=node_id,
                conversation_id=parent_conversation_id,
                kind="child_report_returned",
                role="user",
                text=parent_text,
                receiver_label=parent_label,
                source=return_source,
                metadata={"dispatchSessionId": dispatch_session_id},
            )
            for result in reportable_results:
                child_node_id = str(result.get("nodeId") or "").strip()
                child_conversation_id = result.get("conversationId")
                if not child_node_id or child_conversation_id is None:
                    continue
                try:
                    child_log_message = emit_conversation_event(
                        project=request.project,
                        file=request.file,
                        node_id=child_node_id,
                        conversation_id=int(child_conversation_id),
                        kind="child_report_returned",
                        role="system",
                        text=render_child_parent_return_log(parent_label, result, agent_mode=agent_mode),
                        receiver_label=str(result.get("meaning") or nouns["unnamed"]),
                        source=return_source,
                        metadata={
                            "parentId": node_id,
                            "dispatchSessionId": dispatch_session_id,
                            "dispatchId": result.get("dispatchId"),
                        },
                    )
                    log_server_event(
                        "info",
                        "command-child-return-child-tab-log-appended",
                        {
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "parentId": node_id,
                            "childId": child_node_id,
                            "conversationId": int(child_conversation_id),
                            "messageId": child_log_message.get("id"),
                            "dispatchSessionId": dispatch_session_id,
                            "dispatchId": result.get("dispatchId"),
                        },
                    )
                except Exception as exc:
                    log_server_event(
                        "warn",
                        "command-child-return-child-tab-log-failed",
                        {
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "parentId": node_id,
                            "childId": child_node_id,
                            "conversationId": child_conversation_id,
                            "dispatchSessionId": dispatch_session_id,
                            "error": repr(exc),
                        },
                    )
            # 子の報告は親Codexに読ませるため、親の未処理キューへ必ず入れる。
            sender_id = str(reportable_results[0].get("nodeId") or "") if len(reportable_results) == 1 else None
            incoming_message = child_return_incoming_message(
                parent_id=node_id,
                parent_label=parent_label,
                parent_conversation_id=int(parent_conversation_id),
                parent_message_id=int(parent_message["id"]) if parent_message.get("id") is not None else None,
                parent_text=parent_text,
                results=reportable_results,
                continue_after_child_replies=bool(request.continueAfterChildReplies),
                dispatch_session_id=dispatch_session_id,
                agent_mode=agent_mode,
            )
            if parent_delegated_task_id:
                incoming_message["taskId"] = parent_delegated_task_id
                command_children = incoming_message.get("commandChildren") if isinstance(incoming_message.get("commandChildren"), dict) else {}
                incoming_message["commandChildren"] = {
                    **command_children,
                    "delegatedTaskId": parent_delegated_task_id,
                }
            downstream_reports = [] if agent_mode else build_downstream_origin_reports(
                base_chain=request_origin_chain,
                parent_id=node_id,
                parent_label=parent_label,
                results=reportable_results,
                dispatch_session_id=dispatch_session_id,
            )
            queue_source = return_source
            if downstream_reports:
                required_judgement = build_required_origin_judgement(
                    judge_id=node_id,
                    judge_label=parent_label,
                    origin_chain=request_origin_chain,
                    downstream_reports=downstream_reports,
                    report_text=parent_text,
                    dispatch_session_id=dispatch_session_id,
                )
                attach_origin_judgement(incoming_message, required_judgement=required_judgement)
                queue_source = "origin-report-judgement"
                log_server_event(
                    "info",
                    "origin-report-created-from-child-return",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "parentLabel": parent_label,
                        "dispatchSessionId": dispatch_session_id,
                        "originDepth": len(request_origin_chain),
                        "downstreamCount": len(downstream_reports),
                        "parentMessageId": parent_message.get("id"),
                    },
                )
            STORE.queue_pending_codex_message(
                request.project,
                request.file,
                node_id,
                int(parent_conversation_id),
                int(parent_message["id"]),
                source=queue_source,
                sender_id=sender_id,
                sender_label=nouns["child_bundle"],
                payload=incoming_message,
            )
            schedule_pending_codex_drain(
                request.project,
                request.file,
                node_id,
                reason="child-command-return-queued",
            )
            return {
                "text": parent_text,
                "message": parent_message,
                "senderId": sender_id,
                "incomingMessage": incoming_message,
                "queuedParentCodex": True,
            }

        def release_origin_gate_after_child_reply(item: dict[str, Any]) -> bool:
            workflow_validation = item.get("workflowValidation") if isinstance(item.get("workflowValidation"), dict) else {}
            if not workflow_validation.get("required") or not workflow_validation.get("valid", True):
                return False
            if workflow_validation_waits_for_downstream(workflow_validation):
                return False
            if not dispatch_session_id:
                return False
            gate_status = STORE.child_command_gate_status(request.project, request.file, dispatch_session_id)
            log_server_event(
                "info",
                "origin-worker-gate-check",
                {
                    "console": True,
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "workerId": item.get("nodeId"),
                    "workerLabel": item.get("meaning"),
                    "parentId": node_id,
                    "parentLabel": parent_label,
                    "dispatchSessionId": dispatch_session_id,
                    "arrived": gate_status.get("arrived"),
                    "expected": gate_status.get("expected"),
                    "complete": bool(gate_status.get("complete")),
                },
            )
            if not gate_status.get("complete"):
                log_server_event(
                    "info",
                    "origin-worker-gate-held",
                    {
                        "console": True,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "workerId": item.get("nodeId"),
                        "workerLabel": item.get("meaning"),
                        "parentId": node_id,
                        "parentLabel": parent_label,
                        "dispatchSessionId": dispatch_session_id,
                        "arrived": gate_status.get("arrived"),
                        "expected": gate_status.get("expected"),
                    },
                )
                return False
            with ORIGIN_GATE_RELEASED_LOCK:
                if dispatch_session_id in ORIGIN_GATE_RELEASED_KEYS:
                    log_server_event(
                        "info",
                        "origin-worker-gate-release-skipped-duplicate",
                        {
                            "console": True,
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "workerId": item.get("nodeId"),
                            "workerLabel": item.get("meaning"),
                            "parentId": node_id,
                            "parentLabel": parent_label,
                            "dispatchSessionId": dispatch_session_id,
                        },
                    )
                    return False
                ORIGIN_GATE_RELEASED_KEYS.add(dispatch_session_id)
            queue_origin_worker_gate_bundle_completion(
                project=request.project,
                file=request.file,
                parent_id=node_id,
                parent_label=parent_label,
                origin_chain=request_origin_chain,
                dispatch_session_id=dispatch_session_id,
                gate_status=gate_status,
                workflow_validation=workflow_validation,
            )
            return True

        def run_job(index: int, job: dict[str, Any]) -> dict[str, Any]:
            delay_ms = dispatch_interval_ms * index
            if delay_ms:
                time.sleep(delay_ms / 1000)
            log_server_event(
                "trace",
                "command-child-powan-job-start",
                {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "parentId": node_id,
                    "nodeId": job["nodeId"],
                    "index": index,
                    "delayMs": delay_ms,
                    "instruction": job["instruction"],
                },
            )
            try:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_started(request.project, int(job["dispatchId"]))
                log_server_event(
                    "info",
                    "command-child-powan-before-run",
                    {
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "parentMeaning": parent_label,
                        "nodeId": job["nodeId"],
                        "meaning": job["meaning"],
                        "index": index,
                        "delayMs": delay_ms,
                        "renderedTextLength": len(job["text"]),
                        "instructionLength": len(job["instruction"]),
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchId": job.get("dispatchId"),
                        "dispatchIntervalMs": dispatch_interval_ms,
                        "originDepth": len(normalize_origin_chain(job.get("originChain"))),
                    },
                )
                child_origin_chain = normalize_origin_chain(job.get("originChain"))
                child_incoming_message = build_incoming_message_payload(
                    source=route_source,
                    text=job["text"],
                    sender_node_id=node_id,
                    sender_label=parent_label,
                    receiver_node_id=job["nodeId"],
                    receiver_label=job["meaning"],
                    conversation_id=int(job.get("conversationId") or 0),
                    user_message_id=int((job.get("userMessage") or {}).get("id")) if isinstance(job.get("userMessage"), dict) and (job.get("userMessage") or {}).get("id") is not None else None,
                    command_children_context={
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchId": job.get("dispatchId"),
                    },
                    agent_mode=agent_mode,
                )
                has_origin_workflow = isinstance(job.get("originWorkflow"), dict)
                child_incoming_message["originChain"] = child_origin_chain
                child_incoming_message["originRoute"] = {
                    "kind": "parent_command",
                    "originChain": child_origin_chain,
                    "reportBackOnComplete": has_origin_workflow,
                }
                if has_origin_workflow:
                    workflow_payload_for_child = {
                        **job["originWorkflow"],
                        "originChain": child_origin_chain,
                    }
                    workflow_stage = str(workflow_payload_for_child.get("stage") or "")
                    workflow_objective = str(workflow_payload_for_child.get("objective") or "")
                    workflow_phase_index = workflow_payload_for_child.get("phaseIndex")
                    try:
                        workflow_phase_index_value = int(workflow_phase_index) if workflow_phase_index not in (None, "") else None
                    except (TypeError, ValueError):
                        workflow_phase_index_value = None
                    child_incoming_message["source"] = "origin-workflow"
                    child_incoming_message["body"] = origin_workflow_task_body(
                        stage=workflow_stage,
                        objective=workflow_objective,
                        instruction=job["instruction"],
                        phase=workflow_payload_for_child.get("phase") if isinstance(workflow_payload_for_child.get("phase"), dict) else {},
                        phase_index=workflow_phase_index_value,
                        phase_count=len(workflow_payload_for_child.get("phases")) if isinstance(workflow_payload_for_child.get("phases"), list) else None,
                    )
                    child_incoming_message["allowedAction"] = f"origin_workflow_{workflow_stage.replace('-', '_')}"
                    child_incoming_message["commandGroup"] = child_incoming_message.pop("commandChildren", {})
                    child_incoming_message["origin"] = {
                        "workflowId": str(workflow_payload_for_child.get("workflowId") or ""),
                        "route": child_origin_chain,
                        "reportBackOnComplete": True,
                    }
                    child_incoming_message["originWorkflow"] = {
                        **workflow_payload_for_child,
                    }
                result = run_powan_codex_message(
                    job["nodeId"],
                    project=request.project,
                    file=request.file,
                    text=job["text"],
                    include_meaning_tree=bool(request.includeMeaningTree),
                    attachments=[],
                    source=route_source,
                    sender_node_id=node_id,
                    pre_appended_user_message=job.get("userMessage") if isinstance(job.get("userMessage"), dict) else None,
                    incoming_message=child_incoming_message,
                )
                delegated = bool(result.get("earlyCompleted")) and str(result.get("earlyCompleteReason") or "") == "command_children_accepted"
                if delegated:
                    run_status = "delegated"
                else:
                    run_status = "cancelled" if result.get("cancelled") else "completed"
                item = {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": run_status,
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": result.get("conversationId"),
                    "userMessage": result.get("userMessage"),
                    "assistantMessage": result.get("assistantMessage"),
                    "agentRun": result.get("agentRun"),
                    "originChain": child_origin_chain,
                    "earlyCompleted": bool(result.get("earlyCompleted")),
                    "earlyCompleteReason": str(result.get("earlyCompleteReason") or ""),
                    "workflowValidation": result.get("workflowValidation") if isinstance(result.get("workflowValidation"), dict) else {},
                }
                if job.get("dispatchId") is not None:
                    assistant_message = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else None
                    agent_run = result.get("agentRun") if isinstance(result.get("agentRun"), dict) else None
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        run_status,
                        int(assistant_message["id"]) if assistant_message and assistant_message.get("id") is not None else None,
                        int(agent_run["id"]) if agent_run and agent_run.get("id") is not None else None,
                        workflow_validation=item["workflowValidation"] if isinstance(item.get("workflowValidation"), dict) else {},
                    )
                item["originGateReleased"] = release_origin_gate_after_child_reply(item)
                item["parentReturnText"] = render_child_return_message(parent_label, item, agent_mode=agent_mode)
                log_server_event(
                    "trace",
                    "command-child-powan-job-complete",
                    {
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "nodeId": job["nodeId"],
                        "index": index,
                        "status": run_status,
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchId": job.get("dispatchId"),
                    },
                )
                return item
            except HTTPException as exc:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        "failed",
                        error_text=str(exc.detail),
                        workflow_validation=failed_origin_workflow_validation(job.get("originWorkflow"), exc.detail),
                    )
                failure = {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": "failed",
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": job.get("conversationId"),
                    "userMessage": job.get("userMessage"),
                    "error": exc.detail,
                    "httpStatus": exc.status_code,
                    "workflowValidation": failed_origin_workflow_validation(job.get("originWorkflow"), exc.detail),
                }
                failure["parentReturnText"] = render_child_return_message(parent_label, failure, agent_mode=agent_mode)
                log_server_event(
                    "error",
                    "command-child-powan-failed",
                    {
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "nodeId": job["nodeId"],
                        "instruction": job["instruction"],
                        "renderedText": job["text"],
                        "error": exc.detail,
                    },
                )
                return failure
            except Exception as exc:
                if job.get("dispatchId") is not None:
                    STORE.mark_child_command_dispatch_replied(
                        request.project,
                        int(job["dispatchId"]),
                        "failed",
                        error_text=repr(exc),
                        workflow_validation=failed_origin_workflow_validation(job.get("originWorkflow"), repr(exc)),
                    )
                failure = {
                    "nodeId": job["nodeId"],
                    "meaning": job["meaning"],
                    "instruction": job["instruction"],
                    "renderedText": job["text"],
                    "status": "failed",
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchId": job.get("dispatchId"),
                    "conversationId": job.get("conversationId"),
                    "userMessage": job.get("userMessage"),
                    "error": repr(exc),
                    "httpStatus": 500,
                    "workflowValidation": failed_origin_workflow_validation(job.get("originWorkflow"), repr(exc)),
                }
                failure["parentReturnText"] = render_child_return_message(parent_label, failure, agent_mode=agent_mode)
                log_server_event(
                    "error",
                    "command-child-powan-failed",
                    {
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "parentId": node_id,
                        "nodeId": job["nodeId"],
                        "instruction": job["instruction"],
                        "renderedText": job["text"],
                        "error": repr(exc),
                    },
                )
                return failure

        def run_batch_detached() -> None:
            results: list[dict[str, Any]] = []
            try:
                ordered_results: list[dict[str, Any] | None] = [None] * len(jobs)
                with ThreadPoolExecutor(max_workers=worker_count) as executor:
                    futures = {
                        executor.submit(run_job, index, job): index
                        for index, job in enumerate(jobs)
                    }
                    for future in as_completed(futures):
                        index = futures[future]
                        ordered_results[index] = future.result()
                results = [result for result in ordered_results if result is not None]

                for result in results:
                    result.pop("httpStatus", None)

                failed_count = sum(1 for result in results if result.get("status") in {"failed", "cancelled"})
                delegated_count = sum(1 for result in results if result.get("status") == "delegated")
                if failed_count:
                    session_status = "failed"
                elif delegated_count:
                    session_status = "delegated"
                else:
                    session_status = "completed"
                response = {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "parent": {"id": node_id, "meaning": powan_label(parent)},
                    "detached": True,
                    "dispatchSessionId": dispatch_session_id,
                    "dispatchIntervalMs": dispatch_interval_ms,
                    "continueAfterChildReplies": bool(request.continueAfterChildReplies),
                    "results": results,
                }
                complete_label = "一括命令委譲" if session_status == "delegated" else "一括命令完了"
                complete_message = f"{parent_label} -> {nouns['child']} {len(results)}件 / {complete_label}"
                log_server_event(
                    "info",
                    "command-child-powans-complete",
                    {
                        "console": True,
                        "message": complete_message,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "nodeId": node_id,
                        "meaning": parent_label,
                        "count": len(results),
                        "failed": failed_count,
                        "delegated": delegated_count,
                        "sessionStatus": session_status,
                        "instructionMetadata": log_content_descriptor(request.instruction),
                        "request": request_payload,
                        "response": response,
                    },
                )
                STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, session_status)
                remember_powan_batch_work_event(
                    status=session_status,
                    message=complete_message,
                    project=request.project,
                    file=request.file,
                    source=route_source,
                    sender_id=node_id,
                    sender_label=parent_label,
                    receiver_label=f"{nouns['child']} {len(results)}件",
                    count=len(results),
                    instruction=request.instruction,
                    extra={
                        "detached": True,
                        "failed": failed_count,
                        "delegated": delegated_count,
                        "dispatchSessionId": dispatch_session_id,
                        "dispatchIntervalMs": dispatch_interval_ms,
                        "continueAfterChildReplies": bool(request.continueAfterChildReplies),
                    },
                )
                with COMMAND_CHILDREN_ACTIVE_LOCK:
                    for active_key in active_keys:
                        COMMAND_CHILDREN_ACTIVE_KEYS.discard(active_key)
                parent_return = append_parent_child_return_message(results)
                if parent_return:
                    log_server_event(
                        "info",
                        "command-child-powans-parent-followup-queued",
                        {
                            "console": True,
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "parentId": node_id,
                            "parentMeaning": parent_label,
                            "parentConversationId": parent_conversation_id,
                            "dispatchSessionId": dispatch_session_id,
                            "parentMessageId": (parent_return.get("message") or {}).get("id") if isinstance(parent_return, dict) else None,
                        },
                    )
                else:
                    log_server_event(
                        "info",
                        "command-child-powans-parent-followup-skipped",
                        {
                            "console": True,
                            "project": STORE.safe_project_name(request.project),
                            "file": STORE.safe_powan_name(request.file),
                            "parentId": node_id,
                            "parentMeaning": parent_label,
                            "parentConversationId": parent_conversation_id,
                            "dispatchSessionId": dispatch_session_id,
                            "reason": "delegated-only",
                        },
                    )
            except Exception as exc:
                STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
                if parent_delegated_task_id:
                    task = TASK_LEDGER.get_task(parent_delegated_task_id)
                    if task and task.get("status") in {"queued", "running", "stalled"}:
                        TASK_LEDGER.update_status(
                            parent_delegated_task_id,
                            "failed",
                            error_text=repr(exc),
                            event_type="child_batch_failed",
                        )
                failed_message = f"{parent_label} -> {nouns['child']} {job_count or ''}件 / 一括命令失敗" if job_count else f"{parent_label} -> {nouns['child']} / 一括命令失敗"
                log_server_event(
                    "error",
                    "command-child-powans-failed",
                    {
                        "console": True,
                        "message": failed_message,
                        "project": STORE.safe_project_name(request.project),
                        "file": STORE.safe_powan_name(request.file),
                        "nodeId": node_id,
                        "meaning": parent_label,
                        "error": repr(exc),
                    },
                )
                remember_powan_batch_work_event(
                    status="failed",
                    message=failed_message,
                    project=request.project,
                    file=request.file,
                    source=route_source,
                    sender_id=node_id,
                    sender_label=parent_label,
                    receiver_label=f"{nouns['child']} {job_count}件" if job_count else nouns["child"],
                    count=job_count,
                    instruction=request.instruction,
                    extra={"detached": True, "error": repr(exc)},
                )
            finally:
                with COMMAND_CHILDREN_ACTIVE_LOCK:
                    for active_key in active_keys:
                        COMMAND_CHILDREN_ACTIVE_KEYS.discard(active_key)

        accepted_results = [
            {
                "nodeId": job["nodeId"],
                "meaning": job["meaning"],
                "instruction": job["instruction"],
                "renderedText": job["text"],
                "dispatchSessionId": dispatch_session_id,
                "dispatchId": job.get("dispatchId"),
                "conversationId": job.get("conversationId"),
                "userMessage": job.get("userMessage"),
                "status": "accepted",
            }
            for job in jobs
        ] + skipped_results
        accepted_response = {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "parent": {"id": node_id, "meaning": powan_label(parent)},
            "detached": True,
            "dispatchSessionId": dispatch_session_id,
            "dispatchIntervalMs": dispatch_interval_ms,
            "continueAfterChildReplies": bool(request.continueAfterChildReplies),
            "delegatedTaskId": parent_delegated_task_id,
            "results": accepted_results,
            "skippedCount": len(skipped_results),
        }
        log_server_event(
            "info",
            "command-child-powans-accepted",
            {
                "console": True,
                "message": f"{parent_label} -> {nouns['child']} {len(jobs)}件 / 一括命令受付完了",
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": parent_label,
                "count": len(jobs),
                "skippedCount": len(skipped_results),
                "detached": True,
                "dispatchSessionId": dispatch_session_id,
                "dispatchIntervalMs": dispatch_interval_ms,
                "continueAfterChildReplies": bool(request.continueAfterChildReplies),
                "request": request_payload,
                "response": accepted_response,
            },
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="accepted",
            request_payload=request_payload,
            response_payload=accepted_response,
        )
        release_active_key_in_finally = False
        threading.Thread(
            target=run_batch_detached,
            name=f"abc-{route_source}-{node_id}",
            daemon=True,
        ).start()
        return accepted_response
    except HTTPException as exc:
        if dispatch_session_id:
            STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
        failed_message = f"{parent_label} -> {nouns['child']} {job_count or ''}件 / 一括命令失敗" if job_count else f"{parent_label} -> {nouns['child']} / 一括命令失敗"
        log_server_event(
            "error",
            "command-child-powans-failed",
            {
                "console": True,
                "message": failed_message,
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": parent_label,
                "error": str(exc.detail),
            },
        )
        remember_powan_batch_work_event(
            status="failed",
            message=failed_message,
            project=request.project,
            file=request.file,
            source=route_source,
            sender_id=node_id,
            sender_label=parent_label,
            receiver_label=f"{nouns['child']} {job_count}件" if job_count else nouns["child"],
            count=job_count,
            instruction=request.instruction,
            extra={"error": str(exc.detail)},
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=str(exc.detail),
        )
        raise
    except Exception as exc:
        if dispatch_session_id:
            STORE.update_child_command_session_status(request.project, request.file, dispatch_session_id, "failed")
        failed_message = f"{parent_label} -> {nouns['child']} {job_count or ''}件 / 一括命令失敗" if job_count else f"{parent_label} -> {nouns['child']} / 一括命令失敗"
        log_server_event(
            "error",
            "command-child-powans-failed",
            {
                "console": True,
                "message": failed_message,
                "project": STORE.safe_project_name(request.project),
                "file": STORE.safe_powan_name(request.file),
                "nodeId": node_id,
                "meaning": parent_label,
                "error": repr(exc),
            },
        )
        remember_powan_batch_work_event(
            status="failed",
            message=failed_message,
            project=request.project,
            file=request.file,
            source=route_source,
            sender_id=node_id,
            sender_label=parent_label,
            receiver_label=f"{nouns['child']} {job_count}件" if job_count else nouns["child"],
            count=job_count,
            instruction=request.instruction,
            extra={"error": repr(exc)},
        )
        record_api_action_safely(
            project=request.project,
            file=request.file,
            node_id=node_id,
            action=route_source,
            status="failed",
            request_payload=request_payload,
            response_payload={},
            error_text=repr(exc),
        )
        raise
    finally:
        if release_active_key_in_finally:
            with COMMAND_CHILDREN_ACTIVE_LOCK:
                for active_key in active_keys:
                    COMMAND_CHILDREN_ACTIVE_KEYS.discard(active_key)


@app.post("/api/conversations/{node_id}/codex/cancel")
def cancel_powan_codex(
    node_id: str,
    project: str,
    file: str = DEFAULT_FILE,
) -> dict[str, Any]:
    ensure_powan_exists(project, file, node_id)
    result = CODEX_BRIDGE.cancel(
        project=STORE.safe_project_name(project),
        document_name=STORE.safe_powan_name(file),
        node_id=node_id,
    )
    log_server_event(
        "info",
        "codex-exec-cancel-api",
        {
            "project": STORE.safe_project_name(project),
            "file": STORE.safe_powan_name(file),
            "nodeId": node_id,
            **result,
        },
    )
    return result


def management_model_fields_set(model: BaseModel) -> set[str]:
    fields = getattr(model, "model_fields_set", None)
    if fields is None:
        fields = getattr(model, "__fields_set__", set())
    return {str(field) for field in fields}


def management_optional_reasoning_effort(value: Any) -> str:
    clean = str(value or "").strip().lower()
    if not clean:
        return ""
    normalized = CODEX_REASONING_EFFORT_ALIASES.get(clean, clean)
    if normalized not in CODEX_REASONING_EFFORTS:
        raise HTTPException(status_code=400, detail="reasoningEffort is invalid")
    return normalized


def management_agent_document(project: str, file: str) -> dict[str, Any]:
    document = STORE.load_document(project, file)
    if not document_is_agent_mode(document):
        raise HTTPException(status_code=409, detail="Management API requires an agent-mode document")
    return document


def management_agent_payload(
    node: dict[str, Any],
    *,
    children_by_parent: dict[str, list[str]],
    active_conversations: dict[str, dict[str, Any]],
    runs_by_node: dict[str, dict[str, Any]],
    workflow_by_node: dict[str, dict[str, Any]],
    settings: dict[str, Any],
) -> dict[str, Any]:
    node_id = str(node.get("id") or "")
    configured_model = normalize_codex_model(node.get("model"))
    configured_effort = management_optional_reasoning_effort(node.get("reasoningEffort"))
    permissions = normalize_agent_permissions(node.get("permissions"))
    configured_sandbox = str(permissions.get("sandbox") or "")
    active_run = runs_by_node.get(node_id)
    return {
        "id": node_id,
        "mode": "normal",
        "title": str(node.get("title") or ""),
        "body": str(node.get("body") or ""),
        "role": normalize_agent_role(node.get("role")),
        "powanKind": str(node.get("powanKind") or "nerve"),
        "parentId": str(node.get("parent") or "") or None,
        "childIds": list(children_by_parent.get(node_id, [])),
        "model": configured_model,
        "effectiveModel": configured_model or normalize_codex_model(settings.get("codexModel")),
        "reasoningEffort": configured_effort,
        "effectiveReasoningEffort": configured_effort or normalize_codex_reasoning_effort(settings.get("codexReasoningEffort")),
        "permissions": permissions,
        "effectiveSandbox": configured_sandbox or normalize_codex_sandbox(settings.get("codexSandbox")),
        "forkSource": dict(node.get("forkSource") or {}) if isinstance(node.get("forkSource"), dict) else None,
        "currentConversation": active_conversations.get(node_id),
        "activeRun": active_run,
        "workflowState": workflow_by_node.get(node_id),
        "status": "running" if active_run else "idle",
    }


def management_agents_response(project: str, file: str) -> dict[str, Any]:
    document = management_agent_document(project, file)
    nodes = document_nodes(document)
    by_id = {str(node.get("id") or ""): node for node in nodes if str(node.get("id") or "")}
    children_by_parent: dict[str, list[str]] = {}
    root_ids: list[str] = []
    for node in nodes:
        node_id = str(node.get("id") or "")
        parent_id = str(node.get("parent") or "")
        if not node_id:
            continue
        if parent_id and parent_id in by_id:
            children_by_parent.setdefault(parent_id, []).append(node_id)
        else:
            root_ids.append(node_id)
    active_conversations = STORE.list_active_conversations(project, file)
    active_runs = actual_active_agent_runs(project, file)
    runs_by_node = {str(run.get("powanId") or ""): run for run in active_runs}
    workflow_states = TASK_LEDGER.list_agent_states(
        STORE.safe_project_name(project),
        STORE.safe_powan_name(file),
    )
    workflow_by_node = {str(state.get("powanId") or ""): state for state in workflow_states}
    settings = load_app_settings()
    agents = [
        management_agent_payload(
            node,
            children_by_parent=children_by_parent,
            active_conversations=active_conversations,
            runs_by_node=runs_by_node,
            workflow_by_node=workflow_by_node,
            settings=settings,
        )
        for node in nodes
    ]
    agent_by_id = {agent["id"]: agent for agent in agents}

    def tree_node(agent_id: str, path: set[str] | None = None) -> dict[str, Any]:
        seen = set(path or set())
        if agent_id in seen:
            return {**agent_by_id[agent_id], "children": [], "cycle": True}
        seen.add(agent_id)
        return {
            **agent_by_id[agent_id],
            "children": [tree_node(child_id, seen) for child_id in children_by_parent.get(agent_id, []) if child_id in agent_by_id],
        }

    return {
        "apiVersion": "management.v1",
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "mode": "agent",
        "count": len(agents),
        "rootIds": root_ids,
        "agents": agents,
        "tree": [tree_node(root_id) for root_id in root_ids if root_id in agent_by_id],
    }


@app.post("/api/canvas-tabs/register", tags=["canvas-tabs"])
def register_canvas_tab(request: CanvasTabRegisterRequest) -> dict[str, Any]:
    try:
        return CANVAS_TABS.register(
            tab_id=request.tabId,
            project=STORE.safe_project_name(request.project),
            file=STORE.safe_powan_name(request.file),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/canvas-tabs/{tab_id}/commands", tags=["canvas-tabs"])
def poll_canvas_tab_commands(
    tab_id: str,
    after: int = 0,
    project: str = "",
    file: str = DEFAULT_FILE,
) -> dict[str, Any]:
    return CANVAS_TABS.poll(
        tab_id=tab_id,
        after_sequence=max(0, int(after or 0)),
        project=STORE.safe_project_name(project) if str(project or "").strip() else "",
        file=STORE.safe_powan_name(file),
    )


@app.post("/api/canvas-tabs/{tab_id}/close", tags=["canvas-tabs"])
def close_canvas_tab(tab_id: str) -> dict[str, Any]:
    return {"status": "closed", "tabId": tab_id, "removed": CANVAS_TABS.unregister(tab_id)}


@app.post("/api/canvas-tabs/open", tags=["canvas-tabs"])
def request_canvas_tab_open(request: CanvasTabOpenRequest) -> dict[str, Any]:
    try:
        return CANVAS_TABS.request_open(
            project=STORE.safe_project_name(request.project),
            file=STORE.safe_powan_name(request.file),
            node_id=str(request.nodeId or "").strip(),
            conversation_id=request.conversationId,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get(MANAGEMENT_API_PREFIX, tags=["management"])
def management_api_entry() -> dict[str, Any]:
    return {
        "name": "ABC Canvas Management API",
        "apiVersion": "management.v1",
        "agentMode": "normal",
        "endpoints": {
            "agents": f"GET|POST {MANAGEMENT_API_PREFIX}/agents",
            "agent": f"PATCH {MANAGEMENT_API_PREFIX}/agents/{{agent_id}}",
            "deleteAgent": f"DELETE {MANAGEMENT_API_PREFIX}/agents/{{agent_id}}",
            "messages": f"POST {MANAGEMENT_API_PREFIX}/agents/{{agent_id}}/messages",
            "fork": f"POST {MANAGEMENT_API_PREFIX}/agents/{{parent_id}}/fork",
            "forkBatch": f"POST {MANAGEMENT_API_PREFIX}/agents/fork-batch",
            "forkChildBatch": f"POST {MANAGEMENT_API_PREFIX}/agents/{{parent_id}}/fork-batch",
            "forkRootBatch": f"POST {MANAGEMENT_API_PREFIX}/agents/fork-root-batch",
            "forkBatchStatus": f"GET {MANAGEMENT_API_PREFIX}/fork-batches/{{batch_id}}",
            "forkRoot": f"POST {MANAGEMENT_API_PREFIX}/agents/fork-root",
            "createForkedProject": f"POST {MANAGEMENT_API_PREFIX}/projects/fork-root",
            "arrangeWorld": f"POST {MANAGEMENT_API_PREFIX}/worlds/arrange",
            "canvasTabOpen": "POST /api/canvas-tabs/open",
            "canvasTabRegister": "POST /api/canvas-tabs/register",
            "sessions": f"POST {MANAGEMENT_API_PREFIX}/agents/{{agent_id}}/sessions",
            "runs": f"GET {MANAGEMENT_API_PREFIX}/runs",
            "cancelRun": f"POST {MANAGEMENT_API_PREFIX}/runs/{{run_id}}/cancel",
            "reconcileRun": f"POST {MANAGEMENT_API_PREFIX}/runs/{{run_id}}/reconcile",
            "events": f"GET {MANAGEMENT_API_PREFIX}/events",
            "resolveRules": f"POST {MANAGEMENT_API_PREFIX}/rules/resolve",
            "taskRuleset": f"GET|POST {MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/ruleset",
            "taskRuleEvidence": f"POST {MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/ruleset/evidence",
            "discordBindings": f"GET|POST {MANAGEMENT_API_PREFIX}/discord/bindings",
        },
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/agents", tags=["management"])
def management_list_agents(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    return management_agents_response(project, file)


@app.post(f"{MANAGEMENT_API_PREFIX}/agents", tags=["management"])
def management_create_agents(request: ManagementCreateAgentsRequest) -> dict[str, Any]:
    if not request.agents:
        raise HTTPException(status_code=400, detail="agents is required")
    if len(request.agents) > 50:
        raise HTTPException(status_code=400, detail="At most 50 agents can be created at once")
    with AI_WRITE_LOCK:
        workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
        explorer = workspace.explorer(request.project, request.file)
        if not document_is_agent_mode(explorer.doc):
            raise HTTPException(status_code=409, detail="Management API requires an agent-mode document")
        created: list[dict[str, Any]] = []
        affected_parent_ids: list[str | None] = []
        for index, spec in enumerate(request.agents, start=1):
            if not str(spec.title or spec.body or "").strip():
                raise HTTPException(status_code=400, detail=f"agents[{index - 1}] requires title or body")
            parent_id = str(spec.parentId or request.parentId or "").strip() or None
            if parent_id:
                explorer.node(parent_id)
            create_request = CreatePowanRequest(
                project=request.project,
                file=request.file,
                title=str(spec.title or "").strip(),
                body=str(spec.body or "").strip(),
                role=str(spec.role or "").strip(),
                powanKind=str(spec.powanKind or "nerve"),
                codeLanguage=str(spec.codeLanguage or "").strip() or None,
                code=str(spec.code or ""),
                designMarkdown=str(spec.designMarkdown or ""),
            )
            node = explorer.create_node(create_request, parent_id=parent_id, arrange_after=False, save_after=False)
            model = normalize_codex_model(spec.model)
            effort = management_optional_reasoning_effort(spec.reasoningEffort)
            if model:
                node["model"] = model
            if effort:
                node["reasoningEffort"] = effort
            node["permissions"] = normalize_agent_permissions(spec.permissions, strict=True)
            created.append(node)
            affected_parent_ids.append(parent_id)
        explorer.normalize_children()
        auto_arrange = auto_arrange_agent_groups(
            explorer,
            affected_parent_ids,
            source="management-create-agents",
        )
        explorer.save(
            "management-create-agents",
            {"createdIds": [node["id"] for node in created], "autoArrange": auto_arrange},
        )
        sync_codex_workspace(request.project)
    response = management_agents_response(request.project, request.file)
    created_ids = {str(node.get("id") or "") for node in created}
    response["created"] = [agent for agent in response["agents"] if agent["id"] in created_ids]
    response["createdCount"] = len(response["created"])
    response["autoArrange"] = auto_arrange
    response["arrangedCount"] = auto_arrange["arrangedCount"]
    return response


@app.patch(f"{MANAGEMENT_API_PREFIX}/agents/{{agent_id}}", tags=["management"])
def management_patch_agent(agent_id: str, request: ManagementAgentPatch) -> dict[str, Any]:
    fields = management_model_fields_set(request)
    with AI_WRITE_LOCK:
        workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
        explorer = workspace.explorer(request.project, request.file)
        if not document_is_agent_mode(explorer.doc):
            raise HTTPException(status_code=409, detail="Management API requires an agent-mode document")
        node = explorer.node(agent_id)
        for field in ("title", "body", "code", "codeLanguage", "designMarkdown"):
            if field in fields:
                node[field] = str(getattr(request, field) or "")
        if "role" in fields:
            role = normalize_agent_role(request.role)
            if role:
                node["role"] = role
            else:
                node.pop("role", None)
        if "powanKind" in fields:
            node["powanKind"] = normalize_powan_kind(request.powanKind)
        if "parentId" in fields:
            parent_id = str(request.parentId or "").strip() or None
            if parent_id == agent_id or (parent_id and explorer.is_descendant(parent_id, agent_id)):
                raise HTTPException(status_code=400, detail="Cannot move an agent into itself or its descendant")
            if parent_id:
                explorer.node(parent_id)
            node["parent"] = parent_id
        if "model" in fields:
            model = normalize_codex_model(request.model)
            if model:
                node["model"] = model
            else:
                node.pop("model", None)
        if "reasoningEffort" in fields:
            effort = management_optional_reasoning_effort(request.reasoningEffort)
            if effort:
                node["reasoningEffort"] = effort
            else:
                node.pop("reasoningEffort", None)
        if "permissions" in fields:
            merged_permissions = {
                **normalize_agent_permissions(node.get("permissions")),
                **(request.permissions or {}),
            }
            node["permissions"] = normalize_agent_permissions(merged_permissions, strict=True)
        explorer.normalize_children()
        explorer.save("management-update-agent", {"nodeId": agent_id, "fields": sorted(fields)})
        sync_codex_workspace(request.project)
    response = management_agents_response(request.project, request.file)
    agent = next((item for item in response["agents"] if item["id"] == agent_id), None)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return {"apiVersion": "management.v1", "project": response["project"], "file": response["file"], "agent": agent}


@app.delete(f"{MANAGEMENT_API_PREFIX}/agents/{{agent_id}}", tags=["management"])
def management_delete_agent(agent_id: str, request: ManagementDeleteAgentRequest) -> dict[str, Any]:
    with AI_WRITE_LOCK:
        document = management_agent_document(request.project, request.file)
        all_nodes = document_all_node_by_id(document)
        target = all_nodes.get(agent_id)
        if target is None or bool(target.get("archived")):
            raise HTTPException(status_code=404, detail="Agent not found")
        descendants = active_descendant_ids(document, {agent_id})
        if descendants and not request.deleteDescendants:
            raise HTTPException(status_code=409, detail="Agent has descendants; set deleteDescendants=true")
        archive_ids = {agent_id}
        if request.deleteDescendants:
            archive_ids.update(descendants)
        running = [
            run
            for run in actual_active_agent_runs(request.project, request.file)
            if str(run.get("powanId") or "") in archive_ids
        ]
        if running:
            raise HTTPException(status_code=409, detail="Cannot delete an agent while it or its descendants are running")
        reason = str(request.reason or "management api deleted agent").strip()
        pending_cancelled = cancel_pending_codex_messages_for_nodes(
            request.project,
            request.file,
            archive_ids,
            reason,
        )
        cancelled_dispatches = STORE.cancel_child_command_dispatches_for_children(
            request.project,
            STORE.safe_powan_name(request.file),
            archive_ids,
            reason,
        )
        archived_at = datetime.now().isoformat(timespec="milliseconds")
        for archive_id in archive_ids:
            node = all_nodes.get(archive_id)
            if node is None:
                continue
            node["archived"] = True
            node["archivedAt"] = archived_at
            node["archivedParent"] = node.get("parent")
        for node in all_nodes.values():
            children = node.get("children")
            if isinstance(children, list):
                node["children"] = [str(child_id) for child_id in children if str(child_id) not in archive_ids]
        STORE.save_document(request.project, request.file, document, write_export=True)
        workspace_root = sync_codex_workspace(request.project)
    remaining = management_agents_response(request.project, request.file)
    response = {
        "apiVersion": "management.v1",
        "status": "deleted",
        "project": remaining["project"],
        "file": remaining["file"],
        "agentId": agent_id,
        "archivedIds": sorted(archive_ids),
        "deletedDescendantCount": len(archive_ids - {agent_id}),
        "remainingCount": remaining["count"],
        "rootIds": remaining["rootIds"],
        "pendingCancelled": pending_cancelled,
        "dispatchesCancelled": len(cancelled_dispatches),
        "workspaceRoot": str(workspace_root),
    }
    log_server_event(
        "info",
        "management-agent-deleted",
        {
            "console": True,
            "project": response["project"],
            "file": response["file"],
            "agentId": agent_id,
            "archivedIds": response["archivedIds"],
            "remainingCount": response["remainingCount"],
            "reason": reason,
        },
    )
    record_api_action_safely(
        project=request.project,
        file=request.file,
        node_id=agent_id,
        action="management-delete-agent",
        status="completed",
        request_payload=base_model_payload(request),
        response_payload=response,
    )
    return response


@app.get("/api/conversation-events")
def stream_conversation_events(project: str, file: str = DEFAULT_FILE) -> Response:
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
        if len(LEGACY_CONVERSATION_EVENT_SUBSCRIBERS) >= LEGACY_CONVERSATION_EVENT_STREAM_LIMIT:
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return conversation_event_stream_response(safe_project=safe_project, safe_file=safe_file, legacy=True)


@app.get("/api/conversation-events/all")
def stream_all_conversation_events() -> StreamingResponse:
    return conversation_event_stream_response()


def management_run_message(
    agent_id: str,
    request: ManagementAgentMessageRequest,
    *,
    delegated_task_id: str | None = None,
) -> dict[str, Any]:
    document = management_agent_document(request.project, request.file)
    agent = document_node(document, agent_id)
    agent_label = mode_node_label(agent, agent_mode=True)
    conversation_id = (
        int(request.conversationId)
        if request.conversationId is not None
        else STORE.active_conversation_id(request.project, request.file, agent_id)
    )
    incoming_message = build_incoming_message_payload(
        source="management-api",
        text=request.text,
        sender_node_id=None,
        sender_label=str(request.issuerLabel or "Codex管理API").strip() or "Codex管理API",
        receiver_node_id=agent_id,
        receiver_label=agent_label,
        conversation_id=conversation_id,
        user_message_id=None,
        agent_mode=True,
    )
    incoming_message["mode"] = "normal"
    incoming_message["source"] = "management-api"
    if delegated_task_id:
        incoming_message["taskId"] = delegated_task_id
    incoming_message["systemInstruction"] = "これはABC Canvas管理APIから通常エージェントへの入力です。"
    return run_powan_codex_message(
        agent_id,
        project=request.project,
        file=request.file,
        text=request.text,
        include_meaning_tree=bool(request.includeMeaningTree),
        include_direct_child_code=bool(request.includeDirectChildCode),
        attachments=request.attachments,
        source="management-api",
        sender_label_override=str(request.issuerLabel or "Codex管理API").strip() or "Codex管理API",
        incoming_message=incoming_message,
        conversation_id=conversation_id,
        delegated_task_id=delegated_task_id,
    )


def publish_management_conversation_open(agent_id: str, request: ManagementAgentMessageRequest) -> int:
    conversation_id = (
        int(request.conversationId)
        if request.conversationId is not None
        else STORE.active_conversation_id(request.project, request.file, agent_id)
    )
    publish_conversation_message(
        {
            "project": STORE.safe_project_name(request.project),
            "file": STORE.safe_powan_name(request.file),
            "nodeId": agent_id,
            "conversationId": conversation_id,
            "source": "management-api",
            "uiAction": "open-conversation",
        }
    )
    return conversation_id


def clean_work_directive_mode(value: str) -> str:
    mode = str(value or "shadow").strip().lower() or "shadow"
    if mode not in {"shadow", "required"}:
        raise HTTPException(status_code=400, detail=f"Invalid work directive mode: {mode}")
    return mode


def management_register_work_directive(
    task: dict[str, Any],
    request: ManagementAgentMessageRequest,
    *,
    agent_id: str,
    agent_label: str,
    parent_task_id: str | None,
) -> dict[str, Any] | None:
    if not bool(request.registerWorkDirective):
        return None
    mode = clean_work_directive_mode(request.workDirectiveMode)
    result = WORK_DIRECTIVES.register_task(
        task,
        instruction=str(request.text or ""),
        agent_id=agent_id,
        agent_name=agent_label,
        issuer_label=str(request.issuerLabel or "Codex管理API").strip() or "Codex管理API",
        issuer_thread_id=str(request.issuerThreadId or "").strip(),
        parent_task_id=str(parent_task_id or ""),
        work_type=str(request.workType or request.changeType or "").strip() or "other",
        completion_condition=str(request.completionCondition or "").strip(),
        target_paths=list(request.targetPaths or []),
        mode=mode,
    )
    if not result.get("ok"):
        TASK_LEDGER._log(
            "error",
            "work-directive-registration-failed",
            {"taskId": task.get("taskId"), "mode": mode, "error": result.get("error")},
        )
        if mode == "required":
            TASK_LEDGER.update_status(
                task["taskId"],
                "failed",
                error_text=str(result.get("error") or "work directive registration failed"),
                event_type="work_directive_registration_failed",
            )
            raise HTTPException(status_code=409, detail=f"work directive registration failed: {result.get('error')}")
    return result


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/{{agent_id}}/messages", tags=["management"])
def management_message_agent(agent_id: str, request: ManagementAgentMessageRequest) -> dict[str, Any]:
    document = management_agent_document(request.project, request.file)
    ensure_powan_exists(request.project, request.file, agent_id)
    agent = document_node(document, agent_id)
    agent_label = mode_node_label(agent, agent_mode=True)
    conversation_id = (
        int(request.conversationId)
        if request.conversationId is not None
        else STORE.active_conversation_id(request.project, request.file, agent_id)
    )
    parent_task_id = str(request.parentTaskId or "").strip() or None
    if parent_task_id:
        parent_task = TASK_LEDGER.get_task(parent_task_id)
        if parent_task is None:
            raise HTTPException(status_code=404, detail="Parent task not found")
        if (
            parent_task.get("project") != STORE.safe_project_name(request.project)
            or parent_task.get("file") != STORE.safe_powan_name(request.file)
            or parent_task.get("agentId") != agent_id
        ):
            raise HTTPException(status_code=409, detail="Follow-up task must use the same project, file and agent")
    ruleset = management_ruleset_from_message(request)
    if ruleset is not None:
        request = request.copy(update={"text": append_ruleset_summary_to_instruction(request.text, ruleset)})
    task = TASK_LEDGER.create_task(
        project=STORE.safe_project_name(request.project),
        document_name=STORE.safe_powan_name(request.file),
        agent_id=agent_id,
        agent_name=agent_label,
        instruction=request.text,
        issuer_thread_id=str(request.issuerThreadId or "").strip(),
        issuer_kind=str(request.issuerKind or "codex").strip() or "codex",
        issuer_label=str(request.issuerLabel or "Codex管理API").strip() or "Codex管理API",
        conversation_id=conversation_id,
        parent_task_id=parent_task_id,
    )
    if ruleset is not None:
        TASK_LEDGER.record_ruleset(task["taskId"], ruleset=ruleset, mode=str(request.ruleMode or "shadow"))
    work_directive = management_register_work_directive(
        task,
        request,
        agent_id=agent_id,
        agent_label=agent_label,
        parent_task_id=parent_task_id,
    )
    displayed_conversation_id = publish_management_conversation_open(agent_id, request) if request.displayInCanvas else None
    canvas_tab = (
        request_canvas_tab_open(
            CanvasTabOpenRequest(
                project=request.project,
                file=request.file,
                nodeId=agent_id,
                conversationId=displayed_conversation_id,
            )
        )
        if request.displayInCanvas
        else None
    )
    if request.waitForReply:
        try:
            result = management_run_message(agent_id, request, delegated_task_id=task["taskId"])
        except Exception as exc:
            current = TASK_LEDGER.get_task(task["taskId"])
            if current and current.get("status") in {"queued", "running", "stalled"}:
                fail_unstarted_codex_task(
                    project=request.project,
                    file=request.file,
                    task=current,
                    error_text=str(exc),
                    source="management-dispatch-failed",
                )
            raise
        return {
            "apiVersion": "management.v1",
            "status": "completed",
            "taskId": task["taskId"],
            "agentId": agent_id,
            "displayInCanvas": bool(request.displayInCanvas),
            "displayedConversationId": displayed_conversation_id,
            "canvasTab": canvas_tab,
            "task": TASK_LEDGER.get_task(task["taskId"]),
            "ruleset": TASK_LEDGER.ruleset_summary(task["taskId"]),
            "workDirective": work_directive,
            **result,
        }
    request_id = task["taskId"]

    def run_detached() -> None:
        try:
            management_run_message(agent_id, request, delegated_task_id=task["taskId"])
        except Exception as exc:
            current = TASK_LEDGER.get_task(task["taskId"])
            if current and current.get("status") in {"queued", "running", "stalled"}:
                fail_unstarted_codex_task(
                    project=request.project,
                    file=request.file,
                    task=current,
                    error_text=str(exc),
                    source="management-detached-dispatch-failed",
                )
            log_server_event(
                "error",
                "management-message-failed",
                {
                    "project": STORE.safe_project_name(request.project),
                    "file": STORE.safe_powan_name(request.file),
                    "nodeId": agent_id,
                    "requestId": request_id,
                    "error": repr(exc),
                },
            )

    threading.Thread(target=run_detached, name=f"abc-management-message-{agent_id}", daemon=True).start()
    return {
        "apiVersion": "management.v1",
        "status": "accepted",
        "requestId": request_id,
        "taskId": task["taskId"],
        "agentId": agent_id,
        "ruleset": TASK_LEDGER.ruleset_summary(task["taskId"]),
        "workDirective": work_directive,
        "displayInCanvas": bool(request.displayInCanvas),
        "displayedConversationId": displayed_conversation_id,
        "canvasTab": canvas_tab,
        "task": task,
    }


def management_fork_role_lock_message(title: str, message: str) -> str:
    clean_title = str(title or "").strip() or "作業担当"
    clean_message = str(message or "").strip()
    prefix = (
        f"あなたはすでに現在のCodexからフォークされ、ABCキャンバス内に作成された「{clean_title}」本人です。"
        "新たに作業担当ポワンを作る側ではありません。以下の依頼はあなた自身に対するものです。"
        "別のポワンへの再委任を明示されていない限り、自分で実作業を完遂し、変更内容と検証結果を報告してください。"
    )
    return f"{prefix}\n\n{clean_message}" if clean_message else prefix


def management_fork_batch_request_hash(
    request: ManagementForkBatchRequest,
    *,
    forced_parent_id: str | None | object,
    roots_only: bool,
) -> str:
    payload = base_model_payload(request)
    payload.pop("idempotencyKey", None)
    payload["forcedParentId"] = None if forced_parent_id is MANAGEMENT_BATCH_PARENT_UNSET else forced_parent_id
    payload["rootsOnly"] = bool(roots_only)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


MANAGEMENT_BATCH_PARENT_UNSET = object()


def management_prepare_fork_batch(
    request: ManagementForkBatchRequest,
    *,
    forced_parent_id: str | None | object = MANAGEMENT_BATCH_PARENT_UNSET,
    roots_only: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not request.agents:
        raise HTTPException(status_code=400, detail="agents is required")
    if len(request.agents) > 20:
        raise HTTPException(status_code=400, detail="At most 20 Codex threads can be forked in one batch")
    settings = load_app_settings()
    workspace_roots: dict[str, Path] = {}
    prepared: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    with AI_WRITE_LOCK:
        for index, item in enumerate(request.agents):
            raw_project = str(item.project or request.project or "").strip()
            raw_file = str(item.file or request.file or DEFAULT_FILE).strip() or DEFAULT_FILE
            base_result: dict[str, Any] = {
                "index": index,
                "success": False,
                "status": "validation_failed",
                "project": raw_project,
                "file": raw_file,
                "parentId": None,
                "nodeId": None,
                "threadId": None,
                "conversationId": None,
                "taskId": None,
                "runId": None,
                "pid": None,
                "error": "",
            }
            results.append(base_result)
            try:
                if not raw_project:
                    raise ValueError(f"agents[{index}].project is required")
                project = STORE.safe_project_name(raw_project)
                file = STORE.safe_powan_name(raw_file)
                if forced_parent_id is MANAGEMENT_BATCH_PARENT_UNSET:
                    parent_id = str(item.parentId or request.parentId or "").strip() or None
                else:
                    parent_id = str(forced_parent_id or "").strip() or None
                    requested_parent = str(item.parentId or "").strip() or None
                    if requested_parent and requested_parent != parent_id:
                        raise ValueError(f"agents[{index}].parentId conflicts with the endpoint parent")
                if roots_only and parent_id is not None:
                    raise ValueError(f"agents[{index}].parentId is not allowed for a root batch")
                if forced_parent_id is not MANAGEMENT_BATCH_PARENT_UNSET:
                    common_project = STORE.safe_project_name(request.project or raw_project)
                    common_file = STORE.safe_powan_name(request.file or raw_file)
                    if project != common_project or file != common_file:
                        raise ValueError("A parent batch cannot cross project or file boundaries")
                workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
                explorer = workspace.explorer(project, file)
                if not document_is_agent_mode(explorer.doc):
                    raise ValueError("Management API requires an agent-mode document")
                if parent_id:
                    explorer.node(parent_id)
                source_thread_id = str(item.sourceThreadId or request.sourceThreadId or "").strip()
                if not source_thread_id and parent_id:
                    parent_conversation = STORE.active_conversation(project, file, parent_id)
                    source_thread_id = str(parent_conversation.get("codexThreadId") or "").strip()
                if not source_thread_id:
                    raise ValueError(f"agents[{index}].sourceThreadId is required")
                source_label = str(item.sourceLabel or request.sourceLabel or "Codex").strip() or "Codex"
                title = str(item.title or "").strip() or f"{source_label} fork {index + 1}"
                body = str(item.body or "").strip() or f"外部Codexスレッドからforkされた通常エージェント。由来: {source_label}"
                merged_permissions = {**dict(request.permissions or {}), **dict(item.permissions or {})}
                permissions = normalize_agent_permissions(merged_permissions, strict=True)
                sandbox = str(permissions.get("sandbox") or "").strip() or normalize_codex_sandbox(settings.get("codexSandbox"))
                model = (
                    normalize_codex_model(item.model)
                    or normalize_codex_model(request.model)
                    or normalize_codex_model(settings.get("codexModel"))
                )
                reasoning_effort = management_optional_reasoning_effort(
                    item.reasoningEffort or request.reasoningEffort
                )
                workspace_key = f"{project}\n{file}"
                if workspace_key not in workspace_roots:
                    workspace_roots[workspace_key] = sync_codex_workspace(project)
                prepared_item = {
                    "index": index,
                    "project": project,
                    "file": file,
                    "parentId": parent_id,
                    "sourceThreadId": source_thread_id,
                    "sourceLabel": source_label,
                    "title": title,
                    "body": body,
                    "role": str(item.role or "").strip(),
                    "powanKind": str(item.powanKind or "nerve").strip(),
                    "model": model,
                    "reasoningEffort": reasoning_effort,
                    "permissions": permissions,
                    "sandbox": sandbox,
                    "projectRoot": workspace_roots[workspace_key],
                    "message": str(item.message or "").strip(),
                    "injectRoleLock": request.injectRoleLock if item.injectRoleLock is None else bool(item.injectRoleLock),
                }
                prepared.append(prepared_item)
                base_result.update(
                    {
                        "status": "prepared",
                        "project": project,
                        "file": file,
                        "parentId": parent_id,
                        "title": title,
                        "sourceThreadId": source_thread_id,
                        "error": "",
                    }
                )
            except Exception as exc:
                base_result["error"] = str(exc)
    return prepared, results


def management_execute_parallel_forks(
    prepared: list[dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    max_concurrency: int,
) -> None:
    def execute(item: dict[str, Any]) -> dict[str, Any]:
        started_at = datetime.now().isoformat(timespec="milliseconds")
        started_monotonic = time.monotonic()
        fork_result = CODEX_BRIDGE.fork_thread(
            source_thread_id=item["sourceThreadId"],
            project_root=item["projectRoot"],
            sandbox=item["sandbox"],
            model=item["model"],
            approval_policy="never",
        )
        return {
            "threadId": fork_result.thread_id,
            "durationMs": fork_result.duration_ms,
            "startedAt": started_at,
            "completedAt": datetime.now().isoformat(timespec="milliseconds"),
            "elapsedMs": round((time.monotonic() - started_monotonic) * 1000),
        }

    if not prepared:
        return
    with ThreadPoolExecutor(max_workers=max_concurrency, thread_name_prefix="abc-fork-batch") as executor:
        futures = {executor.submit(execute, item): item for item in prepared}
        for future in as_completed(futures):
            item = futures[future]
            result = results[item["index"]]
            try:
                fork_payload = future.result()
                item.update(fork_payload)
                result.update(
                    {
                        "status": "thread_forked",
                        "threadId": fork_payload["threadId"],
                        "forkStartedAt": fork_payload["startedAt"],
                        "forkCompletedAt": fork_payload["completedAt"],
                        "forkDurationMs": fork_payload["durationMs"],
                        "error": "",
                    }
                )
            except Exception as exc:
                result.update({"status": "fork_failed", "error": str(exc)})
                log_server_event(
                    "error",
                    "management-external-agent-fork-batch-item-failed",
                    {
                        "index": item["index"],
                        "project": item["project"],
                        "file": item["file"],
                        "parentId": item["parentId"],
                        "sourceThreadId": item["sourceThreadId"],
                        "error": repr(exc),
                    },
                )


def management_commit_fork_batch(
    prepared: list[dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    batch_id: str,
) -> list[dict[str, Any]]:
    by_document: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in prepared:
        if results[item["index"]]["status"] == "thread_forked":
            by_document.setdefault((item["project"], item["file"]), []).append(item)
    arrange_documents: list[dict[str, Any]] = []
    for (project, file), items in by_document.items():
        created_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
        try:
            with AI_WRITE_LOCK:
                workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
                explorer = workspace.explorer(project, file)
                if not document_is_agent_mode(explorer.doc):
                    raise RuntimeError("Management API requires an agent-mode document")
                for item in items:
                    result = results[item["index"]]
                    try:
                        parent_id = item["parentId"]
                        if parent_id:
                            explorer.node(parent_id)
                        root_layout = None
                        if parent_id is None and not explorer.children_of(None):
                            root_layout = {
                                "x": WORKSPACE_ORIGIN_X - DEFAULT_NODE_WIDTH // 2,
                                "y": WORKSPACE_ORIGIN_Y - DEFAULT_NODE_HEIGHT // 2,
                                "width": DEFAULT_NODE_WIDTH,
                                "height": DEFAULT_NODE_HEIGHT,
                            }
                        node = explorer.create_node(
                            CreatePowanRequest(
                                project=project,
                                file=file,
                                title=item["title"],
                                body=item["body"],
                                role=item["role"],
                                powanKind=item["powanKind"],
                                layout=root_layout,
                            ),
                            parent_id=parent_id,
                            arrange_after=False,
                            save_after=False,
                        )
                        node["model"] = item["model"]
                        if item["reasoningEffort"]:
                            node["reasoningEffort"] = item["reasoningEffort"]
                        node["permissions"] = item["permissions"]
                        node["forkSource"] = {
                            "schema": "abc_canvas_agent_fork.v1",
                            "kind": "external_codex_thread",
                            "label": item["sourceLabel"],
                            "sourceThreadId": item["sourceThreadId"],
                            "threadId": item["threadId"],
                            "forkedAt": item["completedAt"],
                            "batchId": batch_id,
                            "batchIndex": item["index"],
                        }
                        item["nodeId"] = str(node.get("id") or "")
                        created_items.append((item, node))
                    except Exception as exc:
                        result.update({"status": "canvas_commit_failed", "error": str(exc)})
                if not created_items:
                    continue
                explorer.normalize_children()
                parent_ids = [item["parentId"] for item, _node in created_items]
                auto_arrange = auto_arrange_agent_groups(
                    explorer,
                    parent_ids,
                    source="management-external-agent-fork-batch",
                )
                explorer.save(
                    "management-external-agent-fork-batch",
                    {
                        "batchId": batch_id,
                        "createdIds": [item["nodeId"] for item, _node in created_items],
                        "sourceThreadIds": [item["sourceThreadId"] for item, _node in created_items],
                        "autoArrange": auto_arrange,
                    },
                )
                workspace_root = sync_codex_workspace(project)
                response = management_agents_response(project, file)
                agents_by_id = {agent["id"]: agent for agent in response["agents"]}
                for item, node in created_items:
                    result = results[item["index"]]
                    try:
                        conversation_id = STORE.active_conversation_id(project, file, item["nodeId"])
                        STORE.set_conversation_codex_thread_id(project, conversation_id, item["threadId"])
                        agent_payload = agents_by_id.get(item["nodeId"])
                        result.update(
                            {
                                "success": True,
                                "status": "forked",
                                "nodeId": item["nodeId"],
                                "conversationId": conversation_id,
                                "agent": agent_payload,
                                "workspaceRoot": str(workspace_root),
                                "error": "",
                            }
                        )
                        log_powan_work_status(
                            "completed",
                            project=project,
                            file=file,
                            source="management-external-fork-batch",
                            sender_id=None,
                            sender_label=item["sourceLabel"],
                            receiver_id=item["nodeId"],
                            receiver_label=mode_node_label(node, agent_mode=True),
                            conversation_id=conversation_id,
                            extra={
                                "batchId": batch_id,
                                "batchIndex": item["index"],
                                "parentId": item["parentId"],
                                "sourceThreadId": item["sourceThreadId"],
                                "threadId": item["threadId"],
                                "model": item["model"],
                                "sandbox": item["sandbox"],
                            },
                        )
                        record_api_action_safely(
                            project=project,
                            file=file,
                            node_id=item["nodeId"],
                            action="management-external-agent-fork-batch",
                            status="completed",
                            request_payload={
                                "batchId": batch_id,
                                "batchIndex": item["index"],
                                "parentId": item["parentId"],
                                "sourceThreadId": item["sourceThreadId"],
                                "title": item["title"],
                            },
                            response_payload={
                                "childId": item["nodeId"],
                                "conversationId": conversation_id,
                                "threadId": item["threadId"],
                            },
                        )
                    except Exception as exc:
                        result.update({"success": False, "status": "conversation_link_failed", "error": str(exc)})
                refreshed_response = management_agents_response(project, file)
                refreshed_agents = {agent["id"]: agent for agent in refreshed_response["agents"]}
                for item, _node in created_items:
                    result = results[item["index"]]
                    if result.get("success"):
                        result["agent"] = refreshed_agents.get(item["nodeId"])
                arrange_documents.append(
                    {
                        "project": project,
                        "file": file,
                        "autoArrange": auto_arrange,
                    }
                )
        except Exception as exc:
            for item in items:
                result = results[item["index"]]
                if result["status"] == "thread_forked":
                    result.update({"status": "canvas_commit_failed", "error": str(exc)})
            log_server_event(
                "error",
                "management-external-agent-fork-batch-commit-failed",
                {"batchId": batch_id, "project": project, "file": file, "error": repr(exc)},
            )
    return arrange_documents


def management_dispatch_fork_batch_messages(
    request: ManagementForkBatchRequest,
    prepared: list[dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    max_concurrency: int,
) -> None:
    dispatchable = [item for item in prepared if item["message"] and results[item["index"]]["status"] == "forked"]

    def dispatch(item: dict[str, Any]) -> dict[str, Any]:
        text = (
            management_fork_role_lock_message(item["title"], item["message"])
            if item["injectRoleLock"]
            else item["message"]
        )
        response = management_message_agent(
            item["nodeId"],
            ManagementAgentMessageRequest(
                project=item["project"],
                file=item["file"],
                text=text,
                waitForReply=False,
                displayInCanvas=True,
                issuerThreadId=str(request.issuerThreadId or item["sourceThreadId"]).strip(),
                issuerKind=str(request.issuerKind or "codex").strip() or "codex",
                issuerLabel=str(request.issuerLabel or "Codex管理API").strip() or "Codex管理API",
            ),
        )
        return response

    if dispatchable:
        with ThreadPoolExecutor(max_workers=max_concurrency, thread_name_prefix="abc-fork-message-batch") as executor:
            futures = {executor.submit(dispatch, item): item for item in dispatchable}
            for future in as_completed(futures):
                item = futures[future]
                result = results[item["index"]]
                try:
                    response = future.result()
                    task_id = str(response.get("taskId") or response.get("requestId") or "").strip()
                    result.update(
                        {
                            "messageStatus": str(response.get("status") or "accepted"),
                            "taskId": task_id or None,
                        }
                    )
                except Exception as exc:
                    result.update(
                        {
                            "success": False,
                            "status": "forked_message_failed",
                            "messageStatus": "failed",
                            "error": str(exc),
                        }
                    )
    wait_seconds = max(0.0, min(float(request.startWaitSeconds or 0.0), 5.0))
    task_results = [result for result in results if result.get("taskId")]
    deadline = time.monotonic() + wait_seconds
    while task_results and time.monotonic() < deadline:
        pending = False
        for result in task_results:
            task = TASK_LEDGER.get_task(str(result["taskId"]))
            if not task:
                continue
            result["runId"] = task.get("agentRunId")
            result["pid"] = task.get("pid")
            result["taskStatus"] = task.get("status")
            if task.get("status") in {"failed", "cancelled"}:
                result.update(
                    {
                        "success": False,
                        "status": "forked_message_failed",
                        "messageStatus": str(task.get("status")),
                        "error": str(task.get("errorText") or f"initial message {task.get('status')}").strip(),
                    }
                )
            if task.get("status") == "queued":
                pending = True
        if not pending:
            break
        time.sleep(0.05)


def management_fork_external_agents_batch_response(
    request: ManagementForkBatchRequest,
    *,
    forced_parent_id: str | None | object = MANAGEMENT_BATCH_PARENT_UNSET,
    roots_only: bool = False,
) -> dict[str, Any]:
    max_concurrency = max(1, min(int(request.maxConcurrency or 1), 8))
    batch_id = f"forkbatch-{uuid4().hex}"
    request_hash = management_fork_batch_request_hash(
        request,
        forced_parent_id=forced_parent_id,
        roots_only=roots_only,
    )
    reservation = TASK_LEDGER.reserve_fork_batch(
        batch_id=batch_id,
        idempotency_key=request.idempotencyKey,
        request_hash=request_hash,
    )
    if not reservation["created"]:
        record = reservation.get("record") or {}
        if reservation.get("requestMismatch"):
            raise HTTPException(status_code=409, detail="idempotencyKey was already used with a different request")
        existing_response = record.get("response") if isinstance(record.get("response"), dict) else None
        if existing_response is not None:
            return {**existing_response, "replayed": True}
        raise HTTPException(
            status_code=409,
            detail={"message": "fork batch is still running", "batchId": record.get("batchId")},
        )
    started_at = datetime.now().isoformat(timespec="milliseconds")
    started_monotonic = time.monotonic()
    try:
        prepared, results = management_prepare_fork_batch(
            request,
            forced_parent_id=forced_parent_id,
            roots_only=roots_only,
        )
        management_execute_parallel_forks(
            prepared,
            results,
            max_concurrency=max_concurrency,
        )
        arrange_documents = management_commit_fork_batch(prepared, results, batch_id=batch_id)
        management_dispatch_fork_batch_messages(
            request,
            prepared,
            results,
            max_concurrency=max_concurrency,
        )
        succeeded_count = sum(1 for result in results if result.get("success"))
        forked_count = sum(1 for result in results if result.get("nodeId"))
        failed_count = len(results) - succeeded_count
        arrangement_status = "arranged" if arrange_documents else "skipped"
        if arrange_documents and any(
            document["autoArrange"].get("status") != "arranged" for document in arrange_documents
        ):
            arrangement_status = "warning"
        world_parent_ids: list[str | None] = []
        for document in arrange_documents:
            for world_parent_id in document["autoArrange"].get("worldParentIds", []):
                normalized_parent_id = str(world_parent_id) if world_parent_id is not None else None
                if normalized_parent_id not in world_parent_ids:
                    world_parent_ids.append(normalized_parent_id)
        retryable_indices = [
            int(result["index"])
            for result in results
            if not result.get("success")
        ]
        response = {
            "apiVersion": "management.v1",
            "status": "completed" if failed_count == 0 else ("failed" if succeeded_count == 0 else "partial"),
            "batchId": batch_id,
            "replayed": False,
            "maxConcurrency": max_concurrency,
            "requestedCount": len(results),
            "succeededCount": succeeded_count,
            "failedCount": failed_count,
            "forkedCount": forked_count,
            "retryableIndices": retryable_indices,
            "startedAt": started_at,
            "completedAt": datetime.now().isoformat(timespec="milliseconds"),
            "durationMs": round((time.monotonic() - started_monotonic) * 1000),
            "results": results,
            "autoArrange": {
                "status": arrangement_status,
                "source": "management-external-agent-fork-batch",
                "sharedCore": SHARED_ARRANGEMENT_CORE,
                "worldParentIds": world_parent_ids,
                "documentCount": len(arrange_documents),
                "arrangedCount": sum(
                    int(document["autoArrange"].get("arrangedCount") or 0)
                    for document in arrange_documents
                ),
                "documents": arrange_documents,
            },
        }
        TASK_LEDGER.complete_fork_batch(batch_id, status=response["status"], response=response)
        log_server_event(
            "info",
            "management-external-agent-fork-batch-complete",
            {
                "batchId": batch_id,
                "requestedCount": len(results),
                "succeededCount": succeeded_count,
                "failedCount": failed_count,
                "durationMs": response["durationMs"],
                "maxConcurrency": max_concurrency,
            },
        )
        return response
    except Exception as exc:
        failure_response = {
            "apiVersion": "management.v1",
            "status": "failed",
            "batchId": batch_id,
            "replayed": False,
            "maxConcurrency": max_concurrency,
            "requestedCount": len(request.agents),
            "succeededCount": 0,
            "failedCount": len(request.agents),
            "forkedCount": 0,
            "startedAt": started_at,
            "completedAt": datetime.now().isoformat(timespec="milliseconds"),
            "durationMs": round((time.monotonic() - started_monotonic) * 1000),
            "results": [],
            "error": str(exc),
        }
        try:
            TASK_LEDGER.complete_fork_batch(batch_id, status="failed", response=failure_response)
        except Exception:
            pass
        raise


def management_fork_external_agent_response(
    parent_id: str | None,
    request: ManagementForkAgentRequest,
) -> dict[str, Any]:
    batch_request = ManagementForkBatchRequest(
        project=request.project,
        file=request.file,
        sourceThreadId=request.sourceThreadId,
        sourceLabel=request.sourceLabel,
        model=request.model,
        reasoningEffort=request.reasoningEffort,
        permissions=request.permissions,
        agents=[
            ManagementForkBatchItem(
                project=request.project,
                file=request.file,
                parentId=parent_id,
                title=request.title,
                body=request.body,
                role=request.role,
                powanKind=request.powanKind,
            )
        ],
        maxConcurrency=1,
        injectRoleLock=False,
        startWaitSeconds=0,
    )
    batch = management_fork_external_agents_batch_response(
        batch_request,
        forced_parent_id=parent_id,
        roots_only=parent_id is None,
    )
    item = batch["results"][0]
    if not item.get("success"):
        raise HTTPException(status_code=502, detail=f"Codex thread fork failed: {item.get('error') or item.get('status')}")
    arrange_documents = batch.get("autoArrange", {}).get("documents") or []
    auto_arrange = arrange_documents[0].get("autoArrange") if arrange_documents else {
        "status": "warning",
        "sharedCore": SHARED_ARRANGEMENT_CORE,
        "arrangedCount": 0,
    }
    child_payload = item.get("agent") if isinstance(item.get("agent"), dict) else None
    return {
        "apiVersion": "management.v1",
        "status": "forked",
        "project": item["project"],
        "file": item["file"],
        "parentId": parent_id,
        "child": child_payload,
        "agent": child_payload,
        "conversationId": item.get("conversationId"),
        "autoArrange": auto_arrange,
        "arrangedCount": int(auto_arrange.get("arrangedCount") or 0),
        "fork": {
            "sourceKind": "external_codex_thread",
            "sourceLabel": request.sourceLabel,
            "sourceThreadId": request.sourceThreadId,
            "threadId": item.get("threadId"),
            "durationMs": item.get("forkDurationMs"),
            "workspaceRoot": item.get("workspaceRoot"),
        },
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/fork-batches/{{batch_id}}", tags=["management"])
def management_get_fork_batch(batch_id: str) -> dict[str, Any]:
    record = TASK_LEDGER.get_fork_batch(batch_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Fork batch not found")
    response = record.get("response") if isinstance(record.get("response"), dict) else None
    if response is not None:
        return {**response, "persisted": True}
    return {
        "apiVersion": "management.v1",
        "batchId": record.get("batchId"),
        "status": record.get("status") or "running",
        "createdAt": record.get("createdAt"),
        "updatedAt": record.get("updatedAt"),
        "persisted": True,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/fork-batch", tags=["management"])
def management_fork_external_agents_batch(request: ManagementForkBatchRequest) -> dict[str, Any]:
    return management_fork_external_agents_batch_response(request)


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/fork-root-batch", tags=["management"])
def management_fork_external_root_agents_batch(request: ManagementForkBatchRequest) -> dict[str, Any]:
    return management_fork_external_agents_batch_response(request, roots_only=True)


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/{{parent_id}}/fork-batch", tags=["management"])
def management_fork_external_child_agents_batch(
    parent_id: str,
    request: ManagementForkBatchRequest,
) -> dict[str, Any]:
    if not str(request.project or "").strip():
        raise HTTPException(status_code=400, detail="project is required for a parent batch")
    return management_fork_external_agents_batch_response(request, forced_parent_id=parent_id)


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/{{parent_id}}/fork", tags=["management"])
def management_fork_external_agent(parent_id: str, request: ManagementForkAgentRequest) -> dict[str, Any]:
    return management_fork_external_agent_response(parent_id, request)


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/fork-root", tags=["management"])
def management_fork_external_root_agent(request: ManagementForkAgentRequest) -> dict[str, Any]:
    response = management_fork_external_agent_response(None, request)
    response["root"] = response.get("agent")
    return response


@app.post(f"{MANAGEMENT_API_PREFIX}/projects/fork-root", tags=["management"])
def management_create_forked_project(request: ManagementForkAgentRequest) -> dict[str, Any]:
    safe_project = STORE.safe_project_name(request.project)
    safe_file = STORE.safe_powan_name(request.file)
    if safe_file != DEFAULT_FILE:
        raise HTTPException(status_code=400, detail=f"Forked projects must use {DEFAULT_FILE}")
    with AI_WRITE_LOCK:
        project_root = STORE.project_root(safe_project)
        if project_root.exists():
            raise HTTPException(status_code=409, detail="Project already exists")
        document = blank_document()
        document["mode"] = "agent"
        document["nodes"] = []
        STORE.save_document(safe_project, safe_file, document, write_export=True)
        response = management_fork_external_agent_response(None, request)
    response["projectCreated"] = True
    response["root"] = response.get("agent")
    return response


def auto_arrange_agent_groups(
    explorer: Any,
    parent_ids: list[str | None],
    *,
    source: str,
) -> dict[str, Any]:
    """Thin creation wrapper around the one canonical recursive arrangement core."""
    settings = load_app_settings()
    try:
        return arrange_worlds(
            explorer.doc,
            parent_ids,
            recursive=True,
            spacing=float(settings["arrangeWorldParentSpacing"]),
            world_size_scale=float(settings["arrangeWorldParentSize"]),
            nested_size_scale=float(settings["arrangeNestedChildSize"]),
            source=source,
        )
    except Exception as exc:
        log_server_event(
            "error",
            "auto-arrange-after-create-failed",
            {
                "project": explorer.project,
                "file": explorer.file,
                "source": source,
                "parentIds": parent_ids,
                "error": repr(exc),
            },
        )
        return {
            "status": "warning",
            "source": source,
            "sharedCore": SHARED_ARRANGEMENT_CORE,
            "recursive": True,
            "worldParentId": parent_ids[0] if len(parent_ids) == 1 else None,
            "worldParentIds": list(dict.fromkeys(parent_ids)),
            "arrangedCount": 0,
            "arrangedIds": [],
            "groups": [],
            "error": str(exc),
        }


@app.post(f"{MANAGEMENT_API_PREFIX}/worlds/arrange", tags=["management"])
def management_arrange_world(request: ManagementArrangeWorldRequest) -> dict[str, Any]:
    with AI_WRITE_LOCK:
        workspace = AiWorkspace(STORE, DEFAULT_FILE, log_server_event)
        explorer = workspace.explorer(request.project, request.file)
        if not document_is_agent_mode(explorer.doc):
            raise HTTPException(status_code=409, detail="Management API requires an agent-mode document")
        parent_id = str(request.parentId or "").strip() or None
        if parent_id:
            explorer.node(parent_id)
        settings = load_app_settings()
        spacing = float(request.spacing if request.spacing is not None else settings["arrangeWorldParentSpacing"])
        world_size_scale = float(
            request.worldSizeScale if request.worldSizeScale is not None else settings["arrangeWorldParentSize"]
        )
        nested_size_scale = float(
            request.nestedSizeScale if request.nestedSizeScale is not None else settings["arrangeNestedChildSize"]
        )
        arrangement = arrange_worlds(
            explorer.doc,
            [parent_id],
            recursive=bool(request.recursive),
            spacing=spacing,
            world_size_scale=world_size_scale,
            nested_size_scale=nested_size_scale,
            source="management-arrange-world",
        )
        explorer.normalize_children()
        explorer.save(
            "management-arrange-world",
            {
                "parentId": parent_id,
                "recursive": bool(request.recursive),
                "arrangedIds": arrangement["arrangedIds"],
                "sharedCore": arrangement["sharedCore"],
            },
        )
        workspace_root = sync_codex_workspace(request.project)
        snapshot = document_signature(explorer.doc)
    response = {
        "apiVersion": "management.v1",
        "project": STORE.safe_project_name(request.project),
        "file": STORE.safe_powan_name(request.file),
        **arrangement,
        "snapshot": snapshot,
        "workspaceRoot": str(workspace_root),
    }
    record_api_action_safely(
        project=request.project,
        file=request.file,
        node_id=parent_id,
        action="management-arrange-world",
        status="completed",
        request_payload=base_model_payload(request),
        response_payload=response,
    )
    return response


@app.get(f"{MANAGEMENT_API_PREFIX}/archives", tags=["management"])
def management_list_world_archives(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    return {
        "apiVersion": "management.v1",
        **list_archives(STORE, TASK_LEDGER, STORE.safe_project_name(project), STORE.safe_powan_name(file)),
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/archives/{{world_id}}", tags=["management"])
def management_show_archived_world(world_id: str, project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    try:
        payload = show_archived(
            STORE,
            TASK_LEDGER,
            STORE.safe_project_name(project),
            STORE.safe_powan_name(file),
            world_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"apiVersion": "management.v1", **payload}


@app.get(f"{MANAGEMENT_API_PREFIX}/archives-performance", tags=["management"])
def management_world_archive_performance(project: str, file: str = DEFAULT_FILE) -> dict[str, Any]:
    document = STORE.load_document(project, file)
    return {
        "apiVersion": "management.v1",
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        **world_archive_performance_snapshot(document),
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/worlds/{{world_id}}/archive", tags=["management"])
def management_archive_world(world_id: str, request: ManagementWorldArchiveRequest) -> dict[str, Any]:
    try:
        result = archive_world(
            STORE,
            TASK_LEDGER,
            STORE.safe_project_name(request.project),
            STORE.safe_powan_name(request.file),
            world_id,
            actor_label=str(request.actorLabel or "Canvasユーザー"),
            reason=str(request.reason or "手動アーカイブ"),
            automatic=False,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result.get("status") == "blocked":
        raise HTTPException(status_code=409, detail=result)
    return {"apiVersion": "management.v1", **result}


@app.post(f"{MANAGEMENT_API_PREFIX}/worlds/{{world_id}}/restore", tags=["management"])
def management_restore_world(world_id: str, request: ManagementWorldArchiveRequest) -> dict[str, Any]:
    try:
        result = restore_world(
            STORE,
            STORE.safe_project_name(request.project),
            STORE.safe_powan_name(request.file),
            world_id,
            actor_label=str(request.actorLabel or "Canvasユーザー"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"apiVersion": "management.v1", **result}


@app.post(f"{MANAGEMENT_API_PREFIX}/agents/{{agent_id}}/sessions", tags=["management"])
def management_agent_session(agent_id: str, request: ManagementSessionRequest) -> dict[str, Any]:
    management_agent_document(request.project, request.file)
    ensure_powan_exists(request.project, request.file, agent_id)
    running = actual_active_agent_runs(request.project, request.file, node_id=agent_id)
    if running:
        raise HTTPException(status_code=409, detail="Cannot change sessions while the agent is running")
    action = str(request.action or "new").strip().lower()
    if action == "new":
        conversation = STORE.start_new_conversation(
            request.project,
            request.file,
            agent_id,
            title=str(request.title or "").strip(),
        )
    elif action == "resume":
        if request.conversationId is None:
            raise HTTPException(status_code=400, detail="conversationId is required for resume")
        conversation = STORE.activate_conversation(
            request.project,
            request.file,
            agent_id,
            int(request.conversationId),
        )
    else:
        raise HTTPException(status_code=400, detail="action must be new or resume")
    payload = live_conversation_payload(
        request.project,
        request.file,
        agent_id,
        int(conversation["id"]),
    )
    return {"apiVersion": "management.v1", "action": action, "agentId": agent_id, **payload}


TASK_LEDGER_BACKFILL_LOCK = threading.Lock()
TASK_LEDGER_LAST_BACKFILL = 0.0


def task_status_from_agent_run(status: str) -> str:
    return {
        "starting": "running",
        "running": "running",
        "retrying": "running",
        "recovery": "running",
        "finalizing": "running",
        "stalled": "stalled",
        "completed": "completed_unreviewed",
        "failed": "failed",
        "cancelled": "cancelled",
    }.get(str(status or "").strip().lower(), "failed")


def task_response_summary(text: str, limit: int = 500) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: max(1, limit - 1)].rstrip() + "…"


def child_dispatch_session_id_from_run(run: dict[str, Any] | None) -> str:
    command_children = (run or {}).get("commandChildren") if isinstance((run or {}).get("commandChildren"), dict) else {}
    dispatch_session_id = str(command_children.get("dispatchSessionId") or "").strip()
    if dispatch_session_id:
        return dispatch_session_id
    match = CHILD_COMMAND_SESSION_PATTERN.search(str((run or {}).get("outputText") or ""))
    return match.group(0) if match else ""


def relink_task_to_child_continuation(
    task: dict[str, Any],
    run: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Follow exact pending-message links until the task reaches its final parent run."""
    current_task = task
    current_run = run
    seen_run_ids: set[int] = set()
    for _ in range(20):
        if not current_run:
            break
        run_id = int(current_run.get("id") or 0)
        if run_id <= 0 or run_id in seen_run_ids:
            break
        seen_run_ids.add(run_id)
        if not (
            bool(current_run.get("earlyCompleted"))
            and str(current_run.get("earlyCompleteReason") or "") == "command_children_accepted"
        ):
            break
        dispatch_session_id = child_dispatch_session_id_from_run(current_run)
        if not dispatch_session_id:
            break
        continuation = STORE.child_return_run_for_dispatch(
            current_task["project"],
            current_task["file"],
            parent_id=current_task["agentId"],
            conversation_id=int(current_task.get("conversationId") or current_run.get("conversationId") or 0),
            dispatch_session_id=dispatch_session_id,
        )
        if not continuation or int(continuation.get("id") or 0) in seen_run_ids:
            break
        relinked = TASK_LEDGER.relink_run(
            current_task["taskId"],
            conversation_id=int(continuation["conversationId"]),
            agent_run_id=int(continuation["id"]),
            pid=int(continuation["pid"]) if continuation.get("pid") is not None else None,
            reason=f"child continuation for {dispatch_session_id}",
        )
        if relinked is None:
            break
        log_server_event(
            "info",
            "task-ledger-child-continuation-linked",
            {
                "taskId": current_task["taskId"],
                "previousAgentRunId": run_id,
                "agentRunId": int(continuation["id"]),
                "dispatchSessionId": dispatch_session_id,
            },
        )
        current_task = relinked
        current_run = continuation
    return current_task, current_run


def backfill_management_tasks(*, force: bool = False) -> int:
    """Index legacy management runs and the latest direct run per Canvas agent."""
    global TASK_LEDGER_LAST_BACKFILL
    now_monotonic = time.monotonic()
    if not force and now_monotonic - TASK_LEDGER_LAST_BACKFILL < 30:
        return 0
    with TASK_LEDGER_BACKFILL_LOCK:
        now_monotonic = time.monotonic()
        if not force and now_monotonic - TASK_LEDGER_LAST_BACKFILL < 30:
            return 0
        imported = 0
        if not STORE.work_root.exists():
            TASK_LEDGER_LAST_BACKFILL = now_monotonic
            return 0
        for project_path in STORE.work_root.iterdir():
            if not project_path.is_dir() or not (project_path / "powan.db").is_file():
                continue
            project = project_path.name
            try:
                runs = STORE.list_project_agent_runs(project, limit=20000)
            except Exception as exc:
                log_server_event("warn", "task-ledger-backfill-project-failed", {"project": project, "error": repr(exc)})
                continue
            document_labels: dict[str, dict[str, str]] = {}
            latest_direct_run_keys: set[tuple[str, str]] = set()
            for run in runs:
                source = str(run.get("source") or "")
                document_name = STORE.safe_powan_name(str(run.get("documentName") or DEFAULT_FILE))
                powan_id = str(run.get("powanId") or "")
                run_id = run.get("id")
                if run_id is None or TASK_LEDGER.find_by_run(project, int(run_id)) is not None:
                    continue
                delegated_task_id = str(run.get("delegatedTaskId") or "").strip()
                delegated_task = TASK_LEDGER.get_task(delegated_task_id) if delegated_task_id else None
                if delegated_task is not None:
                    valid_owner = bool(
                        str(delegated_task.get("project") or "") == project
                        and str(delegated_task.get("file") or "") == document_name
                        and str(delegated_task.get("agentId") or "") == powan_id
                    )
                    if valid_owner:
                        owner_run_id = int(delegated_task.get("agentRunId") or 0)
                        if owner_run_id <= 0:
                            linked = TASK_LEDGER.relink_run(
                                delegated_task_id,
                                conversation_id=int(run.get("conversationId") or 0),
                                agent_run_id=int(run_id),
                                reason="backfill delegatedTaskId owner link",
                            )
                            if linked is not None:
                                imported += 1
                            continue
                        if task_relink_supersedes_workflow_acceptance(
                            project,
                            document_name,
                            run,
                            delegated_task,
                        ):
                            log_server_event(
                                "info",
                                "task-ledger-backfill-early-run-superseded",
                                {
                                    "project": project,
                                    "file": document_name,
                                    "runId": int(run_id),
                                    "taskId": delegated_task_id,
                                    "continuationRunId": owner_run_id,
                                },
                            )
                            continue
                        # A typed delegatedTaskId already owns this work. Never
                        # manufacture a legacy duplicate around a conflicting
                        # or concurrently relinked run.
                        log_server_event(
                            "warn",
                            "task-ledger-backfill-delegated-owner-conflict",
                            {
                                "project": project,
                                "file": document_name,
                                "runId": int(run_id),
                                "taskId": delegated_task_id,
                                "ownerRunId": owner_run_id,
                            },
                        )
                        continue
                if source not in {"management-api", "conversation"}:
                    continue
                if source == "conversation":
                    direct_key = (document_name, powan_id)
                    if direct_key in latest_direct_run_keys:
                        continue
                    latest_direct_run_keys.add(direct_key)
                elif str(run.get("status") or "") in {"running", "stalled"}:
                    continue
                if document_name not in document_labels:
                    try:
                        document = STORE.load_document(project, document_name)
                        document_labels[document_name] = {
                            str(node.get("id") or ""): mode_node_label(node, agent_mode=True)
                            for node in document_nodes(document)
                        }
                    except Exception:
                        document_labels[document_name] = {}
                task_prefix = "conversation" if source == "conversation" else "legacy"
                task_id = task_prefix + "-" + hashlib.sha256(
                    f"{project}:{int(run_id)}".encode("utf-8")
                ).hexdigest()[:24]
                task = TASK_LEDGER.create_task(
                    task_id=task_id,
                    if_missing=True,
                    project=project,
                    document_name=document_name,
                    agent_id=powan_id,
                    agent_name=document_labels[document_name].get(powan_id, ""),
                    instruction=str(run.get("userText") or ""),
                    issuer_kind="canvas-user" if source == "conversation" else "legacy-management-api",
                    issuer_label="Canvasユーザー" if source == "conversation" else "Codex管理API",
                    conversation_id=int(run["conversationId"]) if run.get("conversationId") is not None else None,
                    agent_run_id=int(run_id),
                    # Backfill owns identity/link creation only. Runtime state,
                    # PID, terminal projection and reports are consumed later
                    # by the state monitor and terminal outbox.
                    status="queued",
                    created_at=str(run.get("createdAt") or TaskLedger.now()),
                    updated_at=str(run.get("updatedAt") or run.get("createdAt") or TaskLedger.now()),
                )
                if str(run.get("status") or "") in {"completed", "failed", "cancelled"}:
                    try:
                        TASK_LEDGER.apply_run_projection(
                            project,
                            codex_run_projection_payload(
                                run,
                                workflow_acceptance=is_workflow_acceptance_terminal(
                                    project,
                                    document_name,
                                    run,
                                    task,
                                ),
                            ),
                            source="task-ledger-backfill:raw-terminal",
                        )
                    except Exception as exc:
                        log_server_event(
                            "error",
                            "task-ledger-backfill-terminal-projection-failed",
                            {
                                "project": project,
                                "file": document_name,
                                "runId": int(run_id),
                                "taskId": task.get("taskId"),
                                "error": repr(exc),
                            },
                        )
                imported += 1
        TASK_LEDGER_LAST_BACKFILL = now_monotonic
        return imported


def reconcile_task_ledger(*, startup: bool = False) -> dict[str, int]:
    """Repair workflow/report links without inspecting process state.

    Runtime/PID reconciliation is owned exclusively by
    ``codex_state_monitor_pass``.  Keeping this maintenance routine free of
    bridge/PID reads prevents the old dual-writer race from returning.
    """
    tasks = TASK_LEDGER.list_tasks(
        statuses=["queued", "running", "stalled", "completed_unreviewed", "failed", "cancelled"],
        limit=2000,
    )
    summary = {"checked": len(tasks), "repaired": 0}
    for task in tasks:
        run_id = task.get("agentRunId")
        if run_id is None:
            continue
        run = STORE.get_agent_run(task["project"], int(run_id))
        if run is None:
            continue
        previous_run_id = int(run_id)
        task, run = relink_task_to_child_continuation(task, run)
        if int(task.get("agentRunId") or 0) != previous_run_id:
            summary["repaired"] += 1
        if run is None:
            continue
    return summary


def management_task_or_404(task_id: str) -> dict[str, Any]:
    task = TASK_LEDGER.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def clean_rule_mode(value: str) -> str:
    mode = str(value or "shadow").strip().lower() or "shadow"
    if mode not in {"shadow", "required"}:
        raise HTTPException(status_code=400, detail=f"Invalid rule mode: {mode}")
    return mode


def management_resolve_ruleset(request: ManagementRuleResolveRequest) -> dict[str, Any]:
    target_paths = [str(path or "").strip() for path in request.targetPaths if str(path or "").strip()]
    try:
        ruleset = resolve_rules(
            target_paths,
            work_type=str(request.workType or ""),
            change_type=str(request.changeType or ""),
            root=os.environ.get("ABC_CANVAS_RULE_ROOT") or str(APP_ROOT),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Rule resolution failed: {exc}") from exc
    ruleset["mode"] = clean_rule_mode(request.mode)
    return ruleset


def management_ruleset_from_message(request: ManagementAgentMessageRequest) -> dict[str, Any] | None:
    if not request.targetPaths and not str(request.workType or "").strip() and not str(request.changeType or "").strip():
        return None
    return management_resolve_ruleset(
        ManagementRuleResolveRequest(
            targetPaths=request.targetPaths,
            workType=request.workType,
            changeType=request.changeType,
            mode=request.ruleMode,
        )
    )


def append_ruleset_summary_to_instruction(text: str, ruleset: dict[str, Any]) -> str:
    files = ruleset.get("ruleFiles") if isinstance(ruleset.get("ruleFiles"), list) else []
    checks = ruleset.get("requiredChecks") if isinstance(ruleset.get("requiredChecks"), list) else []
    top_files = [str(item.get("path") or "") for item in files[:8] if isinstance(item, dict)]
    top_checks = [str(item.get("id") or "") for item in checks if isinstance(item, dict)]
    summary = {
        "schema": ruleset.get("schema"),
        "mode": ruleset.get("mode"),
        "rulesetHash": ruleset.get("rulesetHash"),
        "ruleFileCount": len(files),
        "requiredChecks": top_checks,
        "firstRuleFiles": top_files,
    }
    return (
        str(text or "").rstrip()
        + "\n\n---\n"
        + "適用ルール解決結果（shadow）:\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
        + "\n"
    )


def management_task_payload(
    task: dict[str, Any],
    *,
    detail: bool = False,
    codex_reader_thread_id: str = "",
) -> dict[str, Any]:
    # Management reads are a projection of task_ledger.db only.  Runtime
    # reconciliation and report generation are performed by the watchdog and
    # terminal event handlers, never by a list/detail/report request.
    report = TASK_LEDGER.get_report(
        task["taskId"],
        codex_reader_thread_id=str(codex_reader_thread_id or "").strip(),
    )
    output_text = str((report or {}).get("reportText") or "")
    error_text = str(task.get("errorText") or "")
    runtime_status = str(task.get("runtimeState") or task.get("status") or "")
    projected_run = None
    achievement_eligible, achievement_reason = TASK_LEDGER.achievement_eligibility(
        task,
        report_available=bool(report),
    )
    if task.get("agentRunId") is not None:
        projected_run = {
            "id": task.get("agentRunId"),
            "conversationId": task.get("conversationId"),
            "powanId": task.get("agentId"),
            "status": runtime_status,
            "pid": task.get("pid"),
            "heartbeatAt": task.get("heartbeatAt"),
            "stalledAt": task.get("stalledAt"),
            "statusReason": task.get("statusReason") or error_text,
            "connectionState": task.get("connectionState"),
            "processRunning": bool(task.get("processRunning")),
            "outputText": output_text,
            "errorText": error_text,
        }
    payload = {
        **task,
        "instructionPreview": task_response_summary(str(task.get("instruction") or ""), 240),
        "responseSummary": task_response_summary(output_text),
        "errorText": error_text,
        "runStatus": runtime_status,
        "heartbeatAt": task.get("heartbeatAt"),
        "stalledAt": task.get("stalledAt"),
        "statusReason": task.get("statusReason") or task.get("errorText", ""),
        "stallThresholdSeconds": CODEX_STALL_SECONDS,
        "stalledRecovery": (
            "heartbeat受信で自動復帰。再判定APIまたは停止APIを使用できます。"
            if str(task.get("status") or "") == "stalled"
            else ""
        ),
        "reportAvailable": bool(report),
        "userAchievementEligible": bool(achievement_eligible),
        "userAchievementDisabledReason": "" if achievement_eligible else achievement_reason,
        "reportRead": bool((report or {}).get("reportRead")),
        "reportReadAt": (report or {}).get("reportReadAt"),
        "reportReadBy": (report or {}).get("reportReadBy", ""),
        "reportReadScope": "codex",
        "userReportRead": bool((report or {}).get("userReportRead")),
        "userReportReadAt": (report or {}).get("userReportReadAt"),
        "userReportReadBy": (report or {}).get("userReportReadBy", ""),
        "codexReportRead": bool((report or {}).get("codexReportRead")),
        "codexReportReadAt": (report or {}).get("codexReportReadAt"),
        "codexReportReadBy": (report or {}).get("codexReportReadBy", ""),
        "codexReportReadThreadId": (report or {}).get("codexReportReadThreadId", ""),
        "codexReportReadAny": bool((report or {}).get("codexReportReadAny")),
        "reportRevision": (report or {}).get("reportRevision", ""),
        "canvasUrl": (
            f"/canvas?project={quote(str(task['project']))}&file={quote(str(task['file']))}"
            f"&node={quote(str(task['agentId']))}"
            + (f"&conversationId={int(task['conversationId'])}" if task.get("conversationId") is not None else "")
        ),
    }
    if not detail:
        return payload
    event_count = TASK_LEDGER.event_count(task["taskId"])
    event_limit = 200
    ruleset = TASK_LEDGER.get_ruleset(task["taskId"])
    return {
        **payload,
        "agentRun": projected_run,
        "conversation": None,
        "ruleset": ruleset,
        "events": TASK_LEDGER.events(task["taskId"], limit=event_limit),
        "eventCount": event_count,
        "eventsTruncated": event_count > event_limit,
        "relatedTasks": TASK_LEDGER.related_tasks(task["taskId"]),
    }


def parse_task_status_filter(value: str) -> list[str] | None:
    clean = str(value or "open").strip().lower()
    if clean in {"", "all"}:
        return None
    if clean == "open":
        return [status for status in TASK_STATUSES if status in OPEN_TASK_STATUSES]
    statuses = [part.strip() for part in clean.split(",") if part.strip()]
    invalid = [status for status in statuses if status not in TASK_STATUSES]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid task status: {', '.join(invalid)}")
    return statuses


def parse_user_achievement_filter(value: str) -> str:
    clean = str(value or "all").strip().lower()
    if clean not in {"all", "achieved", "unconfirmed"}:
        raise HTTPException(status_code=400, detail=f"Invalid user achievement state: {clean}")
    return clean


@app.post(f"{MANAGEMENT_API_PREFIX}/rules/resolve", tags=["management"])
def management_resolve_rules(request: ManagementRuleResolveRequest) -> dict[str, Any]:
    return {"apiVersion": "management.v1", "ruleset": management_resolve_ruleset(request)}


@app.get(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/ruleset", tags=["management"])
def management_get_task_ruleset(task_id: str) -> dict[str, Any]:
    management_task_or_404(task_id)
    ruleset = TASK_LEDGER.get_ruleset(task_id)
    if ruleset is None:
        raise HTTPException(status_code=404, detail="Task ruleset not found")
    return {"apiVersion": "management.v1", "ruleset": ruleset}


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/ruleset", tags=["management"])
def management_attach_task_ruleset(task_id: str, request: ManagementRuleResolveRequest) -> dict[str, Any]:
    management_task_or_404(task_id)
    ruleset = management_resolve_ruleset(request)
    attached = TASK_LEDGER.record_ruleset(task_id, ruleset=ruleset, mode=clean_rule_mode(request.mode))
    if attached is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"apiVersion": "management.v1", "ruleset": attached}


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/ruleset/evidence", tags=["management"])
def management_record_task_rule_evidence(task_id: str, request: ManagementRuleEvidenceRequest) -> dict[str, Any]:
    management_task_or_404(task_id)
    try:
        ruleset = TASK_LEDGER.record_rule_evidence(
            task_id,
            check_id=request.checkId,
            status=request.status,
            note=request.note,
            artifacts=request.artifacts,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if ruleset is None:
        raise HTTPException(status_code=404, detail="Task ruleset not found")
    return {"apiVersion": "management.v1", "ruleset": ruleset}


@app.get(f"{MANAGEMENT_API_PREFIX}/tasks", tags=["management"])
def management_list_tasks(
    status: str = "open",
    project: str = "",
    file: str = "",
    agent_id: str = Query("", alias="agentId"),
    instruction: str = "",
    response: str = "",
    error: str = "",
    updated_since: str = Query("", alias="updatedSince"),
    user_achievement: str = Query("all", alias="userAchievement"),
    query: str = "",
    archive_view: str = Query("active", alias="view"),
    date_from: str = Query("", alias="dateFrom"),
    date_to: str = Query("", alias="dateTo"),
    page: int = 1,
    offset: int | None = None,
    include_legacy: bool = Query(True, alias="includeLegacy"),
    reader_thread_id: str = Query("", alias="readerThreadId"),
    limit: int = 100,
) -> dict[str, Any]:
    if not isinstance(agent_id, str):
        agent_id = ""
    if not isinstance(updated_since, str):
        updated_since = ""
    if not isinstance(user_achievement, str):
        user_achievement = "all"
    if not isinstance(include_legacy, bool):
        include_legacy = True
    if not isinstance(reader_thread_id, str):
        reader_thread_id = ""
    if not isinstance(archive_view, str):
        archive_view = "active"
    if not isinstance(date_from, str):
        date_from = ""
    if not isinstance(date_to, str):
        date_to = ""
    # Compatibility parameter only.  Legacy import and runtime reconciliation
    # are background maintenance, never part of a read request.
    requested_limit = max(1, min(int(limit or 100), 100))
    requested_page = max(1, int(page or 1))
    requested_offset = max(0, int(offset)) if isinstance(offset, int) else (requested_page - 1) * requested_limit
    page_result = TASK_LEDGER.task_page(
        statuses=parse_task_status_filter(status),
        project=str(project or "").strip(),
        document_name=str(file or "").strip(),
        agent_id=str(agent_id or "").strip(),
        instruction=str(instruction or "").strip(),
        response=str(response or "").strip(),
        error=str(error or "").strip(),
        updated_since=str(updated_since or "").strip(),
        user_achievement=parse_user_achievement_filter(user_achievement),
        archive_view=str(archive_view or "active").strip().lower(),
        query=str(query or "").strip(),
        date_from=str(date_from or "").strip(),
        date_to=str(date_to or "").strip(),
        offset=requested_offset,
        limit=requested_limit,
        max_limit=100,
    )
    payloads = [
        management_task_payload(task, codex_reader_thread_id=str(reader_thread_id or "").strip())
        for task in page_result["tasks"]
    ]
    counts: dict[str, int] = {status_name: 0 for status_name in TASK_STATUSES}
    for task in TASK_LEDGER.list_tasks(archive_view="active", limit=2000):
        counts[str(task.get("status") or "")] = counts.get(str(task.get("status") or ""), 0) + 1
    archive_count = TASK_LEDGER.task_page(archive_view="archive", limit=1, max_limit=100)["total"]
    active_count = TASK_LEDGER.task_page(archive_view="active", limit=1, max_limit=100)["total"]
    return {
        "apiVersion": "management.v1",
        "statusFilter": status,
        "archiveView": page_result["archiveView"],
        "count": len(payloads),
        "total": page_result["total"],
        "limit": page_result["limit"],
        "offset": page_result["offset"],
        "page": page_result["page"],
        "pageCount": page_result["pageCount"],
        "activeCount": active_count,
        "archiveCount": archive_count,
        "counts": counts,
        "tasks": payloads,
    }


def management_sync_task_reports() -> None:
    """Explicit maintenance hook; never call this from a read endpoint."""
    backfill_management_tasks()
    reconcile_task_ledger()
    final_statuses = ["completed_unreviewed", "failed", "cancelled", "accepted", "returned"]
    for task in TASK_LEDGER.list_tasks(statuses=final_statuses, limit=2000):
        management_task_payload(task)


def management_report_payload(report: dict[str, Any]) -> dict[str, Any]:
    return {
        **report,
        "instructionPreview": task_response_summary(str(report.get("instruction") or ""), 240),
        "reportSummary": task_response_summary(str(report.get("reportText") or report.get("reportError") or "")),
        "canvasUrl": (
            f"/canvas?project={quote(str(report['project']))}&file={quote(str(report['file']))}"
            f"&node={quote(str(report['agentId']))}"
            + (f"&conversationId={int(report['conversationId'])}" if report.get("conversationId") is not None else "")
        ),
    }


def parse_report_read_filter(value: str) -> str:
    clean = str(value or "unread").strip().lower()
    if clean not in {"unread", "read", "all"}:
        raise HTTPException(status_code=400, detail=f"Invalid report read state: {clean}")
    return clean


def parse_report_read_scope(value: str) -> str:
    clean = str(value or "user").strip().lower()
    if clean not in {"user", "codex"}:
        raise HTTPException(status_code=400, detail=f"Invalid report read scope: {clean}")
    return clean


def report_read_counts(reports: list[dict[str, Any]], scope: str) -> dict[str, int]:
    read_key = "userReportRead" if scope == "user" else "codexReportRead"
    eligible = [report for report in reports if report.get("reportUnreadEligible")]
    return {
        "unread": sum(1 for report in eligible if not report.get(read_key)),
        "read": sum(1 for report in eligible if report.get(read_key)),
        "all": len(eligible),
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/reports", tags=["management"])
def management_list_reports(
    read: str = "unread",
    read_scope: str = Query("user", alias="readScope"),
    reader_thread_id: str = Query("", alias="readerThreadId"),
    issuer_thread_id: str = Query("", alias="issuerThreadId"),
    project: str = "",
    status: str = "all",
    query: str = "",
    limit: int = 200,
) -> dict[str, Any]:
    read_state = parse_report_read_filter(read)
    clean_read_scope = parse_report_read_scope(read_scope if isinstance(read_scope, str) else "user")
    clean_reader_thread_id = str(reader_thread_id or "").strip() if isinstance(reader_thread_id, str) else ""
    statuses = parse_task_status_filter(status)
    clean_issuer = str(issuer_thread_id or "").strip()
    clean_project = str(project or "").strip()
    clean_query = str(query or "").strip()
    all_filtered = TASK_LEDGER.list_reports(
        read_state="all",
        read_scope=clean_read_scope,
        codex_reader_thread_id=clean_reader_thread_id,
        issuer_thread_id=clean_issuer,
        project=clean_project,
        statuses=statuses,
        query=clean_query,
        limit=2000,
    )
    read_key = "userReportRead" if clean_read_scope == "user" else "codexReportRead"
    if read_state == "unread":
        selected = [
            report
            for report in all_filtered
            if report.get("reportUnreadEligible") and not report.get(read_key)
        ]
    elif read_state == "read":
        selected = [report for report in all_filtered if report.get(read_key)]
    else:
        selected = all_filtered
    requested_limit = max(1, min(int(limit or 200), 1000))
    reports = [management_report_payload(report) for report in selected[:requested_limit]]
    all_reports = TASK_LEDGER.list_reports(
        read_state="all",
        read_scope=clean_read_scope,
        codex_reader_thread_id=clean_reader_thread_id,
        limit=2000,
    )
    issuers: dict[str, dict[str, Any]] = {}
    projects: dict[str, int] = {}
    for report in all_reports:
        issuer_id = str(report.get("issuerThreadId") or "")
        issuer_key = issuer_id or f"label:{report.get('issuerKind') or ''}:{report.get('issuerLabel') or ''}"
        issuer = issuers.setdefault(
            issuer_key,
            {
                "threadId": issuer_id,
                "kind": str(report.get("issuerKind") or ""),
                "label": str(report.get("issuerLabel") or "発行者不明"),
                "count": 0,
            },
        )
        issuer["count"] += 1
        project_name = str(report.get("project") or "")
        projects[project_name] = projects.get(project_name, 0) + 1
    return {
        "apiVersion": "management.v1",
        "readFilter": read_state,
        "readScope": clean_read_scope,
        "readerThreadId": clean_reader_thread_id,
        "count": len(reports),
        "matchedCount": len(selected),
        "counts": report_read_counts(all_filtered, clean_read_scope),
        "userCounts": report_read_counts(all_filtered, "user"),
        "codexCounts": report_read_counts(all_filtered, "codex"),
        "globalCounts": report_read_counts(all_reports, clean_read_scope),
        "globalUserCounts": report_read_counts(all_reports, "user"),
        "globalCodexCounts": report_read_counts(all_reports, "codex"),
        "facets": {
            "issuers": sorted(issuers.values(), key=lambda item: (str(item["label"]), str(item["threadId"]))),
            "projects": [
                {"project": name, "count": count}
                for name, count in sorted(projects.items())
                if name
            ],
        },
        "reports": reports,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/reports/read", tags=["management"])
def management_mark_reports_read(request: ManagementReportBulkReadRequest) -> dict[str, Any]:
    requested = list(dict.fromkeys(str(task_id or "").strip() for task_id in request.taskIds if str(task_id or "").strip()))
    if len(requested) > 500:
        raise HTTPException(status_code=400, detail="At most 500 reports can be marked read at once")
    reader_thread_id = str(request.readerThreadId or "").strip()
    if not reader_thread_id:
        raise HTTPException(status_code=400, detail="readerThreadId is required for Codex report read")
    reports, changed_ids = TASK_LEDGER.mark_reports_read(
        requested,
        read_by=str(request.readerLabel or "Codex").strip() or "Codex",
        read_thread_id=reader_thread_id,
    )
    found_ids = {str(report.get("taskId") or "") for report in reports}
    return {
        "apiVersion": "management.v1",
        "status": "read",
        "requestedCount": len(requested),
        "foundCount": len(reports),
        "changedCount": len(changed_ids),
        "changedTaskIds": changed_ids,
        "missingTaskIds": [task_id for task_id in requested if task_id not in found_ids],
        "reports": [management_report_payload(report) for report in reports],
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/reports/user-read", tags=["management"])
def management_mark_reports_user_read(request: ManagementReportBulkUserReadRequest) -> dict[str, Any]:
    requested = list(dict.fromkeys(str(task_id or "").strip() for task_id in request.taskIds if str(task_id or "").strip()))
    if len(requested) > 500:
        raise HTTPException(status_code=400, detail="At most 500 reports can be marked user-read at once")
    reports, changed_ids = TASK_LEDGER.mark_reports_user_read(
        requested,
        read_by=str(request.readerLabel or "Canvasユーザー").strip() or "Canvasユーザー",
        user_id=str(request.userId or "local-user").strip() or "local-user",
    )
    found_ids = {str(report.get("taskId") or "") for report in reports}
    return {
        "apiVersion": "management.v1",
        "status": "user-read",
        "requestedCount": len(requested),
        "foundCount": len(reports),
        "changedCount": len(changed_ids),
        "changedTaskIds": changed_ids,
        "missingTaskIds": [task_id for task_id in requested if task_id not in found_ids],
        "reports": [management_report_payload(report) for report in reports],
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/reports/collect", tags=["management"])
def management_collect_reports(request: ManagementReportCollectRequest) -> dict[str, Any]:
    issuer_thread_id = str(request.issuerThreadId or "").strip()
    if not issuer_thread_id:
        raise HTTPException(status_code=400, detail="issuerThreadId is required for report collection")
    reports = TASK_LEDGER.collect_unread_reports(
        issuer_thread_id=issuer_thread_id,
        read_by=str(request.readerLabel or "Codex").strip() or "Codex",
        read_thread_id=str(request.readerThreadId or issuer_thread_id).strip(),
        project=str(request.project or "").strip(),
        statuses=parse_task_status_filter(request.status),
        limit=max(1, min(int(request.limit or 500), 1000)),
    )
    return {
        "apiVersion": "management.v1",
        "status": "collected",
        "issuerThreadId": issuer_thread_id,
        "count": len(reports),
        "reports": [management_report_payload(report) for report in reports],
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/reports/{{task_id}}/read", tags=["management"])
def management_mark_report_read(task_id: str, request: ManagementReportReadRequest) -> dict[str, Any]:
    reader_thread_id = str(request.readerThreadId or "").strip()
    if not reader_thread_id:
        raise HTTPException(status_code=400, detail="readerThreadId is required for Codex report read")
    report = TASK_LEDGER.get_report(task_id, codex_reader_thread_id=reader_thread_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    reports, changed_ids = TASK_LEDGER.mark_reports_read(
        [task_id],
        read_by=str(request.readerLabel or "Codex").strip() or "Codex",
        read_thread_id=reader_thread_id,
    )
    return {
        "apiVersion": "management.v1",
        "status": "read",
        "changed": task_id in changed_ids,
        "report": management_report_payload(reports[0] if reports else report),
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/reports/{{task_id}}/user-read", tags=["management"])
def management_mark_report_user_read(task_id: str, request: ManagementReportUserReadRequest) -> dict[str, Any]:
    report = TASK_LEDGER.get_report(task_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    reports, changed_ids = TASK_LEDGER.mark_reports_user_read(
        [task_id],
        read_by=str(request.readerLabel or "Canvasユーザー").strip() or "Canvasユーザー",
        user_id=str(request.userId or "local-user").strip() or "local-user",
    )
    return {
        "apiVersion": "management.v1",
        "status": "user-read",
        "changed": task_id in changed_ids,
        "report": management_report_payload(reports[0] if reports else report),
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}", tags=["management"])
def management_get_task(
    task_id: str,
    reader_thread_id: str = Query("", alias="readerThreadId"),
) -> dict[str, Any]:
    clean_reader_thread_id = str(reader_thread_id or "").strip() if isinstance(reader_thread_id, str) else ""
    return {
        "apiVersion": "management.v1",
        "task": management_task_payload(
            management_task_or_404(task_id),
            detail=True,
            codex_reader_thread_id=clean_reader_thread_id,
        ),
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/accept", tags=["management"])
def management_accept_task(task_id: str, request: ManagementTaskDecisionRequest) -> dict[str, Any]:
    task = management_task_payload(management_task_or_404(task_id))
    if task["status"] == "accepted":
        return {"apiVersion": "management.v1", "status": "accepted", "task": task, "changed": False}
    if task["status"] != "completed_unreviewed":
        raise HTTPException(status_code=409, detail="Only completed_unreviewed tasks can be accepted")
    accepted = TASK_LEDGER.record_decision(
        task_id,
        accepted=True,
        decision_by=str(request.reviewerLabel or "Codex管理API").strip() or "Codex管理API",
        decision_thread_id=str(request.reviewerThreadId or "").strip(),
        reason=str(request.reason or "").strip(),
    )
    return {"apiVersion": "management.v1", "status": "accepted", "task": management_task_payload(accepted or task), "changed": True}


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/acknowledgement", tags=["management"])
def management_acknowledge_terminal_task(task_id: str, request: ManagementTaskArchiveRequest) -> dict[str, Any]:
    management_task_or_404(task_id)
    try:
        task, changed = TASK_LEDGER.acknowledge_terminal_task(task_id, actor_label=request.actorLabel or "Canvasユーザー")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"apiVersion": "management.v1", "status": "acknowledged", "changed": changed, "task": management_task_payload(task)}


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/user-achievement", tags=["management"])
def management_set_task_user_achievement(
    task_id: str,
    request: ManagementTaskUserAchievementRequest,
) -> dict[str, Any]:
    task = management_task_payload(management_task_or_404(task_id))
    if request.achieved and not task.get("reportAvailable"):
        raise HTTPException(status_code=409, detail="A final report is required before user achievement can be checked")
    try:
        updated, changed = TASK_LEDGER.set_user_achievement(
            task_id,
            achieved=bool(request.achieved),
            actor_label=str(request.actorLabel or "Canvasユーザー").strip() or "Canvasユーザー",
            actor_thread_id=str(request.actorThreadId or "").strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    achievement_task = updated or task
    archive_result = None
    if changed:
        try:
            archive_result = auto_archive_for_achievement(STORE, TASK_LEDGER, achievement_task)
        except (KeyError, ValueError) as exc:
            log_server_event(
                "error",
                "world-archive-achievement-hook-failed",
                {
                    "taskId": task_id,
                    "project": achievement_task.get("project"),
                    "file": achievement_task.get("file"),
                    "error": repr(exc),
                },
            )
    return {
        "apiVersion": "management.v1",
        "status": "user_achieved" if request.achieved else "user_unconfirmed",
        "changed": changed,
        "task": management_task_payload(achievement_task),
        "archive": archive_result,
    }


@app.get(f"{MANAGEMENT_API_PREFIX}/task-archive-settings", tags=["management"])
def management_get_task_archive_settings() -> dict[str, Any]:
    return {"apiVersion": "management.v1", "settings": TASK_LEDGER.archive_settings()}


@app.post(f"{MANAGEMENT_API_PREFIX}/task-archive-settings", tags=["management"])
def management_set_task_archive_settings(
    request: ManagementTaskArchiveSettingsRequest,
) -> dict[str, Any]:
    try:
        settings = TASK_LEDGER.set_archive_delay(
            int(request.delaySeconds),
            actor_label=str(request.actorLabel or "Canvasユーザー").strip() or "Canvasユーザー",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    catch_up = process_due_task_archives(source="delay-setting")
    return {
        "apiVersion": "management.v1",
        "status": "updated",
        "settings": settings,
        "catchUp": catch_up,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/archive", tags=["management"])
def management_archive_task(task_id: str, request: ManagementTaskArchiveRequest) -> dict[str, Any]:
    management_task_or_404(task_id)
    try:
        task, changed = TASK_LEDGER.archive_task(
            task_id,
            actor_label=str(request.actorLabel or "Canvasユーザー").strip() or "Canvasユーザー",
            automatic=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    world_result = auto_archive_for_achievement(STORE, TASK_LEDGER, task or {}) if changed else None
    return {
        "apiVersion": "management.v1",
        "status": "archived",
        "changed": changed,
        "task": management_task_payload(task or management_task_or_404(task_id)),
        "world": world_result,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/restore", tags=["management"])
def management_restore_task(task_id: str, request: ManagementTaskArchiveRequest) -> dict[str, Any]:
    original = management_task_or_404(task_id)
    task, changed = TASK_LEDGER.restore_task(
        task_id,
        actor_label=str(request.actorLabel or "Canvasユーザー").strip() or "Canvasユーザー",
    )
    world_result = None
    if changed:
        try:
            world_result = restore_world(
                STORE,
                str(original.get("project") or ""),
                str(original.get("file") or ""),
                str(original.get("agentId") or ""),
                actor_label=str(request.actorLabel or "Canvasユーザー").strip() or "Canvasユーザー",
            )
        except (KeyError, ValueError) as exc:
            log_server_event(
                "warn",
                "task-restore-world-hook-failed",
                {"taskId": task_id, "error": repr(exc)},
            )
    return {
        "apiVersion": "management.v1",
        "status": "restored",
        "changed": changed,
        "task": management_task_payload(task or original),
        "world": world_result,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/return", tags=["management"])
def management_return_task(task_id: str, request: ManagementTaskReturnRequest) -> dict[str, Any]:
    task = management_task_payload(management_task_or_404(task_id))
    reason = str(request.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Return reason is required")
    if task["status"] not in {"completed_unreviewed", "failed", "accepted", "returned"}:
        raise HTTPException(status_code=409, detail="Task is not ready for an unmet decision")
    returned = TASK_LEDGER.record_decision(
        task_id,
        accepted=False,
        decision_by=str(request.reviewerLabel or "Codex管理API").strip() or "Codex管理API",
        decision_thread_id=str(request.reviewerThreadId or "").strip(),
        reason=reason,
    )
    followup = None
    followup_text = str(request.followupText or "").strip()
    if followup_text:
        followup = management_message_agent(
            task["agentId"],
            ManagementAgentMessageRequest(
                project=task["project"],
                file=task["file"],
                text=followup_text,
                conversationId=task.get("conversationId"),
                waitForReply=bool(request.waitForReply),
                displayInCanvas=bool(request.displayInCanvas),
                issuerThreadId=str(request.reviewerThreadId or "").strip(),
                issuerKind="reviewer",
                issuerLabel=str(request.reviewerLabel or "Codex管理API").strip() or "Codex管理API",
                parentTaskId=task_id,
                registerWorkDirective=bool(request.registerWorkDirective),
                workDirectiveMode=str(request.workDirectiveMode or "shadow"),
                completionCondition=str(request.completionCondition or ""),
            ),
        )
    return {
        "apiVersion": "management.v1",
        "status": "returned",
        "task": management_task_payload(returned or task),
        "followup": followup,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/followups", tags=["management"])
def management_followup_task(task_id: str, request: ManagementTaskFollowupRequest) -> dict[str, Any]:
    task = management_task_or_404(task_id)
    text = str(request.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Follow-up text is required")
    result = management_message_agent(
        task["agentId"],
        ManagementAgentMessageRequest(
            project=task["project"],
            file=task["file"],
            text=text,
            conversationId=task.get("conversationId"),
            waitForReply=bool(request.waitForReply),
            displayInCanvas=bool(request.displayInCanvas),
            issuerThreadId=str(request.reviewerThreadId or "").strip(),
            issuerKind="reviewer",
            issuerLabel=str(request.reviewerLabel or "Codex管理API").strip() or "Codex管理API",
            parentTaskId=task_id,
            registerWorkDirective=bool(request.registerWorkDirective),
            workDirectiveMode=str(request.workDirectiveMode or "shadow"),
            completionCondition=str(request.completionCondition or ""),
        ),
    )
    return {"apiVersion": "management.v1", "status": result.get("status"), "parentTaskId": task_id, "followup": result}


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/cancel", tags=["management"])
def management_cancel_task(task_id: str, request: ManagementTaskCancelRequest) -> dict[str, Any]:
    task = management_task_payload(management_task_or_404(task_id))
    reason = str(request.reason or "task ledger requested cancellation").strip()
    log_details = {
        "targetKind": "task",
        "targetId": task_id,
        "project": STORE.safe_project_name(task["project"]),
        "nodeId": task.get("agentId"),
        "conversationId": task.get("conversationId"),
    }
    if task["status"] == "queued" and task.get("agentRunId") is None:
        cancelled = TASK_LEDGER.update_status(task_id, "cancelled", error_text=reason, reason=reason, event_type="cancelled")
        log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "cancelled", "reason": reason})
        return {
            "apiVersion": "management.v1",
            "status": "cancelled",
            "cancelled": True,
            "targetKind": "task",
            "targetId": task_id,
            "task": management_task_payload(cancelled or task),
        }
    if task["status"] not in {"running", "stalled"} or task.get("agentRunId") is None:
        log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "not-actionable", "reason": reason})
        return {
            "apiVersion": "management.v1",
            "status": task["status"],
            "cancelled": False,
            "targetKind": "task",
            "targetId": task_id,
            "task": task,
        }
    run_id = int(task["agentRunId"])
    run = STORE.get_agent_run(task["project"], run_id)
    if run is not None and str(run.get("status") or "") in {
        "starting",
        "running",
        "retrying",
        "recovery",
        "finalizing",
        "stalled",
    }:
        result = management_cancel_run(
            run_id,
            ManagementCancelRunRequest(project=task["project"], file=task["file"], reason=reason),
        )
        if not bool(result.get("cancelled")):
            current_task = TASK_LEDGER.get_task(task_id) or task
            log_server_event(
                "warn",
                "conversation-cancel-target-result",
                {**log_details, "result": "run-cancel-not-confirmed", "reason": reason},
            )
            return {
                "apiVersion": "management.v1",
                "status": current_task.get("status"),
                "cancelled": False,
                "targetKind": "task",
                "targetId": task_id,
                "task": management_task_payload(current_task),
                "runCancellation": result,
            }
        updated = TASK_LEDGER.get_task(task_id) or task
        log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "cancelled-with-run", "reason": reason})
        return {
            "apiVersion": "management.v1",
            "status": "cancelled",
            "cancelled": True,
            "targetKind": "task",
            "targetId": task_id,
            "task": management_task_payload(updated or task),
            "runCancellation": result,
        }
    task_only_target = delegated_task_only_cancel_target(task["project"], task["file"], {
        "taskId": task_id,
        "taskStatus": task["status"],
        "powanId": task.get("agentId"),
        "conversationId": task.get("conversationId"),
    })
    if task_only_target is None:
        log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "not-actionable", "reason": reason})
        return {
            "apiVersion": "management.v1",
            "status": task["status"],
            "cancelled": False,
            "targetKind": "task",
            "targetId": task_id,
            "task": task,
        }
    # The selected delegated parent's own projected task is the only state
    # changed here.  Do not cancel children, dispatch sessions, or pending work.
    updated = TASK_LEDGER.update_status(task_id, "cancelled", error_text=reason, reason=reason, event_type="cancelled")
    log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "task-only-cancelled", "reason": reason})
    return {
        "apiVersion": "management.v1",
        "status": "completed",
        "cancelled": True,
        "targetKind": "task",
        "targetId": task_id,
        "taskOnly": True,
        "task": management_task_payload(updated or task),
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/tasks/{{task_id}}/reconcile", tags=["management"])
def management_reconcile_task(task_id: str) -> dict[str, Any]:
    task = management_task_or_404(task_id)
    run_id = task.get("agentRunId")
    if run_id is None:
        return {"apiVersion": "management.v1", "status": task.get("status"), "task": management_task_payload(task)}
    reconcile_running_agent_runs(
        task["project"],
        task["file"],
        node_id=task.get("agentId"),
        conversation_id=task.get("conversationId"),
    )
    refreshed = TASK_LEDGER.get_task(task_id) or task
    return {
        "apiVersion": "management.v1",
        "status": refreshed.get("status"),
        "stallThresholdSeconds": CODEX_STALL_SECONDS,
        "task": management_task_payload(refreshed, detail=True),
    }


def management_run_payloads(project: str, file: str, status: str, limit: int) -> list[dict[str, Any]]:
    document = management_agent_document(project, file)
    clean_status = str(status or "running").strip().lower()
    if clean_status == "running":
        runs = actual_active_agent_runs(project, file)
    else:
        runs = STORE.list_agent_runs(project, file, status="" if clean_status == "all" else clean_status, limit=limit)
    labels = {str(node.get("id") or ""): mode_node_label(node, agent_mode=True) for node in document_nodes(document)}
    return [{**run, "agentId": run.get("powanId"), "agentName": labels.get(str(run.get("powanId") or ""), "")} for run in runs[: max(1, min(int(limit or 100), 500))]]


@app.get(f"{MANAGEMENT_API_PREFIX}/runs", tags=["management"])
def management_list_runs(
    project: str,
    file: str = DEFAULT_FILE,
    status: str = "running",
    limit: int = 100,
) -> dict[str, Any]:
    runs = management_run_payloads(project, file, status, limit)
    return {
        "apiVersion": "management.v1",
        "project": STORE.safe_project_name(project),
        "file": STORE.safe_powan_name(file),
        "statusFilter": status,
        "count": len(runs),
        "runs": runs,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/runs/{{run_id}}/reconcile", tags=["management"])
def management_reconcile_run(run_id: int, request: ManagementReconcileRunRequest) -> dict[str, Any]:
    run = STORE.get_agent_run(request.project, int(run_id))
    if run is None or STORE.safe_powan_name(str(run.get("documentName") or DEFAULT_FILE)) != STORE.safe_powan_name(request.file):
        raise HTTPException(status_code=404, detail="Run not found")
    reconcile_running_agent_runs(
        request.project,
        request.file,
        node_id=str(run.get("powanId") or ""),
        conversation_id=int(run["conversationId"]) if run.get("conversationId") is not None else None,
    )
    refreshed = STORE.get_agent_run(request.project, int(run_id)) or run
    return {
        "apiVersion": "management.v1",
        "status": refreshed.get("status"),
        "stallThresholdSeconds": CODEX_STALL_SECONDS,
        "run": refreshed,
    }


@app.post(f"{MANAGEMENT_API_PREFIX}/runs/{{run_id}}/cancel", tags=["management"])
def management_cancel_run(run_id: int, request: ManagementCancelRunRequest) -> dict[str, Any]:
    document = management_agent_document(request.project, request.file)
    run = STORE.get_agent_run(request.project, int(run_id))
    if run is None or STORE.safe_powan_name(str(run.get("documentName") or DEFAULT_FILE)) != STORE.safe_powan_name(request.file):
        raise HTTPException(status_code=404, detail="Run not found")
    node_id = str(run.get("powanId") or "")
    reason = str(request.reason or "management api requested cancellation").strip()
    log_details = {
        "targetKind": "run",
        "targetId": int(run_id),
        "project": STORE.safe_project_name(request.project),
        "nodeId": node_id,
        "conversationId": int(run["conversationId"]) if run.get("conversationId") is not None else None,
    }
    if str(run.get("status") or "") not in {"starting", "running", "retrying", "recovery", "finalizing", "stalled"}:
        log_server_event("info", "conversation-cancel-target-result", {**log_details, "result": "run-already-ended", "reason": reason})
        return {
            "apiVersion": "management.v1",
            "status": run.get("status"),
            "cancelled": False,
            "targetKind": "run",
            "targetId": int(run_id),
            "run": run,
        }
    bridge_result = CODEX_BRIDGE.cancel(
        project=STORE.safe_project_name(request.project),
        document_name=STORE.safe_powan_name(request.file),
        node_id=node_id,
        run_id=int(run_id),
    )
    bridge_cancelled = bool(bridge_result.get("cancelled"))
    recorded_pid = recorded_agent_run_pid(run)
    pid = bridge_result.get("pid") if bridge_cancelled else recorded_pid
    kill_info: dict[str, Any] = {}
    if bridge_cancelled:
        kill_info = bridge_result
    elif recorded_pid is not None:
        kill_info = terminate_owned_agent_run_process(run, recorded_pid)
    cancelled_run = cancel_codex_run_state(
        project=request.project,
        file=request.file,
        run=run,
        reason=reason,
        pid=int(pid) if pid is not None else None,
        source="management-api-cancel",
    )
    cancelled_run = STORE.get_agent_run(request.project, int(run_id)) or cancelled_run
    cancellation_confirmed = codex_run_cancel_is_committed(cancelled_run)
    cancelled_dispatches = (
        STORE.cancel_child_command_dispatches_for_run(
            request.project,
            request.file,
            node_id,
            int(run["conversationId"]) if run.get("conversationId") is not None else None,
            reason,
        )
        if cancellation_confirmed
        else []
    )
    pending_cancelled = (
        cancel_pending_codex_messages_for_nodes(request.project, request.file, {node_id}, reason)
        if cancellation_confirmed
        else 0
    )
    if cancellation_confirmed:
        receiver_label = powan_label_from_document(document, node_id)
        log_powan_work_status(
            "cancelled",
            project=request.project,
            file=request.file,
            source="management-api",
            sender_id=None,
            sender_label="Codex管理API",
            receiver_id=node_id,
            receiver_label=receiver_label,
            conversation_id=int(run["conversationId"]) if run.get("conversationId") is not None else None,
            extra={"runId": int(run_id), "reason": reason},
        )
    log_server_event(
        "info",
        "conversation-cancel-target-result",
        {
            **log_details,
            "result": "cancelled" if cancellation_confirmed else "not-confirmed",
            "reason": reason,
            "dbStatus": cancelled_run.get("status"),
            "terminalEvent": cancelled_run.get("terminalEvent"),
            "bridgeCancelled": bridge_cancelled,
        },
    )
    return {
        "apiVersion": "management.v1",
        "status": cancelled_run.get("status"),
        "cancelled": cancellation_confirmed,
        "targetKind": "run",
        "targetId": int(run_id),
        "runId": int(run_id),
        "agentId": node_id,
        "pid": int(pid) if pid is not None else None,
        "bridge": bridge_result,
        "kill": kill_info,
        "terminalEvent": cancelled_run.get("terminalEvent"),
        "run": cancelled_run,
        "pendingCancelled": pending_cancelled,
        "dispatchesCancelled": len(cancelled_dispatches),
    }


def management_sse_frame(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


@app.get(f"{MANAGEMENT_API_PREFIX}/events", tags=["management"])
def management_events(project: str, file: str = DEFAULT_FILE, after: int = 0) -> StreamingResponse:
    management_agent_document(project, file)
    safe_project = STORE.safe_project_name(project)
    safe_file = STORE.safe_powan_name(file)
    subscriber: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
    with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
        CONVERSATION_EVENT_SUBSCRIBERS.add(subscriber)

    def event_stream() -> Iterator[str]:
        work_cursor = max(0, int(after or 0))
        last_ping = time.monotonic()
        try:
            yield management_sse_frame(
                "ready",
                {"type": "management.ready", "project": safe_project, "file": safe_file, "after": work_cursor},
            )
            while True:
                try:
                    payload = subscriber.get(timeout=0.5)
                except queue.Empty:
                    payload = None
                if payload and payload.get("project") == safe_project and payload.get("file") == safe_file:
                    yield management_sse_frame("conversation", {"type": "conversation.message", **payload})
                with POWAN_WORK_EVENT_LOCK:
                    work_events = [
                        dict(event)
                        for event in POWAN_WORK_EVENTS
                        if int(event.get("sequence") or 0) > work_cursor
                        and event.get("project") == safe_project
                        and event.get("file") == safe_file
                    ]
                for work_event in work_events:
                    work_cursor = max(work_cursor, int(work_event.get("sequence") or 0))
                    yield management_sse_frame("work", {"type": "agent.work", **work_event})
                if time.monotonic() - last_ping >= 15:
                    last_ping = time.monotonic()
                    yield ": ping\n\n"
        finally:
            with CONVERSATION_EVENT_SUBSCRIBERS_LOCK:
                CONVERSATION_EVENT_SUBSCRIBERS.discard(subscriber)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get(f"{MANAGEMENT_API_PREFIX}/discord/bindings", tags=["management"])
def management_list_discord_bindings() -> dict[str, Any]:
    bindings = load_app_settings().get("discordBindings") or []
    return {"apiVersion": "management.v1", "count": len(bindings), "bindings": bindings}


@app.post(f"{MANAGEMENT_API_PREFIX}/discord/bindings", tags=["management"])
def management_upsert_discord_binding(request: DiscordBindingRequest) -> dict[str, Any]:
    document = management_agent_document(request.project, request.file)
    agent = document_node(document, request.agentId)
    now = datetime.now().isoformat(timespec="milliseconds")
    incoming = normalize_discord_binding(base_model_payload(request))
    if incoming is None:
        raise HTTPException(status_code=400, detail="channelId is required")
    incoming["project"] = STORE.safe_project_name(request.project)
    incoming["file"] = STORE.safe_powan_name(request.file)
    incoming["agentId"] = str(agent.get("id") or "")
    incoming["updatedAt"] = now
    selector_key = discord_binding_selector_key(incoming)
    with APP_SETTINGS_LOCK:
        settings = load_app_settings()
        bindings = list(settings.get("discordBindings") or [])
        existing = next((item for item in bindings if discord_binding_selector_key(item) == selector_key), None)
        if existing:
            incoming["id"] = existing.get("id") or incoming["id"]
            incoming["createdAt"] = existing.get("createdAt") or now
            bindings = [item for item in bindings if discord_binding_selector_key(item) != selector_key]
        else:
            incoming["createdAt"] = now
        bindings.append(incoming)
        settings["discordBindings"] = normalize_discord_bindings(bindings)
        save_app_settings(settings)
    return {"apiVersion": "management.v1", "status": "saved", "binding": incoming}


@app.delete(f"{MANAGEMENT_API_PREFIX}/discord/bindings/{{binding_id}}", tags=["management"])
def management_delete_discord_binding(binding_id: str) -> dict[str, Any]:
    clean_id = str(binding_id or "").strip()
    with APP_SETTINGS_LOCK:
        settings = load_app_settings()
        bindings = list(settings.get("discordBindings") or [])
        kept = [binding for binding in bindings if str(binding.get("id") or "") != clean_id]
        if len(kept) == len(bindings):
            raise HTTPException(status_code=404, detail="Discord binding not found")
        settings["discordBindings"] = kept
        save_app_settings(settings)
    return {"apiVersion": "management.v1", "status": "deleted", "bindingId": clean_id}


@app.post("/api/logs/client")
def write_client_logs(batch: ClientLogBatch) -> dict[str, int]:
    if not batch.entries:
        return {"written": 0}
    entries: list[dict[str, Any]] = []
    for raw_entry in batch.entries[:500]:
        entry = sanitize_structured_log_entry(raw_entry, client_entry=True)
        requested_source = entry.get("source")
        entry["source"] = "client"
        if requested_source:
            entry["clientSource"] = requested_source
        entries.append(entry)
    written = write_log_entries(entries)
    return {"written": written}


@app.post("/api/shutdown")
def shutdown_app(request: ShutdownRequest) -> dict[str, Any]:
    pids = shutdown_target_pids()
    log_server_event("info", "shutdown-requested", {"reason": request.reason, "targetPids": pids})
    threading.Thread(target=shutdown_later, args=(pids,), daemon=True).start()
    return {"status": "shutting down", "targetPids": pids}


@app.post("/api/restart")
def restart_app(request: RestartRequest) -> dict[str, Any]:
    pids = shutdown_target_pids()
    settings = load_app_settings()
    visible_console = bool(settings["restartVisibleConsole"] if request.visibleConsole is None else request.visibleConsole)
    log_server_event(
        "info",
        "restart-requested",
        {
            "reason": request.reason,
            "targetPids": pids,
            "visibleConsole": visible_console,
            "visibleConsoleSource": "settings" if request.visibleConsole is None else "request",
        },
    )
    threading.Thread(target=restart_later, args=(pids, visible_console), daemon=True).start()
    return {"status": "restarting", "targetPids": pids, "visibleConsole": visible_console}
