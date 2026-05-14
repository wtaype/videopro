const fileInput = document.querySelector("#fileInput");
const dropZone = document.querySelector("#dropZone");
const stage = document.querySelector("#stage");
const video = document.querySelector("#video");
const overlay = document.querySelector("#overlay");
const ctx = overlay.getContext("2d");
const processBtn = document.querySelector("#processBtn");
const processSpinner = document.querySelector("#processSpinner");
const processLabel = document.querySelector("#processLabel");
const statusBox = document.querySelector("#status");
const statusText = document.querySelector("#statusText");
const statusSpinner = document.querySelector("#statusSpinner");
const downloadLink = document.querySelector("#downloadLink");
const selectFileBtn = document.querySelector("#selectFileBtn");
const videoMeta = document.querySelector("#videoMeta");
const playBtn = document.querySelector("#playBtn");
const pauseBtn = document.querySelector("#pauseBtn");
const sourceViewBtn = document.querySelector("#sourceViewBtn");
const resultViewBtn = document.querySelector("#resultViewBtn");
const modeHelp = document.querySelector("#modeHelp");

const SETTINGS_KEY = "wiVideo";
const DEFAULT_SETTINGS = {
  version: 1,
  options: {
    mode: "clone",
    method: "telea",
    preset: "slow",
    maskGrow: 6,
    maskBlur: 12,
    radius: 3,
    crf: 16,
    feather: 9
  },
  rect: { x: 948, y: 1835, w: 120, h: 68 }
};

const modeHelpText = {
  delogo: "Filtro rapido para marcas fijas. Suele ser el primer intento.",
  solid: "Rellena todo el rectangulo con inpainting. Util cuando Delogo deja borde o sombra.",
  clone: "Busca una zona vecina parecida y la mezcla automaticamente. Bueno para agua, cielo o paredes."
};

const state = {
  jobId: null,
  info: null,
  sourceUrl: null,
  resultUrl: null,
  currentView: "source",
  target: null,
  drawing: false,
  start: null,
  draft: null,
  pollTimer: null
};

const controls = {
  mode: document.querySelector("#mode"),
  method: document.querySelector("#method"),
  preset: document.querySelector("#preset"),
  maskGrow: document.querySelector("#maskGrow"),
  maskBlur: document.querySelector("#maskBlur"),
  radius: document.querySelector("#radius"),
  crf: document.querySelector("#crf"),
  feather: document.querySelector("#feather")
};

function setStatus(text, isError = false, busy = false) {
  statusText.textContent = text;
  statusBox.classList.toggle("error", isError);
  statusSpinner.classList.toggle("hidden", !busy);
}

function setProcessing(active) {
  processBtn.disabled = active || !state.jobId;
  processSpinner.classList.toggle("hidden", !active);
  processLabel.textContent = active ? "Procesando" : "Procesar";
}

function bindSlider(id) {
  const input = document.querySelector(`#${id}`);
  const output = document.querySelector(`#${id}Value`);
  input.addEventListener("input", () => {
    output.value = input.value;
    saveSettings();
  });
}

["maskGrow", "maskBlur", "radius", "crf", "feather"].forEach(bindSlider);

function videoRect() {
  const box = video.getBoundingClientRect();
  return { width: box.width, height: box.height };
}

function clipRect(rect) {
  const w = Math.min(rect.w, state.info.width);
  const h = Math.min(rect.h, state.info.height);
  return {
    x: Math.max(0, Math.min(rect.x, state.info.width - w)),
    y: Math.max(0, Math.min(rect.y, state.info.height - h)),
    w,
    h
  };
}

function toVideoCoords(event) {
  const box = overlay.getBoundingClientRect();
  const scaleX = state.info.width / box.width;
  const scaleY = state.info.height / box.height;
  return {
    x: Math.round((event.clientX - box.left) * scaleX),
    y: Math.round((event.clientY - box.top) * scaleY)
  };
}

function toCanvasRect(rect) {
  const box = videoRect();
  const scaleX = box.width / state.info.width;
  const scaleY = box.height / state.info.height;
  return {
    x: rect.x * scaleX,
    y: rect.y * scaleY,
    w: rect.w * scaleX,
    h: rect.h * scaleY
  };
}

function fmtRect(rect) {
  if (!rect) return "-";
  return `${rect.x},${rect.y},${rect.w},${rect.h}`;
}

function updateTexts() {
  document.querySelector("#targetText").textContent = fmtRect(state.target);
}

function updateModeHelp() {
  modeHelp.textContent = modeHelpText[controls.mode.value] || "";
}

function readSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "null");
    if (!saved || typeof saved !== "object") return structuredClone(DEFAULT_SETTINGS);
    return {
      ...DEFAULT_SETTINGS,
      ...saved,
      options: { ...DEFAULT_SETTINGS.options, ...(saved.options || {}) },
      rect: saved.rect || DEFAULT_SETTINGS.rect
    };
  } catch (_error) {
    return structuredClone(DEFAULT_SETTINGS);
  }
}

