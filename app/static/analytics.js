window.DailyFitStats = (() => {
  const root = document.querySelector("#view-analytics");
  const sum = values => Object.values(values).reduce((total, value) => total + value, 0);
  const format = value => value.toLocaleString("zh-CN");
  const clean = name => name.replace(/[&<>]/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;"})[char]);
  const shift = (day, offset) => new Date(Date.parse(day) + offset * 86400000).toISOString().slice(0, 10);
  const short = day => day.slice(5).replace("-", "/");
  const stamp = value => value.replace("T", " ").replace(/[+-]\d\d:\d\d$/, "");
  const metrics = ["访客人日", "页面浏览", "演示人日", "新增注册"];
  const ai = ["ChatGPT", "Perplexity", "Gemini", "Claude", "Copilot"];
  const channels = {reddit:"Reddit", xiaohongshu:"小红书", wechat:"微信", zhihu:"知乎", x:"X", bilibili:"B站",
    youtube:"YouTube", github:"GitHub", google:"Google", bing:"Bing", baidu:"百度",
    chatgpt:"ChatGPT", perplexity:"Perplexity", gemini:"Gemini", claude:"Claude", copilot:"Copilot"};
  const landings = {"/":"首页", "/en":"英文首页", "/en/demo":"英文演示", "/week.html":"周计划", "/review.html":"回顾",
    "/about.html":"介绍", "/bilibili.html":"B站指南", "/youtube.html":"YouTube 指南"};
  const labels = new Map([["本站","站内跳转"], ["直接或未知","直接访问"], ["历史未知","历史数据"]]);
  function group(name) {
    if (ai.includes(name)) return "AI 搜索";
    if (["Google","Bing","百度"].includes(name)) return "搜索引擎";
    if (["Reddit","微信","小红书","知乎","X","YouTube","B站"].includes(name)) return "社交媒体";
    return labels.get(name) || "外部推荐";
  }

  function linkBuilder() {
    const panel = document.createElement("details");
    panel.className = "df-builder";
    panel.innerHTML = `<summary>生成推广链接</summary>
      <div class="df-tools"><select aria-label="推广渠道"></select><select aria-label="落地页"></select>
      <input readonly aria-label="推广链接"><button type="button">复制链接</button></div>
      <small role="status"></small>`;
    const [channel, page] = panel.querySelectorAll("select");
    for (const [value, label] of Object.entries(channels)) channel.add(new Option(label,value));
    for (const [value, label] of Object.entries(landings)) page.add(new Option(label,value));
    const input = panel.querySelector("input");
    const status = panel.querySelector("small");
    function update() {
      input.value = `https://dailyfit.cc${page.value}?utm_source=${channel.value}`;
      status.textContent = "";
    }
    channel.onchange = page.onchange = update;
    update();
    panel.querySelector("button").onclick = async () => {
      try {
        await navigator.clipboard.writeText(input.value);
        status.textContent = "已复制推广链接";
      } catch {
        input.select();
        status.textContent = "请手动复制选中的链接";
      }
    };
    return panel;
  }
  let generation = 0;
  let previousSelection = null;
  let refreshing = false;

  function ranking(title, counts, unit) {
    const items = Object.entries(counts).filter(([, count]) => count > 0).sort((left, right) => right[1] - left[1]);
    return `<section class="df-panel"><h2>${title}<small>${format(sum(counts))} ${unit}</small></h2>
      ${items.map(([name, count]) => `<div class="df-rank">
        <span>${clean(name)}</span><div><i style="width:${100 * count / items[0][1]}%"></i></div>
        <b>${format(count)}</b><small>${(100 * count / sum(counts)).toFixed(1)}%</small></div>`).join("") ||
        "<p>这段时间暂无记录</p>"}</section>`;
  }

  function chart(rows, metric) {
    const values = rows.map(row => row.values?.[metric]);
    const width = Math.max(250, root.clientWidth - 85);
    const height = 168;
    const peak = Math.max(0, ...values.filter(Number.isFinite));
    const unit = peak > 40 ? 10 : 1;
    const step = Math.max(1, Math.ceil(peak / (4 * unit)) * unit);
    const position = index => rows.length === 1 ? width / 2 : index * width / (rows.length - 1);
    const level = value => height - value * height / (step * 4);
    const grid = [0,1,2,3,4].map(tick => `<text x="-10" y="${level(tick * step) + 4}" text-anchor="end">${tick * step}</text>
      <path d="M0 ${level(tick * step)}h${width}" stroke="var(--line)" stroke-dasharray="4 4"/>`).join("");
    let line = "", area = "", dots = "";
    rows.forEach((row, index) => {
      const value = values[index];
      if (value == null) return;
      const left = position(index);
      const top = level(value);
      const start = values[index - 1] == null;
      line += `${start ? "M" : "L"}${left} ${top} `;
      area += `${start ? `M${left} ${height}` : ""} L${left} ${top} ${values[index + 1] == null ? `L${left} ${height}Z` : ""} `;
      if (rows.length <= 31 || start || index === rows.length - 1)
        dots += `<circle cx="${left}" cy="${top}" r="4" fill="var(--bg-card)" stroke="currentColor" stroke-width="2.5"/>`;
    });
    const ticks = Math.min(rows.length, width < 480 ? 4 : 8);
    const dates = Array.from({length:ticks}, (_, tick) => {
      const index = Math.round(tick * (rows.length - 1) / Math.max(1, ticks - 1));
      return `<text x="${position(index)}" y="192" text-anchor="middle">${short(rows[index].date)}</text>`;
    }).join("");
    return `<svg class="df-chart" role="img" aria-label="${metrics[metric]}按日趋势" viewBox="-44 -12 ${width + 66} 212">
      <defs><linearGradient id="df-fill" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".24"/><stop offset="1" stop-color="currentColor" stop-opacity=".015"/></linearGradient></defs>
      ${grid}${dates}<path d="${area}" fill="url(#df-fill)"/><path d="${line}" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/>${dots}</svg>`;
  }

  function dashboard(data, selection) {
    const records = new Map(data.rows.map(row => [row.date, row]));
    const {methods, daily} = data.registrations;
    const names = {password:"用户名密码", phone:"手机验证码", google:"Google", github:"GitHub",
      wechat:"微信", xiaohongshu:"小红书", unknown:"历史未知"};
    const methodKeys = Object.keys(methods).sort((a,b) => methods[b] - methods[a]);
    const label = key => Object.hasOwn(names, key) ? names[key] : "其他";
    const breakdown = counts => {
      const groups = new Map();
      for (const [key, count] of Object.entries(counts)) {
        const name = label(key);
        groups.set(name, (groups.get(name) || 0) + count);
      }
      return Object.fromEntries(groups);
    };
    const today = data.today;
    const first = shift(today, -365);
    let begin = shift(today, -6), end = today, metric = 0;
    if (selection) metric = selection.metric;
    const latest = data.rows.at(-1);
    root.innerHTML = `<div class="df-heading"><div><h1>站点统计</h1>
      <p>DailyFit · ${latest?.updated ? "更新于 " + stamp(latest.updated) : latest ? "数据截至 " + latest.date : "暂无流量日报"} · UTC+8</p>
      <p class="df-refresh-status" id="df-refresh-status" role="status" aria-live="polite"></p></div>
      <div class="df-tools"><select aria-label="统计时间">
        <option value="1">今天</option><option value="-1">昨天</option><option value="7" selected>近 7 天</option>
        <option value="30">近 30 天</option><option value="0">自定义</option></select>
        <button type="button" id="df-refresh">刷新</button>
        <button type="button" id="df-download">导出 CSV</button></div></div>
      <div class="df-range" hidden>${["开始日期","结束日期"].map(label => `<input type="date" min="${first}" max="${today}" aria-label="${label}">`).join(" 至 ")}</div>
      <div id="df-results"></div>`;
    const result = root.querySelector("#df-results");
    const range = root.querySelector(".df-range");
    const [from, to] = range.querySelectorAll("input");
    const download = root.querySelector("#df-download");
    const builder = linkBuilder();
    function read(date) {
      const traffic = records.get(date);
      const signups = daily[date] || {};
      const values = traffic ? [sum(traffic.sources), sum(traffic.pages), traffic.demo] : [null,null,null];
      values.push(date < first ? null : sum(signups));
      return {...traffic, date, signups, values};
    }
    function draw() {
      previousSelection = {period: selector.value, begin, end, metric};
      const length = (Date.parse(end) - Date.parse(begin)) / 86400000 + 1;
      const valid = begin >= first && end <= today && length > 0 && length <= 366;
      download.disabled = !valid;
      if (!valid) {
        result.textContent = "请选择有效的起止日期";
        return;
      }
      const rows = Array.from({length}, (_, index) => read(shift(begin, index)));
      const available = rows.filter(row => row.pages);
      const previous = rows.map(row => read(shift(row.date, -length)));
      const totals = (list, index) => list.reduce((total, row) => total + row.values[index], 0);
      const coverage = index => index === 3 ? length : available.length;
      const collect = (key, label = name => name) => {
        const counts = new Map();
        for (const row of rows) for (const [raw, count] of Object.entries(row[key] || {})) {
          const name = label(raw);
          counts.set(name, (counts.get(name) || 0) + count);
        }
        return Object.fromEntries(counts);
      };
      const sources = collect("sources", name => labels.get(name) || name);
      const utmVisits = collect("utm");
      const referrals = Object.fromEntries(ai.map(name => [name, sources[name] || 0]));
      const funnelRows = Array.isArray(data.utmFunnel) ? data.utmFunnel : [];
      const funnelHtml = `<section class="df-panel"><h2>UTM 渠道转化漏斗<small>累计注册 → 导入 → 打卡</small></h2>
        ${funnelRows.length ? `<table><thead><tr><th>渠道</th><th>所选时段访客</th><th>注册</th><th>已导入</th><th>已打卡</th></tr></thead>
          <tbody>${funnelRows.map(item => {
            const labelName = channels[item.source] || item.source;
            const visits = utmVisits[labelName] ?? "—";
            return `<tr><td>${clean(labelName)}</td><td>${visits === "—" ? "—" : format(visits)}</td><td>${format(item.signups)}</td><td>${format(item.imported)}</td><td>${format(item.checkedIn)}</td></tr>`;
          }).join("")}</tbody></table>` : "<p>暂无带 UTM 来源标记的注册用户</p>"}</section>`;
      result.innerHTML = `<div class="df-kpis">${metrics.map((label,index) => {
        const count = totals(rows,index);
        const complete = coverage(index) === length && previous.every(row => row.values[index] != null);
        const baseline = complete && totals(previous,index);
        const delta = baseline ? (count / baseline - 1) * 100 : null;
        return `<button type="button" aria-pressed="${metric === index}"><span>${label}</span>
          <strong>${coverage(index) ? format(count) : "—"}</strong><small>${delta == null ? "暂无可比数据" :
            `较上期 ${delta > 0 ? "+" : ""}${delta.toFixed(1)}%`}</small></button>`;
      }).join("")}</div>
      <div class="df-grid df-registrations">
        ${ranking("全部注册用户", breakdown(methods), "人")}
        ${ranking("所选时段新增注册", breakdown(collect("signups")), "人")}
      </div>
      ${funnelHtml}
      <p>按首次注册方式统计，每个账号计一次，不含站主。早期账号根据建号时的绑定和密码记录推断，无法确认的归入「历史未知」。</p>
      <section class="df-panel"><h2>${metrics[metric]}趋势<small>${short(begin)} – ${short(end)} · ${coverage(metric)}/${length} 天</small></h2>
        ${coverage(metric) ? chart(rows,metric) : "<p>所选时段暂无流量日报</p>"}
        <details><summary>查看每日明细</summary>
          <table><thead><tr><th>日期</th><th>访客</th><th>浏览</th><th>演示</th><th>注册</th></tr></thead>
          <tbody>${rows.map(row => `<tr><td>${short(row.date)}</td>${metrics.map((_,index) => `<td>${row.values?.[index] ?? "—"}</td>`).join("")}</tr>`).join("")}</tbody></table>
        </details></section>
      <div class="df-grid" id="df-traffic">${ranking("流量来源",collect("sources",group),"人日")}${ranking("热门页面",collect("pages"),"次")}
        ${ranking("来源明细",sources,"人日")}<div class="df-promotion">${ranking("UTM 推广渠道",collect("utm"),"人日")}</div>
        ${ranking("AI 引荐",referrals,"人日")}${ranking("爬虫请求",collect("crawlers"),"次")}</div>
      <p>访客和演示按 IP 与浏览器标识每日估算去重，跨日累加为人日。每天首次访问优先按有效 UTM 渠道归类，其次看来源网站。AI 引荐已计入来源。直接访问含来源被隐藏的访问，站内跳转来自本站页面，历史数据为早期未记录来源的访问。爬虫按标识分类。缺失的流量数据留空，今天的数据尚未完整。</p>`;
      if (!available.length) result.querySelector("#df-traffic").hidden = true;
      const promotion = result.querySelector(".df-promotion section");
      const note = document.createElement("p");
      note.textContent = "按带标记链接的访问统计。同一访客每天在每个渠道计一次，跨渠道分别计数。";
      promotion.append(note, builder);
      result.querySelectorAll(".df-kpis button").forEach((button,index) => {
        button.onclick = () => {
          metric = index;
          draw();
          result.querySelectorAll(".df-kpis button")[index].focus({preventScroll:true});
        };
      });
      download.onclick = () => {
        const csv = [
          ["日期", ...metrics, ...methodKeys.map(key => "注册-" + label(key))],
          ...rows.map(row => [row.date, ...row.values, ...methodKeys.map(key => row.signups[key] || 0)])
        ];
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob(["\uFEFF",csv.map(row => row.join(",")).join("\r\n")], {type:"text/csv;charset=utf-8"}));
        link.download = `dailyfit-${begin}-${end}.csv`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href),1000);
      };
    }
    const selector = root.querySelector("select");
    function applyPeriod() {
      const period = Number(selector.value);
      range.hidden = period !== 0;
      if (period) {
        end = period < 0 ? shift(today,-1) : today;
        begin = shift(end,1 - Math.abs(period));
      }
      from.value = begin;
      to.value = end;
      draw();
    }
    selector.onchange = applyPeriod;
    range.onchange = () => {
      begin = from.value;
      end = to.value;
      draw();
    };
    if (selection) {
      selector.value = selection.period;
      if (selection.period === "0") {
        begin = selection.begin;
        end = selection.end;
      }
    }
    applyPeriod();
  }

  function clear(keepSelection = false) {
    if (!keepSelection) previousSelection = null;
    refreshing = false;
    generation++;
    root.replaceChildren();
  }

  async function open(api, manual = false) {
    if (manual && refreshing) return;
    const selection = previousSelection;
    previousSelection = null;
    const request = ++generation;
    const button = manual ? root.querySelector("#df-refresh") : null;
    const status = manual ? root.querySelector("#df-refresh-status") : null;
    if (manual) {
      refreshing = true;
      if (button) {
        button.disabled = true;
        button.textContent = "刷新中…";
        button.setAttribute("aria-busy", "true");
      }
      if (status) status.textContent = "正在重新统计当天流量…";
    } else {
      root.textContent = "正在加载站点统计…";
    }
    try {
      const data = await api("/api/owner/analytics", manual ? {method: "POST"} : undefined);
      if (request !== generation) return;
      refreshing = false;
      dashboard(data, previousSelection || selection);
      root.querySelector("#df-refresh").onclick = () => open(api, true);
    } catch (error) {
      if (request !== generation) return;
      refreshing = false;
      if (manual && button && root.contains(button)) {
        previousSelection = previousSelection || selection;
        button.disabled = false;
        button.textContent = "刷新";
        button.removeAttribute("aria-busy");
        if (status) status.textContent = `刷新失败：${error.message}`;
      } else {
        root.textContent = error.message;
      }
    }
  }
  return {open, clear};
})();
