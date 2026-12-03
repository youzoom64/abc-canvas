(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.powanConversationImages = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  function segments(text) {
    const value = String(text || "")
      .replace(/!?\[[^\]\r\n]*\]\(\s*<?([A-Za-z]:[\\/][^\r\n<>]*?\.(?:png|jpe?g|webp|gif|bmp|avif))>?\s*\)/gi, "$1")
      .replace(/```(?:text|plaintext)?[ \t]*\r?\n([A-Za-z]:[\\/][^\r\n]*?\.(?:png|jpe?g|webp|gif|bmp|avif))[ \t]*\r?\n```/gi, "$1");
    const pattern = /(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\r\n`<>"|?*]*?\.(?:png|jpe?g|webp|gif|bmp|avif)(?=$|[\s\\`<>"')\]。、])/gi;
    const parts = [];
    let offset = 0;
    for (const match of value.matchAll(pattern)) {
      if (match.index > offset) parts.push({text: value.slice(offset, match.index)});
      parts.push({path: match[0].replace(/\\/g, "/").replace(/\/{2,}/g, "/")});
      offset = match.index + match[0].length;
    }
    if (offset < value.length) parts.push({text: value.slice(offset)});
    return parts;
  }

  function imageUrl(path) {
    return `/api/local-path/image?path=${encodeURIComponent(path)}`;
  }

  let menu = null;
  function closeMenu() {
    menu?.remove();
    menu = null;
  }

  function wire(element, path, url, openFolder) {
    element.addEventListener("click", (event) => {
      if (event.target.closest(".conversation-attachment-remove")) return;
      event.preventDefault();
      event.stopPropagation();
      window.open(url, "_blank", "noopener,noreferrer");
    });
    element.addEventListener("contextmenu", (event) => {
      if (!path) return;
      event.preventDefault();
      event.stopPropagation();
      closeMenu();
      menu = document.createElement("div");
      menu.className = "conversation-image-context-menu";
      menu.setAttribute("role", "menu");
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.textContent = "エクスプローラーで開く";
      item.addEventListener("click", () => { closeMenu(); openFolder(path); });
      menu.append(item);
      document.body.append(menu);
      menu.style.left = `${Math.max(0, Math.min(event.clientX, window.innerWidth - menu.offsetWidth - 8))}px`;
      menu.style.top = `${Math.max(0, Math.min(event.clientY, window.innerHeight - menu.offsetHeight - 8))}px`;
      item.focus();
    });
  }

  function thumbnail(path, openFolder) {
    const link = document.createElement("a");
    link.className = "conversation-image-thumbnail";
    link.href = imageUrl(path);
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.title = path;
    link.setAttribute("aria-label", `画像を開く: ${path.split("/").pop()}`);
    const img = document.createElement("img");
    img.src = link.href;
    img.alt = path.split("/").pop();
    img.loading = "lazy";
    link.append(img);
    wire(link, path, link.href, openFolder);
    return link;
  }

  if (typeof document !== "undefined") {
    document.addEventListener("pointerdown", (event) => {
      if (menu && !menu.contains(event.target)) closeMenu();
    });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeMenu(); });
    document.addEventListener("scroll", closeMenu, true);
    window.addEventListener("blur", closeMenu);
  }
  return {segments, imageUrl, thumbnail, wire};
});
