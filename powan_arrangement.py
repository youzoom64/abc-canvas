from __future__ import annotations

import math
from typing import Any, Iterable


WORKSPACE_SIZE = 10_000
WORKSPACE_ORIGIN_X = 5_000
WORKSPACE_ORIGIN_Y = 5_000
INTERIOR_STAGE_WIDTH = 560
INTERIOR_STAGE_HEIGHT = 360
NESTED_LAYER_INSET = 14
SHARED_ARRANGEMENT_CORE = "powan_arrangement.arrange_worlds"


def _number(value: Any, fallback: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def _clamp(value: float, minimum: float, maximum: float) -> float:
    if maximum < minimum:
        return minimum
    return min(maximum, max(minimum, value))


def _js_round(value: float) -> int:
    """Match JavaScript Math.round, including negative half values."""
    return math.floor(value + 0.5)


def _scaled_size(size: dict[str, int], scale: float) -> dict[str, int]:
    factor = _clamp(_number(scale, 1.0), 0.3, 2.5)
    return {
        "width": _js_round(size["width"] * factor),
        "height": _js_round(size["height"] * factor),
    }


def _world_child_size(count: int, scale: float) -> dict[str, int]:
    if count <= 1:
        size = {"width": 300, "height": 180}
    elif count <= 4:
        size = {"width": 220, "height": 132}
    elif count <= 9:
        size = {"width": 180, "height": 112}
    else:
        size = {"width": 150, "height": 96}
    return _scaled_size(size, scale)


def _nested_child_size(count: int, scale: float) -> dict[str, int]:
    if count <= 1:
        size = {"width": 150, "height": 58}
    elif count <= 4:
        size = {"width": 96, "height": 38}
    elif count <= 9:
        size = {"width": 72, "height": 30}
    else:
        size = {"width": 58, "height": 24}
    return _scaled_size(size, scale)


def _anchors(count: int, spacing: float) -> list[dict[str, float]]:
    if count <= 1:
        return [{"x": 0.5, "y": 0.5}]
    spacing_scale = _clamp(_number(spacing, 1.0), 0.3, 3.0)
    radius = _clamp((0.34 if count <= 4 else 0.38) * spacing_scale, 0.12, 0.86)
    return [
        {
            "x": 0.5 + math.cos(-math.pi / 2 - math.pi / count + math.pi * 2 * index / count) * radius,
            "y": 0.5 + math.sin(-math.pi / 2 - math.pi / count + math.pi * 2 * index / count) * radius,
        }
        for index in range(count)
    ]


def _arrange_radially(
    area: dict[str, float],
    count: int,
    size: dict[str, int],
    spacing: float,
) -> list[dict[str, int]]:
    placements: list[dict[str, int]] = []
    for anchor in _anchors(count, spacing):
        center_x = area["x"] + area["width"] * anchor["x"]
        center_y = area["y"] + area["height"] * anchor["y"]
        placements.append(
            {
                "x": _js_round(center_x - size["width"] / 2),
                "y": _js_round(center_y - size["height"] / 2),
                "width": _js_round(size["width"]),
                "height": _js_round(size["height"]),
            }
        )
    return placements


def _clamp_world_layout(layout: dict[str, Any]) -> dict[str, Any]:
    width = max(1, _number(layout.get("width"), 260.0))
    height = max(1, _number(layout.get("height"), 150.0))
    rounded_width = _js_round(width)
    rounded_height = _js_round(height)
    x = _js_round(
        _clamp(
            _number(layout.get("x"), WORKSPACE_ORIGIN_X - width / 2),
            0,
            max(0, WORKSPACE_SIZE - width),
        )
    )
    y = _js_round(
        _clamp(
            _number(layout.get("y"), WORKSPACE_ORIGIN_Y - height / 2),
            0,
            max(0, WORKSPACE_SIZE - height),
        )
    )
    return {**layout, "x": x, "y": y, "width": rounded_width, "height": rounded_height}


def _node_layout(node: dict[str, Any]) -> dict[str, float]:
    layout = node.get("layout") if isinstance(node.get("layout"), dict) else {}
    return {
        "x": _number(layout.get("x")),
        "y": _number(layout.get("y")),
        "width": _number(layout.get("width"), 260.0),
        "height": _number(layout.get("height"), 150.0),
    }


def _root_world_area() -> dict[str, float]:
    return {
        "x": WORKSPACE_ORIGIN_X - INTERIOR_STAGE_WIDTH / 2,
        "y": WORKSPACE_ORIGIN_Y - INTERIOR_STAGE_HEIGHT / 2,
        "width": INTERIOR_STAGE_WIDTH,
        "height": INTERIOR_STAGE_HEIGHT,
    }


def _parent_nested_area(parent: dict[str, Any]) -> dict[str, float]:
    layout = _node_layout(parent)
    return {
        "x": 0,
        "y": 0,
        "width": max(56, layout["width"] - NESTED_LAYER_INSET * 2),
        "height": max(40, layout["height"] - NESTED_LAYER_INSET * 2),
    }


def _active_nodes(document: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = document.setdefault("nodes", [])
    if not isinstance(nodes, list):
        raise ValueError("Powan document nodes must be a list")
    return [node for node in nodes if isinstance(node, dict) and not node.get("archived")]


def _ordered_children(
    parent_id: str | None,
    active_nodes: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    if parent_id is None:
        return [
            node
            for node in active_nodes
            if not str(node.get("parent") or "") or str(node.get("parent") or "") not in by_id
        ]
    parent = by_id[parent_id]
    ordered_ids: list[str] = []
    for child_id in parent.get("children") or []:
        clean_id = str(child_id or "")
        child = by_id.get(clean_id)
        if child is not None and str(child.get("parent") or "") == parent_id and clean_id not in ordered_ids:
            ordered_ids.append(clean_id)
    for node in active_nodes:
        node_id = str(node.get("id") or "")
        if str(node.get("parent") or "") == parent_id and node_id and node_id not in ordered_ids:
            ordered_ids.append(node_id)
    parent["children"] = ordered_ids
    return [by_id[node_id] for node_id in ordered_ids]


def _arranged_node_payload(node: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(node.get("id") or ""),
        "parentId": str(node.get("parent") or "") or None,
        "layout": dict(node.get("layout") or {}),
        "nestedLayoutByParent": {
            str(parent_id): dict(layout)
            for parent_id, layout in (node.get("nestedLayoutByParent") or {}).items()
            if isinstance(layout, dict)
        },
        "userSized": bool(node.get("userSized")),
    }


def arrange_worlds(
    document: dict[str, Any],
    world_parent_ids: Iterable[str | None],
    *,
    recursive: bool = True,
    spacing: float = 1.0,
    world_size_scale: float = 1.0,
    nested_size_scale: float = 1.0,
    source: str = "arrange-world",
) -> dict[str, Any]:
    """Canonical layout core used by UI, APIs, CLI, and creation auto-arrange."""
    active_nodes = _active_nodes(document)
    by_id = {
        str(node.get("id") or ""): node
        for node in active_nodes
        if str(node.get("id") or "")
    }
    requested: list[str | None] = []
    for raw_parent_id in world_parent_ids:
        parent_id = str(raw_parent_id or "").strip() or None
        if parent_id is not None and parent_id not in by_id:
            raise KeyError(f"Powan not found: {parent_id}")
        if parent_id not in requested:
            requested.append(parent_id)
    if not requested:
        requested = [None]

    visited: set[str | None] = set()
    requested_set = set(requested)
    groups: list[dict[str, Any]] = []
    arranged_ids: list[str] = []
    arranged_nodes: list[dict[str, Any]] = []

    def arrange_group(parent_id: str | None) -> None:
        if parent_id in visited:
            return
        visited.add(parent_id)
        parent = by_id.get(parent_id) if parent_id else None
        children = _ordered_children(parent_id, active_nodes, by_id)
        child_ids = [str(child.get("id") or "") for child in children]
        if children:
            world_layouts = _arrange_radially(
                _root_world_area(),
                len(children),
                _world_child_size(len(children), world_size_scale),
                spacing,
            )
            nested_layouts = (
                _arrange_radially(
                    _parent_nested_area(parent),
                    len(children),
                    _nested_child_size(len(children), nested_size_scale),
                    spacing,
                )
                if parent is not None
                else []
            )
            for index, child in enumerate(children):
                child["layout"] = _clamp_world_layout(world_layouts[index])
                child["userSized"] = True
                if parent_id is not None:
                    nested_by_parent = child.setdefault("nestedLayoutByParent", {})
                    if not isinstance(nested_by_parent, dict):
                        nested_by_parent = {}
                        child["nestedLayoutByParent"] = nested_by_parent
                    nested_by_parent[parent_id] = nested_layouts[index]
                arranged_ids.append(child_ids[index])
                arranged_nodes.append(_arranged_node_payload(child))
        if child_ids or parent_id in requested_set:
            groups.append(
                {
                    "worldParentId": parent_id,
                    "parentId": parent_id,
                    "arrangedCount": len(child_ids),
                    "arrangedIds": child_ids,
                }
            )
        if recursive:
            for child_id in child_ids:
                arrange_group(child_id)

    for requested_parent_id in requested:
        arrange_group(requested_parent_id)

    return {
        "status": "arranged",
        "source": source,
        "sharedCore": SHARED_ARRANGEMENT_CORE,
        "recursive": bool(recursive),
        "worldParentId": requested[0] if len(requested) == 1 else None,
        "worldParentIds": requested,
        "arrangedCount": len(arranged_ids),
        "arrangedIds": arranged_ids,
        "groups": groups,
        "arranged": arranged_nodes,
    }
