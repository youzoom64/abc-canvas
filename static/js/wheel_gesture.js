(function initPowanWheelGesture(root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.powanWheelGesture = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function createPowanWheelGesture() {
  function finite(value, fallback = 0) {
    const number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function clamp(value, minimum, maximum) {
    return Math.min(maximum, Math.max(minimum, value));
  }

  function deltaModeScale(deltaMode) {
    if (Number(deltaMode) === 1) {
      return 16;
    }
    if (Number(deltaMode) === 2) {
      return 800;
    }
    return 1;
  }

  function spreadDelta(event) {
    const scale = deltaModeScale(event?.deltaMode);
    const deltaY = finite(event?.deltaY) * scale;
    const deltaX = finite(event?.deltaX) * scale;
    const shiftedHorizontalWheel = Boolean(event?.shiftKey) && Math.abs(deltaY) < 0.01;
    const primary = shiftedHorizontalWheel ? deltaX : deltaY;
    return clamp(primary, -160, 160);
  }

  function spreadFactor(event, step = 0.0015) {
    const delta = spreadDelta(event);
    if (Math.abs(delta) < 0.01) {
      return 1;
    }
    return Math.exp(-delta * Math.max(0, finite(step, 0.0015)));
  }

  return {
    spreadDelta,
    spreadFactor,
  };
});
