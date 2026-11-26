// tube·scrape frontend — no framework, no build step.

const $ = (sel, root = document) => root.querySelector(sel);

const AUDIO_FORMATS = [
  { value: "mp3", label: "MP3", note: "universal" },
  { value: "m4a", label: "M4A", note: "AAC" },
  { value: "opus", label: "OPUS", note: "smallest" },
  { value: "flac", label: "FLAC", note: "lossless" },
  { value: "wav", label: "WAV", note: "raw" },
];
const QUALITY_NOTES = { 4320: "8K", 2160: "4K", 1440: "QHD", 1080: "FHD", 720: "HD" };
const MIN_HEIGHT = 144;
const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const YT_HINT = /(youtube\.com|youtu\.be|youtube-nocookie\.com)\//i;

const els = {
  form: $("#url-form"),
  url: $("#url"),
  paste: $("#paste-btn"),
  fetch: $("#fetch-btn"),
  formError: $("#form-error"),
  preview: $("#preview"),
  thumb: $("#preview-thumb"),
  duration: $("#preview-duration"),
  title: $("#preview-title"),
  meta: $("#preview-meta"),
  qualityGroup: $("#quality-group"),
  qualityOptions: $("#quality-options"),
  formatGroup: $("#format-group"),
  formatOptions: $("#format-options"),
  download: $("#download-btn"),
  jobs: $("#jobs"),
  empty: $("#empty"),
  count: $("#job-count"),
  clear: $("#clear-btn"),
  conn: $("#conn"),
  toasts: $("#toasts"),
  template: $("#job-template"),
};

const state = {
  info: null,
  /** Jobs started from this tab; their files are saved automatically when ready. */
  autoSave: new Set(),
  seenStatus: new Map(),
};

// ---------- Preferences (best-effort; storage can be unavailable) ----------

const prefs = {
  get(key, fallback) {
    try { return localStorage.getItem(`tube:${key}`) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(`tube:${key}`, value); } catch { /* ignore */ }
  },
};

// ---------- Formatting ----------

function formatBytes(n) {
  if (!Number.isFinite(n) || n <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), units.length - 1);
  return `${(n / 1024 ** i).toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
}

function formatDuration(sec) {
  if (!Number.isFinite(sec)) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  const mm = h ? String(m).padStart(2, "0") : m;
  return `${h ? `${h}:` : ""}${mm}:${String(s).padStart(2, "0")}`;
}

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });

function formatDate(yyyymmdd) {
  if (!/^\d{8}$/.test(yyyymmdd || "")) return "";
  const d = new Date(+yyyymmdd.slice(0, 4), +yyyymmdd.slice(4, 6) - 1, +yyyymmdd.slice(6, 8));
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

// ---------- API ----------

class ApiError extends Error {}

async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("The operator isn't answering. Is the server still running?");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail;
    const msg = Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail;
    throw new ApiError(msg || `Request failed (${res.status}).`);
  }
  return data;
}

// ---------- UI helpers ----------

function toast(message, { error = false, timeout = 4000 } = {}) {
  const el = document.createElement("div");
  el.className = `toast${error ? " error" : ""}`;
  el.textContent = message;
  els.toasts.append(el);
  setTimeout(() => {
    el.classList.add("out");
    el.addEventListener("transitionend", () => el.remove(), { once: true });
    setTimeout(() => el.remove(), 400);
  }, timeout);
}

function setLoading(btn, loading) {
  btn.classList.toggle("loading", loading);
  btn.disabled = loading;
}

function chip(name, value, label, note, checked) {
  const wrap = document.createElement("label");
  wrap.className = "chip";
  const input = Object.assign(document.createElement("input"), { type: "radio", name, value, checked });
  const span = document.createElement("span");
  span.append(label);
  if (note) {
    const small = document.createElement("small");
    small.textContent = note;
    span.append(small);
  }
  wrap.append(input, span);
  return wrap;
}

// ---------- Fetch + preview ----------

async function loadInfo() {
  const url = els.url.value.trim();
  els.formError.textContent = "";
  if (!url) {
    els.formError.textContent = "Nothing to decode — paste a YouTube link first.";
    els.url.focus();
    return;
  }
  setLoading(els.fetch, true);
  try {
    state.info = await api("/api/info", { method: "POST", body: { url } });
    renderPreview(state.info);
  } catch (err) {
    els.formError.textContent = err.message;
  } finally {
    setLoading(els.fetch, false);
  }
}

function renderPreview(info) {
  els.thumb.src = info.thumbnail || "";
  els.duration.textContent = formatDuration(info.duration);
  els.duration.hidden = !info.duration;
  els.title.textContent = info.title;
  els.meta.textContent = [
    info.channel,
    Number.isFinite(info.view_count) ? `${compact.format(info.view_count)} views` : "",
    formatDate(info.upload_date),
  ].filter(Boolean).join(" · ");

  const heights = info.heights.filter((h) => h >= MIN_HEIGHT);
  const savedQuality = prefs.get("quality", "best");
  const hasSaved = heights.includes(Number(savedQuality));
  els.qualityOptions.replaceChildren(
    chip("quality", "best", "Best", heights[0] ? `${heights[0]}p` : "", !hasSaved),
    ...heights.map((h) => chip("quality", String(h), `${h}p`, QUALITY_NOTES[h] || "", hasSaved && Number(savedQuality) === h)),
  );

  const savedFormat = prefs.get("format", "mp3");
  els.formatOptions.replaceChildren(
    ...AUDIO_FORMATS.map((f) => chip("format", f.value, f.label, f.note, f.value === savedFormat)),
  );
  if (!els.formatOptions.querySelector("input:checked")) els.formatOptions.querySelector("input").checked = true;

  const kind = prefs.get("kind", "video");
  $(`#kind-${kind === "audio" ? "audio" : "video"}`).checked = true;
  syncKind();

  els.preview.hidden = false;
  els.preview.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function currentKind() {
  return $("input[name=kind]:checked").value;
}

