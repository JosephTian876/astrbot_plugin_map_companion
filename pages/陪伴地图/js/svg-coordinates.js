export function screenPoint(svg, vb, clientX, clientY) {
  if (!Number.isFinite(clientX) || !Number.isFinite(clientY) || !(vb.w > 0) || !(vb.h > 0)) return null;
  const matrix = svg.getScreenCTM?.();
  if (matrix && typeof DOMPoint === "function") {
    try {
      const point = new DOMPoint(clientX, clientY).matrixTransform(matrix.inverse());
      return Number.isFinite(point.x) && Number.isFinite(point.y) ? point : null;
    } catch { return null; }
  }
  const rect = svg.getBoundingClientRect();
  const scale = Math.min(rect.width / vb.w, rect.height / vb.h);
  if (!Number.isFinite(scale) || scale <= 0) return null;
  return {
    x: (vb.x || 0) + (clientX - rect.left - (rect.width - vb.w * scale) / 2) / scale,
    y: (vb.y || 0) + (clientY - rect.top - (rect.height - vb.h * scale) / 2) / scale,
  };
}
