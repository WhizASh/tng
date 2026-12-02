"use strict";

const state = {
  tab: "discover",
  librarySubtab: "saved",
  mode: "random",
  pollTimer: null,
  pendingDeleteFile: null,
  bookmarkedUrls: new Set(),
  librarySig: null,
  bookmarksSig: null,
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
  tabsNav: document.querySelector(".tabs"),
  tabIndicator: document.getElementById("tabIndicator"),
  themeToggleBtn: document.getElementById("themeToggleBtn"),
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
  bookmarksList: document.getElementById("bookmarksList"),
  librarySavedView: document.getElementById("librarySavedView"),
  libraryBookmarksView: document.getElementById("libraryBookmarksView"),
  librarySavedSubtab: document.getElementById("librarySavedSubtab"),
  libraryBookmarksSubtab: document.getElementById("libraryBookmarksSubtab"),
  librarySavedSubtabCount: document.getElementById("librarySavedSubtabCount"),
  libraryBookmarksSubtabCount: document.getElementById("libraryBookmarksSubtabCount"),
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
  confirmCancelBtn: document.getElementById("confirmCancelBtn"),
  confirmDeleteBtn: document.getElementById("confirmDeleteBtn"),
  openScrapeBtn: document.getElementById("openScrapeBtn"),
  scrapeDialog: document.getElementById("scrapeDialog"),
  scrapeForm: document.getElementById("scrapeForm"),
  savedLinksSelect: document.getElementById("savedLinksSelect"),
  deleteSavedLinkBtn: document.getElementById("deleteSavedLinkBtn"),
  scrapeUrlInput: document.getElementById("scrapeUrlInput"),
  scrapeLabelInput: document.getElementById("scrapeLabelInput"),
  saveScrapeLinkBtn: document.getElementById("saveScrapeLinkBtn"),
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

function applyTheme(theme) {
  const next = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = next === "light" ? "#dfdedb" : "#0a0d14";
  if (els.themeToggleBtn) {
    els.themeToggleBtn.setAttribute(
      "aria-label",
      next === "light" ? "Switch to dark mode" : "Switch to light mode"
    );
  }
  try {
    localStorage.setItem("tng_theme", next);
  } catch {
    // Ignore storage errors in private browsing
  }
}

let prevTabMetrics = null;

function moveTabIndicator(jump = false) {
  const nav = els.tabsNav;
  const ind = els.tabIndicator;
  if (!nav || !ind) return;
  const active = nav.querySelector(".tab.is-active");
  if (!active) return;

  const navRect = nav.getBoundingClientRect();
  const actRect = active.getBoundingClientRect();
  if (!actRect.width || !actRect.height) return;

  const x = actRect.left - navRect.left;
  const y = actRect.top - navRect.top;
  const w = actRect.width;
  const h = actRect.height;

  nav.classList.add("m-has-ind");
  ind.classList.add("is-ready");

  if (jump || !prevTabMetrics) {
    ind.classList.add("is-jump");
    ind.style.setProperty("--w", `${w}px`);
    ind.style.setProperty("--h", `${h}px`);
    ind.style.setProperty("--x", `${x}px`);
    ind.style.setProperty("--y", `${y}px`);
    ind.style.setProperty("--sx", "1");
    ind.style.setProperty("--sy", "1");
    ind.offsetWidth;
    ind.classList.remove("is-jump");
  } else {
    const sx = prevTabMetrics.w / w;
    const sy = prevTabMetrics.h / h;
    ind.classList.add("is-jump");
    ind.style.setProperty("--w", `${w}px`);
    ind.style.setProperty("--h", `${h}px`);
    ind.style.setProperty("--x", `${prevTabMetrics.x}px`);
    ind.style.setProperty("--y", `${prevTabMetrics.y}px`);
    ind.style.setProperty("--sx", `${sx}`);
    ind.style.setProperty("--sy", `${sy}`);
    ind.offsetWidth;
    ind.classList.remove("is-jump");
    ind.style.setProperty("--x", `${x}px`);
    ind.style.setProperty("--y", `${y}px`);
    ind.style.setProperty("--sx", "1");
    ind.style.setProperty("--sy", "1");
  }

  prevTabMetrics = { x, y, w, h };
}

function switchTab(tabName) {
  state.tab = tabName;
  for (const btn of document.querySelectorAll(".tab")) {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  }
  for (const name of ["discover", "downloads", "library"]) {
    document.getElementById(`panel-${name}`).hidden = name !== tabName;
  }
  els.searchForm.hidden = tabName !== "discover";
  moveTabIndicator(false);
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

function createThumbsGrid(thumbList, titleText) {
  if (!thumbList || !thumbList.length) return null;
  const thumbs = document.createElement("div");
  thumbs.className = "thumbs";
  thumbList.forEach((src, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "thumb-btn";
    btn.setAttribute("aria-label", `Enlarge preview ${idx + 1} of ${thumbList.length}`);
    btn.addEventListener("click", () => openLightbox(titleText, thumbList, idx));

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
  return thumbs;
}

function switchLibrarySubtab(subtab) {
  const next = subtab === "bookmarks" ? "bookmarks" : "saved";
  state.librarySubtab = next;
  const savedActive = next === "saved";
  if (els.librarySavedSubtab) {
    els.librarySavedSubtab.classList.toggle("is-active", savedActive);
    els.librarySavedSubtab.setAttribute("aria-selected", savedActive ? "true" : "false");
  }
  if (els.libraryBookmarksSubtab) {
    els.libraryBookmarksSubtab.classList.toggle("is-active", !savedActive);
    els.libraryBookmarksSubtab.setAttribute("aria-selected", !savedActive ? "true" : "false");
  }
  if (els.librarySavedView) els.librarySavedView.hidden = !savedActive;
  if (els.libraryBookmarksView) els.libraryBookmarksView.hidden = savedActive;
}

function setBookmarkBtnState(btn, bookmarked) {
  btn.classList.toggle("is-bookmarked", bookmarked);
  btn.setAttribute("aria-pressed", bookmarked ? "true" : "false");
  btn.textContent = bookmarked ? "Bookmarked" : "Bookmark";
}

function syncBookmarkCountBadges(fileCount, bookmarkCount) {
  if (els.librarySavedSubtabCount && typeof fileCount === "number") {
    els.librarySavedSubtabCount.textContent = String(fileCount);
  }
  if (els.libraryBookmarksSubtabCount && typeof bookmarkCount === "number") {
    els.libraryBookmarksSubtabCount.textContent = String(bookmarkCount);
  }
  const filesNum = Number(els.librarySavedSubtabCount?.textContent || 0);
  const bmNum = Number(els.libraryBookmarksSubtabCount?.textContent || 0);
  els.libraryCountBadge.textContent = String(filesNum + bmNum);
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

  for (const [idx, item] of items.entries()) {
    const card = document.createElement("article");
    card.className = "card";
    if (idx < 8) {
      card.classList.add("is-entering");
      card.style.animationDelay = `${idx * 24}ms`;
    }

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

    const thumbs = createThumbsGrid(item.thumbs || [], item.name);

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
      const bmBtn = document.createElement("button");
      bmBtn.type = "button";
      bmBtn.className = "btn btn-secondary btn-sm";
      bmBtn.dataset.bookmarkUrl = item.page_url;
      setBookmarkBtnState(bmBtn, Boolean(item.bookmarked || state.bookmarkedUrls.has(item.page_url)));
      bmBtn.addEventListener("click", () => toggleBookmark(item, bmBtn));
      actions.appendChild(bmBtn);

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

async function stopDownload(pageUrl, btn) {
  btn.disabled = true;
  btn.textContent = "Stopping…";
  try {
    await apiJson("/api/downloads/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_url: pageUrl }),
    });
    await loadDownloadsAndLibrary();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Stop";
    alert(`Could not stop download: ${err.message}`);
  }
}

async function resumeDownload(pageUrl, btn) {
  btn.disabled = true;
  btn.textContent = "Resuming…";
  try {
    await apiJson("/api/downloads/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_url: pageUrl }),
    });
    await loadDownloadsAndLibrary();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = "Resume";
    alert(`Could not resume download: ${err.message}`);
  }
}

async function toggleBookmark(item, btn, forceRemove = false) {
  if (!item?.page_url) return;
  const currentlyBookmarked = forceRemove || state.bookmarkedUrls.has(item.page_url);
  if (btn) btn.disabled = true;
  try {
    const thumbCount = Number(els.imagesSelect?.value) > 0 ? Number(els.imagesSelect.value) : 5;
    const endpoint = currentlyBookmarked
      ? `/api/bookmarks/remove?thumbs=${thumbCount}`
      : `/api/bookmarks?thumbs=${thumbCount}`;
    const payload = currentlyBookmarked
      ? { page_url: item.page_url }
      : {
          page_url: item.page_url,
          name: item.name || item.page_url,
          duration: item.duration || "",
          url: item.url || "",
        };
    const data = await apiJson(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const list = data.bookmarks || [];
    state.bookmarkedUrls = new Set(list.map((b) => b.page_url));
    state.bookmarksSig = null;
    syncBookmarkCountBadges(undefined, list.length);
    renderBookmarks(list);
    for (const discoverBtn of els.discoverList.querySelectorAll("[data-bookmark-url]")) {
      setBookmarkBtnState(
        discoverBtn,
        state.bookmarkedUrls.has(discoverBtn.dataset.bookmarkUrl)
      );
    }
  } catch (err) {
    alert(`Could not update bookmark: ${err.message}`);
  } finally {
    if (btn && btn.isConnected) btn.disabled = false;
  }
}

async function loadDownloadsAndLibrary() {
  try {
    const thumbCount = Number(els.imagesSelect?.value) > 0 ? Number(els.imagesSelect.value) : 5;
    const [data, bmData] = await Promise.all([
      apiJson(`/api/downloads?thumbs=${thumbCount}`),
      apiJson(`/api/bookmarks?thumbs=${thumbCount}`),
    ]);
    const activeCount = data.jobs.filter(
      (j) => j.status === "queued" || j.status === "downloading"
    ).length;
    const bookmarks = bmData.bookmarks || [];
    state.bookmarkedUrls = new Set(bookmarks.map((b) => b.page_url));

    els.activeJobsBadge.textContent = String(activeCount);
    els.activeJobsBadge.hidden = activeCount === 0;
    syncBookmarkCountBadges(data.files.length, bookmarks.length);

    renderJobs(data.jobs);
    renderLibrary(data.files);
    renderBookmarks(bookmarks);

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

    const hasTotal = Boolean(job.total_bytes && job.total_bytes > 0);
    const pct = hasTotal
      ? Math.min(100, Math.round((job.bytes_done / job.total_bytes) * 100))
      : job.status === "done"
        ? 100
        : 0;
    const isIndeterminate = job.status === "downloading" && !hasTotal;

    const metaHead = document.createElement("div");
    metaHead.className = "card-meta";
    const statusBadge = document.createElement("span");
    if (job.status === "done") {
      statusBadge.className = "badge-ok";
    } else if (job.status === "paused") {
      statusBadge.className = "badge-warn";
    } else if (job.status === "failed") {
      statusBadge.className = "badge-err";
    } else {
      statusBadge.className = "badge-dur";
    }
    statusBadge.textContent = job.status.toUpperCase();
    metaHead.appendChild(statusBadge);

    const pctBadge = document.createElement("span");
    pctBadge.className = "badge-dur";
    pctBadge.textContent = hasTotal || job.status === "done" ? `${pct}%` : "Downloading";
    metaHead.appendChild(pctBadge);

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = job.name;

    const track = document.createElement("div");
    track.className = "progress-track";
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    if (!isIndeterminate) {
      track.setAttribute("aria-valuenow", String(pct));
    }

    const fill = document.createElement("div");
    fill.className = "progress-fill";
    if (isIndeterminate) {
      fill.classList.add("is-indeterminate");
    } else {
      fill.style.width = `${pct}%`;
    }
    track.appendChild(fill);

    const meta = document.createElement("p");
    meta.className = "status-line mono";
    const totalLabel = hasTotal ? formatBytes(job.total_bytes) : "Unknown size";
    meta.textContent = `${formatBytes(job.bytes_done)} / ${totalLabel} · ${job.message}`;

    const actions = document.createElement("div");
    actions.className = "card-actions";
    if (job.status === "queued" || job.status === "downloading") {
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.className = "btn btn-secondary btn-sm";
      const stopping = job.message === "Stopping...";
      stopBtn.disabled = stopping;
      stopBtn.textContent = stopping ? "Stopping…" : "Stop Download";
      stopBtn.addEventListener("click", () => stopDownload(job.page_url, stopBtn));
      actions.appendChild(stopBtn);
    } else if (job.status === "paused" || job.status === "failed") {
      const resumeBtn = document.createElement("button");
      resumeBtn.type = "button";
      resumeBtn.className = "btn btn-primary btn-sm";
      resumeBtn.textContent = job.status === "paused" || job.bytes_done > 0 ? "Resume Download" : "Retry Download";
      resumeBtn.addEventListener("click", () => resumeDownload(job.page_url, resumeBtn));
      actions.appendChild(resumeBtn);
    }

    if (actions.childElementCount > 0) {
      card.append(metaHead, title, track, meta, actions);
    } else {
      card.append(metaHead, title, track, meta);
    }
    els.jobsList.appendChild(card);
  }
}

function renderLibrary(files) {
  const sig = JSON.stringify(
    files.map((f) => [f.filename, f.size_bytes, f.modified_at, (f.images || []).length])
  );
  if (sig === state.librarySig) return;
  state.librarySig = sig;

  els.libraryList.replaceChildren();
  if (!files.length) {
    const empty = document.createElement("p");
    empty.className = "status-line";
    empty.textContent = "No downloaded videos in downloads/ yet.";
    els.libraryList.appendChild(empty);
    return;
  }

  for (const [idx, file] of files.entries()) {
    const card = document.createElement("article");
    card.className = "card";
    if (idx < 8) {
      card.classList.add("is-entering");
      card.style.animationDelay = `${idx * 24}ms`;
    }

    const displayTitle = file.name || file.filename;
    const meta = document.createElement("div");
    meta.className = "card-meta";
    if (file.duration) {
      const dur = document.createElement("span");
      dur.className = "badge-dur";
      dur.textContent = file.duration;
      meta.appendChild(dur);
    }
    const sizeBadge = document.createElement("span");
    sizeBadge.className = "badge-dur";
    sizeBadge.textContent = formatBytes(file.size_bytes);
    meta.appendChild(sizeBadge);

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = displayTitle;

    const previewLimit = Number(els.imagesSelect?.value) > 0 ? Number(els.imagesSelect.value) : 5;
    const thumbs = createThumbsGrid((file.images || []).slice(0, previewLimit), displayTitle);

    const actions = document.createElement("div");
    actions.className = "card-actions";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-primary btn-sm";
    playBtn.textContent = "Play";
    playBtn.addEventListener("click", () =>
      openPlayer({ name: displayTitle, filename: file.filename, media_url: file.media_url })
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
      if (els.confirmDeleteBtn) {
        els.confirmDeleteBtn.disabled = false;
        els.confirmDeleteBtn.textContent = "Delete";
      }
      els.confirmDialog.showModal();
    });

    actions.append(playBtn, saveLink, delBtn);
    if (thumbs) {
      card.append(meta, title, thumbs, actions);
    } else {
      card.append(meta, title, actions);
    }
    els.libraryList.appendChild(card);
  }
}

function renderBookmarks(bookmarks) {
  if (!els.bookmarksList) return;
  const sig = JSON.stringify(
    bookmarks.map((b) => [b.page_url, b.downloaded, (b.thumbs || []).length])
  );
  if (sig === state.bookmarksSig) return;
  state.bookmarksSig = sig;

  els.bookmarksList.replaceChildren();
  if (!bookmarks.length) {
    const empty = document.createElement("p");
    empty.className = "status-line";
    empty.textContent = "No bookmarked videos yet. Use Bookmark on any Discover video to save it here.";
    els.bookmarksList.appendChild(empty);
    return;
  }

  for (const [idx, item] of bookmarks.entries()) {
    const card = document.createElement("article");
    card.className = "card";
    if (idx < 8) {
      card.classList.add("is-entering");
      card.style.animationDelay = `${idx * 24}ms`;
    }

    const displayTitle = item.name || item.page_url;
    const meta = document.createElement("div");
    meta.className = "card-meta";
    if (item.duration) {
      const dur = document.createElement("span");
      dur.className = "badge-dur";
      dur.textContent = item.duration;
      meta.appendChild(dur);
    }
    const bmBadge = document.createElement("span");
    bmBadge.className = "badge-warn";
    bmBadge.textContent = "Bookmarked";
    meta.appendChild(bmBadge);

    if (item.downloaded) {
      const saved = document.createElement("span");
      saved.className = "badge-ok";
      saved.textContent = "Saved on VPS";
      meta.appendChild(saved);
    }

    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = displayTitle;

    const previewLimit = Number(els.imagesSelect?.value) > 0 ? Number(els.imagesSelect.value) : 5;
    const thumbs = createThumbsGrid((item.thumbs || []).slice(0, previewLimit), displayTitle);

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

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-ghost btn-sm";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => toggleBookmark(item, removeBtn, true));
    actions.appendChild(removeBtn);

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
    els.bookmarksList.appendChild(card);
  }
}

async function confirmPendingDelete() {
  const filename = state.pendingDeleteFile;
  if (!filename) {
    els.confirmDialog.close("cancel");
    return;
  }
  if (els.confirmDeleteBtn) {
    els.confirmDeleteBtn.disabled = true;
    els.confirmDeleteBtn.textContent = "Deleting…";
  }
  try {
    await apiJson("/api/library/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename }),
    });
    state.pendingDeleteFile = null;
    state.librarySig = null;
    state.bookmarksSig = null;
    els.confirmDialog.close("delete");
    await loadDownloadsAndLibrary();
    loadCatalog(state.mode);
  } catch (err) {
    if (els.confirmDeleteBtn) {
      els.confirmDeleteBtn.disabled = false;
      els.confirmDeleteBtn.textContent = "Delete";
    }
    els.confirmDialog.close("error");
    alert(`Delete failed: ${err.message}`);
  }
}

if (els.confirmCancelBtn) {
  els.confirmCancelBtn.addEventListener("click", () => {
    state.pendingDeleteFile = null;
    els.confirmDialog.close("cancel");
  });
}

if (els.confirmDeleteBtn) {
  els.confirmDeleteBtn.addEventListener("click", confirmPendingDelete);
}

els.confirmDialog.addEventListener("close", () => {
  state.pendingDeleteFile = null;
  if (els.confirmDeleteBtn) {
    els.confirmDeleteBtn.disabled = false;
    els.confirmDeleteBtn.textContent = "Delete";
  }
});

let scrapePollTimer = null;

function renderSavedLinks(links, selectUrl = "") {
  els.savedLinksSelect.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = links.length ? "Select a saved link…" : "No saved links yet";
  els.savedLinksSelect.appendChild(placeholder);

  for (const item of links) {
    const opt = document.createElement("option");
    opt.value = item.url;
    opt.dataset.label = item.label || "";
    opt.textContent = item.label && item.label !== item.url ? `${item.label} — ${item.url}` : item.url;
    if (selectUrl && item.url === selectUrl) {
      opt.selected = true;
    }
    els.savedLinksSelect.appendChild(opt);
  }
  els.deleteSavedLinkBtn.disabled = !els.savedLinksSelect.value;
}

async function loadScrapeLinks(selectUrl = "") {
  try {
    const data = await apiJson("/api/scrape/links");
    renderSavedLinks(data.links || [], selectUrl);
  } catch {
    // Ignore transient fetch errors
  }
}

async function refreshScrapeStatus() {
  if (scrapePollTimer) {
    clearTimeout(scrapePollTimer);
    scrapePollTimer = null;
  }
  try {
    const s = await apiJson("/api/scrape");
    els.startScrapeBtn.disabled = Boolean(s.running);
    if (s.running) {
      els.scrapeStatusText.textContent = `Phase: ${s.phase} · ${s.scraped}/${s.total || "?"} scraped`;
      scrapePollTimer = setTimeout(refreshScrapeStatus, 2000);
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

els.savedLinksSelect.addEventListener("change", () => {
  const chosenUrl = els.savedLinksSelect.value;
  const selectedOpt = els.savedLinksSelect.selectedOptions[0];
  els.deleteSavedLinkBtn.disabled = !chosenUrl;
  if (!chosenUrl) return;
  els.scrapeUrlInput.value = chosenUrl;
  els.scrapeLabelInput.value = selectedOpt?.dataset.label || "";
});

els.saveScrapeLinkBtn.addEventListener("click", async () => {
  const url = els.scrapeUrlInput.value.trim();
  if (!url) {
    els.scrapeStatusText.textContent = "Enter a listing URL first.";
    els.scrapeUrlInput.focus();
    return;
  }
  try {
    const data = await apiJson("/api/scrape/links", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, label: els.scrapeLabelInput.value.trim() || null }),
    });
    renderSavedLinks(data.links || [], url);
    els.scrapeStatusText.textContent = "Link saved.";
  } catch (err) {
    els.scrapeStatusText.textContent = `Could not save link: ${err.message}`;
  }
});

els.deleteSavedLinkBtn.addEventListener("click", async () => {
  const url = els.savedLinksSelect.value;
  if (!url) return;
  try {
    const params = new URLSearchParams({ url });
    const data = await apiJson(`/api/scrape/links?${params.toString()}`, { method: "DELETE" });
    renderSavedLinks(data.links || []);
    if (els.scrapeUrlInput.value.trim() === url) {
      els.scrapeUrlInput.value = "";
      els.scrapeLabelInput.value = "";
    }
    els.scrapeStatusText.textContent = "Saved link removed.";
  } catch (err) {
    els.scrapeStatusText.textContent = `Could not remove link: ${err.message}`;
  }
});

els.openScrapeBtn.addEventListener("click", () => {
  loadScrapeLinks(els.scrapeUrlInput.value.trim());
  refreshScrapeStatus();
  els.scrapeDialog.showModal();
});

els.scrapeForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = els.scrapeUrlInput.value.trim();
  const label = els.scrapeLabelInput.value.trim();
  const maxPagesRaw = els.scrapePagesInput.value.trim();
  const payload = {
    url: url || undefined,
    label: label || null,
    max_pages: maxPagesRaw ? Number(maxPagesRaw) : null,
  };
  try {
    await apiJson("/api/scrape", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    await loadScrapeLinks(url);
    refreshScrapeStatus();
  } catch (err) {
    els.scrapeStatusText.textContent = `Scrape failed to start: ${err.message}`;
  }
});

for (const btn of document.querySelectorAll(".tab")) {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
}

for (const btn of [els.librarySavedSubtab, els.libraryBookmarksSubtab]) {
  if (btn) {
    btn.addEventListener("click", () => switchLibrarySubtab(btn.dataset.libraryTab));
  }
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

if (els.themeToggleBtn) {
  els.themeToggleBtn.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    applyTheme(current === "light" ? "dark" : "light");
  });
}

window.addEventListener("resize", () => moveTabIndicator(true));
if (document.fonts && document.fonts.ready) {
  document.fonts.ready.then(() => moveTabIndicator(true));
}

applyTheme(document.documentElement.dataset.theme || "dark");
requestAnimationFrame(() => moveTabIndicator(true));
loadCatalog("random");
loadDownloadsAndLibrary();