function syncKind() {
  const audio = currentKind() === "audio";
  els.qualityGroup.hidden = audio;
  els.formatGroup.hidden = !audio;
}

async function startDownload() {
  if (!state.info) return;
  const kind = currentKind();
  const quality = $("input[name=quality]:checked")?.value ?? "best";
  const format = $("input[name=format]:checked")?.value ?? "mp3";
  prefs.set("kind", kind);
  if (kind === "video") prefs.set("quality", quality);
  else prefs.set("format", format);

  setLoading(els.download, true);
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      body: {
        url: state.info.url,
        kind,
        quality: kind === "video" && quality !== "best" ? Number(quality) : null,
        audio_format: format,
      },
    });
    state.autoSave.add(job.id);
    upsertJob(job);
    syncQueueChrome();
    toast(`Extraction queued: “${truncate(job.title, 48)}” as ${job.label}`);
  } catch (err) {
    toast(err.message, { error: true });
  } finally {
    setLoading(els.download, false);
  }
}

const truncate = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

// ---------- Queue rendering ----------

function statusText(job) {
  switch (job.status) {
    case "queued": return "Holding for an open line…";
    case "downloading": return `${job.stage || "Pulling stream"} · ${job.progress.toFixed(0)}%`;
    case "processing": return `${job.stage || "Processing"}…`;
    case "completed": return `Ready · ${job.filename}`;
    case "failed": return job.error || "Extraction failed.";
    case "cancelled": return "Aborted";
    default: return job.status;
  }
}

function statsText(job) {
  if (job.status === "downloading") {
    const parts = [];
    if (job.total_bytes) parts.push(`${formatBytes(job.downloaded_bytes)} / ${formatBytes(job.total_bytes)}`);
    if (job.speed) parts.push(`${formatBytes(job.speed)}/s`);
    if (Number.isFinite(job.eta)) parts.push(`${formatDuration(job.eta)} left`);
    return parts.join("  ·  ");
  }
  if (job.status === "completed") return formatBytes(job.filesize);
  return "";
}

function createJobEl(job) {
  const el = els.template.content.firstElementChild.cloneNode(true);
  el.dataset.id = job.id;
  $(".job-thumb", el).src = job.thumbnail || "";
  $(".job-title", el).textContent = job.title;
  $(".job-title", el).title = job.title;
  $(".badge", el).textContent = job.label;
  $(".save", el).href = `/api/jobs/${job.id}/file`;
  $(".cancel", el).addEventListener("click", () => cancelJob(job.id));
  $(".remove", el).addEventListener("click", () => removeJob(job.id));
  return el;
}

