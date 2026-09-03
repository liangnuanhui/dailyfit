/* ForgeBoard frontend */
(() => {
  const VIEWS = ["today", "plan", "log", "review", "library", "account"];
  const state = {
    data: null,
    view: "today",
    drawerDate: null,
    parseResult: null,
    calYear: null,
    calMonth: null, // 0-based
    /** When true, calendar month tracks server `today` (until user flips months) */
    calFollowToday: true,
    dragDate: null,
    /** When true, calendar taps pick days to swap instead of opening the drawer. */
    swapMode: false,
    /** @type {string|null} first day selected while swapMode is on */
    swapPick: null,
    auth: { authRequired: false, authenticated: true },
    /** True while a day mutation is in flight — blocks double submit. */
    busy: false,
    /** Review page duration unit: "min" (default) or "h". */
    reviewUnit: "min",
    reviewRangeStart: "",
    reviewRangeEnd: "",
  };

  /** Local calendar date YYYY-MM-DD (avoid UTC from toISOString near midnight). */
  function localDateStr(d = new Date()) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function todayDateStr() {
    return state.data?.today || localDateStr();
  }

  function isCalOnTodayMonth() {
    const d = new Date(todayDateStr() + "T00:00:00");
    return state.calYear === d.getFullYear() && state.calMonth === d.getMonth();
  }

  /** Snap calendar to the month that contains `today`. */
  function syncCalToToday() {
    const t = todayDateStr();
    const d = new Date(t + "T00:00:00");
    state.calYear = d.getFullYear();
    state.calMonth = d.getMonth();
    state.calFollowToday = true;
  }

  /** Touch / coarse pointer: prefer tap-to-swap over HTML5 drag */
  function isCoarsePointer() {
    try {
      return (
        window.matchMedia("(pointer: coarse)").matches ||
        window.matchMedia("(hover: none)").matches
      );
    } catch {
      return "ontouchstart" in window;
    }
  }

  function shortMd(dateStr) {
    if (!dateStr || dateStr.length < 10) return dateStr || "";
    return `${+dateStr.slice(5, 7)}/${+dateStr.slice(8, 10)}`;
  }

  function updateSwapUi() {
    const toggle = $("#swap-toggle");
    const cancel = $("#swap-cancel");
    const hint = $("#swap-hint");
    const grid = $("#cal-grid");
    if (toggle) {
      toggle.classList.toggle("swap-on", !!state.swapMode);
      toggle.textContent = state.swapMode ? "交换中" : "交换";
      toggle.setAttribute("aria-pressed", state.swapMode ? "true" : "false");
    }
    if (cancel) cancel.hidden = !state.swapMode;
    if (grid) grid.classList.toggle("swap-mode", !!state.swapMode);
    $$("#cal-grid .swap-selected").forEach((el) => el.classList.remove("swap-selected"));
    if (state.swapPick) {
      const el = $(`#cal-grid [data-date="${state.swapPick}"]`);
      if (el) el.classList.add("swap-selected");
    }
    if (hint) {
      if (!state.swapMode) {
        hint.hidden = true;
        hint.textContent = "";
      } else if (state.swapPick) {
        hint.hidden = false;
        hint.textContent = `已选 ${shortMd(state.swapPick)} · 再点另一天，确认后交换`;
      } else {
        hint.hidden = false;
        hint.textContent = "交换模式：点第一天，再点第二天。点「取消」退出。";
      }
    }
  }

  function clearSwapPick() {
    state.swapPick = null;
    updateSwapUi();
  }

  function exitSwapMode(msg) {
    state.swapMode = false;
    state.swapPick = null;
    updateSwapUi();
    if (msg) toast(msg);
  }

  function enterSwapMode() {
    state.swapMode = true;
    state.swapPick = null;
    updateSwapUi();
    toast("交换模式：先点一天，再点另一天");
  }

  function setSwapPick(dateStr) {
    state.swapPick = dateStr;
    updateSwapUi();
  }

  function askConfirm(message) {
    return new Promise((resolve) => {
      const existing = $("#confirm-gate");
      if (existing) existing.remove();
      const wrap = document.createElement("div");
      wrap.id = "confirm-gate";
      wrap.className = "confirm-gate";
      wrap.innerHTML = `
        <div class="confirm-card" role="dialog" aria-modal="true">
          <p>${escapeHtml(message)}</p>
          <div class="confirm-actions">
            <button class="btn" type="button" data-confirm="no">取消</button>
            <button class="btn primary" type="button" data-confirm="yes">交换</button>
          </div>
        </div>`;
      const finish = (ok) => {
        wrap.remove();
        resolve(ok);
      };
      wrap.addEventListener("click", (e) => {
        if (e.target === wrap) finish(false);
      });
      wrap.addEventListener("keydown", (e) => {
        if (e.key === "Escape") finish(false);
      });
      wrap.querySelector('[data-confirm="no"]').onclick = () => finish(false);
      wrap.querySelector('[data-confirm="yes"]').onclick = () => finish(true);
      document.body.appendChild(wrap);
      wrap.querySelector('[data-confirm="yes"]').focus();
    });
  }

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  function toast(msg, ms = 2800) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    if (ms == null || ms === 0) return;
    toast._t = setTimeout(() => t.classList.remove("show"), ms);
  }

  function extraAlreadyOnDay(dateStr, urlOrId) {
    const vid = videoIdFromUrl(urlOrId) || urlOrId;
    if (!vid) return false;
    return (dayMap()[dateStr]?.extras || []).some((ex) => (ex.videoId || ex.id) === vid);
  }

  function durationFromTitle(title) {
    const m = String(title || "").match(/(\d+)\s*min\b/i);
    return m ? parseInt(m[1], 10) * 60 : null;
  }

  function setDrawerBusy(on, label) {
    state.busy = !!on;
    const drawer = $("#drawer");
    if (!drawer) return;
    $$("button", drawer).forEach((btn) => {
      if (btn.hasAttribute("data-close")) return;
      btn.disabled = !!on;
    });
    const go = $("#link-go");
    if (go) {
      if (on && label) {
        if (!go.dataset.prevLabel) go.dataset.prevLabel = go.textContent;
        go.textContent = label;
      } else if (go.dataset.prevLabel) {
        go.textContent = go.dataset.prevLabel;
        delete go.dataset.prevLabel;
      }
    }
  }

  async function runBusy(label, fn) {
    if (state.busy) return;
    setDrawerBusy(true, label);
    try {
      await fn();
    } finally {
      setDrawerBusy(false);
    }
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && data.authRequired) {
      state.auth = { authRequired: true, authenticated: false };
      showLogin(true);
      throw new Error(data.error || "未登录");
    }
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  function showLogin(show) {
    $("#login-gate").classList.toggle("show", !!show);
    $("#app").style.visibility = show ? "hidden" : "visible";
  }

  /** Badge: branch@shortSha from build-info.json (written at CD / docker build) */
  async function loadBuildBadge() {
    const el = $("#deploy-marker");
    if (!el) return;
    try {
      const res = await fetch("/static/build-info.json", { cache: "no-store" });
      if (!res.ok) return;
      const info = await res.json();
      const ref = String(info.ref || "local").replace(/^refs\/heads\//, "");
      const sha = String(info.sha || "dev").slice(0, 7);
      el.textContent = `${ref}@${sha}`;
      const tip = [ref, sha, info.builtAt, info.runId].filter(Boolean).join(" · ");
      el.title = `部署版本 ${tip}`;
    } catch {
      /* keep HTML fallback */
    }
  }

  async function checkAuthAndLoad() {
    loadBuildBadge();
    try {
      state.auth = await api("/api/auth/status");
      if (state.auth.authRequired && !state.auth.authenticated) {
        showLogin(true);
        return;
      }
      showLogin(false);
      await refresh();
    } catch (e) {
      toast("无法连接服务: " + e.message);
    }
  }

  async function refresh() {
    $("#app").classList.add("loading");
    try {
      state.data = await api("/api/state");
      state.auth = state.data.auth || state.auth;
      // Follow current month on first load, after month rollover, or until user navigates away
      if (state.calYear == null || state.calFollowToday) {
        syncCalToToday();
      }
      render();
    } catch (e) {
      if (!String(e.message).includes("未登录")) toast("加载失败: " + e.message);
    } finally {
      $("#app").classList.remove("loading");
    }
  }

  function showView(name) {
    if (name !== "plan" && state.swapMode) {
      state.swapMode = false;
      state.swapPick = null;
    }
    state.view = name;
    $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    VIEWS.forEach((v) => $(`#view-${v}`).classList.toggle("active", v === name));
    renderView();
  }

  function schedule() {
    return state.data?.schedule || [];
  }

  function dayMap() {
    const m = {};
    for (const r of schedule()) m[r.date] = r;
    return m;
  }

  /**
   * Mirrors app/providers/ on the server. Library ids are namespaced —
   * `yt:dQw4w9WgXcQ`, `bili:BV1MB4y1r7fu` — so a bare id can never be
   * mistaken for the wrong source.
   */
  const PROVIDERS = {
    yt: {
      name: "YouTube",
      hosts: ["youtube.com", "youtu.be", "youtube-nocookie.com"],
      nativeIdFromUrl(u) {
        if ((u.hostname || "").includes("youtu.be")) {
          return u.pathname.replace(/^\//, "").split("/")[0] || null;
        }
        const v = u.searchParams.get("v");
        if (v) return v;
        const m = (u.pathname || "").match(/\/shorts\/([A-Za-z0-9_-]+)/);
        return m ? m[1] : null;
      },
      watchUrl: (native) => `https://www.youtube.com/watch?v=${native}`,
    },
    bili: {
      name: "哔哩哔哩",
      hosts: ["bilibili.com", "b23.tv"],
      nativeIdFromUrl(u) {
        const m = (u.pathname || "").match(/\/(BV[A-Za-z0-9]+|av\d+)/i);
        if (!m) return null;
        // 分P：p=1 和不带 p 是同一个视频，必须归一成同一个 id
        const p = parseInt(u.searchParams.get("p") || "1", 10);
        return p > 1 ? `${m[1]}?p=${p}` : m[1];
      },
      watchUrl: (native) => `https://www.bilibili.com/video/${native}`,
    },
  };

  const DEFAULT_PROVIDER = "yt"; // ids written before namespacing were all YouTube

  function splitId(videoId) {
    if (typeof videoId !== "string" || !videoId) return [DEFAULT_PROVIDER, ""];
    const i = videoId.indexOf(":");
    if (i <= 0 || i === videoId.length - 1) return [DEFAULT_PROVIDER, videoId];
    return [videoId.slice(0, i), videoId.slice(i + 1)];
  }

  function providerForUrl(raw) {
    try {
      const u = new URL(raw);
      const host = (u.hostname || "").toLowerCase();
      for (const [id, p] of Object.entries(PROVIDERS)) {
        if (p.hosts.some((h) => host === h || host.endsWith("." + h))) return [id, p, u];
      }
    } catch {
      /* not a URL */
    }
    return [null, null, null];
  }

  function providerName(videoId) {
    const [pid] = splitId(videoId);
    return (PROVIDERS[pid] || PROVIDERS[DEFAULT_PROVIDER]).name;
  }

  function videoIdFromUrl(raw) {
    const [pid, prov, u] = providerForUrl(raw);
    if (!prov) return null;
    const native = prov.nativeIdFromUrl(u);
    return native ? `${pid}:${native}` : null;
  }

  function watchUrl(vid, fallback) {
    const [pid, native] = splitId(vid);
    if (!native) return fallback;
    const prov = PROVIDERS[pid];
    return prov ? prov.watchUrl(native) : fallback;
  }

  function extraOpenUrl(ex) {
    return watchUrl(ex?.videoId || ex?.id, ex?.url);
  }

  function extraTitleLink(ex, prefix) {
    const label = escapeHtml((prefix || "") + (ex.title || ex.url || "加练"));
    const href = extraOpenUrl(ex);
    if (!href) return `<span>${label}</span>`;
    return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener">${label}</a>`;
  }

  function extraFromLibrary(url, titleHint) {
    const vid = videoIdFromUrl(url);
    const lib = vid && state.data?.store?.library?.videos?.[vid];
    if (lib) {
      return {
        videoId: lib.id || vid,
        id: lib.id || vid,
        title: lib.title || titleHint || url,
        url: watchUrl(lib.id || vid, lib.url || url),
        durationSec: lib.durationSec ?? null,
        keywords: lib.keywords || [],
      };
    }
    if (vid) {
      return { videoId: vid, id: vid, title: titleHint || url, url: watchUrl(vid, url), durationSec: null };
    }
    return null;
  }

  function fmtMin(sec) {
    if (sec == null) return "—";
    const m = Math.round(sec / 60);
    if (m < 60) return `${m} min`;
    return `${(m / 60).toFixed(1)} h`;
  }

  function fmtDuration(sec, unit = state.reviewUnit) {
    if (sec == null) return "—";
    if (unit === "h") {
      const h = sec / 3600;
      if (h === 0) return "0 h";
      return `${h < 10 ? h.toFixed(1) : Math.round(h)} h`;
    }
    return `${Math.round(sec / 60)} min`;
  }

  function rowDurationSec(row) {
    let secs = mainsDurationSec(row);
    for (const ex of row?.extras || []) {
      if (ex.durationSec) secs += Number(ex.durationSec) || 0;
    }
    return secs;
  }

  function extrasSummary(row) {
    const list = row?.extras || [];
    const secs = list.reduce((n, ex) => n + (Number(ex.durationSec) || 0), 0);
    return `加练 ×${list.length}${secs ? ` · ${fmtMin(secs)}` : ""}`;
  }

  // 跳过 keeps its own wording: only 顺延 rows push the main course forward.
  function extrasOnlyNote(row) {
    return row?.shiftSchedule === false ? "主课已跳过" : "主课顺延";
  }

  function durationInRange(startStr, endStr) {
    if (!startStr || !endStr) return 0;
    let a = startStr;
    let b = endStr;
    if (a > b) [a, b] = [b, a];
    let secs = 0;
    for (const r of schedule()) {
      if (!r.completed || r.date < a || r.date > b) continue;
      secs += rowDurationSec(r);
    }
    return secs;
  }

  function weekSpan(w) {
    if (!w?.weekStart || !w?.weekEnd) return "";
    return `${w.weekStart.slice(5).replace("-", "/")}–${w.weekEnd.slice(5).replace("-", "/")}`;
  }

  function niceCeiling(value, ticks = 4) {
    if (!value || value <= 0) return ticks;
    const raw = value / ticks;
    const pow = 10 ** Math.floor(Math.log10(raw));
    const n = raw / pow;
    const nice = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
    return nice * pow * ticks;
  }

  function durationAxisValue(sec, unit) {
    if (unit === "h") return (sec || 0) / 3600;
    return Math.round((sec || 0) / 60);
  }

  function dualLineChartSvg(weeks, unit) {
    const W = 720;
    const H = 228;
    const pad = { l: 40, r: 48, t: 18, b: 30 };
    const iw = W - pad.l - pad.r;
    const ih = H - pad.t - pad.b;
    const n = weeks.length || 1;
    const counts = weeks.map((w) => w.sessions || 0);
    const durs = weeks.map((w) => durationAxisValue(w.durationSec || 0, unit));
    const maxC = niceCeiling(Math.max(...counts, 1), 4);
    const maxD = niceCeiling(Math.max(...durs, 1), 4);
    const xAt = (i) => pad.l + (n === 1 ? iw / 2 : (i / (n - 1)) * iw);
    const yC = (v) => pad.t + ih - (v / maxC) * ih;
    const yD = (v) => pad.t + ih - (v / maxD) * ih;
    const ticks = [0, 1, 2, 3, 4];
    const grid = ticks
      .map((t) => {
        const y = pad.t + ih - (t / 4) * ih;
        const left = Math.round((maxC * t) / 4);
        const right = maxD * (t / 4);
        const rightLabel = unit === "h" ? (right < 10 ? right.toFixed(1) : String(Math.round(right))) : String(Math.round(right));
        return `<line x1="${pad.l}" y1="${y}" x2="${pad.l + iw}" y2="${y}" class="grid"/>
          <text x="${pad.l - 8}" y="${y + 3}" text-anchor="end" class="axis-l">${left}</text>
          <text x="${pad.l + iw + 8}" y="${y + 3}" text-anchor="start" class="axis-r">${rightLabel}</text>`;
      })
      .join("");
    const ptsC = counts.map((v, i) => `${xAt(i).toFixed(1)},${yC(v).toFixed(1)}`).join(" ");
    const ptsD = durs.map((v, i) => `${xAt(i).toFixed(1)},${yD(v).toFixed(1)}`).join(" ");
    const dotsC = counts
      .map((v, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yC(v).toFixed(1)}" r="4" class="dot-c"><title>${weeks[i].label}：${v} 次</title></circle>`)
      .join("");
    const dotsD = durs
      .map((v, i) => {
        const label = fmtDuration(weeks[i].durationSec || 0, unit);
        return `<circle cx="${xAt(i).toFixed(1)}" cy="${yD(v).toFixed(1)}" r="4" class="dot-d"><title>${weeks[i].label}：${label}</title></circle>`;
      })
      .join("");
    const xLabels = weeks
      .map((w, i) => `<text x="${xAt(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" class="axis-x">${escapeHtml(w.label)}</text>`)
      .join("");
    return `<svg class="dual-line-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="近5周次数与时长">
      ${grid}
      <text x="${pad.l}" y="12" class="axis-l cap">次数</text>
      <text x="${pad.l + iw}" y="12" text-anchor="end" class="axis-r cap">${unit === "h" ? "小时" : "分钟"}</text>
      <polyline class="line-d" fill="none" points="${ptsD}"/>
      <polyline class="line-c" fill="none" points="${ptsC}"/>
      ${dotsD}${dotsC}${xLabels}
    </svg>`;
  }

  function kws(main) {
    return (main?.keywords || []).map((k) => `<span>${escapeHtml(k)}</span>`).join("");
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function shortSourceName(sourceName) {
    const s = String(sourceName || "").trim();
    if (!s) return "";
    const u = s.toUpperCase();
    if (u.includes("FORGE")) return "FORGE";
    if (u.includes("LEVEL UP")) return "Level Up";
    if (u.includes("HIIT IT HARD") || u.includes("HIIT HARD")) return "HIIT Hard";
    return s.length <= 32 ? s : s.slice(0, 29) + "…";
  }

  /** Every main course of a day. One entry normally, 2+ when a day was merged. */
  function mainsOf(row) {
    if (Array.isArray(row?.mains)) return row.mains;
    // Stale payload without `mains`: rebuild the single-course shape.
    return row?.main
      ? [
          {
            video: row.main,
            label: row.displayLabel,
            trackId: row.trackId,
            trackName: row.trackName,
            scheduledVideoId: row.scheduledVideoId,
          },
        ]
      : [];
  }

  function mainsCountLabel(n) {
    return n === 2 ? "两节" : `${n} 节`;
  }

  function mainEntryLabel(entry, row) {
    const main = entry?.video;
    if (!main) return "—";
    // Backend precomputes the label so override never keeps old track branding
    if (entry.label) return entry.label;
    const day = main.dayLabel != null ? ` Day${main.dayLabel}` : "";
    const src = shortSourceName(main.sourceName);
    if (src) return `${src}${day}`.trim();
    const track = entry.trackName || row?.trackName || "";
    if (day && track) return `${track}${day}`.trim();
    return (main.title || "").slice(0, 72) || track || "—";
  }

  function mainLabel(row) {
    return mainEntryLabel(mainsOf(row)[0], row);
  }

  /** List headline: every label when they fit, else the first + 等 N 节. */
  function mainsHeadline(row) {
    const list = mainsOf(row);
    if (list.length <= 1) return mainLabel(row);
    const labels = list.map((m) => mainEntryLabel(m, row));
    const joined = labels.join(" + ");
    return joined.length <= 34 ? joined : `${labels[0]} 等 ${labels.length} 节`;
  }

  function mainsDurationSec(row) {
    return mainsOf(row).reduce((n, m) => n + (Number(m.video?.durationSec) || 0), 0);
  }

  /** null when no course of the day knows its duration. */
  function mainsDurationLabel(row) {
    const list = mainsOf(row);
    if (!list.length || list.every((m) => m.video?.durationSec == null)) return null;
    return fmtMin(mainsDurationSec(row));
  }

  function mainsTitles(row) {
    return mainsOf(row)
      .map((m) => m.video?.title || "")
      .filter(Boolean)
      .join(" + ");
  }

  function mainsKeywords(row) {
    return mainsOf(row).flatMap((m) => m.video?.keywords || []);
  }

  /** Courses, not rows: a merged day holds 2+ courses. */
  function countCourses(rows) {
    return rows.reduce(
      (n, r) => n + (r.kind === "workout" ? mainsOf(r).length || 1 : 0),
      0
    );
  }

  /** Short playlist/series name for calendar cells (not Track A/B). */
  function calendarSeriesHead(row, entry) {
    const main = (entry ? entry.video : row?.main) || {};
    const trackName = (entry ? entry.trackName : row?.trackName) || "";
    const day = main.dayLabel != null ? ` D${main.dayLabel}` : "";
    const src = shortSourceName(main.sourceName);
    if (src) return `${src}${day}`;

    // Freestyle / pasted video without playlist
    if (row.kind === "custom" || row.consumesTrack === false) {
      const title = (main.title || "").trim();
      if (!title) return "自定义";
      // keep cell readable
      return title.length > 14 ? title.slice(0, 12) + "…" : title;
    }

    // Fallback: infer from title, then track name
    const t = `${main.title || ""} ${trackName}`.toUpperCase();
    if (t.includes("FORGE")) return `FORGE${day}`;
    if (t.includes("HIIT IT HARD") || t.includes("HIIT HARD") || t.includes("COMEBACK"))
      return `HIIT Hard${day}`;
    if (t.includes("LEVEL UP")) return `Level Up${day}`;
    if (trackName) {
      const shortTrack = trackName.includes("→")
        ? trackName.split("→")[0].trim()
        : trackName;
      return `${shortTrack}${day}`;
    }
    return day ? day.trim() : "训练";
  }

  function calendarTag(row) {
    if (!row) return "";
    if (row.kind === "rest") {
      if (row.extrasOnly) {
        const exKws = (row.extras || [])
          .flatMap((ex) => ex.keywords || [])
          .slice(0, 2)
          .join(" ");
        return `<b>加练</b>${exKws ? `<br/>${escapeHtml(exKws)}` : ""}`;
      }
      if (row.shiftSchedule === false) return escapeHtml(row.restReason || "跳过");
      return escapeHtml(row.restReason || "休息");
    }
    const list = mainsOf(row);
    if (list.length > 1) {
      // Merged day: the labels earn the cell's two lines, keywords drop out.
      const heads = list.map((m) => calendarSeriesHead(row, m));
      const body =
        heads.join("").length <= 24
          ? heads.map((h) => escapeHtml(h)).join("<br/>")
          : `${escapeHtml(heads[0])} ×${heads.length}`;
      return `<b>${body}</b>`;
    }
    const kws = mainsKeywords(row).slice(0, 2).join(" ");
    const head = calendarSeriesHead(row);
    return `<b>${escapeHtml(head)}</b>${kws ? `<br/>${escapeHtml(kws)}` : ""}`;
  }

  function openDrawer(dateStr) {
    state.drawerDate = dateStr;
    const row = dayMap()[dateStr] || { date: dateStr, kind: "empty" };
    const d = $("#drawer");
    const isRest = row.kind === "rest" || row.status === "rest";
    const extrasOnly = !!row.extrasOnly;
    const mains = mainsOf(row);
    // Empty / legacy day keeps the placeholder card the old markup rendered.
    const mainCards = mains.length ? mains : [{}];
    const canMerge =
      !isRest && mains.length > 0 && row.kind !== "custom" && row.consumesTrack !== false;
    d.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <div>
          <h2>${escapeHtml(row.dateLabel || dateStr)}</h2>
          <div class="sub">${escapeHtml(dateStr)} · 当天操作 · 可拖拽日历换天</div>
        </div>
        <button class="btn ghost" type="button" data-close>关闭</button>
      </div>
      <section>
        <h3>状态</h3>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <span class="pill ${
            extrasOnly ? "sky" : isRest ? "rest" : row.completed ? "ok" : "acid"
          }">${
            extrasOnly ? "加练日" : isRest ? "休息" : row.completed ? "已完成" : "计划中"
          }</span>
          ${
            // A 并课 day draws from both queues, so one Track pill would mislead.
            row.trackId && mains.length <= 1
              ? `<span class="pill">Track ${escapeHtml(row.trackId)}</span>`
              : ""
          }
          ${
            !isRest && (row.kind === "custom" || row.consumesTrack === false)
              ? `<span class="pill sky">自定义 · 不推进 Track</span>`
              : ""
          }
        </div>
      </section>
      <section>
        <h3>主课</h3>
        ${
          isRest
            ? `<p style="color:var(--muted);font-size:13px">${
                extrasOnly
                  ? row.shiftSchedule === false
                    ? "主课已跳过；这天只有加练。"
                    : "主课已顺延到后面，没有丢；这天只有加练。"
                  : escapeHtml(row.restReason || "休息")
              }</p>`
            : mainCards
                .map(
                  (m, i) => `<div class="main-session" style="grid-template-columns:1fr${
                    i ? ";margin-top:10px" : ""
                  }">
                <div>${
                    mainCards.length > 1
                      ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px"><span class="pill acid">第 ${
                          i + 1
                        } 节</span><span class="pill sky">${fmtMin(m.video?.durationSec)}</span></div>`
                      : ""
                  }
                  <h4 style="margin:0 0 6px;font-size:16px">${escapeHtml(mainEntryLabel(m, row))}</h4>
                  <p style="margin:0 0 8px;color:var(--muted);font-size:13px">${escapeHtml(m.video?.title || "")}</p>
                  <div class="kw">${kws(m.video)}</div>
                  ${
                    m.video?.url
                      ? `<p style="margin:10px 0 0;font-size:12px"><a style="color:var(--acid)" href="${escapeHtml(
                          m.video.url
                        )}" target="_blank" rel="noopener">打开视频</a> · ${fmtMin(
                          m.video.durationSec
                        )}</p>`
                      : ""
                  }
                </div>
              </div>`
                )
                .join("")
        }
      </section>
      <section>
        <h3>当天操作</h3>
        <div class="action-grid">
          ${
            isRest
              ? `<button class="btn danger" type="button" data-act="rest">取消休息</button>`
              : `<button class="btn danger" type="button" data-act="rest">休息 / 顺延</button>
                 <button class="btn" type="button" data-act="rest-skip">跳过今日课</button>
                 <button class="btn" type="button" data-act="override">改主课视频</button>${
                   canMerge
                     ? `
                 <button class="btn" type="button" data-act="merge-next">＋ 并入下一节</button>`
                     : ""
                 }${
                   canMerge && mains.length > 1
                     ? `
                 <button class="btn" type="button" data-act="split-last">拆开（第 ${mains.length} 节移回下一天）</button>`
                     : ""
                 }`
          }
          <button class="btn" type="button" data-act="extra">＋ 加练</button>
          ${
            isRest
              ? ""
              : `<button class="btn primary" type="button" data-act="complete">${
                  row.completed ? "取消完成" : "标记完成"
                }</button>`
          }
        </div>
        ${
          isRest
            ? `<p style="margin:10px 0 0;font-size:12px;color:var(--faint)">${
                row.shiftSchedule === false
                  ? "跳过：已消耗当日 Track 槽位，后续计划不顺延。"
                  : "休息顺延：不消耗 Track，后面的课整体后移。"
              } 可取消休息或加练。${
                extrasOnly ? "当天加练已计入次数与时长。" : ""
              }</p>`
            : `<p style="margin:10px 0 0;font-size:12px;color:var(--faint)">休息/顺延：后面的课后移。跳过今日课：丢掉当天计划，后续日期不变。${
                canMerge ? "并入下一节：当天多做一节，后面整体提前一天。" : ""
              }</p>`
        }
      </section>
      <section>
        <h3>加练列表</h3>
        ${
          (row.extras || []).length
            ? (row.extras || [])
                .map(
                  (ex, i) => `
            <div class="extra-row">
              <span>${extraTitleLink(ex)} · ${fmtMin(ex.durationSec)}</span>
              <button class="btn ghost" type="button" data-del-extra="${i}" style="padding:6px 10px">删</button>
            </div>`
                )
                .join("")
            : `<p style="color:var(--faint);font-size:13px">暂无加练</p>`
        }
      </section>
      <section id="drawer-form" style="display:none"></section>
    `;
    d.classList.add("open");
    $("#overlay").classList.add("open");
    d.setAttribute("aria-hidden", "false");

    $("[data-close]", d)?.addEventListener("click", closeDrawer);
    $$("[data-act]", d).forEach((btn) =>
      btn.addEventListener("click", () => onDayAction(btn.dataset.act, row))
    );
    $$("[data-del-extra]", d).forEach((btn) =>
      btn.addEventListener("click", () => deleteExtra(row.date, +btn.dataset.delExtra))
    );
  }

  function closeDrawer() {
    $("#drawer").classList.remove("open");
    $("#overlay").classList.remove("open");
    $("#drawer").setAttribute("aria-hidden", "true");
    state.drawerDate = null;
  }

  async function patchDay(dateStr, body) {
    state.data = await api(`/api/days/${dateStr}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    render();
    if (state.drawerDate) openDrawer(state.drawerDate);
  }

  async function onDayAction(act, row) {
    const dateStr = row.date;
    try {
      if (act === "rest" || act === "rest-skip") {
        await runBusy("保存中…", async () => {
          if (row.kind === "rest" || row.status === "rest") {
            await patchDay(dateStr, {
              status: "planned",
              restReason: "",
              shiftSchedule: true,
            });
            toast("已取消休息");
          } else {
            const skip = act === "rest-skip";
            await patchDay(dateStr, {
              status: "rest",
              restReason: skip ? "跳过" : "休息",
              shiftSchedule: !skip,
              completed: false,
            });
            toast(skip ? "已跳过今日课（不顺延）" : "已设为休息（顺延）");
          }
        });
        return;
      }
      if (act === "merge-next" || act === "split-last") {
        const n = mainsOf(row).length || 1;
        const count = act === "merge-next" ? n + 1 : n - 1;
        if (count < 1) {
          toast("当天只有一节，拆不了");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { courseCount: count });
          toast(
            act === "merge-next"
              ? `已并入下一节 · 当天 ${mainsCountLabel(count)}`
              : `已拆开 · 当天 ${mainsCountLabel(count)}`
          );
        });
        return;
      }
      if (act === "complete") {
        if (row.kind === "rest" || row.status === "rest") {
          toast("休息日无需标记完成");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { completed: !row.completed });
          toast(row.completed ? "已取消完成" : "已标记完成");
        });
        return;
      }
      if (act === "override" || act === "extra") showLinkForm(act, dateStr);
    } catch (e) {
      toast(e.message);
    }
  }

  function showLinkForm(mode, dateStr) {
    const box = $("#drawer-form");
    box.style.display = "block";
    box.innerHTML = `
      <h3>${mode === "override" ? "改主课视频" : "添加加练"}</h3>
      <div class="field"><input id="link-url" type="url" placeholder="YouTube 链接（单集）" /></div>
      <div class="field"><input id="link-title" type="text" placeholder="可选：标题（解析失败时用）" /></div>
      ${
        mode === "override"
          ? `<label class="field" style="display:flex;gap:8px;align-items:flex-start;font-size:13px;color:var(--muted);cursor:pointer">
              <input id="link-consume" type="checkbox" style="margin-top:3px" />
              <span><b style="color:var(--text)">替换课表里的这节课</b><br/>勾选 = 改掉课表里的这一节，之后顺延/交换都跟着它走；默认不勾选 = 只记为当天的自定义训练，课表不动。</span>
            </label>`
          : ""
      }
      <button class="btn primary" type="button" id="link-go">解析并应用</button>
    `;
    $("#link-go").onclick = async () => {
      const url = $("#link-url").value.trim();
      if (!url) return toast("请输入链接");
      if (mode === "extra" && extraAlreadyOnDay(dateStr, url)) {
        return toast("该视频已加练");
      }
      const titleHint = $("#link-title").value.trim();
      await runBusy("解析中…", async () => {
        try {
          const fromLib = extraFromLibrary(url, titleHint);
          if (mode === "extra" && fromLib?.title && fromLib.title !== url && fromLib.durationSec != null) {
            await patchDay(dateStr, { addExtra: fromLib });
            toast("已添加加练");
            return;
          }
          toast("解析中…", 0);
          const parsed = await api("/api/parse", {
            method: "POST",
            body: JSON.stringify({ url, enrichDurations: true }),
          });
          const v = parsed.videos?.[0];
          if (!v) throw new Error("未解析到视频");
          if (mode === "override") {
            const consumeTrack = !!$("#link-consume")?.checked;
            await patchDay(dateStr, {
              overrideVideo: v,
              mainOverrideVideoId: v.id,
              consumeTrack,
            });
            toast(
              consumeTrack
                ? "课表里的这一节已替换"
                : "已记为当天自定义训练（课表不动）"
            );
          } else {
            await patchDay(dateStr, {
              addExtra: {
                videoId: v.id,
                id: v.id,
                title: v.title,
                url: watchUrl(v.id, v.url),
                durationSec: v.durationSec ?? durationFromTitle(v.title),
                keywords: v.keywords,
              },
            });
            toast("已添加加练");
          }
        } catch (e) {
          if (mode === "extra") {
            const resolved = extraFromLibrary(url, titleHint);
            if (resolved?.title && resolved.title !== url) {
              if (!resolved.durationSec) {
                resolved.durationSec = durationFromTitle(resolved.title || titleHint);
              }
              await patchDay(dateStr, { addExtra: resolved });
              toast(
                resolved.durationSec != null
                  ? "解析失败，已从片库补全加练"
                  : "解析失败，已从片库添加加练"
              );
              return;
            }
            if (titleHint && !/^https?:\/\//i.test(titleHint)) {
              await patchDay(dateStr, {
                addExtra: {
                  title: titleHint,
                  url,
                  durationSec: durationFromTitle(titleHint),
                },
              });
              toast("解析失败，已用标题添加加练");
              return;
            }
          }
          toast("解析失败: " + e.message);
        }
      });
    };
  }

  async function deleteExtra(dateStr, index) {
    await runBusy("保存中…", async () => {
      const row = dayMap()[dateStr];
      const extras = [...(row.extras || [])];
      extras.splice(index, 1);
      await patchDay(dateStr, { extras });
      toast("已删除加练");
    });
  }

  async function swapDates(a, b) {
    if (!a || !b || a === b) return;
    try {
      toast(`交换 ${a.slice(5)} ↔ ${b.slice(5)} …`);
      state.data = await api("/api/days/swap", {
        method: "POST",
        body: JSON.stringify({ dateA: a, dateB: b }),
      });
      state.swapMode = false;
      state.swapPick = null;
      toast("已交换两天内容");
      render();
    } catch (e) {
      toast("交换失败: " + e.message);
    }
  }

  function render() {
    if (!state.data) return;
    $("#banner-today").textContent = `今天 ${state.data.today}`;
    renderView();
  }

  function renderView() {
    if (!state.data && state.view !== "account") return;
    if (state.view === "today") renderToday();
    if (state.view === "plan") renderPlan();
    if (state.view === "log") renderLog();
    if (state.view === "review") renderReview();
    if (state.view === "library") renderLibrary();
    if (state.view === "account") renderAccount();
  }

  function renderToday() {
    const { today, todayRow, progress } = state.data;
    const row =
      todayRow ||
      schedule().find((r) => !r.completed && r.kind === "workout") ||
      schedule()[0];
    const dateStr = row?.date || today;
    const isRest = row?.kind === "rest";
    const extrasOnly = !!row?.extrasOnly;
    const mains = mainsOf(row);
    // Empty / legacy day keeps the placeholder card the old markup rendered.
    const mainCards = mains.length ? mains : [{}];
    const multi = mainCards.length > 1;

    const progHtml = Object.values(progress || {})
      .map((p) => {
        const pct = Math.min(100, p.percent || 0);
        const barClass = p.id === "A" ? "ember" : "";
        const hist =
          p.historyCount > 0 ? ` · 含历史 ${p.historyCount}` : "";
        return `
        <div class="track">
          <div class="track-top">
            <strong>${escapeHtml(p.id)} · ${escapeHtml(p.name)}</strong>
            <span>完成 ${p.completedCount} · 剩 ${p.remaining}${hist}</span>
          </div>
          <div class="bar ${barClass}"><i style="width:${pct}%"></i></div>
        </div>`;
      })
      .join("");

    const next = schedule()
      .filter((r) => r.date >= today)
      .slice(0, 4)
      .map(
        (r) => `
      <div class="tl-item" style="grid-template-columns:72px 12px 1fr;padding:8px 0">
        <div class="tl-date">${escapeHtml(r.date.slice(5))}</div>
        <div class="tl-rail"><div class="tl-dot ${
          r.kind === "rest" && !r.extrasOnly ? "rest" : ""
        }"></div></div>
        <div class="tl-body" style="padding:10px 12px;cursor:pointer" data-open="${r.date}">
          <strong>${
            r.extrasOnly
              ? "加练日"
              : r.kind === "rest"
                ? escapeHtml(r.restReason || "休息")
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <p>${
            r.extrasOnly
              ? escapeHtml(extrasSummary(r))
              : r.kind === "rest"
                ? "不消耗队列"
                : mainsOf(r).length > 1
                  ? `${mainsCountLabel(mainsOf(r).length)} · 合计 ${fmtMin(mainsDurationSec(r))}`
                  : escapeHtml(mainsKeywords(r).join(" · "))
          }</p>
        </div>
      </div>`
      )
      .join("");

    $("#view-today").innerHTML = `
      <div class="topbar">
        <div>
          <h1>今日训练</h1>
          <p>主课来自 Track；可休息、改视频、加练。计划页支持拖拽换天。</p>
        </div>
        <div class="top-actions">
          <button class="btn ghost" type="button" data-open="${dateStr}">当天详情</button>
          ${
            !isRest
              ? `<button class="btn primary" type="button" data-quick-complete="${dateStr}">${
                  row?.completed ? "已完成 ✓" : "标记完成"
                }</button>`
              : ""
          }
        </div>
      </div>
      <div class="stack">
        <div class="grid-3">
          <div class="stat">
            <div class="label">计划总节数</div>
            <div class="value">${countCourses(schedule())}</div>
          </div>
          <div class="stat">
            <div class="label">已完成主课</div>
            <div class="value">${countCourses(schedule().filter((r) => r.completed))}</div>
          </div>
          <div class="stat">
            <div class="label">加练次数</div>
            <div class="value" style="color:var(--sky)">${schedule().reduce(
              (n, r) => n + (r.extras?.length || 0),
              0
            )}</div>
          </div>
        </div>
        <div class="grid-2">
          <div class="card hero">
            <div class="card-head">
              <h2>${extrasOnly ? "加练" : "主课"}</h2>
              <span class="pill ${extrasOnly ? "sky" : isRest ? "rest" : "acid"}">${
                extrasOnly
                  ? "加练日"
                  : isRest
                    ? "休息"
                    : row?.trackId
                      ? `Track ${row.trackId}`
                      : row?.kind === "custom" || row?.consumesTrack === false
                        ? "自定义"
                        : "—"
              }</span>${multi ? `<span class="pill sky">${mainsCountLabel(mainCards.length)}</span>` : ""}
            </div>
            <div class="hero-date">${escapeHtml(row?.dateLabel || dateStr)}</div>
            ${
              isRest
                ? `<p style="color:var(--muted)">${
                     extrasOnly
                       ? `${extrasOnlyNote(row)}，这天只做了加练，已计入次数与时长。`
                       : escapeHtml(row.restReason || "休息")
                   }</p>
                   ${
                     extrasOnly
                       ? `<div class="extras">${(row?.extras || [])
                           .map(
                             (ex) =>
                               `<div class="extra-row"><span>${extraTitleLink(
                                 ex,
                                 "＋ "
                               )} · ${fmtMin(ex.durationSec)}</span></div>`
                           )
                           .join("")}</div>`
                       : ""
                   }
                   <button class="btn" type="button" data-open="${dateStr}">管理当天</button>`
                : `${
                    multi
                      ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px"><span class="pill ${
                          row?.completed ? "ok" : "acid"
                        }">${row?.completed ? "已完成" : "计划中"}</span></div>
                  `
                      : ""
                  }${mainCards
                    .map(
                      (m, i) => `<div class="main-session"${i ? ` style="margin-top:12px"` : ""}>
                    <div>
                      <div class="meta">
                        ${
                          multi
                            ? `<span class="pill acid">第 ${i + 1} 节</span>`
                            : `<span class="pill ${row?.completed ? "ok" : "acid"}">${
                                row?.completed ? "已完成" : "计划中"
                              }</span>`
                        }
                        <span class="pill sky">${fmtMin(m.video?.durationSec)}</span>
                      </div>
                      <h4>${escapeHtml(mainEntryLabel(m, row))}</h4>
                      <p>${escapeHtml(m.video?.title || "")}</p>
                      <div class="kw">${kws(m.video)}</div>
                    </div>
                    <div class="session-actions">
                      ${
                        m.video?.url
                          ? `<a class="btn primary" href="${escapeHtml(
                              m.video.url
                            )}" target="_blank" rel="noopener">打开视频</a>`
                          : ""
                      }
                      ${multi ? "" : `<button class="btn" type="button" data-open="${dateStr}">改视频 / 加练</button>`}
                      ${multi ? "" : `<button class="btn danger" type="button" data-open="${dateStr}">休息</button>`}
                    </div>
                  </div>`
                    )
                    .join("")}${
                    multi
                      ? `
                  <p style="margin:12px 0 0;font-size:13px;color:var(--muted)">合计 ${fmtMin(
                    mainsDurationSec(row)
                  )} · ${mainCards.length} 次</p>
                  <div class="action-grid" style="margin-top:12px">
                    <button class="btn" type="button" data-open="${dateStr}">改视频 / 加练</button>
                    <button class="btn danger" type="button" data-open="${dateStr}">休息</button>
                  </div>`
                      : ""
                  }
                  <div class="extras">
                    ${(row?.extras || [])
                      .map(
                        (ex) =>
                          `<div class="extra-row">${extraTitleLink(ex, "＋ ")}</div>`
                      )
                      .join("")}
                  </div>`
            }
          </div>
          <div class="stack">
            <div class="card">
              <div class="card-head"><h3>Tracks 进度</h3></div>
              ${progHtml}
            </div>
            <div class="card">
              <div class="card-head"><h3>接下来</h3></div>
              <div class="timeline">${next}</div>
            </div>
          </div>
        </div>
      </div>`;

    bindOpen($("#view-today"));
    $$("[data-quick-complete]", $("#view-today")).forEach((btn) => {
      btn.onclick = async () => {
        if (state.busy) return;
        const r = dayMap()[btn.dataset.quickComplete];
        await runBusy("保存中…", async () => {
          await patchDay(btn.dataset.quickComplete, { completed: !r?.completed });
          toast("已更新完成状态");
        });
      };
    });
  }

  function bindOpen(root) {
    $$("[data-open]", root).forEach((el) => {
      el.addEventListener("click", (e) => {
        if (el.dataset.dragging === "1") return;
        openDrawer(el.dataset.open);
      });
    });
  }

  function renderPlan() {
    const byDate = dayMap();
    const year = state.calYear;
    const month = state.calMonth;
    const startPlan = state.data.store.settings.startDate;

    const first = new Date(year, month, 1);
    const pad = (first.getDay() + 6) % 7;
    const cells = [];
    for (let i = 0; i < pad; i++) cells.push(null);
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    for (let d = 1; d <= daysInMonth; d++) {
      const ds = `${year}-${String(month + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      cells.push(ds);
    }
    while (cells.length % 7) cells.push(null);

    const calHtml = cells
      .map((ds) => {
        if (!ds) return `<div class="day-cell muted"><div class="day-num"></div></div>`;
        const r = byDate[ds];
        const dayNum = +ds.slice(-2);
        const isToday = ds === state.data.today;
        let cls = "day-cell";
        if (isToday) cls += " today";
        const extrasOnly = !!r?.extrasOnly;
        if (r?.kind === "rest" && !extrasOnly) cls += " rest";
        if (r?.completed) cls += " done";
        if (!r) cls += " muted";
        // Desktop with fine pointer: HTML5 drag. Touch uses the 交换 button.
        const draggable = !!r && !isCoarsePointer();
        if (state.swapMode && state.swapPick === ds) cls += " swap-selected";
        const tag = r ? calendarTag(r) : "";
        const dots = extrasOnly
          ? `<div class="dot-row"><i class="dot extra"></i></div>`
          : r?.kind === "rest"
            ? `<div class="dot-row"><i class="dot rest"></i></div>`
            : r
              ? `<div class="dot-row">${'<i class="dot"></i>'.repeat(
                  Math.max(1, mainsOf(r).length)
                )}${(r.extras || []).length ? '<i class="dot extra"></i>' : ""}</div>`
              : "";
        // Clicks: open drawer, or pick days when 交换 mode is on.
        const disabled = !r && ds < startPlan;
        return `<button class="${cls}" type="button" data-date="${ds}"
          ${draggable ? 'draggable="true"' : ""} ${disabled ? "disabled" : ""}>
          <div class="day-num">${dayNum}</div>
          <div class="day-tag">${tag}</div>
          ${dots}
        </button>`;
      })
      .join("");

    // List tracks the calendar month (not always from plan start in July)
    const monthKey = `${year}-${String(month + 1).padStart(2, "0")}`;
    const monthRows = schedule().filter((r) => r.date.startsWith(monthKey));
    const list = monthRows
      .map(
        (r) => `
      <div class="tl-item">
        <div class="tl-date">${escapeHtml(r.date.slice(5))}</div>
        <div class="tl-rail"><div class="tl-dot ${
          r.kind === "rest" && !r.extrasOnly ? "rest" : ""
        }"></div></div>
        <div class="tl-body" style="cursor:pointer" data-open="${r.date}">
          <strong>${
            r.extrasOnly
              ? "加练日"
              : r.kind === "rest"
                ? "休息 · " + escapeHtml(r.restReason || "")
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <p>${
            r.extrasOnly
              ? `${extrasOnlyNote(r)} · ${escapeHtml(extrasSummary(r))}`
              : (r.kind === "rest"
                  ? "顺延"
                  : escapeHtml(mainsTitles(r)).slice(0, 80) +
                    (mainsDurationLabel(r) != null ? ` · ${mainsDurationLabel(r)}` : "")) +
                ((r.extras || []).length ? ` · +加练×${r.extras.length}` : "")
          }</p>
        </div>
      </div>`
      )
      .join("");

    const touchHelp = isCoarsePointer()
      ? "点一天打开详情。要换天：点「交换」，再点两天并确认。"
      : "点一天打开详情；拖拽可换天。也可点「交换」后点选两天。";

    $("#view-plan").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练计划</h1>
          <p>${touchHelp}</p>
        </div>
        <div class="top-actions">
          <button class="btn primary" type="button" id="export-md">导出 Markdown</button>
        </div>
      </div>
      <div class="card" style="margin-bottom:16px">
        <div class="cal-toolbar">
          <div class="month">${year} · ${month + 1} 月</div>
          <div class="top-actions cal-nav-actions">
            <button class="btn ghost" type="button" id="cal-prev">‹ 上月</button>
            <button class="btn ghost" type="button" id="cal-today">本月</button>
            <button class="btn ghost" type="button" id="cal-next">下月 ›</button>
            <button class="btn ${state.swapMode ? "swap-on" : "ghost"}" type="button" id="swap-toggle" aria-pressed="${
              state.swapMode ? "true" : "false"
            }">${state.swapMode ? "交换中" : "交换"}</button>
            <button class="btn ghost" type="button" id="swap-cancel" ${state.swapMode ? "" : "hidden"}>取消</button>
          </div>
        </div>
        <p id="swap-hint" class="swap-hint" ${state.swapMode ? "" : "hidden"}>${
          state.swapPick
            ? `已选 ${shortMd(state.swapPick)} · 再点另一天，确认后交换`
            : state.swapMode
              ? "交换模式：点第一天，再点第二天。点「取消」退出。"
              : ""
        }</p>
        <div class="cal-grid${state.swapMode ? " swap-mode" : ""}" id="cal-grid">
          <div class="cal-dow">一</div><div class="cal-dow">二</div><div class="cal-dow">三</div>
          <div class="cal-dow">四</div><div class="cal-dow">五</div><div class="cal-dow">六</div><div class="cal-dow">日</div>
          ${calHtml}
        </div>
        <p class="cal-legend">点日期看详情 · 桌面拖拽换天 · 「交换」点选换天 · 酸绿主课 · 蓝点加练 · 虚线休息</p>
      </div>
      <div class="card">
        <h2>排期列表 · ${year}-${String(month + 1).padStart(2, "0")}</h2>
        <div class="timeline">${
          list ||
          `<p class="note" style="padding:12px 0">本月暂无排期（可左右翻月，或点「本月」回到今天）</p>`
        }</div>
      </div>`;

    bindOpen($("#view-plan"));
    bindCalInteractions();
    $("#cal-prev").onclick = () => {
      // keep swapPick across months so cross-month swap works on iPad
      state.calMonth -= 1;
      if (state.calMonth < 0) {
        state.calMonth = 11;
        state.calYear -= 1;
      }
      // Resume auto-follow only when back on the month that contains today
      state.calFollowToday = isCalOnTodayMonth();
      renderPlan();
    };
    $("#cal-next").onclick = () => {
      state.calMonth += 1;
      if (state.calMonth > 11) {
        state.calMonth = 0;
        state.calYear += 1;
      }
      state.calFollowToday = isCalOnTodayMonth();
      renderPlan();
    };
    $("#cal-today").onclick = () => {
      syncCalToToday();
      renderPlan();
    };
    $("#swap-toggle").onclick = () => {
      if (state.swapMode) exitSwapMode("已退出交换");
      else enterSwapMode();
    };
    $("#swap-cancel").onclick = () => {
      exitSwapMode("已退出交换");
    };
    $("#export-md").onclick = async () => {
      try {
        const res = await api("/api/export/md", { method: "POST", body: "{}" });
        toast("已导出 " + res.path);
      } catch (e) {
        toast(e.message);
      }
    };
  }

  function bindCalInteractions() {
    $$("#cal-grid button[data-date]").forEach((el) => {
      el.addEventListener("click", async () => {
        if (el.dataset.dragging === "1") return;
        if (state._ignoreNextCalClick) {
          state._ignoreNextCalClick = false;
          return;
        }
        const ds = el.dataset.date;
        if (!ds || el.disabled) return;

        if (!state.swapMode) {
          openDrawer(ds);
          return;
        }
        if (!state.swapPick) {
          setSwapPick(ds);
          toast(`已选 ${shortMd(ds)} · 再点另一天`);
          return;
        }
        if (state.swapPick === ds) {
          toast("再点另一天交换，或点「取消」退出");
          return;
        }
        const from = state.swapPick;
        const ok = await askConfirm(`交换 ${shortMd(from)} 和 ${shortMd(ds)} 的训练内容？`);
        if (!ok) {
          toast("已取消交换");
          return;
        }
        swapDates(from, ds);
      });
    });

    // Desktop drag & drop (fine pointer only; cells get draggable=true)
    $$("#cal-grid [draggable=true]").forEach((el) => {
      el.addEventListener("dragstart", (e) => {
        clearSwapPick();
        state.dragDate = el.dataset.date;
        el.classList.add("dragging");
        el.dataset.dragging = "1";
        e.dataTransfer.setData("text/plain", state.dragDate);
        e.dataTransfer.effectAllowed = "move";
      });
      el.addEventListener("dragend", () => {
        el.classList.remove("dragging");
        setTimeout(() => {
          el.dataset.dragging = "0";
        }, 50);
        $$("#cal-grid .drag-over").forEach((x) => x.classList.remove("drag-over"));
        state.dragDate = null;
      });
    });
    $$("#cal-grid [data-date]").forEach((el) => {
      el.addEventListener("dragover", (e) => {
        e.preventDefault();
        el.classList.add("drag-over");
      });
      el.addEventListener("dragleave", () => el.classList.remove("drag-over"));
      el.addEventListener("drop", (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.classList.remove("drag-over");
        const from = e.dataTransfer.getData("text/plain") || state.dragDate;
        const to = el.dataset.date;
        state._ignoreNextCalClick = true;
        if (from && to && from !== to) swapDates(from, to);
      });
    });
  }

  function renderLog() {
    const today = state.data.today;
    // Only through today (no future rests / future plan noise). Newest first.
    const rows = schedule()
      .filter((r) => r.date <= today)
      .slice()
      .reverse();
    const html = rows
      .map((r) => {
        const pills = r.extrasOnly
          ? `<span class="pill sky">加练日</span>`
          : r.kind === "rest"
            ? `<span class="pill rest">${
                r.shiftSchedule === false ? "跳过" : "休息"
              }</span>`
            : r.completed
              ? `<span class="pill ok">已完成</span>`
              : `<span class="pill acid">计划中</span>`;
        const extra =
          (r.extras || []).length > 0 && !r.extrasOnly
            ? `<span class="pill sky">+${r.extras.length} 加练</span>`
            : "";
        return `
        <div class="tl-item">
          <div class="tl-date">${escapeHtml(r.dateLabel || r.date)}</div>
          <div class="tl-rail"><div class="tl-dot ${
            r.kind === "rest" && !r.extrasOnly ? "rest" : ""
          }"></div></div>
          <div class="tl-body" style="cursor:pointer" data-open="${r.date}">
            <div style="display:flex;gap:8px;margin-bottom:8px;flex-wrap:wrap">${pills}${extra}</div>
            <strong>${
              r.extrasOnly
                ? escapeHtml((r.extras || [])[0]?.title || "加练") +
                  ((r.extras || []).length > 1 ? ` 等 ${r.extras.length} 项` : "")
                : r.kind === "rest"
                  ? escapeHtml(r.restReason || "休息")
                  : escapeHtml(mainsHeadline(r))
            }</strong>
            <p>${
              r.extrasOnly
                ? `${extrasOnlyNote(r)} · ${escapeHtml(extrasSummary(r))} 已计入`
                : r.kind === "rest"
                  ? r.shiftSchedule === false
                    ? "已跳过当日课 · 计划不顺延"
                    : "休息顺延 · 队列未推进"
                  : escapeHtml(mainsTitles(r)) +
                    (mainsDurationSec(r) ? ` · ${fmtMin(mainsDurationSec(r))}` : "")
            }</p>
          </div>
        </div>`;
      })
      .join("");

    $("#view-log").innerHTML = `
      <div class="topbar">
        <div><h1>训练记录</h1><p>截至今天的完成 / 休息 / 计划流水（新→旧）。</p></div>
        <div class="top-actions">
          <button class="btn" type="button" id="export-md-2">导出 Markdown</button>
        </div>
      </div>
      <div class="card"><div class="timeline">${html || "<p style='color:var(--muted)'>暂无记录</p>"}</div></div>`;
    bindOpen($("#view-log"));
    $("#export-md-2").onclick = async () => {
      const res = await api("/api/export/md", { method: "POST", body: "{}" });
      toast("已导出 " + res.path);
    };
  }

  function renderReview() {
    const weeks = state.data.reviewWeeks || [];
    const months = state.data.reviewMonths || [];
    const today = state.data.today;
    if (!state.reviewRangeStart) state.reviewRangeStart = `${today.slice(0, 8)}01`;
    if (!state.reviewRangeEnd) state.reviewRangeEnd = today;
    const unit = state.reviewUnit === "h" ? "h" : "min";
    const thisWeek = weeks[weeks.length - 1] || { durationSec: 0, weekStart: "", weekEnd: "" };
    const thisMonth = months[months.length - 1] || { durationSec: 0, label: "" };
    const rangeSec = durationInRange(state.reviewRangeStart, state.reviewRangeEnd);
    const maxS = Math.max(1, ...weeks.map((w) => w.sessions || 0));
    const maxD = Math.max(1, ...weeks.map((w) => w.durationSec || 0));
    const totalS = weeks.reduce((a, w) => a + (w.sessions || 0), 0);
    const totalD = weeks.reduce((a, w) => a + (w.durationSec || 0), 0);

    const heat = {};
    for (const r of schedule()) {
      if (!r.completed) continue;
      // 加练日 has no main — count its extras so a training day still shows up.
      const kws = mainsOf(r).length
        ? mainsKeywords(r)
        : (r.extras || []).flatMap((ex) => ex.keywords || []);
      for (const k of kws) heat[k] = (heat[k] || 0) + 1;
    }
    const tags =
      Object.entries(heat)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 12)
        .map(([k, n]) => `<span>${escapeHtml(k)}<em>${n}</em></span>`)
        .join("") || `<span style="color:var(--faint)">完成训练后显示</span>`;

    const last5 = weeks.slice(-5);
    const cols = weeks
      .map((w) => {
        const hs = Math.max(8, Math.round(((w.sessions || 0) / maxS) * 100));
        const hd = Math.max(8, Math.round(((w.durationSec || 0) / maxD) * 100));
        const tip = `${w.label}：${w.sessions || 0} 次 · ${fmtDuration(w.durationSec || 0, unit)}`;
        return `<div class="col" title="${tip}">
          <div class="pair">
            <i class="bar-count" style="height:${hs}%"></i>
            <i class="bar-dur" style="height:${hd}%"></i>
          </div>
          <span>${escapeHtml(w.label)}</span>
          <em>${fmtDuration(w.durationSec || 0, unit)}</em>
        </div>`;
      })
      .join("");

    const week5Rows = last5
      .map((w) => {
        return `<div class="week5-row">
          <strong>${escapeHtml(w.label)}</strong>
          <span class="muted">${escapeHtml(weekSpan(w))}</span>
          <span>${w.sessions || 0} 次</span>
          <span class="num">${fmtDuration(w.durationSec || 0, unit)}</span>
        </div>`;
      })
      .join("");

    const vids = Object.values(state.data.store.library?.videos || {});
    const withDur = vids.filter((v) => v.durationSec != null).length;
    const rangeLabel =
      state.reviewRangeStart && state.reviewRangeEnd
        ? `${state.reviewRangeStart.replace(/-/g, "/")} – ${state.reviewRangeEnd.replace(/-/g, "/")}`
        : "选择日期";

    $("#view-review").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练回顾</h1>
          <p>完成课的主课 + 加练时长。片库覆盖 ${withDur}/${vids.length}</p>
        </div>
        <div class="top-actions">
          <div class="unit-toggle" role="group" aria-label="时长单位">
            <button class="btn ${unit === "min" ? "primary" : ""}" type="button" data-unit="min">分钟/min</button>
            <button class="btn ${unit === "h" ? "primary" : ""}" type="button" data-unit="h">小时/h</button>
          </div>
          <button class="btn" type="button" id="enrich-all">补全片库时长</button>
        </div>
      </div>
      <div class="card dur-board">
        <div class="card-head"><h2>训练时长</h2></div>
        <div class="grid-3">
          <div class="stat">
            <div class="label">本周</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisWeek.durationSec || 0, unit)}</div>
            <div class="sub">${thisWeek.weekStart ? `${thisWeek.weekStart.slice(5)} – ${thisWeek.weekEnd.slice(5)}` : ""}</div>
          </div>
          <div class="stat">
            <div class="label">本月</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisMonth.durationSec || 0, unit)}</div>
            <div class="sub">${escapeHtml(thisMonth.label || "")}</div>
          </div>
          <div class="stat">
            <div class="label">所选时段</div>
            <div class="value" style="font-size:28px;color:var(--acid)">${fmtDuration(rangeSec, unit)}</div>
            <div class="sub">${escapeHtml(rangeLabel)}</div>
          </div>
        </div>
        <div class="range-row">
          <label>从 <input id="range-start" type="date" value="${escapeHtml(state.reviewRangeStart)}" /></label>
          <label>到 <input id="range-end" type="date" value="${escapeHtml(state.reviewRangeEnd)}" /></label>
        </div>
        <div class="week5-block">
          <div class="card-head" style="padding:0 0 8px">
            <h3>近 5 周</h3>
            <div style="display:flex;gap:8px">
              <span class="pill acid">次数</span>
              <span class="pill sky">时长</span>
            </div>
          </div>
          <div class="dual-line-wrap">
            ${dualLineChartSvg(last5, unit)}
          </div>
          <div class="week5-rows">${week5Rows}</div>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <h2>近 12 周完成量</h2>
            <div style="display:flex;gap:8px">
              <span class="pill acid">次数</span>
              <span class="pill sky">时长</span>
            </div>
          </div>
          <div class="week-dual-chart">${cols}</div>
          <div class="week-dual-totals">
            <div class="stat" style="flex:1">
              <div class="label">12 周合计 · 次数</div>
              <div class="value" style="font-size:28px">${totalS}</div>
            </div>
            <div class="stat" style="flex:1">
              <div class="label">12 周合计 · 时长</div>
              <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(totalD, unit)}</div>
            </div>
          </div>
        </div>
        <div class="stack">
          <div class="card">
            <h2>关键词热度</h2>
            <div class="tag-cloud">${tags}</div>
          </div>
          <div class="card">
            <h2>节奏快照</h2>
            <div class="grid-3">
              <div class="stat">
                <div class="label">休息日</div>
                <div class="value" style="font-size:28px">${
                  schedule().filter((r) => r.kind === "rest" && !r.extrasOnly).length
                }</div>
              </div>
              <div class="stat">
                <div class="label">加练</div>
                <div class="value" style="font-size:28px;color:var(--sky)">${schedule().reduce(
                  (n, r) => n + (r.extras?.length || 0),
                  0
                )}</div>
              </div>
              <div class="stat">
                <div class="label">改课</div>
                <div class="value" style="font-size:28px;color:var(--ember)">${
                  Object.values(state.data.store.days || {}).filter((d) => d.mainOverrideVideoId)
                    .length
                }</div>
              </div>
            </div>
          </div>
        </div>
      </div>`;

    $$("[data-unit]", $("#view-review")).forEach((btn) => {
      btn.onclick = () => {
        state.reviewUnit = btn.dataset.unit === "h" ? "h" : "min";
        renderReview();
      };
    });
    const rangeStart = $("#range-start");
    const rangeEnd = $("#range-end");
    if (rangeStart) {
      rangeStart.onchange = () => {
        state.reviewRangeStart = rangeStart.value;
        renderReview();
      };
    }
    if (rangeEnd) {
      rangeEnd.onchange = () => {
        state.reviewRangeEnd = rangeEnd.value;
        renderReview();
      };
    }
    $("#enrich-all").onclick = async () => {
      try {
        toast("正在用 yt-dlp 补全时长，请稍候…");
        state.data = await api("/api/library/enrich-durations", {
          method: "POST",
          body: "{}",
        });
        const s = state.data.enrichStats || {};
        toast(`时长补全完成：${s.withDuration || 0}/${s.requested || 0}`);
        render();
      } catch (e) {
        toast(e.message);
      }
    };
  }

  function renderLibrary() {
    const playlists = Object.values(state.data.store.library?.playlists || {});
    const plHtml = playlists
      .map(
        (p) => `
      <div class="track">
        <div class="track-top">
          <strong>${escapeHtml(p.title || p.id)}</strong>
          <span>${(p.videoIds || []).length} 节</span>
        </div>
        <div class="bar"><i style="width:100%"></i></div>
      </div>`
      )
      .join("");

    const parsed = state.parseResult;
    let preview = `<p style="color:var(--faint);font-size:13px">解析后在此勾选并导入（默认批量补全 duration）</p>`;
    if (parsed?.videos?.length) {
      const withD = parsed.videos.filter((v) => v.durationSec != null).length;
      preview = `
        <div style="margin-bottom:10px">
          <span class="pill acid">${escapeHtml(parsed.type)}</span>
          <strong style="margin-left:8px">${escapeHtml(parsed.title || "")}</strong>
          <span style="color:var(--muted);font-size:12px"> · ${parsed.videos.length} 条 · 时长 ${withD}/${parsed.videos.length}</span>
        </div>
        <div style="max-height:280px;overflow:auto;display:flex;flex-direction:column;gap:6px" id="parse-checks">
          ${parsed.videos
            .map((v, i) => {
              const skip = !v.dayLabel && /challenge|intro/i.test(v.title || "");
              return `<label style="display:flex;gap:10px;align-items:flex-start;padding:10px;border-radius:10px;background:var(--bg-elev);border:1px solid var(--line);font-size:13px">
                <input type="checkbox" data-idx="${i}" ${skip ? "" : "checked"} />
                <span>
                  <b>${v.dayLabel != null ? "Day " + v.dayLabel : "—"}</b>
                  ${escapeHtml((v.title || "").slice(0, 70))}
                  <br/><span style="color:var(--faint)">${(v.keywords || []).join(" ")} · ${fmtMin(
                v.durationSec
              )}</span>
                </span>
              </label>`;
            })
            .join("")}
        </div>
        <div class="top-actions" style="margin-top:14px">
          <button class="btn" type="button" data-import="library_only">仅入库</button>
          <button class="btn" type="button" data-import="append_track" data-track="B">接到 Track B</button>
          <button class="btn primary" type="button" data-import="append_track" data-track="A">接到 Track A</button>
        </div>`;
    }

    $("#view-library").innerHTML = `
      <div class="topbar">
        <div>
          <h1>片库 / 导入</h1>
          <p>解析 Playlist/单集时默认用 yt-dlp <b>批量补全全部 duration</b>（较慢但完整）。</p>
        </div>
      </div>
      <div class="card" style="margin-bottom:16px">
        <h2 style="margin-bottom:12px">添加链接</h2>
        <div class="import-box">
          <input id="parse-url" type="url" placeholder="YouTube playlist / watch?v=… 或 B 站 视频 / 合集 / 收藏夹" />
          <button class="btn primary" type="button" id="parse-btn">解析 + 补全时长</button>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-head"><h2>解析预览</h2></div>
          <div id="parse-preview">${preview}</div>
        </div>
        <div class="card">
          <h2>已入库 Playlist</h2>
          ${plHtml || "<p style='color:var(--muted)'>暂无</p>"}
        </div>
      </div>`;

    $("#parse-btn").onclick = async () => {
      const url = $("#parse-url").value.trim();
      if (!url) return toast("请输入 URL");
      try {
        toast("解析并补全时长中（playlist 可能需数分钟）…");
        state.parseResult = await api("/api/parse", {
          method: "POST",
          body: JSON.stringify({ url, enrichDurations: true }),
        });
        const n = state.parseResult.videos?.length || 0;
        const d = (state.parseResult.videos || []).filter((v) => v.durationSec != null).length;
        toast(`解析到 ${n} 条，时长 ${d}/${n}`);
        renderLibrary();
      } catch (e) {
        toast("解析失败: " + e.message);
      }
    };

    $$("[data-import]", $("#view-library")).forEach((btn) => {
      btn.onclick = async () => {
        if (!state.parseResult) return;
        const idxs = $$("#parse-checks input:checked").map((c) => +c.dataset.idx);
        const videos = idxs.map((i) => state.parseResult.videos[i]).filter(Boolean);
        if (!videos.length) return toast("请至少勾选一条");
        try {
          toast("导入中（将再次确保时长）…");
          state.data = await api("/api/library/import", {
            method: "POST",
            body: JSON.stringify({
              action: btn.dataset.import,
              trackId: btn.dataset.track,
              enrichDurations: true,
              videos,
              playlist:
                state.parseResult.type === "playlist"
                  ? {
                      id: state.parseResult.playlistId,
                      title: state.parseResult.title,
                      url: state.parseResult.url,
                    }
                  : null,
            }),
          });
          const st = state.data.importStats || {};
          toast(`已导入 ${st.count || videos.length} 条，时长 ${st.withDuration || "?"}`);
          render();
        } catch (e) {
          toast(e.message);
        }
      };
    });
  }

  function renderAccount() {
    const authInfo = state.data?.auth || state.auth;
    const sync = state.data?.sync || { configured: false };

    $("#view-account").innerHTML = `
      <div class="topbar">
        <div>
          <h1>账号 / 同步</h1>
          <p>单用户密码保护 + 可选 GitHub 私有仓库同步 store.json。</p>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <h2>账号</h2>
          <p style="color:var(--muted);font-size:13px;line-height:1.5">
            状态：${
              authInfo.authRequired
                ? authInfo.authenticated
                  ? '<span class="pill ok">已登录</span>'
                  : '<span class="pill ember">未登录</span>'
                : '<span class="pill acid">开放模式（未设置密码）</span>'
            }
          </p>
          <p class="hint">设置环境变量 <code>FORGEBOARD_PASSWORD</code> 后重启服务即可启用登录墙。</p>
          <div class="top-actions" style="margin-top:14px">
            ${
              authInfo.authRequired && authInfo.authenticated
                ? `<button class="btn danger" type="button" id="logout-btn">退出登录</button>`
                : ""
            }
          </div>
        </div>
        <div class="card">
          <h2>云同步（GitHub）</h2>
          <p style="color:var(--muted);font-size:13px;line-height:1.5">
            ${
              sync.configured
                ? `已配置 · <code>${escapeHtml(sync.repo || "")}</code><br/>路径 <code>${escapeHtml(
                    sync.path || ""
                  )}</code> · 分支 <code>${escapeHtml(sync.branch || "main")}</code>`
                : "未配置。需环境变量 <code>GITHUB_TOKEN</code> + <code>GITHUB_REPO</code>（如 liangnuanhui/dailyfit）。可选 <code>GITHUB_STORE_PATH</code>、<code>GITHUB_BRANCH</code>。"
            }
          </p>
          <div class="top-actions" style="margin-top:14px">
            <button class="btn primary" type="button" id="sync-push" ${
              sync.configured ? "" : "disabled"
            }>推送到 GitHub</button>
            <button class="btn" type="button" id="sync-pull" ${
              sync.configured ? "" : "disabled"
            }>从 GitHub 拉取</button>
          </div>
          <p class="hint">拉取会覆盖本地 store，请先推送或导出备份。</p>
        </div>
      </div>
      <div class="card" style="margin-top:16px">
        <h2>本地备份</h2>
        <p style="color:var(--muted);font-size:13px">下载 / 上传完整 <code>store.json</code>（换设备或灾备）。</p>
        <div class="top-actions" style="margin-top:12px">
          <button class="btn" type="button" id="dl-store">下载 store.json</button>
          <label class="btn primary" style="cursor:pointer">
            上传恢复
            <input type="file" id="up-store" accept="application/json,.json" hidden />
          </label>
        </div>
      </div>
      <div class="card" style="margin-top:16px">
        <h2>环境变量速查</h2>
        <pre style="font-size:12px;color:var(--muted);overflow:auto;line-height:1.6;margin:0">FORGEBOARD_PASSWORD=your-secret
FORGEBOARD_HOST=0.0.0.0
FORGEBOARD_PORT=8765
GITHUB_TOKEN=ghp_xxx
GITHUB_REPO=liangnuanhui/dailyfit
GITHUB_STORE_PATH=data/store.json
GITHUB_BRANCH=main</pre>
      </div>`;

    $("#logout-btn")?.addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST", body: "{}" });
      state.data = null;
      showLogin(true);
      toast("已退出");
    });
    $("#sync-push")?.addEventListener("click", async () => {
      try {
        toast("推送中…");
        const r = await api("/api/sync/push", { method: "POST", body: "{}" });
        toast("已推送 " + (r.commit || "").slice(0, 7));
      } catch (e) {
        toast(e.message);
      }
    });
    $("#sync-pull")?.addEventListener("click", async () => {
      if (!confirm("拉取将覆盖本地 data/store.json，确定？")) return;
      try {
        toast("拉取中…");
        state.data = await api("/api/sync/pull", { method: "POST", body: "{}" });
        toast("已从 GitHub 恢复");
        render();
      } catch (e) {
        toast(e.message);
      }
    });
    $("#dl-store")?.addEventListener("click", async () => {
      try {
        const r = await api("/api/store/export");
        const blob = new Blob([JSON.stringify(r.store, null, 2)], {
          type: "application/json",
        });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `forgeboard-store-${state.data?.today || "backup"}.json`;
        a.click();
        URL.revokeObjectURL(a.href);
        toast("已下载");
      } catch (e) {
        toast(e.message);
      }
    });
    $("#up-store")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const text = await file.text();
        const store = JSON.parse(text);
        if (!confirm("用上传的 JSON 覆盖本地数据？")) return;
        state.data = await api("/api/store/import", {
          method: "POST",
          body: JSON.stringify({ store }),
        });
        toast("已恢复");
        render();
      } catch (err) {
        toast("恢复失败: " + err.message);
      }
    });
  }

  // boot
  $("#nav").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-view]");
    if (btn) showView(btn.dataset.view);
  });
  $("#overlay").addEventListener("click", closeDrawer);
  $("#login-btn").addEventListener("click", async () => {
    const password = $("#login-password").value;
    try {
      const r = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      state.auth = r;
      $("#login-error").style.display = "none";
      showLogin(false);
      await refresh();
      toast("登录成功");
    } catch (e) {
      $("#login-error").style.display = "block";
      $("#login-error").textContent = e.message || "登录失败";
    }
  });
  $("#login-password").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("#login-btn").click();
  });

  // Tab left open overnight / across midnight: pull new `today` when visible again
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !state.data) return;
    if (localDateStr() !== state.data.today) {
      refresh().catch(() => {});
    }
  });

  checkAuthAndLoad();
})();
