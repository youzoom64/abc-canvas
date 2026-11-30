(function exposeConversationScroll(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  root.abcConversationScroll = api;
}(typeof globalThis !== "undefined" ? globalThis : this, () => {
  const DEFAULT_BOTTOM_TOLERANCE = 32;

  function messageElements(log) {
    return log ? [...log.querySelectorAll(".conversation-message")] : [];
  }

  function normalizedMessageId(element) {
    const value = Number(element?.dataset?.messageId || 0);
    return Number.isFinite(value) && value > 0 ? value : null;
  }

  function latestMessageId(log) {
    return messageElements(log).reduce((latest, element) => {
      const value = normalizedMessageId(element);
      return value === null ? latest : Math.max(latest || 0, value);
    }, null);
  }

  function isAtBottom(log, tolerance = DEFAULT_BOTTOM_TOLERANCE) {
    if (!log) {
      return true;
    }
    const distance = Number(log.scrollHeight || 0) - Number(log.scrollTop || 0) - Number(log.clientHeight || 0);
    return distance <= Math.max(0, Number(tolerance) || 0);
  }

  function capture(log, tolerance = DEFAULT_BOTTOM_TOLERANCE) {
    if (!log) {
      return { atBottom: true, scrollTop: 0, latestMessageId: null };
    }
    const elements = messageElements(log);
    const logTop = Number(log.getBoundingClientRect?.().top || 0);
    let anchor = null;
    for (let index = 0; index < elements.length; index += 1) {
      const element = elements[index];
      const rect = element.getBoundingClientRect?.();
      if (rect && Number(rect.bottom) > logTop + 1) {
        anchor = {
          messageId: normalizedMessageId(element),
          index,
          offset: Number(rect.top) - logTop,
        };
        break;
      }
    }
    return {
      atBottom: isAtBottom(log, tolerance),
      scrollTop: Number(log.scrollTop || 0),
      scrollHeight: Number(log.scrollHeight || 0),
      latestMessageId: latestMessageId(log),
      anchor,
    };
  }

  function findAnchor(log, anchor) {
    const elements = messageElements(log);
    if (anchor?.messageId !== null && anchor?.messageId !== undefined) {
      const matched = elements.find((element) => normalizedMessageId(element) === Number(anchor.messageId));
      if (matched) {
        return matched;
      }
    }
    const index = Number(anchor?.index);
    return Number.isInteger(index) && index >= 0 ? elements[index] || null : null;
  }

  function restore(log, snapshot) {
    if (!log || !snapshot) {
      return;
    }
    if (snapshot.atBottom) {
      log.scrollTop = Number(log.scrollHeight || 0);
      return;
    }
    const anchor = findAnchor(log, snapshot.anchor);
    if (anchor && snapshot.anchor) {
      const logTop = Number(log.getBoundingClientRect?.().top || 0);
      const currentOffset = Number(anchor.getBoundingClientRect?.().top || 0) - logTop;
      log.scrollTop = Number(log.scrollTop || 0) + currentOffset - Number(snapshot.anchor.offset || 0);
      return;
    }
    log.scrollTop = Number(snapshot.scrollTop || 0);
  }

  function containsNewerMessage(log, snapshot) {
    const before = Number(snapshot?.latestMessageId || 0);
    const after = Number(latestMessageId(log) || 0);
    return before > 0 && after > before;
  }

  return {
    DEFAULT_BOTTOM_TOLERANCE,
    capture,
    containsNewerMessage,
    isAtBottom,
    latestMessageId,
    restore,
  };
}));
