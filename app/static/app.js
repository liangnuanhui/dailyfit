/* ForgeBoard frontend */
(() => {
  const state = {
    data: null,
    view: "today",
    drawerDate: null,
    parseResult: null,
  };

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    setTimeout(() => t.classList.remove("show"), 2600);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  async function refresh() {
    $("#app").classList.add("loading");
    try {
      state.data = await api("/api/state");
      render();
    } catch (e) {
      toast("加载失败: " + e.message);
    } finally {
      $("#app").classList.remove("loading");
    }
  }

  function showView(name) {
    state.view = name;
    $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    ["today", "plan", "log", "review", "library"].forEach((v) => {
      $(`#view-${v}`).classList.toggle("active", v === name);
    });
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

  function fmtMin(sec) {
    if (sec == null) return "—";
    const m = Math.round(sec / 60);
    if (m < 60) return `${m} min`;
    return `${(m / 60).toFixed(1)} h`;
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

  function mainLabel(row) {
    if (!row?.main) return "—";
    const day = row.main.dayLabel != null ? ` Day${row.main.dayLabel}` : "";
    const track = row.trackName || "";
    return `${track}${day}`.trim() || row.main.title;
  }

  function openDrawer(dateStr) {
    state.drawerDate = dateStr;
    const row = dayMap()[dateStr] || { date: dateStr, kind: "empty" };
    const d = $("#drawer");
    const isRest = row.kind === "rest" || row.status === "rest";
    d.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <div>
          <h2>${escapeHtml(row.dateLabel || dateStr)}</h2>
          <div class="sub">${escapeHtml(dateStr)} · 当天操作</div>
        </div>
        <button class="btn ghost" type="button" data-close>关闭</button>
      </div>
      <section>
        <h3>状态</h3>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <span class="pill ${isRest ? "rest" : row.completed ? "ok" : "acid"}">${
            isRest ? "休息" : row.completed ? "已完成" : "计划中"
          }</span>
          ${row.trackId ? `<span class="pill">Track ${escapeHtml(row.trackId)}</span>` : ""}
        </div>
      </section>
      <section>
        <h3>主课</h3>
        ${
          isRest
            ? `<p style="color:var(--muted);font-size:13px">${escapeHtml(row.restReason || "休息")}</p>`
            : `<div class="main-session" style="grid-template-columns:1fr">
                <div>
                  <h4 style="margin:0 0 6px;font-size:16px">${escapeHtml(mainLabel(row))}</h4>
                  <p style="margin:0 0 8px;color:var(--muted);font-size:13px">${escapeHtml(row.main?.title || "")}</p>
                  <div class="kw">${kws(row.main)}</div>
                  ${
                    row.main?.url
                      ? `<p style="margin:10px 0 0;font-size:12px"><a style="color:var(--acid)" href="${escapeHtml(
                          row.main.url
                        )}" target="_blank" rel="noopener">打开视频</a> · ${fmtMin(
                          row.main.durationSec
                        )}</p>`
                      : ""
                  }
                </div>
              </div>`
        }
      </section>
      <section>
        <h3>当天操作</h3>
        <div class="action-grid">
          <button class="btn danger" type="button" data-act="rest">${isRest ? "取消休息" : "休息 / 顺延"}</button>
          <button class="btn" type="button" data-act="override" ${isRest ? "disabled" : ""}>改主课视频</button>
          <button class="btn" type="button" data-act="extra">＋ 加练</button>
          <button class="btn primary" type="button" data-act="complete" ${isRest ? "disabled" : ""}>${
            row.completed ? "取消完成" : "标记完成"
          }</button>
        </div>
        <p class="note" style="margin-top:10px">
          <b style="color:var(--text)">休息</b>：不消耗队列，后面课默认顺延。<br/>
          <b style="color:var(--text)">改视频</b>：粘贴 YouTube 链接替换主课。<br/>
          <b style="color:var(--text)">加练</b>：额外记录，不推进 A/B。
        </p>
      </section>
      <section>
        <h3>加练列表</h3>
        ${
          (row.extras || []).length
            ? (row.extras || [])
                .map(
                  (ex, i) => `
            <div class="extra-row">
              <span>${escapeHtml(ex.title || ex.url || "加练")}</span>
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
      if (act === "rest") {
        if (row.kind === "rest" || row.status === "rest") {
          await patchDay(dateStr, { status: "planned", restReason: "" });
          toast("已取消休息");
        } else {
          await patchDay(dateStr, {
            status: "rest",
            restReason: "休息",
            shiftSchedule: true,
            completed: false,
          });
          toast("已设为休息（顺延）");
        }
        return;
      }
      if (act === "complete") {
        await patchDay(dateStr, { completed: !row.completed });
        toast(row.completed ? "已取消完成" : "已标记完成");
        return;
      }
      if (act === "override" || act === "extra") {
        showLinkForm(act, dateStr);
      }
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
      <button class="btn primary" type="button" id="link-go">解析并应用</button>
    `;
    $("#link-go").onclick = async () => {
      const url = $("#link-url").value.trim();
      if (!url) return toast("请输入链接");
      try {
        toast("解析中…");
        const parsed = await api("/api/parse", {
          method: "POST",
          body: JSON.stringify({ url }),
        });
        const v = parsed.videos?.[0];
        if (!v) throw new Error("未解析到视频");
        if (mode === "override") {
          await patchDay(dateStr, {
            overrideVideo: v,
            mainOverrideVideoId: v.id,
          });
          toast("主课已替换");
        } else {
          await patchDay(dateStr, {
            addExtra: {
              videoId: v.id,
              id: v.id,
              title: v.title,
              url: v.url,
              durationSec: v.durationSec,
              keywords: v.keywords,
            },
          });
          toast("已添加加练");
        }
      } catch (e) {
        // fallback manual
        const title = $("#link-title").value.trim() || url;
        if (mode === "extra") {
          await patchDay(dateStr, {
            addExtra: { title, url, durationSec: null },
          });
          toast("已用标题添加加练（未解析时长）");
        } else {
          toast("解析失败: " + e.message);
        }
      }
    };
  }

  async function deleteExtra(dateStr, index) {
    const row = dayMap()[dateStr];
    const extras = [...(row.extras || [])];
    extras.splice(index, 1);
    await patchDay(dateStr, { extras });
    toast("已删除加练");
  }

  function render() {
    if (!state.data) return;
    $("#banner-today").textContent = `今天 ${state.data.today}`;
    renderView();
  }

  function renderView() {
    if (!state.data) return;
    const v = state.view;
    if (v === "today") renderToday();
    if (v === "plan") renderPlan();
    if (v === "log") renderLog();
    if (v === "review") renderReview();
    if (v === "library") renderLibrary();
  }

  function renderToday() {
    const { today, todayRow, progress } = state.data;
    const row =
      todayRow ||
      schedule().find((r) => !r.completed && r.kind === "workout") ||
      schedule()[0];
    const dateStr = row?.date || today;
    const isRest = row?.kind === "rest";

    const progHtml = Object.values(progress || {})
      .map((p) => {
        const pct = Math.min(100, p.percent || 0);
        const barClass = p.id === "A" ? "ember" : p.id === "B" ? "" : "sky";
        return `
        <div class="track">
          <div class="track-top">
            <strong>${escapeHtml(p.id)} · ${escapeHtml(p.name)}</strong>
            <span>完成 ${p.completedCount} · 剩 ${p.remaining}</span>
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
        <div class="tl-rail"><div class="tl-dot ${r.kind === "rest" ? "rest" : ""}"></div></div>
        <div class="tl-body" style="padding:10px 12px;cursor:pointer" data-open="${r.date}">
          <strong>${
            r.kind === "rest"
              ? escapeHtml(r.restReason || "休息")
              : escapeHtml(mainLabel(r))
          }</strong>
          <p>${
            r.kind === "rest"
              ? "不消耗队列"
              : escapeHtml((r.main?.keywords || []).join(" · "))
          }</p>
        </div>
      </div>`
      )
      .join("");

    $("#view-today").innerHTML = `
      <div class="topbar">
        <div>
          <h1>今日训练</h1>
          <p>主课来自 Track 规则；可休息、改视频、加练。</p>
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
            <div class="value">${schedule().filter((r) => r.kind === "workout").length}</div>
            <div class="sub">含尚未完成</div>
          </div>
          <div class="stat">
            <div class="label">已完成主课</div>
            <div class="value">${schedule().filter((r) => r.completed && r.kind === "workout").length}</div>
            <div class="sub">休息 ${schedule().filter((r) => r.kind === "rest").length} 天</div>
          </div>
          <div class="stat">
            <div class="label">加练次数</div>
            <div class="value" style="color:var(--sky)">${schedule().reduce(
              (n, r) => n + (r.extras?.length || 0),
              0
            )}</div>
            <div class="sub">不计入 A/B 进度</div>
          </div>
        </div>
        <div class="grid-2">
          <div class="card hero">
            <div class="card-head">
              <h2>主课</h2>
              <span class="pill ${isRest ? "rest" : "acid"}">${
                isRest ? "休息" : row?.trackId ? `Track ${row.trackId}` : "—"
              }</span>
            </div>
            <div class="hero-date">${escapeHtml(row?.dateLabel || dateStr)}</div>
            ${
              isRest
                ? `<p style="color:var(--muted)">${escapeHtml(row.restReason || "休息")}</p>
                   <button class="btn" type="button" data-open="${dateStr}">管理当天</button>`
                : `<div class="main-session">
                    <div>
                      <div class="meta">
                        <span class="pill ${row?.completed ? "ok" : "acid"}">${
                          row?.completed ? "已完成" : "计划中"
                        }</span>
                        <span class="pill sky">${fmtMin(row?.main?.durationSec)}</span>
                      </div>
                      <h4>${escapeHtml(mainLabel(row))}</h4>
                      <p>${escapeHtml(row?.main?.title || "")}</p>
                      <div class="kw">${kws(row?.main)}</div>
                    </div>
                    <div class="session-actions">
                      ${
                        row?.main?.url
                          ? `<a class="btn primary" href="${escapeHtml(
                              row.main.url
                            )}" target="_blank" rel="noopener">打开视频</a>`
                          : ""
                      }
                      <button class="btn" type="button" data-open="${dateStr}">改视频 / 加练</button>
                      <button class="btn danger" type="button" data-open="${dateStr}">休息</button>
                    </div>
                  </div>
                  <div class="extras">
                    ${(row?.extras || [])
                      .map(
                        (ex) =>
                          `<div class="extra-row"><span>＋ ${escapeHtml(
                            ex.title || "加练"
                          )}</span></div>`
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
        const r = dayMap()[btn.dataset.quickComplete];
        await patchDay(btn.dataset.quickComplete, { completed: !r?.completed });
        toast("已更新完成状态");
      };
    });
  }

  function bindOpen(root) {
    $$("[data-open]", root).forEach((el) => {
      el.addEventListener("click", () => openDrawer(el.dataset.open));
    });
  }

  function renderPlan() {
    const rows = schedule();
    // group by month roughly: show all as list + mini calendar for start month
    const byDate = dayMap();
    const start = state.data.store.settings.startDate;
    const startD = new Date(start + "T00:00:00");
    const year = startD.getFullYear();
    const month = startD.getMonth(); // 0-based

    // build 6 weeks grid from Monday before 1st
    const first = new Date(year, month, 1);
    const pad = (first.getDay() + 6) % 7; // mon=0
    const cells = [];
    for (let i = 0; i < pad; i++) cells.push(null);
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    for (let d = 1; d <= daysInMonth; d++) {
      const ds = `${year}-${String(month + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      cells.push(ds);
    }
    while (cells.length % 7) cells.push(null);

    // also second month partial from schedule
    const calHtml = cells
      .map((ds) => {
        if (!ds) return `<div class="day-cell muted"><div class="day-num"></div></div>`;
        const r = byDate[ds];
        const dayNum = +ds.slice(-2);
        const isToday = ds === state.data.today;
        let cls = "day-cell";
        if (isToday) cls += " today";
        if (r?.kind === "rest") cls += " rest";
        if (r?.completed) cls += " done";
        if (!r) cls += " muted";
        const tag =
          r?.kind === "rest"
            ? escapeHtml(r.restReason || "休息")
            : r
              ? `<b>${escapeHtml(
                  (r.trackId || "") + (r.main?.dayLabel != null ? " D" + r.main.dayLabel : "")
                )}</b><br/>${escapeHtml((r.main?.keywords || []).slice(0, 2).join(" "))}`
              : "";
        const dots =
          r?.kind === "rest"
            ? `<div class="dot-row"><i class="dot rest"></i></div>`
            : r
              ? `<div class="dot-row"><i class="dot"></i>${
                  (r.extras || []).length ? '<i class="dot extra"></i>' : ""
                }</div>`
              : "";
        return `<button class="${cls}" type="button" data-open="${ds}" ${
          !r && ds < start ? "disabled" : ""
        }>
          <div class="day-num">${dayNum}</div>
          <div class="day-tag">${tag}</div>
          ${dots}
        </button>`;
      })
      .join("");

    const list = rows
      .slice(0, 40)
      .map(
        (r) => `
      <div class="tl-item">
        <div class="tl-date">${escapeHtml(r.date.slice(5))}</div>
        <div class="tl-rail"><div class="tl-dot ${r.kind === "rest" ? "rest" : ""}"></div></div>
        <div class="tl-body" style="cursor:pointer" data-open="${r.date}">
          <strong>${
            r.kind === "rest"
              ? "休息 · " + escapeHtml(r.restReason || "")
              : escapeHtml(mainLabel(r))
          }</strong>
          <p>${
            r.kind === "rest"
              ? "顺延"
              : escapeHtml(r.main?.title || "").slice(0, 80)
          }${(r.extras || []).length ? ` · +加练×${r.extras.length}` : ""}</p>
        </div>
      </div>`
      )
      .join("");

    $("#view-plan").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练计划</h1>
          <p>点日期：休息 / 改视频 / 加练 / 完成。休息默认顺延。</p>
        </div>
        <div class="top-actions">
          <button class="btn primary" type="button" id="export-md">导出 Markdown</button>
        </div>
      </div>
      <div class="card" style="margin-bottom:16px">
        <div class="cal-toolbar">
          <div class="month">${year} · ${month + 1} 月</div>
        </div>
        <div class="cal-grid">
          <div class="cal-dow">一</div><div class="cal-dow">二</div><div class="cal-dow">三</div>
          <div class="cal-dow">四</div><div class="cal-dow">五</div><div class="cal-dow">六</div><div class="cal-dow">日</div>
          ${calHtml}
        </div>
        <p style="margin:14px 0 0;font-size:12px;color:var(--faint)">酸绿=主课 · 蓝点=加练 · 虚线=休息</p>
      </div>
      <div class="card">
        <h2>排期列表（前 40 天）</h2>
        <div class="timeline">${list}</div>
      </div>`;

    bindOpen($("#view-plan"));
    $("#export-md").onclick = async () => {
      try {
        const res = await api("/api/export/md", { method: "POST", body: "{}" });
        toast("已导出 " + res.path);
      } catch (e) {
        toast(e.message);
      }
    };
  }

  function renderLog() {
    const rows = schedule().filter(
      (r) => r.completed || r.kind === "rest" || r.date <= state.data.today
    );
    const html = rows
      .map((r) => {
        const pills =
          r.kind === "rest"
            ? `<span class="pill rest">休息</span>`
            : r.completed
              ? `<span class="pill ok">已完成</span>`
              : `<span class="pill acid">计划中</span>`;
        const extra =
          (r.extras || []).length > 0
            ? `<span class="pill sky">+${r.extras.length} 加练</span>`
            : "";
        return `
        <div class="tl-item">
          <div class="tl-date">${escapeHtml(r.dateLabel || r.date)}</div>
          <div class="tl-rail"><div class="tl-dot ${r.kind === "rest" ? "rest" : ""}"></div></div>
          <div class="tl-body" style="cursor:pointer" data-open="${r.date}">
            <div style="display:flex;gap:8px;margin-bottom:8px;flex-wrap:wrap">${pills}${extra}</div>
            <strong>${
              r.kind === "rest"
                ? escapeHtml(r.restReason || "休息")
                : escapeHtml(mainLabel(r))
            }</strong>
            <p>${
              r.kind === "rest"
                ? "队列未推进"
                : escapeHtml(r.main?.title || "") +
                  (r.main?.durationSec ? ` · ${fmtMin(r.main.durationSec)}` : "")
            }</p>
          </div>
        </div>`;
      })
      .join("");

    $("#view-log").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练记录</h1>
          <p>完成 / 休息 / 加练流水，点击可补操作。</p>
        </div>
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
    const maxS = Math.max(1, ...weeks.map((w) => w.sessions || 0));
    const maxD = Math.max(1, ...weeks.map((w) => w.durationSec || 0));
    const totalS = weeks.reduce((a, w) => a + (w.sessions || 0), 0);
    const totalD = weeks.reduce((a, w) => a + (w.durationSec || 0), 0);

    // keyword heat from completed
    const heat = {};
    for (const r of schedule()) {
      if (!r.completed || !r.main) continue;
      for (const k of r.main.keywords || []) heat[k] = (heat[k] || 0) + 1;
    }
    const tags = Object.entries(heat)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12)
      .map(([k, n]) => `<span>${escapeHtml(k)}<em>${n}</em></span>`)
      .join("") || `<span style="color:var(--faint)">完成训练后显示</span>`;

    const cols = weeks
      .map((w) => {
        const hs = Math.max(8, Math.round(((w.sessions || 0) / maxS) * 100));
        const hd = Math.max(8, Math.round(((w.durationSec || 0) / maxD) * 100));
        const tip = `${w.label}：${w.sessions || 0} 次 · ${fmtMin(w.durationSec || 0)}`;
        return `<div class="col" title="${tip}">
          <div class="pair">
            <i class="bar-count" style="height:${hs}%"></i>
            <i class="bar-dur" style="height:${hd}%"></i>
          </div>
          <span>${escapeHtml(w.label)}</span>
        </div>`;
      })
      .join("");

    $("#view-review").innerHTML = `
      <div class="topbar">
        <div>
          <h1>训练回顾</h1>
          <p>完成次数 + 视频总时长（duration / 标题分钟兜底）。</p>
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
              <div class="sub">含加练条数</div>
            </div>
            <div class="stat" style="flex:1">
              <div class="label">12 周合计 · 时长</div>
              <div class="value" style="font-size:28px;color:var(--sky)">${fmtMin(totalD)}</div>
              <div class="sub">主课 + 加练 duration</div>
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
                  schedule().filter((r) => r.kind === "rest").length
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
                  Object.values(state.data.store.days || {}).filter(
                    (d) => d.mainOverrideVideoId
                  ).length
                }</div>
              </div>
            </div>
          </div>
        </div>
      </div>`;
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
    let preview = `<p style="color:var(--faint);font-size:13px">解析后在此勾选并导入</p>`;
    if (parsed?.videos?.length) {
      preview = `
        <div style="margin-bottom:10px">
          <span class="pill acid">${escapeHtml(parsed.type)}</span>
          <strong style="margin-left:8px">${escapeHtml(parsed.title || "")}</strong>
          <span style="color:var(--muted);font-size:12px"> · ${parsed.videos.length} 条</span>
        </div>
        <div style="max-height:280px;overflow:auto;display:flex;flex-direction:column;gap:6px" id="parse-checks">
          ${parsed.videos
            .map((v, i) => {
              const skip =
                !v.dayLabel && /challenge|intro/i.test(v.title || "");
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
          <p>粘贴 Playlist 或单集 → 解析 → 勾选 → 接到 Track 或仅入库。</p>
        </div>
      </div>
      <div class="card" style="margin-bottom:16px">
        <h2 style="margin-bottom:12px">添加链接</h2>
        <div class="import-box">
          <input id="parse-url" type="url" placeholder="https://www.youtube.com/playlist?list=… 或 watch?v=…" />
          <button class="btn primary" type="button" id="parse-btn">解析</button>
        </div>
        <p class="note" style="margin-top:12px">依赖本机 <code>yt-dlp</code>。时长优先元数据，否则标题分钟数。</p>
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
        toast("解析中，playlist 可能需要一点时间…");
        state.parseResult = await api("/api/parse", {
          method: "POST",
          body: JSON.stringify({ url }),
        });
        toast(`解析到 ${state.parseResult.videos?.length || 0} 条`);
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
          state.data = await api("/api/library/import", {
            method: "POST",
            body: JSON.stringify({
              action: btn.dataset.import,
              trackId: btn.dataset.track,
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
          toast(`已导入 ${videos.length} 条`);
          render();
        } catch (e) {
          toast(e.message);
        }
      };
    });
  }

  // boot
  $("#nav").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-view]");
    if (btn) showView(btn.dataset.view);
  });
  $("#overlay").addEventListener("click", closeDrawer);

  refresh();
})();
