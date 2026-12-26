/* ForgeBoard frontend */
(() => {
  const I18N = () => window.DailyFitI18n;
  const t = (key, vars, fallback) => {
    const api = I18N();
    return api ? api.t(key, vars, fallback) : (fallback ?? key);
  };
  const currentLang = () => (I18N() ? I18N().lang() : "zh");
  const isEn = () => currentLang() === "en";
  const fmtShortDate = (d) => (I18N() ? I18N().formatShortDate(d) : d);
  const fmtMonthYear = (y, m) => (I18N() ? I18N().formatMonthYear(y, m) : `${y}年 ${m + 1}月`);
  const fmtMonthLong = (ym) => (I18N() ? I18N().formatMonthLong(ym) : ym);
  const fmtWeekday = (d) => (I18N() ? I18N().formatWeekday(d) : "");
  const fmtKeyword = (k) => (I18N()?.translateKeyword ? I18N().translateKeyword(k) : String(k || ""));
  const fmtRestReason = (r) => (I18N()?.translateRestReason ? I18N().translateRestReason(r) : (r || t("common.rest")));
  const fmtHeroDate = (dateStr, fallbackLabel) => {
    if (isEn() && dateStr && dateStr.length >= 10) {
      const wd = fmtWeekday(dateStr);
      return wd ? `${fmtShortDate(dateStr)} (${wd})` : fmtShortDate(dateStr);
    }
    return fallbackLabel || dateStr || "";
  };

  const VIEWS = ["today", "plan", "log", "review", "library", "account", "analytics"];
  const canViewStats = () => state.auth.isOwner && state.auth.authenticated && !state.demoMode;
  const state = {
    data: null,
    view: "today",
    logMonth: null,
    logStatus: "all",
    drawerDate: null,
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
     * 片单排列的草稿（P4-C 起，P6 起元素是片单 id）。null = 没在改，跟着服务端走。
     * 每点一下 ← → ＋ ✕ 只改这个数组，「保存」才发一次 PATCH ——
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
     * 片库里哪几张「这一遍练哪几节」的清单是展开着的（P6-B）。
     * 每改一次勾选都会重新渲染整页，不记着它，用户每点一下清单就自己合上。
     */
    openPicks: [],
    /**
     * 片库里哪几张卡把改名输入框叫出来了（P6-B）。改名是想用的时候才找的东西，
     * 平时不占位置；同 `openPicks`，每次写入都会重渲染，不记着它就自己合上了。
     */
    openRename: [],
    /**
     * 手动排序的草稿（P7-A，spec §3.3）：`{片单 id: [课 id, …]}`。
     * 同 `orderDraft` 的理由：每点一下 ↑↓ 只改这个数组，「保存顺序」才发一次
     * PATCH——每次点击都发一次会在服务端排成一串中间状态，而且每次都要整页重渲染。
     */
    orderDrafts: {},
    /**
     * 同步的「这次会改什么」（P7-A，spec §6.1）：`{片单 id: 计划}`。
     * 点「同步」先拿一份 dry-run 的计划放这里、画成一句人话给用户看；
     * 用户点头之后才发真的那一次。**不给用户看清楚就不许删数据。**
     */
    syncPlans: {},
    /** 排课页的「怎么轮着来」这一步是不是展开着 —— `null` = 还没决定，看 `rotationHintDue()`。 */
    rotationOpen: null,
    /** Review page duration unit: "min" (default) or "h". */
    reviewUnit: "min",
    enrichingDurations: false,
    reviewRangeStart: "",
    reviewRangeEnd: "",
    demoMode: false,
    starters: null,
    bodyMetrics: null,
    coachReview: null,
    warmupCache: {},
    mcpUrl: null,
    mcpGrants: null,
    webhooks: null,
    apiTokens: null,
    lastSecretBanner: null,
  };

  const DEFAULT_MODULES = {
    muscles: true,
    heatmap: true,
    shareCard: true,
    timer: true,
    bodyWeight: false,
    rpe: false,
    warmup: true,
    aiCoach: false,
  };

  const MODULE_META = [
    { key: "muscles", get label() { return t("mod.muscles.label"); }, get desc() { return t("mod.muscles.desc"); } },
    { key: "heatmap", get label() { return t("mod.heatmap.label"); }, get desc() { return t("mod.heatmap.desc"); } },
    { key: "shareCard", get label() { return t("mod.shareCard.label"); }, get desc() { return t("mod.shareCard.desc"); } },
    { key: "timer", get label() { return t("mod.timer.label"); }, get desc() { return t("mod.timer.desc"); } },
    { key: "rpe", get label() { return t("mod.rpe.label"); }, get desc() { return t("mod.rpe.desc"); } },
    { key: "bodyWeight", get label() { return t("mod.bodyWeight.label"); }, get desc() { return t("mod.bodyWeight.desc"); } },
    { key: "warmup", get label() { return t("mod.warmup.label"); }, get desc() { return t("mod.warmup.desc"); } },
    { key: "aiCoach", get label() { return t("mod.aiCoach.label"); }, get desc() { return t("mod.aiCoach.desc"); } },
  ];

  function rpeLabel(n) {
    return t(`rpe.${n}`, null, "");
  }

  function modules() {
    const raw = state.data?.store?.settings?.modules;
    return { ...DEFAULT_MODULES, ...(raw && typeof raw === "object" ? raw : {}) };
  }

  function rpePickerHtml(dateStr, currentRpe) {
    if (!modules().rpe) return "";
    const cur = Number(currentRpe) || 0;
    return `<div class="rpe-row" role="group" aria-label="${escapeHtml(t("rpe.aria"))}">
      <span style="font-size:12px;color:var(--faint)">${escapeHtml(t("rpe.label"))}</span>
      ${[1, 2, 3, 4, 5]
        .map(
          (n) => `<button class="btn ghost rpe-btn${cur === n ? " on" : ""}" type="button" data-rpe-date="${escapeHtml(dateStr)}" data-rpe-val="${n}" aria-pressed="${cur === n}" title="${escapeHtml(rpeLabel(n))}">${n}</button>`
        )
        .join("")}
      ${cur ? `<span style="font-size:12px;color:var(--muted)">${escapeHtml(rpeLabel(cur))}</span>` : ""}
    </div>`;
  }

  function bindRpeButtons(root) {
    if (!root) return;
    $$("[data-rpe-date]", root).forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const ds = btn.dataset.rpeDate;
        const val = Number(btn.dataset.rpeVal);
        const cur = Number(state.data?.store?.days?.[ds]?.rpe) || 0;
        const next = cur === val ? null : val;
        try {
          await patchDay(ds, { rpe: next });
          toast(next ? t("rpe.saved", { n: next }) : t("rpe.cleared"));
        } catch (err) {
          toast(err.message);
        }
      });
    });
  }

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
      toggle.textContent = state.swapMode ? t("swap.btnOn") : t("swap.btn");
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
        hint.textContent = t("swap.hintPicked", { date: shortMd(state.swapPick) });
      } else {
        hint.hidden = false;
        hint.textContent = t("swap.hintEmpty");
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
    toast(t("swap.enterToast"));
  }

  function setSwapPick(dateStr) {
    state.swapPick = dateStr;
    updateSwapUi();
  }

  /**
   * 放下 / 点完第二天之后问一句：「和这天交换」还是「插到这天」（P9 spec §6 第 1 条）。
   * 电脑上拖动和手机上的「交换」模式走的都是这一个，所以两边是同一种操作。
   * resolve `"swap"` / `"insert"`，取消（点外面、Esc、「取消」）是 `null`。
   */
  function askMove(from, to) {
    return new Promise((resolve) => {
      const existing = $("#confirm-gate");
      if (existing) existing.remove();
      const previousFocus = document.activeElement;
      const wrap = document.createElement("div");
      wrap.id = "confirm-gate";
      wrap.className = "confirm-gate";
      wrap.innerHTML = `
        <div class="confirm-card" role="dialog" aria-modal="true" aria-labelledby="move-dialog-title">
          <p id="move-dialog-title">${escapeHtml(`${shortDateCn(from)} → ${shortDateCn(to)}`)}</p>
          <div class="action-list">
            ${actionRow(
              `<button class="btn primary" type="button" data-move="swap">${escapeHtml(t("move.swapBtn"))}</button>`,
              t("move.swapHint")
            )}
            ${actionRow(
              `<button class="btn" type="button" data-move="insert">${escapeHtml(t("move.insertBtn"))}</button>`,
              insertHint(from, to)
            )}
          </div>
          <div class="confirm-actions" style="margin-top:12px">
            <button class="btn" type="button" data-move="cancel">${escapeHtml(t("common.cancel"))}</button>
          </div>
        </div>`;
      document.body.appendChild(wrap);
      const backgrounds = [...document.body.children]
        .filter((background) => background !== wrap)
        .map((background) => ({ background, wasInert: background.inert }));
      backgrounds.forEach(({ background }) => {
        background.inert = true;
      });
      const finish = (how) => {
        wrap.remove();
        backgrounds.forEach(({ background, wasInert }) => {
          background.inert = wasInert;
        });
        if (previousFocus?.isConnected) previousFocus.focus();
        resolve(how);
      };
      // 点遮罩取消，但只认在遮罩上按下去的那一下：放下（drop）之后浏览器要是补发一次
      // click，它没有对应的按下，不能把刚弹出来的选择关掉。
      let pressedOnWrap = false;
      wrap.addEventListener("pointerdown", (e) => {
        pressedOnWrap = e.target === wrap;
      });
      wrap.addEventListener("click", (e) => {
        if (e.target === wrap && pressedOnWrap) finish(null);
      });
      wrap.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          finish(null);
        } else if (e.key === "Tab") {
          const focusable = $$("button:not([disabled])", wrap);
          const first = focusable[0];
          const last = focusable[focusable.length - 1];
          if (!first) {
            e.preventDefault();
          } else if (
            e.shiftKey &&
            (document.activeElement === first || !wrap.contains(document.activeElement))
          ) {
            e.preventDefault();
            last.focus();
          } else if (
            !e.shiftKey &&
            (document.activeElement === last || !wrap.contains(document.activeElement))
          ) {
            e.preventDefault();
            first.focus();
          }
        }
      });
      $$("[data-move]", wrap).forEach((btn) => {
        btn.onclick = () => finish(btn.dataset.move === "cancel" ? null : btn.dataset.move);
      });
      wrap.querySelector('[data-move="swap"]').focus();
    });
  }

  /**
   * 「插到这天」点下去的结果（P9 spec §3.2）：from 的课到 to，中间那一段各让一天。
   * 只写结果，不写原理（P6 spec §4.5）。
   */
  function insertHint(from, to) {
    const f = shortDateCn(from);
    const toLabel = shortDateCn(to);
    if (shiftDateStr(from, -1) === to || shiftDateStr(from, 1) === to)
      return t("move.insertAdj", { from: f, to: toLabel });
    return from > to
      ? t("move.insertBack", { from: f, to: toLabel, end: shortDateCn(shiftDateStr(from, -1)) })
      : t("move.insertForward", { from: f, to: toLabel, start: shortDateCn(shiftDateStr(from, 1)) });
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
    const method = String(opts.method || "GET").toUpperCase();
    if (state.demoMode && method !== "GET" && method !== "HEAD") {
      throw new Error(t("demo.readOnlyError"));
    }
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && data.authRequired) {
      window.DailyFitStats.clear();
      $("#stats-nav").hidden = true;
      if (state.view === "analytics") showView("today");
      state.auth = { ...state.auth, authRequired: true, authenticated: false, identities: [], username: null };
      renderCredentials(state.auth);
      showLogin(true);
      throw new Error(data.error || t("login.notLoggedIn"));
    }
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  function showLogin(show) {
    // A session can expire while a day drawer is open. Release its inert background
    // before showing the login gate so its controls can receive focus.
    const gate = $("#login-gate");
    const wasHidden = !gate.classList.contains("show");
    if (show) {
      resetLibraryDraft();
      $("#view-library").replaceChildren();
      $("#confirm-gate")?.querySelector('[data-move="cancel"]')?.click();
      closeDrawer();
      gate.inert = false;
    }
    gate.classList.toggle("show", !!show);
    $("#app").style.visibility = show ? "hidden" : "visible";
    if (show && wasHidden) $("#login-title").focus();
  }

  /**
   * 第三方登录按钮，**照服务端下发的 providers 渲染**。
   *
   * 不在前端写死「Google」：服务端没配 `GOOGLE_OAUTH_CLIENT_ID` /
   * `GOOGLE_OAUTH_CLIENT_SECRET` 时 providers 是空数组，那条路由也是 404 ——
   * 写死的按钮会把用户送进一个必然 404 的页面，还看起来像功能坏了。
   * href 用普通链接（整页跳转），OAuth 授权跳转不能走 fetch。
   */
  const IDENTITY_LABELS = {
    get password() { return t("id.password"); },
    get google() { return t("id.google"); },
    get github() { return t("id.github"); },
    get wechat() { return t("id.wechat"); },
    get xiaohongshu() { return t("id.xiaohongshu"); },
    get phone() { return t("id.phone"); },
  };

  let _xhsPollTimer = null;
  let _loginSmsTimer = null;

  function stopXhsPoll() {
    if (_xhsPollTimer) {
      clearTimeout(_xhsPollTimer);
      _xhsPollTimer = null;
    }
  }

  function stopLoginSmsTimer() {
    if (_loginSmsTimer) {
      clearInterval(_loginSmsTimer);
      _loginSmsTimer = null;
    }
  }

  function hasQuickAuth(info) {
    const en = isEn();
    return !!(
      (Array.isArray(info?.providers) && info.providers.length) ||
      (!en && (info?.smsEnabled || info?.xhsEnabled))
    );
  }

  function bindProgressiveSmsLogin(slot, onSuccess) {
    if (!slot) return;
    let savedPhone = "";
    let savedMask = "";
    let challengeId = "";

    function renderStep1(prefill = "") {
      stopLoginSmsTimer();
      slot.innerHTML = `<form class="login-sms" data-sms-step="1">
        <div class="field">
          <label for="login-sms-phone">${escapeHtml(t("login.smsPhoneLabel"))}</label>
          <input id="login-sms-phone" data-sms-phone type="tel" inputmode="tel"
                 value="${escapeHtml(prefill)}" placeholder="${escapeHtml(t("login.smsPhonePh"))}" autocomplete="tel" required />
        </div>
        <button class="btn primary login-submit" type="submit" data-sms-next>${escapeHtml(t("common.continue"))}</button>
        <p class="login-feedback" data-sms-msg role="alert"></p>
      </form>`;
      const form = $('[data-sms-step="1"]', slot);
      const phoneInput = $("[data-sms-phone]", form);
      const nextBtn = $("[data-sms-next]", form);
      const msgEl = $("[data-sms-msg]", form);
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const phone = phoneInput.value.trim();
        if (!phone) return phoneInput.focus();
        nextBtn.disabled = true;
        nextBtn.textContent = t("login.smsSending");
        msgEl.textContent = "";
        try {
          const res = await api("/api/auth/sms/send", {
            method: "POST",
            body: JSON.stringify({ phone, purpose: "login" }),
          });
          if (!form.isConnected) return;
          savedPhone = phone;
          savedMask = res.phoneMask || phone;
          challengeId = res.challengeId;
          renderStep2(res.cooldownSec || 60);
        } catch (err) {
          nextBtn.disabled = false;
          nextBtn.textContent = t("common.continue");
          msgEl.style.color = "var(--ember-text)";
          msgEl.textContent = err.message || t("login.smsSendFailed");
        }
      };
    }

    function startCooldown(btn, seconds) {
      stopLoginSmsTimer();
      let left = Number(seconds) || 60;
      btn.disabled = true;
      btn.textContent = t("login.smsResendAfter", { n: left });
      _loginSmsTimer = setInterval(() => {
        left -= 1;
        if (left <= 0) {
          stopLoginSmsTimer();
          btn.disabled = $("[data-sms-submit]", slot).disabled;
          btn.textContent = t("login.smsResend");
        } else {
          btn.textContent = t("login.smsResendAfter", { n: left });
        }
      }, 1000);
    }

    function renderStep2(cooldownSec) {
      slot.innerHTML = `<form class="login-sms" data-sms-step="2">
        <div class="sms-step-head">
          <p class="auth-note">${escapeHtml(t("login.smsSentTo"))} <b>${escapeHtml(savedMask)}</b></p>
          <button class="linkish" type="button" data-sms-edit>${escapeHtml(t("login.smsEditPhone"))}</button>
        </div>
        <div class="field">
          <label for="login-sms-code">${escapeHtml(t("login.smsCodeLabel"))}</label>
          <div class="login-phone-row">
            <input id="login-sms-code" data-sms-code type="text" inputmode="numeric" maxlength="8"
                   placeholder="${escapeHtml(t("login.smsCodePh"))}" autocomplete="one-time-code" required />
            <button class="btn ghost" type="button" data-sms-resend disabled></button>
          </div>
        </div>
        <button class="btn primary login-submit" type="submit" data-sms-submit>${escapeHtml(t("login.smsVerifyBtn"))}</button>
        <p class="login-feedback" data-sms-msg role="alert"></p>
      </form>`;
      const form = $('[data-sms-step="2"]', slot);
      const codeInput = $("[data-sms-code]", form);
      const resendBtn = $("[data-sms-resend]", form);
      const submitBtn = $("[data-sms-submit]", form);
      const msgEl = $("[data-sms-msg]", form);
      startCooldown(resendBtn, cooldownSec);
      codeInput.focus();

      $("[data-sms-edit]", form).onclick = () => {
        renderStep1(savedPhone);
        $("#login-sms-phone", slot)?.focus();
      };

      resendBtn.onclick = async () => {
        resendBtn.disabled = true;
        codeInput.disabled = submitBtn.disabled = true;
        msgEl.textContent = "";
        try {
          const res = await api("/api/auth/sms/send", {
            method: "POST",
            body: JSON.stringify({ phone: savedPhone, purpose: "login" }),
          });
          if (!form.isConnected) return;
          challengeId = res.challengeId;
          codeInput.value = "";
          msgEl.style.color = "var(--ok)";
          msgEl.textContent = t("login.smsResent");
          startCooldown(resendBtn, res.cooldownSec || 60);
        } catch (err) {
          resendBtn.disabled = false;
          msgEl.style.color = "var(--ember-text)";
          msgEl.textContent = err.message || t("login.smsSendFailed");
        } finally {
          codeInput.disabled = submitBtn.disabled = false;
          if (form.isConnected) codeInput.focus();
        }
      };

      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const code = codeInput.value.trim();
        if (submitBtn.disabled) return;
        if (!code) return codeInput.focus();
        submitBtn.disabled = true;
        resendBtn.disabled = true;
        msgEl.textContent = "";
        try {
          const res = await api("/api/auth/sms/verify", {
            method: "POST",
            body: JSON.stringify({ challengeId, phone: savedPhone, code, purpose: "login" }),
          });
          stopLoginSmsTimer();
          await onSuccess(res);
        } catch (err) {
          msgEl.style.color = "var(--ember-text)";
          msgEl.textContent = err.message || t("login.smsVerifyFailed");
        } finally {
          submitBtn.disabled = false;
          if (!_loginSmsTimer) resendBtn.disabled = false;
        }
      };
    }

    renderStep1();
  }

  async function startXhsQrFlow(panel, purpose, onSuccess) {
    stopXhsPoll();
    panel.hidden = false;
    panel.innerHTML = `<p class="hint" style="margin:6px 0">${escapeHtml(t("login.xhsGenerating"))}</p>`;
    try {
      const data = await api("/api/auth/oauth/xiaohongshu/start", {
        method: "POST",
        body: JSON.stringify({ purpose }),
      });
      const qr = escapeHtml(data.qrUrl || "");
      const codeNote = data.userCode ? `${escapeHtml(t("login.xhsCodeNote"))}<b>${escapeHtml(data.userCode)}</b>` : "";
      panel.innerHTML = `<div class="note" style="margin:8px 0">
        <p style="margin:0 0 6px">${escapeHtml(t("login.xhsScanPrompt"))}${codeNote}:</p>
        <p style="margin:0 0 8px;word-break:break-all"><a style="color:var(--acid)" href="${qr}" target="_blank" rel="noopener">${qr}</a></p>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <span id="xhs-poll-status" style="color:var(--muted);font-size:12px">${escapeHtml(t("login.xhsWaiting"))}</span>
          <button class="linkish" type="button" id="xhs-poll-cancel">${escapeHtml(t("common.cancel"))}</button>
        </div>
      </div>`;
      $("#xhs-poll-cancel", panel).onclick = () => {
        stopXhsPoll();
        panel.hidden = true;
        panel.innerHTML = "";
      };
      const poll = async () => {
        try {
          const res = await api(`/api/auth/oauth/xiaohongshu/poll?pollId=${encodeURIComponent(data.pollId)}`);
          const st = $("#xhs-poll-status", panel);
          if (res.state === "authorized") {
            stopXhsPoll();
            panel.hidden = true;
            panel.innerHTML = "";
            await onSuccess(res);
            return;
          }
          if (res.state === "expired" || res.state === "denied") {
            stopXhsPoll();
            if (st) st.textContent = res.state === "denied" ? t("login.xhsDenied") : t("login.xhsExpired");
            return;
          }
          _xhsPollTimer = setTimeout(poll, Math.max(2000, (res.intervalSec || 3) * 1000));
        } catch (err) {
          stopXhsPoll();
          const st = $("#xhs-poll-status", panel);
          if (st) st.textContent = err.message || t("login.xhsPollFailed");
        }
      };
      _xhsPollTimer = setTimeout(poll, Math.max(2000, (data.intervalSec || 3) * 1000));
    } catch (err) {
      panel.innerHTML = `<p role="alert" style="color:var(--ember-text);font-size:13px;margin:6px 0">${escapeHtml(err.message)}</p>`;
    }
  }

  function bindSmsWidget(root, purpose, onSuccess) {
    const form = $("[data-sms-form]", root);
    if (!form) return;
    const phoneInput = $("[data-sms-phone]", form);
    const codeInput = $("[data-sms-code]", form);
    const sendBtn = $("[data-sms-send]", form);
    const submitBtn = $("[data-sms-submit]", form);
    const msgEl = $("[data-sms-msg]", form);
    let challengeId = "";
    let timer = null;

    sendBtn.onclick = async () => {
      const phone = phoneInput.value.trim();
      if (!phone) return phoneInput.focus();
      sendBtn.disabled = true;
      msgEl.textContent = "";
      try {
        const res = await api("/api/auth/sms/send", {
          method: "POST",
          body: JSON.stringify({ phone, purpose }),
        });
        challengeId = res.challengeId;
        msgEl.style.color = "var(--ok)";
        msgEl.textContent = t("login.smsSentToPlain", { mask: res.phoneMask || t("login.smsPhoneLabel") });
        codeInput.focus();
        let left = res.cooldownSec || 60;
        sendBtn.textContent = t("login.smsResendAfter", { n: left });
        clearInterval(timer);
        timer = setInterval(() => {
          left -= 1;
          if (left <= 0) {
            clearInterval(timer);
            sendBtn.disabled = false;
            sendBtn.textContent = t("acc.getCode");
          } else {
            sendBtn.textContent = t("login.smsResendAfter", { n: left });
          }
        }, 1000);
      } catch (err) {
        sendBtn.disabled = false;
        msgEl.style.color = "var(--ember-text)";
        msgEl.textContent = err.message || t("login.smsSendFailedShort");
      }
    };

    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const phone = phoneInput.value.trim();
      const code = codeInput.value.trim();
      if (!challengeId) {
        msgEl.style.color = "var(--ember-text)";
        msgEl.textContent = t("login.smsNeedCode");
        return;
      }
      if (!code) return codeInput.focus();
      submitBtn.disabled = true;
      msgEl.textContent = "";
      try {
        const res = await api("/api/auth/sms/verify", {
          method: "POST",
          body: JSON.stringify({ challengeId, phone, code, purpose }),
        });
        clearInterval(timer);
        await onSuccess(res);
      } catch (err) {
        msgEl.style.color = "var(--ember-text)";
        msgEl.textContent = err.message || t("login.smsVerifyFailed");
      } finally {
        submitBtn.disabled = false;
      }
    };
  }

  const authPost = (path, body = {}) => api("/api/auth/" + path, {
    method: "POST", body: JSON.stringify(body),
  });

  function nameField(name = "", check = true, optional = false) {
    return `<div class="field">
      <label for="account-name">${escapeHtml(t("acc.usernameLabel"))}</label>
      <input id="account-name" name="username" ${optional ? "" : "required"} autocomplete="username" autocapitalize="none"
        spellcheck="false" value="${escapeHtml(name)}" placeholder="${escapeHtml(optional ? t("acc.usernamePhOpt") : check ? t("acc.usernamePhCheck") : t("acc.usernamePh"))}">
      ${check ? `<p class="auth-note">${escapeHtml(t("acc.usernameRules"))}</p>
        <p data-check class="login-feedback" aria-live="polite"></p>` : ""}
    </div>`;
  }

  function secretField(key, label, current = false) {
    return `<div class="field">
      <label for="secret-${key}">${label}</label>
      <div class="secret-row">
        <input id="secret-${key}" type="password" name="${key}" required
          autocomplete="${current ? "current-password" : "new-password"}" placeholder="${escapeHtml(current ? t("acc.pwPhCurrent", { label }) : key === "confirm" ? t("acc.pwPhConfirm") : t("acc.pwPhNew"))}">
        <button type="button" aria-label="${escapeHtml(t("common.show") + " " + label)}" data-reveal="${escapeHtml(label)}">${escapeHtml(t("common.show"))}</button>
      </div>
    </div>`;
  }

  function newSecrets(label = t("acc.newPw")) {
    return secretField("password", label) + secretField("confirm", t("acc.confirmPw"));
  }

  function accountForm(fields, button) {
    return `<form class="account-form">${fields}
      <button class="btn primary login-submit" type="submit">${button}</button>
      <p role="alert" class="login-feedback" data-error></p>
    </form>`;
  }

  function wireForm(root, submit) {
    const form = $(".account-form", root);
    const input = form.elements.username;
    const hint = $("[data-check]", form);
    if (hint) {
      input.oninput = () => { hint.textContent = ""; };
      input.onblur = async () => {
        const username = input.value.trim();
        if (!username) return;
        try {
          const data = await authPost("password/check-username", {username});
          if (username !== input.value.trim()) return;
          hint.classList.toggle("available", data.available);
          hint.textContent = data.available ? t("acc.usernameAvail") : t("acc.usernameTaken");
        } catch (err) {
          if (username !== input.value.trim()) return;
          hint.classList.remove("available");
          hint.textContent = err.message;
        }
      };
    }
    $$("[data-reveal]", form).forEach(button => {
      button.onclick = () => {
        const pw = button.previousElementSibling;
        const reveal = pw.type === "password";
        pw.type = reveal ? "text" : "password";
        button.textContent = reveal ? t("common.hide") : t("common.show");
        button.setAttribute("aria-label", button.textContent + button.dataset.reveal);
      };
    });
    form.onsubmit = async event => {
      event.preventDefault();
      const button = $("[type=submit]", form);
      if (button.disabled) return;
      const feedback = $("[data-error]", form);
      feedback.textContent = "";
      const data = Object.fromEntries(new FormData(form));
      if ("confirm" in data) {
        if (data.password !== data.confirm) {
          feedback.textContent = t("acc.pwMismatch");
          return;
        }
        delete data.confirm;
      }
      button.disabled = true;
      try {
        await submit(data);
      } catch (e) {
        feedback.textContent = e.message;
      } finally {
        button.disabled = false;
      }
    };
  }

  function renderProfileIcon(info) {
    const icon = $('#nav [data-view="account"] .ico');
    icon.innerHTML = info.username && info.authenticated
      ? avatarImage(info)
      : '<svg viewBox="0 0 24 24"><path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z"/></svg>';
  }

  function renderCredentials(info, mode = "primary") {
    renderProfileIcon(info);
    const root = $("#credential-panel");
    const title = $("#login-title");
    const intro = $("#login-intro");
    const demoEntry = $("#demo-entry");
    const footer = $("#login-footer");
    const ownerLogin = $("#owner-login");
    const pending = info.pendingProvider;
    const open = info.registrationMode === "open";
    const quick = hasQuickAuth(info);
    const pwEnabled = !!info.passwordEnabled;
    root.replaceChildren();

    if (info.authenticated) {
      stopXhsPoll();
      stopLoginSmsTimer();
      renderLoginProviders(info, false);
      return;
    }

    if (pending) {
      stopXhsPoll();
      stopLoginSmsTimer();
      title.textContent = t("login.titleCreate");
      title.classList.remove("visually-hidden-auth");
      if (intro) intro.hidden = true;
      if (demoEntry) demoEntry.hidden = true;
      if (footer) footer.hidden = true;
      if (ownerLogin) ownerLogin.hidden = true;
      renderLoginProviders(info, false);
      root.innerHTML = `<p class="auth-note">${escapeHtml(t("login.pendingNote", { provider: IDENTITY_LABELS[pending] || pending }))}</p>
        ${open ? accountForm(nameField("", true, true), t("login.createAndLogin")) : `<p>${escapeHtml(t("login.regClosed"))}</p>`}
        <button type="button" class="btn ghost login-submit" id="cancel-signup">${escapeHtml(t("login.cancelSignup"))}</button>`;
      if (open) wireForm(root, async data => {
        await authPost("signup/confirm", data);
        location.replace("/");
      });
      $("#cancel-signup").onclick = async () => {
        try { await authPost("signup/cancel"); location.replace("/"); }
        catch (err) { $("#cancel-signup").textContent = err.message; }
      };
      return;
    }

    if (demoEntry) demoEntry.hidden = false;
    if (footer) footer.hidden = false;
    if (ownerLogin) ownerLogin.hidden = !info.ownerLoginEnabled;

    const en = isEn();
    const effectiveMode = mode === "primary" && !quick && pwEnabled ? "password-login" : mode;

    const mountPasswordBlock = (register, { showBack = false, showDivider = false } = {}) => {
      const switchHtml = open
        ? `<div class="auth-switch" role="group" aria-label="${escapeHtml(t("login.title"))}">
            <button type="button" data-auth-tab="password-login" aria-pressed="${!register}">${escapeHtml(t("login.tabSignIn"))}</button>
            <button type="button" data-auth-tab="password-register" aria-pressed="${register}">${escapeHtml(t("login.tabSignUp"))}</button>
          </div>`
        : "";
      root.innerHTML = `${showDivider ? `<div class="auth-divider">${escapeHtml(t("login.orUsername"))}</div>` : ""}
        ${showBack ? `<button class="linkish auth-back" type="button" id="back-to-primary">${escapeHtml(t("login.backToPrimary"))}</button>` : ""}
        ${switchHtml}
        ${accountForm(nameField("", register) + (register ? newSecrets(t("id.password")) : secretField("password", t("id.password"), true)),
                       register ? t("login.registerAndLogin") : t("login.signIn"))}
        ${register ? "" : `<div class="auth-links">
          <span></span>
          <button class="linkish" type="button" id="forgot-password">${escapeHtml(t("login.forgotPassword"))}</button>
        </div>`}
        <p class="auth-note" id="recover-help" hidden>${escapeHtml(t("login.recoverHelp"))}</p>`;
      $("#back-to-primary", root)?.addEventListener("click", () => {
        renderCredentials(info, "primary");
        $("#login-title")?.focus();
      });
      $$("[data-auth-tab]", root).forEach((btn) => {
        btn.addEventListener("click", () => {
          const target = btn.dataset.authTab;
          if ((target === "password-register") === register) return;
          renderCredentials(info, target);
          $(".account-form input", root)?.focus();
        });
      });
      $("#forgot-password", root)?.addEventListener("click", () => {
        const p = $("#recover-help", root);
        p.hidden = !p.hidden;
      });
      wireForm(root, async data => {
        await authPost(register ? "password/register" : "password/login", data);
        if (register) {
          await checkAuthAndLoad();
          toast(t("login.regSuccessToast"), 6500);
        } else location.replace("/");
      });
    };

    // English UI: unified card with Google/GitHub on top and inline Sign in / Sign up tabs below
    if (en) {
      const register = effectiveMode === "password-register" && open;
      title.textContent = open ? t("login.title") : t("login.titleSignIn");
      title.classList.remove("visually-hidden-auth");
      if (intro) intro.hidden = true;
      renderLoginProviders(info, true);
      if (pwEnabled) {
        mountPasswordBlock(register, { showBack: false, showDivider: quick });
      }
      return;
    }

    if (effectiveMode === "primary") {
      title.textContent = open ? t("login.title") : t("login.titleSignIn");
      title.classList.remove("visually-hidden-auth");
      if (intro) {
        intro.hidden = !open;
        intro.textContent = pwEnabled ? t("login.introConfirm") : t("login.introAuto");
      }
      renderLoginProviders(info, true);
      if (pwEnabled) {
        root.innerHTML = `<div class="auth-secondary-entry">
          <button class="linkish" type="button" id="use-password-login">${escapeHtml(t("login.usePassword"))}</button>
          ${open ? `<span class="auth-secondary-sep" aria-hidden="true">·</span>
          <button class="linkish linkish-primary" type="button" id="use-password-register">${escapeHtml(t("login.usePasswordRegister"))}</button>` : ""}
        </div>`;
        $("#use-password-login", root).onclick = () => {
          renderCredentials(info, "password-login");
          $(".account-form input", root)?.focus();
        };
        $("#use-password-register", root)?.addEventListener("click", () => {
          renderCredentials(info, "password-register");
          $(".account-form input", root)?.focus();
        });
      }
      return;
    }

    if (!pwEnabled) {
      renderLoginProviders(info, true);
      return;
    }

    const register = effectiveMode === "password-register" && open;
    title.textContent = register ? t("login.titlePwRegister") : t("login.titlePwLogin");
    title.classList.remove("visually-hidden-auth");
    if (intro) intro.hidden = true;
    renderLoginProviders(info, false);
    mountPasswordBlock(register, { showBack: quick, showDivider: false });
  }

  function avatarImage(info) {
    return `<img class="profile-avatar" src="${avatarSource(info)}" alt="${escapeHtml(info.avatar ? t("acc.avatarAlt") : t("acc.avatarDefaultAlt"))}">`;
  }

  function avatarSource(info) {
    if (info.avatar) return `data:image/jpeg;base64,${info.avatar}`;
    // 每种配色搭配不同的运动轨迹。杠铃沿用侧栏的矢量标志。
    const designs = [
      ["#d6f34a", "#1b2513", -23, '<path d="M6 14h4m-3-3h5M20 23h5m-3-3h4"/>'],
      ["#13231c", "#83f4c2", 0, '<path d="M8 9Q16 1 24 9M8 23q8 8 16 0"/>'],
      ["#ffd3b9", "#892d23", 21, '<path d="M16 4v3m5-2-1 3m-9-3 1 3M10 24l2-1m-3 4 4-2"/>'],
      ["#cce3ff", "#203c8c", -34, '<ellipse cx="16" cy="16" rx="13" ry="8" transform="rotate(29 16 16)"/>'],
      ["#3a225c", "#f2d8ff", 0, '<path d="M16 3v6m-3-3h6M10 6v2m12-2v2M13 25h6M15 28h2"/>'],
      ["#ffca49", "#392913", -15, '<path d="M5 12l3-4 1 2 4-5m6 22 4-5 1 2 3-4"/>'],
    ];
    const [bg, ink, angle, marks] = designs[info.avatarStyle] || designs[0];
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 32 32" color="${ink}">
      <circle cx="16" cy="16" r="16" fill="${bg}"/>
      <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" opacity=".7">${marks}</g>
      <g fill="currentColor" transform="rotate(${angle} 16 16)">${$("#dailyfit-bar").innerHTML}</g>
    </svg>`;
    return `data:image/svg+xml,${encodeURIComponent(svg)}`;
  }

  function wireAvatar(root, refreshAccount) {
    const file = $("#avatar-file", root);
    const preview = $("#avatar-preview", root);
    const reset = $("#avatar-reset", root);
    const pick = $("#avatar-pick", root);
    const error = $("#avatar-error", root);
    const idleLabel = pick.textContent;
    let uploading = false;
    function setBusy(busy) {
      uploading = busy;
      file.disabled = pick.disabled = busy;
      if (reset) reset.disabled = busy;
      pick.textContent = busy ? t("acc.avatarSaving") : idleLabel;
    }
    function clear() {
      file.value = "";
      preview.replaceChildren();
      preview.hidden = true;
      $("#avatar-current", root).hidden = false;
      if (reset) reset.hidden = false;
      error.textContent = "";
    }
    pick.onclick = () => { if (!uploading) file.click(); };
    file.onchange = () => {
      if (uploading) return;
      const picture = file.files[0];
      if (!picture) return;
      error.textContent = "";
      if (picture.size > 5 * 1024 * 1024 || !["image/png","image/jpeg","image/webp"].includes(picture.type)) {
        clear();
        error.textContent = t("acc.avatarInvalid");
        return;
      }
      const img = new Image();
      img.alt = t("acc.avatarPreviewAlt");
      img.className = "profile-avatar";
      const url = URL.createObjectURL(picture);
      img.onload = img.onerror = () => {
        URL.revokeObjectURL(url);
        if (file.files[0] !== picture || uploading) return;
        if (!img.naturalWidth) {
          clear();
          error.textContent = t("acc.avatarUnreadable");
          return;
        }
        preview.replaceChildren(img);
        $("#avatar-current", root).hidden = true;
        preview.hidden = false;
        if (reset) reset.hidden = true;
        update(picture);
      };
      img.src = url;
    };
    async function update(picture) {
      setBusy(true);
      try {
        await api("/api/auth/avatar", {
          method:"POST", body:picture, headers:{"Content-Type":"application/octet-stream"},
        });
        await refreshAccount(t("acc.avatarUpdated"));
      } catch (e) {
        clear();
        error.textContent = e.message;
      } finally {
        setBusy(false);
      }
    }
    if (reset) reset.onclick = async () => {
      if (uploading) return;
      error.textContent = "";
      setBusy(true);
      try {
        await authPost("avatar/reset");
        await refreshAccount(t("acc.avatarResetDone"));
      } catch (e) {
        error.textContent = e.message;
      } finally {
        setBusy(false);
      }
    };
  }


  function profilePanel(info) {
    if (!info.passwordEnabled) return "";
    const name = info.username;
    return `<div class="card account-profile">
      <div class="profile-row profile-header">
        <div class="profile-person">
          <div id="avatar-current">${avatarImage(info)}</div>
          <div id="avatar-preview" hidden></div>
          <div class="profile-info">
            <strong class="profile-name">${escapeHtml(name)}</strong>
            <div class="avatar-tools">
              <input hidden type="file" id="avatar-file" accept="image/jpeg,image/png,image/webp">
              <button class="linkish" id="avatar-pick">${escapeHtml(info.avatar ? t("acc.avatarChange") : t("acc.avatarUpload"))}</button>
              ${info.avatar ? `<button class="linkish" id="avatar-reset">${escapeHtml(t("acc.avatarReset"))}</button>` : ""}
            </div>
            <small>${escapeHtml(t("acc.avatarHint"))}</small>
          </div>
        </div>
        <button class="btn ghost" data-edit="username">${escapeHtml(t("acc.editUsername"))}</button>
      </div>
      <p role="alert" id="avatar-error" class="login-feedback"></p>
      <p class="auth-note">${escapeHtml(info.autoName ? t("acc.usernameNoteAuto") : t("acc.usernameNoteLeft", { n: info.changesLeft }))}</p>
      <div class="profile-row">
        <div><h2>${escapeHtml(t("acc.pwLoginTitle"))}</h2><span class="auth-note">${escapeHtml(info.hasPassword ? t("acc.pwSet") : t("acc.pwUnset"))}</span></div>
        <div class="top-actions">
          ${info.hasPassword ? `<button class="btn ghost" data-edit="change">${escapeHtml(t("acc.pwChange"))}</button>
            ${info.canReset ? `<button class="btn ghost" data-edit="reset">${escapeHtml(t("acc.pwReset"))}</button>` : ""}
            <button class="linkish" data-unlink="password">${escapeHtml(t("acc.pwUnlink"))}</button>`
          : `<button class="btn ghost" data-edit="bind">${escapeHtml(t("acc.pwBind"))}</button>`}
        </div>
      </div>
      ${info.hasPassword && !info.identities.length ? `<p class="auth-note">${escapeHtml(t("acc.pwBackupHint"))}</p>` : ""}
      ${!info.recentLogin ? `<p class="auth-note">${escapeHtml(t("acc.recentLoginNote"))}</p>` : ""}
      <div id="profile-edit" hidden></div>
    </div>`;
  }

  function wireProfile(root, info) {
    const panel = $("#profile-edit", root);
    if (!panel) return;
    const refreshAccount = async message => {
      state.auth = await api("/api/auth/status");
      renderAccount();
      toast(message);
    };
    wireAvatar(root, refreshAccount);
    function edit(fields, action, submit) {
      panel.hidden = false;
      panel.innerHTML = accountForm(fields, action) + `<button class="linkish" type="button" data-close>${escapeHtml(t("common.cancel"))}</button>`;
      $("[data-close]", panel).onclick = () => { panel.hidden = true; panel.replaceChildren(); };
      wireForm(panel, submit);
      $("input,button", panel).focus();
      panel.scrollIntoView({block:"nearest"});
    }
    $$("[data-edit]", root).forEach(b => b.onclick = () => {
      const op = b.dataset.edit;
      const rename = op === "username";
      const fields = rename ? nameField(info.username || "")
        : (op === "change" ? secretField("currentPassword", t("acc.currentPw"), true) : "") + newSecrets();
      const note = rename && info.hasPassword ? t("acc.renameNote")
        : op === "reset" ? t("acc.resetNote") : "";
      edit(fields + (note ? `<p class="auth-note">${escapeHtml(note)}</p>` : ""), t("acc.confirmSave"), async data => {
        if (op === "bind") data.username = info.username;
        await authPost(rename ? "username" : "password/" + op, data);
        await refreshAccount(rename ? t("acc.usernameSaved") : t("acc.pwSaved"));
      });
    });
    $$("[data-unlink]", root).forEach(b => b.onclick = () => {
      const provider = b.dataset.unlink;
      const label = IDENTITY_LABELS[provider];
      edit(`<p>${escapeHtml(t("acc.unlinkConfirm", { label }))}</p>
        <p class="auth-note">${escapeHtml(t("acc.unlinkNote"))}</p>`,
        t("acc.unlinkBtn"), async () => {
          const res = await authPost("unlink", {provider, bindingId:b.dataset.binding});
          if (res.signedOut) location.replace("/");
          else await refreshAccount(t("acc.unlinked", { label }));
        });
    });
  }


  function providerIconSvg(id) {
    if (id === "google") {
      return '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#4285F4" d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"/><path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"/><path fill="#FBBC05" d="M5.27 14.29A7.12 7.12 0 0 1 4.9 12c0-.8.14-1.57.37-2.29V6.62H1.29A11.99 11.99 0 0 0 0 12c0 1.94.46 3.77 1.29 5.38l3.98-3.09z"/><path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"/></svg>';
    }
    if (id === "github") {
      return '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.52-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.76 2.7 1.25 3.36.96.1-.75.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.68 0-1.26.45-2.28 1.19-3.09-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.18 1.18a11.1 11.1 0 0 1 5.79 0c2.21-1.49 3.18-1.18 3.18-1.18.63 1.59.23 2.76.11 3.05.74.81 1.19 1.83 1.19 3.09 0 4.41-2.69 5.39-5.26 5.67.41.36.78 1.07.78 2.15 0 1.55-.01 2.8-.01 3.18 0 .31.21.68.8.56A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5z"/></svg>';
    }
    return "";
  }

  function renderLoginProviders(authInfo, show = true) {
    stopXhsPoll();
    stopLoginSmsTimer();
    const box = $("#login-providers");
    if (!box) return;
    if (!show) {
      box.hidden = true;
      box.classList.remove("show");
      box.replaceChildren();
      return;
    }
    const en = isEn();
    const list = Array.isArray(authInfo?.providers) ? authInfo.providers : [];
    const xhs = !en && !!authInfo?.xhsEnabled;
    const sms = !en && !!authInfo?.smsEnabled;
    const smsPaused = !en && !!authInfo?.smsPaused;
    if (!list.length && !xhs && !sms && !smsPaused) {
      box.innerHTML = "";
      box.classList.remove("show");
      box.hidden = true;
      return;
    }
    const oauthBtns = list.map((provider) => {
      const name = IDENTITY_LABELS[provider.id];
      const label = name
        ? t(provider.id === "wechat" ? "login.continueWithScan" : "login.continueWith", { name })
        : provider.label || t("login.continueWithThirdParty");
      const ico = providerIconSvg(provider.id);
      return `<a class="btn ghost login-provider" href="${escapeHtml(provider.href || "#")}">${ico ? `<span class="login-provider-ico" aria-hidden="true">${ico}</span>` : ""}<span>${escapeHtml(label)}</span></a>`;
    });
    if (xhs) {
      oauthBtns.push(`<button class="btn ghost login-provider" type="button" id="login-xhs-btn">${escapeHtml(t("login.continueWithXhs"))}</button>`);
    }
    const parts = [];
    if (sms) {
      parts.push(`<div id="login-sms-slot"></div>`);
    } else if (smsPaused) {
      parts.push(`<p class="auth-note">${escapeHtml(t("login.smsPaused"))}</p>`);
    }
    if ((sms || smsPaused) && oauthBtns.length) {
      parts.push(`<div class="auth-divider">${escapeHtml(t("login.or"))}</div>`);
    }
    if (oauthBtns.length) {
      parts.push(`<div class="login-oauth-grid${en ? " is-stacked" : ""}">${oauthBtns.join("")}</div>`);
      if (xhs) parts.push(`<div id="login-xhs-panel" hidden></div>`);
    }
    box.innerHTML = parts.join("");
    box.hidden = false;
    box.classList.add("show");
    if (xhs) {
      $("#login-xhs-btn", box).onclick = () =>
        startXhsQrFlow($("#login-xhs-panel", box), "login", checkAuthAndLoad);
    }
    if (sms) {
      bindProgressiveSmsLogin($("#login-sms-slot", box), checkAuthAndLoad);
    }
  }

  function isDemoEntryUrl() {
    const path = window.location.pathname || "/";
    if (/^\/(?:(?:en|zh)\/)?demo\/?$/i.test(path)) return true;
    try {
      const params = new URLSearchParams(window.location.search || "");
      return params.get("demo") === "1" || params.get("demo") === "true";
    } catch (_) {
      return false;
    }
  }

  function clearDemoEntryUrl() {
    try {
      if (!window.history?.replaceState) return;
      const path = window.location.pathname || "/";
      let nextPath = path;
      const m = /^\/(en|zh)\/demo\/?$/i.exec(path);
      if (m) nextPath = `/${m[1].toLowerCase()}/`;
      else if (/^\/demo\/?$/i.test(path)) nextPath = "/";
      const params = new URLSearchParams(window.location.search || "");
      const hadDemoParam = params.has("demo");
      if (hadDemoParam) params.delete("demo");
      if (nextPath !== path || hadDemoParam) {
        const qs = params.toString();
        window.history.replaceState(null, "", nextPath + (qs ? `?${qs}` : "") + (window.location.hash || ""));
      }
    } catch (_) {}
  }

  async function checkAuthAndLoad() {
    try {
      state.auth = await api("/api/auth/status");
      if (state.auth.authenticated && state.auth.authorizationNext) {
        window.location.replace(state.auth.authorizationNext);
        return;
      }
      renderCredentials(state.auth);
      $("#login-gate").classList.remove("pending");
      if (isDemoEntryUrl()) {
        await enterDemoMode();
        return;
      }
      if (state.auth.authRequired && !state.auth.authenticated) {
        showLogin(true);
        return;
      }
      showLogin(false);
      if (["#account", "#bind-conflict"].includes(window.location.hash)) {
        if (window.location.hash === "#bind-conflict") toast(t("login.bindConflict"), 6000);
        showView("account");
        history.replaceState(null, "", window.location.pathname);
      }
      await refresh();
      if (window.location.hash === "#analytics" && canViewStats()) showView("analytics");
    } catch (e) {
      toast(t("login.connectFailed", { msg: e.message }));
    }
  }

  async function enterDemoMode(opts = {}) {
    $("#app").classList.add("loading");
    try {
      const res = await fetch(`/api/demo/state?lang=${encodeURIComponent(currentLang())}`, { credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || t("demo.loadFailed"));
      state.demoMode = true;
      state.data = data;
      state.bodyMetrics = null;
      state.coachReview = null;
      state.mcpGrants = null;
      state.mcpUrl = null;
      state.webhooks = null;
      state.apiTokens = null;
      state.lastSecretBanner = null;
      showLogin(false);
      syncCalToToday();
      render();
      if (!opts.silent) toast(t("demo.enteredToast"));
    } catch (e) {
      toast(t("demo.enterFailed", { msg: e.message }));
      if (state.auth?.authRequired && !state.auth?.authenticated) {
        showLogin(true);
      }
    } finally {
      $("#app").classList.remove("loading");
    }
  }

  function exitDemoMode() {
    state.demoMode = false;
    state.data = null;
    state.bodyMetrics = null;
    state.coachReview = null;
    state.mcpGrants = null;
    state.mcpUrl = null;
    state.webhooks = null;
    state.apiTokens = null;
    state.lastSecretBanner = null;
    $("#demo-banner")?.classList.remove("show");
    window.DailyFitTimer?.setVisible(false);
    clearDemoEntryUrl();
    checkAuthAndLoad();
  }

  async function refresh() {
    $("#app").classList.add("loading");
    try {
      state.data = await api("/api/state");
      state.auth = { ...state.auth, ...state.data.auth };
      // Follow current month on first load, after month rollover, or until user navigates away
      if (state.calYear == null || state.calFollowToday) {
        syncCalToToday();
      }
      render();
    } catch (e) {
      if (!String(e.message).includes("未登录") && !String(e.message).includes(t("login.notLoggedIn"))) toast(t("login.connectFailed", { msg: e.message }));
    } finally {
      $("#app").classList.remove("loading");
    }
  }

  function showView(name) {
    if (name === "analytics" && !canViewStats()) return;
    if (state.view === "analytics" && name !== "analytics") {
      window.DailyFitStats.clear();
      if (location.hash === "#analytics") history.replaceState(null, "", location.pathname);
    }
    if (name === "analytics" && location.hash !== "#analytics") history.replaceState(null, "", "#analytics");
    window.DailyFitTimer?.setVisible(name !== "analytics" && !!state.data && !!modules().timer);
    if (name !== "plan" && state.swapMode) {
      state.swapMode = false;
      state.swapPick = null;
    }
    state.view = name;
    $$("#nav button").forEach((b) => {
      const current = b.dataset.view === name;
      b.classList.toggle("active", current);
      if (current) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    VIEWS.forEach((v) => $(`#view-${v}`).classList.toggle("active", v === name));
    renderView();
    focusViewHeading();
    window.scrollTo(0, 0);
  }

  function focusViewHeading() {
    const heading = $(".view.active h1");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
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
    return !!(dayMap()[ds]?.settled || state.data.store.days?.[ds]?.plan?.settled);
  }

  /**
   * 这一天是不是手动排过、还没过去（P9 spec §2.4：交换 / 插入冻结的、改主课视频、并课、
   * 休息……都会打这个标记）。只有它才有「恢复自动排课」可点（spec §6 第 3 条）。
   */
  function isManualDate(ds) {
    const plan = state.data.store.days?.[ds]?.plan;
    return !!(plan?.manual && !plan.settled);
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
      get name() { return t("provider.bili"); },
      hosts: ["bilibili.com", "b23.tv", "bili2233.cn"],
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
    return pid === "bili" ? t("provider.bili") : t("provider.yt");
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
    const label = escapeHtml((prefix || "") + (ex.title || ex.url || t("common.extra")));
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
    return `${t("log.extraSummary", { n: list.length })}${secs ? ` · ${fmtMin(secs)}` : ""}`;
  }

  // P6 起只有一种休息（「跳过」删了）：这天不排课，主课挪到下一天。
  function extrasOnlyNote() {
    return t("common.rest");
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
    return span(w.weekStart, w.weekEnd);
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
    const trendPoints = (values, yAt) => values.flatMap((v, i) =>
      weeks[i].ongoing ? [] : [`${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`]
    ).join(" ");
    const dotsC = counts
      .map((v, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yC(v).toFixed(1)}" r="4" class="dot-c${weeks[i].ongoing ? " ongoing" : ""}"><title>${escapeHtml(weeks[i].label)}: ${escapeHtml(t("common.times", { n: v }))}</title></circle>`)
      .join("");
    const dotsD = durs
      .map((v, i) => {
        const label = fmtDuration(weeks[i].durationSec || 0, unit);
        return `<circle cx="${xAt(i).toFixed(1)}" cy="${yD(v).toFixed(1)}" r="${weeks[i].ongoing ? 6 : 4}" class="dot-d${weeks[i].ongoing ? " ongoing" : ""}"><title>${escapeHtml(weeks[i].label)}：${label}</title></circle>`;
      })
      .join("");
    const xLabels = weeks
      .map((w, i) => `<text x="${xAt(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" class="axis-x">${w.ongoing ? escapeHtml(t("review.thisWeekOngoing")) : escapeHtml(w.label)}</text>`)
      .join("");
    return `<svg class="dual-line-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeHtml(t("review.chartAria"))}">
      ${grid}
      <text x="${pad.l}" y="12" class="axis-l cap">${escapeHtml(t("review.axisCount"))}</text>
      <text x="${pad.l + iw}" y="12" text-anchor="end" class="axis-r cap">${escapeHtml(unit === "h" ? t("review.axisHour") : t("review.axisMin"))}</text>
      <polyline class="line-d" fill="none" points="${trendPoints(durs, yD)}"/>
      <polyline class="line-c" fill="none" points="${trendPoints(counts, yC)}"/>
      ${dotsD}${dotsC}${xLabels}
    </svg>`;
  }

  function kws(main) {
    return (main?.keywords || []).map((k) => `<span>${escapeHtml(fmtKeyword(k))}</span>`).join("");
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /**
   * 一个名字在页面上能占多长。**这里没有任何片单名**。
   *
   * P6-B 之前这个函数叫 `shortSourceName`，开头是一张写死的映射表：标题里有 FORGE 就
   * 显示「FORGE」、有 LEVEL UP 就显示「Level Up」、有 HIIT IT HARD 就显示「HIIT Hard」。
   * 那张表只对原主人当时的三个片单成立，第四个片单和以后导入的任何片单都走截断——
   * 同一个页面上有的片单有短名字、有的没有，而用户一个字都改不了。现在片单自己带名字
   * （`displayName`，在片库里改），服务端 `app/schedule.py` 那一份也一起删了。
   */
  function shortName(text) {
    const s = String(text || "").trim();
    return s.length <= 32 ? s : s.slice(0, 29) + "…";
  }

  /** 片单在页面上的名字：用户起的短名字，没起就把 YouTube 全名截断。 */
  function displayNameOf(pl) {
    if (!pl) return "";
    return String(pl.displayName || "").trim() || shortName(pl.title || "");
  }

  /** 按 YouTube 全名找片单——视频上的 `sourceName` 记的就是导入时那个片单的标题。 */
  function playlistByTitle(title) {
    const t = String(title || "").trim();
    if (!t) return null;
    return Object.values(playlists()).find((p) => (p.title || "") === t) || null;
  }

  /**
   * 这节课属于哪个片单——显示用的名字，没有来源就是空串。
   *
   * 和服务端 `series_display_name` 同一套（P7-A，spec §3.4）：**先认视频自己的
   * `playlistId`，认不到再退回 `sourceName`**。`sourceName` 记的是导入时那个片单的
   * 标题，片单在 YouTube 上改了名再同步，它就是旧标题，标签会退回旧标题的截断。
   *
   * 认的是视频**自己的字段**，不是「在哪个片单的 `videoIds` 里出现过」：后者会让
   * 加练、片库里根本没有记录的视频凭空长出一个片单标签，正好盖住「这节课取不到
   * 标题」这件事。
   */
  function seriesName(video) {
    const pid = String(video?.playlistId || "").trim();
    if (pid && playlists()[pid]) return displayNameOf(playlists()[pid]);
    const src = String(video?.sourceName || "").trim();
    if (!src) return "";
    const pl = playlistByTitle(src);
    return pl ? displayNameOf(pl) : shortName(src);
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
            playlistId: row.playlistId,
            playlistName: row.playlistName,
          },
        ]
      : [];
  }

  /**
   * 一行日历上的片单名。认 `playlistId`，认不出来才用行上那个名字快照
   * （P6 之前固定下来的日子存的是轨道名，那时候还没有片单）。
   */
  function rowPlaylistName(row) {
    const pl = playlists()[row?.playlistId];
    return pl ? displayNameOf(pl) : shortName(row?.playlistName || "");
  }

  function mainsCountLabel(n) {
    return n === 2 ? t("common.sessions2") : t("common.sessions", { n });
  }

  function mainEntryLabel(entry, row) {
    const main = entry?.video;
    if (!main) return "—";
    // Backend precomputes the label from the video's own series
    if (entry.label) return entry.label;
    const day = main.dayLabel != null ? ` Day${main.dayLabel}` : "";
    const src = seriesName(main);
    if (src) return `${src}${day}`.trim();
    const pl = playlists()[entry.playlistId || row?.playlistId];
    const name = pl ? displayNameOf(pl) : entry.playlistName || row?.playlistName || "";
    if (day && name) return `${name}${day}`.trim();
    return (main.title || "").slice(0, 72) || name || "—";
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
    return joined.length <= 34 ? joined : t("log.mainsMore", { first: labels[0], n: labels.length });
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
    return mainsOf(row).flatMap((m) => (m.video?.keywords || []).map(fmtKeyword));
  }

  /**
   * 日历格子里那一行片单名。格子只有几十像素宽，所以这里比别处截得更短
   * （`CELL_NAME_MAX`）——名字长到把「D12」挤出格子，这一格就没法看了。
   * 真想让它好看，去片库给片单起个短名字。
   */
  const CELL_NAME_MAX = 12;

  function cellName(name) {
    const s = String(name || "").trim();
    return s.length <= CELL_NAME_MAX ? s : s.slice(0, CELL_NAME_MAX - 1) + "…";
  }

  function calendarSeriesHead(row, entry) {
    const main = (entry ? entry.video : row?.main) || {};
    const pid = (entry ? entry.playlistId : row?.playlistId) || "";
    const listName = (entry ? entry.playlistName : row?.playlistName) || "";
    const day = main.dayLabel != null ? ` D${main.dayLabel}` : "";
    const src = seriesName(main);
    if (src) return `${cellName(src)}${day}`;

    // A day with its video changed (改主课视频)
    if (row.kind === "custom") {
      const title = (main.title || "").trim();
      if (!title) return t("common.custom");
      // keep cell readable
      return title.length > 14 ? title.slice(0, 12) + "…" : title;
    }

    // 这节课是从哪个片单排出来的。P6 之前固定下来的日子只留了个名字快照，照原样用。
    const pl = playlists()[pid];
    const name = pl ? displayNameOf(pl) : listName;
    if (name) return `${cellName(name)}${day}`;
    return day ? day.trim() : t("common.workout");
  }

  function calendarTag(row) {
    if (!row) return "";
    if (row.kind === "rest") {
      if (row.extrasOnly) {
        const exKws = (row.extras || [])
          .flatMap((ex) => (ex.keywords || []).map(fmtKeyword))
          .slice(0, 2)
          .join(" ");
        return `<b>${escapeHtml(t("common.extra"))}</b>${exKws ? `<br/>${escapeHtml(exKws)}` : ""}`;
      }
      return escapeHtml(fmtRestReason(row.restReason));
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

  function shiftDateStr(dateStr, days) {
    const d = new Date(dateStr + "T00:00:00");
    d.setDate(d.getDate() + days);
    return localDateStr(d);
  }

  /** `2026-09-25` → `9月25日`。月和日都不补零，不带星期——要塞进按钮里。 */
  function shortDateCn(dateStr) {
    return fmtShortDate(dateStr);
  }

  /**
   * 「放在前一天训练」要挪到哪一天（P8 spec §3.1，P9 spec §3.5）。
   *
   * 从这一天往前找，**只跨过休息日**，第一个有课的日子就是它——普通训练日或者手动排过的
   * 日子都行。休息日占不占轮转位都跨（P9 裁定 D5）：目标日接过的是这一天的课和它占的位置，
   * 休息日那一位原地不动，挪过去的就是这节课。加练日、真正过去的日子、或者这天就是日历
   * 第一行：返回 `null`，按钮不渲染。两天加起来超过 10 节也不渲染（服务端「前一天已经排满了」）。
   *
   * 和服务端 `days_ops._previous_training_day` / `train_with_previous_day` 同一条判据。
   */
  function mergeTargetOf(dateStr) {
    const rows = schedule();
    const i = rows.findIndex((r) => r.date === dateStr);
    if (i <= 0) return null;
    const moving = mainsOf(rows[i]).length;
    for (let j = i - 1; j >= 0; j--) {
      const r = rows[j];
      if (r.kind === "rest") continue;
      if (!(r.kind === "workout" || r.kind === "custom") || !mainsOf(r).length) return null;
      // 已经过去的日子不能补记，唯一的例外是今天（P8 spec §4.1）。
      if (isSettledDate(r.date) && r.date !== todayDateStr()) return null;
      if (mainsOf(r).length + moving > 10) return null;
      return r;
    }
    return null;
  }

  /**
   * 「今天 / 明天」还是「这天 / 第二天」。按钮说明（P6 spec §4.5）写的是今天和明天，
   * 抽屉却能对任何一天打开：点开 9/25 看到「今天不练，这节课挪到明天」是错话。
   */
  function dayWords(dateStr) {
    return dateStr === state.data?.today
      ? { day: t("common.todayWord"), next: t("common.tomorrowWord") }
      : { day: t("common.thatDayWord"), next: t("common.nextDayWord") };
  }

  /**
   * 一个会影响排课的按钮 + 一句话说明点下去的结果（P6 spec §4.5，用户要求）。
   * **只写结果，不写原理**：不出现「顺延」「课表」「轨道」这类要解释的词。
   * 每一句都按真实行为核对过（`tests/test_follow_playlists.py` 第四节逐条钉着）。
   */
  function actionRow(button, hint) {
    return `<div class="action-row">${button}<span class="action-hint">${escapeHtml(
      hint
    )}</span></div>`;
  }

  let drawerReturnFocus = null;
  let drawerBackgrounds = null;

  function focusableInDrawer() {
    return $$(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      $("#drawer")
    ).filter((el) => el.getClientRects().length && !el.closest("[hidden], [inert]"));
  }

  function onDrawerKeydown(e) {
    const d = $("#drawer");
    if (!d.classList.contains("open") || $("#confirm-gate")) return;
    if (e.key === "Escape") {
      e.preventDefault();
      closeDrawer();
    } else if (e.key === "Tab") {
      const focusable = focusableInDrawer();
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!first) {
        e.preventDefault();
        d.focus();
      } else if (e.shiftKey && (document.activeElement === first || !d.contains(document.activeElement))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (document.activeElement === last || !d.contains(document.activeElement))) {
        e.preventDefault();
        first.focus();
      }
    }
  }

  function openDrawer(dateStr, trigger) {
    const firstOpen = !drawerBackgrounds;
    if (firstOpen) drawerReturnFocus = trigger || document.activeElement;
    const previousDrawerFocus = !firstOpen && $("#drawer").contains(document.activeElement)
      ? document.activeElement
      : null;
    state.drawerDate = dateStr;
    const row = dayMap()[dateStr] || { date: dateStr, kind: "empty" };
    const d = $("#drawer");
    const isRest = row.kind === "rest";
    const extrasOnly = !!row.extrasOnly;
    const mains = mainsOf(row);
    // A day without mains (empty or rest) keeps the placeholder card.
    const mainCards = mains.length ? mains : [{}];
    // 已经过去的日子（服务端固定下来的，P5-A）是记录，不是计划：休息 / 并课 / 交换一律
    // 不渲染——服务端对它们回 409，界面上先邀请再惩罚更糟（P5 spec §6）。
    // 打卡、加练、改主课视频照旧可以做：「那天实际练的是这个」只改那一天。
    //
    // P8：「拆开」是个例外。今天在明天到来之前都还在发生，它练了几节今天自己说了算
    // （P8 spec §4.1、§5.1）——并错了要能一键退回来，不必先取消打卡再重新打。
    const settled = isSettledDate(dateStr);
    const manual = isManualDate(dateStr);
    // P8：这天的课能不能挪到上一个训练日一起练（spec §3.1、§5.3）。
    const mergeTarget =
      !settled && !isRest && (row.kind === "workout" || row.kind === "custom") &&
      mains.length > 0
        ? mergeTargetOf(dateStr)
        : null;
    const canOverride = !isRest && (!settled || mains.length > 0);
    const w = dayWords(dateStr);
    const isToday = dateStr === todayDateStr();
    const canSplit =
      (!settled || isToday) && !isRest && row.kind === "workout" && mains.length > 1;
    const splitRow = canSplit
      ? actionRow(
          `<button class="btn" type="button" data-act="split-last">${escapeHtml(t("drawer.split"))}</button>`,
          t("drawer.splitHint", { day: w.day, next: w.next })
        )
      : "";
    const planActions = settled
      ? (canOverride
          ? `<div class="action-grid"><button class="btn" type="button" data-act="override">${escapeHtml(t("drawer.override"))}</button></div>`
          : "") + splitRow
      : isRest
      ? actionRow(
          `<button class="btn danger" type="button" data-act="rest">${escapeHtml(t("drawer.cancelRest"))}</button>`,
          t("drawer.cancelRestHint", { day: w.day })
        )
      : [
          actionRow(
            `<button class="btn danger" type="button" data-act="rest">${escapeHtml(t("common.rest"))}</button>`,
            t("drawer.restHint", { day: w.day, next: w.next })
          ),
          actionRow(
            `<button class="btn" type="button" data-act="override">${escapeHtml(t("drawer.override"))}</button>`,
            t("drawer.overrideHint", { day: w.day, next: w.next })
          ),
          mergeTarget
            ? actionRow(
                `<button class="btn" type="button" data-act="merge-into-prev">${
                  mergeTarget.date === shiftDateStr(dateStr, -1)
                    ? escapeHtml(t("drawer.mergePrev"))
                    : escapeHtml(t("drawer.mergeDate", { date: shortDateCn(mergeTarget.date) }))
                }</button>`,
                mergeTarget.date === shiftDateStr(dateStr, -1)
                  ? t("drawer.mergePrevHint")
                  : t("drawer.mergeDateHint", { date: shortDateCn(mergeTarget.date) })
              )
            : "",
          splitRow,
          isManualDate(dateStr)
            ? actionRow(
                `<button class="btn" type="button" data-act="restore-auto">${escapeHtml(t("drawer.restoreAuto"))}</button>`,
                t("drawer.restoreAutoHint", { day: w.day })
              )
            : "",
        ].join("");
    d.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <div>
          <h2 id="drawer-title">${escapeHtml(fmtHeroDate(dateStr, row.dateLabel))}</h2>
          <div class="sub">${escapeHtml(settled ? t("drawer.sub", { date: dateStr }) : t("drawer.subDrag", { date: dateStr }))}</div>
        </div>
        <button class="btn ghost" type="button" data-close>${escapeHtml(t("common.close"))}</button>
      </div>
      <section>
        <h3>${escapeHtml(t("drawer.status"))}</h3>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <span class="pill ${
            extrasOnly ? "sky" : isRest ? "rest" : row.completed ? "ok" : "acid"
          }">${
            escapeHtml(extrasOnly ? t("common.extraDay") : isRest ? t("common.rest") : row.completed ? t("common.completed") : t("common.planned"))
          }</span>
          ${
            // A 并课 day draws from two playlists, so one pill would mislead.
            row.playlistName && mains.length <= 1
              ? `<span class="pill" title="${escapeHtml(row.playlistName)}">${escapeHtml(
                  rowPlaylistName(row)
                )}</span>`
              : ""
          }
          ${
            !isRest && row.kind === "custom"
              ? `<span class="pill sky">${escapeHtml(t("common.customVideo"))}</span>`
              : ""
          }
          ${manual ? `<span class="pill rest">${escapeHtml(t("common.manualPinned"))}</span>` : ""}
        </div>
        ${
          manual
            ? `<p class="manual-day-note">${escapeHtml(isRest ? t("drawer.manualNoteRest") : t("drawer.manualNote"))}</p>`
            : ""
        }
      </section>
      <section>
        <h3>${escapeHtml(t("drawer.main"))}</h3>
        ${
          isRest
            ? `<p style="color:var(--muted);font-size:13px">${
                extrasOnly ? escapeHtml(t("drawer.restExtrasOnly")) : escapeHtml(fmtRestReason(row.restReason))
              }</p>`
            : mainCards
                .map(
                  (m, i) => `<div class="main-session" style="grid-template-columns:1fr${
                    i ? ";margin-top:10px" : ""
                  }">
                <div>${
                    mainCards.length > 1
                      ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px"><span class="pill acid">${escapeHtml(t("today.sessionNth", { n: i + 1 }))}</span><span class="pill sky">${fmtMin(m.video?.durationSec)}</span></div>`
                      : ""
                  }
                  <h4 style="margin:0 0 6px;font-size:16px">${escapeHtml(mainEntryLabel(m, row))}</h4>
                  <p style="margin:0 0 8px;color:var(--muted);font-size:13px">${escapeHtml(m.video?.title || "")}</p>
                  <div class="kw">${kws(m.video)}</div>
                  ${
                    m.video?.url
                      ? `<p style="margin:10px 0 0;font-size:12px"><a style="color:var(--acid)" href="${escapeHtml(
                          m.video.url
                        )}" target="_blank" rel="noopener">${escapeHtml(t("common.openVideo"))}</a> · ${fmtMin(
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
        <h3>${escapeHtml(t("drawer.actions"))}</h3>
        <div class="action-list">
          ${planActions}
          ${actionRow(
            `<button class="btn" type="button" data-act="extra">${escapeHtml(t("drawer.addExtra"))}</button>`,
            t("drawer.addExtraHint", { day: w.day })
          )}
        </div>
        ${
          isRest
            ? ""
            : `<div class="action-grid" style="margin-top:8px"><button class="btn primary" type="button" data-act="complete">${
                escapeHtml(row.completed ? t("drawer.markIncomplete") : t("today.markDoneBtn"))
              }</button>${
                row.completed && modules().shareCard && window.DailyFitShare
                  ? `<button class="btn ghost" type="button" data-share-date="${escapeHtml(row.date)}">${escapeHtml(t("today.shareBtn"))}</button>`
                  : ""
              }</div>${rpePickerHtml(row.date, state.data?.store?.days?.[row.date]?.rpe)}`
        }
        ${
          isRest && extrasOnly && modules().shareCard && window.DailyFitShare
            ? `<div class="action-grid" style="margin-top:8px"><button class="btn ghost" type="button" data-share-date="${escapeHtml(row.date)}">${escapeHtml(t("today.shareBtn"))}</button></div>`
            : ""
        }
        ${
          settled
            ? `<p style="margin:10px 0 0;font-size:12px;color:var(--faint)">${escapeHtml(t("drawer.settledNote"))}</p>`
            : ""
        }
      </section>
      <section>
        <h3>${escapeHtml(t("drawer.extrasList"))}</h3>
        ${
          (row.extras || []).length
            ? (row.extras || [])
                .map(
                  (ex, i) => `
            <div class="extra-row">
              <span>${extraTitleLink(ex)} · ${fmtMin(ex.durationSec)}</span>
              <button class="btn ghost" type="button" data-del-extra="${i}" style="padding:6px 10px">${escapeHtml(t("common.delShort"))}</button>
            </div>`
                )
                .join("")
            : `<p style="color:var(--faint);font-size:13px">${escapeHtml(t("drawer.noExtras"))}</p>`
        }
      </section>
      <section id="drawer-form" style="display:none"></section>
    `;
    d.classList.add("open");
    d.inert = false;
    $("#overlay").classList.add("open");
    d.setAttribute("aria-hidden", "false");
    if (firstOpen) {
      drawerBackgrounds = [...document.body.children]
        .filter((el) => el !== d && el !== $("#overlay") && el !== $("#confirm-gate"))
        .map((el) => ({ el, wasInert: el.inert }));
      drawerBackgrounds.forEach(({ el }) => { el.inert = true; });
    }

    $("[data-close]", d)?.addEventListener("click", closeDrawer);
    bindShareButtons(d);
    bindRpeButtons(d);
    $$("[data-act]", d).forEach((btn) =>
      btn.addEventListener("click", () => onDayAction(btn.dataset.act, row))
    );
    $$("[data-del-extra]", d).forEach((btn) =>
      btn.addEventListener("click", () => deleteExtra(row.date, +btn.dataset.delExtra))
    );
    // A data refresh replaces the drawer's children; keep the same control when possible.
    const selector = previousDrawerFocus?.getAttribute("data-act")
      ? `[data-act="${previousDrawerFocus.getAttribute("data-act")}"]`
      : previousDrawerFocus?.hasAttribute("data-close") ? "[data-close]" : null;
    if (!$("#confirm-gate")) (selector && $(selector, d) || $("[data-close]", d) || d).focus();
  }

  function closeDrawer() {
    const d = $("#drawer");
    if (!d.classList.contains("open") || $("#confirm-gate")) return;
    d.classList.remove("open");
    $("#overlay").classList.remove("open");
    state.drawerDate = null;
    (drawerBackgrounds || []).forEach(({ el, wasInert }) => { el.inert = wasInert; });
    drawerBackgrounds = null;
    const origin = drawerReturnFocus;
    drawerReturnFocus = null;
    const day = origin?.dataset?.open;
    const target = origin?.isConnected ? origin
      : origin?.dataset?.date && $(`#cal-grid button[data-date="${origin.dataset.date}"]`) ||
        day && origin.matches(".tl-item") && $(`.view.active .tl-item[data-open="${day}"]`) ||
        day && $(`.view.active [data-open="${day}"]`) ||
        $(".view.active #log-month") || $("#nav button.active");
    target?.focus();
    d.inert = true;
    d.setAttribute("aria-hidden", "true");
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
      if (act === "rest") {
        await runBusy(t("common.saving"), async () => {
          if (row.kind === "rest") {
            await patchDay(dateStr, { status: "planned", restReason: "" });
            toast(t("drawer.toastRestOff"));
          } else {
            await patchDay(dateStr, { status: "rest", restReason: t("common.rest"), completed: false });
            toast(t("drawer.toastRestOn"));
          }
        });
        return;
      }
      if (act === "merge-into-prev") {
        const target = mergeTargetOf(dateStr);
        if (!target) {
          toast(t("drawer.toastNoPrev"));
          return;
        }
        await runBusy(t("common.saving"), async () => {
          await patchDay(dateStr, { trainWithPreviousDay: true });
          toast(t("drawer.toastMerged", { date: shortDateCn(target.date) }));
        });
        return;
      }
      if (act === "restore-auto") {
        await runBusy(t("common.saving"), async () => {
          await patchDay(dateStr, { restoreAuto: true });
          toast(t("drawer.toastRestored"));
        });
        return;
      }
      if (act === "split-last") {
        const count = (mainsOf(row).length || 1) - 1;
        if (count < 1) {
          toast(t("drawer.toastCannotSplit"));
          return;
        }
        await runBusy(t("common.saving"), async () => {
          await patchDay(dateStr, { courseCount: count });
          toast(t("drawer.toastSplit", { count: mainsCountLabel(count) }));
        });
        return;
      }
      if (act === "complete") {
        if (row.kind === "rest") {
          toast(t("drawer.toastRestNoComplete"));
          return;
        }
        await runBusy(t("common.saving"), async () => {
          await patchDay(dateStr, { completed: !row.completed });
          toast(row.completed ? t("drawer.toastUncompleted") : t("drawer.toastCompleted"));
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
      <h3>${escapeHtml(mode === "override" ? t("drawer.override") : t("drawer.linkAddExtra"))}</h3>
      <form id="link-form">
        <div class="field"><label for="link-url">${escapeHtml(t("drawer.linkUrl"))}</label><input id="link-url" type="url" placeholder="${escapeHtml(t("drawer.linkUrlPh"))}" /></div>
        <div class="field"><label for="link-title">${escapeHtml(t("drawer.linkTitle"))}</label><input id="link-title" type="text" placeholder="${escapeHtml(t("drawer.linkTitlePh"))}" /></div>
        <button class="btn primary" type="submit" id="link-go">${escapeHtml(t("drawer.linkSubmit"))}</button>
      </form>
    `;
    $("#link-url").focus();
    $("#link-form").onsubmit = async (ev) => {
      ev.preventDefault();
      const url = $("#link-url").value.trim();
      if (!url) return toast(t("drawer.toastNeedUrl"));
      if (mode === "extra" && extraAlreadyOnDay(dateStr, url)) {
        return toast(t("drawer.toastDupExtra"));
      }
      const titleHint = $("#link-title").value.trim();
      await runBusy(t("drawer.toastParsing"), async () => {
        try {
          const fromLib = extraFromLibrary(url, titleHint);
          if (mode === "extra" && fromLib?.title && fromLib.title !== url && fromLib.durationSec != null) {
            await patchDay(dateStr, { addExtra: fromLib });
            toast(t("drawer.toastExtraAdded"));
            return;
          }
          toast(t("drawer.toastParsing"), 0);
          const parsed = await api("/api/parse", {
            method: "POST",
            body: JSON.stringify({ url, enrichDurations: true }),
          });
          const v = parsed.videos?.[0];
          if (!v) throw new Error(t("drawer.toastNoVideo"));
          if (mode === "override") {
            const past = isSettledDate(dateStr);
            await patchDay(dateStr, { overrideVideo: v, mainOverrideVideoId: v.id });
            toast(
              past
                ? t("drawer.toastOverridePast")
                : t("drawer.toastOverrideFuture", { next: dayWords(dateStr).next })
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
            toast(t("drawer.toastExtraAdded"));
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
                  ? t("drawer.toastExtraFromLibDur")
                  : t("drawer.toastExtraFromLib")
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
              toast(t("drawer.toastExtraByTitle"));
              return;
            }
          }
          toast(t("drawer.toastParseFailed", { msg: e.message }));
        }
      });
    };
  }

  async function deleteExtra(dateStr, index) {
    await runBusy(t("common.saving"), async () => {
      const row = dayMap()[dateStr];
      const extras = [...(row.extras || [])];
      extras.splice(index, 1);
      await patchDay(dateStr, { extras });
      toast(t("drawer.toastExtraDeleted"));
    });
  }

  /** 交换或插入（P9 spec §3.1、§3.2）。`how` 是 `askMove` 给的 `"swap"` / `"insert"`。 */
  async function moveDay(how, from, to) {
    if (!from || !to || from === to) return;
    const swap = how === "swap";
    try {
      toast(
        swap
          ? t("swap.doing", { a: shortMd(from), b: shortMd(to) })
          : t("swap.inserting", { a: shortMd(from), b: shortMd(to) })
      );
      state.data = await api(swap ? "/api/days/swap" : "/api/days/insert", {
        method: "POST",
        body: JSON.stringify(swap ? { dateA: from, dateB: to } : { from, to }),
      });
      state.swapMode = false;
      state.swapPick = null;
      toast(swap ? t("swap.done") : t("swap.inserted", { date: shortMd(to) }));
      render();
      $(`#cal-grid button[data-date="${to}"]`)?.focus();
    } catch (e) {
      toast(t(swap ? "swap.failed" : "swap.insertFailed", { msg: e.message }));
    }
  }

  function render() {
    if (!state.data) return;
    const td = state.data.today;
    const wd = td && td.length >= 10 ? fmtWeekday(td) : "";
    $("#banner-today").textContent = wd ? t("banner.today", { date: shortDateCn(td), wd }) : t("banner.todayPlain", { date: td });
    $("#demo-banner")?.classList.toggle("show", !!state.demoMode);
    $("#stats-nav").hidden = !canViewStats();
    window.DailyFitTimer?.setVisible(state.view !== "analytics" && !!modules().timer);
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
    if (state.view === "analytics" && canViewStats()) window.DailyFitStats.open(api);
  }

  /**
   * 「第 N 遍 · x/y」——**「遍」这个字在整个页面上只从这里拼出来**（P5-A3），意思只有一个：
   * 片单里每一节都至少练过一次，算一遍。排课那边以前也用「第 N 遍」指课表的分段，两个
   * 「第 N 遍」同时出现，用户一定会搞混（`tests/test_playlist_progress.py` 钉着）。
   * 首页进度卡和片库的片单卡（P6 spec §6.1）都调它。
   */
  function roundText(card) {
    return t("today.roundText", { round: card.round, done: card.done, total: card.total });
  }

  /**
   * 首页「跟练中的片单进度」（P6 spec §6.2）：只显示开着跟练的片单。
   *
   * 「还差哪几节」折叠着，按排课顺序（Day 数字）列：从来没被排到过、所以一直没练的课，
   * 只有在这里才看得出来。
   */
  function playlistProgressHtml(cards) {
    const followed = (cards || []).filter((c) => c.following);
    if (!followed.length)
      return `<p class="note">${escapeHtml(t("today.noFollowing"))}</p>`;
    return followed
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
            <span>${roundText(c)}</span>
          </div>
          <div class="bar ${barClass}"><i style="width:${pct}%"></i></div>
          ${
            missing
              ? `<details class="note" style="margin:6px 0 0">
                   <summary style="cursor:pointer;opacity:.75">${escapeHtml(t("today.missingCount", { n: c.missing.length }))}</summary>
                   <ul style="margin:6px 0 0;padding-left:18px">${missing}</ul>
                 </details>`
              : ""
          }
        </div>`;
      })
      .join("");
  }

  /**
   * 首页那三个数（P6-B）。**三个都只说「跟练 + 一遍」这套模型里有意义的事**，
   * 而且每一个都能用底下那行小字一句话说清楚。服务端算好（`schedule.today_stats`），
   * 这里只负责画：它们和进度卡、下一节共用同一套「练过」的口径。
   *
   * 换掉的三个是「计划总节数 / 已完成主课 / 加练次数」：
   * 第一个数的是整个渲染窗口（已固定的过去 + 往后 120 天）里的课，线上是 158，
   * 窗口多长它就多大；第二个只数普通训练日，改过主课视频的日子（线上 16 天）一节
   * 都不算；第三个连还没到的日子上预先写好的加练都数进去。
   */
  function todayStatsHtml(stats) {
    const s = stats || {};
    const box = (label, value, sub, color) => `
      <div class="stat">
        <div class="label">${label}</div>
        <div class="value"${color ? ` style="color:${color}"` : ""}>${value ?? "—"}</div>
        <div class="sub">${sub}</div>
      </div>`;
    return `
      <div class="grid-3">
        ${box(escapeHtml(t("today.statRemaining")), s.remainingThisRound, escapeHtml(t("today.statRemainingSub")))}
        ${box(escapeHtml(t("today.statPracticed")), s.practicedCourses, escapeHtml(t("today.statPracticedSub")))}
        ${box(escapeHtml(t("today.statExtras")), s.practicedExtras, escapeHtml(t("today.statExtrasSub")), "var(--sky)")}
      </div>`;
  }

  function buildSharePayload(row) {
    if (!row) return null;
    const dateStr = row.date || todayDateStr();
    const baseDate = dateStr.length >= 10 ? new Date(dateStr + "T00:00:00") : new Date();
    const wd = dateStr.length >= 10 ? fmtWeekday(dateStr) : "";
    const mains = mainsOf(row);
    const mainTitles = mains.map((m) => mainEntryLabel(m, row)).filter(Boolean);
    const extraTitles = (row.extras || []).map((ex) => ex.title || ex.url || t("common.extra")).filter(Boolean);
    const totalMinutes = Math.round(rowDurationSec(row) / 60);
    const firstPid = mains[0]?.playlistId || row.playlistId || "";
    const progCard = (state.data?.playlistProgress || []).find((c) => c.id === firstPid);
    const progressLabel = progCard ? `${progCard.name} · ${roundText(progCard)}` : "";
    const streakDays = Number(state.data?.reviewStats?.streaks?.current?.days || 0);
    const totalPracticeDays = Number(state.data?.reviewStats?.streaks?.practiceDays || 0);
    const labels = window.DailyFitViz?.MUSCLE_LABELS || {};
    const muscleWeights = row.muscles && typeof row.muscles === "object" ? { ...row.muscles } : {};
    const muscles = Object.entries(muscleWeights)
      .filter(([, w]) => Number(w) > 0)
      .sort((a, b) => Number(b[1]) - Number(a[1]))
      .map(([k]) => labels[k] || k);

    const byDate = dayMap();
    const dow = (baseDate.getDay() + 6) % 7;
    const monday = new Date(baseDate.getFullYear(), baseDate.getMonth(), baseDate.getDate() - dow);
    const weekDays = [];
    for (let i = 0; i < 7; i++) {
      const d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
      const iso = localDateStr(d);
      const r = byDate[iso];
      if (iso === dateStr) {
        weekDays.push("today");
      } else if (r && (r.completed || r.extrasOnly)) {
        weekDays.push("done");
      } else {
        weekDays.push("idle");
      }
    }

    return {
      date: dateStr,
      weekday: wd,
      mainTitles,
      extraTitles,
      totalMinutes,
      progressLabel,
      programName: progCard ? progCard.name : "",
      round: progCard ? progCard.round : null,
      done: progCard ? progCard.done : null,
      total: progCard ? progCard.total : null,
      percent: progCard ? progCard.percent : null,
      streakDays,
      totalPracticeDays,
      videoSubtitle: mains[0]?.video?.title || "",
      keywords: mainsKeywords(row).slice(0, 3),
      rpe: Number(state.data?.store?.days?.[dateStr]?.rpe || 0),
      weekDays,
      muscles,
      muscleWeights,
      nickname: state.auth?.username || "",
      avatarSrc: state.auth?.authenticated && state.auth.username ? avatarSource(state.auth) : "",
    };
  }

  function openShareForDate(dateStr) {
    if (!window.DailyFitShare) return;
    const row = dayMap()[dateStr] || (state.data?.todayRow?.date === dateStr ? state.data.todayRow : null);
    const payload = buildSharePayload(row);
    if (!payload) return toast(t("today.noShareRecord"));
    window.DailyFitShare.openShareModal(payload);
  }

  function bindShareButtons(root) {
    if (!root || !window.DailyFitShare) return;
    $$("[data-share-date]", root).forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        openShareForDate(btn.dataset.shareDate);
      });
    });
  }

  function renderToday() {
    const { today, todayRow, playlistProgress } = state.data;
    const row = todayRow || schedule().find((r) => r.date === today);
    const dateStr = today;
    const isRest = row?.kind === "rest";
    const extrasOnly = !!row?.extrasOnly;
    const mains = mainsOf(row);
    // A day without mains (empty or rest) keeps the placeholder card.
    const mainCards = mains.length ? mains : [{}];
    const multi = mainCards.length > 1;
    const mods = modules();
    const canShareToday = !!(mods.shareCard && row && (row.completed || extrasOnly) && window.DailyFitShare);
    const miniMuscleHtml =
      mods.muscles && row && row.muscles && Object.keys(row.muscles).length && window.DailyFitViz
        ? `<div class="dfv-today-mini" title="${escapeHtml(t("today.miniMuscleTitle"))}">${window.DailyFitViz.renderMiniBodySvg(row.muscles, { size: "mini", showLabels: false })}</div>`
        : "";

    const progHtml = playlistProgressHtml(playlistProgress);

    const next = schedule()
      .filter((r) => r.date >= today)
      .slice(0, 4)
      .map(
        (r) => timelineRow(r, `
          <strong>${
            r.extrasOnly
              ? escapeHtml(t("common.extraDay"))
              : r.kind === "rest"
                ? escapeHtml(fmtRestReason(r.restReason))
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <span class="tl-desc">${
            r.extrasOnly
              ? escapeHtml(extrasSummary(r))
              : r.kind === "rest"
                ? escapeHtml(t("today.noPlanDay"))
                : mainsOf(r).length > 1
                  ? escapeHtml(t("today.multiDesc", { count: mainsCountLabel(mainsOf(r).length), dur: fmtMin(mainsDurationSec(r)) }))
                  : escapeHtml(mainsKeywords(r).join(" · "))
          }</span>`)
      )
      .join("");

    $("#view-today").innerHTML = `
      <div class="topbar">
        <div>
          <h1>${escapeHtml(t("today.title"))}</h1>
          <p>${escapeHtml(t("today.subtitle"))}</p>
        </div>
        <div class="top-actions">
          ${canShareToday ? `<button class="btn ghost" type="button" data-share-date="${dateStr}">${escapeHtml(t("today.shareBtn"))}</button>` : ""}
          <button class="btn ghost" type="button" data-open="${dateStr}">${escapeHtml(t("today.detailsBtn"))}</button>
          ${
            row && !isRest && mains.length
              ? `<button class="btn primary" type="button" data-quick-complete="${dateStr}">${
                  escapeHtml(row?.completed ? t("today.doneBtn") : t("today.markDoneBtn"))
                }</button>`
              : ""
          }
        </div>
      </div>
      <div class="stack">
        ${todayStatsHtml(state.data.todayStats)}
        <div class="grid-2">
          <div class="card hero">
            <div class="card-head">
              <h2>${escapeHtml(extrasOnly ? t("today.extraCard") : t("today.mainCard"))}</h2>
              <span class="pill ${extrasOnly ? "sky" : isRest ? "rest" : "acid"}">${
                extrasOnly
                  ? escapeHtml(t("common.extraDay"))
                  : isRest
                    ? escapeHtml(t("common.rest"))
                    : row?.playlistName
                      ? escapeHtml(rowPlaylistName(row))
                      : row?.kind === "custom"
                        ? escapeHtml(t("common.customVideo"))
                        : "—"
              }</span>${multi ? `<span class="pill sky">${mainsCountLabel(mainCards.length)}</span>` : ""}
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
              <div class="hero-date" style="margin-bottom:0">${escapeHtml(fmtHeroDate(row?.date || dateStr, row?.dateLabel || dateStr))}</div>
              ${miniMuscleHtml}
            </div>
            ${
              !row || (!isRest && !mains.length)
                ? `<p class="review-empty">${escapeHtml(t("today.noMain"))}</p>`
                : isRest
                ? `<p style="color:var(--muted)">${
                     extrasOnly
                       ? escapeHtml(t("today.restExtrasOnly", { note: extrasOnlyNote(row) }))
                       : escapeHtml(fmtRestReason(row.restReason))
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
                   <button class="btn" type="button" data-open="${dateStr}">${escapeHtml(t("today.manageDay"))}</button>`
                : `${
                    multi
                      ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px"><span class="pill ${
                          row?.completed ? "ok" : "acid"
                        }">${escapeHtml(row?.completed ? t("common.completed") : t("common.planned"))}</span></div>
                  `
                      : ""
                  }${mainCards
                    .map(
                      (m, i) => `<div class="main-session"${i ? ` style="margin-top:12px"` : ""}>
                    <div>
                      <div class="meta">
                        ${
                          multi
                            ? `<span class="pill acid">${escapeHtml(t("today.sessionNth", { n: i + 1 }))}</span>`
                            : `<span class="pill ${row?.completed ? "ok" : "acid"}">${
                                escapeHtml(row?.completed ? t("common.completed") : t("common.planned"))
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
                            )}" target="_blank" rel="noopener">${escapeHtml(t("common.openVideo"))}</a>`
                          : ""
                      }
                      ${multi ? "" : `<button class="btn" type="button" data-open="${dateStr}">${escapeHtml(t("today.changeOrExtra"))}</button>`}
                      ${multi ? "" : `<button class="btn danger" type="button" data-open="${dateStr}">${escapeHtml(t("common.rest"))}</button>`}
                    </div>
                  </div>`
                    )
                    .join("")}${
                    multi
                      ? `
                  <p style="margin:12px 0 0;font-size:13px;color:var(--muted)">${escapeHtml(t("today.multiSummary", { dur: fmtMin(mainsDurationSec(row)), n: mainCards.length }))}</p>
                  <div class="action-grid" style="margin-top:12px">
                    <button class="btn" type="button" data-open="${dateStr}">${escapeHtml(t("today.changeOrExtra"))}</button>
                    <button class="btn danger" type="button" data-open="${dateStr}">${escapeHtml(t("common.rest"))}</button>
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
                  </div>
                  ${rpePickerHtml(dateStr, state.data?.store?.days?.[dateStr]?.rpe)}`
            }
          </div>
          <div class="stack">
            <div class="card">
              <div class="card-head"><h3>${escapeHtml(t("today.progressTitle"))}</h3></div>
              ${progHtml}
            </div>
            <div class="card">
              <div class="card-head"><h3>${escapeHtml(t("today.upNext"))}</h3></div>
              <div class="timeline">${next || emptyLine(t("today.noUpNext"))}</div>
            </div>
            <div id="today-warmup-mount"></div>
          </div>
        </div>
      </div>`;

    bindOpen($("#view-today"));
    bindShareButtons($("#view-today"));
    bindRpeButtons($("#view-today"));
    renderTodayWarmupCard(row, isRest, mains);
    $$("[data-quick-complete]", $("#view-today")).forEach((btn) => {
      btn.onclick = async () => {
        if (state.busy) return;
        const r = dayMap()[btn.dataset.quickComplete];
        try {
          await runBusy(t("common.saving"), async () => {
            await patchDay(btn.dataset.quickComplete, { completed: !r?.completed });
            if (state.view === "today" && document.activeElement === document.body)
              $("#view-today [data-quick-complete]")?.focus();
            toast(t("today.updatedStatus"));
          });
        } catch (e) {
          toast(e.message);
        }
      };
    });
  }

  function timelineRow(row, content) {
    const weekday = fmtWeekday(row.date);
    return `<button class="tl-item" type="button" data-open="${row.date}">
      <time class="tl-date" datetime="${row.date}">${shortMd(row.date)}<small>${escapeHtml(weekday)}</small></time>
      <span class="tl-rail" aria-hidden="true"><i class="tl-dot ${row.kind === "rest" && !row.extrasOnly ? "rest" : ""}"></i></span>
      <span class="tl-body">${content}</span>
    </button>`;
  }

  function bindOpen(root) {
    $$("[data-open]", root).forEach((el) => {
      el.addEventListener("click", (e) => {
        if (el.dataset.dragging === "1") return;
        openDrawer(el.dataset.open, el);
      });
    });
  }

  /**
   * 编排相关的写请求都走这里：发一次、换掉整份 state、重画。
   *
   * `PATCH /api/settings`、`PATCH /api/playlists/{pid}` 返回的都是完整的 state payload，
   * 和 `/api/days/*` 一样，所以前端不需要自己算结果。
   */
  async function planApi(path, method, body) {
    state.data = await api(path, { method, body: JSON.stringify(body || {}) });
    state.orderDraft = null;
    state.modeDraft = null;
    state.planManual = false;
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
        const p = rec.plan;
        if (!p || !p.settled) return false;
        return (
          p.kind !== "empty" ||
          !!((p.slots || []).length || rec.completed || rec.note || (rec.extras || []).length)
        );
      })
      .sort();
  }

  function playlists() {
    return state.data.store.library?.playlists || {};
  }

  /** 片单在排课卡上的名字：用户起的短名字，没起就把 YouTube 全名截断。 */
  function playlistName(pid) {
    return displayNameOf(playlists()[pid]) || pid;
  }

  function currentOrder() {
    return state.orderDraft || state.data.store.settings.playlistOrder || [];
  }

  /** 跟练中的片单（P6）：排课卡上能摆进排列的只有它们。 */
  function followedPlaylists() {
    return Object.values(playlists()).filter((p) => p.following);
  }

  /**
   * 现在选的是哪一档排课模式。
   *
   * **前四档是从 `playlistOrder` 认出来的，第五档是存下来的**：「轮流来 / 偏重一个 /
   * 只练一个 / 自己排」全是同一个排列的不同摆法，认一次是纯函数，多存一份就会对不上。
   * 「一个练完再练下一个」换的是**取课规则本身**，排列里没有能编码它的位置，所以它是
   * `settings.scheduleMode`。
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

  /** 把一份排列念出来：FORGE 第1节 → HIIT 第1节 → FORGE 第2节 … */
  function orderExample(order) {
    if (!order.length) return "";
    const nth = {};
    return (
      order
        .slice(0, 5)
        .map((pid) => {
          nth[pid] = (nth[pid] || 0) + 1;
          return t("plan.exampleSession", { name: playlistName(pid), n: nth[pid] });
        })
        .join(" → ") + " → …"
    );
  }

  /**
   * 「一个练完再练下一个」的例子。片单练完会自动从头再来（P6 spec §9 第 3 条），所以
   * 念的是「每节练一次，轮着来」，而不是「前 5 格」。
   */
  function sequentialExample(order) {
    const uniq = [...new Set(order)];
    if (!uniq.length) return "";
    if (uniq.length === 1) return t("plan.seqSingle", { name: playlistName(uniq[0]) });
    return (
      uniq
        .slice(0, 3)
        .map((pid) => t("plan.seqEach", { name: playlistName(pid) }))
        .join(" → ") + " → …"
    );
  }

  /**
   * 「排课」卡：从哪天开始 + 怎么轮着来。
   *
   * **这张卡的措辞是它的功能的一部分。** P4-C 那一版用的是数据模型里的词
   * （「编排」「轮转顺序」「遍」「轨道」），用户的原话是「即使是我，我都没看懂
   * 你的备注及应该如何操作」。所以这里一律说人话，每个选项都带一个**用真实片单名字
   * 写出来的例子**。P6 删了轨道和课表：参与排课的是片库里开着跟练的片单。
   */
  function arrangeCardHtml() {
    const settings = state.data.store.settings;
    const order = currentOrder();
    // 只换模式、一格排列都没动，也得让「保存」亮起来——第五档和第一档的排列恰好是
    // 同一份，只看 `orderDraft` 会把它当成「没改」。
    const dirty =
      !!state.orderDraft ||
      (!!state.modeDraft && state.modeDraft !== (settings.scheduleMode || "rotate"));

    const addable = followedPlaylists();
    const mode = orderMode(order);
    const modes = modeOptionsHtml(order, mode, addable);
    const now = mode === "sequential" ? sequentialExample(order) : orderExample(order);

    return `
      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h2>${escapeHtml(t("plan.arrangeTitle"))}</h2></div>
        <p class="note">${t("plan.arrangeNote")}</p>

        <h3 style="margin:16px 0 6px">${escapeHtml(t("plan.step1"))}</h3>
        ${startDateStepHtml(settings)}

        <details class="rotation-step" id="rotation-step" ${
          state.rotationOpen ?? (rotationHintDue() || dirty || mode === "manual")
            ? "open"
            : ""
        }>
          <summary>
            <h3 style="margin:18px 0 6px">${escapeHtml(t("plan.step2"))}</h3>
            ${
              order.length
                ? `<p class="note">${t("plan.currentOrder", { example: escapeHtml(now) })}</p>`
                : `<p class="note">${escapeHtml(t("plan.noOrder"))}</p>`
            }
          </summary>
          ${
            rotationHintDue()
              ? `<p class="note" style="border-color:var(--acid)">${escapeHtml(t("plan.rotationHint"))}</p>`
              : ""
          }
          ${modes}
          <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:10px">
            <button class="btn primary" type="button" id="order-save" ${
              dirty ? "" : "disabled"
            }>${escapeHtml(t("plan.saveOrder"))}</button>
            <button class="btn ghost" type="button" id="order-reset" ${
              dirty ? "" : "hidden"
            }>${escapeHtml(t("plan.resetOrder"))}</button>
          </div>
        </details>
      </div>`;
  }

  /**
   * 这一次要不要把「怎么轮着来」主动展开（P6 spec §6.1）。
   *
   * **不做一步一步的引导流程**：打开就能用（默认轮流来），想改随时去排课。只有
   * **第一次**出现两个以上跟练中片单的时候展开一次——一个片单的时候没什么可轮的，
   * 展开只是多一屏要读的东西。展开过就把记号存回服务端（`settings.rotationHintSeen`），
   * 之后这一步默认收起来，点一下标题就能打开。
   */
  function rotationHintDue() {
    return (
      followedPlaylists().length > 1 &&
      !state.data.store.settings.rotationHintSeen
    );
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
        <p class="note" style="margin:0">${t("plan.startFixed", { date: start })}</p>
        <details class="note" style="margin:6px 0 0">
          <summary style="cursor:pointer;opacity:.75">${escapeHtml(t("plan.startWhy"))}</summary>
          <div style="margin:4px 0 0">${escapeHtml(t("plan.startWhyBody"))}</div>
        </details>`;
    }
    /* 没锁：真能改的时候才给控件 */
    return `
      <div class="import-box">
        <input id="plan-start-date" type="date" value="${start}" />
        <button class="btn" type="button" id="plan-start-save">${escapeHtml(t("common.save"))}</button>
      </div>
      <p class="note">${escapeHtml(t("plan.startFree"))}</p>`;
  }

  /**
   * 五种排课模式，每种都用**当前真实的片单名字**举个例子。
   *
   * 前四种是同一个排列（`playlistOrder`）的不同摆法，引擎按**位置**轮转。第五种「一个
   * 练完再练下一个」换的是取课规则（`settings.scheduleMode = "sequential"`）：先练当前
   * 这一遍最少的那个片单，一遍练完再换下一个（`app/schedule.py` 的 `build_forward_schedule`）。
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
              ? `<div class="note" style="margin:4px 0 0;opacity:.8">${escapeHtml(t("plan.examplePrefix", { sample }))}</div>`
              : ""
          }
        </div>
      </label>`;

    return `
      <div class="mode-list">
        ${card("rotate", t("plan.modeRotate"), t("plan.modeRotateDesc"),
               orderExample(rotate))}
        ${
          ids.length > 1
            ? card("weighted", t("plan.modeWeighted"), t("plan.modeWeightedDesc", { name: playlistName(lead) }),
                   orderExample(weighted))
            : ""
        }
        ${
          ids.length > 1
            ? card(
                "sequential",
                t("plan.modeSeq"),
                t("plan.modeSeqDesc", { first: playlistName(lead), second: playlistName(rest[0]) }),
                sequentialExample([lead, ...rest])
              )
            : ""
        }
        ${card("single", t("plan.modeSingle"), t("plan.modeSingleDesc", { name: playlistName(lead) }),
               orderExample(single))}
        ${card("manual", t("plan.modeManual"), t("plan.modeManualDesc"), "")}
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
                  playlistName(t.id)
                )}</option>`
            )
            .join("")}
        </select>
        <button class="btn ghost" type="button" id="order-add-btn">${escapeHtml(t("plan.addDay"))}</button>
      </div>`;
  }

  function manualOpen() {
    return state.planManual === true;
  }

  function chipsHtml(order) {
    if (!order.length) return `<p class="note">${escapeHtml(t("plan.chipsEmpty"))}</p>`;
    return order
      .map(
        (pid, i) => `
        <span class="order-chip" data-chip="${i}">
          <b>${escapeHtml(playlistName(pid))}</b>
          <button class="btn ghost" type="button" data-chip-act="left" data-chip-i="${i}"
                  title="${escapeHtml(t("plan.chipLeft"))}" ${i === 0 ? "disabled" : ""}>←</button>
          <button class="btn ghost" type="button" data-chip-act="right" data-chip-i="${i}"
                  title="${escapeHtml(t("plan.chipRight"))}" ${i === order.length - 1 ? "disabled" : ""}>→</button>
          <button class="btn ghost" type="button" data-chip-act="dup" data-chip-i="${i}"
                  title="${escapeHtml(t("plan.chipDup"))}">＋</button>
          <button class="btn ghost" type="button" data-chip-act="del" data-chip-i="${i}"
                  title="${escapeHtml(t("plan.chipDel"))}">✕</button>
        </span>`
      )
      .join("");
  }

  function bindArrangeCard() {
    const root = $("#view-plan");
    // 认这张卡本身，**不要**认 `#plan-start-date`：开练日锁住之后那个输入框
    // 根本不渲染（`startDateStepHtml`），拿它当判据会让整张卡一个按钮都不绑
    // ——排课模式、顺序、队列编辑器全变成点了没反应的死按钮，还不报错。
    if (!root || !$("#order-save", root)) return;

    const step = $("#rotation-step", root);
    if (step) {
      step.addEventListener("toggle", () => {
        state.rotationOpen = step.open;
      });
      // 主动展开过了就记下来，别每次进排课页都弹。记号存服务端（这台设备之外也算数），
      // 存不上就算了：下次再展开一次，比让这一页报错强。
      if (rotationHintDue())
        api("/api/settings", {
          method: "PATCH",
          body: JSON.stringify({ rotationHintSeen: true }),
        })
          .then((data) => {
            state.data = data;
          })
          .catch(() => {});
    }

    const startSave = $("#plan-start-save", root);
    if (startSave)
      startSave.onclick = async () => {
        const value = $("#plan-start-date", root).value;
        if (!value) return toast(t("plan.startNeedDate"));
        try {
          await planApi("/api/settings", "PATCH", { startDate: value });
          toast(t("plan.startSaved"));
        } catch (e) {
          toast(e.message);
        }
      };

    $$("input[name=plan-mode]", root).forEach((radio) => {
      radio.onchange = () => {
        const ids = followedPlaylists().map((p) => p.id);
        const order = currentOrder();
        const lead = order[0] && ids.includes(order[0]) ? order[0] : ids[0];
        const pick = radio.value;
        state.planManual = pick === "manual";
        // 前四档改的是排列，第五档改的是 `scheduleMode`。两个字段都得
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
          playlistOrder: currentOrder(),
          scheduleMode: scheduleMode(),
        });
        toast(t("plan.orderSaved"));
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
        const manual = !!r && isManualDate(ds);
        let cls = "day-cell";
        if (isToday) cls += " today";
        const extrasOnly = !!r?.extrasOnly;
        if (r?.kind === "rest" && !extrasOnly) cls += " rest";
        if (r?.completed) cls += " done";
        if (!r) cls += " muted";
        // Desktop with fine pointer: HTML5 drag. Touch uses the 交换 button.
        // 已经过去的日子不能交换（P5-A），所以不给拖。
        const draggable = !!r && !r.settled && !isCoarsePointer();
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
          <div class="day-head"><span class="day-num">${dayNum}</span>${
            manual ? `<span class="day-manual">${escapeHtml(t("common.manualPinned"))}</span>` : ""
          }</div>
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
        (r) => timelineRow(r, `
          <strong>${
            r.extrasOnly
              ? escapeHtml(t("common.extraDay"))
              : r.kind === "rest"
                ? escapeHtml(t("common.rest")) + " · " + escapeHtml(fmtRestReason(r.restReason))
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <span class="tl-desc">${
            r.extrasOnly
              ? `${extrasOnlyNote(r)} · ${escapeHtml(extrasSummary(r))}`
              : (r.kind === "rest"
                  ? escapeHtml(t("today.noPlanDay"))
                  : escapeHtml(mainsTitles(r)).slice(0, 80) +
                    (mainsDurationLabel(r) != null ? ` · ${mainsDurationLabel(r)}` : "")) +
                ((r.extras || []).length ? ` · ${escapeHtml(t("plan.extrasMore", { n: r.extras.length }))}` : "")
          }</span>`)
      )
      .join("");

    const touchHelp = isCoarsePointer() ? t("plan.touchHelp") : t("plan.desktopHelp");

    $("#view-plan").innerHTML = `
      <div class="topbar">
        <div>
          <h1>${escapeHtml(t("plan.title"))}</h1>
          <p>${escapeHtml(touchHelp)}</p>
        </div>
      </div>
      <div class="card" style="margin-bottom:16px">
        <div class="cal-toolbar">
          <div class="month">${escapeHtml(fmtMonthYear(year, month))}</div>
          <div class="top-actions cal-nav-actions">
            <button class="btn ghost" type="button" id="cal-prev">${escapeHtml(t("plan.prevMonth"))}</button>
            <button class="btn ghost" type="button" id="cal-today">${escapeHtml(t("plan.thisMonth"))}</button>
            <button class="btn ghost" type="button" id="cal-next">${escapeHtml(t("plan.nextMonth"))}</button>
            <button class="btn ${state.swapMode ? "swap-on" : "ghost"}" type="button" id="swap-toggle" aria-pressed="${
              state.swapMode ? "true" : "false"
            }">${escapeHtml(state.swapMode ? t("swap.btnOn") : t("swap.btn"))}</button>
            <button class="btn ghost" type="button" id="swap-cancel" ${state.swapMode ? "" : "hidden"}>${escapeHtml(t("common.cancel"))}</button>
          </div>
        </div>
        <p id="swap-hint" class="swap-hint" ${state.swapMode ? "" : "hidden"}>${
          state.swapPick
            ? escapeHtml(t("swap.hintPicked", { date: shortMd(state.swapPick) }))
            : state.swapMode
              ? escapeHtml(t("swap.hintEmpty"))
              : ""
        }</p>
        <div class="cal-grid${state.swapMode ? " swap-mode" : ""}" id="cal-grid">
          ${t("plan.dow").split(",").map((d) => `<div class="cal-dow">${escapeHtml(d)}</div>`).join("")}
          ${calHtml}
        </div>
        <p class="cal-legend">${escapeHtml(t("plan.legend"))}</p>
      </div>
      ${arrangeCardHtml()}
      <div class="card">
        <h2>${escapeHtml(t("plan.monthListTitle", { month: fmtMonthYear(year, month) }))}</h2>
        <div class="timeline">${
          list ||
          `<p class="note" style="padding:12px 0">${escapeHtml(t("plan.monthEmpty"))}</p>`
        }</div>
      </div>`;

    bindOpen($("#view-plan"));
    bindCalInteractions();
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
      $("#cal-prev").focus();
    };
    $("#cal-next").onclick = () => {
      state.calMonth += 1;
      if (state.calMonth > 11) {
        state.calMonth = 0;
        state.calYear += 1;
      }
      state.calFollowToday = isCalOnTodayMonth();
      renderPlan();
      $("#cal-next").focus();
    };
    $("#cal-today").onclick = () => {
      syncCalToToday();
      renderPlan();
      $("#cal-today").focus();
    };
    $("#swap-toggle").onclick = () => {
      if (state.swapMode) exitSwapMode(t("swap.exitToast"));
      else enterSwapMode();
    };
    $("#swap-cancel").onclick = () => {
      exitSwapMode(t("swap.exitToast"));
      $("#swap-toggle").focus();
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
          openDrawer(ds, el);
          return;
        }
        if (isSettledDate(ds)) {
          toast(t("swap.settledToast"));
          return;
        }
        if (!state.swapPick) {
          setSwapPick(ds);
          toast(t("swap.pickFirst", { date: shortMd(ds) }));
          return;
        }
        if (state.swapPick === ds) {
          toast(t("swap.pickSame"));
          return;
        }
        const from = state.swapPick;
        const how = await askMove(from, ds);
        if (!how) {
          toast(t("swap.cancelled"));
          return;
        }
        moveDay(how, from, ds);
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
      el.addEventListener("drop", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.classList.remove("drag-over");
        const from = e.dataTransfer.getData("text/plain") || state.dragDate;
        const to = el.dataset.date;
        // 拖进来的不是日历上的某一天（比如一段随手选中的文字），不弹窗、也不吞下一下点击。
        if (!/^\d{4}-\d{2}-\d{2}$/.test(from || "")) return;
        if (isSettledDate(to)) {
          toast(t("swap.settledToast"));
          return;
        }
        if (!to || from === to) return;
        state._ignoreNextCalClick = true;
        const how = await askMove(from, to);
        // 放下那一下要是带出了一次 click，弹窗盖着、它落在遮罩上（askMove 不认没有按下的
        // click）；这个标记就没人消费，不清掉的话，选完之后点日历的下一下会被吞掉。
        state._ignoreNextCalClick = false;
        if (!how) {
          toast(t("swap.cancelled"));
          return;
        }
        moveDay(how, from, to);
      });
    });
  }

  const logStatuses = { get all() { return t("log.all"); }, get done() { return t("log.done"); }, get rest() { return t("log.rest"); }, get unfinished() { return t("log.unfinished"); } };

  function logStatus(row) {
    if (row.extrasOnly) return "done";
    if (row.kind === "rest") return "rest";
    return row.completed ? "done" : "unfinished";
  }

  function logRow(r) {
    const status = logStatus(r);
    const tone = { done: "ok", rest: "rest", unfinished: "ember" }[status];
    const extra = r.extrasOnly ? t("common.extraDay") : r.extras?.length ? t("log.extraCount", { n: r.extras.length }) : "";
    const rowHtml = timelineRow(r, `
            <span class="log-badges"><span class="pill ${tone}">${logStatuses[status]}</span>
              ${extra ? `<span class="pill sky">${extra}</span>` : ""}</span>
            <strong>${
              r.extrasOnly
                ? escapeHtml((r.extras || []).length > 1 ? t("log.extraItems", { title: (r.extras || [])[0]?.title || t("common.extra"), n: r.extras.length }) : ((r.extras || [])[0]?.title || t("common.extra")))
                : r.kind === "rest"
                  ? escapeHtml(fmtRestReason(r.restReason))
                  : escapeHtml(mainsHeadline(r))
            }</strong>
            <span class="tl-desc">${
              r.extrasOnly
                ? escapeHtml(t("log.extraCounted", { note: extrasOnlyNote(r), summary: extrasSummary(r) }))
                : r.kind === "rest"
                  ? escapeHtml(t("today.noPlanDay"))
                  : escapeHtml(mainsTitles(r)) +
                    (mainsDurationSec(r) ? ` · ${fmtMin(mainsDurationSec(r))}` : "")
            }</span>`);
    if (status === "done" && modules().shareCard && window.DailyFitShare) {
      return `<div class="tl-row-share" style="display:flex;align-items:center;gap:8px">${rowHtml.replace('class="tl-item"', 'class="tl-item" style="flex:1;min-width:0"')}<button class="btn ghost" type="button" data-share-date="${escapeHtml(r.date)}" style="flex-shrink:0;padding:6px 10px;font-size:12px">${escapeHtml(t("log.shareShort"))}</button></div>`;
    }
    return rowHtml;
  }

  function renderLog() {
    const root = $("#view-log");
    const history = schedule().filter((r) => r.date <= state.data.today).reverse();
    const months = [...new Set(history.map((r) => r.date.slice(0, 7)))];
    if (!months.includes(state.logMonth)) state.logMonth = null;
    const month = state.logMonth || months[0];
    root.innerHTML = `
      <div class="topbar">
        <div><h1>${escapeHtml(t("log.title"))}</h1><p>${escapeHtml(t("log.subtitle"))}</p></div>
      </div>
      <div class="card">${months.length ? `
        <div class="log-toolbar">
          <label>${escapeHtml(t("log.monthLabel"))} <select id="log-month">${months.map((key) =>
            `<option value="${key}" ${key === month ? "selected" : ""}>${escapeHtml(fmtMonthLong(key))}</option>`
          ).join("")}</select></label>
          <div class="log-filters" role="group" aria-label="${escapeHtml(t("log.statusAria"))}">${Object.entries(logStatuses).map(([key, label]) =>
            `<button class="btn" type="button" data-log-status="${key}">${label}</button>`
          ).join("")}</div>
        </div>
        <p class="log-count" role="status"></p><div class="timeline"></div>`
        : emptyLine(t("log.empty"))}</div>`;
    if (!months.length) return;
    const select = $("#log-month", root);
    const filters = $$("[data-log-status]", root);
    const results = $(".timeline", root);
    function updateResults() {
      const rows = history.filter((r) => r.date.startsWith(select.value) &&
        (state.logStatus === "all" || logStatus(r) === state.logStatus));
      filters.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.logStatus === state.logStatus)));
      $(".log-count", root).textContent = t("log.countSummary", { month: select.selectedOptions[0].textContent, status: logStatuses[state.logStatus], n: rows.length });
      results.innerHTML = rows.map(logRow).join("") || emptyLine(t("log.monthEmpty"));
      bindOpen(results);
      bindShareButtons(results);
    }
    select.onchange = () => {
      state.logMonth = select.value;
      updateResults();
    };
    filters.forEach((b) => {
      b.onclick = () => {
        state.logStatus = b.dataset.logStatus;
        updateResults();
      };
    });
    updateResults();
  }

  /**
   * 回顾页新加的四块（P7-B，P7 spec §4.1）。
   *
   * **四块的每一个数都来自 `state.data.reviewStats`，这里一个都不算。** 服务端
   * （`app/schedule.py` 的 `review_stats`）算好放进 payload：前端再算一份就是第二
   * 套口径，这个项目在 `PROVIDERS` 表和短名字映射表上各漂开过一次。所以下面只有
   * 取值、排版和空状态，没有任何一个 `for` 循环在数日子。
   */
  function md(date) {
    return String(date || "").slice(5).replace("-", "/");
  }

  function span(a, b) {
    return a === b ? md(a) : `${md(a)} – ${md(b)}`;
  }

  function emptyLine(text) {
    return `<p class="review-empty">${escapeHtml(text)}</p>`;
  }

  function reviewPlaylistsHtml(rows) {
    const body = rows
      .map(
        (r) => `<div class="fact-row">
          <strong class="fact-name">${escapeHtml(r.name)}</strong>
          <span class="fact-num">${fmtDuration(r.durationSec)}</span>
          <span class="fact-meta">${escapeHtml(t("review.playlistsMeta", { round: roundText(r), courses: r.courses, sessions: r.sessions }))}${r.following ? escapeHtml(t("review.followingTag")) : ""}</span>
        </div>`
      )
      .join("");
    return `<div class="card">
      <div class="card-head"><h2>${escapeHtml(t("review.playlistsTitle"))}</h2></div>
      ${body || emptyLine(t("review.playlistsEmpty"))}
    </div>`;
  }

  function reviewRoundsHtml(rows) {
    // 「一遍 = 片单里每一节都至少练过一次」（P5-A3，用户定的）——和进度卡、
    // 首页「这一遍还剩」是同一个「遍」，不是第二个要学的词。
    const shown = rows.slice(0, 12);
    const body = shown
      .map(
        (r) => `<div class="fact-row">
          <strong class="fact-name">${escapeHtml(r.name)} <span class="fact-dim">${escapeHtml(t("review.roundsNth", { n: r.round }))}</span></strong>
          <span class="fact-num">${escapeHtml(t("common.days", { n: r.days }))}</span>
          <span class="fact-meta">${escapeHtml(t("review.roundsMeta", { span: span(r.start, r.end), n: r.practiceDays }))}</span>
        </div>`
      )
      .join("");
    const more =
      rows.length > shown.length
        ? `<p class="review-empty">${escapeHtml(t("review.roundsMore", { n: rows.length - shown.length }))}</p>`
        : "";
    return `<div class="card">
      <div class="card-head"><h2>${escapeHtml(t("review.roundsTitle"))}</h2></div>
      ${body || emptyLine(t("review.roundsEmpty"))}
      ${more}
    </div>`;
  }

  function reviewStreakHtml(s) {
    if (!s.practiceDays) {
      return `<div class="card review-streak">
        <div class="card-head"><h2>${escapeHtml(t("review.streakTitle"))}</h2></div>
        ${emptyLine(t("review.streakEmpty"))}
      </div>`;
    }
    const cur = s.current.days
      ? span(s.current.start, s.current.end)
      : t("review.streakLastDay", { date: md(s.lastDay) });
    return `<div class="card review-streak">
      <div class="card-head"><h2>${escapeHtml(t("review.streakTitle"))}</h2></div>
      <div class="grid-3">
        <div class="stat">
          <div class="label">${escapeHtml(t("review.streakCurrent"))}</div>
          <div class="value" style="font-size:28px">${escapeHtml(t("common.days", { n: s.current.days }))}</div>
          <div class="sub">${escapeHtml(cur)}</div>
        </div>
        <div class="stat">
          <div class="label">${escapeHtml(t("review.streakLongest"))}</div>
          <div class="value" style="font-size:28px;color:var(--sky)">${escapeHtml(t("common.days", { n: s.longest.days }))}</div>
          <div class="sub">${escapeHtml(span(s.longest.start, s.longest.end))}</div>
        </div>
        <div class="stat">
          <div class="label">${escapeHtml(t("review.streakTotal"))}</div>
          <div class="value" style="font-size:28px">${escapeHtml(t("common.days", { n: s.practiceDays }))}</div>
          <div class="sub">${escapeHtml(t("review.streakSince", { date: md(s.firstDay) }))}</div>
        </div>
      </div>
      <p class="review-note">${escapeHtml(t("review.streakNote"))}</p>
    </div>`;
  }

  function reviewGapsHtml(gaps) {
    const shown = gaps.slice(0, 12);
    const body = shown
      .map(
        (g) => `<div class="gap-row">
          <span class="gap-span">${escapeHtml(span(g.start, g.end))}</span>
          <span class="gap-days">${escapeHtml(t("common.days", { n: g.days }))}</span>
          <span class="gap-note">${escapeHtml(g.restDays ? t("review.gapsRest", { n: g.restDays }) : t("review.gapsNoRecord"))}${g.open ? escapeHtml(t("review.gapsToYesterday")) : ""}</span>
        </div>`
      )
      .join("");
    const more =
      gaps.length > shown.length
        ? `<p class="review-empty">${escapeHtml(t("review.gapsMore", { n: gaps.length - shown.length }))}</p>`
        : "";
    return `<div class="card">
      <div class="card-head"><h2>${escapeHtml(t("review.gapsTitle"))}</h2></div>
      ${body || emptyLine(t("review.gapsEmpty"))}
      ${more}
    </div>`;
  }

  function renderReview() {
    const today = state.data.today;
    const weeks = (state.data.reviewWeeks || []).map((w) => {
      const ongoing = w.weekStart <= today && today <= w.weekEnd;
      return { ...w, ongoing, label: ongoing ? t("review.thisWeekShort") : w.label };
    });
    const months = state.data.reviewMonths || [];
    // 连续天数 / 片单合计 / 一遍的起止 / 断档段：服务端算好的，前端只排版（见上面那段注释）。
    const stats = state.data.reviewStats || {};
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
        : (r.extras || []).flatMap((ex) => (ex.keywords || []).map(fmtKeyword));
      for (const k of kws) heat[k] = (heat[k] || 0) + 1;
    }
    const tags =
      Object.entries(heat)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 12)
        .map(([k, n]) => `<span>${escapeHtml(k)}<em>${n}</em></span>`)
        .join("") || `<span style="color:var(--faint)">${escapeHtml(t("review.keywordsEmpty"))}</span>`;

    const last5 = weeks.slice(-5);
    const cols = weeks
      .map((w) => {
        const hs = ((w.sessions || 0) / maxS) * 100;
        const hd = ((w.durationSec || 0) / maxD) * 100;
        const tip = `${w.label}: ${t("common.times", { n: w.sessions || 0 })} · ${fmtDuration(w.durationSec || 0, unit)}`;
        return `<div class="col${w.ongoing ? " ongoing" : ""}" title="${escapeHtml(tip)}">
          <div class="pair">
            <i class="bar-count" style="height:${hs}%"></i>
            <i class="bar-dur" style="height:${hd}%"></i>
          </div>
          <span>${w.ongoing ? escapeHtml(t("review.ongoing")) : escapeHtml(w.label)}</span>
          <em>${fmtDuration(w.durationSec || 0, unit)}</em>
        </div>`;
      })
      .join("");

    const week5Rows = last5
      .map((w) => {
        return `<div class="week5-row">
          <strong>${escapeHtml(w.label)}</strong>
          <span class="muted">${w.ongoing ? `${escapeHtml(span(w.weekStart, today))} · ${escapeHtml(t("review.ongoing"))}` : escapeHtml(weekSpan(w))}</span>
          <span>${escapeHtml(t("common.times", { n: w.sessions || 0 }))}</span>
          <span class="num">${fmtDuration(w.durationSec || 0, unit)}</span>
        </div>`;
      })
      .join("");

    const vids = Object.values(state.data.store.library?.videos || {});
    const missingDuration = vids.filter((v) => v.durationSec == null);
    const rangeLabel =
      state.reviewRangeStart && state.reviewRangeEnd
        ? `${state.reviewRangeStart.replace(/-/g, "/")} – ${state.reviewRangeEnd.replace(/-/g, "/")}`
        : t("review.pickDate");

    $("#view-review").innerHTML = `
      <div class="topbar">
        <div>
          <h1>${escapeHtml(t("review.title"))}</h1>
          <p>${escapeHtml(t("review.subtitle", { known: vids.length - missingDuration.length, total: vids.length }))}</p>
        </div>
        <div class="top-actions">
          <div class="unit-toggle" role="group" aria-label="${escapeHtml(t("review.unitAria"))}">
            <button class="btn ${unit === "min" ? "primary" : ""}" type="button" data-unit="min" aria-pressed="${unit === "min"}">${escapeHtml(t("review.unitMin"))}</button>
            <button class="btn ${unit === "h" ? "primary" : ""}" type="button" data-unit="h" aria-pressed="${unit === "h"}">${escapeHtml(t("review.unitHour"))}</button>
          </div>
          ${missingDuration.length ? `<button class="btn" type="button" id="enrich-all" ${state.enrichingDurations ? "disabled" : ""}>${escapeHtml(state.enrichingDurations ? t("review.enriching") : t("review.enrichBtn", { n: missingDuration.length }))}</button>` : ""}
        </div>
      </div>
      <div id="review-heatmap-mount" style="margin-bottom:16px"></div>
      <div id="review-muscles-mount" style="margin-bottom:16px"></div>
      <div id="review-coach-mount" style="margin-bottom:16px"></div>
      <div id="review-bodyweight-mount" style="margin-bottom:16px"></div>
      <div class="card dur-board">
        <div class="card-head"><h2>${escapeHtml(t("review.durBoard"))}</h2></div>
        <div class="grid-3">
          <div class="stat">
            <div class="label">${escapeHtml(t("review.thisWeek"))}</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisWeek.durationSec || 0, unit)}</div>
            <div class="sub">${thisWeek.weekStart ? span(thisWeek.weekStart, today) : ""}</div>
          </div>
          <div class="stat">
            <div class="label">${escapeHtml(t("review.thisMonth"))}</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisMonth.durationSec || 0, unit)}</div>
            <div class="sub">${thisMonth.start ? span(thisMonth.start, today) : ""}</div>
          </div>
          <div class="stat">
            <div class="label">${escapeHtml(t("review.selectedRange"))}</div>
            <div class="value" style="font-size:28px;color:var(--acid)">${fmtDuration(rangeSec, unit)}</div>
            <div class="sub">${escapeHtml(rangeLabel)}</div>
          </div>
        </div>
        <div class="range-row">
          <label>${escapeHtml(t("review.from"))} <input id="range-start" type="date" value="${escapeHtml(state.reviewRangeStart)}" /></label>
          <label>${escapeHtml(t("review.to"))} <input id="range-end" type="date" value="${escapeHtml(state.reviewRangeEnd)}" /></label>
        </div>
        <div class="week5-block">
          <div class="card-head" style="padding:0 0 8px">
            <h3>${escapeHtml(t("review.last5Weeks"))}</h3>
            <div style="display:flex;gap:8px">
              <span class="pill acid">${escapeHtml(t("review.sessionsPill"))}</span>
              <span class="pill sky">${escapeHtml(t("review.durationPill"))}</span>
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
            <h2>${escapeHtml(t("review.last12Weeks"))}</h2>
            <div style="display:flex;gap:8px">
              <span class="pill acid">${escapeHtml(t("review.sessionsPill"))}</span>
              <span class="pill sky">${escapeHtml(t("review.durationPill"))}</span>
            </div>
          </div>
          <div class="week-dual-chart">${cols}</div>
          <div class="week-dual-totals">
            <div class="stat" style="flex:1">
              <div class="label">${escapeHtml(t("review.total12Count"))}</div>
              <div class="value" style="font-size:28px">${totalS}</div>
            </div>
            <div class="stat" style="flex:1">
              <div class="label">${escapeHtml(t("review.total12Dur"))}</div>
              <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(totalD, unit)}</div>
            </div>
          </div>
        </div>
        <div class="stack">
          <div class="card">
            <h2>${escapeHtml(t("review.keywordsTitle"))}</h2>
            <div class="tag-cloud">${tags}</div>
          </div>
          <div class="card">
            <h2>${escapeHtml(t("review.rhythmTitle"))}</h2>
            <div class="grid-3">
              <div class="stat">
                <div class="label">${escapeHtml(t("review.restDays"))}</div>
                <div class="value" style="font-size:28px">${
                  schedule().filter((r) => r.kind === "rest" && !r.extrasOnly).length
                }</div>
              </div>
              <div class="stat">
                <div class="label">${escapeHtml(t("review.extrasCount"))}</div>
                <div class="value" style="font-size:28px;color:var(--sky)">${schedule().reduce(
                  (n, r) => n + (r.extras?.length || 0),
                  0
                )}</div>
              </div>
              <div class="stat">
                <div class="label">${escapeHtml(t("review.customCount"))}</div>
                <div class="value" style="font-size:28px;color:var(--ember)">${
                  Object.values(state.data.store.days || {}).filter((d) => d.plan?.kind === "custom")
                    .length
                }</div>
              </div>
            </div>
          </div>
        </div>
      </div>
      ${reviewStreakHtml(stats.streaks || {})}
      <div class="grid-2 review-facts">
        <div class="stack">
          ${reviewPlaylistsHtml(stats.playlists || [])}
          ${reviewRoundsHtml(stats.rounds || [])}
        </div>
        ${reviewGapsHtml(stats.gaps || [])}
      </div>`;

    const mods = modules();
    if (window.DailyFitViz) {
      const heatMount = $("#review-heatmap-mount");
      if (heatMount) {
        if (mods.heatmap) {
          heatMount.replaceChildren(
            window.DailyFitViz.renderHeatmapCard(state.data.reviewHeatmap, {
              endDate: today,
              onSelectDate: (ds) => openDrawer(ds),
            })
          );
        } else {
          heatMount.replaceChildren();
        }
      }
      const muscleMount = $("#review-muscles-mount");
      if (muscleMount) {
        if (mods.muscles) {
          muscleMount.replaceChildren(
            window.DailyFitViz.renderMuscleCard(state.data.reviewMuscles)
          );
        } else {
          muscleMount.replaceChildren();
        }
      }
    }
    renderCoachCard();
    renderBodyWeightCard();

    $$("[data-unit]", $("#view-review")).forEach((btn) => {
      btn.onclick = () => {
        state.reviewUnit = btn.dataset.unit === "h" ? "h" : "min";
        renderReview();
        $(`#view-review [data-unit="${state.reviewUnit}"]`).focus();
      };
    });
    const rangeStart = $("#range-start");
    const rangeEnd = $("#range-end");
    if (rangeStart) {
      rangeStart.onchange = () => {
        state.reviewRangeStart = rangeStart.value;
        renderReview();
        $("#range-start").focus();
      };
    }
    if (rangeEnd) {
      rangeEnd.onchange = () => {
        state.reviewRangeEnd = rangeEnd.value;
        renderReview();
        $("#range-end").focus();
      };
    }
    $("#enrich-all")?.addEventListener("click", async () => {
      if (state.enrichingDurations) return;
      state.enrichingDurations = true;
      const trigger = $("#enrich-all");
      trigger.disabled = true;
      trigger.textContent = t("review.enriching");
      try {
        // 「yt-dlp」是实现细节，而且今天多数时候根本不走它（配了
        // `YOUTUBE_API_KEY` 就走官方接口）。界面上说的是用户看得见的那件事。
        toast(t("review.enrichToast"));
        state.data = await api("/api/library/enrich-durations", {
          method: "POST",
          body: JSON.stringify({ videoIds: missingDuration.map((v) => v.id) }),
        });
        const s = state.data.enrichStats || {};
        toast(t("review.enrichDone", { ok: s.withDuration || 0, total: s.requested || 0 }));
      } catch (e) {
        toast(e.message);
      } finally {
        state.enrichingDurations = false;
        if (state.view === "review" && !$("#login-gate").classList.contains("show")) {
          const active = document.activeElement;
          renderReview();
          if (!active.isConnected || active === document.body) {
            const control = active.id ? document.getElementById(active.id)
              : active.dataset.unit && $(`[data-unit="${active.dataset.unit}"]`);
            (control || $("#enrich-all") || $(`[data-unit="${state.reviewUnit}"]`)).focus();
          }
        }
      }
    });
  }

  function bodyWeightSparklineSvg(entries) {
    const pts = (entries || []).filter((e) => e.weightKg != null);
    if (pts.length < 2) return "";
    const W = 520, H = 110, pad = 16;
    const vals = pts.map((p) => Number(p.weightKg));
    const minV = Math.min(...vals) - 0.5;
    const maxV = Math.max(...vals) + 0.5;
    const spanV = Math.max(0.1, maxV - minV);
    const xAt = (i) => pad + (i / (pts.length - 1)) * (W - pad * 2);
    const yAt = (v) => pad + (H - pad * 2) - ((v - minV) / spanV) * (H - pad * 2);
    const rawLine = pts.map((p, i) => `${xAt(i).toFixed(1)},${yAt(Number(p.weightKg)).toFixed(1)}`).join(" ");
    const avgPts = pts
      .map((p, i) => (p.rolling7dWeightKg != null ? `${xAt(i).toFixed(1)},${yAt(Number(p.rolling7dWeightKg)).toFixed(1)}` : null))
      .filter(Boolean)
      .join(" ");
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:110px;display:block;margin-top:10px" role="img" aria-label="${escapeHtml(t("review.bwChartAria"))}">
      <polyline fill="none" stroke="var(--line-strong)" stroke-width="1.5" points="${rawLine}" />
      ${avgPts ? `<polyline fill="none" stroke="var(--acid)" stroke-width="2.2" points="${avgPts}" />` : ""}
      ${pts.map((p, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yAt(Number(p.weightKg)).toFixed(1)}" r="3" fill="var(--acid)"><title>${escapeHtml(p.date)}: ${p.weightKg} kg</title></circle>`).join("")}
    </svg>`;
  }

  async function renderBodyWeightCard() {
    const mount = $("#review-bodyweight-mount");
    if (!mount) return;
    if (!modules().bodyWeight) {
      mount.replaceChildren();
      return;
    }
    if (state.demoMode) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.bwTitle"))}</h2></div><p class="review-empty">${escapeHtml(t("review.bwDemo"))}</p></div>`;
      return;
    }
    if (!state.bodyMetrics) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.bwTitle"))}</h2></div><p class="review-empty">${escapeHtml(t("common.loading"))}</p></div>`;
      try {
        state.bodyMetrics = await api("/api/metrics?days=90");
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.bwTitle"))}</h2></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    const m = state.bodyMetrics || { entries: [], summary: {} };
    const s = m.summary || {};
    const today = todayDateStr();
    const d7 = s.delta7dWeightKg;
    const d7Str = d7 == null ? "—" : `${d7 > 0 ? "+" : ""}${d7} kg`;
    mount.innerHTML = `<div class="card">
      <div class="card-head"><h2>${escapeHtml(t("review.bwTitle"))}</h2><span class="pill acid">${escapeHtml(t("review.bwAvgPill"))}</span></div>
      <div class="grid-3">
        <div class="stat"><div class="label">${escapeHtml(t("review.bwLatest"))}</div><div class="value" style="font-size:24px">${s.latestWeightKg != null ? `${s.latestWeightKg} kg` : "—"}</div></div>
        <div class="stat"><div class="label">${escapeHtml(t("review.bwAvg"))}</div><div class="value" style="font-size:24px;color:var(--sky)">${s.latestRolling7dWeightKg != null ? `${s.latestRolling7dWeightKg} kg` : "—"}</div></div>
        <div class="stat"><div class="label">${escapeHtml(t("review.bwDelta"))}</div><div class="value" style="font-size:24px">${escapeHtml(d7Str)}</div></div>
      </div>
      ${bodyWeightSparklineSvg(m.entries)}
      <form class="bw-form" id="bw-form">
        <label>${escapeHtml(t("review.bwDate"))}<input id="bw-date" type="date" value="${escapeHtml(today)}" required /></label>
        <label>${escapeHtml(t("review.bwWeight"))}<input id="bw-weight" type="number" step="0.1" min="20" max="300" placeholder="${escapeHtml(t("review.bwWeightPh"))}" /></label>
        <label>${escapeHtml(t("review.bwFat"))}<input id="bw-fat" type="number" step="0.1" min="3" max="60" placeholder="${escapeHtml(t("review.bwFatPh"))}" /></label>
        <button class="btn primary" type="submit">${escapeHtml(t("review.bwSubmit"))}</button>
      </form>
    </div>`;
    $("#bw-form", mount)?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const ds = $("#bw-date", mount).value;
      const wVal = $("#bw-weight", mount).value.trim();
      const fVal = $("#bw-fat", mount).value.trim();
      if (!wVal && !fVal) return toast(t("review.bwNeedInput"));
      const body = {};
      if (wVal) body.weightKg = Number(wVal);
      if (fVal) body.bodyFat = Number(fVal);
      try {
        await api(`/api/metrics/${encodeURIComponent(ds)}`, { method: "PUT", body: JSON.stringify(body) });
        state.bodyMetrics = await api("/api/metrics?days=90");
        renderBodyWeightCard();
        toast(t("review.bwSaved"));
      } catch (e) {
        toast(e.message);
      }
    });
  }

  /**
   * 片库页的片单卡（P6 spec §6.1）：每个片单一张，「跟练」开关打开才排进日历。
   *
   * 没开跟练的片单也显示「第 N 遍 · x/y」：关掉跟练，练过的记录不会消失。
   * 空片单（一节课都没有）没有「一遍」可言，只显示节数。
   */
  /**
   * 片单卡上那张「这一遍练哪几节」的清单（P6 spec §5）。
   *
   * 顺序**和排课完全一样**（服务端 `playlist_sequence`，按标题里的 Day 数字），取消
   * 勾选的也留在原位——否则取消一节会让别的课在清单里跳位置，用户对不上自己刚点了哪个。
   *
   * **取不到标题的课要一眼看得见。** 线上 HIIT IT HARD 的第一节就是这种：片库里根本
   * 没有它的记录，日历上只能显示一串 id，而它照样会被排到课上。这里给它一句人话，
   * 让用户知道该不该取消勾选。
   */
  function courseChecklistHtml(card) {
    return (card.courses || [])
      .map((c) => {
        const day = c.dayLabel != null ? `Day ${c.dayLabel}` : "—";
        const title = c.titleMissing
          ? `<i style="color:var(--ember)">${escapeHtml(t("lib.titleMissing"))}</i>`
          : escapeHtml(c.title);
        return `
        <label class="course-pick${c.excluded ? " off" : ""}${
          c.titleMissing ? " missing" : ""
        }">
          <input type="checkbox" data-pick="${escapeHtml(c.id)}"
                 data-pl="${escapeHtml(card.id)}" ${c.excluded ? "" : "checked"} />
          <span><b>${day}</b> ${title}</span>
        </label>`;
      })
      .join("");
  }

  /**
   * 排顺序的草稿（P7-A，spec §3.3）：没在排就是 `null`。
   *
   * 初始值 = **屏幕上现在这张清单的顺序**，也就是服务端 `playlist_sequence` 排出来的
   * 那一份（没手动排过就是按 Day 数字）。spec 的原话是「初始值 = 当前按 Day 数字排出
   * 来的顺序」；照清单来是同一件事，而且多覆盖一种情况：已经手动排过一次、想再调。
   */
  function orderDraftOf(card) {
    return state.orderDrafts[card.id] || null;
  }

  function courseOrderHtml(card) {
    const draft = orderDraftOf(card);
    if (!draft) return "";
    const byId = Object.fromEntries((card.courses || []).map((c) => [c.id, c]));
    return draft
      .map((vid, i) => {
        const c = byId[vid] || { id: vid, title: "", titleMissing: true };
        const title = c.titleMissing
          ? `<i style="color:var(--ember)">${escapeHtml(t("lib.titleMissingShort"))}</i>`
          : escapeHtml(c.title);
        return `
        <div class="course-pick order${c.excluded ? " off" : ""}">
          <span class="order-tools">
            <button class="linkish" type="button" data-move="up"
                    data-pl="${escapeHtml(card.id)}" data-vid="${escapeHtml(vid)}"
                    ${i === 0 ? "disabled" : ""} title="${escapeHtml(t("lib.moveUp"))}">↑</button>
            <button class="linkish" type="button" data-move="down"
                    data-pl="${escapeHtml(card.id)}" data-vid="${escapeHtml(vid)}"
                    ${i === draft.length - 1 ? "disabled" : ""} title="${escapeHtml(t("lib.moveDown"))}">↓</button>
          </span>
          <span><b>${i + 1}.</b> ${title}</span>
        </div>`;
      })
      .join("");
  }

  /** 「上次检查：… · 移除 1 节 · 更新 3 节」（P7-A，spec §3.5 ③）。**绝不静默。** */
  function lastSyncLine(card) {
    const last = card && card.lastSync;
    if (!last) return "";
    const when = String(last.at || "").slice(0, 10) || t("lib.lastSyncJustNow");
    if (!last.ok) {
      return `<p class="note sync-bad" style="margin:6px 0 0">${escapeHtml(t("lib.lastSyncFail", { when, error: last.error || t("lib.lastSyncUnknown") }))}</p>`;
    }
    const bits = [];
    if (last.added) bits.push(t("lib.syncAdded", { n: last.added }));
    if (last.updated) bits.push(t("lib.syncUpdated", { n: last.updated }));
    if (last.recorded) bits.push(t("lib.syncRecorded", { n: last.recorded }));
    if (last.removed) bits.push(t("lib.syncRemoved", { n: last.removed }));
    return `<p class="note" style="margin:6px 0 0">${escapeHtml(t("lib.lastSyncOk", { when }))} · ${escapeHtml(bits.length ? bits.join(" · ") : t("lib.lastSyncNone"))}</p>`;
  }

  /**
   * 同步的确认框（P7-A，spec §6.1）：**点下去之前把这次会改什么说清楚**。
   *
   * 这是全站唯一一个会删数据的操作，所以它是两步的：先 dry-run 拿一份计划画在这里，
   * 用户看过再点「就这么改」。没有这一步就没有「用户知道自己删了什么」。
   */
  function syncPlanHtml(pid) {
    const plan = state.syncPlans[pid];
    if (!plan) return "";
    const rows = [];
    (plan.removed || []).forEach((r) =>
      rows.push(`<li class="gone">${escapeHtml(t("lib.syncPlanRemoved", { title: (r.title || r.id).slice(0, 60) }))}<br/><span style="color:var(--faint)">${escapeHtml(t("lib.syncPlanRemovedSub"))}</span></li>`)
    );
    (plan.added || []).forEach((r) =>
      rows.push(`<li>${escapeHtml(t("lib.syncPlanAdded", { title: (r.title || r.id).slice(0, 60) }))}</li>`)
    );
    (plan.recorded || []).forEach((r) =>
      rows.push(`<li>${escapeHtml(t("lib.syncPlanRecorded", { title: (r.title || r.id).slice(0, 60) }))}</li>`)
    );
    (plan.updated || []).forEach((r) => {
      if (r.titleTo)
        rows.push(`<li>${escapeHtml(t("lib.syncPlanTitleTo", { title: String(r.titleTo).slice(0, 60) }))}</li>`);
      else rows.push(`<li>${escapeHtml(t("lib.syncPlanDurTo", { id: r.id, dur: fmtMin(r.durationTo) }))}</li>`);
    });
    if (plan.titleChanged)
      rows.push(`<li>${escapeHtml(t("lib.syncPlanRenamed", { title: plan.title }))}</li>`);

    return `
      <div class="sync-plan${plan.bulkRemoval ? " danger" : ""}">
        <p><b>${escapeHtml(t("lib.syncPlanTitle"))}</b></p>
        ${
          rows.length
            ? `<ul>${rows.join("")}</ul>`
            : `<p class="note">${escapeHtml(t("lib.syncPlanSame"))}</p>`
        }
        ${
          plan.bulkRemoval
            ? `<p class="note sync-bad">${escapeHtml(t("lib.syncPlanBulkWarn", { n: plan.removed.length, limit: plan.bulkRemovalLimit }))}</p>`
            : ""
        }
        <p class="note">${escapeHtml(t("lib.syncPlanKeepNote"))}</p>
        <div class="top-actions" style="margin-top:10px;gap:10px">
          ${
            rows.length
              ? `<button class="btn primary" type="button"
                   data-sync-apply="${escapeHtml(pid)}">${escapeHtml(t("lib.syncApplyBtn"))}</button>`
              : ""
          }
          <button class="btn ghost" type="button" data-sync-cancel="${escapeHtml(
            pid
          )}">${escapeHtml(rows.length ? t("lib.syncCancelBtn") : t("common.gotIt"))}</button>
        </div>
      </div>`;
  }

  function libraryPlaylistsHtml() {
    const cards = Object.fromEntries(
      (state.data.playlistProgress || []).map((c) => [c.id, c])
    );
    const list = Object.values(playlists());
    if (!list.length) return `<p class="review-empty">${escapeHtml(t("lib.empty"))}</p>`;
    return list
      .map((p) => {
        const card = cards[p.id];
        const on = !!p.following;
        const canSync = !isCustomPlaylist(p);
        const total = card ? card.totalCourses : new Set(p.videoIds || []).size;
        const picked = card ? card.total : total;
        const missing = card
          ? (card.courses || []).filter((c) => c.titleMissing && !c.excluded).length
          : 0;
        // 卡片平时只说四件事：叫什么、跟不跟练、第几遍、几节。改名是「想用的时候才
        // 找得到」的东西——一行常驻说明乘以四张卡就是四行噪音，而绝大多数时候
        // （名字已经起好了）它一个字的信息量都没有。
        // 只有一种情况值得主动说话：**没起名字，而全名长到日历格子放不下**。
        const tooLong = !p.displayName && shortName(p.title || "").length > CELL_NAME_MAX;
        const renaming = state.openRename.includes(p.id) || tooLong;
        return `
      <div class="track">
        <div class="track-top">
          <strong title="${escapeHtml(p.title || p.id)}">${escapeHtml(
            displayNameOf(p) || p.id
          )}</strong>
          <span class="track-tools">
            <button class="linkish" type="button" data-rename-open="${escapeHtml(p.id)}">${
              escapeHtml(renaming ? t("lib.collapse") : t("lib.rename"))
            }</button>
            ${canSync ? `<button class="linkish" type="button" data-sync="${escapeHtml(p.id)}">${escapeHtml(t("lib.sync"))}</button>` : ""}
            <label class="follow-switch${on ? " on" : ""}">
              <input type="checkbox" data-follow="${escapeHtml(p.id)}" ${on ? "checked" : ""} />
              <span>${escapeHtml(t("lib.follow"))}</span>
            </label>
          </span>
        </div>
        <div class="track-top" style="margin-top:6px">
          <span>${escapeHtml(card ? roundText(card) : t("lib.noCourses"))}</span>
          <span>${escapeHtml(t("lib.countSummary", { total, picked }))}</span>
        </div>
        ${card ? lastSyncLine(card) : ""}
        ${canSync ? syncPlanHtml(p.id) : ""}
        ${
          renaming
            ? `<div class="rename-row">
                 <input type="text" data-rename="${escapeHtml(p.id)}" maxlength="40"
                        value="${escapeHtml(p.displayName || "")}"
                        placeholder="${escapeHtml(shortName(p.title || ""))}" />
                 <button class="btn ghost" type="button" data-rename-save="${escapeHtml(
                   p.id
                 )}">${escapeHtml(t("lib.renameSave"))}</button>
               </div>${
                 tooLong
                   ? `<p class="note" style="margin:6px 0 0">${escapeHtml(t("lib.renameTooLong"))}</p>`
                   : ""
               }`
            : ""
        }
        ${
          card
            ? `<details class="picks" data-picks="${escapeHtml(p.id)}"${
                 state.openPicks.includes(p.id) || missing || orderDraftOf(card)
                   ? " open"
                   : ""
               }>
                 <summary>${escapeHtml(t("lib.picksSummary", { picked }))}${
                   card.manualOrder
                     ? `<span class="pill sky" style="margin-left:8px">${escapeHtml(t("lib.manualOrderPill"))}</span>`
                     : ""
                 }${
                   missing
                     ? `<span class="pill ember" style="margin-left:8px">${escapeHtml(t("lib.missingTitlePill", { n: missing }))}</span>`
                     : ""
                 }</summary>
                 <div class="picks-tools">
                   <button class="linkish" type="button" data-order-open="${escapeHtml(
                     p.id
                   )}">${escapeHtml(orderDraftOf(card) ? t("lib.orderCancel") : t("lib.orderEdit"))}</button>
                   ${
                     orderDraftOf(card)
                       ? `<button class="btn ghost" type="button" data-order-save="${escapeHtml(
                           p.id
                         )}">${escapeHtml(t("lib.orderSave"))}</button>`
                       : ""
                   }
                   ${
                     card.manualOrder && !orderDraftOf(card)
                       ? `<button class="linkish" type="button" data-order-reset="${escapeHtml(
                           p.id
                         )}">${escapeHtml(t("lib.orderReset"))}</button>`
                       : ""
                   }
                 </div>
                 <div class="course-picks">${
                   orderDraftOf(card)
                     ? courseOrderHtml(card)
                     : courseChecklistHtml(card)
                 }</div>
                 <p class="note" style="margin:8px 0 0">${
                   orderDraftOf(card)
                     ? t("lib.orderNote")
                     : escapeHtml(t("lib.picksNote"))
                 }</p>
               </details>`
            : ""
        }
      </div>`;
      })
      .join("");
  }

  function bindLibraryPlaylists(root) {
    $$("[data-follow]", root).forEach((box) => {
      box.onchange = async () => {
        const pid = box.dataset.follow;
        const on = box.checked;
        box.disabled = true;
        try {
          await planApi(`/api/playlists/${encodeURIComponent(pid)}`, "PATCH", {
            following: on,
          });
          if (!on) return toast(t("lib.unfollowToast", { name: playlistName(pid) }));
          const others = followedPlaylists()
            .map((pl) => pl.id)
            .filter((id) => id !== pid);
          toast(
            others.length
              ? t("lib.followOthersToast", { others: others.map(playlistName).join(isEn() ? ", " : "、") })
              : t("lib.followSingleToast")
          );
        } catch (e) {
          box.checked = !on;
          box.disabled = false;
          toast(e.message);
        }
      };
    });

    // 「这一遍练哪几节」：发的是**整份**新的取消勾选列表，不是增量（服务端约定）。
    $$("[data-pick]", root).forEach((box) => {
      box.onchange = async () => {
        const pid = box.dataset.pl;
        const card = (state.data.playlistProgress || []).find((c) => c.id === pid);
        if (!card) return;
        const excluded = (card.courses || [])
          .filter((c) => (c.id === box.dataset.pick ? !box.checked : c.excluded))
          .map((c) => c.id);
        box.disabled = true;
        try {
          await planApi(`/api/playlists/${encodeURIComponent(pid)}`, "PATCH", { excluded });
        } catch (e) {
          box.checked = !box.checked;
          box.disabled = false;
          // 一节都不剩是 400，服务端的那句话就是人话，原样弹出来。
          toast(e.message);
        }
      };
    });

    $$("[data-picks]", root).forEach((box) => {
      // 取不到标题的那一节多半排在最后（它没有 Day 数字），而清单是一个有限高的滚动区。
      // 展开了却要用户自己滚 29 行去找，等于没标出来——直接滚到它。
      const missing = $(".course-pick.missing", box);
      if (box.open && missing && missing.parentElement)
        missing.parentElement.scrollTop = Math.max(0, missing.offsetTop - 40);
      box.addEventListener("toggle", () => {
        const pid = box.dataset.picks;
        const open = new Set(state.openPicks);
        box.open ? open.add(pid) : open.delete(pid);
        state.openPicks = [...open];
      });
    });

    // 「改名」只是把输入框叫出来 / 收回去，不发请求。记在 state 里，因为每次写入
    // 都会整页重渲染（和 `state.openPicks` 同一个理由）。
    $$("[data-rename-open]", root).forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.renameOpen;
        const open = new Set(state.openRename);
        open.has(pid) ? open.delete(pid) : open.add(pid);
        state.openRename = [...open];
        renderLibrary();
        $(`[data-rename="${CSS.escape(pid)}"]`)?.focus();
      };
    });

    // ---- 同步（P7-A，spec §3.5 ②）：两步，先看清楚再动手 ----
    $$("[data-sync]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.sync;
        btn.disabled = true;
        btn.textContent = t("lib.syncing");
        try {
          // 第一步：dry-run。服务端的缺省就是它，这里不必显式传。
          const resp = await api("/api/library/sync", {
            method: "POST",
            body: JSON.stringify({ playlistId: pid }),
          });
          state.data = resp;
          state.syncPlans = { ...state.syncPlans, [pid]: resp.syncPlan };
          renderLibrary();
        } catch (e) {
          btn.disabled = false;
          btn.textContent = t("lib.sync");
          toast(e.message);
        }
      };
    });

    $$("[data-sync-apply]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.syncApply;
        const plan = state.syncPlans[pid];
        btn.disabled = true;
        btn.textContent = t("lib.applying");
        try {
          state.data = await api("/api/library/sync", {
            method: "POST",
            body: JSON.stringify({
              playlistId: pid,
              dryRun: false,
              // 用户刚在确认框里逐条看过要移除哪几节，所以这里放行成批移除。
              // 那道闸拦的是**悄悄**删（cron 没有人看着），不是拦这一次。
              allowBulkRemovals: !!(plan && plan.bulkRemoval),
            }),
          });
          const done = state.syncPlans;
          delete done[pid];
          state.syncPlans = { ...done };
          toast(state.data.syncPlan?.message || t("lib.syncDone"));
          render();
        } catch (e) {
          btn.disabled = false;
          btn.textContent = t("lib.syncApplyBtn");
          toast(e.message);
        }
      };
    });

    $$("[data-sync-cancel]", root).forEach((btn) => {
      btn.onclick = () => {
        const rest = { ...state.syncPlans };
        delete rest[btn.dataset.syncCancel];
        state.syncPlans = rest;
        renderLibrary();
      };
    });

    // ---- 手动排顺序（P7-A，spec §3.3）----
    $$("[data-order-open]", root).forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.orderOpen;
        const drafts = { ...state.orderDrafts };
        if (drafts[pid]) delete drafts[pid];
        else {
          const card = (state.data.playlistProgress || []).find((c) => c.id === pid);
          // 初始值 = 屏幕上现在这张清单的顺序（服务端 `playlist_sequence`）。
          drafts[pid] = (card?.courses || []).map((c) => c.id);
        }
        state.orderDrafts = drafts;
        if (!state.openPicks.includes(pid))
          state.openPicks = [...state.openPicks, pid];
        renderLibrary();
      };
    });

    $$("[data-move]", root).forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.pl;
        const vid = btn.dataset.vid;
        const draft = [...(state.orderDrafts[pid] || [])];
        const i = draft.indexOf(vid);
        const j = btn.dataset.move === "up" ? i - 1 : i + 1;
        if (i < 0 || j < 0 || j >= draft.length) return;
        [draft[i], draft[j]] = [draft[j], draft[i]];
        state.orderDrafts = { ...state.orderDrafts, [pid]: draft };
        renderLibrary();
      };
    });

    $$("[data-order-save]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.orderSave;
        btn.disabled = true;
        try {
          await planApi(`/api/playlists/${encodeURIComponent(pid)}`, "PATCH", {
            order: state.orderDrafts[pid] || [],
          });
          const rest = { ...state.orderDrafts };
          delete rest[pid];
          state.orderDrafts = rest;
          toast(t("lib.orderSavedToast"));
          renderLibrary();
        } catch (e) {
          btn.disabled = false;
          toast(e.message);
        }
      };
    });

    $$("[data-order-reset]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.orderReset;
        btn.disabled = true;
        try {
          // 空数组 = 撤掉手动顺序（服务端约定）。
          await planApi(`/api/playlists/${encodeURIComponent(pid)}`, "PATCH", {
            order: [],
          });
          toast(t("lib.orderResetToast"));
          renderLibrary();
        } catch (e) {
          btn.disabled = false;
          toast(e.message);
        }
      };
    });

    $$("[data-rename]", root).forEach((input) => {
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          $(`[data-rename-save="${CSS.escape(input.dataset.rename)}"]`, root)?.click();
        }
      });
    });
    $$("[data-rename-save]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.renameSave;
        const input = $(`[data-rename="${CSS.escape(pid)}"]`, root);
        btn.disabled = true;
        // 改完就收回去——卡片回到安静的样子。先收再发：`planApi` 成功后立刻重渲染，
        // 等它回来再改 state 就晚了一步。
        state.openRename = state.openRename.filter((id) => id !== pid);
        try {
          await planApi(`/api/playlists/${encodeURIComponent(pid)}`, "PATCH", {
            displayName: input.value,
          });
          toast(input.value.trim() ? t("lib.renamedToast", { name: input.value.trim() }) : t("lib.renameResetToast"));
        } catch (e) {
          state.openRename = [...state.openRename, pid];
          btn.disabled = false;
          toast(e.message);
        }
      };
    });
  }

  function newLibraryDraft() {
    return {
      url: "", parsed: null, lookup: null, lookupError: "", saving: false, error: "", savedId: "",
      manual: false, fallbackLink: "", links: "", rows: [], scope: "", selected: new Set(),
      destinationId: "", title: "",
    };
  }

  let libraryDraft = newLibraryDraft();

  function resetLibraryDraft() {
    libraryDraft.lookup?.abort();
    libraryDraft = newLibraryDraft();
  }

  function isCustomPlaylist(playlist) {
    return playlist.id.startsWith("custom:") || playlist.id.startsWith("local:");
  }

  function previewList(draft) {
    return draft.parsed?.type === "playlist" ? draft.parsed : draft.parsed?.collection;
  }

  function listKind(list) {
    const kind = list?.playlistId?.split(":")[1];
    return ({ pages: t("lib.kindPages"), season: t("lib.kindSeason"), series: t("lib.kindSeries"), fav: t("lib.kindFav") })[kind] || t("lib.kindPlaylist");
  }

  function destinationHtml(draft) {
    const options = Object.values(playlists()).filter(isCustomPlaylist).map((p) =>
      `<option value="${escapeHtml(p.id)}" ${p.id === draft.destinationId ? "selected" : ""}>${escapeHtml(p.displayName || p.title || p.id)}</option>`
    );
    return `<div class="li-destination">
      <label>${escapeHtml(t("lib.saveTo"))}<select id="li-destination"><option value="">${escapeHtml(t("lib.newPlaylist"))}</option>${options.join("")}</select></label>
      <label ${draft.destinationId ? "hidden" : ""}>${escapeHtml(t("lib.newPlaylistName"))}
        <input id="li-title" value="${escapeHtml(draft.title)}" ${draft.destinationId ? "disabled" : "required"} />
      </label>
    </div>`;
  }

  function manualRowsHtml(draft) {
    return `<ol class="li-manual-rows">${draft.rows.map((row, i) => `
      <li data-row="${i}">
        <div class="li-row-head"><b>${escapeHtml(t("lib.rowNth", { n: i + 1 }))}</b><span>${escapeHtml(row.native)}</span></div>
        <div class="li-fields">
          <label>${escapeHtml(t("lib.videoTitle"))}<input data-field="title" value="${escapeHtml(row.title)}" required /></label>
          <label>${escapeHtml(t("lib.durationSec"))}<input data-field="durationSec" type="number" min="1" step="1"
            inputmode="numeric" value="${escapeHtml(row.durationSec)}" /></label>
        </div>
        <div class="li-actions" aria-label="${escapeHtml(t("lib.rowActionsAria", { n: i + 1 }))}">
          <button class="btn ghost" type="button" data-edit="up" ${i === 0 ? "disabled" : ""}>${escapeHtml(t("lib.rowMoveUp"))}</button>
          <button class="btn ghost" type="button" data-edit="down" ${i === draft.rows.length - 1 ? "disabled" : ""}>${escapeHtml(t("lib.rowMoveDown"))}</button>
          <button class="linkish" type="button" data-edit="remove">${escapeHtml(t("lib.rowRemove"))}</button>
        </div>
      </li>`).join("")}</ol>`;
  }

  function collectionHtml(draft, list) {
    return `<h3>${escapeHtml(list.title)}</h3>
      <label class="li-check li-all"><input type="checkbox" id="li-all" />${escapeHtml(t("lib.selectAll", { n: list.videos.length }))}</label>
      <div class="li-choices">${list.videos.map((v, i) => `
        <label class="li-check"><input type="checkbox" data-choice="${escapeHtml(v.id)}"
          ${draft.selected.has(v.id) ? "checked" : ""} />
          <span class="li-index">${i + 1}</span><span class="li-title-text">${escapeHtml(v.title || v.id)}</span>${v.durationSec != null ? `<span class="li-dur">${fmtMin(v.durationSec)}</span>` : ""}
        </label>`).join("")}</div>
      <label>${escapeHtml(t("lib.saveMode"))}<select id="li-scope">
        <option value="full" ${draft.scope === "full" ? "selected" : ""}>${escapeHtml(t("lib.importFull", { kind: listKind(list) }))}</option>
        <option value="subset" ${draft.scope === "subset" ? "selected" : ""}>${escapeHtml(t("lib.importSubset"))}</option>
      </select></label>
      ${draft.parsed.type === "video" ? `<button type="button" class="linkish" id="li-single">${escapeHtml(t("lib.backToSingle"))}</button>` : ""}`;
  }

  function previewHtml(draft) {
    const parsed = draft.parsed;
    if (draft.manual) return draft.rows.length ? manualRowsHtml(draft) : "";
    if (!parsed) return "";
    if (draft.scope === "youtube") {
      return `<p>${t("lib.ytReadCount", { n: parsed.videos.length, title: escapeHtml(parsed.title) })}</p>`;
    }
    const list = previewList(draft);
    if (draft.scope !== "single") return collectionHtml(draft, list);
    const v = parsed.videos[0];
    const part = v.id.match(/\?p=(\d+)$/);
    return `<h3>${part ? `P${part[1]} · ` : ""}${escapeHtml(v.title || parsed.title || v.id)}</h3>
      ${list?.videos?.length
        ? `<p class="note">${escapeHtml(t("lib.belongsTo", { kind: listKind(list), title: list.title }))}</p>
           <button class="btn ghost" type="button" id="li-collection">${escapeHtml(t("lib.viewCollection", { n: list.videos.length }))}</button>`
        : `<p class="note">${escapeHtml(t("lib.wantCollectionNote"))}</p>`}`;
  }

  function saveLabel(draft) {
    if (draft.saving) return t("common.saving");
    if (draft.manual) return t("lib.saveManual", { n: draft.rows.length });
    if (draft.scope === "single") return t("lib.saveSingle");
    if (draft.scope === "full") return t("lib.saveFull", { n: draft.selected.size });
    if (draft.scope === "subset") return t("lib.saveSubset", { n: draft.selected.size });
    return t("lib.saveLibrary");
  }

  function updateSaveControls(root, draft) {
    const save = $("#li-save", root);
    if (!save) return;
    const all = $("#li-all", root);
    if (all) {
      const total = previewList(draft).videos.length;
      all.checked = draft.selected.size === total;
      all.indeterminate = draft.selected.size > 0 && draft.selected.size < total;
      $("#li-scope", root).value = draft.scope;
    }
    const destination = $(".li-destination", root);
    if (destination) {
      destination.hidden = draft.scope === "full" && !draft.manual;
      $("#li-title", root).disabled = destination.hidden || !!draft.destinationId;
      $("#li-title", root).required = !$("#li-title", root).disabled;
      $("#li-title", root).closest("label").hidden = !!draft.destinationId;
    }
    save.textContent = saveLabel(draft);
    save.disabled = draft.saving || (draft.manual ? !!draft.links.trim() :
      draft.scope === "subset" && !draft.selected.size);
  }

  function renderImport(focusSelector) {
    const root = $("#library-import");
    if (!root) return;
    const d = libraryDraft;
    const preview = previewHtml(d);
    const saved = playlists()[d.savedId];
    const error = d.error || (d.manual ? "" : d.lookupError);
    const fallback = !d.manual && d.lookupError && d.fallbackLink;
    const fallbackVideo = fallback ? manualVideo(d.fallbackLink) : null;
    root.innerHTML = `<fieldset ${d.saving ? "disabled" : ""}>
      <div class="li-head"><h2>${escapeHtml(d.manual ? t("lib.addBiliTitle") : t("lib.addTitle"))}</h2>
        ${d.manual ? `<button class="linkish" type="button" id="li-mode">${escapeHtml(t("lib.backToPreview"))}</button>` : ""}
      </div>
      ${d.manual ? `<form id="li-add">
        <label>${escapeHtml(d.rows.length ? t("lib.pasteMoreBiliLabel") : t("lib.pasteBiliLabel"))}
          <textarea id="li-links" rows="3" placeholder="${escapeHtml(t("lib.linksPh"))}">${escapeHtml(d.links)}</textarea>
        </label>
        <p class="note">${escapeHtml(t("lib.pasteBiliNote"))}</p>
        <button class="btn ghost" type="submit">${escapeHtml(t("lib.addToQueue"))}</button>
      </form>` : `<form class="import-box" id="li-lookup">
        <input id="parse-url" type="text" aria-label="${escapeHtml(t("lib.urlAria"))}" autocomplete="off"
          value="${escapeHtml(d.url)}" placeholder="${escapeHtml(t("lib.urlPh"))}" />
        <button class="btn primary" id="parse-btn" ${d.lookup ? "disabled" : ""}>${escapeHtml(d.lookup ? t("lib.lookingUp") : t("lib.lookupBtn"))}</button>
      </form>`}
      <div class="li-error" role="alert" ${error ? "" : "hidden"}><span>${escapeHtml(error)}</span>
        ${fallback ? `<button class="btn ghost" type="button" id="li-error-manual">${escapeHtml(fallbackVideo ? t("lib.manualWithTitle") : t("lib.manualByLinks"))}</button>` : ""}
      </div>
      ${preview ? `<form class="li-preview" id="li-preview">${preview}
        ${d.manual || d.scope !== "youtube" ? destinationHtml(d) : ""}
        <div class="li-actions">
          <button class="btn primary" type="submit" id="li-save">${saveLabel(d)}</button>
          ${d.manual ? "" : `<button class="btn ghost" type="button" id="parse-clear">${escapeHtml(t("lib.changeUrl"))}</button>`}
        </div></form>` : ""}
      ${saved ? `<div class="li-saved" role="status">${escapeHtml(t("lib.savedBanner", { name: saved.displayName || saved.title || saved.id }))}
        <button type="button" class="linkish" id="li-follow">${escapeHtml(saved.following ? t("lib.viewFollowing") : t("lib.goFollow"))}</button></div>` : ""}
    </fieldset>`;
    updateSaveControls(root, d);

    $("#li-mode", root)?.addEventListener("click", () => {
      d.manual = false;
      d.error = "";
      renderImport("#parse-url");
    });
    $("#li-error-manual", root)?.addEventListener("click", () => {
      d.manual = true;
      d.error = "";
      let focus = "#li-links";
      if (fallbackVideo) {
        let index = d.rows.findIndex(row => row.native === fallbackVideo.native);
        if (index < 0) index = d.rows.push(fallbackVideo) - 1;
        focus = `[data-row="${index}"] [data-field="title"]`;
      }
      if (!d.title) d.title = t("lib.defaultBiliTitle");
      renderImport(focus);
    });
    if (d.manual) bindManual(root, d);
    else bindLookup(root, d);
    if (preview) bindPreview(root, d);
    if (saved) $("#li-follow", root).onclick = () => {
      const follow = $(`[data-follow="${CSS.escape(saved.id)}"]`);
      follow?.closest(".track")?.scrollIntoView({ block: "center" });
      follow?.focus({ preventScroll: true });
    };
    if (focusSelector) $(focusSelector, root)?.focus();
  }

  function cancelLookup(d) {
    d.lookup?.abort();
    d.lookup = null;
  }

  function bindLookup(root, d) {
    const input = $("#parse-url", root);
    input.oninput = () => {
      cancelLookup(d);
      d.url = input.value;
      d.parsed = null;
      d.scope = "";
      d.error = "";
      d.lookupError = "";
      d.fallbackLink = "";
      d.savedId = "";
      $("#li-preview", root)?.remove();
      $(".li-saved", root)?.remove();
      $(".li-error", root).hidden = true;
      $("#parse-btn", root).disabled = false;
      $("#parse-btn", root).textContent = t("lib.lookupBtn");
    };
    $("#li-lookup", root).onsubmit = async (e) => {
      e.preventDefault();
      const url = d.url.trim();
      if (!url) return input.focus();
      if (d.saving || d.lookup) return;
      const request = new AbortController();
      d.lookup = request;
      d.parsed = null;
      d.error = "";
      d.lookupError = "";
      d.fallbackLink = "";
      d.savedId = "";
      renderImport();
      try {
        const parsed = await api("/api/parse", {
          method: "POST", signal: request.signal, body: JSON.stringify({ url, intent: "library" }),
        });
        if (d.lookup !== request) return;
        if (!parsed.videos?.length) throw new Error(t("lib.noImportable"));
        const bili = parsed.videos.some(v => splitId(v.id)[0] === "bili") || !!parsed.previewToken;
        if (bili && !parsed.previewToken) throw new Error(t("lib.previewUnavailable"));
        d.parsed = parsed;
        d.scope = !bili ? "youtube" : parsed.type === "playlist" ? "full" : "single";
        d.selected = new Set(previewList(d)?.videos.map(v => v.id));
        d.destinationId = "";
        d.title = parsed.title || t("lib.defaultBiliTitle");
      } catch (err) {
        if (d.lookup !== request) return;
        d.fallbackLink = biliLinkFromPaste(url);
        const msg = String(err.message || t("lib.cannotReadUrl")).replace(/[。.]+$/, "");
        d.lookupError = `${msg}。`;
      } finally {
        if (d.lookup === request) {
          d.lookup = null;
          renderImport();
        }
      }
    };
  }

  function biliLinkFromPaste(value) {
    if (/^BV[A-Za-z0-9]{10}$/.test(value) || /^av\d+$/i.test(value)) return PROVIDERS.bili.watchUrl(value);
    const links = value.match(/https?:\/\/[^\s<>"'【】《》「」，。！？、]+/gi);
    const link = links?.length === 1 ? links[0] : `https://${value}`;
    return providerForUrl(link)[0] === "bili" ? link : "";
  }

  // Manual entry is entirely local until Save. Keep the page selector in the
  // canonical URL so two parts of one video remain separately addressable.
  function manualVideo(value) {
    let u;
    try { u = new URL(value.trim()); } catch { return null; }
    if (!["https:", "http:"].includes(u.protocol) || u.username || u.password || u.port ||
        !["www.bilibili.com", "m.bilibili.com", "bilibili.com"].includes(u.hostname)) return null;
    const match = /^\/video\/(BV[A-Za-z0-9]{10})\/?$/.exec(u.pathname);
    const pages = u.searchParams.getAll("p");
    if (!match || pages.length > 1 || (pages.length && !/^[1-9]\d*$/.test(pages[0]))) return null;
    const page = Number(pages[0] || 1);
    if (!Number.isSafeInteger(page)) return null;
    const native = match[1] + (page > 1 ? `?p=${page}` : "");
    return { native, url: PROVIDERS.bili.watchUrl(native), title: native, durationSec: "" };
  }

  function bindManual(root, d) {
    $("#li-links", root).oninput = (e) => {
      d.links = e.target.value;
      updateSaveControls(root, d);
    };
    $("#li-add", root).onsubmit = (e) => {
      e.preventDefault();
      const rows = [];
      const known = new Set(d.rows.map(row => row.native));
      const lines = d.links.split(/\r?\n/);
      for (let i = 0; i < lines.length; i++) {
        if (!lines[i].trim()) continue;
        const row = manualVideo(lines[i]);
        if (!row || known.has(row.native)) {
          d.error = row ? t("lib.lineDup", { n: i + 1 }) : t("lib.lineInvalid", { n: i + 1 });
          return renderImport("#li-links");
        }
        known.add(row.native);
        rows.push(row);
      }
      if (!rows.length) return $("#li-links", root).focus();
      d.rows.push(...rows);
      d.error = d.links = "";
      renderImport(`[data-row="${d.rows.length - rows.length}"] [data-field="title"]`);
    };
    $$("[data-field]", root).forEach(input => {
      input.oninput = () => { d.rows[input.closest("[data-row]").dataset.row][input.dataset.field] = input.value; };
    });
    $$("[data-edit]", root).forEach(btn => {
      btn.onclick = () => {
        const i = Number(btn.closest("[data-row]").dataset.row);
        const action = btn.dataset.edit;
        const [row] = d.rows.splice(i, 1);
        const target = action === "down" ? i + 1 : action === "up" ? i - 1 : Math.min(i, d.rows.length - 1);
        if (action !== "remove") d.rows.splice(target, 0, row);
        renderImport(d.rows.length ? `[data-row="${target}"] [data-field="title"]` : "#li-links");
      };
    });
  }

  function bindPreview(root, d) {
    const list = previewList(d);
    const setScope = scope => {
      d.scope = scope;
      if (scope === "full") d.selected = new Set(list.videos.map(v => v.id));
      renderImport(scope === "single" ? "#li-collection" : "#li-all");
    };
    const collection = $("#li-collection", root);
    if (collection) collection.onclick = () => setScope("full");
    const single = $("#li-single", root);
    if (single) single.onclick = () => setScope("single");
    const scope = $("#li-scope", root);
    if (scope) scope.onchange = () => setScope(scope.value);
    const all = $("#li-all", root);
    if (all) all.onchange = () => {
      d.selected = new Set(all.checked ? list.videos.map(v => v.id) : []);
      if (!all.checked) d.scope = "subset";
      $$("[data-choice]", root).forEach(box => { box.checked = all.checked; });
      updateSaveControls(root, d);
    };
    $$("[data-choice]", root).forEach(box => {
      box.onchange = () => {
        if (box.checked) d.selected.add(box.dataset.choice);
        else {
          d.selected.delete(box.dataset.choice);
          d.scope = "subset";
        }
        updateSaveControls(root, d);
      };
    });
    const dest = $("#li-destination", root);
    if (dest) {
      dest.onchange = () => {
        d.destinationId = dest.value;
        updateSaveControls(root, d);
      };
      $("#li-title", root).oninput = e => { d.title = e.target.value; };
    }
    const clear = $("#parse-clear", root);
    if (clear) clear.onclick = () => {
      $("#parse-url", root).value = "";
      $("#parse-url", root).oninput();
      $("#parse-url", root).focus();
    };
    $("#li-preview", root).onsubmit = e => {
      e.preventDefault();
      if (!$("#li-save", root).disabled) saveLibraryImport(d);
    };
  }

  async function saveLibraryImport(d) {
    if (d !== libraryDraft || d.saving) return;
    const scope = d.manual ? "manual" : d.scope;
    const isLocal = ["manual", "single", "subset"].includes(scope);
    const parsed = d.parsed;
    const list = previewList(d);
    let pid = isLocal ? d.destinationId : list?.playlistId;
    let path = "/api/library/bili-import";
    let body = { scope };
    if (scope === "youtube") {
      path = "/api/library/import";
      body = { enrichDurations: true, videos: parsed.videos, playlist: list ?
        { id: list.playlistId, title: list.title, url: list.url } : null };
    } else {
      if (isLocal) {
        if (d.destinationId) body.destinationId = d.destinationId;
        else if (d.title.trim()) body.title = d.title.trim();
        else {
          d.error = t("lib.needPlaylistName");
          return renderImport("#li-title");
        }
      }
      if (scope === "manual") {
        body.videos = d.rows.map(row => {
          const secStr = String(row.durationSec ?? "").trim();
          const secNum = secStr !== "" ? Math.floor(Number(secStr)) : null;
          return {
            url: row.url, title: row.title.trim() || row.native,
            ...(secNum !== null && Number.isFinite(secNum) && secNum >= 0 ? { durationSec: secNum } : {}),
          };
        });
      } else {
        body.previewToken = parsed.previewToken;
        if (scope === "subset") body.videoIds = list.videos.filter(v => d.selected.has(v.id)).map(v => v.id);
      }
    }

    const before = state.data;
    const oldIds = new Set(Object.keys(playlists()));
    d.saving = true;
    d.error = "";
    renderImport();
    try {
      const result = await api(path, { method: "POST", body: JSON.stringify(body) });
      if (d !== libraryDraft) return;
      // Another library action may have completed while the save was in flight.
      // In that case read the committed state instead of replaying an old snapshot.
      if (before === state.data) state.data = result;
      else await refresh();
      if (d !== libraryDraft) return;
      pid = pid || result.importStats?.playlistId || Object.keys(result.store.library.playlists).find(id => !oldIds.has(id) && isCustomPlaylist({ id }));
      resetLibraryDraft();
      if (pid) {
        libraryDraft.savedId = pid;
        if (!state.openPicks.includes(pid)) state.openPicks = [...state.openPicks, pid];
      }
      toast(pid ? t("lib.savedToast", { name: playlistName(pid) }) : t("lib.savedFallbackToast"));
      render();
    } catch (err) {
      if (d !== libraryDraft) return;
      d.saving = false;
      d.error = err.message;
      renderImport();
    }
  }

  async function renderStartersCard() {
    const mount = $("#library-starters");
    if (!mount) return;
    if (isEn()) {
      mount.hidden = true;
      mount.replaceChildren();
      return;
    }
    mount.hidden = false;
    if (!state.starters) {
      mount.innerHTML = `<h2>${escapeHtml(t("lib.startersTitle"))}</h2><p class="review-empty">${escapeHtml(t("common.loading"))}</p>`;
      try {
        const res = await fetch("/api/library/starters", { credentials: "same-origin" });
        const data = await res.json().catch(() => ({}));
        state.starters = Array.isArray(data.starters) ? data.starters : [];
      } catch {
        state.starters = [];
      }
    }
    if (!state.starters.length) {
      mount.hidden = true;
      return;
    }
    mount.hidden = false;
    const existing = playlists();
    mount.innerHTML = `<div class="card-head"><h2>${escapeHtml(t("lib.startersTitle"))}</h2><span class="pill acid">${escapeHtml(t("lib.startersPill"))}</span></div>
      <div class="starter-grid">${state.starters
        .map((s) => {
          const imported = !!existing[s.id];
          return `<div class="starter-card">
            <h3>${escapeHtml(s.displayName || s.title)}</h3>
            <div class="starter-meta">
              <span class="pill acid">${escapeHtml(s.level || t("lib.starterLevelDefault"))}</span>
              <span class="pill sky">${escapeHtml(s.equipment || t("lib.starterEquipDefault"))}</span>
              <span class="pill">${escapeHtml(t("lib.startersMeta", { count: Number(s.videoCount ?? (Array.isArray(s.videos) ? s.videos.length : 0)), min: Number(s.avgMinutes || 20) }))}</span>
            </div>
            <p class="starter-desc">${escapeHtml(s.description || "")}</p>
            <button class="btn ${imported ? "ghost" : "primary"}" type="button" data-import-starter="${escapeHtml(s.id)}">${escapeHtml(imported ? t("lib.startersImported") : t("lib.startersImport"))}</button>
          </div>`;
        })
        .join("")}</div>`;
    $$("[data-import-starter]", mount).forEach((btn) => {
      btn.onclick = async () => {
        const sid = btn.dataset.importStarter;
        btn.disabled = true;
        try {
          state.data = await api(`/api/library/starters/${encodeURIComponent(sid)}/import`, {
            method: "POST",
            body: JSON.stringify({ follow: true }),
          });
          toast(t("lib.startersToast"));
          render();
        } catch (e) {
          btn.disabled = false;
          toast(e.message);
        }
      };
    });
  }

  function renderLibrary() {
    $("#view-library").innerHTML = `
      <div class="topbar"><div>
        <h1>${escapeHtml(t("lib.title"))}</h1>
        <p>${escapeHtml(t("lib.subtitle"))}</p>
      </div></div>
      <div class="stack">
        <div class="card" id="library-import"></div>
        <div class="card" id="library-starters"></div>
        <div class="card"><h2>${escapeHtml(t("lib.playlistsHeading"))}</h2>${libraryPlaylistsHtml()}</div>
      </div>`;
    renderImport();
    renderStartersCard();
    bindLibraryPlaylists($("#view-library"));
  }

  function renderAccount() {
    renderProfileIcon(state.auth);
    const authInfo = { ...state.data?.auth, ...state.auth };
    const identities = Array.isArray(state.auth?.identities) ? state.auth.identities : [];
    const boundProviders = new Set(identities.map((i) => i.provider));
    const bindableOauth = (state.auth?.providers || []).filter((p) => !boundProviders.has(p.id));
    const canBindXhs = !isEn() && !!state.auth?.xhsEnabled && !boundProviders.has("xiaohongshu");
    const canBindSms = !isEn() && !!state.auth?.smsEnabled && !boundProviders.has("phone");

    const identitiesHtml = identities.length
      ? identities
          .map(
            (item) => `<div class="fact-row">
              <strong class="fact-name">${escapeHtml(IDENTITY_LABELS[item.provider] || item.provider)}</strong>
              <span class="fact-meta account-identity">${escapeHtml(item.label || t("acc.bound"))}
              ${authInfo.passwordEnabled ? `<button type="button" class="linkish" data-unlink="${escapeHtml(item.provider)}" data-binding="${escapeHtml(item.bindingId)}">${escapeHtml(t("acc.unlink"))}</button>` : ""}</span>
            </div>`,
          )
          .join("")
      : `<p class="review-empty">${escapeHtml(t("acc.noIdentities"))}</p>`;

    const bindButtons = [
      ...bindableOauth.map(
        (p) => `<a class="btn ghost" href="${escapeHtml(p.href)}?bind=1">${escapeHtml(t("acc.bindProvider", { name: IDENTITY_LABELS[p.id] || p.id }))}</a>`,
      ),
      ...(canBindXhs ? [`<button class="btn ghost" type="button" id="bind-xhs-btn">${escapeHtml(t("acc.bindXhs"))}</button>`] : []),
    ].join("");

    $("#view-account").innerHTML = `
      <div class="topbar">
        <div>
          <h1>${escapeHtml(t("acc.title"))}</h1>
          <p>${escapeHtml(t("acc.subtitle"))}</p>
        </div>
        ${authInfo.authRequired && authInfo.authenticated
          ? `<button class="btn danger" type="button" id="logout-btn">${escapeHtml(t("acc.logout"))}</button>`
          : `<span class="pill acid">${escapeHtml(t("acc.noAuthPill"))}</span>`}
      </div>
      <div class="stack">
        ${canViewStats() ? `<button type="button" class="btn" id="account-stats">${escapeHtml(t("acc.statsBtn"))}</button>` : ""}
        ${
          authInfo.authRequired && authInfo.authenticated
            ? `${profilePanel(authInfo)}<div class="card">
                <h2>${escapeHtml(t("acc.otherLogins"))}</h2>
                ${identitiesHtml}
                ${bindButtons ? `<div class="top-actions" style="margin-top:12px">${bindButtons}</div>` : ""}
                <div id="bind-xhs-panel" hidden></div>
                ${
                  canBindSms
                    ? `<form data-sms-form style="margin-top:14px;padding-top:14px;border-top:1px solid var(--line)">
                        <div class="field"><label for="bind-sms-phone">${escapeHtml(t("acc.bindPhone"))}</label>
                          <div style="display:flex;gap:8px;flex-wrap:wrap"><input id="bind-sms-phone" data-sms-phone type="tel" inputmode="tel" placeholder="${escapeHtml(t("acc.phonePh"))}" style="flex:1;min-width:180px" />
                          <button class="btn ghost" type="button" data-sms-send>${escapeHtml(t("acc.getCode"))}</button></div>
                        </div>
                        <div class="field"><input data-sms-code type="text" inputmode="numeric" maxlength="8" placeholder="${escapeHtml(t("acc.codePh"))}" /></div>
                        <button class="btn primary" type="submit" data-sms-submit>${escapeHtml(t("acc.confirmBindPhone"))}</button>
                        <p data-sms-msg role="alert" style="font-size:12px;margin:6px 0 0"></p>
                      </form>`
                    : ""
                }
              </div>`
            : ""
        }
        <div class="card">
          <h2>${escapeHtml(t("acc.modulesTitle"))}</h2>
          <p style="color:var(--muted);font-size:13px">${escapeHtml(t("acc.modulesDesc"))}</p>
          <div class="module-grid">${MODULE_META.map((item) => {
            const on = !!modules()[item.key];
            return `<label class="module-item">
              <span><b>${escapeHtml(item.label)}</b><small>${escapeHtml(item.desc)}</small></span>
              <input type="checkbox" data-mod-toggle="${escapeHtml(item.key)}" ${on ? "checked" : ""} />
            </label>`;
          }).join("")}</div>
        </div>
        ${!state.demoMode && (!authInfo.authRequired || authInfo.authenticated) ? '<div id="account-integrations"></div>' : ""}
        <div class="card">
          <h2>${escapeHtml(t("acc.backupTitle"))}</h2>
          <p style="color:var(--muted);font-size:13px">${escapeHtml(t("acc.backupDesc"))}</p>
          <div class="top-actions" style="margin-top:12px">
            <button class="btn" type="button" id="dl-store">${escapeHtml(t("acc.backupBtn"))}</button>
          </div>
        </div>
      </div>`;

    const accRoot = $("#view-account");
    $("#account-stats")?.addEventListener("click", () => showView("analytics"));
    wireProfile(accRoot, authInfo);
    if (authInfo.passwordEnabled) {
      for (const link of $$('a[href*="?bind=1"]', accRoot)) {
        link.onclick = async event => {
          event.preventDefault();
          try {
            const latest = await api("/api/auth/status");
            if (latest.recentLogin) location.assign(link.href);
            else toast(t("acc.recentLoginToast"), 5000);
          } catch (err) { toast(err.message); }
        };
      }
    }
    if (canBindXhs) {
      $("#bind-xhs-btn", accRoot).onclick = () =>
        startXhsQrFlow($("#bind-xhs-panel", accRoot), "bind", async () => {
          toast(t("acc.xhsBound"));
          state.auth = await api("/api/auth/status");
          renderAccount();
        });
    }
    if (canBindSms) {
      bindSmsWidget(accRoot, "bind", async () => {
        toast(t("acc.phoneBound"));
        state.auth = await api("/api/auth/status");
        renderAccount();
      });
    }
    $("#logout-btn")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api("/api/auth/logout", { method: "POST", body: "{}" });
        // A fresh document also clears edits and previews from this session.
        window.location.reload();
      } catch (error) {
        button.disabled = false;
        toast(error.message || t("acc.logoutFailed"));
      }
    });
    $$("[data-mod-toggle]", accRoot).forEach((box) => {
      box.onchange = async () => {
        const key = box.dataset.modToggle;
        const val = box.checked;
        box.disabled = true;
        try {
          await planApi("/api/settings", "PATCH", { modules: { [key]: val } });
          toast(val ? t("acc.modOn") : t("acc.modOff"));
        } catch (e) {
          box.checked = !val;
          box.disabled = false;
          toast(e.message);
        }
      };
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
        toast(t("acc.backupDone"));
      } catch (e) {
        toast(e.message);
      }
    });
    renderIntegrationsCard(true);
  }

  async function renderTodayWarmupCard(row, isRest, mains) {
    const mount = $("#today-warmup-mount");
    if (!mount) return;
    if (!modules().warmup || !row || isRest || !mains || !mains.length) {
      mount.replaceChildren();
      return;
    }
    let muscleKeys = [];
    if (Array.isArray(row.muscles)) {
      muscleKeys = row.muscles.filter(Boolean).slice(0, 4);
    } else if (row.muscles && typeof row.muscles === "object") {
      muscleKeys = Object.entries(row.muscles)
        .filter(([, w]) => Number(w) > 0)
        .sort((a, b) => Number(b[1]) - Number(a[1]))
        .map(([k]) => k)
        .slice(0, 4);
    }
    const cacheKey = muscleKeys.join(",") || "full_body";
    let rec = state.warmupCache[cacheKey];
    if (!rec) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h3>${escapeHtml(t("today.warmupTitle"))}</h3></div><p class="review-empty">${escapeHtml(t("today.warmupLoading"))}</p></div>`;
      try {
        const qs = new URLSearchParams({ warmupCount: "3", cooldownCount: "3" });
        if (muscleKeys.length) qs.set("muscles", muscleKeys.join(","));
        const res = await fetch(`/api/exercises/recommend?${qs.toString()}`, { credentials: "same-origin" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || t("today.warmupError"));
        rec = data;
        state.warmupCache[cacheKey] = rec;
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h3>${escapeHtml(t("today.warmupTitle"))}</h3></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const renderList = (items) =>
      (items || [])
        .map((ex) => {
          const dose = ex.reps ? escapeHtml(String(ex.reps)) : ex.durationSec ? escapeHtml(t("today.warmupSec", { n: Number(ex.durationSec) })) : "";
          const cuesList = isEn() && Array.isArray(ex.cuesEn) && ex.cuesEn.length ? ex.cuesEn : ex.cues;
          const cue = Array.isArray(cuesList) && cuesList.length ? cuesList[0] : "";
          return `<div class="fact-row" style="align-items:flex-start;gap:10px">
            <div style="min-width:0">
              <strong class="fact-name">${escapeHtml(isEn() ? (ex.nameEn || ex.nameZh || "") : (ex.nameZh || ex.nameEn || ""))}</strong>
              ${cue ? `<div style="font-size:12px;color:var(--muted);margin-top:2px">${escapeHtml(cue)}</div>` : ""}
            </div>
            ${dose ? `<span class="pill" style="flex-shrink:0">${dose}</span>` : ""}
          </div>`;
        })
        .join("") || emptyLine(t("today.warmupEmpty"));
    mount.innerHTML = `<div class="card">
      <div class="card-head"><h3>${escapeHtml(t("today.warmupTitle"))}</h3><span class="pill acid">${escapeHtml(t("today.warmupMatch"))}</span></div>
      <div style="font-size:12px;color:var(--faint);margin:4px 0 6px;font-weight:600">${escapeHtml(t("today.warmupPre"))}</div>
      ${renderList(rec.warmup)}
      <div style="font-size:12px;color:var(--faint);margin:12px 0 6px;font-weight:600">${escapeHtml(t("today.warmupPost"))}</div>
      ${renderList(rec.cooldown)}
    </div>`;
  }

  async function renderCoachCard(force = false) {
    const mount = $("#review-coach-mount");
    if (!mount) return;
    if (!modules().aiCoach) {
      mount.replaceChildren();
      return;
    }
    if (state.demoMode) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.coachTitle"))}</h2><span class="pill">${escapeHtml(t("review.coachPreview"))}</span></div><p class="review-empty">${escapeHtml(t("review.coachDemo"))}</p></div>`;
      return;
    }
    if (force || !state.coachReview) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.coachTitle"))}</h2></div><p class="review-empty">${escapeHtml(t("review.coachLoading"))}</p></div>`;
      try {
        state.coachReview = await api("/api/coach/weekly");
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.coachTitle"))}</h2></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const payload = state.coachReview || {};
    const rev = payload.review;
    if (!payload.enabled || !rev) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>${escapeHtml(t("review.coachTitle"))}</h2></div><p class="review-empty">${escapeHtml(t("review.coachDisabled"))}</p></div>`;
      return;
    }
    const modeLabel = rev.mode === "llm" ? t("review.coachLlm") : t("review.coachRule");
    const listHtml = (title, items) =>
      Array.isArray(items) && items.length
        ? `<div style="margin-top:10px"><div style="font-size:12px;color:var(--faint);font-weight:600;margin-bottom:4px">${title}</div><ul style="margin:0;padding-left:18px;display:grid;gap:4px;font-size:13px;color:var(--text)">${items
            .map((t) => `<li>${escapeHtml(String(t))}</li>`)
            .join("")}</ul></div>`
        : "";
    mount.innerHTML = `<div class="card">
      <div class="card-head">
        <h2>${escapeHtml(t("review.coachTitle"))}</h2>
        <div style="display:flex;gap:8px;align-items:center">
          <span class="pill sky">${escapeHtml(modeLabel)}</span>
          <button class="btn ghost" type="button" id="coach-refresh-btn">${escapeHtml(t("review.coachRefresh"))}</button>
        </div>
      </div>
      <p style="margin:6px 0 4px;font-size:15px;font-weight:600">${escapeHtml(rev.headline || t("review.coachDefaultHeadline"))}</p>
      ${listHtml(escapeHtml(t("review.coachHighlights")), rev.highlights)}
      ${listHtml(escapeHtml(t("review.coachSuggestions")), rev.suggestions)}
      ${listHtml(escapeHtml(t("review.coachNextWeek")), rev.nextWeekFocus)}
    </div>`;
    $("#coach-refresh-btn", mount)?.addEventListener("click", () => renderCoachCard(true));
  }

  async function copyTextToClipboard(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {}
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch {
      return false;
    }
  }

  async function renderIntegrationsCard(force = false) {
    const mount = $("#account-integrations");
    if (!mount) return;
    const developerOpen = $("#assistant-developer-settings", mount)?.open || state.lastSecretBanner;
    if (force || state.mcpGrants === null || state.webhooks === null || state.apiTokens === null) {
      mount.innerHTML = `<div class="card"><h2>${escapeHtml(t("int.mcpCardTitle"))}</h2><p class="review-empty">${escapeHtml(t("common.loading"))}</p></div>`;
      try {
        const [mcpRes, whRes, tokRes] = await Promise.all([
          api("/api/integrations/mcp/grants"),
          api("/api/integrations/webhooks"),
          api("/api/integrations/tokens"),
        ]);
        if (!document.contains(mount)) return;
        state.mcpUrl = mcpRes.mcpUrl || `${window.location.origin || ""}/mcp`;
        state.mcpGrants = Array.isArray(mcpRes.grants) ? mcpRes.grants : [];
        state.webhooks = Array.isArray(whRes.webhooks) ? whRes.webhooks : [];
        state.apiTokens = Array.isArray(tokRes.tokens) ? tokRes.tokens : [];
      } catch (e) {
        mount.innerHTML = `<div class="card"><h2>${escapeHtml(t("int.mcpCardTitle"))}</h2><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const mcpUrl = state.mcpUrl || `${window.location.origin || ""}/mcp`;
    const connections = [
      ...state.mcpGrants.map((grant) => ({
        ...grant,
        path: `/api/integrations/mcp/grants/${encodeURIComponent(grant.id)}`,
        name: grant.clientName || grant.clientId,
        method: t("int.connectionStandard"),
      })),
      ...state.apiTokens.map((token) => ({
        ...token,
        path: `/api/integrations/tokens/${encodeURIComponent(token.id)}`,
        canWrite: token.scope === "read_write",
        method: t("int.connectionKey"),
      })),
    ].sort((a, b) => Date.parse(b.lastUsedAt || b.createdAt) - Date.parse(a.lastUsedAt || a.createdAt));
    const connectionRows = connections.map((connection, index) => {
      const lastUsed = new Date(connection.lastUsedAt || "");
      const usage = Number.isNaN(lastUsed.getTime())
        ? t("int.connectionUnused")
        : t("int.connectionUsed", { date: lastUsed.toLocaleString(currentLang(), {
          dateStyle: "medium", timeStyle: "short",
        }) });
      const permission = t(connection.canWrite ? "int.scopeRW" : "int.scopeR");
      return `<li class="assistant-connection" data-connection="${index}">
        <div class="assistant-connection-row">
          <div class="assistant-connection-info">
            <strong>${escapeHtml(connection.name)}</strong>
            <div class="assistant-secondary">${escapeHtml(connection.method)} · ${escapeHtml(permission)} · ${escapeHtml(usage)}</div>
          </div>
          <div class="assistant-actions">
            <button class="btn ghost" type="button" data-rename aria-expanded="false" aria-controls="assistant-name-${index}">${escapeHtml(t("int.connectionRename"))}</button>
            <button class="btn ghost" type="button" data-disconnect>${escapeHtml(t("int.connectionDisconnect"))}</button>
          </div>
        </div>
        <form class="assistant-name-form" id="assistant-name-${index}" hidden>
          <input name="name" aria-label="${escapeHtml(t("int.connectionName"))}" maxlength="64" required value="${escapeHtml(connection.name)}" />
          <button class="btn" type="submit">${escapeHtml(t("common.save"))}</button>
          <button class="btn ghost" type="button" data-cancel-rename>${escapeHtml(t("common.cancel"))}</button>
        </form>
      </li>`;
    }).join("");
    const banner = state.lastSecretBanner
      ? `<div style="margin:10px 0 14px;padding:12px;border-radius:10px;border:1px solid var(--acid);background:rgba(198,255,61,.08)">
          <div style="font-size:12px;font-weight:600;color:var(--acid);margin-bottom:4px">${escapeHtml(t("int.secretOnce", { title: state.lastSecretBanner.title }))}</div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <code style="font-size:12px;word-break:break-all;flex:1">${escapeHtml(state.lastSecretBanner.value)}</code>
            <button class="btn ghost" type="button" id="int-copy-secret">${escapeHtml(t("common.copy"))}</button>
            <button class="btn ghost" type="button" id="int-close-secret">${escapeHtml(t("common.gotIt"))}</button>
          </div>
        </div>`
      : "";
    const whHtml = state.webhooks.length
      ? state.webhooks
          .map(
            (w) => `<div class="fact-row" style="gap:8px;align-items:center">
              <div style="min-width:0">
                <strong class="fact-name" style="word-break:break-all">${escapeHtml(w.url)}</strong>
                <div style="font-size:12px;color:var(--muted);margin-top:2px">${(w.events || []).map((ev) => escapeHtml(ev)).join(" · ")} · ${escapeHtml(t("int.whSecret", { preview: w.secretPreview || "***" }))}</div>
              </div>
              <button class="btn ghost" type="button" data-del-wh="${escapeHtml(w.id)}">${escapeHtml(t("common.delete"))}</button>
            </div>`
          )
          .join("")
      : `<p class="review-empty">${escapeHtml(t("int.whEmpty"))}</p>`;
    mount.innerHTML = `<div class="card">
      <div class="agent-connect-head">
        <div>
          <h2>${escapeHtml(t("int.mcpCardTitle"))}</h2>
          <p>${escapeHtml(t("int.mcpCardDesc"))}</p>
        </div>
      </div>
      <div class="assistant-actions assistant-connect-actions">
        <button class="btn" type="button" id="assistant-copy-instructions">${escapeHtml(t("int.connectionCopy"))}</button>
        <button class="btn ghost" type="button" id="mcp-copy-url">${escapeHtml(t("int.mcpCopyUrl"))}</button>
      </div>
      <p class="assistant-secondary assistant-platforms">${escapeHtml(t("int.connectionPlatforms"))}</p>
      <section class="mcp-grants-block" aria-labelledby="assistant-connections-heading">
        <h3 class="mcp-grants-title" id="assistant-connections-heading">${escapeHtml(t("int.connectionsTitle", { count: connections.length }))}</h3>
        ${connections.length ? `<ul class="assistant-connections">${connectionRows}</ul>` : `<p class="review-empty">${escapeHtml(t("int.mcpGrantsEmpty"))}</p>`}
      </section>
      <details class="agent-advanced" id="assistant-developer-settings"${developerOpen ? " open" : ""}>
        <summary>${escapeHtml(t("int.advanced"))}</summary>
        <div class="agent-advanced-body">
          <div class="agent-advanced-block">
            <h3>${escapeHtml(t("int.mcpUrlLabel"))}</h3>
            <code class="mcp-url-code" id="mcp-server-url">${escapeHtml(mcpUrl)}</code>
            <p class="mcp-protocol-note">${escapeHtml(t("int.mcpProtocolNote"))}</p>
          </div>
          ${banner}
          <div class="agent-advanced-block">
            <h3>${escapeHtml(t("int.whTitle"))}</h3>
            <p class="agent-advanced-desc">${escapeHtml(t("int.whDesc"))}</p>
            ${whHtml}
            <form id="wh-create-form" style="margin-top:10px;display:grid;gap:8px">
              <input id="wh-url-input" type="url" placeholder="https://example.com/hook" required />
              <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--muted)">
                <label><input type="checkbox" name="wh-ev" value="workout.completed" checked /> workout.completed</label>
                <label><input type="checkbox" name="wh-ev" value="streak.milestone" checked /> streak.milestone</label>
                <label><input type="checkbox" name="wh-ev" value="round.completed" /> round.completed</label>
              </div>
              <div><button class="btn" type="submit">${escapeHtml(t("int.whAdd"))}</button></div>
            </form>
          </div>
          <div class="agent-advanced-block">
            <h3>${escapeHtml(t("int.tokTitle"))}</h3>
            <p class="agent-advanced-desc">${escapeHtml(t("int.tokDesc"))}</p>
            <p class="agent-advanced-desc">${escapeHtml(t("int.tokDesc"))}</p>
            <form id="tok-create-form" style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
              <input id="tok-name-input" type="text" placeholder="${escapeHtml(t("int.tokNamePh"))}" maxlength="60" required style="flex:1;min-width:180px" />
              <button class="btn" type="submit">${escapeHtml(t("int.tokCreate"))}</button>
            </form>
          </div>
        </div>
      </details>
    </div>`;

    async function copyConnectionText(text, message) {
      if (await copyTextToClipboard(text)) toast(message);
      else window.prompt(t("int.copyManualShort"), text);
    }
    $("#assistant-copy-instructions", mount).onclick = () =>
      copyConnectionText(t("int.connectionInstruction", { url: mcpUrl }), t("int.connectionCopied"));
    $("#mcp-copy-url", mount).onclick = () => copyConnectionText(mcpUrl, t("int.mcpCopiedUrl"));
    $$("[data-connection]", mount).forEach((row) => {
      const connection = connections[Number(row.dataset.connection)];
      const form = $(".assistant-name-form", row);
      const input = form.elements.name;
      const rename = $("[data-rename]", row);
      const disconnect = $("[data-disconnect]", row);
      rename.onclick = () => {
        form.hidden = false;
        rename.setAttribute("aria-expanded", "true");
        input.focus();
        input.select();
      };
      $("[data-cancel-rename]", row).onclick = () => {
        form.reset();
        form.hidden = true;
        rename.setAttribute("aria-expanded", "false");
        rename.focus();
      };
      async function updateConnection(method, body, message) {
        const controls = $$("button, input", row);
        controls.forEach((control) => { control.disabled = true; });
        try {
          await api(connection.path, { method, body });
          toast(message);
          await renderIntegrationsCard(true);
        } catch (e) {
          controls.forEach((control) => { control.disabled = false; });
          toast(e.message || t("int.opFailed"));
        }
      }
      form.onsubmit = (event) => {
        event.preventDefault();
        const name = input.value.trim();
        if (!name) {
          input.value = "";
          input.reportValidity();
          return;
        }
        updateConnection("PATCH", JSON.stringify({ name }), t("int.connectionRenamed"));
      };
      disconnect.onclick = () => {
        if (window.confirm(t("int.connectionConfirm", { name: connection.name }))) {
          updateConnection("DELETE", undefined, t("int.connectionDisconnected"));
        }
      };
    });
    $("#int-copy-secret", mount)?.addEventListener("click", async () => {
      const ok = await copyTextToClipboard(state.lastSecretBanner?.value || "");
      toast(ok ? t("int.copiedClip") : t("int.copyManualShort"));
    });
    $("#int-close-secret", mount)?.addEventListener("click", () => {
      state.lastSecretBanner = null;
      renderIntegrationsCard(false);
    });
    $$("[data-del-wh]", mount).forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          await api(`/api/integrations/webhooks/${encodeURIComponent(btn.dataset.delWh)}`, { method: "DELETE" });
          toast(t("int.whDeleted"));
          await renderIntegrationsCard(true);
        } catch (e) {
          btn.disabled = false;
          toast(e.message);
        }
      };
    });
    $("#wh-create-form", mount)?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const url = ($("#wh-url-input", mount)?.value || "").trim();
      const events = $$('input[name="wh-ev"]:checked', mount).map((el) => el.value);
      if (!url || !events.length) {
        toast(t("int.whNeedFields"));
        return;
      }
      try {
        const res = await api("/api/integrations/webhooks", {
          method: "POST",
          body: JSON.stringify({ url, events }),
        });
        if (res.webhook?.secret) {
          state.lastSecretBanner = { title: t("int.whSecretTitle"), value: res.webhook.secret };
        }
        toast(t("int.whAdded"));
        await renderIntegrationsCard(true);
      } catch (err) {
        toast(err.message);
      }
    });
    $("#tok-create-form", mount)?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = ($("#tok-name-input", mount)?.value || "").trim();
      if (!name) return;
      try {
        const res = await api("/api/integrations/tokens", {
          method: "POST",
          body: JSON.stringify({ name, scope: "read" }),
        });
        if (res.token?.token) {
          state.lastSecretBanner = { title: t("int.tokReadTitle", { name: res.token.name || name }), value: res.token.token };
        }
        toast(t("int.tokCreated"));
        await renderIntegrationsCard(true);
      } catch (err) {
        toast(err.message);
      }
    });
  }

  // boot
  window.addEventListener("hashchange", () => {
    if (location.hash === "#analytics" && canViewStats()) showView("analytics");
  });
  $("#drawer").inert = true;
  $("#nav .active").setAttribute("aria-current", "page");
  $$("#nav .ico").forEach((el) => el.setAttribute("aria-hidden", "true"));
  $("#nav").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-view]");
    if (btn) showView(btn.dataset.view);
  });
  $("#overlay").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", onDrawerKeydown);
  $("#password-login").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("#login-btn");
    if (button.disabled) return;
    const input = $("#login-password");
    button.disabled = true;
    button.textContent = t("login.signingIn");
    $("#login-error").textContent = "";
    try {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password: input.value }),
      });
      input.value = "";
      await checkAuthAndLoad();
    } catch (e) {
      $("#login-error").textContent = e.message || t("login.failed");
      input.focus();
    } finally {
      button.disabled = false;
      button.textContent = t("login.signIn");
    }
  });

  $("#enter-demo-btn")?.addEventListener("click", enterDemoMode);
  $("#exit-demo-btn")?.addEventListener("click", exitDemoMode);
  if (window.DailyFitTimer) {
    window.DailyFitTimer.mount(document.body);
    window.DailyFitTimer.setVisible(false);
  }

  // Tab left open overnight / across midnight: pull new `today` when visible again
  document.addEventListener("visibilitychange", () => {
    if (state.view === "analytics") {
      if (document.hidden) window.DailyFitStats.clear(true);
      else if (canViewStats()) window.DailyFitStats.open(api);
      return;
    }
    if (document.visibilityState !== "visible" || !state.data || state.demoMode) return;
    if (localDateStr() !== state.data.today) {
      refresh().catch(() => {});
    }
  });

  window.addEventListener("dailyfit:langchange", () => {
    if (state.demoMode) {
      enterDemoMode({ silent: true });
      return;
    }
    if (state.auth && !state.auth.authenticated) {
      renderCredentials(state.auth);
    }
    if (state.data) {
      render();
      if (state.drawerDate) openDrawer(state.drawerDate);
    }
  });

  checkAuthAndLoad();
})();
