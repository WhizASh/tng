"use strict";

const state = {
  tab: "discover",
  mode: "random",
  pollTimer: null,
  pendingDeleteFile: null,
  lightbox: {
    title: "",
    images: [],
    index: 0,
    touchStartX: null,
    touchStartY: null,
  },
  player: {
    orientation: "auto",
  },
};

const els = {
  catalogBadge: document.getElementById("catalogBadge"),
  activeJobsBadge: document.getElementById("activeJobsBadge"),
  libraryCountBadge: document.getElementById("libraryCountBadge"),
  searchForm: document.getElementById("searchForm"),
  searchInput: document.getElementById("searchInput"),
  minMinutesSelect: document.getElementById("minMinutesSelect"),
  topSelect: document.getElementById("topSelect"),
  imagesSelect: document.getElementById("imagesSelect"),
  randomBtn: document.getElementById("randomBtn"),
  discoverStatus: document.getElementById("discoverStatus"),
  discoverList: document.getElementById("discoverList"),
  jobsList: document.getElementById("jobsList"),
  libraryList: document.getElementById("libraryList"),
  refreshDownloadsBtn: document.getElementById("refreshDownloadsBtn"),
  refreshLibraryBtn: document.getElementById("refreshLibraryBtn"),
  playerDialog: document.getElementById("playerDialog"),
  playerWrap: document.getElementById("playerWrap"),
  playerTitle: document.getElementById("playerTitle"),
  videoPlayer: document.getElementById("videoPlayer"),
  playerMeta: document.getElementById("playerMeta"),
  playerFullscreenBtn: document.getElementById("playerFullscreenBtn"),
  imageDialog: document.getElementById("imageDialog"),
  imageDialogTitle: document.getElementById("imageDialogTitle"),
  imageDialogCounter: document.getElementById("imageDialogCounter"),
  lightboxStage: document.getElementById("lightboxStage"),
  lightboxImage: document.getElementById("lightboxImage"),
  lightboxThumbs: document.getElementById("lightboxThumbs"),
  prevImageBtn: document.getElementById("prevImageBtn"),
  nextImageBtn: document.getElementById("nextImageBtn"),
  confirmDialog: document.getElementById("confirmDialog"),
  confirmBody: document.getElementById("confirmBody"),
  openScrapeBtn: document.getElementById("openScrapeBtn"),
  scrapeDialog: document.getElementById("scrapeDialog"),
  scrapeForm: document.getElementById("scrapeForm"),
  scrapeUrlInput: document.getElementById("scrapeUrlInput"),
  scrapePagesInput: document.getElementById("scrapePagesInput"),
  scrapeStatusText: document.getElementById("scrapeStatusText"),
  startScrapeBtn: document.getElementById("startScrapeBtn"),
};

// Fallback light-dismiss for browsers without <dialog closedby="any"> (e.g. Safari)
if (!("closedBy" in HTMLDialogElement.prototype)) {
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => {
      pressedOutside = outside(e, dialog);
    });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e, dialog)) dialog.close();
    });
  }
}

function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(bytes)) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(text || `HTTP ${resp.status}`);
  }
  return resp.json();
}

function switchTab(tabName) {
  state.tab = tabName;
  for (const btn of document.querySelectorAll(".tab")) {
    btn.classList.toggle("is-active", btn.dataset.tab === tabName);
  }
  for (const name of ["discover", "downloads", "library"]) {
    document.getElementById(`panel-${name}`).hidden = name !== tabName;
  }
  els.searchForm.hidden = tabName !== "discover";
  if (tabName === "downloads" || tabName === "library") {
    loadDownloadsAndLibrary();
  }
}

async function loadCatalog(mode) {
  state.mode = mode;
  const q = els.searchInput.value.trim();
  const minMinutes = els.minMinutesSelect.value;
  const effectiveMode = mode === "random" || !q ? "random" : "search";
  els.discoverStatus.textContent = "Loading…";

  try {
    const params = new URLSearchParams({
      mode: effectiveMode,
      q,
      min_minutes: minMinutes,
      limit: els.topSelect.value,
      thumbs: els.imagesSelect.value,
    });
    const data = await apiJson(`/api/catalog?${params.toString()}`);
    els.catalogBadge.textContent = `${data.total_catalog} videos`;
    els.discoverStatus.textContent =
      effectiveMode === "random"
        ? `Showing ${data.items.length} random picks (${data.filtered_count} match filter)`
        : `Showing ${data.items.length} matches for "${q}"`;
    renderCatalogCards(data.items);
  } catch (err) {
    els.discoverStatus.textContent = `Error: ${err.message}`;
  }
}