function upsertJob(job) {
  let el = els.jobs.querySelector(`[data-id="${CSS.escape(job.id)}"]`);
  if (!el) {
    el = createJobEl(job);
    els.jobs.prepend(el);
  }
  el.dataset.status = job.status;
  el.dataset.kind = job.kind;
  const bar = $(".bar", el);
  bar.setAttribute("aria-valuenow", String(Math.round(job.progress)));
  bar.setAttribute("aria-label", `${job.title} progress`);
  $(".bar > span", el).style.width = `${job.progress}%`;
  $(".job-status", el).textContent = statusText(job);
  $(".job-stats", el).textContent = statsText(job);

  const terminal = TERMINAL.has(job.status);
  $(".save", el).hidden = job.status !== "completed";
  $(".cancel", el).hidden = terminal;
  $(".remove", el).hidden = !terminal;

  const previous = state.seenStatus.get(job.id);
  state.seenStatus.set(job.id, job.status);
  if (previous && previous !== job.status) onTransition(job);
}

function onTransition(job) {
  if (job.status === "completed") {
    if (state.autoSave.delete(job.id)) $(".save", els.jobs.querySelector(`[data-id="${CSS.escape(job.id)}"]`)).click();
    toast(`Extraction complete: ${truncate(job.title, 56)}`);
  } else if (job.status === "failed") {
    toast(`Failed: ${truncate(job.error || job.title, 80)}`, { error: true, timeout: 6000 });
  }
}

function renderJobs(jobs) {
  const ids = new Set(jobs.map((j) => j.id));
  for (const el of [...els.jobs.children]) {
    if (!ids.has(el.dataset.id)) {
      state.seenStatus.delete(el.dataset.id);
      el.remove();
    }
  }
  // Server sends oldest first; prepend keeps newest on top.
  for (const job of jobs) upsertJob(job);
  syncQueueChrome();
}

function syncQueueChrome() {
  const items = [...els.jobs.children];
  els.count.textContent = String(items.length);
  els.empty.hidden = items.length > 0;
  els.clear.hidden = !items.some((el) => TERMINAL.has(el.dataset.status));
}

async function cancelJob(id) {
  try { upsertJob(await api(`/api/jobs/${id}/cancel`, { method: "POST" })); }
  catch (err) { toast(err.message, { error: true }); }
}

async function removeJob(id) {
  try {
    await api(`/api/jobs/${id}`, { method: "DELETE" });
    els.jobs.querySelector(`[data-id="${CSS.escape(id)}"]`)?.remove();
    state.seenStatus.delete(id);
    syncQueueChrome();
  } catch (err) {
    toast(err.message, { error: true });
  }
}

async function clearFinished() {
  const done = [...els.jobs.children].filter((el) => TERMINAL.has(el.dataset.status));
  await Promise.allSettled(done.map((el) => removeJob(el.dataset.id)));
}

// ---------- Live updates (SSE) ----------

function setConn(stateName, label) {
  els.conn.dataset.state = stateName;
  $(".conn-label", els.conn).textContent = label;
}

function connectEvents() {
  const source = new EventSource("/api/jobs/events");
  source.addEventListener("open", () => setConn("live", "On the line"));
  source.addEventListener("error", () => setConn("down", "Redialing…"));
  source.addEventListener("jobs", (e) => {
    try { renderJobs(JSON.parse(e.data)); } catch (err) { console.error("Bad job payload", err); }
  });
}

// ---------- Wire-up ----------

els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  loadInfo();
});

els.url.addEventListener("paste", () => {
  // Wait for the pasted value to land, then auto-fetch if it looks like YouTube.
  requestAnimationFrame(() => { if (YT_HINT.test(els.url.value)) loadInfo(); });
});

els.paste.addEventListener("click", async () => {
  try {
    const text = (await navigator.clipboard.readText()).trim();
    if (!text) return toast("Clipboard is empty.");
    els.url.value = text;
    loadInfo();
  } catch {
    toast("Clipboard access was blocked. Paste with Ctrl+V instead.", { error: true });
    els.url.focus();
  }
});

for (const input of document.querySelectorAll("input[name=kind]")) input.addEventListener("change", syncKind);
els.download.addEventListener("click", startDownload);
els.clear.addEventListener("click", clearFinished);

document.addEventListener("keydown", (e) => {
  const typing = e.target.closest?.("input, textarea, [contenteditable]");
  if (e.key === "/" && !typing) {
    e.preventDefault();
    els.url.focus();
    els.url.select();
  }
});

const shared = new URLSearchParams(location.search).get("url");
if (shared) {
  els.url.value = shared;
  loadInfo();
}

connectEvents();
