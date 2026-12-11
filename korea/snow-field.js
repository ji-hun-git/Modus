/* A fixed seed keeps the printed cover still as the workspace opens and closes. */
(() => {
  const canvas = document.getElementById("snowPrint");
  const ink = canvas.getContext("2d");
  if (!ink) return;
  const ramp = ".:-=+*#%@";
  function print(width, height) {
    if (!width || !height) return;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ink.setTransform(ratio, 0, 0, ratio, 0, 0);
    ink.font = "8px monospace";
    let seed = 1471;
    for (let x = 0; x < width; x += 5) {
      const u = x / width;
      const ridge = 0.16 * Math.sin(u * 6 + 0.4) + 0.055 * Math.cos(u * 15);
      for (let y = 0; y < height; y += 8) {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        const noise = seed / 4294967296;
        const level = y / height + ridge;
        const density = Math.max(0, Math.min(1, 1 - level + (noise - 0.5) * 0.18));
        const line = Math.cos(level * 27) * 0.5 + 0.5;
        ink.fillStyle = `rgba(247,249,251,${0.12 + line * 0.46})`;
        ink.fillText(ramp[Math.round(density * (ramp.length - 1))], x, y + 7);
      }
    }
  }
  new ResizeObserver(([entry]) => print(entry.contentRect.width, entry.contentRect.height)).observe(canvas);
})();