function renderCatalogCards(items) {
  els.discoverList.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "status-line";
    empty.textContent = "No videos match your filter.";
    els.discoverList.appendChild(empty);
    return;
  }

  for (const item of items) {
    const card = document.createElement("article");
    card.className = "card";

    const meta = document.createElement("div");
    meta.className = "card-meta";

    const dur = document.createElement("span");
    dur.className = "badge-dur";
    dur.textContent = item.duration || "—";
    meta.appendChild(dur);

    if (item.downloaded) {
      const saved = document.createElement("span");
      saved.className = "badge-ok";
      saved.textContent = "Saved on VPS";
      meta.appendChild(saved);
    }

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = item.name;

    let thumbs = null;
    const thumbList = item.thumbs || [];
    if (thumbList.length > 0) {
      thumbs = document.createElement("div");
      thumbs.className = "thumbs";
      thumbList.forEach((src, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "thumb-btn";
        btn.setAttribute("aria-label", `Enlarge preview ${idx + 1} of ${thumbList.length}`);
        btn.addEventListener("click", () => openLightbox(item.name, thumbList, idx));

        const img = document.createElement("img");
        img.referrerPolicy = "no-referrer";
        img.loading = "lazy";
        img.alt = "Frame preview";
        let retries = 0;
        img.addEventListener("error", () => {
          if (retries < 2) {
            retries += 1;
            const sep = src.includes("?") ? "&" : "?";
            setTimeout(() => {
              img.src = `${src}${sep}_r=${retries}`;
            }, 400 * retries + Math.floor(Math.random() * 300));
            return;
          }
          btn.style.display = "none";
        });
        img.src = src;
        btn.appendChild(img);
        thumbs.appendChild(btn);
      });
    }

    const actions = document.createElement("div");
    actions.className = "card-actions";

    const watchBtn = document.createElement("button");
    watchBtn.type = "button";
    watchBtn.className = "btn btn-primary btn-sm";
    watchBtn.textContent = item.downloaded ? "Play Local" : "Watch Stream";
    watchBtn.addEventListener("click", () => openPlayer(item, watchBtn));
    actions.appendChild(watchBtn);

    const dlBtn = document.createElement("button");
    dlBtn.type = "button";
    dlBtn.className = "btn btn-secondary btn-sm";
    dlBtn.textContent = item.downloaded ? "Downloaded" : "Download to VPS";
    dlBtn.disabled = Boolean(item.downloaded);
    dlBtn.addEventListener("click", () => queueDownload(item, dlBtn));
    actions.appendChild(dlBtn);

    if (item.page_url) {
      const pageLink = document.createElement("a");
      pageLink.className = "btn btn-ghost btn-sm";
      pageLink.href = item.page_url;
      pageLink.target = "_blank";
      pageLink.rel = "noreferrer";
      pageLink.textContent = "Source Page";
      actions.appendChild(pageLink);
    }

    if (thumbs) {
      card.append(meta, title, thumbs, actions);
    } else {
      card.append(meta, title, actions);
    }
    els.discoverList.appendChild(card);
  }
}

