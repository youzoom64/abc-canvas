(function initPowanMultiDragGeometry(root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.powanMultiDragGeometry = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function createPowanMultiDragGeometry() {
  function finite(value, fallback = 0) {
    const number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function normalizeRootIds(ids, parentOf) {
    const ordered = [];
    const selected = new Set();
    for (const rawId of ids || []) {
      const id = String(rawId || "");
      if (!id || selected.has(id)) {
        continue;
      }
      selected.add(id);
      ordered.push(id);
    }
    return ordered.filter((id) => {
      const seen = new Set([id]);
      let parentId = parentOf(id);
      while (parentId && !seen.has(parentId)) {
        if (selected.has(parentId)) {
          return false;
        }
        seen.add(parentId);
        parentId = parentOf(parentId);
      }
      return true;
    });
  }

  function mergedBounds(entries) {
    let minX = Number.NEGATIVE_INFINITY;
    let maxX = Number.POSITIVE_INFINITY;
    let minY = Number.NEGATIVE_INFINITY;
    let maxY = Number.POSITIVE_INFINITY;
    for (const entry of entries || []) {
      const bounds = entry?.screenBounds || {};
      minX = Math.max(minX, finite(bounds.minX, Number.NEGATIVE_INFINITY));
      maxX = Math.min(maxX, finite(bounds.maxX, Number.POSITIVE_INFINITY));
      minY = Math.max(minY, finite(bounds.minY, Number.NEGATIVE_INFINITY));
      maxY = Math.min(maxY, finite(bounds.maxY, Number.POSITIVE_INFINITY));
    }
    if (minX > maxX) {
      minX = 0;
      maxX = 0;
    }
    if (minY > maxY) {
      minY = 0;
      maxY = 0;
    }
    return { minX, maxX, minY, maxY };
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, finite(value)));
  }

  function clampScreenDelta(entries, delta) {
    const bounds = mergedBounds(entries);
    return {
      x: clamp(delta?.x, bounds.minX, bounds.maxX),
      y: clamp(delta?.y, bounds.minY, bounds.maxY),
      bounds,
    };
  }

  function positionForEntry(entry, screenDelta) {
    const scale = Math.max(0.0001, finite(entry?.screenScale, 1));
    return {
      x: finite(entry?.startX) + finite(screenDelta?.x) / scale,
      y: finite(entry?.startY) + finite(screenDelta?.y) / scale,
    };
  }

  return {
    clampScreenDelta,
    mergedBounds,
    normalizeRootIds,
    positionForEntry,
  };
});
