// Opens an artwork full screen, with zoom and drag.
// Without JavaScript, the same link simply opens the large picture.
(function () {
  const MAX_ZOOM = 8;
  const viewer = document.getElementById("viewer");
  const links = document.querySelectorAll(".zoom-link");
  if (!viewer || !links.length || !viewer.showModal) return;

  const stage = document.getElementById("viewer-stage");
  const image = document.getElementById("viewer-image");
  const caption = document.getElementById("viewer-caption");
  const level = document.getElementById("viewer-level");
  const fingers = new Map(); // pointers currently pressed on the stage
  let zoom = 1, x = 0, y = 0, moved = false;

  function draw() {
    // Stop the picture from being dragged off the screen
    const roomX = Math.max(0, (image.offsetWidth * zoom - stage.clientWidth) / 2);
    const roomY = Math.max(0, (image.offsetHeight * zoom - stage.clientHeight) / 2);
    x = Math.min(roomX, Math.max(-roomX, x));
    y = Math.min(roomY, Math.max(-roomY, y));
    image.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    level.textContent = Math.round(zoom * 100) + "%";
    stage.classList.toggle("zoomed", zoom > 1);
  }

  // Zoom while keeping the point under the mouse or fingers in place
  function zoomTo(next, clientX, clientY) {
    const box = stage.getBoundingClientRect();
    const px = clientX === undefined ? 0 : clientX - box.left - box.width / 2;
    const py = clientY === undefined ? 0 : clientY - box.top - box.height / 2;
    next = Math.min(MAX_ZOOM, Math.max(1, next));
    x = px - (px - x) * (next / zoom);
    y = py - (py - y) * (next / zoom);
    zoom = next;
    draw();
  }

  function reset() {
    zoom = 1;
    x = y = 0;
    draw();
  }

  links.forEach((link) => link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return; // new tab or window
    event.preventDefault();
    const small = link.querySelector("img");
    image.src = small.currentSrc || small.src; // shows at once while the large one loads
    image.alt = small.alt;
    image.style.setProperty("--ratio", link.dataset.width / link.dataset.height);
    const large = new Image();
    large.onload = () => { if (viewer.open && caption.textContent === link.dataset.title) image.src = large.src; };
    large.src = link.href;
    caption.textContent = link.dataset.title;
    document.documentElement.classList.add("viewer-open");
    viewer.showModal();
    reset();
  }));

  viewer.addEventListener("close", () => {
    document.documentElement.classList.remove("viewer-open");
    fingers.clear();
  });
  document.getElementById("viewer-close").addEventListener("click", () => viewer.close());
  document.getElementById("viewer-in").addEventListener("click", () => zoomTo(zoom * 1.5));
  document.getElementById("viewer-out").addEventListener("click", () => zoomTo(zoom / 1.5));
  document.getElementById("viewer-reset").addEventListener("click", reset);

  viewer.addEventListener("keydown", (event) => {
    if (event.key === "+" || event.key === "=") zoomTo(zoom * 1.5);
    else if (event.key === "-") zoomTo(zoom / 1.5);
    else if (event.key === "0") reset();
  });

  stage.addEventListener("wheel", (event) => {
    event.preventDefault();
    zoomTo(zoom * Math.exp(-event.deltaY * 0.0015), event.clientX, event.clientY);
  }, { passive: false });

  // One finger or the mouse drags; two fingers pinch
  function pinch() {
    const [a, b] = [...fingers.values()];
    return { size: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }

  stage.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    if (!fingers.size) moved = false;
    fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    try { stage.setPointerCapture(event.pointerId); } catch { /* pointer already gone */ }
  });

  stage.addEventListener("pointermove", (event) => {
    const last = fingers.get(event.pointerId);
    if (!last) return;
    const now = { x: event.clientX, y: event.clientY };
    if (fingers.size === 2) {
      const before = pinch();
      fingers.set(event.pointerId, now);
      const after = pinch();
      x += after.x - before.x;
      y += after.y - before.y;
      zoomTo(zoom * (after.size / (before.size || 1)), after.x, after.y);
      moved = true;
      return;
    }
    if (!moved && Math.hypot(now.x - last.x, now.y - last.y) < 4) return; // a shaky click
    moved = true;
    x += now.x - last.x;
    y += now.y - last.y;
    fingers.set(event.pointerId, now);
    draw();
  });

  ["pointerup", "pointercancel"].forEach((type) =>
    stage.addEventListener(type, (event) => fingers.delete(event.pointerId)));

  // A click or tap zooms in on that spot, then back out
  stage.addEventListener("click", (event) => {
    if (moved) return;
    if (zoom > 1) reset();
    else zoomTo(2.5, event.clientX, event.clientY);
  });

  window.addEventListener("resize", () => { if (viewer.open) draw(); });
})();