async function openPlayer(item, triggerBtn) {
  els.playerTitle.textContent = item.name || item.filename;
  els.playerMeta.textContent = "Loading video stream…";
  els.videoPlayer.removeAttribute("src");
  els.videoPlayer.load();
  els.playerDialog.showModal();

  if (item.media_url) {
    els.videoPlayer.src = item.media_url;
    els.playerMeta.textContent = `Playing from VPS: ${item.filename}`;
    els.videoPlayer.play().catch(() => {});
    return;
  }

  try {
    if (triggerBtn) triggerBtn.disabled = true;
    const params = new URLSearchParams({ page_url: item.page_url });
    const data = await apiJson(`/api/stream-url?${params.toString()}`);
    els.videoPlayer.src = data.url;
    els.playerMeta.textContent = data.refreshed
      ? "Streaming fresh source URL"
      : "Streaming cached source URL";
    els.videoPlayer.play().catch(() => {});
  } catch (err) {
    els.playerMeta.textContent = `Could not load stream: ${err.message}`;
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

function updateOrientationButtons(mode) {
  state.player.orientation = mode;
  for (const btn of document.querySelectorAll(".orient-btn")) {
    const active = btn.dataset.orient === mode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function isPlayerFullscreen() {
  return (
    document.fullscreenElement === els.playerWrap ||
    document.webkitFullscreenElement === els.playerWrap
  );
}

function updateFullscreenButton() {
  const fs = isPlayerFullscreen();
  els.playerFullscreenBtn.textContent = fs ? "Exit Fullscreen" : "Fullscreen";
  els.playerFullscreenBtn.setAttribute("aria-pressed", fs ? "true" : "false");
}

async function enterPlayerFullscreen() {
  if (isPlayerFullscreen()) return true;
  if (els.playerWrap.requestFullscreen) {
    await els.playerWrap.requestFullscreen();
    return true;
  }
  if (els.playerWrap.webkitRequestFullscreen) {
    els.playerWrap.webkitRequestFullscreen();
    return true;
  }
  return false;
}

async function exitPlayerFullscreen() {
  if (!isPlayerFullscreen()) return;
  if (document.exitFullscreen) {
    await document.exitFullscreen();
  } else if (document.webkitExitFullscreen) {
    document.webkitExitFullscreen();
  }
}

function unlockOrientation() {
  delete els.playerWrap.dataset.visualOrient;
  try {
    if (screen.orientation && typeof screen.orientation.unlock === "function") {
      screen.orientation.unlock();
    }
  } catch {
    // Ignore unsupported unlock
  }
  updateOrientationButtons("auto");
}

async function setOrientationLock(mode) {
  if (mode === "auto" || (mode === state.player.orientation && mode !== "auto")) {
    unlockOrientation();
    return;
  }

  delete els.playerWrap.dataset.visualOrient;
  const isCoarse = window.matchMedia("(pointer: coarse)").matches;

  try {
    await enterPlayerFullscreen();
  } catch {
    // Proceed to fallback or orientation attempt
  }

  try {
    if (screen.orientation && typeof screen.orientation.lock === "function") {
      await screen.orientation.lock(mode);
      updateOrientationButtons(mode);
      els.playerMeta.textContent = `Orientation locked: ${mode}`;
      return;
    }
  } catch {
    // Fall through to mobile visual fallback
  }

  if (isCoarse && mode === "landscape" && window.innerWidth < window.innerHeight) {
    els.playerWrap.dataset.visualOrient = "landscape";
    updateOrientationButtons("landscape");
    els.playerMeta.textContent = "Landscape view enabled";
    return;
  }

  if (isCoarse && mode === "portrait") {
    updateOrientationButtons("portrait");
    els.playerMeta.textContent = "Portrait view enabled";
    return;
  }

  updateOrientationButtons("auto");
  els.playerMeta.textContent = "Orientation lock requires a supported mobile browser";
}

els.playerFullscreenBtn.addEventListener("click", async () => {
  try {
    if (isPlayerFullscreen()) {
      await exitPlayerFullscreen();
      unlockOrientation();
    } else {
      await enterPlayerFullscreen();
    }
  } catch {
    if (els.videoPlayer.webkitEnterFullscreen) {
      els.videoPlayer.webkitEnterFullscreen();
    }
  }
  updateFullscreenButton();
});

for (const btn of document.querySelectorAll(".orient-btn")) {
  btn.addEventListener("click", () => {
    setOrientationLock(btn.dataset.orient);
  });
}

document.addEventListener("fullscreenchange", () => {
  updateFullscreenButton();
  if (!isPlayerFullscreen() && state.player.orientation !== "auto") {
    unlockOrientation();
  }
});

els.playerDialog.addEventListener("close", () => {
  exitPlayerFullscreen().catch(() => {});
  unlockOrientation();
  els.videoPlayer.pause();
  els.videoPlayer.removeAttribute("src");
  els.videoPlayer.load();
});

function renderLightboxFrame() {
  const { images, index } = state.lightbox;
  if (!images.length) return;
  els.lightboxImage.src = images[index];
  els.imageDialogCounter.textContent = `${index + 1} / ${images.length}`;
  const single = images.length <= 1;
  els.prevImageBtn.hidden = single;
  els.nextImageBtn.hidden = single;

  const minis = els.lightboxThumbs.querySelectorAll(".lightbox-mini");
  minis.forEach((btn, idx) => {
    btn.classList.toggle("is-active", idx === index);
    if (idx === index) {
      btn.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
    }
  });
}

function stepLightbox(delta) {
  const { images, index } = state.lightbox;
  if (images.length <= 1) return;
  state.lightbox.index = (index + delta + images.length) % images.length;
  renderLightboxFrame();
}

function openLightbox(title, images, startIndex = 0) {
  if (!images.length) return;
  state.lightbox.title = title || "Preview";
  state.lightbox.images = images;
  state.lightbox.index = Math.max(0, Math.min(startIndex, images.length - 1));

  els.imageDialogTitle.textContent = state.lightbox.title;
  els.lightboxThumbs.replaceChildren();
  els.lightboxThumbs.hidden = images.length <= 1;

  images.forEach((src, idx) => {
    const mini = document.createElement("button");
    mini.type = "button";
    mini.className = "lightbox-mini";
    mini.setAttribute("aria-label", `Preview ${idx + 1}`);
    mini.addEventListener("click", () => {
      state.lightbox.index = idx;
      renderLightboxFrame();
    });
    const img = document.createElement("img");
    img.referrerPolicy = "no-referrer";
    img.alt = "";
    img.src = src;
    mini.appendChild(img);
    els.lightboxThumbs.appendChild(mini);
  });

  renderLightboxFrame();
  els.imageDialog.showModal();
}

els.prevImageBtn.addEventListener("click", () => stepLightbox(-1));
els.nextImageBtn.addEventListener("click", () => stepLightbox(1));

els.lightboxStage.addEventListener("touchstart", (e) => {
  if (e.touches.length !== 1) return;
  state.lightbox.touchStartX = e.touches[0].clientX;
  state.lightbox.touchStartY = e.touches[0].clientY;
}, { passive: true });

els.lightboxStage.addEventListener("touchend", (e) => {
  if (state.lightbox.touchStartX === null || !e.changedTouches.length) return;
  const dx = e.changedTouches[0].clientX - state.lightbox.touchStartX;
  const dy = e.changedTouches[0].clientY - state.lightbox.touchStartY;
  state.lightbox.touchStartX = null;
  state.lightbox.touchStartY = null;
  if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(dy)) {
    stepLightbox(dx < 0 ? 1 : -1);
  }
}, { passive: true });

document.addEventListener("keydown", (e) => {
  if (!els.imageDialog.open) return;
  if (e.key === "ArrowLeft") {
    e.preventDefault();
    stepLightbox(-1);
  } else if (e.key === "ArrowRight") {
    e.preventDefault();
    stepLightbox(1);
  }
});

els.imageDialog.addEventListener("close", () => {
  els.lightboxImage.removeAttribute("src");
  state.lightbox.images = [];
});

async function queueDownload(item, btn) {
  btn.disabled = true;
  btn.textContent = "Queueing…";
  try {
    await apiJson("/api/downloads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_url: item.page_url }),
    });
    btn.textContent = "Queued";
    loadDownloadsAndLibrary();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Retry Download";
    alert(`Download failed to start: ${err.message}`);
  }
}

async function loadDownloadsAndLibrary() {
  try {
    const data = await apiJson("/api/downloads");
    const activeCount = data.jobs.filter(
      (j) => j.status === "queued" || j.status === "downloading"
    ).length;

    els.activeJobsBadge.textContent = String(activeCount);
    els.activeJobsBadge.hidden = activeCount === 0;
    els.libraryCountBadge.textContent = String(data.files.length);

    renderJobs(data.jobs);
    renderLibrary(data.files);

    if (activeCount > 0 && !state.pollTimer) {
      state.pollTimer = setInterval(loadDownloadsAndLibrary, 1500);
    } else if (activeCount === 0 && state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  } catch {
    // Ignore transient polling errors
  }
}

function renderJobs(jobs) {
  els.jobsList.replaceChildren();
  if (!jobs.length) {
    const empty = document.createElement("p");
    empty.className = "status-line";
    empty.textContent = "No downloads queued yet.";
    els.jobsList.appendChild(empty);
    return;
  }

  for (const job of jobs) {
    const card = document.createElement("article");
    card.className = "card";

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = job.name;

    const pct =
      job.total_bytes && job.total_bytes > 0
        ? Math.min(100, Math.round((job.bytes_done / job.total_bytes) * 100))
        : 0;

    const track = document.createElement("div");
    track.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    fill.style.width = `${pct}%`;
    track.appendChild(fill);

    const meta = document.createElement("p");
    meta.className = "status-line";
    meta.textContent = `${job.status.toUpperCase()} · ${formatBytes(job.bytes_done)} / ${formatBytes(job.total_bytes)} (${pct}%) · ${job.message}`;

    card.append(title, track, meta);
    els.jobsList.appendChild(card);
  }
}

function renderLibrary(files) {
  els.libraryList.replaceChildren();
  if (!files.length) {
    const empty = document.createElement("p");
    empty.className = "status-line";
    empty.textContent = "No downloaded videos in downloads/ yet.";
    els.libraryList.appendChild(empty);
    return;
  }

  for (const file of files) {
    const card = document.createElement("article");
    card.className = "card";

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = file.filename;

    const meta = document.createElement("p");
    meta.className = "status-line";
    meta.textContent = formatBytes(file.size_bytes);

    const actions = document.createElement("div");
    actions.className = "card-actions";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-primary btn-sm";
    playBtn.textContent = "Play";
    playBtn.addEventListener("click", () =>
      openPlayer({ name: file.filename, filename: file.filename, media_url: file.media_url })
    );

    const saveLink = document.createElement("a");
    saveLink.className = "btn btn-secondary btn-sm";
    saveLink.href = file.download_url;
    saveLink.textContent = "Save to Device";

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      state.pendingDeleteFile = file.filename;
      els.confirmBody.textContent = `Delete "${file.filename}" from the VPS?`;
      els.confirmDialog.showModal();
    });

    actions.append(playBtn, saveLink, delBtn);
    card.append(title, meta, actions);
    els.libraryList.appendChild(card);
  }
}

els.confirmDialog.addEventListener("close", async () => {
  const choice = els.confirmDialog.returnValue;
  els.confirmDialog.returnValue = "";
  const filename = state.pendingDeleteFile;
  state.pendingDeleteFile = null;
  if (choice !== "delete" || !filename) return;

  try {
    await apiJson(`/api/library/${encodeURIComponent(filename)}`, { method: "DELETE" });
    loadDownloadsAndLibrary();
    loadCatalog(state.mode);
  } catch (err) {
    alert(`Delete failed: ${err.message}`);
  }
});

async function refreshScrapeStatus() {
  try {
    const s = await apiJson("/api/scrape");
    els.startScrapeBtn.disabled = Boolean(s.running);
    if (s.running) {
      els.scrapeStatusText.textContent = `Phase: ${s.phase} · ${s.scraped}/${s.total || "?"} scraped`;
      setTimeout(refreshScrapeStatus, 2000);
    } else if (s.error) {
      els.scrapeStatusText.textContent = `Error: ${s.error}`;
    } else if (s.phase === "done") {
      els.scrapeStatusText.textContent = `Done (${s.scraped} videos indexed)`;
      loadCatalog(state.mode);
    } else {
      els.scrapeStatusText.textContent = "Idle";
    }
  } catch {
    // Ignore
  }
}

els.openScrapeBtn.addEventListener("click", () => {
  refreshScrapeStatus();
  els.scrapeDialog.showModal();
});

els.scrapeForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = els.scrapeUrlInput.value.trim();
  const maxPagesRaw = els.scrapePagesInput.value.trim();
  const payload = {
    url: url || undefined,
    max_pages: maxPagesRaw ? Number(maxPagesRaw) : null,
  };
  await apiJson("/api/scrape", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  refreshScrapeStatus();
});

for (const btn of document.querySelectorAll(".tab")) {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
}

els.searchForm.addEventListener("submit", (e) => {
  e.preventDefault();
  loadCatalog(els.searchInput.value.trim() ? "search" : "random");
});

els.randomBtn.addEventListener("click", () => loadCatalog("random"));
els.minMinutesSelect.addEventListener("change", () => loadCatalog(state.mode));
els.topSelect.addEventListener("change", () => loadCatalog(state.mode));
els.imagesSelect.addEventListener("change", () => loadCatalog(state.mode));
els.refreshDownloadsBtn.addEventListener("click", loadDownloadsAndLibrary);
els.refreshLibraryBtn.addEventListener("click", loadDownloadsAndLibrary);

loadCatalog("random");
loadDownloadsAndLibrary();
