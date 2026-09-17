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
    /**
     * 轮转顺序的草稿（P4-C）。null = 没在改，跟着服务端走。
     * 每点一下 ↑ ↓ ＋ ✕ 只改这个数组，「保存顺序」才发一次 PATCH ——
     * 每次点击都发一次请求会让「把 A 挪到最后」在服务端排成三四个中间状态。
     */
    orderDraft: null,
    /**
     * 排课模式的草稿（P4-E）。null = 没在改，跟着服务端的
     * `settings.scheduleMode` 走（那个键缺席就是 `"rotate"`）。
     * 和 `orderDraft` 一起，在同一次「保存」里发出去。
     */
    modeDraft: null,
    /** 「自己排」那一档展开着没有（P4-D 的界面简化）。 */
    planManual: false,
    /**
     * 队列编辑器的草稿（P4-D）：`{trackId, queue, frozen, dirty}`。
     * null = 没在改。`frozen` 来自服务端的 `progress[tid].editableFrom`，
     * 前端不自己推——推错了用户会以为能拖动一节早就练过的课。
     */
    queueDraft: null,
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

  function askConfirm(message, okLabel = "交换") {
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
            <button class="btn primary" type="button" data-confirm="yes">${escapeHtml(
              okLabel
            )}</button>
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

  /**
   * 第三方登录按钮，**照服务端下发的 providers 渲染**。
   *
   * 不在前端写死「Google」：服务端没配 `GOOGLE_OAUTH_CLIENT_ID` /
   * `GOOGLE_OAUTH_CLIENT_SECRET` 时 providers 是空数组，那条路由也是 404 ——
   * 写死的按钮会把用户送进一个必然 404 的页面，还看起来像功能坏了。
   * href 用普通链接（整页跳转），OAuth 授权跳转不能走 fetch。
   */
  function renderLoginProviders(providers) {
    const box = $("#login-providers");
    if (!box) return;
    const list = Array.isArray(providers) ? providers : [];
    if (!list.length) {
      box.innerHTML = "";
      box.classList.remove("show");
      return;
    }
    box.innerHTML =
      list
        .map(
          (p) =>
            `<a class="btn ghost login-provider" href="${escapeHtml(p.href || "#")}">${escapeHtml(
              p.label || p.id || "第三方登录",
            )}</a>`,
        )
        .join("") + `<div class="login-or">或用密码</div>`;
    box.classList.add("show");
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
      renderLoginProviders(state.auth.providers);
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
   * 这一天是不是已经过去、定下来了（服务端 `settled`，P5-A）。
   *
   * 不能只看日历行：什么都没排出来的过去日子（store v6 新旧开练日之间那天、片单
   * 全练完之后的日子）是已固定的**空日子**，日历上没有行。只看行，点开它的抽屉就会
   * 把休息、并课都摆出来，点了才 409——7/15 那个 bug 的同一个形状。
   */
  function isSettledDate(ds) {
    return !!(dayMap()[ds]?.settled || state.data.store.days?.[ds]?.settled);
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
    // 已经过去的日子（服务端固定下来的，P5-A）是记录，不是计划：休息 / 跳过 /
    // 并课 / 拆课一律不渲染——服务端对它们回 409，界面上先邀请再惩罚更糟（P5 spec §6）。
    // 打卡、加练、改主课视频照旧可以做：「那天实际练的是这个」只改那一天。
    const settled = isSettledDate(dateStr);
    const canMerge =
      !settled && !isRest && mains.length > 0 && row.kind !== "custom" && row.consumesTrack !== false;
    const canOverride = !isRest && (!settled || mains.length > 0);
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
            // A 并课 day draws from both queues, so one pill would mislead.
            // 显示的是**片单的名字**，不是轨道 id：id 现在是 `pl-…` 这种派生出来
            // 的内部串，印在卡片上对用户没有任何意义。
            row.trackId && mains.length <= 1
              ? `<span class="pill">${escapeHtml(row.trackName || row.trackId)}</span>`
              : ""
          }
          ${
            !isRest && (row.kind === "custom" || row.consumesTrack === false)
              ? `<span class="pill sky">自定义 · 不推进 Track</span>`
              : ""
          }
          ${row.missed ? `<span class="pill ember">错过</span>` : ""}
          ${row.restored ? `<span class="pill">已补回</span>` : ""}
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
            settled
              ? canOverride
                ? `<button class="btn" type="button" data-act="override">改主课视频</button>`
                : ""
              : isRest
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
          settled
            ? `<p style="margin:10px 0 0;font-size:12px;color:var(--faint)">这一天已经过去，排到的课不会再变。${
                row.missed ? "没练的话，可以在计划页「补回错过的课」。" : ""
              }</p>`
            : isRest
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
        mode === "override" && !isSettledDate(dateStr)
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
            const past = isSettledDate(dateStr);
            await patchDay(dateStr, {
              overrideVideo: v,
              mainOverrideVideoId: v.id,
              consumeTrack,
            });
            toast(
              past
                ? "已记下这天实际练的课（课表不动）"
                : consumeTrack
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

  /**
   * 进度卡：每个在用的片单练到第几遍（P5-A3，服务端 `playlist_progress`）。
   *
   * **「遍」这个字在整个页面上只出现在这里**，意思只有一个：片单里每一节都至少
   * 练过一次，算一遍。排课那边以前也用「第 N 遍」指课表的分段，两个「第 N 遍」
   * 同时出现，用户一定会搞混，所以那边的文案都换掉了
   * （`tests/test_playlist_progress.py` 钉着）。
   *
   * 「还差哪几节」折叠着：FORGE Day 10 那种「从来没被排到过、所以一直没练」的课，
   * 只有在这里才看得出来。
   */
  function playlistProgressHtml(cards) {
    if (!cards || !cards.length)
      return `<p class="note">还没有在练的片单。到「片库」页导入一个片单就会出现在这里。</p>`;
    return cards
      .map((c, i) => {
        const pct = Math.min(100, c.percent ?? 0);
        // 按**顺序**取色，不按 id 特判。
        const barClass = i % 2 === 1 ? "ember" : "";
        const missing = (c.missing || [])
          .map((m) => `<li>${escapeHtml(m.title || m.id)}</li>`)
          .join("");
        return `
        <div class="track">
          <div class="track-top">
            <strong title="${escapeHtml(c.title || c.name)}">${escapeHtml(c.name)}</strong>
            <span>第 ${c.round} 遍 · ${c.done}/${c.total}</span>
          </div>
          <div class="bar ${barClass}"><i style="width:${pct}%"></i></div>
          ${
            missing
              ? `<details class="note" style="margin:6px 0 0">
                   <summary style="cursor:pointer;opacity:.75">这一遍还差 ${
                     c.missing.length
                   } 节</summary>
                   <ul style="margin:6px 0 0;padding-left:18px">${missing}</ul>
                 </details>`
              : ""
          }
        </div>`;
      })
      .join("");
  }

  function renderToday() {
    const { today, todayRow, playlistProgress } = state.data;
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

    const progHtml = playlistProgressHtml(playlistProgress);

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
          <p>主课来自你导入的片单；可休息、改视频、加练。计划页支持拖拽换天。</p>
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
                      ? escapeHtml(row.trackName || row.trackId)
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
              <div class="card-head"><h3>片单进度</h3></div>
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

  /**
   * 编排相关的写请求都走这里：发一次、换掉整份 state、重画。
   *
   * 五条路由（`PATCH /api/settings`、`POST|PATCH|DELETE /api/tracks…`）返回的都是
   * 完整的 state payload，和 `/api/days/*` 一样，所以前端不需要自己算结果。
   */
  async function planApi(path, method, body) {
    // DELETE 不带请求体：路由上没有 body 参数，带一个只是多一份让代理犯迷糊的机会。
    const opts = method === "DELETE" ? { method } : { method, body: JSON.stringify(body || {}) };
    state.data = await api(path, opts);
    state.orderDraft = null;
    state.modeDraft = null;
    state.planManual = false;
    state.queueDraft = null;
    render();
  }

  /**
   * 已经过去、并且日历上看得见点什么的日子——开练日锁不锁看它们。
   * 判据与服务端 `app/settle.py` 的 `settled_days_in_use` 一致（服务端也拦一次）。
   */
  function settledDaysInUse() {
    const days = state.data.store.days || {};
    return Object.keys(days)
      .filter((d) => {
        const rec = days[d] || {};
        const s = rec.settled;
        if (!s) return false;
        return (
          s.kind !== "empty" ||
          !!(rec.completed || rec.note || (rec.extras || []).length || rec.mainOverrideVideoId)
        );
      })
      .sort();
  }

  function trackName(tid) {
    return state.data.store.tracks?.[tid]?.name || tid;
  }

  function currentOrder() {
    return state.orderDraft || state.data.store.settings.trackOrder || [];
  }

  function activeTracks() {
    return Object.values(state.data.store.tracks || {}).filter((t) => !t.archived);
  }

  function videoTitle(id) {
    return state.data.store.library?.videos?.[id]?.title || id;
  }

  /**
   * 现在选的是哪一档排课模式。
   *
   * **前四档是从 `trackOrder` 认出来的，第五档是存下来的**，这不是自相矛盾：
   * 「轮流来 / 偏重一个 / 只练一个 / 自己排」全是同一个字段 `trackOrder` 的不同
   * 摆法，认一次是纯函数，多存一份就会对不上（P4-D 这么裁的，理由仍然成立）。
   * 而「一个练完再练下一个」换的是**取课规则本身**（`build_forward_schedule`
   * 取 `order` 里第一条还有课的，而不是按位置取模），`trackOrder` 里根本没有
   * 能编码它的位置——硬编码进去的那种写法（把轨道重复到队列长度）会在用户改
   * 队列长度的那一刻散架，spec §14.6 记着实测。所以它是 `settings.scheduleMode`。
   *
   * 两份事实并不重叠：模式管「怎么取」，顺序管「有哪些、谁先谁后」。
   */
  function scheduleMode() {
    return state.modeDraft || state.data.store.settings.scheduleMode || "rotate";
  }

  function orderMode(order) {
    const uniq = [...new Set(order)];
    if (!order.length) return "none";
    if (scheduleMode() === "sequential") return "sequential";
    if (uniq.length === 1) return "single";
    if (uniq.length === order.length) return "rotate";
    return "weighted";
  }

  /** 把一份顺序念出来：FORGE 第1节 → HIIT 第1节 → FORGE 第2节 … */
  function orderExample(order) {
    if (!order.length) return "";
    const nth = {};
    return (
      order
        .slice(0, 5)
        .map((tid) => {
          nth[tid] = (nth[tid] || 0) + 1;
          return `${trackName(tid)} 第${nth[tid]}节`;
        })
        .join(" → ") + " → …"
    );
  }

  /**
   * 顺序执行的例子。念法和上面那个不一样是**故意的**。
   *
   * 逐格轮转的例子能靠「前 5 格」念出来，因为它就是按格重复的；顺序执行的重点
   * 恰恰在于**那一截有多长不是固定的**（用户随时能加课删课）。照前 5 格念会念成
   * 「FORGE 第1节 → 第2节 → 第3节 …」，看着像「只练 FORGE」。所以这里念的是
   * 「整个练完，再换下一个」。
   */
  function sequentialExample(order) {
    const uniq = [...new Set(order)];
    if (!uniq.length) return "";
    if (uniq.length === 1) return `${trackName(uniq[0])} 从头练到尾`;
    return (
      uniq
        .slice(0, 3)
        .map((tid) => `${trackName(tid)} 整个练完`)
        .join(" → ") + (uniq.length > 3 ? " → …" : "")
    );
  }

  /**
   * 「排课」卡：从哪天开始 + 怎么轮着来 + 每个片单练到哪了 + 改这一遍的课。
   *
   * spec §8.2：排课长在**计划页**，不新开页签——这里本来就是展示轮转结果的地方。
   * 片单的新建 / 改名 / 归档仍在片库页。
   *
   * **这张卡的措辞是它的功能的一部分。** P4-C 那一版用的是数据模型里的词
   * （「编排」「轮转顺序」「遍」「轨道」），用户的原话是「即使是我，我都没看懂
   * 你的备注及应该如何操作，从一个小白的角度更是无法理解」。所以这里一律说人话
   * （轨道 → 片单，轮转顺序 → 怎么轮着来），每个选项都带一个**用真实片单名字
   * 写出来的例子**，而不是解释规则。
   */
  /**
   * 「补回错过的课」（P5 spec §6.1）。替代的是「回头把那天改成休息·顺延」那个绕路：
   * 过去的日子现在固定了，改不了；错过的课从这里插回课表最前面。
   *
   * **默认全选，可以取消勾选**：「没打卡」不等于「没练」，练了忘点的那几天自己剔掉，
   * 否则会被重复排一遍。一条错过的课都没有时整张卡不渲染。
   */
  function missedRows() {
    const tracks = state.data.store.tracks || {};
    const order = currentOrder();
    return schedule().filter(
      (r) =>
        r.missed &&
        mainsOf(r).every((m) => tracks[m.trackId] && order.includes(m.trackId))
    );
  }

  function restoreCardHtml() {
    const rows = missedRows();
    if (!rows.length) return "";
    const items = rows
      .map(
        (r) => `
        <label class="field" style="display:flex;gap:8px;align-items:flex-start;font-size:13px;cursor:pointer;margin:0 0 6px">
          <input type="checkbox" data-restore-date="${r.date}" checked style="margin-top:3px" />
          <span><b>${escapeHtml(r.date.slice(5))}</b> · ${escapeHtml(mainsHeadline(r))}</span>
        </label>`
      )
      .join("");
    return `
      <div class="card" style="margin-bottom:16px" id="restore-card">
        <div class="card-head"><h2>补回错过的课</h2></div>
        <p class="note">这些日子过去了、没打卡。勾上的课会排回课表最前面，从今天起先练它们；
          那几天的记录不变。其实练了只是忘了打卡的，取消勾选。</p>
        <details class="note" style="margin:0 0 8px">
          <summary style="cursor:pointer;opacity:.75">${rows.length} 天</summary>
          <div style="margin:8px 0 0">${items}</div>
        </details>
        <button class="btn primary" type="button" id="restore-go">补回勾选的课</button>
      </div>`;
  }

  function bindRestoreCard() {
    const btn = $("#restore-go");
    if (!btn) return;
    btn.onclick = async () => {
      const dates = $$("[data-restore-date]")
        .filter((el) => el.checked)
        .map((el) => el.dataset.restoreDate);
      if (!dates.length) return toast("一节都没勾");
      await runBusy("补回中…", async () => {
        try {
          const data = await api("/api/days/restore", {
            method: "POST",
            body: JSON.stringify({ dates }),
          });
          state.data = data;
          render();
          const n = data.restoreStats?.inserted ?? 0;
          toast(n ? `已补回 ${n} 节，从今天起先练它们` : "这些课本来就排在后面，没有重复加");
        } catch (e) {
          toast(e.message);
        }
      });
    };
  }

  function arrangeCardHtml() {
    const settings = state.data.store.settings;
    const progress = state.data.progress || {};
    const order = currentOrder();
    // 只换模式、一格顺序都没动，也得让「保存」亮起来——第五档和第一档的
    // `trackOrder` 恰好是同一份，只看 `orderDraft` 会把它当成「没改」。
    const dirty =
      !!state.orderDraft ||
      (!!state.modeDraft &&
        state.modeDraft !== (settings.scheduleMode || "rotate"));

    const addable = activeTracks();
    const mode = orderMode(order);
    const modes = modeOptionsHtml(order, mode, addable);
    const now =
      mode === "sequential" ? sequentialExample(order) : orderExample(order);

    const rounds = Object.values(progress)
      .filter((p) => !p.archived)
      .map((p) => roundBlockHtml(p))
      .join("");

    return `
      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h2>排课</h2></div>
        <p class="note">你导入的每个片单就是一份课表。这里决定<b>哪天练哪个片单的第几节</b>。
          动这里<b>只影响今天以后</b>，已经过去的日子一天都不会变。</p>

        <h3 style="margin:16px 0 6px">① 从哪天开始</h3>
        ${startDateStepHtml(settings)}

        <h3 style="margin:18px 0 6px">② 怎么轮着来</h3>
        ${
          order.length
            ? `<p class="note">现在是：<b>${escapeHtml(now)}</b></p>`
            : `<p class="note">还没有片单参与排课。到「片库」页导入一个片单就会自动加进来。</p>`
        }
        ${modes}
        <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:10px">
          <button class="btn primary" type="button" id="order-save" ${
            dirty ? "" : "disabled"
          }>保存，明天开始按这个走</button>
          <button class="btn ghost" type="button" id="order-reset" ${
            dirty ? "" : "hidden"
          }>不改了</button>
        </div>

        <h3 style="margin:18px 0 6px">③ 每个片单的课表</h3>
        ${rounds || `<p class="note">还没有参与排课的片单。</p>`}
      </div>`;
  }

  /**
   * ①「从哪天开始」：**能不能改，在看见它的那一刻就要能看出来。**
   *
   * P4-C/D 那一版不管锁没锁，都渲染一个日期选择器 + 一个「保存」，锁住时把它们
   * 置灰、底下铺一段长错误文案。用户原话：「既然不能改，为什么还放在这里？！！！
   * 不能改还放着是会增加使用者的成本的吧？」他是对的——**先邀请操作，再惩罚操作**
   * 是最差的组合，置灰只是把惩罚提前到了鼠标悬停。
   *
   * 所以锁住时干脆不渲染控件：一行只读事实，外加一个很轻的「为什么？」。理由
   * 折叠起来，因为它是**偶尔要查的解释**，不是**每次都要读的警告**——铺在页面上
   * 只会让一个已经定下来的事实天天占三行。
   *
   * **理由只有一个，一句话**，和服务端 `start_date_lock` 返回的那句一字不差。
   * 这里曾经有两支：「打过卡 → 先把完成标记取消」和「排过课 → 对不上」。P5-A 之后
   * 前一支是假话：已经过去的日子打没打卡都不会再变，取消打卡解不了锁，照做只会抹掉
   * 真实的训练记录；「整张日历的起点」也不对，v6 之前开练日前面还有补录的日子。
   */
  function startDateStepHtml(settings) {
    const start = escapeHtml(settings.startDate || "");
    if (settledDaysInUse().length) {
      return `
        <p class="note" style="margin:0">开练日 <b>${start}</b> · 已固定</p>
        <details class="note" style="margin:6px 0 0">
          <summary style="cursor:pointer;opacity:.75">为什么？</summary>
          <div style="margin:4px 0 0">已经过去的日子不会再变了，挪开练日会把它们打乱，所以现在改不了。</div>
        </details>`;
    }
    /* 没锁：真能改的时候才给控件 */
    return `
      <div class="import-box">
        <input id="plan-start-date" type="date" value="${start}" />
        <button class="btn" type="button" id="plan-start-save">保存</button>
      </div>
      <p class="note">还没开始练，随便改。</p>`;
  }

  /**
   * 五种排课模式，每种都用**当前真实的片单名字**举个例子。
   *
   * 前四种是同一个字段 `trackOrder` 的不同摆法，引擎按**位置**取 order，本来就
   * 支持。这里只是把「摆法」翻译成用户听得懂的四句话，省掉「同一条轨道可以出现
   * 多次」这种要人自己推的规则。
   *
   * 第五种「一个练完再练下一个」是 P4-E 加的，它**不是**第五种摆法，而是
   * `settings.scheduleMode` 换成了 `"sequential"`：引擎从「按位置轮转」改成
   * 「取 order 里第一条还有课的」。P4-D 那一版这里写着「引擎做不到，所以不摆
   * 这个选项」，那句话是错的——把一条轨道重复到它的队列长度就是顺序执行（`["A"]*5+["B"]*5`
   * 配 5 节的队列 → `AAAAABBBBB`）。真正的问题是**那种写法把队列长度硬编码进了
   * 顺序**，而 P4-D 刚让用户随时能改队列长度：改成 3 节就变成 `AAABBBAABB`，
   * 不报错、不留痕。所以本期换的是规则，不是摆法。
   */
  function modeOptionsHtml(order, mode, addable) {
    if (!addable.length) return "";
    const ids = addable.map((t) => t.id);
    const lead = order[0] && ids.includes(order[0]) ? order[0] : ids[0];
    const rotate = ids.slice();
    const weighted = [lead, lead, ...ids.filter((t) => t !== lead)];
    const single = [lead];
    const rest = ids.filter((t) => t !== lead);

    const card = (key, title, desc, sample) => `
      <label class="mode-card${mode === key ? " on" : ""}">
        <input type="radio" name="plan-mode" value="${key}" ${
          mode === key ? "checked" : ""
        } />
        <div>
          <b>${escapeHtml(title)}</b>
          <div class="note" style="margin:2px 0 0">${escapeHtml(desc)}</div>
          ${
            sample
              ? `<div class="note" style="margin:4px 0 0;opacity:.8">例：${escapeHtml(
                  sample
                )}</div>`
              : ""
          }
        </div>
      </label>`;

    return `
      <div class="mode-list">
        ${card("rotate", "轮流来（推荐）", "每个片单轮流出一节，雨露均沾。",
               orderExample(rotate))}
        ${
          ids.length > 1
            ? card("weighted", "偏重一个", `主要练「${trackName(lead)}」，其它的穿插着来。`,
                   orderExample(weighted))
            : ""
        }
        ${
          ids.length > 1
            ? card(
                "sequential",
                "一个练完再练下一个",
                `先把「${trackName(lead)}」从头到尾练完，再开始「${trackName(
                  rest[0]
                )}」。中途加课、删课都不用回来改这里。`,
                sequentialExample([lead, ...rest])
              )
            : ""
        }
        ${card("single", "只练一个", `这阵子只排「${trackName(lead)}」，其它的先放着。`,
               orderExample(single))}
        ${card("manual", "自己排", "手动摆每一格。同一个片单摆几次，它就多练几天。", "")}
      </div>
      <div class="order-chips" id="order-chips" ${mode === "manual" || manualOpen() ? "" : "hidden"}>
        ${chipsHtml(order)}
      </div>
      <div class="top-actions" id="order-manual-add" style="gap:8px;margin-top:8px" ${
        mode === "manual" || manualOpen() ? "" : "hidden"
      }>
        <select id="order-add" class="btn" style="padding:8px 10px">
          ${addable
            .map(
              (t) =>
                `<option value="${escapeHtml(t.id)}">${escapeHtml(
                  t.name || t.id
                )}</option>`
            )
            .join("")}
        </select>
        <button class="btn ghost" type="button" id="order-add-btn">加一天</button>
      </div>`;
  }

  function manualOpen() {
    return state.planManual === true;
  }

  function chipsHtml(order) {
    if (!order.length) return `<p class="note">一格都没有，下面加一天。</p>`;
    return order
      .map(
        (tid, i) => `
        <span class="order-chip" data-chip="${i}">
          <b>${escapeHtml(trackName(tid))}</b>
          <button class="btn ghost" type="button" data-chip-act="left" data-chip-i="${i}"
                  title="往前挪" ${i === 0 ? "disabled" : ""}>←</button>
          <button class="btn ghost" type="button" data-chip-act="right" data-chip-i="${i}"
                  title="往后挪" ${i === order.length - 1 ? "disabled" : ""}>→</button>
          <button class="btn ghost" type="button" data-chip-act="dup" data-chip-i="${i}"
                  title="这个片单多练一天">＋</button>
          <button class="btn ghost" type="button" data-chip-act="del" data-chip-i="${i}"
                  title="去掉这一天">✕</button>
        </span>`
      )
      .join("");
  }

  /**
   * 片单里还有几节没排进能改的那一段课表。**和队列编辑器里那个「一键补齐」数的是
   * 同一个数**——它读的是 `state.queueDraft.queue`（从能编辑的那一段拷出来的），这里
   * 没展开编辑器，所以直接读同一段的 `queue`。
   *
   * 算它是为了在**折叠状态下**也能说一句「下面有东西可点」：那个按钮埋在三层
   * 点击之下（计划页 → 找到片单 → 点「改课表」才展开），而它解决的正是
   * 用户最早提的那个问题（FORGE 片单 24 条，怎么只排了 19）。
   *
   * 这张卡上**不说「遍」**（P5-A3）：课表内部按段存（`rounds`），但「遍」这个字留给
   * 今日页进度卡的「练了几遍」。这里说的是排课的事实：排出去几节、还剩几节。
   */
  function unplacedCount(p) {
    const track = state.data.store.tracks?.[p.id];
    const playlist = state.data.store.library?.playlists?.[track?.playlistId];
    if (!playlist) return 0;
    const rounds = track?.rounds || [];
    const open = [...rounds].reverse().find((r) => !r.done);
    if (!open) return 0;
    const queue = open.queue || [];
    return (playlist.videoIds || []).filter((v) => !queue.includes(v)).length;
  }

  /** 一个片单的课表：排到哪了 + 三个动作 + 「改课表」折叠区。 */
  function roundBlockHtml(p) {
    const nextTitle = p.next ? mainsHeadline(p.next) : "";
    const open = state.queueDraft && state.queueDraft.trackId === p.id;
    const unplaced = open ? 0 : unplacedCount(p);
    return `
      <div class="track" data-track-round="${escapeHtml(p.id)}">
        <div class="track-top">
          <strong>${escapeHtml(p.name || p.id)}</strong>
          <span>已排出 ${p.consumedCount || 0} 节 · 还有 ${Math.max(
            0,
            (p.queueLen || 0) - (p.consumedCount || 0)
          )} 节没排</span>
        </div>
        <p class="note">${
          p.next ? `下一节：${escapeHtml(nextTitle)}` : "这个片单的课已经排完了"
        }</p>
        ${
          unplaced
            ? `<p class="note" style="margin:2px 0 0;opacity:.85">片单里还有
                 <b>${unplaced}</b> 节没排进去 —— 点「改课表」可以一键补齐。</p>`
            : ""
        }
        <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:8px">
          <button class="btn ghost" type="button" data-round-act="edit"
                  data-round-track="${escapeHtml(p.id)}">${
            open ? "收起" : "改课表"
          }</button>
          <button class="btn ghost" type="button" data-round-act="skipOne"
                  data-round-track="${escapeHtml(p.id)}" ${p.next ? "" : "disabled"}>
            下一节我练过了，跳过</button>
          <button class="btn ghost" type="button" data-round-act="skipRound"
                  data-round-track="${escapeHtml(p.id)}" ${p.next ? "" : "disabled"}>
            剩下的不排了</button>
          <button class="btn" type="button" data-round-act="new"
                  data-round-track="${escapeHtml(p.id)}">从头再排</button>
        </div>
        ${open ? queueEditorHtml(p) : ""}
      </div>`;
  }

  /**
   * 队列编辑器（P4-D）：能改的那一段课表（`open_round`），能改的才给按钮。
   *
   * **已经排出去的那几节画成灰的、没有按钮**——这是 `consumed_index` 那条边界在
   * 界面上的样子。服务端也拦一次（409），两边说的是同一句话：那几天已经发生过了。
   */
  function queueEditorHtml(p) {
    const draft = state.queueDraft;
    const queue = draft.queue;
    const frozen = draft.frozen;
    const playlist =
      state.data.store.library?.playlists?.[
        state.data.store.tracks?.[p.id]?.playlistId
      ];
    const missing = (playlist?.videoIds || []).filter((v) => !queue.includes(v));
    const pool = Object.values(state.data.store.library?.videos || {});

    const items = queue.length
      ? queue
          .map((vid, i) => {
            const fixed = i < frozen;
            return `
        <li class="queue-item${fixed ? " fixed" : ""}">
          <span class="queue-no">${i + 1}</span>
          <span class="queue-title">${escapeHtml(videoTitle(vid))}</span>
          ${
            fixed
              ? `<span class="note">已排出，改不了</span>`
              : `<span class="queue-acts">
                   <button class="btn ghost" type="button" data-q-act="up" data-q-i="${i}"
                           ${i <= frozen ? "disabled" : ""}>↑</button>
                   <button class="btn ghost" type="button" data-q-act="down" data-q-i="${i}"
                           ${i === queue.length - 1 ? "disabled" : ""}>↓</button>
                   <button class="btn ghost" type="button" data-q-act="del" data-q-i="${i}">✕</button>
                 </span>`
          }
        </li>`;
          })
          .join("")
      : `<li class="note">这里一节课都没有，下面加。</li>`;

    return `
      <div class="queue-editor">
        <p class="note"><b>在改：共 ${queue.length} 节。</b>${
          // 能改的只是最后那一段课表（`open_round`），它前面可能还有收起来的一段
          // 没排完：真实库的 FORGE 前一段还剩 2 节，这里改的是后面那 24 节。上面那行
          // 「还有 26 节没排」数的是整条，不说破的话两个数对不上。数字全是服务端给的，
          // 只做减法：整条没排的 − 这一段没排的。
          aheadOfEditor(p) > 0
            ? `（在这之前还有 ${aheadOfEditor(p)} 节已经排好、还没排出去的课，这里改不到。）`
            : ""
        }</p>
        <p class="note">${
          frozen
            ? `前 ${frozen} 节已经排到日历上了（灰色那几行），改它们等于改已经过去的日子，所以锁着。`
            : "这些课还没排出去过，随便改。"
        }</p>
        <ol class="queue-list">${items}</ol>
        <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:10px">
          ${
            missing.length
              ? `<button class="btn ghost" type="button" id="queue-fill">
                   一键补齐：片单里还有 ${missing.length} 节没排</button>`
              : ""
          }
          <select id="queue-add" class="btn" style="padding:8px 10px;max-width:260px">
            ${pool
              .map(
                (v) =>
                  `<option value="${escapeHtml(v.id)}">${escapeHtml(
                    v.title || v.id
                  )}</option>`
              )
              .join("")}
          </select>
          <button class="btn ghost" type="button" id="queue-add-btn">加一节</button>
          <button class="btn primary" type="button" id="queue-save" ${
            draft.dirty ? "" : "disabled"
          }>保存课表</button>
          <button class="btn ghost" type="button" id="queue-cancel">不改了</button>
        </div>
      </div>`;
  }

  /** 能改的那一段前面，还有几节排好了、没排出去、却改不到的课。 */
  function aheadOfEditor(p) {
    const rounds = state.data.store.tracks?.[p.id]?.rounds || [];
    const open = [...rounds].reverse().find((r) => !r.done);
    if (!open) return 0;
    const unsentAll = (p.queueLen || 0) - (p.consumedCount || 0);
    const unsentOpen = (open.queue || []).length - (p.editableFrom || 0);
    return Math.max(0, unsentAll - unsentOpen);
  }

  function bindArrangeCard() {
    const root = $("#view-plan");
    // 认这张卡本身，**不要**认 `#plan-start-date`：开练日锁住之后那个输入框
    // 根本不渲染（`startDateStepHtml`），拿它当判据会让整张卡一个按钮都不绑
    // ——排课模式、顺序、队列编辑器全变成点了没反应的死按钮，还不报错。
    if (!root || !$("#order-save", root)) return;

    const startSave = $("#plan-start-save", root);
    if (startSave)
      startSave.onclick = async () => {
        const value = $("#plan-start-date", root).value;
        if (!value) return toast("请选一个日期");
        try {
          await planApi("/api/settings", "PATCH", { startDate: value });
          toast("开始日期改好了");
        } catch (e) {
          toast(e.message);
        }
      };

    $$("input[name=plan-mode]", root).forEach((radio) => {
      radio.onchange = () => {
        const ids = activeTracks().map((t) => t.id);
        const order = currentOrder();
        const lead = order[0] && ids.includes(order[0]) ? order[0] : ids[0];
        const pick = radio.value;
        state.planManual = pick === "manual";
        // 前四档改的是 `trackOrder`，第五档改的是 `scheduleMode`。两个字段都得
        // 有个确定的值：从顺序执行切回别的档时不把模式拨回 rotate，引擎还按
        // 「第一条还有课的」取课，界面却在给「轮流来」打勾。
        state.modeDraft = pick === "sequential" ? "sequential" : "rotate";
        if (pick === "rotate") state.orderDraft = ids.slice();
        if (pick === "weighted")
          state.orderDraft = [lead, lead, ...ids.filter((t) => t !== lead)];
        if (pick === "single") state.orderDraft = [lead];
        if (pick === "manual") state.orderDraft = [...order];
        if (pick === "sequential")
          // 顺序执行下重复元素是没意义的噪声（引擎取「第一条还有课的」，
          // `["A","A","B"]` 与 `["A","B"]` 同解），去重之后界面才念得清楚。
          state.orderDraft = [...new Set([...order, ...ids])].filter((t) =>
            ids.includes(t)
          );
        renderPlan();
      };
    });

    $$("[data-chip-act]", root).forEach((btn) => {
      btn.onclick = () => {
        const i = +btn.dataset.chipI;
        const order = [...currentOrder()];
        const act = btn.dataset.chipAct;
        if (act === "left" && i > 0) order.splice(i - 1, 0, order.splice(i, 1)[0]);
        if (act === "right" && i < order.length - 1)
          order.splice(i + 1, 0, order.splice(i, 1)[0]);
        if (act === "dup") order.splice(i, 0, order[i]);
        if (act === "del") order.splice(i, 1);
        state.orderDraft = order;
        renderPlan();
      };
    });

    const addBtn = $("#order-add-btn", root);
    if (addBtn)
      addBtn.onclick = () => {
        state.orderDraft = [...currentOrder(), $("#order-add", root).value];
        renderPlan();
      };

    $("#order-save", root).onclick = async () => {
      try {
        // 顺序和模式一起发：它们是同一个屏幕上的同一个决定，分两次发的话中间
        // 那一瞬间存下来的是用户从没选过的组合（比如新顺序 + 旧模式）。
        await planApi("/api/settings", "PATCH", {
          trackOrder: currentOrder(),
          scheduleMode: scheduleMode(),
        });
        toast("排好了，明天开始按这个走");
      } catch (e) {
        toast(e.message);
      }
    };
    $("#order-reset", root).onclick = () => {
      state.orderDraft = null;
      state.modeDraft = null;
      state.planManual = false;
      renderPlan();
    };

    $$("[data-round-act]", root).forEach((btn) => {
      btn.onclick = async () => {
        const tid = btn.dataset.roundTrack;
        const act = btn.dataset.roundAct;
        if (act === "edit") return toggleQueueEditor(tid);
        const body =
          act === "skipOne"
            ? { skipCourses: 1 }
            : act === "skipRound"
              ? { skipRemaining: true }
              : {};
        if (act !== "skipOne") {
          const p = state.data.progress?.[tid] || {};
          const track = state.data.store.tracks?.[tid];
          const playlist = state.data.store.library?.playlists?.[track?.playlistId];
          const size = new Set(playlist?.videoIds || []).size;
          const ok = await askConfirm(
            act === "skipRound"
              ? // 只去掉**排课此刻站着的那一段**剩下的（服务端 `skippableCount`），
                // 不是整条课表剩下的。报出数字，免得用户以为后面排着的也一起去掉。
                `「${trackName(tid)}」接下来还没排出去的 ${
                  p.skippableCount || 0
                } 节课去掉？已经过去的日子不受影响。`
              : size
                ? `「${trackName(tid)}」从头再排？片单里的 ${size} 节课会接在现在的课表后面；现在这份课表会收起来，以后只能往新排的那份里加课。`
                : `「${trackName(tid)}」开一份新的空课表？现在这份课表会收起来，以后只能往新的那份里加课。`,
            act === "skipRound" ? "去掉" : "从头再排"
          );
          if (!ok) return;
        }
        try {
          await planApi(`/api/tracks/${encodeURIComponent(tid)}/rounds`, "POST", body);
          toast(
            act === "skipOne"
              ? "跳过了这一节"
              : act === "skipRound"
                ? "剩下的课去掉了"
                : "排好了，接在现在的课表后面"
          );
        } catch (e) {
          toast(e.message);
        }
      };
    });

    bindQueueEditor(root);
  }

  /**
   * 打开 / 收起某个片单的队列编辑器。
   *
   * 草稿只活在前端（`state.queueDraft`），点「保存课表」才发一次 PATCH：每动
   * 一下就发一次，会在服务端排出一串中间状态，而其中任何一个中间状态都可能正好
   * 越过只读边界。
   */
  function toggleQueueEditor(tid) {
    if (state.queueDraft && state.queueDraft.trackId === tid) {
      state.queueDraft = null;
      return renderPlan();
    }
    const track = state.data.store.tracks?.[tid];
    const rounds = track?.rounds || [];
    const open = [...rounds].reverse().find((r) => !r.done);
    if (!open) {
      return toast(`「${trackName(tid)}」的课表已经收起来了，先点「从头再排」。`);
    }
    const p = state.data.progress?.[tid] || {};
    state.queueDraft = {
      trackId: tid,
      queue: [...(open.queue || [])],
      // 只读边界由服务端算好放在 payload 里（`editableFrom` = consumed_index）。
      // 前端不自己推：推错了用户会以为能拖动一节早就练过的课，点保存才被 409 打脸。
      frozen: p.editableFrom || 0,
      dirty: false,
    };
    renderPlan();
  }

  function bindQueueEditor(root) {
    const draft = state.queueDraft;
    if (!draft || !$("#queue-save", root)) return;
    const redraw = () => {
      draft.dirty = true;
      renderPlan();
    };

    $$("[data-q-act]", root).forEach((btn) => {
      btn.onclick = () => {
        const i = +btn.dataset.qI;
        const act = btn.dataset.qAct;
        if (i < draft.frozen) return;
        if (act === "up" && i > draft.frozen)
          draft.queue.splice(i - 1, 0, draft.queue.splice(i, 1)[0]);
        if (act === "down" && i < draft.queue.length - 1)
          draft.queue.splice(i + 1, 0, draft.queue.splice(i, 1)[0]);
        if (act === "del") draft.queue.splice(i, 1);
        redraw();
      };
    });

    const fill = $("#queue-fill", root);
    if (fill)
      fill.onclick = () => {
        const pl =
          state.data.store.library?.playlists?.[
            state.data.store.tracks?.[draft.trackId]?.playlistId
          ];
        const missing = (pl?.videoIds || []).filter((v) => !draft.queue.includes(v));
        draft.queue = [...draft.queue, ...missing];
        redraw();
      };

    $("#queue-add-btn", root).onclick = () => {
      const vid = $("#queue-add", root).value;
      if (!vid) return;
      draft.queue = [...draft.queue, vid];
      redraw();
    };

    $("#queue-cancel", root).onclick = () => {
      state.queueDraft = null;
      renderPlan();
    };

    $("#queue-save", root).onclick = async () => {
      try {
        await planApi(
          `/api/tracks/${encodeURIComponent(draft.trackId)}/rounds/current`,
          "PATCH",
          { queue: draft.queue }
        );
        toast("课表存好了，只改了还没排出去的部分");
      } catch (e) {
        toast(e.message);
      }
    };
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
        // 已经过去的日子不能交换（P5-A），所以不给拖。
        const draggable = !!r && !r.settled && !isCoarsePointer();
        if (r?.missed) cls += " missed";
        if (state.swapMode && state.swapPick === ds) cls += " swap-selected";
        const tag = r ? (r.missed ? `<span class="missed-tag">错过</span>` : "") + calendarTag(r) : "";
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
      ${restoreCardHtml()}
      ${arrangeCardHtml()}
      <div class="card">
        <h2>排期列表 · ${year}-${String(month + 1).padStart(2, "0")}</h2>
        <div class="timeline">${
          list ||
          `<p class="note" style="padding:12px 0">本月暂无排期（可左右翻月，或点「本月」回到今天）</p>`
        }</div>
      </div>`;

    bindOpen($("#view-plan"));
    bindCalInteractions();
    bindRestoreCard();
    bindArrangeCard();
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
        if (isSettledDate(ds)) {
          toast("已经过去的日子不能交换");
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
        if (isSettledDate(to)) {
          toast("已经过去的日子不能交换");
          return;
        }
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
      </div>
      <div class="card"><div class="timeline">${html || "<p style='color:var(--muted)'>暂无记录</p>"}</div></div>`;
    bindOpen($("#view-log"));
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

  // 「导入为新片单」不带 id：服务端按 playlistId 找回同一条轨道，找不到才新建。
  // 「接到这个片单」要现读下拉框选了哪条。
  function trackIdOf(btn) {
    const sel = btn.dataset.trackSelect && $("#" + btn.dataset.trackSelect);
    return sel ? sel.value : btn.dataset.track;
  }

  /**
   * 「轨道」卡：新建 / 改名 / 归档 / 删除（spec §8.2 —— 这些留在片库页）。
   *
   * 「删」和「归档」是两个按钮而不是一个，因为它们是两件事：练过的轨道只能归档，
   * 硬删会让它发过课的那些天算不出内容来。哪一条能真删由服务端说了算
   * （`progress[tid].deletable`），前端只是不去显示一个注定 409 的按钮。
   */
  function tracksCardHtml() {
    const progress = state.data.progress || {};
    const tracks = Object.values(state.data.store.tracks || {});
    const rows = tracks
      .map((t) => {
        const p = progress[t.id] || {};
        // 这里的「节」是**整条课表**（各段相加）。以前旁边还挂一个「N 遍」徽章，
        // 指的是课表分了几段；P5-A3 起「遍」只表示「练了几遍」（今日页进度卡），
        // 这个徽章就删了——它不是练了几遍，摆在那里只会让人对不上。
        const badge = t.archived ? `<span class="pill rest">已归档</span>` : "";
        return `
        <div class="track" data-track-row="${escapeHtml(t.id)}">
          <div class="track-top">
            <strong>${escapeHtml(t.name || t.id)}</strong>
            <span>${badge} 共 ${p.queueLen || 0} 节 · 已排出 ${p.consumedCount || 0}</span>
          </div>
          <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:8px">
            <button class="btn ghost" type="button" data-track-rename="${escapeHtml(
              t.id
            )}">改名</button>
            <button class="btn ghost" type="button" data-track-archive="${escapeHtml(
              t.id
            )}" data-archived="${t.archived ? "1" : "0"}">${
              t.archived ? "取消归档" : "归档"
            }</button>
            ${
              p.deletable
                ? `<button class="btn danger" type="button" data-track-delete="${escapeHtml(
                    t.id
                  )}">删除</button>`
                : `<span class="note">练过的轨道只能归档</span>`
            }
          </div>
        </div>`;
      })
      .join("");

    return `
      <div class="card" style="margin-top:16px">
        <div class="card-head"><h2>轨道</h2></div>
        <p class="note">轨道就是「一条按顺序练下去的课」。导入片单会自动建一条；
          也可以先建一条空的，再用计划页的「从头再排」从片单拉课。</p>
        <div class="import-box" style="margin-bottom:12px">
          <input id="track-new" type="text" placeholder="新轨道的名字" />
          <button class="btn primary" type="button" id="track-new-btn">新建轨道</button>
        </div>
        ${rows || "<p style='color:var(--muted)'>暂无轨道</p>"}
      </div>`;
  }

  function bindTracksCard() {
    const root = $("#view-library");
    const input = $("#track-new", root);
    if (!input) return;

    $("#track-new-btn", root).onclick = async () => {
      const name = input.value.trim();
      if (!name) return toast("给它起个名字");
      try {
        await planApi("/api/tracks", "POST", { name });
        toast(`已新建「${name}」`);
      } catch (e) {
        toast(e.message);
      }
    };

    $$("[data-track-rename]", root).forEach((btn) => {
      btn.onclick = async () => {
        const tid = btn.dataset.trackRename;
        const name = prompt("轨道新名字", trackName(tid));
        if (name === null) return;
        if (!name.trim()) return toast("名字不能为空");
        try {
          await planApi(`/api/tracks/${encodeURIComponent(tid)}`, "PATCH", {
            name: name.trim(),
          });
          toast("已改名");
        } catch (e) {
          toast(e.message);
        }
      };
    });

    $$("[data-track-archive]", root).forEach((btn) => {
      btn.onclick = async () => {
        const tid = btn.dataset.trackArchive;
        const archived = btn.dataset.archived === "1";
        if (!archived) {
          const ok = await askConfirm(
            `把「${trackName(tid)}」归档？它会退出排期，已经排过去的日子一天都不会变。`,
            "归档"
          );
          if (!ok) return;
        }
        try {
          await planApi(`/api/tracks/${encodeURIComponent(tid)}`, "PATCH", {
            archived: !archived,
          });
          toast(archived ? "已取消归档" : "已归档");
        } catch (e) {
          toast(e.message);
        }
      };
    });

    $$("[data-track-delete]", root).forEach((btn) => {
      btn.onclick = async () => {
        const tid = btn.dataset.trackDelete;
        const ok = await askConfirm(
          `删除「${trackName(tid)}」？它一节课都还没排出去，所以删了不会动到任何记录。`,
          "删除"
        );
        if (!ok) return;
        try {
          await planApi(`/api/tracks/${encodeURIComponent(tid)}`, "DELETE", null);
          toast("已删除");
        } catch (e) {
          toast(e.message);
        }
      };
    });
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
    // 已有的轨道拿来当「接到现有的…」的选项。**一条都没有就整个不显示**——
    // 新用户第一次导入时，界面上只有「仅入库」和「导入为新片单」两个选择。
    const tracks = Object.values(state.data.store.tracks || {});
    const intoExisting = tracks.length
      ? `<span style="display:flex;gap:8px;align-items:center">
           <select id="import-into-track" class="btn" style="padding:8px 10px">
             ${tracks
               .map(
                 (t) =>
                   `<option value="${escapeHtml(t.id)}">${escapeHtml(t.name || t.id)}</option>`
               )
               .join("")}
           </select>
           <button class="btn" type="button" data-import="append_track"
                   data-track-select="import-into-track">接到这个片单</button>
         </span>`
      : "";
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
        <div class="top-actions" style="margin-top:14px;flex-wrap:wrap;gap:10px">
          <button class="btn" type="button" data-import="library_only">仅入库</button>
          ${intoExisting}
          <button class="btn primary" type="button" data-import="append_track">导入为新片单</button>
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
      </div>
      ${tracksCardHtml()}`;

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
              trackId: trackIdOf(btn),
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

    bindTracksCard();
  }

  function renderAccount() {
    const authInfo = state.data?.auth || state.auth;

    $("#view-account").innerHTML = `
      <div class="topbar">
        <div>
          <h1>账号</h1>
          <p>密码保护与本地备份。</p>
        </div>
      </div>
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
      <div class="card" style="margin-top:16px">
        <h2>本地备份</h2>
        <p style="color:var(--muted);font-size:13px">下载完整 <code>store.json</code>（换设备或灾备）。</p>
        <div class="top-actions" style="margin-top:12px">
          <button class="btn" type="button" id="dl-store">下载 store.json</button>
        </div>
      </div>`;

    $("#logout-btn")?.addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST", body: "{}" });
      state.data = null;
      showLogin(true);
      toast("已退出");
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
