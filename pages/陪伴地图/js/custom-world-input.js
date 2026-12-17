import { screenPoint } from "./svg-coordinates.js";

const clamp = (n, min, max) => Math.max(min, Math.min(max, n));

export function bindCustomInput(canvas, minScale, maxScale) {
  const svg = canvas.svg;
  const points = new Map();
  let gesture, pinch;
  const frame = (x, y) => screenPoint(svg, { w: canvas.vbW, h: canvas.vbH }, x, y);
  const commitView = (scale, x, y) => {
    canvas.scale = canvas._targetScale = scale;
    canvas.tx = canvas._targetTx = x;
    canvas.ty = canvas._targetTy = y;
    canvas._applyViewportAttr();
  };

  function reset() {
    if (gesture?.node && gesture.original) gesture.node.setAttribute("transform", gesture.original);
    canvas.editor.dragReadout = null;
    gesture = pinch = null;
    for (const id of points.keys()) if (svg.hasPointerCapture?.(id)) svg.releasePointerCapture(id);
    points.clear();
  }
  canvas.cancelGesture = reset;

  function distanceAndCenter() {
    const [a, b] = points.values();
    return { distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
      point: frame((a.x + b.x) / 2, (a.y + b.y) / 2) };
  }

  svg.addEventListener("pointerdown", event => {
    if (event.button !== 0 || points.size >= 2 || !canvas.state) return;
    const start = frame(event.clientX, event.clientY);
    if (!start) return;
    canvas.cancelSmoothLoop();
    commitView(canvas.scale, canvas.tx, canvas.ty);
    points.set(event.pointerId, { x: event.clientX, y: event.clientY });
    svg.setPointerCapture?.(event.pointerId);
    if (points.size === 2) {
      if (gesture?.node && gesture.original) gesture.node.setAttribute("transform", gesture.original);
      gesture = null;
      const { point, distance } = distanceAndCenter();
      if (!point) return reset();
      pinch = { distance, scale: canvas.scale, wx: (point.x - canvas.tx) / canvas.scale, wy: (point.y - canvas.ty) / canvas.scale };
      return;
    }
    const node = event.target.closest?.("[data-place-id]");
    const photo = event.target.closest?.("[data-photo-id]");
    const id = node?.getAttribute("data-place-id");
    const place = canvas.editor.getWorkingPlaces(canvas.state).find(item => item.place_id === id);
    const editing = canvas.editor.isOpen ? canvas.editor.tool === "select" :
      Boolean(canvas.state.workshopEditMode || canvas.state.vectorCalibrateMode);
    gesture = { start, id, node, place, photo: photo?.getAttribute("data-photo-id"),
      original: node?.getAttribute("transform"), editing: !!place && editing, moved: false,
      x: event.clientX, y: event.clientY, tx: canvas.tx, ty: canvas.ty, revision: canvas.state.world_revision };
  });

  svg.addEventListener("pointermove", event => {
    if (!points.has(event.pointerId)) return;
    points.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch) {
      if (points.size !== 2) return;
      const { point, distance } = distanceAndCenter();
      if (!point) return reset();
      const scale = clamp(pinch.scale * distance / pinch.distance, minScale, maxScale);
      commitView(scale, point.x - scale * pinch.wx, point.y - scale * pinch.wy);
      return;
    }
    if (!gesture) return;
    if (!gesture.moved && Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) <= 4) return;
    gesture.moved = true;
    const point = frame(event.clientX, event.clientY);
    if (!point || canvas.state.world_revision !== gesture.revision) return reset();
    const dx = point.x - gesture.start.x, dy = point.y - gesture.start.y;
    if (gesture.editing) {
      const point = canvas.pointFor(gesture.place);
      const x = clamp((point.x + dx / canvas.scale) / canvas.vbW, 0.04, 0.96);
      const y = clamp((point.y + dy / canvas.scale) / canvas.vbH, 0.05, 0.95);
      gesture.preview = { x, y };
      gesture.node.setAttribute("transform", "translate(" + x * canvas.vbW + "," + y * canvas.vbH + ")");
    } else {
      const now = performance.now();
      const x = gesture.tx + dx, y = gesture.ty + dy;
      const dt = Math.max(8, now - (gesture.time || now));
      gesture.vx = (x - canvas.tx) / dt;
      gesture.vy = (y - canvas.ty) / dt;
      gesture.time = now;
      commitView(canvas.scale, x, y);
    }
  });

  svg.addEventListener("pointerup", event => {
    if (!points.has(event.pointerId)) return;
    const drag = gesture;
    if (pinch || !drag) return reset();
    reset();
    const { state, editor, callbacks } = canvas;
    if (state.world_revision !== drag.revision) return;
    if (drag.preview) {
      const { x, y } = drag.preview;
      if (editor.isOpen) {
        editor.confirmSelection(state, drag.id, () => {
          editor.stageMovePin(state, drag.id, x, y);
          canvas.render(canvas.state);
        });
      } else {
        const move = state.vectorCalibrateMode ? callbacks.onCalibratePlaceAnchor : callbacks.onMovePlace;
        move?.(drag.place, x, y);
      }
      return;
    }
    if (drag.moved) {
      if (!canvas.reducedMotion() && (Math.abs(drag.vx) > 0.06 || Math.abs(drag.vy) > 0.06)) {
        canvas._targetTx = canvas.tx + clamp(drag.vx * 95, -180, 180);
        canvas._targetTy = canvas.ty + clamp(drag.vy * 95, -180, 180);
        canvas._ensureSmoothLoop();
      }
      return;
    }
    if (drag.photo) {
      const pin = state.photo_pins?.find(item => item.pin_id === drag.photo);
      if (pin) callbacks.onOpenPhoto?.(pin);
      return;
    }
    if (editor.isOpen) {
      editor.confirmSelection(state, drag.id, () => {
        if (drag.place && editor.tool === "add_route") {
          if (editor.routeFromId && editor.routeFromId !== drag.id) editor.stageToggleRoute(state, editor.routeFromId, drag.id);
          editor.routeFromId = editor.routeFromId ? null : drag.id;
        } else if (drag.place) editor.selectedPlaceId = drag.id;
        else if (editor.tool === "add_pin") {
          const x = (drag.start.x - canvas.tx) / canvas.scale / canvas.vbW;
          const y = (drag.start.y - canvas.ty) / canvas.scale / canvas.vbH;
          if (x >= 0 && x <= 1 && y >= 0 && y <= 1) editor.stageAddPin(state, x, y);
        } else editor.selectedPlaceId = null;
        canvas.render(canvas.state);
      });
      return;
    }
    if (!drag.place) return;
    if (state.connectingFromPlaceId) callbacks.onConnectPlace?.(drag.place);
    else if (drag.place.indoor_space_id && state.selectedPlaceId === drag.id) callbacks.onEnterIndoor?.(drag.place);
    else callbacks.onSelectPlace?.(drag.place);
  });

  const cancel = event => { if (points.has(event.pointerId)) reset(); };
  svg.addEventListener("pointercancel", cancel);
  svg.addEventListener("lostpointercapture", cancel);
  svg.addEventListener("wheel", event => {
    event.preventDefault();
    if (!points.size) canvas.zoomAtClientPoint(event.clientX, event.clientY, Math.exp(-event.deltaY * 0.0018));
  }, { passive: false });
  svg.addEventListener("dblclick", event => {
    if (canvas.editor.isOpen || canvas.state?.vectorCalibrateMode || event.target.closest?.("[data-place-id]")) return;
    event.preventDefault();
    canvas.zoomAtClientPoint(event.clientX, event.clientY, 1.45);
  });
}
