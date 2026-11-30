(function initPowanDropFeedback(root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.powanDropFeedback = api;
    api.install(root);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function createPowanDropFeedback() {
  const TARGET_SELECTOR = ".nested-preview-meaning, .nested-meaning, .node";
  const ACCEPTED_LABEL = "ここに入れる";
  const REJECTED_LABEL = "ここには入れない";
  const controllers = new WeakMap();

  function targetElement(element) {
    return element?.closest?.(TARGET_SELECTOR) || null;
  }

  function candidateElements(elements, sourceId = null) {
    const candidates = [];
    const seen = new Set();
    for (const element of elements || []) {
      const target = targetElement(element);
      const id = String(target?.dataset?.id || "");
      if (!target || !id || id === String(sourceId || "") || seen.has(target)) {
        continue;
      }
      if (target.classList?.contains?.("hidden-meaning")) {
        continue;
      }
      seen.add(target);
      candidates.push(target);
    }
    return candidates;
  }

  function decide(elements, sourceId, isCandidate, currentParentId = null) {
    const candidates = candidateElements(elements, sourceId)
      .filter((target) => target.dataset.id !== currentParentId);
    const accepted = candidates.find((target) => Boolean(isCandidate?.(target, sourceId))) || null;
    if (accepted) {
      return { status: "accepted", target: accepted, label: ACCEPTED_LABEL };
    }
    if (candidates[0]) {
      return { status: "rejected", target: candidates[0], label: REJECTED_LABEL };
    }
    return { status: "none", target: null, label: "" };
  }

  function multiDragActive(dragState, documentRef) {
    if (dragState?.multiDrag || dragState?.groupDrag || dragState?.isMultiDrag) {
      return true;
    }
    if (Array.isArray(dragState?.entries) && dragState.entries.length > 1) {
      return true;
    }
    const marked = documentRef?.querySelectorAll?.(".multi-dragging") || [];
    return marked.length > 1;
  }

  function createOverlay(documentRef, className) {
    const element = documentRef.createElement("div");
    element.className = className;
    element.hidden = true;
    element.setAttribute?.("aria-hidden", "true");
    documentRef.body.appendChild(element);
    return element;
  }

  function controller(documentRef) {
    if (!documentRef) {
      return null;
    }
    if (controllers.has(documentRef)) {
      return controllers.get(documentRef);
    }
    const value = {
      target: null,
      status: "none",
      ring: createOverlay(documentRef, "drop-feedback-ring"),
      label: createOverlay(documentRef, "drop-feedback-label"),
    };
    controllers.set(documentRef, value);
    return value;
  }

  function removeTargetClasses(target) {
    target?.classList?.remove?.("drop-target", "drop-target-accept", "drop-target-reject");
  }

  function positionOverlay(value) {
    if (!value?.target?.getBoundingClientRect) {
      return;
    }
    const rect = value.target.getBoundingClientRect();
    const padding = value.status === "accepted" ? 8 : 6;
    const width = Math.max(42, Number(rect.width || 0) + padding * 2);
    const height = Math.max(32, Number(rect.height || 0) + padding * 2);
    const left = Number(rect.left || 0) + Number(rect.width || 0) / 2 - width / 2;
    const top = Number(rect.top || 0) + Number(rect.height || 0) / 2 - height / 2;
    Object.assign(value.ring.style, {
      left: `${Math.round(left)}px`,
      top: `${Math.round(top)}px`,
      width: `${Math.round(width)}px`,
      height: `${Math.round(height)}px`,
    });
    Object.assign(value.label.style, {
      left: `${Math.round(Number(rect.left || 0) + Number(rect.width || 0) / 2)}px`,
      top: `${Math.round(Math.max(8, Number(rect.top || 0) - 34))}px`,
    });
  }

  function clear(documentRef) {
    const value = controller(documentRef);
    if (!value) {
      return;
    }
    removeTargetClasses(value.target);
    documentRef.querySelectorAll?.(".drop-target, .drop-target-accept, .drop-target-reject")
      ?.forEach?.((element) => removeTargetClasses(element));
    value.target = null;
    value.status = "none";
    value.ring.hidden = true;
    value.label.hidden = true;
    value.ring.className = "drop-feedback-ring";
    value.label.className = "drop-feedback-label";
    value.label.textContent = "";
  }

  function show(documentRef, decision) {
    const value = controller(documentRef);
    if (!value) {
      return;
    }
    if (!decision?.target || decision.status !== "accepted") {
      clear(documentRef);
      return;
    }
    removeTargetClasses(value.target);
    if (value.target !== decision.target) {
      documentRef.querySelectorAll?.(".drop-target, .drop-target-accept, .drop-target-reject")
        ?.forEach?.((element) => removeTargetClasses(element));
    }
    value.target = decision.target;
    value.status = decision.status;
    const accepted = decision.status === "accepted";
    decision.target.classList?.add?.(accepted ? "drop-target-accept" : "drop-target-reject");
    if (accepted) {
      decision.target.classList?.add?.("drop-target");
    }
    value.ring.className = `drop-feedback-ring ${decision.status}`;
    value.label.className = `drop-feedback-label ${decision.status}`;
    value.label.textContent = decision.label || (accepted ? ACCEPTED_LABEL : REJECTED_LABEL);
    value.ring.hidden = false;
    value.label.hidden = false;
    positionOverlay(value);
  }

  function sync(documentRef) {
    const value = documentRef ? controllers.get(documentRef) : null;
    if (!value || value.status === "none") {
      return;
    }
    if (value.target?.isConnected === false) {
      clear(documentRef);
      return;
    }
    positionOverlay(value);
  }

  function install(rootRef) {
    const documentRef = rootRef?.document;
    if (!documentRef || documentRef.__powanDropFeedbackInstalled) {
      return;
    }
    documentRef.__powanDropFeedbackInstalled = true;
    rootRef.addEventListener?.("pointercancel", () => clear(documentRef));
    rootRef.addEventListener?.("blur", () => clear(documentRef));
    rootRef.addEventListener?.("resize", () => sync(documentRef));
    rootRef.addEventListener?.("scroll", () => sync(documentRef), true);
    rootRef.addEventListener?.("keydown", (event) => {
      if (event.key === "Escape") {
        clear(documentRef);
      }
    });
    documentRef.addEventListener?.("visibilitychange", () => {
      if (documentRef.hidden) {
        clear(documentRef);
      }
    });
    if (typeof rootRef.MutationObserver === "function") {
      const observer = new rootRef.MutationObserver(() => sync(documentRef));
      observer.observe(documentRef.body, { childList: true, subtree: true });
    }
  }

  return {
    ACCEPTED_LABEL,
    REJECTED_LABEL,
    TARGET_SELECTOR,
    candidateElements,
    clear,
    decide,
    install,
    multiDragActive,
    show,
    sync,
  };
});
