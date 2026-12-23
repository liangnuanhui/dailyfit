/* ForgeBoard frontend */
(() => {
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
    webhooks: null,
    apiTokens: null,
    lastSecretBanner: null,
    agentPrompt: null,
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
    { key: "muscles", label: "肌群恢复图谱", desc: "今日肌群徽章与 7/30 天分布" },
    { key: "heatmap", label: "365 天热力图", desc: "年度打卡矩阵与连续记录" },
    { key: "shareCard", label: "打卡分享图", desc: "一键生成小红书/朋友圈打卡图" },
  { key: "timer", label: "浮窗计时器", desc: "倒计时 / 高强度间歇 / 秒表" },
    { key: "rpe", label: "训练体感 RPE", desc: "1-5 级训练强度主观评分" },
    { key: "bodyWeight", label: "体重与体脂趋势", desc: "回顾页体重记录与 7 日均线" },
    { key: "warmup", label: "热身与拉伸建议", desc: "按今日肌群推荐动作" },
    { key: "aiCoach", label: "AI 教练周报", desc: "基于训练数据的复盘建议" },
  ];

  const RPE_LABELS = { 1: "1 很轻松", 2: "2 轻松", 3: "3 适中", 4: "4 吃力", 5: "5 力竭" };

  function modules() {
    const raw = state.data?.store?.settings?.modules;
    return { ...DEFAULT_MODULES, ...(raw && typeof raw === "object" ? raw : {}) };
  }

  function rpePickerHtml(dateStr, currentRpe) {
    if (!modules().rpe) return "";
    const cur = Number(currentRpe) || 0;
    return `<div class="rpe-row" role="group" aria-label="训练体感 RPE">
      <span style="font-size:12px;color:var(--faint)">体感 RPE</span>
      ${[1, 2, 3, 4, 5]
        .map(
          (n) => `<button class="btn ghost rpe-btn${cur === n ? " on" : ""}" type="button" data-rpe-date="${escapeHtml(dateStr)}" data-rpe-val="${n}" aria-pressed="${cur === n}" title="${RPE_LABELS[n]}">${n}</button>`
        )
        .join("")}
      ${cur ? `<span style="font-size:12px;color:var(--muted)">${escapeHtml(RPE_LABELS[cur] || "")}</span>` : ""}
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
          toast(next ? `已记录体感 RPE ${next}` : "已清除体感评分");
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
        hint.textContent = `已选 ${shortMd(state.swapPick)} · 再点另一天，选交换还是插入`;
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
              `<button class="btn primary" type="button" data-move="swap">和这天交换</button>`,
              "两天的课互换，别的日子不变。"
            )}
            ${actionRow(
              `<button class="btn" type="button" data-move="insert">插到这天</button>`,
              insertHint(from, to)
            )}
          </div>
          <div class="confirm-actions" style="margin-top:12px">
            <button class="btn" type="button" data-move="cancel">取消</button>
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
    const t = shortDateCn(to);
    if (shiftDateStr(from, -1) === to || shiftDateStr(from, 1) === to)
      return `${f} 的课挪到 ${t}，${t} 的课挪到 ${f}。`;
    return from > to
      ? `${f} 的课挪到 ${t}，${t} 到 ${shortDateCn(shiftDateStr(from, -1))} 的课各往后挪一天。`
      : `${f} 的课挪到 ${t}，${shortDateCn(shiftDateStr(from, 1))} 到 ${t} 的课各往前挪一天。`;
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
      throw new Error("演示模式仅支持体验浏览，请登录后保存自己的记录");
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
      throw new Error(data.error || "未登录");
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
    password: "密码",
    google: "Google",
    github: "GitHub",
    wechat: "微信",
    xiaohongshu: "小红书",
    phone: "手机号",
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
    return !!(
      (Array.isArray(info?.providers) && info.providers.length) ||
      info?.smsEnabled ||
      info?.xhsEnabled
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
          <label for="login-sms-phone">手机号</label>
          <input id="login-sms-phone" data-sms-phone type="tel" inputmode="tel"
                 value="${escapeHtml(prefill)}" placeholder="输入 11 位大陆手机号" autocomplete="tel" required />
        </div>
        <button class="btn primary login-submit" type="submit" data-sms-next>继续</button>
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
        nextBtn.textContent = "发送验证码中…";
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
          nextBtn.textContent = "继续";
          msgEl.style.color = "var(--ember-text)";
          msgEl.textContent = err.message || "发送失败，请重试";
        }
      };
    }

    function startCooldown(btn, seconds) {
      stopLoginSmsTimer();
      let left = Number(seconds) || 60;
      btn.disabled = true;
      btn.textContent = `${left}s 后重发`;
      _loginSmsTimer = setInterval(() => {
        left -= 1;
        if (left <= 0) {
          stopLoginSmsTimer();
          btn.disabled = $("[data-sms-submit]", slot).disabled;
          btn.textContent = "重新发送";
        } else {
          btn.textContent = `${left}s 后重发`;
        }
      }, 1000);
    }

    function renderStep2(cooldownSec) {
      slot.innerHTML = `<form class="login-sms" data-sms-step="2">
        <div class="sms-step-head">
          <p class="auth-note">验证码已发送至 <b>${escapeHtml(savedMask)}</b></p>
          <button class="linkish" type="button" data-sms-edit>修改手机号</button>
        </div>
        <div class="field">
          <label for="login-sms-code">短信验证码</label>
          <div class="login-phone-row">
            <input id="login-sms-code" data-sms-code type="text" inputmode="numeric" maxlength="8"
                   placeholder="输入 6 位验证码" autocomplete="one-time-code" required />
            <button class="btn ghost" type="button" data-sms-resend disabled></button>
          </div>
        </div>
        <button class="btn primary login-submit" type="submit" data-sms-submit>验证并继续</button>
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
          msgEl.textContent = "验证码已重新发送";
          startCooldown(resendBtn, res.cooldownSec || 60);
        } catch (err) {
          resendBtn.disabled = false;
          msgEl.style.color = "var(--ember-text)";
          msgEl.textContent = err.message || "发送失败，请重试";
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
          msgEl.textContent = err.message || "验证失败";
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
    panel.innerHTML = `<p class="hint" style="margin:6px 0">正在生成小红书扫码授权…</p>`;
    try {
      const data = await api("/api/auth/oauth/xiaohongshu/start", {
        method: "POST",
        body: JSON.stringify({ purpose }),
      });
      const qr = escapeHtml(data.qrUrl || "");
      const codeNote = data.userCode ? ` · 确认码 <b>${escapeHtml(data.userCode)}</b>` : "";
      panel.innerHTML = `<div class="note" style="margin:8px 0">
        <p style="margin:0 0 6px">请用小红书 App 扫码或在手机端打开授权链接完成确认${codeNote}：</p>
        <p style="margin:0 0 8px;word-break:break-all"><a style="color:var(--acid)" href="${qr}" target="_blank" rel="noopener">${qr}</a></p>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <span id="xhs-poll-status" style="color:var(--muted);font-size:12px">等待扫码确认…</span>
          <button class="linkish" type="button" id="xhs-poll-cancel">取消</button>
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
            if (st) st.textContent = res.state === "denied" ? "已取消小红书授权" : "二维码已过期，请重新点击发起";
            return;
          }
          _xhsPollTimer = setTimeout(poll, Math.max(2000, (res.intervalSec || 3) * 1000));
        } catch (err) {
          stopXhsPoll();
          const st = $("#xhs-poll-status", panel);
          if (st) st.textContent = err.message || "轮询失败，请重试";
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
        msgEl.textContent = `验证码已发送至 ${res.phoneMask || "手机号"}`;
        codeInput.focus();
        let left = res.cooldownSec || 60;
        sendBtn.textContent = `${left}s 后重发`;
        clearInterval(timer);
        timer = setInterval(() => {
          left -= 1;
          if (left <= 0) {
            clearInterval(timer);
            sendBtn.disabled = false;
            sendBtn.textContent = "获取验证码";
          } else {
            sendBtn.textContent = `${left}s 后重发`;
          }
        }, 1000);
      } catch (err) {
        sendBtn.disabled = false;
        msgEl.style.color = "var(--ember-text)";
        msgEl.textContent = err.message || "发送失败";
      }
    };

    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const phone = phoneInput.value.trim();
      const code = codeInput.value.trim();
      if (!challengeId) {
        msgEl.style.color = "var(--ember-text)";
        msgEl.textContent = "请先获取短信验证码";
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
        msgEl.textContent = err.message || "验证失败";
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
      <label for="account-name">用户名</label>
      <input id="account-name" name="username" ${optional ? "" : "required"} autocomplete="username" autocapitalize="none"
        spellcheck="false" value="${escapeHtml(name)}" placeholder="${optional ? "留空可获得随机运动昵称" : check ? "也是你在 DailyFit 的昵称" : "输入用户名"}">
      ${check ? `<p class="auth-note">汉字或字母开头，支持数字和下划线。含中文 2～24 位，其他 4～24 位。</p>
        <p data-check class="login-feedback" aria-live="polite"></p>` : ""}
    </div>`;
  }

  function secretField(key, label, current = false) {
    return `<div class="field">
      <label for="secret-${key}">${label}</label>
      <div class="secret-row">
        <input id="secret-${key}" type="password" name="${key}" required
          autocomplete="${current ? "current-password" : "new-password"}" placeholder="${current ? "输入" + label : key === "confirm" ? "再次输入密码" : "8～128 位，不能全是数字或空白"}">
        <button type="button" aria-label="显示${label}" data-reveal="${label}">显示</button>
      </div>
    </div>`;
  }

  function newSecrets(label = "新密码") {
    return secretField("password", label) + secretField("confirm", "确认密码");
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
          hint.textContent = data.available ? "用户名可用" : "用户名已被使用，请换一个";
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
        button.textContent = reveal ? "隐藏" : "显示";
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
          feedback.textContent = "两次输入的密码不一致";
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
      title.textContent = "创建新账号";
      title.classList.remove("visually-hidden-auth");
      if (intro) intro.hidden = true;
      if (demoEntry) demoEntry.hidden = true;
      if (footer) footer.hidden = true;
      if (ownerLogin) ownerLogin.hidden = true;
      renderLoginProviders(info, false);
      root.innerHTML = `<p class="auth-note">这个${escapeHtml(IDENTITY_LABELS[pending] || pending)}身份还没有关联账号。已有账号？请返回登录，再从「账号」页绑定，以保留原来的训练记录。</p>
        ${open ? accountForm(nameField("", true, true), "创建账号并登录") : '<p>当前暂未开放注册</p>'}
        <button type="button" class="btn ghost login-submit" id="cancel-signup">返回登录已有账号</button>`;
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

    const effectiveMode = mode === "primary" && !quick && pwEnabled ? "password-login" : mode;

    if (effectiveMode === "primary") {
      title.textContent = open ? "登录或注册" : "登录";
      title.classList.remove("visually-hidden-auth");
      if (intro) {
        intro.hidden = !open;
        intro.textContent = pwEnabled ? "新用户验证后，请确认创建账号" : "新用户验证后自动创建账号";
      }
      renderLoginProviders(info, true);
      if (pwEnabled) {
        root.innerHTML = `<div class="auth-secondary-entry">
          <button class="linkish" type="button" id="use-password-login">使用用户名密码登录</button>
        </div>`;
        $("#use-password-login", root).onclick = () => {
          renderCredentials(info, "password-login");
          $(".account-form input", root)?.focus();
        };
      }
      return;
    }

    if (!pwEnabled) {
      renderLoginProviders(info, true);
      return;
    }

    const register = effectiveMode === "password-register" && open;
    title.textContent = register ? "用用户名注册" : "用户名密码登录";
    title.classList.remove("visually-hidden-auth");
    if (intro) intro.hidden = true;
    renderLoginProviders(info, false);
    root.innerHTML = `${quick ? '<button class="linkish auth-back" type="button" id="back-to-primary">← 返回其他登录方式</button>' : ""}
      ${accountForm(nameField("", register) + (register ? newSecrets("密码") : secretField("password", "密码", true)),
                     register ? "注册并登录" : "登录")}
      <div class="auth-links">
        ${open ? `<button class="linkish" type="button" id="toggle-password-mode">${register ? "已有账号？返回登录" : "还没有账号？用用户名注册"}</button>` : "<span></span>"}
        ${register ? "" : '<button class="linkish" type="button" id="forgot-password">忘记密码？</button>'}
      </div>
      <p class="auth-note" id="recover-help" hidden>请用已绑定的手机号或第三方账号登录，再到「账号」页重置密码。仅设置了密码的账号暂时无法自助找回。</p>`;
    $("#back-to-primary", root)?.addEventListener("click", () => {
      renderCredentials(info, "primary");
      $("#login-title")?.focus();
    });
    $("#toggle-password-mode", root)?.addEventListener("click", () => {
      renderCredentials(info, register ? "password-login" : "password-register");
      $(".account-form input", root)?.focus();
    });
    $("#forgot-password", root)?.addEventListener("click", () => {
      const p = $("#recover-help", root);
      p.hidden = !p.hidden;
    });
    wireForm(root, async data => {
      await authPost(register ? "password/register" : "password/login", data);
      if (register) {
        await checkAuthAndLoad();
        toast("注册成功！建议在「账号」页绑定备用登录方式，方便找回密码。", 6500);
      } else location.replace("/");
    });
  }

  function avatarImage(info) {
    return `<img class="profile-avatar" src="${avatarSource(info)}" alt="${info.avatar ? "个人头像" : "默认杠铃头像"}">`;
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
      pick.textContent = busy ? "正在保存…" : idleLabel;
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
        error.textContent = "请选择不超过 5 MB 的 JPG、PNG 或 WebP 图片";
        return;
      }
      const img = new Image();
      img.alt = "新头像预览";
      img.className = "profile-avatar";
      const url = URL.createObjectURL(picture);
      img.onload = img.onerror = () => {
        URL.revokeObjectURL(url);
        if (file.files[0] !== picture || uploading) return;
        if (!img.naturalWidth) {
          clear();
          error.textContent = "无法读取这张图片，请换一张";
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
        await refreshAccount("头像已更新");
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
        await refreshAccount("已恢复默认头像");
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
              <button class="linkish" id="avatar-pick">${info.avatar ? "更换头像" : "上传头像"}</button>
              ${info.avatar ? '<button class="linkish" id="avatar-reset">恢复默认</button>' : ""}
            </div>
            <small>JPG、PNG 或 WebP，最大 5 MB</small>
          </div>
        </div>
        <button class="btn ghost" data-edit="username">修改用户名</button>
      </div>
      <p role="alert" id="avatar-error" class="login-feedback"></p>
      <p class="auth-note">用户名也是昵称。${info.autoName ? "这是随机昵称，首次改名不占每月 3 次额度。" : `本月还可修改 ${info.changesLeft} 次，每月 1 日重置。`}</p>
      <div class="profile-row">
        <div><h2>密码登录</h2><span class="auth-note">${info.hasPassword ? "已设置" : "未设置"}</span></div>
        <div class="top-actions">
          ${info.hasPassword ? `<button class="btn ghost" data-edit="change">修改密码</button>
            ${info.canReset ? '<button class="btn ghost" data-edit="reset">重置密码</button>' : ""}
            <button class="linkish" data-unlink="password">解绑密码</button>`
          : '<button class="btn ghost" data-edit="bind">设置密码</button>'}
        </div>
      </div>
      ${info.hasPassword && !info.identities.length ? '<p class="auth-note">建议绑定备用登录方式，忘记密码时可用它找回账号。</p>' : ""}
      ${!info.recentLogin ? '<p class="auth-note">为保护账号，请重新登录后在 10 分钟内修改账号或绑定信息。</p>' : ""}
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
      panel.innerHTML = accountForm(fields, action) + '<button class="linkish" type="button" data-close>取消</button>';
      $("[data-close]", panel).onclick = () => { panel.hidden = true; panel.replaceChildren(); };
      wireForm(panel, submit);
      $("input,button", panel).focus();
      panel.scrollIntoView({block:"nearest"});
    }
    $$("[data-edit]", root).forEach(b => b.onclick = () => {
      const op = b.dataset.edit;
      const rename = op === "username";
      const fields = rename ? nameField(info.username || "")
        : (op === "change" ? secretField("currentPassword", "当前密码", true) : "") + newSecrets();
      const note = rename && info.hasPassword ? "保存后请用新用户名登录，原名将可供其他人注册。"
        : op === "reset" ? "你已通过其他登录方式验证身份，可以直接设置新密码。" : "";
      edit(fields + (note ? `<p class="auth-note">${note}</p>` : ""), "确认保存", async data => {
        if (op === "bind") data.username = info.username;
        await authPost(rename ? "username" : "password/" + op, data);
        await refreshAccount(rename ? "用户名已保存" : "密码已保存，其他设备已退出登录");
      });
    });
    $$("[data-unlink]", root).forEach(b => b.onclick = () => {
      const provider = b.dataset.unlink;
      const label = IDENTITY_LABELS[provider];
      edit(`<p>确认解绑${escapeHtml(label)}？</p>
        <p class="auth-note">训练数据和用户名会保留。其他设备将退出登录，当前设备若使用此方式登录也会退出。</p>`,
        "确认解绑", async () => {
          const res = await authPost("unlink", {provider, bindingId:b.dataset.binding});
          if (res.signedOut) location.replace("/");
          else await refreshAccount("已解绑" + label);
        });
    });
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
    const list = Array.isArray(authInfo?.providers) ? authInfo.providers : [];
    const xhs = !!authInfo?.xhsEnabled;
    const sms = !!authInfo?.smsEnabled;
    const smsPaused = !!authInfo?.smsPaused;
    if (!list.length && !xhs && !sms && !smsPaused) {
      box.innerHTML = "";
      box.classList.remove("show");
      box.hidden = true;
      return;
    }
    const oauthBtns = list.map((provider) => {
      const name = IDENTITY_LABELS[provider.id];
      const label = name
        ? `使用 ${name}${provider.id === "wechat" ? "扫码" : ""} 继续`
        : provider.label || "使用第三方账号继续";
      return `<a class="btn ghost login-provider" href="${escapeHtml(provider.href || "#")}">${escapeHtml(label)}</a>`;
    });
    if (xhs) {
      oauthBtns.push(`<button class="btn ghost login-provider" type="button" id="login-xhs-btn">使用小红书扫码继续</button>`);
    }
    const parts = [];
    if (sms) {
      parts.push(`<div id="login-sms-slot"></div>`);
    } else if (smsPaused) {
      parts.push(`<p class="auth-note">短信验证码当前已暂停，请使用其他登录方式。</p>`);
    }
    if ((sms || smsPaused) && oauthBtns.length) {
      parts.push(`<div class="auth-divider">或</div>`);
    }
    if (oauthBtns.length) {
      parts.push(`<div class="login-oauth-grid">${oauthBtns.join("")}</div>`);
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

  async function checkAuthAndLoad() {
    try {
      state.auth = await api("/api/auth/status");
      renderCredentials(state.auth);
      $("#login-gate").classList.remove("pending");
      if (state.auth.authRequired && !state.auth.authenticated) {
        showLogin(true);
        return;
      }
      showLogin(false);
      if (["#account", "#bind-conflict"].includes(window.location.hash)) {
        if (window.location.hash === "#bind-conflict") toast("该登录方式已绑定其他账号，无法重复绑定", 6000);
        showView("account");
        history.replaceState(null, "", window.location.pathname);
      }
      await refresh();
      if (window.location.hash === "#analytics" && canViewStats()) showView("analytics");
    } catch (e) {
      toast("无法连接服务: " + e.message);
    }
  }

  async function enterDemoMode() {
    $("#app").classList.add("loading");
    try {
      const res = await fetch("/api/demo/state", { credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || "无法加载演示数据");
      state.demoMode = true;
      state.data = data;
      state.bodyMetrics = null;
      state.coachReview = null;
      state.webhooks = null;
      state.apiTokens = null;
      state.lastSecretBanner = null;
      state.agentPrompt = null;
      showLogin(false);
      syncCalToToday();
      render();
      toast("已进入演示模式（只读体验）");
    } catch (e) {
      toast("加载演示失败: " + e.message);
    } finally {
      $("#app").classList.remove("loading");
    }
  }

  function exitDemoMode() {
    state.demoMode = false;
    state.data = null;
    state.bodyMetrics = null;
    state.coachReview = null;
    state.webhooks = null;
    state.apiTokens = null;
    state.lastSecretBanner = null;
    state.agentPrompt = null;
    $("#demo-banner")?.classList.remove("show");
    window.DailyFitTimer?.setVisible(false);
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
      if (!String(e.message).includes("未登录")) toast("加载失败: " + e.message);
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
      name: "哔哩哔哩",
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

  // P6 起只有一种休息（「跳过」删了）：这天不排课，主课挪到下一天。
  function extrasOnlyNote() {
    return "休息";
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
      .map((v, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yC(v).toFixed(1)}" r="4" class="dot-c${weeks[i].ongoing ? " ongoing" : ""}"><title>${escapeHtml(weeks[i].label)}：${v} 次</title></circle>`)
      .join("");
    const dotsD = durs
      .map((v, i) => {
        const label = fmtDuration(weeks[i].durationSec || 0, unit);
        return `<circle cx="${xAt(i).toFixed(1)}" cy="${yD(v).toFixed(1)}" r="${weeks[i].ongoing ? 6 : 4}" class="dot-d${weeks[i].ongoing ? " ongoing" : ""}"><title>${escapeHtml(weeks[i].label)}：${label}</title></circle>`;
      })
      .join("");
    const xLabels = weeks
      .map((w, i) => `<text x="${xAt(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" class="axis-x">${w.ongoing ? "本周·进行中" : escapeHtml(w.label)}</text>`)
      .join("");
    return `<svg class="dual-line-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="近 5 周训练次数与时长，折线连接已结束的周，空心点表示本周累计">
      ${grid}
      <text x="${pad.l}" y="12" class="axis-l cap">次数</text>
      <text x="${pad.l + iw}" y="12" text-anchor="end" class="axis-r cap">${unit === "h" ? "小时" : "分钟"}</text>
      <polyline class="line-d" fill="none" points="${trendPoints(durs, yD)}"/>
      <polyline class="line-c" fill="none" points="${trendPoints(counts, yC)}"/>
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
    return n === 2 ? "两节" : `${n} 节`;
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
      if (!title) return "自定义";
      // keep cell readable
      return title.length > 14 ? title.slice(0, 12) + "…" : title;
    }

    // 这节课是从哪个片单排出来的。P6 之前固定下来的日子只留了个名字快照，照原样用。
    const pl = playlists()[pid];
    const name = pl ? displayNameOf(pl) : listName;
    if (name) return `${cellName(name)}${day}`;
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

  function shiftDateStr(dateStr, days) {
    const d = new Date(dateStr + "T00:00:00");
    d.setDate(d.getDate() + days);
    return localDateStr(d);
  }

  /** `2026-09-25` → `9月25日`。月和日都不补零，不带星期——要塞进按钮里。 */
  function shortDateCn(dateStr) {
    const [, m, day] = String(dateStr).split("-");
    return `${Number(m)}月${Number(day)}日`;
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
      ? { day: "今天", next: "明天" }
      : { day: "这天", next: "第二天" };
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
          `<button class="btn" type="button" data-act="split-last">拆开</button>`,
          `${w.day}只练一节，多出来的那节挪到${w.next}。`
        )
      : "";
    const planActions = settled
      ? (canOverride
          ? `<div class="action-grid"><button class="btn" type="button" data-act="override">改主课视频</button></div>`
          : "") + splitRow
      : isRest
      ? actionRow(
          `<button class="btn danger" type="button" data-act="rest">取消休息</button>`,
          `${w.day}照常练，后面的课都提前一天。`
        )
      : [
          actionRow(
            `<button class="btn danger" type="button" data-act="rest">休息</button>`,
            `${w.day}不练，这节课挪到${w.next}。`
          ),
          actionRow(
            `<button class="btn" type="button" data-act="override">改主课视频</button>`,
            `${w.day}换个视频练，原来这节课挪到${w.next}。`
          ),
          mergeTarget
            ? actionRow(
                `<button class="btn" type="button" data-act="merge-into-prev">${
                  mergeTarget.date === shiftDateStr(dateStr, -1)
                    ? "放在前一天训练"
                    : `放在 ${shortDateCn(mergeTarget.date)} 训练`
                }</button>`,
                mergeTarget.date === shiftDateStr(dateStr, -1)
                  ? `这节课挪到前一天一起练，后面的课都提前一天。`
                  : `这节课挪到 ${shortDateCn(mergeTarget.date)} 一起练，后面的课都提前一天。`
              )
            : "",
          splitRow,
          isManualDate(dateStr)
            ? actionRow(
                `<button class="btn" type="button" data-act="restore-auto">恢复自动排课</button>`,
                `${w.day}改回按片单自动排的课，后面的课可能跟着挪。`
              )
            : "",
        ].join("");
    d.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <div>
          <h2 id="drawer-title">${escapeHtml(row.dateLabel || dateStr)}</h2>
          <div class="sub">${escapeHtml(dateStr)} · 当天操作${
            settled ? "" : " · 拖到另一天：交换或插入"
          }</div>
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
            // A 并课 day draws from two playlists, so one pill would mislead.
            row.playlistName && mains.length <= 1
              ? `<span class="pill" title="${escapeHtml(row.playlistName)}">${escapeHtml(
                  rowPlaylistName(row)
                )}</span>`
              : ""
          }
          ${
            !isRest && row.kind === "custom"
              ? `<span class="pill sky">自选视频</span>`
              : ""
          }
          ${manual ? `<span class="pill rest">已固定</span>` : ""}
        </div>
        ${
          manual
            ? `<p class="manual-day-note">这天的安排不会随片单自动变化；${
                isRest ? "点下方的取消休息即可恢复自动排课。" : "可在下方恢复自动排课。"
              }</p>`
            : ""
        }
      </section>
      <section>
        <h3>主课</h3>
        ${
          isRest
            ? `<p style="color:var(--muted);font-size:13px">${
                extrasOnly ? "这天休息，只做了加练。" : escapeHtml(row.restReason || "休息")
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
        <div class="action-list">
          ${planActions}
          ${actionRow(
            `<button class="btn" type="button" data-act="extra">＋ 加练</button>`,
            `${w.day}的课照常，另外多练一节；练过的课之后不再重复排。`
          )}
        </div>
        ${
          isRest
            ? ""
            : `<div class="action-grid" style="margin-top:8px"><button class="btn primary" type="button" data-act="complete">${
                row.completed ? "取消完成" : "标记完成"
              }</button>${
                row.completed && modules().shareCard && window.DailyFitShare
                  ? `<button class="btn ghost" type="button" data-share-date="${escapeHtml(row.date)}">生成打卡图</button>`
                  : ""
              }</div>${rpePickerHtml(row.date, state.data?.store?.days?.[row.date]?.rpe)}`
        }
        ${
          isRest && extrasOnly && modules().shareCard && window.DailyFitShare
            ? `<div class="action-grid" style="margin-top:8px"><button class="btn ghost" type="button" data-share-date="${escapeHtml(row.date)}">生成打卡图</button></div>`
            : ""
        }
        ${
          settled
            ? `<p style="margin:10px 0 0;font-size:12px;color:var(--faint)">这一天已经过去，排到的课不会再变。</p>`
            : ""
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
        await runBusy("保存中…", async () => {
          if (row.kind === "rest") {
            await patchDay(dateStr, { status: "planned", restReason: "" });
            toast("已取消休息");
          } else {
            await patchDay(dateStr, { status: "rest", restReason: "休息", completed: false });
            toast("已设为休息");
          }
        });
        return;
      }
      if (act === "merge-into-prev") {
        const target = mergeTargetOf(dateStr);
        if (!target) {
          toast("前一天不是训练日，挪不过去");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { trainWithPreviousDay: true });
          toast(`已挪到 ${shortDateCn(target.date)}`);
        });
        return;
      }
      if (act === "restore-auto") {
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { restoreAuto: true });
          toast("已恢复自动排课");
        });
        return;
      }
      if (act === "split-last") {
        const count = (mainsOf(row).length || 1) - 1;
        if (count < 1) {
          toast("当天只有一节，拆不了");
          return;
        }
        await runBusy("保存中…", async () => {
          await patchDay(dateStr, { courseCount: count });
          toast(`已拆开 · 当天 ${mainsCountLabel(count)}`);
        });
        return;
      }
      if (act === "complete") {
        if (row.kind === "rest") {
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
      <form id="link-form">
        <div class="field"><label for="link-url">单集视频链接</label><input id="link-url" type="url" placeholder="YouTube 或哔哩哔哩链接" /></div>
        <div class="field"><label for="link-title">标题（可选）</label><input id="link-title" type="text" placeholder="解析失败时使用" /></div>
        <button class="btn primary" type="submit" id="link-go">解析并应用</button>
      </form>
    `;
    $("#link-url").focus();
    $("#link-form").onsubmit = async (ev) => {
      ev.preventDefault();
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
            const past = isSettledDate(dateStr);
            await patchDay(dateStr, { overrideVideo: v, mainOverrideVideoId: v.id });
            toast(
              past
                ? "已记下这天实际练的课"
                : `已换成这个视频，原来这节课挪到${dayWords(dateStr).next}`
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

  /** 交换或插入（P9 spec §3.1、§3.2）。`how` 是 `askMove` 给的 `"swap"` / `"insert"`。 */
  async function moveDay(how, from, to) {
    if (!from || !to || from === to) return;
    const swap = how === "swap";
    try {
      toast(
        swap
          ? `交换 ${shortMd(from)} ↔ ${shortMd(to)} …`
          : `把 ${shortMd(from)} 插到 ${shortMd(to)} …`
      );
      state.data = await api(swap ? "/api/days/swap" : "/api/days/insert", {
        method: "POST",
        body: JSON.stringify(swap ? { dateA: from, dateB: to } : { from, to }),
      });
      state.swapMode = false;
      state.swapPick = null;
      toast(swap ? "已交换两天内容" : `已插到 ${shortMd(to)}`);
      render();
      $(`#cal-grid button[data-date="${to}"]`)?.focus();
    } catch (e) {
      toast((swap ? "交换失败: " : "插入失败: ") + e.message);
    }
  }

  function render() {
    if (!state.data) return;
    const t = state.data.today;
    const wd = t && t.length >= 10 ? "日一二三四五六"[new Date(t + "T00:00:00").getDay()] : "";
    $("#banner-today").textContent = wd ? `今天 ${shortDateCn(t)}（周${wd}）` : `今天 ${t}`;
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
    return `第 ${card.round} 遍 · ${card.done}/${card.total}`;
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
      return `<p class="note">去片库打开跟练，就能开始排课。</p>`;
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
        ${box("这一遍还剩", s.remainingThisRound, "跟练中的片单里，这一遍还没练过的节数")}
        ${box("练过的课", s.practicedCourses, "打过卡的日子上一共练了多少节")}
        ${box("加练", s.practicedExtras, "打过卡的日子上一共多练了多少次", "var(--sky)")}
      </div>`;
  }

  function buildSharePayload(row) {
    if (!row) return null;
    const dateStr = row.date || todayDateStr();
    const baseDate = dateStr.length >= 10 ? new Date(dateStr + "T00:00:00") : new Date();
    const wd = dateStr.length >= 10 ? "周" + "日一二三四五六"[baseDate.getDay()] : "";
    const mains = mainsOf(row);
    const mainTitles = mains.map((m) => mainEntryLabel(m, row)).filter(Boolean);
    const extraTitles = (row.extras || []).map((ex) => ex.title || ex.url || "加练").filter(Boolean);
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
    if (!payload) return toast("暂无可分享的训练记录");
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
        ? `<div class="dfv-today-mini" title="今日目标肌群">${window.DailyFitViz.renderMiniBodySvg(row.muscles, { size: "mini", showLabels: false })}</div>`
        : "";

    const progHtml = playlistProgressHtml(playlistProgress);

    const next = schedule()
      .filter((r) => r.date >= today)
      .slice(0, 4)
      .map(
        (r) => timelineRow(r, `
          <strong>${
            r.extrasOnly
              ? "加练日"
              : r.kind === "rest"
                ? escapeHtml(r.restReason || "休息")
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <span class="tl-desc">${
            r.extrasOnly
              ? escapeHtml(extrasSummary(r))
              : r.kind === "rest"
                ? "这天不排课"
                : mainsOf(r).length > 1
                  ? `${mainsCountLabel(mainsOf(r).length)} · 合计 ${fmtMin(mainsDurationSec(r))}`
                  : escapeHtml(mainsKeywords(r).join(" · "))
          }</span>`)
      )
      .join("");

    $("#view-today").innerHTML = `
      <div class="topbar">
        <div>
          <h1>今日训练</h1>
          <p>查看今天的课程、打卡和加练。</p>
        </div>
        <div class="top-actions">
          ${canShareToday ? `<button class="btn ghost" type="button" data-share-date="${dateStr}">生成打卡图</button>` : ""}
          <button class="btn ghost" type="button" data-open="${dateStr}">当天详情</button>
          ${
            row && !isRest && mains.length
              ? `<button class="btn primary" type="button" data-quick-complete="${dateStr}">${
                  row?.completed ? "已完成 ✓" : "标记完成"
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
              <h2>${extrasOnly ? "加练" : "主课"}</h2>
              <span class="pill ${extrasOnly ? "sky" : isRest ? "rest" : "acid"}">${
                extrasOnly
                  ? "加练日"
                  : isRest
                    ? "休息"
                    : row?.playlistName
                      ? escapeHtml(rowPlaylistName(row))
                      : row?.kind === "custom"
                        ? "自选视频"
                        : "—"
              }</span>${multi ? `<span class="pill sky">${mainsCountLabel(mainCards.length)}</span>` : ""}
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
              <div class="hero-date" style="margin-bottom:0">${escapeHtml(row?.dateLabel || dateStr)}</div>
              ${miniMuscleHtml}
            </div>
            ${
              !row || (!isRest && !mains.length)
                ? `<p class="review-empty">今天没有安排主课。</p>`
                : isRest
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
                  </div>
                  ${rpePickerHtml(dateStr, state.data?.store?.days?.[dateStr]?.rpe)}`
            }
          </div>
          <div class="stack">
            <div class="card">
              <div class="card-head"><h3>跟练中的片单进度</h3></div>
              ${progHtml}
            </div>
            <div class="card">
              <div class="card-head"><h3>接下来</h3></div>
              <div class="timeline">${next || emptyLine("暂无接下来的课程")}</div>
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
          await runBusy("保存中…", async () => {
            await patchDay(btn.dataset.quickComplete, { completed: !r?.completed });
            if (state.view === "today" && document.activeElement === document.body)
              $("#view-today [data-quick-complete]")?.focus();
            toast("已更新完成状态");
          });
        } catch (e) {
          toast(e.message);
        }
      };
    });
  }

  function timelineRow(row, content) {
    const weekday = "日一二三四五六"[new Date(row.date + "T00:00:00").getDay()];
    return `<button class="tl-item" type="button" data-open="${row.date}">
      <time class="tl-date" datetime="${row.date}">${shortMd(row.date)}<small>周${weekday}</small></time>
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
          return `${playlistName(pid)} 第${nth[pid]}节`;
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
    if (uniq.length === 1) return `${playlistName(uniq[0])} 从头练到尾，再从头来`;
    return (
      uniq
        .slice(0, 3)
        .map((pid) => `${playlistName(pid)} 每节练一次`)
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
        <div class="card-head"><h2>排课</h2></div>
        <p class="note">片库里打开跟练的片单会排进日历。这里决定<b>哪天练哪个片单</b>；
          已经过去的日子一天都不会变。</p>

        <h3 style="margin:16px 0 6px">① 从哪天开始</h3>
        ${startDateStepHtml(settings)}

        <details class="rotation-step" id="rotation-step" ${
          state.rotationOpen ?? (rotationHintDue() || dirty || mode === "manual")
            ? "open"
            : ""
        }>
          <summary>
            <h3 style="margin:18px 0 6px">② 怎么轮着来</h3>
            ${
              order.length
                ? `<p class="note">现在是：<b>${escapeHtml(now)}</b></p>`
                : `<p class="note">还没有片单参与排课。去片库打开跟练，就能开始排课。</p>`
            }
          </summary>
          ${
            rotationHintDue()
              ? `<p class="note" style="border-color:var(--acid)">你现在跟着练两个以上的片单了。
                   默认是轮流来，下面随时能改。</p>`
              : ""
          }
          ${modes}
          <div class="top-actions" style="flex-wrap:wrap;gap:8px;margin-top:10px">
            <button class="btn primary" type="button" id="order-save" ${
              dirty ? "" : "disabled"
            }>保存，按这个排</button>
            <button class="btn ghost" type="button" id="order-reset" ${
              dirty ? "" : "hidden"
            }>不改了</button>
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
            ? card("weighted", "偏重一个", `主要练「${playlistName(lead)}」，其它的穿插着来。`,
                   orderExample(weighted))
            : ""
        }
        ${
          ids.length > 1
            ? card(
                "sequential",
                "一个练完再练下一个",
                `先把「${playlistName(lead)}」每一节练一次，再换「${playlistName(
                  rest[0]
                )}」，轮着来。`,
                sequentialExample([lead, ...rest])
              )
            : ""
        }
        ${card("single", "只练一个", `这阵子只排「${playlistName(lead)}」，其它的先放着。`,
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
                  playlistName(t.id)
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
        (pid, i) => `
        <span class="order-chip" data-chip="${i}">
          <b>${escapeHtml(playlistName(pid))}</b>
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
        toast("排好了");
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
            manual ? `<span class="day-manual">已固定</span>` : ""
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
              ? "加练日"
              : r.kind === "rest"
                ? "休息 · " + escapeHtml(r.restReason || "")
                : escapeHtml(mainsHeadline(r))
          }</strong>
          <span class="tl-desc">${
            r.extrasOnly
              ? `${extrasOnlyNote(r)} · ${escapeHtml(extrasSummary(r))}`
              : (r.kind === "rest"
                  ? "这天不排课"
                  : escapeHtml(mainsTitles(r)).slice(0, 80) +
                    (mainsDurationLabel(r) != null ? ` · ${mainsDurationLabel(r)}` : "")) +
                ((r.extras || []).length ? ` · +加练×${r.extras.length}` : "")
          }</span>`)
      )
      .join("");

    const touchHelp = isCoarsePointer()
      ? "点一天打开详情。要挪课：点「交换」，再点两天，选交换还是插入。"
      : "点一天打开详情；拖到另一天：选交换还是插入。也可点「交换」后点选两天。";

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
            ? `已选 ${shortMd(state.swapPick)} · 再点另一天，选交换还是插入`
            : state.swapMode
              ? "交换模式：点第一天，再点第二天。点「取消」退出。"
              : ""
        }</p>
        <div class="cal-grid${state.swapMode ? " swap-mode" : ""}" id="cal-grid">
          <div class="cal-dow">一</div><div class="cal-dow">二</div><div class="cal-dow">三</div>
          <div class="cal-dow">四</div><div class="cal-dow">五</div><div class="cal-dow">六</div><div class="cal-dow">日</div>
          ${calHtml}
        </div>
        <p class="cal-legend">点日期看详情 · 拖到另一天：交换或插入 · 绿点主课 · 蓝点加练 · 虚线休息</p>
      </div>
      ${arrangeCardHtml()}
      <div class="card">
        <h2>排期列表 · ${year}年${month + 1}月</h2>
        <div class="timeline">${
          list ||
          `<p class="note" style="padding:12px 0">本月暂无排期（可左右翻月，或点「本月」回到今天）</p>`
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
      if (state.swapMode) exitSwapMode("已退出交换");
      else enterSwapMode();
    };
    $("#swap-cancel").onclick = () => {
      exitSwapMode("已退出交换");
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
          toast("已经过去的日子不能交换或插入");
          return;
        }
        if (!state.swapPick) {
          setSwapPick(ds);
          toast(`已选 ${shortMd(ds)} · 再点另一天`);
          return;
        }
        if (state.swapPick === ds) {
          toast("再点另一天，或点「取消」退出");
          return;
        }
        const from = state.swapPick;
        const how = await askMove(from, ds);
        if (!how) {
          toast("已取消");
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
          toast("已经过去的日子不能交换或插入");
          return;
        }
        if (!to || from === to) return;
        state._ignoreNextCalClick = true;
        const how = await askMove(from, to);
        // 放下那一下要是带出了一次 click，弹窗盖着、它落在遮罩上（askMove 不认没有按下的
        // click）；这个标记就没人消费，不清掉的话，选完之后点日历的下一下会被吞掉。
        state._ignoreNextCalClick = false;
        if (!how) {
          toast("已取消");
          return;
        }
        moveDay(how, from, to);
      });
    });
  }

  const logStatuses = { all: "全部", done: "已完成", rest: "休息", unfinished: "未完成" };

  function logStatus(row) {
    if (row.extrasOnly) return "done";
    if (row.kind === "rest") return "rest";
    return row.completed ? "done" : "unfinished";
  }

  function logRow(r) {
    const status = logStatus(r);
    const tone = { done: "ok", rest: "rest", unfinished: "ember" }[status];
    const extra = r.extrasOnly ? "加练日" : r.extras?.length ? `+${r.extras.length} 加练` : "";
    const rowHtml = timelineRow(r, `
            <span class="log-badges"><span class="pill ${tone}">${logStatuses[status]}</span>
              ${extra ? `<span class="pill sky">${extra}</span>` : ""}</span>
            <strong>${
              r.extrasOnly
                ? escapeHtml((r.extras || [])[0]?.title || "加练") +
                  ((r.extras || []).length > 1 ? ` 等 ${r.extras.length} 项` : "")
                : r.kind === "rest"
                  ? escapeHtml(r.restReason || "休息")
                  : escapeHtml(mainsHeadline(r))
            }</strong>
            <span class="tl-desc">${
              r.extrasOnly
                ? `${extrasOnlyNote(r)} · ${escapeHtml(extrasSummary(r))} 已计入`
                : r.kind === "rest"
                  ? "这天不排课"
                  : escapeHtml(mainsTitles(r)) +
                    (mainsDurationSec(r) ? ` · ${fmtMin(mainsDurationSec(r))}` : "")
            }</span>`);
    if (status === "done" && modules().shareCard && window.DailyFitShare) {
      return `<div class="tl-row-share" style="display:flex;align-items:center;gap:8px">${rowHtml.replace('class="tl-item"', 'class="tl-item" style="flex:1;min-width:0"')}<button class="btn ghost" type="button" data-share-date="${escapeHtml(r.date)}" style="flex-shrink:0;padding:6px 10px;font-size:12px">分享图</button></div>`;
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
        <div><h1>训练记录</h1><p>按月查看截至今天的训练和休息记录。</p></div>
      </div>
      <div class="card">${months.length ? `
        <div class="log-toolbar">
          <label>月份 <select id="log-month">${months.map((key) =>
            `<option value="${key}" ${key === month ? "selected" : ""}>${key.slice(0, 4)}年${Number(key.slice(5))}月</option>`
          ).join("")}</select></label>
          <div class="log-filters" role="group" aria-label="记录状态">${Object.entries(logStatuses).map(([key, label]) =>
            `<button class="btn" type="button" data-log-status="${key}">${label}</button>`
          ).join("")}</div>
        </div>
        <p class="log-count" role="status"></p><div class="timeline"></div>`
        : emptyLine("暂无训练记录")}</div>`;
    if (!months.length) return;
    const select = $("#log-month", root);
    const filters = $$("[data-log-status]", root);
    const results = $(".timeline", root);
    function updateResults() {
      const rows = history.filter((r) => r.date.startsWith(select.value) &&
        (state.logStatus === "all" || logStatus(r) === state.logStatus));
      filters.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.logStatus === state.logStatus)));
      $(".log-count", root).textContent = `${select.selectedOptions[0].textContent} · ${logStatuses[state.logStatus]} · ${rows.length} 天`;
      results.innerHTML = rows.map(logRow).join("") || emptyLine("这个月没有符合条件的记录");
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
          <span class="fact-meta">${escapeHtml(roundText(r))} · 练过 ${r.courses} 节 / ${
          r.sessions
        } 次${r.following ? " · 跟练中" : ""}</span>
        </div>`
      )
      .join("");
    return `<div class="card">
      <div class="card-head"><h2>片单练了多少</h2></div>
      ${body || emptyLine("还没有练过任何片单里的课。")}
    </div>`;
  }

  function reviewRoundsHtml(rows) {
    // 「一遍 = 片单里每一节都至少练过一次」（P5-A3，用户定的）——和进度卡、
    // 首页「这一遍还剩」是同一个「遍」，不是第二个要学的词。
    const shown = rows.slice(0, 12);
    const body = shown
      .map(
        (r) => `<div class="fact-row">
          <strong class="fact-name">${escapeHtml(r.name)} <span class="fact-dim">第 ${
          r.round
        } 遍</span></strong>
          <span class="fact-num">${r.days} 天</span>
          <span class="fact-meta">${span(r.start, r.end)} · 其中练了 ${r.practiceDays} 天</span>
        </div>`
      )
      .join("");
    const more =
      rows.length > shown.length
        ? `<p class="review-empty">更早还有 ${rows.length - shown.length} 遍。</p>`
        : "";
    return `<div class="card">
      <div class="card-head"><h2>一遍用了多久</h2></div>
      ${body || emptyLine("还没有练满过一遍（一遍 = 片单里每一节都至少练过一次）。")}
      ${more}
    </div>`;
  }

  function reviewStreakHtml(s) {
    if (!s.practiceDays) {
      return `<div class="card review-streak">
        <div class="card-head"><h2>连着练的日子</h2></div>
        ${emptyLine("还没有练过的日子。")}
      </div>`;
    }
    const cur = s.current.days
      ? span(s.current.start, s.current.end)
      : `上次练 ${md(s.lastDay)}`;
    return `<div class="card review-streak">
      <div class="card-head"><h2>连着练的日子</h2></div>
      <div class="grid-3">
        <div class="stat">
          <div class="label">当前连着</div>
          <div class="value" style="font-size:28px">${s.current.days} 天</div>
          <div class="sub">${escapeHtml(cur)}</div>
        </div>
        <div class="stat">
          <div class="label">最长连着</div>
          <div class="value" style="font-size:28px;color:var(--sky)">${s.longest.days} 天</div>
          <div class="sub">${escapeHtml(span(s.longest.start, s.longest.end))}</div>
        </div>
        <div class="stat">
          <div class="label">练过的日子</div>
          <div class="value" style="font-size:28px">${s.practiceDays} 天</div>
          <div class="sub">${escapeHtml(md(s.firstDay))} 起</div>
        </div>
      </div>
      <p class="review-note">休息算断，只数真的练了的日子；今天还没过完，不算。</p>
    </div>`;
  }

  function reviewGapsHtml(gaps) {
    const shown = gaps.slice(0, 12);
    const body = shown
      .map(
        (g) => `<div class="gap-row">
          <span class="gap-span">${escapeHtml(span(g.start, g.end))}</span>
          <span class="gap-days">${g.days} 天</span>
          <span class="gap-note">${
            g.restDays ? `休息 ${g.restDays} 天` : "没有记录"
          }${g.open ? " · 到昨天" : ""}</span>
        </div>`
      )
      .join("");
    const more =
      gaps.length > shown.length
        ? `<p class="review-empty">更早还有 ${gaps.length - shown.length} 段。</p>`
        : "";
    return `<div class="card">
      <div class="card-head"><h2>断开的日子</h2></div>
      ${body || emptyLine("开练到现在还没有断开过。")}
      ${more}
    </div>`;
  }

  function renderReview() {
    const today = state.data.today;
    const weeks = (state.data.reviewWeeks || []).map((w) => {
      const ongoing = w.weekStart <= today && today <= w.weekEnd;
      return { ...w, ongoing, label: ongoing ? "本周" : w.label };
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
        const hs = ((w.sessions || 0) / maxS) * 100;
        const hd = ((w.durationSec || 0) / maxD) * 100;
        const tip = `${w.label}：${w.sessions || 0} 次 · ${fmtDuration(w.durationSec || 0, unit)}`;
        return `<div class="col${w.ongoing ? " ongoing" : ""}" title="${escapeHtml(tip)}">
          <div class="pair">
            <i class="bar-count" style="height:${hs}%"></i>
            <i class="bar-dur" style="height:${hd}%"></i>
          </div>
          <span>${w.ongoing ? "进行中" : escapeHtml(w.label)}</span>
          <em>${fmtDuration(w.durationSec || 0, unit)}</em>
        </div>`;
      })
      .join("");

    const week5Rows = last5
      .map((w) => {
        return `<div class="week5-row">
          <strong>${escapeHtml(w.label)}</strong>
          <span class="muted">${w.ongoing ? `${span(w.weekStart, today)} · 进行中` : escapeHtml(weekSpan(w))}</span>
          <span>${w.sessions || 0} 次</span>
          <span class="num">${fmtDuration(w.durationSec || 0, unit)}</span>
        </div>`;
      })
      .join("");

    const vids = Object.values(state.data.store.library?.videos || {});
    const missingDuration = vids.filter((v) => v.durationSec == null);
    const rangeLabel =
      state.reviewRangeStart && state.reviewRangeEnd
        ? `${state.reviewRangeStart.replace(/-/g, "/")} – ${state.reviewRangeEnd.replace(/-/g, "/")}`
        : "选择日期";

    $("#view-review").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练回顾</h1>
          <p>统计已完成的主课和加练时长。片库已知时长 ${vids.length - missingDuration.length}/${vids.length}</p>
        </div>
        <div class="top-actions">
          <div class="unit-toggle" role="group" aria-label="时长单位">
            <button class="btn ${unit === "min" ? "primary" : ""}" type="button" data-unit="min" aria-pressed="${unit === "min"}">分钟/min</button>
            <button class="btn ${unit === "h" ? "primary" : ""}" type="button" data-unit="h" aria-pressed="${unit === "h"}">小时/h</button>
          </div>
          ${missingDuration.length ? `<button class="btn" type="button" id="enrich-all" ${state.enrichingDurations ? "disabled" : ""}>${state.enrichingDurations ? "正在补全…" : `补全片库时长（${missingDuration.length}）`}</button>` : ""}
        </div>
      </div>
      <div id="review-heatmap-mount" style="margin-bottom:16px"></div>
      <div id="review-muscles-mount" style="margin-bottom:16px"></div>
      <div id="review-coach-mount" style="margin-bottom:16px"></div>
      <div id="review-bodyweight-mount" style="margin-bottom:16px"></div>
      <div class="card dur-board">
        <div class="card-head"><h2>训练时长</h2></div>
        <div class="grid-3">
          <div class="stat">
            <div class="label">本周累计</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisWeek.durationSec || 0, unit)}</div>
            <div class="sub">${thisWeek.weekStart ? span(thisWeek.weekStart, today) : ""}</div>
          </div>
          <div class="stat">
            <div class="label">本月累计</div>
            <div class="value" style="font-size:28px;color:var(--sky)">${fmtDuration(thisMonth.durationSec || 0, unit)}</div>
            <div class="sub">${thisMonth.start ? span(thisMonth.start, today) : ""}</div>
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
      trigger.textContent = "正在补全…";
      try {
        // 「yt-dlp」是实现细节，而且今天多数时候根本不走它（配了
        // `YOUTUBE_API_KEY` 就走官方接口）。界面上说的是用户看得见的那件事。
        toast("正在补全时长，请稍候…");
        state.data = await api("/api/library/enrich-durations", {
          method: "POST",
          body: JSON.stringify({ videoIds: missingDuration.map((v) => v.id) }),
        });
        const s = state.data.enrichStats || {};
        toast(`时长补全完成：${s.withDuration || 0}/${s.requested || 0}`);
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
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:110px;display:block;margin-top:10px" role="img" aria-label="体重趋势曲线">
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
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>体重与体脂趋势</h2></div><p class="review-empty">登录后可记录每日体重/体脂并查看 7 日移动均线。</p></div>`;
      return;
    }
    if (!state.bodyMetrics) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>体重与体脂趋势</h2></div><p class="review-empty">加载中…</p></div>`;
      try {
        state.bodyMetrics = await api("/api/metrics?days=90");
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h2>体重与体脂趋势</h2></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    const m = state.bodyMetrics || { entries: [], summary: {} };
    const s = m.summary || {};
    const today = todayDateStr();
    const d7 = s.delta7dWeightKg;
    const d7Str = d7 == null ? "—" : `${d7 > 0 ? "+" : ""}${d7} kg`;
    mount.innerHTML = `<div class="card">
      <div class="card-head"><h2>体重与体脂趋势</h2><span class="pill acid">7日均线</span></div>
      <div class="grid-3">
        <div class="stat"><div class="label">最新体重</div><div class="value" style="font-size:24px">${s.latestWeightKg != null ? `${s.latestWeightKg} kg` : "—"}</div></div>
        <div class="stat"><div class="label">7 日均线</div><div class="value" style="font-size:24px;color:var(--sky)">${s.latestRolling7dWeightKg != null ? `${s.latestRolling7dWeightKg} kg` : "—"}</div></div>
        <div class="stat"><div class="label">7 日变化</div><div class="value" style="font-size:24px">${escapeHtml(d7Str)}</div></div>
      </div>
      ${bodyWeightSparklineSvg(m.entries)}
      <form class="bw-form" id="bw-form">
        <label>日期<input id="bw-date" type="date" value="${escapeHtml(today)}" required /></label>
        <label>体重 (kg)<input id="bw-weight" type="number" step="0.1" min="20" max="300" placeholder="如 65.4" /></label>
        <label>体脂 (%)<input id="bw-fat" type="number" step="0.1" min="3" max="60" placeholder="可选" /></label>
        <button class="btn primary" type="submit">记录</button>
      </form>
    </div>`;
    $("#bw-form", mount)?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const ds = $("#bw-date", mount).value;
      const wVal = $("#bw-weight", mount).value.trim();
      const fVal = $("#bw-fat", mount).value.trim();
      if (!wVal && !fVal) return toast("请填写体重或体脂");
      const body = {};
      if (wVal) body.weightKg = Number(wVal);
      if (fVal) body.bodyFat = Number(fVal);
      try {
        await api(`/api/metrics/${encodeURIComponent(ds)}`, { method: "PUT", body: JSON.stringify(body) });
        state.bodyMetrics = await api("/api/metrics?days=90");
        renderBodyWeightCard();
        toast("已记录体征数据");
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
          ? `<i style="color:var(--ember)">这节课暂时取不到标题</i>`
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
          ? `<i style="color:var(--ember)">取不到标题</i>`
          : escapeHtml(c.title);
        return `
        <div class="course-pick order${c.excluded ? " off" : ""}">
          <span class="order-tools">
            <button class="linkish" type="button" data-move="up"
                    data-pl="${escapeHtml(card.id)}" data-vid="${escapeHtml(vid)}"
                    ${i === 0 ? "disabled" : ""} title="往前挪一位">↑</button>
            <button class="linkish" type="button" data-move="down"
                    data-pl="${escapeHtml(card.id)}" data-vid="${escapeHtml(vid)}"
                    ${i === draft.length - 1 ? "disabled" : ""} title="往后挪一位">↓</button>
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
    const when = String(last.at || "").slice(0, 10) || "刚刚";
    if (!last.ok) {
      return `<p class="note sync-bad" style="margin:6px 0 0">上次检查（${escapeHtml(
        when
      )}）没成功：${escapeHtml(last.error || "原因不明")}</p>`;
    }
    const bits = [];
    if (last.added) bits.push(`新增 ${last.added} 节`);
    if (last.updated) bits.push(`更新 ${last.updated} 节`);
    if (last.recorded) bits.push(`补上 ${last.recorded} 节标题`);
    if (last.removed) bits.push(`移除 ${last.removed} 节`);
    return `<p class="note" style="margin:6px 0 0">上次检查：${escapeHtml(when)}${
      bits.length ? " · " + bits.join(" · ") : " · 没什么要改的"
    }</p>`;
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
      rows.push(`<li class="gone">移除 ${escapeHtml(
        (r.title || r.id).slice(0, 60)
      )}<br/><span style="color:var(--faint)">来源片单里已没有这一节</span></li>`)
    );
    (plan.added || []).forEach((r) =>
      rows.push(`<li>新增 ${escapeHtml((r.title || r.id).slice(0, 60))}</li>`)
    );
    (plan.recorded || []).forEach((r) =>
      rows.push(`<li>补上标题 ${escapeHtml((r.title || r.id).slice(0, 60))}</li>`)
    );
    (plan.updated || []).forEach((r) => {
      if (r.titleTo)
        rows.push(`<li>改标题 ${escapeHtml(String(r.titleTo).slice(0, 60))}</li>`);
      else rows.push(`<li>改时长 ${escapeHtml(r.id)}：${fmtMin(r.durationTo)}</li>`);
    });
    if (plan.titleChanged)
      rows.push(`<li>来源片单已改名为「${escapeHtml(plan.title)}」</li>`);

    return `
      <div class="sync-plan${plan.bulkRemoval ? " danger" : ""}">
        <p><b>这次会改什么</b></p>
        ${
          rows.length
            ? `<ul>${rows.join("")}</ul>`
            : `<p class="note">已与来源片单一致。</p>`
        }
        ${
          plan.bulkRemoval
            ? `<p class="note sync-bad">一次要移除 ${plan.removed.length} 节，
                 超过了平时的上限（${plan.bulkRemovalLimit} 节）。请核对来源片单后再继续。</p>`
            : ""
        }
        <p class="note">练过的记录一节都不会丢；移除只是把它从这个片单里去掉，
          已经练过的那几天照样显示。</p>
        <div class="top-actions" style="margin-top:10px;gap:10px">
          ${
            rows.length
              ? `<button class="btn primary" type="button"
                   data-sync-apply="${escapeHtml(pid)}">就这么改</button>`
              : ""
          }
          <button class="btn ghost" type="button" data-sync-cancel="${escapeHtml(
            pid
          )}">${rows.length ? "先不改" : "知道了"}</button>
        </div>
      </div>`;
  }

  function libraryPlaylistsHtml() {
    const cards = Object.fromEntries(
      (state.data.playlistProgress || []).map((c) => [c.id, c])
    );
    const list = Object.values(playlists());
    if (!list.length) return '<p class="review-empty">还没有片单。在上方粘贴 YouTube 或 B 站链接添加你的第一套课程。</p>';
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
              renaming ? "收起" : "改名"
            }</button>
            ${canSync ? `<button class="linkish" type="button" data-sync="${escapeHtml(p.id)}">同步</button>` : ""}
            <label class="follow-switch${on ? " on" : ""}">
              <input type="checkbox" data-follow="${escapeHtml(p.id)}" ${on ? "checked" : ""} />
              <span>跟练</span>
            </label>
          </span>
        </div>
        <div class="track-top" style="margin-top:6px">
          <span>${card ? roundText(card) : "还没有课"}</span>
          <span>共 ${total} 节 · 要练 ${picked} 节</span>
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
                 )}">改名字</button>
               </div>${
                 tooLong
                   ? `<p class="note" style="margin:6px 0 0">这个名字在日历格子里放不下，起个短的吧（两三个字最好）；页面各处都会用它。</p>`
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
                 <summary>这一遍练哪几节（要练 ${picked} 节）${
                   card.manualOrder
                     ? `<span class="pill sky" style="margin-left:8px">自己排的顺序</span>`
                     : ""
                 }${
                   missing
                     ? `<span class="pill ember" style="margin-left:8px">${missing} 节取不到标题</span>`
                     : ""
                 }</summary>
                 <div class="picks-tools">
                   <button class="linkish" type="button" data-order-open="${escapeHtml(
                     p.id
                   )}">${orderDraftOf(card) ? "不排了" : "自己排顺序"}</button>
                   ${
                     orderDraftOf(card)
                       ? `<button class="btn ghost" type="button" data-order-save="${escapeHtml(
                           p.id
                         )}">保存这个顺序</button>`
                       : ""
                   }
                   ${
                     card.manualOrder && !orderDraftOf(card)
                       ? `<button class="linkish" type="button" data-order-reset="${escapeHtml(
                           p.id
                         )}">改回按 Day 排</button>`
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
                     ? `用 ↑ ↓ 排成你想练的顺序，再点「保存这个顺序」。保存的是<b>整份</b>顺序，
                        以后这个片单就按它排，不再看标题里的 Day 数字。`
                     : `取消勾选的课不排进日历，也不算进这一遍的总数；
                        练过的记录都留着，什么时候勾回来什么时候算回来。`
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
          if (!on) return toast(`「${playlistName(pid)}」不再排课，练过的记录都在`);
          const others = followedPlaylists()
            .map((pl) => pl.id)
            .filter((id) => id !== pid);
          toast(
            others.length
              ? `已加入排课，和 ${others.map(playlistName).join("、")} 轮流练。去计划页调整`
              : "已加入排课，从下一个没练的日子开始排"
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
        btn.textContent = "检查中…";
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
          btn.textContent = "同步";
          toast(e.message);
        }
      };
    });

    $$("[data-sync-apply]", root).forEach((btn) => {
      btn.onclick = async () => {
        const pid = btn.dataset.syncApply;
        const plan = state.syncPlans[pid];
        btn.disabled = true;
        btn.textContent = "改中…";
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
          toast(state.data.syncPlan?.message || "同步完成");
          render();
        } catch (e) {
          btn.disabled = false;
          btn.textContent = "就这么改";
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
          toast("以后这个片单按你排的顺序练");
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
          toast("改回按标题里的 Day 数字排");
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
          toast(input.value.trim() ? `以后就叫「${input.value.trim()}」` : "改回用全名");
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
    return { pages: "分 P", season: "合集", series: "系列", fav: "收藏夹" }[kind] || "片单";
  }

  function destinationHtml(draft) {
    const options = Object.values(playlists()).filter(isCustomPlaylist).map((p) =>
      `<option value="${escapeHtml(p.id)}" ${p.id === draft.destinationId ? "selected" : ""}>${escapeHtml(p.displayName || p.title || p.id)}</option>`
    );
    return `<div class="li-destination">
      <label>保存到<select id="li-destination"><option value="">新建片单</option>${options.join("")}</select></label>
      <label ${draft.destinationId ? "hidden" : ""}>新片单名称
        <input id="li-title" value="${escapeHtml(draft.title)}" ${draft.destinationId ? "disabled" : "required"} />
      </label>
    </div>`;
  }

  function manualRowsHtml(draft) {
    return `<ol class="li-manual-rows">${draft.rows.map((row, i) => `
      <li data-row="${i}">
        <div class="li-row-head"><b>第 ${i + 1} 节</b><span>${escapeHtml(row.native)}</span></div>
        <div class="li-fields">
          <label>视频标题<input data-field="title" value="${escapeHtml(row.title)}" required /></label>
          <label>时长（秒，可选）<input data-field="durationSec" type="number" min="1" step="1"
            inputmode="numeric" value="${escapeHtml(row.durationSec)}" /></label>
        </div>
        <div class="li-actions" aria-label="第 ${i + 1} 节操作">
          <button class="btn ghost" type="button" data-edit="up" ${i === 0 ? "disabled" : ""}>上移</button>
          <button class="btn ghost" type="button" data-edit="down" ${i === draft.rows.length - 1 ? "disabled" : ""}>下移</button>
          <button class="linkish" type="button" data-edit="remove">移除</button>
        </div>
      </li>`).join("")}</ol>`;
  }

  function collectionHtml(draft, list) {
    return `<h3>${escapeHtml(list.title)}</h3>
      <label class="li-check li-all"><input type="checkbox" id="li-all" />全选（共 ${list.videos.length} 节）</label>
      <div class="li-choices">${list.videos.map((v, i) => `
        <label class="li-check"><input type="checkbox" data-choice="${escapeHtml(v.id)}"
          ${draft.selected.has(v.id) ? "checked" : ""} />
          <span class="li-index">${i + 1}</span><span class="li-title-text">${escapeHtml(v.title || v.id)}</span>${v.durationSec != null ? `<span class="li-dur">${fmtMin(v.durationSec)}</span>` : ""}
        </label>`).join("")}</div>
      <label>保存方式<select id="li-scope">
        <option value="full" ${draft.scope === "full" ? "selected" : ""}>导入整个${listKind(list)}（保留来源）</option>
        <option value="subset" ${draft.scope === "subset" ? "selected" : ""}>将所选视频加入自建片单</option>
      </select></label>
      ${draft.parsed.type === "video" ? '<button type="button" class="linkish" id="li-single">返回当前单集</button>' : ""}`;
  }

  function previewHtml(draft) {
    const parsed = draft.parsed;
    if (draft.manual) return draft.rows.length ? manualRowsHtml(draft) : "";
    if (!parsed) return "";
    if (draft.scope === "youtube") {
      return `<p>读到 ${parsed.videos.length} 节 · <b>${escapeHtml(parsed.title)}</b></p>`;
    }
    const list = previewList(draft);
    if (draft.scope !== "single") return collectionHtml(draft, list);
    const v = parsed.videos[0];
    const part = v.id.match(/\?p=(\d+)$/);
    return `<h3>${part ? `P${part[1]} · ` : ""}${escapeHtml(v.title || parsed.title || v.id)}</h3>
      ${list?.videos?.length
        ? `<p class="note">所属${listKind(list)} · ${escapeHtml(list.title)}</p>
           <button class="btn ghost" type="button" id="li-collection">查看整套 ${list.videos.length} 节</button>`
        : '<p class="note">想导入整套？请粘贴合集或系列页链接。</p>'}`;
  }

  function saveLabel(draft) {
    if (draft.saving) return "保存中…";
    if (draft.manual) return `保存这 ${draft.rows.length} 节`;
    if (draft.scope === "single") return "只导入这一集";
    if (draft.scope === "full") return `导入整套 ${draft.selected.size} 节`;
    if (draft.scope === "subset") return `保存所选 ${draft.selected.size} 节`;
    return "放进片库";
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
      <div class="li-head"><h2>${d.manual ? "添加 B 站视频" : "添加片单"}</h2>
        ${d.manual ? '<button class="linkish" type="button" id="li-mode">返回链接预览</button>' : ""}
      </div>
      ${d.manual ? `<form id="li-add">
        <label>${d.rows.length ? "继续添加视频链接" : "粘贴 B 站视频页链接"}
          <textarea id="li-links" rows="3" placeholder="https://www.bilibili.com/video/BV…">${escapeHtml(d.links)}</textarea>
        </label>
        <p class="note">在 B 站打开想添加的视频，复制地址栏里带 BV 的链接。添加多集时，每行粘贴一个链接。</p>
        <button class="btn ghost" type="submit">加入待保存清单</button>
      </form>` : `<form class="import-box" id="li-lookup">
        <input id="parse-url" type="text" aria-label="视频链接或分享文案" autocomplete="off"
          value="${escapeHtml(d.url)}" placeholder="YouTube 链接，或 B 站视频、片单、分享文案" />
        <button class="btn primary" id="parse-btn" ${d.lookup ? "disabled" : ""}>${d.lookup ? "查看中…" : "查看"}</button>
      </form>`}
      <div class="li-error" role="alert" ${error ? "" : "hidden"}><span>${escapeHtml(error)}</span>
        ${fallback ? `<button class="btn ghost" type="button" id="li-error-manual">${fallbackVideo ? "填写标题后添加" : "用单集链接添加"}</button>` : ""}
      </div>
      ${preview ? `<form class="li-preview" id="li-preview">${preview}
        ${d.manual || d.scope !== "youtube" ? destinationHtml(d) : ""}
        <div class="li-actions">
          <button class="btn primary" type="submit" id="li-save">${saveLabel(d)}</button>
          ${d.manual ? "" : '<button class="btn ghost" type="button" id="parse-clear">换一个链接</button>'}
        </div></form>` : ""}
      ${saved ? `<div class="li-saved" role="status">已保存到「${escapeHtml(saved.displayName || saved.title || saved.id)}」
        <button type="button" class="linkish" id="li-follow">${saved.following ? "查看跟练片单" : "去开启跟练"}</button></div>` : ""}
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
      if (!d.title) d.title = "我的 B 站片单";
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
      $("#parse-btn", root).textContent = "查看";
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
        if (!parsed.videos?.length) throw new Error("这个链接里没有可导入的视频");
        const bili = parsed.videos.some(v => splitId(v.id)[0] === "bili") || !!parsed.previewToken;
        if (bili && !parsed.previewToken) throw new Error("自动预览暂不可用");
        d.parsed = parsed;
        d.scope = !bili ? "youtube" : parsed.type === "playlist" ? "full" : "single";
        d.selected = new Set(previewList(d)?.videos.map(v => v.id));
        d.destinationId = "";
        d.title = parsed.title || "我的 B 站片单";
      } catch (err) {
        if (d.lookup !== request) return;
        d.fallbackLink = biliLinkFromPaste(url);
        const msg = String(err.message || "无法读取这个链接").replace(/[。.]+$/, "");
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
          d.error = `第 ${i + 1} 行` + (row ? "与清单中的视频重复。" : "需要 BV 视频直达链接及有效的分 P 编号。");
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
          d.error = "请填写新片单名称。";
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
      toast(pid ? `已保存到「${playlistName(pid)}」` : "已放进片库");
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
    if (!state.starters) {
      mount.innerHTML = `<h2>精选入门片单</h2><p class="review-empty">加载中…</p>`;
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
    mount.innerHTML = `<div class="card-head"><h2>精选入门片单</h2><span class="pill acid">零门槛开练</span></div>
      <div class="starter-grid">${state.starters
        .map((s) => {
          const imported = !!existing[s.id];
          return `<div class="starter-card">
            <h3>${escapeHtml(s.displayName || s.title)}</h3>
            <div class="starter-meta">
              <span class="pill acid">${escapeHtml(s.level || "入门")}</span>
              <span class="pill sky">${escapeHtml(s.equipment || "无器械")}</span>
              <span class="pill">${Number(s.videoCount || 0)} 节 · 约 ${Number(s.avgMinutes || 20)} 分钟</span>
            </div>
            <p class="starter-desc">${escapeHtml(s.description || "")}</p>
            <button class="btn ${imported ? "ghost" : "primary"}" type="button" data-import-starter="${escapeHtml(s.id)}">${imported ? "已导入 · 再次同步" : "一键导入并跟练"}</button>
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
          toast("已导入入门片单并开启跟练！");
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
        <h1>片库</h1>
        <p>收藏 YouTube 和 B 站的课程。打开片单的「跟练」，就会排进日历。</p>
      </div></div>
      <div class="stack">
        <div class="card" id="library-import"></div>
        <div class="card" id="library-starters"></div>
        <div class="card"><h2>片单</h2>${libraryPlaylistsHtml()}</div>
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
    const canBindXhs = !!state.auth?.xhsEnabled && !boundProviders.has("xiaohongshu");
    const canBindSms = !!state.auth?.smsEnabled && !boundProviders.has("phone");

    const identitiesHtml = identities.length
      ? identities
          .map(
            (item) => `<div class="fact-row">
              <strong class="fact-name">${escapeHtml(IDENTITY_LABELS[item.provider] || item.provider)}</strong>
              <span class="fact-meta account-identity">${escapeHtml(item.label || "已绑定")}
              ${authInfo.passwordEnabled ? `<button type="button" class="linkish" data-unlink="${escapeHtml(item.provider)}" data-binding="${escapeHtml(item.bindingId)}">解绑</button>` : ""}</span>
            </div>`,
          )
          .join("")
      : `<p class="review-empty">当前尚未绑定第三方登录方式。</p>`;

    const bindButtons = [
      ...bindableOauth.map(
        (p) => `<a class="btn ghost" href="${escapeHtml(p.href)}?bind=1">绑定 ${escapeHtml(IDENTITY_LABELS[p.id] || p.id)}</a>`,
      ),
      ...(canBindXhs ? [`<button class="btn ghost" type="button" id="bind-xhs-btn">绑定小红书</button>`] : []),
    ].join("");

    $("#view-account").innerHTML = `
      <div class="topbar">
        <div>
          <h1>账号</h1>
          <p>个人资料、登录方式与训练数据备份。</p>
        </div>
        ${authInfo.authRequired && authInfo.authenticated
          ? '<button class="btn danger" type="button" id="logout-btn">退出登录</button>'
          : '<span class="pill acid">无需登录</span>'}
      </div>
      <div class="stack">
        ${canViewStats() ? '<button type="button" class="btn" id="account-stats">站点统计 →</button>' : ""}
        ${
          authInfo.authRequired && authInfo.authenticated
            ? `${profilePanel(authInfo)}<div class="card">
                <h2>其他登录方式</h2>
                ${identitiesHtml}
                ${bindButtons ? `<div class="top-actions" style="margin-top:12px">${bindButtons}</div>` : ""}
                <div id="bind-xhs-panel" hidden></div>
                ${
                  canBindSms
                    ? `<form data-sms-form style="margin-top:14px;padding-top:14px;border-top:1px solid var(--line)">
                        <div class="field"><label for="bind-sms-phone">绑定手机号</label>
                          <div style="display:flex;gap:8px;flex-wrap:wrap"><input id="bind-sms-phone" data-sms-phone type="tel" inputmode="tel" placeholder="11 位大陆手机号" style="flex:1;min-width:180px" />
                          <button class="btn ghost" type="button" data-sms-send>获取验证码</button></div>
                        </div>
                        <div class="field"><input data-sms-code type="text" inputmode="numeric" maxlength="8" placeholder="输入短信验证码" /></div>
                        <button class="btn primary" type="submit" data-sms-submit>确认绑定手机号</button>
                        <p data-sms-msg role="alert" style="font-size:12px;margin:6px 0 0"></p>
                      </form>`
                    : ""
                }
              </div>`
            : ""
        }
        <div class="card">
          <h2>功能模块开关</h2>
          <p style="color:var(--muted);font-size:13px">按需开启或关闭进阶模块，让首页保持清爽专注。</p>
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
          <h2>下载训练数据备份</h2>
          <p style="color:var(--muted);font-size:13px">训练数据保存在服务器；可下载一份备份文件自行保存。</p>
          <div class="top-actions" style="margin-top:12px">
            <button class="btn" type="button" id="dl-store">下载备份</button>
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
            else toast("请重新登录后在 10 分钟内绑定", 5000);
          } catch (err) { toast(err.message); }
        };
      }
    }
    if (canBindXhs) {
      $("#bind-xhs-btn", accRoot).onclick = () =>
        startXhsQrFlow($("#bind-xhs-panel", accRoot), "bind", async () => {
          toast("已绑定小红书账号");
          state.auth = await api("/api/auth/status");
          renderAccount();
        });
    }
    if (canBindSms) {
      bindSmsWidget(accRoot, "bind", async () => {
        toast("已绑定手机号");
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
        toast(error.message || "退出失败，请重试");
      }
    });
    $$("[data-mod-toggle]", accRoot).forEach((box) => {
      box.onchange = async () => {
        const key = box.dataset.modToggle;
        const val = box.checked;
        box.disabled = true;
        try {
          await planApi("/api/settings", "PATCH", { modules: { [key]: val } });
          toast(val ? "已开启模块" : "已关闭模块");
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
        toast("已下载");
      } catch (e) {
        toast(e.message);
      }
    });
    renderIntegrationsCard();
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
      mount.innerHTML = `<div class="card"><div class="card-head"><h3>热身与拉伸建议</h3></div><p class="review-empty">加载动作建议…</p></div>`;
      try {
        const qs = new URLSearchParams({ warmupCount: "3", cooldownCount: "3" });
        if (muscleKeys.length) qs.set("muscles", muscleKeys.join(","));
        const res = await fetch(`/api/exercises/recommend?${qs.toString()}`, { credentials: "same-origin" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "无法加载动作建议");
        rec = data;
        state.warmupCache[cacheKey] = rec;
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h3>热身与拉伸建议</h3></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const renderList = (items) =>
      (items || [])
        .map((ex) => {
          const dose = ex.reps ? escapeHtml(String(ex.reps)) : ex.durationSec ? `${Number(ex.durationSec)}秒` : "";
          const cue = Array.isArray(ex.cues) && ex.cues.length ? ex.cues[0] : "";
          return `<div class="fact-row" style="align-items:flex-start;gap:10px">
            <div style="min-width:0">
              <strong class="fact-name">${escapeHtml(ex.nameZh || ex.nameEn || "")}</strong>
              ${cue ? `<div style="font-size:12px;color:var(--muted);margin-top:2px">${escapeHtml(cue)}</div>` : ""}
            </div>
            ${dose ? `<span class="pill" style="flex-shrink:0">${dose}</span>` : ""}
          </div>`;
        })
        .join("") || emptyLine("暂无推荐");
    mount.innerHTML = `<div class="card">
      <div class="card-head"><h3>热身与拉伸建议</h3><span class="pill acid">今日匹配</span></div>
      <div style="font-size:12px;color:var(--faint);margin:4px 0 6px;font-weight:600">练前热身</div>
      ${renderList(rec.warmup)}
      <div style="font-size:12px;color:var(--faint);margin:12px 0 6px;font-weight:600">练后拉伸</div>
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
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>AI 教练周报</h2><span class="pill">预览</span></div><p class="review-empty">登录后可基于近期训练与恢复数据生成 AI 教练周报。</p></div>`;
      return;
    }
    if (force || !state.coachReview) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>AI 教练周报</h2></div><p class="review-empty">正在生成本周复盘…</p></div>`;
      try {
        state.coachReview = await api("/api/coach/weekly");
      } catch (e) {
        mount.innerHTML = `<div class="card"><div class="card-head"><h2>AI 教练周报</h2></div><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const payload = state.coachReview || {};
    const rev = payload.review;
    if (!payload.enabled || !rev) {
      mount.innerHTML = `<div class="card"><div class="card-head"><h2>AI 教练周报</h2></div><p class="review-empty">请在账号页开启「AI 教练周报」模块后刷新。</p></div>`;
      return;
    }
    const modeLabel = rev.mode === "llm" ? "AI 增强" : "规则引擎";
    const listHtml = (title, items) =>
      Array.isArray(items) && items.length
        ? `<div style="margin-top:10px"><div style="font-size:12px;color:var(--faint);font-weight:600;margin-bottom:4px">${title}</div><ul style="margin:0;padding-left:18px;display:grid;gap:4px;font-size:13px;color:var(--text)">${items
            .map((t) => `<li>${escapeHtml(String(t))}</li>`)
            .join("")}</ul></div>`
        : "";
    mount.innerHTML = `<div class="card">
      <div class="card-head">
        <h2>AI 教练周报</h2>
        <div style="display:flex;gap:8px;align-items:center">
          <span class="pill sky">${escapeHtml(modeLabel)}</span>
          <button class="btn ghost" type="button" id="coach-refresh-btn">刷新周报</button>
        </div>
      </div>
      <p style="margin:6px 0 4px;font-size:15px;font-weight:600">${escapeHtml(rev.headline || "本周训练复盘")}</p>
      ${listHtml("本周亮点", rev.highlights)}
      ${listHtml("调整建议", rev.suggestions)}
      ${listHtml("下周重点", rev.nextWeekFocus)}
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
    if (force || state.webhooks === null || state.apiTokens === null) {
      mount.innerHTML = `<div class="card"><h2>AI 助手接入</h2><p class="review-empty">加载中…</p></div>`;
      try {
        const [whRes, tokRes] = await Promise.all([
          api("/api/integrations/webhooks"),
          api("/api/integrations/tokens"),
        ]);
        state.webhooks = Array.isArray(whRes.webhooks) ? whRes.webhooks : [];
        state.apiTokens = Array.isArray(tokRes.tokens) ? tokRes.tokens : [];
      } catch (e) {
        mount.innerHTML = `<div class="card"><h2>AI 助手接入</h2><p class="review-empty">${escapeHtml(e.message)}</p></div>`;
        return;
      }
    }
    if (!document.contains(mount)) return;
    const agentTokens = state.apiTokens.filter((t) => t.scope === "read_write");
    const agentOn = agentTokens.length > 0;
    const origin = window.location.origin || "";
    function buildAgentPrompt(rawToken) {
      return [
        "请帮我接入 DailyFit 居家跟练账号，并按下面的规则管理我的训练：",
        "",
        `1. 先阅读并遵守接入说明：${origin}/api/agent/skill.md`,
        `2. 我的专属口令：${rawToken}`,
        "3. 你可以帮我查看今日训练安排和训练回顾，也可以导入片单、调整后续排课和打卡。修改前请先向我确认。",
        "",
        "收到后请回复“已接入”，并告诉我今天练什么。",
      ].join("\n");
    }
    async function createAgentToken() {
      const res = await api("/api/integrations/tokens", {
        method: "POST",
        body: JSON.stringify({ name: "AI 助手", scope: "read_write" }),
      });
      if (Array.isArray(res.tokens)) state.apiTokens = res.tokens;
      if (res.token?.token) state.agentPrompt = buildAgentPrompt(res.token.token);
      return res;
    }
    async function revokeTokenIds(ids) {
      for (const id of ids) {
        await api(`/api/integrations/tokens/${encodeURIComponent(id)}`, { method: "DELETE" });
        state.apiTokens = state.apiTokens.filter((t) => t.id !== id);
      }
    }
    const banner = state.lastSecretBanner
      ? `<div style="margin:10px 0 14px;padding:12px;border-radius:10px;border:1px solid var(--acid);background:rgba(198,255,61,.08)">
          <div style="font-size:12px;font-weight:600;color:var(--acid);margin-bottom:4px">${escapeHtml(state.lastSecretBanner.title)}（仅展示一次，请立即保存）</div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <code style="font-size:12px;word-break:break-all;flex:1">${escapeHtml(state.lastSecretBanner.value)}</code>
            <button class="btn ghost" type="button" id="int-copy-secret">复制</button>
            <button class="btn ghost" type="button" id="int-close-secret">知道了</button>
          </div>
        </div>`
      : "";
    const whHtml = state.webhooks.length
      ? state.webhooks
          .map(
            (w) => `<div class="fact-row" style="gap:8px;align-items:center">
              <div style="min-width:0">
                <strong class="fact-name" style="word-break:break-all">${escapeHtml(w.url)}</strong>
                <div style="font-size:12px;color:var(--muted);margin-top:2px">${(w.events || []).map((ev) => escapeHtml(ev)).join(" · ")} · 密钥 ${escapeHtml(w.secretPreview || "***")}</div>
              </div>
              <button class="btn ghost" type="button" data-del-wh="${escapeHtml(w.id)}">删除</button>
            </div>`
          )
          .join("")
      : `<p class="review-empty">尚未配置 Webhook。</p>`;
    const tokHtml = state.apiTokens.length
      ? state.apiTokens
          .map(
            (t) => `<div class="fact-row" style="gap:8px;align-items:center">
              <div style="min-width:0">
                <strong class="fact-name">${escapeHtml(t.name)}</strong>
                <div style="font-size:12px;color:var(--muted);margin-top:2px">前缀 ${escapeHtml(t.prefix || "")}… · 权限 ${t.scope === "read_write" ? "读写" : "只读"}</div>
              </div>
              <button class="btn ghost" type="button" data-del-tok="${escapeHtml(t.id)}">吊销</button>
            </div>`
          )
          .join("")
      : `<p class="review-empty">尚未创建 API Token。</p>`;
    const promptHtml = agentOn
      ? state.agentPrompt
        ? `<div class="agent-prompt-box">
            <div class="agent-prompt-top">
              <span class="agent-prompt-label">复制下面这段口令发送给你的 AI 助手</span>
              <button class="btn" type="button" id="agent-copy-prompt">复制口令</button>
            </div>
            <pre class="agent-prompt-text" id="agent-prompt-text">${escapeHtml(state.agentPrompt)}</pre>
            <div class="agent-prompt-foot">
              <span>口令相当于授权钥匙。如果不再使用，或想换成另一个助手，点击“重新生成口令”，旧口令会立即失效。</span>
              <button class="btn ghost" type="button" id="agent-rotate-token">重新生成口令</button>
            </div>
          </div>`
        : `<div class="agent-prompt-box agent-prompt-empty">
            <div class="agent-prompt-top">
              <span class="agent-prompt-label">已开启。为保护安全，完整口令只在生成时显示一次</span>
              <button class="btn" type="button" id="agent-rotate-token">重新生成口令并复制</button>
            </div>
            <p class="agent-prompt-desc">点击后会生成新口令，之前的旧口令立即失效。生成后即可复制完整口令发给你的 AI 助手。</p>
          </div>`
      : `<p class="agent-prompt-closed">开启后，这里会生成一段可直接复制的口令，里面已经包含接入规则和你的专属授权。把它发送给你的 AI 助手即可开始使用。</p>`;
    mount.innerHTML = `<div class="card">
      <div class="agent-connect-head">
        <div>
          <h2>让 AI 助手帮我管理训练</h2>
          <p>开启后，把生成的口令发给你的 AI 助手，就可以让它查看训练安排、导入片单、调整后续排课或打卡。</p>
        </div>
        <label class="agent-switch">
          <span id="agent-switch-state">${agentOn ? "已开启" : "未开启"}</span>
          <input id="agent-toggle" type="checkbox" role="switch" ${agentOn ? "checked" : ""} />
          <span class="agent-switch-track"></span>
        </label>
      </div>
      ${promptHtml}
      <details class="agent-advanced"${state.lastSecretBanner ? " open" : ""}>
        <summary>高级选项（面向开发者）</summary>
        <div class="agent-advanced-body">
          <div class="agent-advanced-block">
            <h3>Webhook 通知</h3>
            <p class="agent-advanced-desc">在训练完成后自动通知另一个服务或自动化工具。</p>
            ${banner}
            ${whHtml}
            <form id="wh-create-form" style="margin-top:10px;display:grid;gap:8px">
              <input id="wh-url-input" type="url" placeholder="https://example.com/hook" required />
              <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--muted)">
                <label><input type="checkbox" name="wh-ev" value="workout.completed" checked /> workout.completed</label>
                <label><input type="checkbox" name="wh-ev" value="streak.milestone" checked /> streak.milestone</label>
                <label><input type="checkbox" name="wh-ev" value="round.completed" /> round.completed</label>
              </div>
              <div><button class="btn" type="submit">添加 Webhook</button></div>
            </form>
          </div>
          <div class="agent-advanced-block">
            <h3>手动配置 API Token</h3>
            <p class="agent-advanced-desc">用于 Raycast、快捷指令或自建脚本等需要单独填写 Token 的场景。</p>
            ${tokHtml}
            <form id="tok-create-form" style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
              <input id="tok-name-input" type="text" placeholder="Token 名称（如 Raycast / Shortcuts）" maxlength="60" required style="flex:1;min-width:180px" />
              <button class="btn" type="submit">生成只读 Token</button>
            </form>
          </div>
        </div>
      </details>
    </div>`;

    $("#agent-toggle", mount)?.addEventListener("change", async (e) => {
      const toggle = e.currentTarget;
      toggle.disabled = true;
      try {
        const current = state.apiTokens.filter((t) => t.scope === "read_write");
        if (toggle.checked) {
          if (!current.length) {
            await createAgentToken();
            toast("已开启，复制口令发给你的 AI 助手即可");
          }
        } else {
          state.agentPrompt = null;
          await revokeTokenIds(current.map((t) => t.id));
          toast("已关闭授权，原口令已失效");
        }
        await renderIntegrationsCard(true);
      } catch (err) {
        toggle.disabled = false;
        toast(err.message || "操作失败，请重试");
        await renderIntegrationsCard(true);
      }
    });
    $("#agent-copy-prompt", mount)?.addEventListener("click", async () => {
      const ok = await copyTextToClipboard(state.agentPrompt || "");
      toast(ok ? "已复制，发给你的 AI 助手即可" : "请手动选中文字复制");
    });
    $("#agent-rotate-token", mount)?.addEventListener("click", async () => {
      const btn = $("#agent-rotate-token", mount);
      if (btn) btn.disabled = true;
      try {
        const oldIds = state.apiTokens.filter((t) => t.scope === "read_write").map((t) => t.id);
        state.agentPrompt = null;
        const res = await createAgentToken();
        const newId = res.token?.id;
        await revokeTokenIds(oldIds.filter((id) => id !== newId));
        toast(oldIds.length ? "新口令已生成，旧口令已失效" : "新口令已生成");
        await renderIntegrationsCard(true);
      } catch (err) {
        if (btn) btn.disabled = false;
        toast(err.message || "生成失败，请重试");
        await renderIntegrationsCard(true);
      }
    });
    $("#int-copy-secret", mount)?.addEventListener("click", async () => {
      const ok = await copyTextToClipboard(state.lastSecretBanner?.value || "");
      toast(ok ? "已复制到剪贴板" : "请手动复制");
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
          toast("已删除 Webhook");
          await renderIntegrationsCard(true);
        } catch (e) {
          btn.disabled = false;
          toast(e.message);
        }
      };
    });
    $$("[data-del-tok]", mount).forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          await api(`/api/integrations/tokens/${encodeURIComponent(btn.dataset.delTok)}`, { method: "DELETE" });
          toast("已吊销 Token");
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
        toast("请填写 HTTPS 地址并至少选择一个事件");
        return;
      }
      try {
        const res = await api("/api/integrations/webhooks", {
          method: "POST",
          body: JSON.stringify({ url, events }),
        });
        if (res.webhook?.secret) {
          state.lastSecretBanner = { title: "Webhook 签名密钥 (HMAC-SHA256)", value: res.webhook.secret };
        }
        toast("已添加 Webhook");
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
          state.lastSecretBanner = { title: `只读 API Token (${res.token.name || name})`, value: res.token.token };
        }
        toast("已生成只读 Token");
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
    button.textContent = "正在登录…";
    $("#login-error").textContent = "";
    try {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password: input.value }),
      });
      input.value = "";
      await checkAuthAndLoad();
    } catch (e) {
      $("#login-error").textContent = e.message || "登录失败";
      input.focus();
    } finally {
      button.disabled = false;
      button.textContent = "登录";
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

  checkAuthAndLoad();
})();