function saveSettings() {
  const settings = {
    version: 1,
    updatedAt: new Date().toISOString(),
    options: {
      mode: controls.mode.value,
      method: controls.method.value,
      preset: controls.preset.value,
      maskGrow: Number(controls.maskGrow.value),
      maskBlur: Number(controls.maskBlur.value),
      radius: Number(controls.radius.value),
      crf: Number(controls.crf.value),
      feather: Number(controls.feather.value)
    },
    rect: state.target
  };
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
}

function applyControlValues(settings) {
  const options = settings.options || DEFAULT_SETTINGS.options;
  controls.mode.value = options.mode || DEFAULT_SETTINGS.options.mode;
  controls.method.value = options.method || DEFAULT_SETTINGS.options.method;
  controls.preset.value = options.preset || DEFAULT_SETTINGS.options.preset;
  controls.crf.value = options.crf ?? DEFAULT_SETTINGS.options.crf;
  controls.feather.value = options.feather ?? DEFAULT_SETTINGS.options.feather;
  controls.maskGrow.value = options.maskGrow ?? DEFAULT_SETTINGS.options.maskGrow;
  controls.maskBlur.value = options.maskBlur ?? DEFAULT_SETTINGS.options.maskBlur;
  controls.radius.value = options.radius ?? DEFAULT_SETTINGS.options.radius;
  document.querySelector("#crfValue").value = String(controls.crf.value);
  document.querySelector("#featherValue").value = String(controls.feather.value);
  document.querySelector("#maskGrowValue").value = String(controls.maskGrow.value);
  document.querySelector("#maskBlurValue").value = String(controls.maskBlur.value);
  document.querySelector("#radiusValue").value = String(controls.radius.value);
}

function applyDefaultPreset() {
  const settings = readSettings();
  applyControlValues(settings);

  if (state.info) {
    state.target = clipRect(settings.rect || DEFAULT_SETTINGS.rect);
  } else {
    state.target = settings.rect || DEFAULT_SETTINGS.rect;
  }
  updateModeHelp();
  updateTexts();
  saveSettings();
}

function draw() {
  const box = videoRect();
  overlay.width = Math.max(1, Math.round(box.width));
  overlay.height = Math.max(1, Math.round(box.height));
  ctx.clearRect(0, 0, overlay.width, overlay.height);

  if (state.currentView === "result") {
    overlay.style.pointerEvents = "none";
    return;
  }
  overlay.style.pointerEvents = "auto";

  const items = [
    { rect: state.target, color: "#5ee08c", label: "Zona" },
    { rect: state.draft, color: "#ffffff", label: "" }
  ];

  for (const item of items) {
    if (!item.rect) continue;
    const r = toCanvasRect(item.rect);
    ctx.strokeStyle = item.color;
    ctx.lineWidth = 2;
    ctx.fillStyle = `${item.color}24`;
    ctx.fillRect(r.x, r.y, r.w, r.h);
    ctx.strokeRect(r.x, r.y, r.w, r.h);
    if (item.label) {
      ctx.fillStyle = item.color;
      ctx.font = "12px Segoe UI, Arial";
      ctx.fillText(item.label, r.x + 6, Math.max(14, r.y - 6));
    }
  }
}

function normalizeRect(a, b) {
  const x = Math.max(0, Math.min(a.x, b.x));
  const y = Math.max(0, Math.min(a.y, b.y));
  const w = Math.max(1, Math.abs(a.x - b.x));
  const h = Math.max(1, Math.abs(a.y - b.y));
  return {
    x: Math.min(x, state.info.width - 1),
    y: Math.min(y, state.info.height - 1),
    w: Math.min(w, state.info.width - x),
    h: Math.min(h, state.info.height - y)
  };
}

function setView(view) {
  if (view === "result" && !state.resultUrl) return;
  const time = video.currentTime || 0;
  const wasPlaying = !video.paused;
  state.currentView = view;
  video.src = view === "result" ? state.resultUrl : state.sourceUrl;
  video.addEventListener(
    "loadedmetadata",
    () => {
      video.currentTime = Math.min(time, Number.isFinite(video.duration) ? video.duration : time);
      if (wasPlaying) video.play().catch(() => {});
      draw();
    },
    { once: true }
  );
  sourceViewBtn.classList.toggle("active", view === "source");
  resultViewBtn.classList.toggle("active", view === "result");
  setStatus(view === "result" ? "Vista previa del resultado" : "Vista original");
  draw();
}

document.querySelector("#pickTarget").addEventListener("click", () => {});
sourceViewBtn.addEventListener("click", () => setView("source"));
resultViewBtn.addEventListener("click", () => setView("result"));
playBtn.addEventListener("click", () => video.play().catch(() => {}));
pauseBtn.addEventListener("click", () => video.pause());
selectFileBtn.addEventListener("click", () => fileInput.click());
controls.mode.addEventListener("change", () => {
  updateModeHelp();
  saveSettings();
});
controls.method.addEventListener("change", saveSettings);
controls.preset.addEventListener("change", saveSettings);

