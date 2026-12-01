// A short decorative overlay. The original, fully loaded image stays underneath.
(() => {
  "use strict";

  const themes = new Set(["Glass City", "Black Terminal"]);

  function motionEnabled() {
    const root = document.documentElement;
    if (document.hidden || !themes.has(root.dataset.theme) || root.dataset.studioMotion === "off"
        || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return false;
    try {
      return localStorage.getItem("studio-motion") !== "off";
    } catch {
      return true;
    }
  }

  function imageRegion(image, host) {
    const box = image.getBoundingClientRect();
    const container = host.getBoundingClientRect();
    const fit = getComputedStyle(image).objectFit;
    let { width, height } = box;
    let left = box.left - container.left - host.clientLeft;
    let top = box.top - container.top - host.clientTop;
    let sourceWidth = image.naturalWidth;
    let sourceHeight = image.naturalHeight;
    let x = 0;
    let y = 0;
    const ratio = image.naturalWidth / image.naturalHeight;
    if (fit === "contain") {
      const fittedWidth = Math.min(width, height * ratio);
      const fittedHeight = Math.min(height, width / ratio);
      left += (width - fittedWidth) / 2;
      top += (height - fittedHeight) / 2;
      width = fittedWidth;
      height = fittedHeight;
    } else if (fit === "cover") {
      sourceWidth = Math.min(image.naturalWidth, image.naturalHeight * width / height);
      sourceHeight = Math.min(image.naturalHeight, image.naturalWidth * height / width);
      x = (image.naturalWidth - sourceWidth) / 2;
      y = (image.naturalHeight - sourceHeight) / 2;
    }
    return { left, top, width, height, x, y, sourceWidth, sourceHeight };
  }

  function startReveal(image, source) {
    const host = image.parentElement;
    if (!host || !image.isConnected || image.src !== source || !image.naturalWidth || !motionEnabled()) return;
    const region = imageRegion(image, host);
    if (region.width < 2 || region.height < 2) return;

    const scale = Math.min(1, 420 / Math.max(region.width, region.height));
    const overlay = document.createElement("canvas");
    overlay.width = Math.round(region.width * scale);
    overlay.height = Math.round(region.height * scale);
    const context = overlay.getContext("2d");
    if (!context) return;
    const sample = document.createElement("canvas");
    const tile = Math.max(12, Math.max(overlay.width, overlay.height) / 18);
    const columns = sample.width = Math.max(1, Math.round(overlay.width / tile));
    const rows = sample.height = Math.max(1, Math.round(overlay.height / tile));
    const thumbnail = sample.getContext("2d");
    if (!thumbnail) return;
    thumbnail.drawImage(image, region.x, region.y, region.sourceWidth, region.sourceHeight, 0, 0, columns, rows);
    context.imageSmoothingEnabled = false;
    context.drawImage(sample, 0, 0, overlay.width, overlay.height);

    overlay.className = "studio-pixel-preview";
    overlay.setAttribute("aria-hidden", "true");
    Object.assign(overlay.style, {
      left: region.left + "px", top: region.top + "px",
      width: region.width + "px", height: region.height + "px",
    });
    host.querySelector(".studio-pixel-preview")?.remove();
    host.append(overlay);

    const cells = Array.from({ length: columns * rows }, (_, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      return { column, row, order: column + row + Math.random() * 10 };
    }).sort((a, b) => a.order - b.order);

    const initialBox = image.getBoundingClientRect();
    let firstFrame, cleared = 0;
    function frame(now) {
      const box = image.getBoundingClientRect();
      if (!overlay.isConnected || image.src !== source || !motionEnabled()
          || Math.abs(box.width - initialBox.width) > 2 || Math.abs(box.height - initialBox.height) > 2) {
        overlay.remove();
        return;
      }
      firstFrame ??= now;
      const end = Math.floor(Math.min(1, (now - firstFrame) / 440) * cells.length);
      while (cleared < end) {
        const { column, row } = cells[cleared++];
        const x = Math.floor(column * overlay.width / columns);
        const y = Math.floor(row * overlay.height / rows);
        context.clearRect(x, y,
          Math.floor((column + 1) * overlay.width / columns) - x,
          Math.floor((row + 1) * overlay.height / rows) - y);
      }
      if (cleared === cells.length) overlay.remove();
      else requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  window.studioRevealPreview = function (image) {
    if (!motionEnabled()) return;
    const source = image.src;
    const reveal = () => startReveal(image, source);
    if (image.complete) reveal();
    else image.addEventListener("load", reveal, { once: true });
  };
})();