document.addEventListener("keydown", (event) => {
  const tagName = event.target?.tagName?.toLowerCase();
  if (event.code !== "Space" || ["input", "select", "textarea", "button"].includes(tagName)) return;
  if (!state.sourceUrl && !state.resultUrl) return;
  event.preventDefault();
  if (video.paused) {
    video.play().catch(() => {});
  } else {
    video.pause();
  }
});

overlay.addEventListener("pointerdown", (event) => {
  if (!state.info || state.currentView === "result") return;
  state.drawing = true;
  state.start = toVideoCoords(event);
  state.draft = { ...state.start, w: 1, h: 1 };
  overlay.setPointerCapture(event.pointerId);
});

overlay.addEventListener("pointermove", (event) => {
  if (!state.drawing || !state.start) return;
  state.draft = normalizeRect(state.start, toVideoCoords(event));
  draw();
});

overlay.addEventListener("pointerup", () => {
  if (!state.drawing || !state.draft) return;
  state.target = state.draft;
  state.drawing = false;
  state.start = null;
  state.draft = null;
  updateTexts();
  saveSettings();
  draw();
});

async function upload(file) {
  const data = new FormData();
  data.append("video", file);
  setStatus("Cargando video", false, true);
  const response = await fetch("/api/upload", { method: "POST", body: data });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "No se pudo cargar");

  state.jobId = payload.jobId;
  state.info = payload.info;
  state.sourceUrl = payload.videoUrl;
  state.resultUrl = null;
  state.currentView = "source";
  state.target = null;
  processBtn.disabled = false;
  playBtn.disabled = false;
  pauseBtn.disabled = false;
  sourceViewBtn.disabled = false;
  resultViewBtn.disabled = true;
  sourceViewBtn.classList.add("active");
  resultViewBtn.classList.remove("active");
  downloadLink.classList.add("disabled");
  downloadLink.href = "#";
  video.src = state.sourceUrl;
  dropZone.classList.add("hidden");
  stage.classList.remove("hidden");
  videoMeta.textContent = `${payload.info.width}x${payload.info.height} - ${payload.info.fps.toFixed(2)} FPS - ${payload.info.duration.toFixed(2)}s`;
  applyDefaultPreset();
  setStatus(`Zona default lista: ${fmtRect(state.target)}`);
  setTimeout(draw, 250);
}

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (!file) return;
  upload(file).catch((error) => setStatus(error.message, true));
});

dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropZone.classList.add("drag");
});

dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag"));

dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropZone.classList.remove("drag");
  const file = event.dataTransfer.files[0];
  if (!file) return;
  upload(file).catch((error) => setStatus(error.message, true));
});

window.addEventListener("resize", draw);
video.addEventListener("loadedmetadata", draw);
video.addEventListener("timeupdate", draw);

function processPayload() {
  return {
    mode: controls.mode.value,
    method: controls.method.value,
    preset: controls.preset.value,
    rect: state.target,
    sourceRect: null,
    maskGrow: Number(controls.maskGrow.value),
    maskBlur: Number(controls.maskBlur.value),
    radius: Number(controls.radius.value),
    crf: Number(controls.crf.value),
    feather: Number(controls.feather.value)
  };
}

async function startProcess() {
  if (!state.jobId || !state.target) {
    setStatus("Selecciona una zona", true);
    return;
  }
  setProcessing(true);
  downloadLink.classList.add("disabled");
  resultViewBtn.disabled = true;
  setStatus("Procesando", false, true);
  const response = await fetch(`/api/process/${state.jobId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(processPayload())
  });
  const payload = await response.json();
  if (!response.ok) {
    setProcessing(false);
    throw new Error(payload.error || "No se pudo procesar");
  }
  pollStatus();
}

async function pollStatus() {
  clearTimeout(state.pollTimer);
  const response = await fetch(`/api/status/${state.jobId}`);
  const payload = await response.json();
  if (payload.status === "done") {
    state.resultUrl = `${payload.resultUrl}?t=${Date.now()}`;
    setStatus("Resultado listo para revisar");
    downloadLink.href = payload.downloadUrl;
    downloadLink.classList.remove("disabled");
    resultViewBtn.disabled = false;
    setProcessing(false);
    setView("result");
    return;
  }
  if (payload.status === "error") {
    setStatus(payload.message || "Error", true);
    setProcessing(false);
    return;
  }
  setStatus(payload.message || "Procesando", false, true);
  state.pollTimer = setTimeout(pollStatus, 1200);
}

processBtn.addEventListener("click", () => {
  startProcess().catch((error) => setStatus(error.message, true));
});

updateModeHelp();
applyDefaultPreset();
updateTexts();
