window.DailyFitStats = (() => {
  const root = document.querySelector("#view-analytics");
  const sum = values => Object.values(values).reduce((total, value) => total + value, 0);
  const format = value => value.toLocaleString("zh-CN");
  const clean = name => name.replace(/[&<>]/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;"})[char]);
  const shift = (day, offset) => new Date(Date.parse(day) + offset * 86400000).toISOString().slice(0, 10);
  const short = day => day.slice(5).replace("-", "/");
  const metrics = ["访客人日", "页面浏览", "演示人日", "新增账号"];
  const ai = ["ChatGPT", "Perplexity", "Gemini", "Claude", "Copilot"];
  let generation = 0;
  let previousSelection = null;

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
    const records = new Map(data.rows.map(row => [row.date, {...row, values:[
      sum(row.sources), sum(row.pages), row.demo, row.accounts
    ]}]));
    const today = data.today;
    const first = shift(today, -365);
    let begin = shift(today, -6), end = today, metric = 0;
    if (selection) metric = selection.metric;
    const latest = data.rows.at(-1);
    root.innerHTML = `<div class="df-heading"><div><h1>站点统计</h1>
      <p>DailyFit · ${latest?.updated ? "更新于 " + latest.updated.slice(0,16).replace("T"," ") : "数据截至 " + latest.date} · UTC+8</p></div>
      <div class="df-tools"><select aria-label="统计时间">
        <option value="1">今天</option><option value="-1">昨天</option><option value="7" selected>近 7 天</option>
        <option value="30">近 30 天</option><option value="0">自定义</option></select>
        <button type="button" id="df-download">导出 CSV</button></div></div>
      <div class="df-range" hidden>${["开始日期","结束日期"].map(label => `<input type="date" min="${first}" max="${today}" aria-label="${label}">`).join(" 至 ")}</div>
      <div id="df-results"></div>`;
    const result = root.querySelector("#df-results");
    const range = root.querySelector(".df-range");
    const [from, to] = range.querySelectorAll("input");
    const download = root.querySelector("#df-download");
    const read = date => records.get(date) || {date};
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
      const available = rows.filter(row => row.values);
      download.disabled = !available.length;
      if (!available.length) {
        result.textContent = "所选时段暂无数据，请调整日期。";
        return;
      }
      const previous = rows.map(row => read(shift(row.date, -length)));
      const complete = available.length === length && previous.every(row => row.values);
      const totals = (list, index) => list.reduce((total, row) => total + row.values[index], 0);
      const collect = key => {
        const counts = new Map();
        for (const row of available) for (const [name, count] of Object.entries(row[key]))
          counts.set(name, (counts.get(name) || 0) + count);
        return Object.fromEntries(counts);
      };
      const sources = collect("sources");
      const referrals = Object.fromEntries(ai.map(name => [name, sources[name] || 0]));
      result.innerHTML = `<div class="df-kpis">${metrics.map((label,index) => {
        const count = totals(available,index);
        const baseline = complete && totals(previous,index);
        const delta = baseline ? (count / baseline - 1) * 100 : null;
        return `<button type="button" aria-pressed="${metric === index}"><span>${label}</span>
          <strong>${format(count)}</strong><small>${delta == null ? "暂无可比数据" :
            `较上期 ${delta > 0 ? "+" : ""}${delta.toFixed(1)}%`}</small></button>`;
      }).join("")}</div>
      <section class="df-panel"><h2>${metrics[metric]}趋势<small>${short(begin)} – ${short(end)} · ${available.length}/${length} 天</small></h2>
        ${chart(rows,metric)}
        <details><summary>查看每日明细</summary>
          <table><thead><tr><th>日期</th><th>访客</th><th>浏览</th><th>演示</th><th>注册</th></tr></thead>
          <tbody>${rows.map(row => `<tr><td>${short(row.date)}</td>${metrics.map((_,index) => `<td>${row.values?.[index] ?? "—"}</td>`).join("")}</tr>`).join("")}</tbody></table>
        </details></section>
      <div class="df-grid">${ranking("流量来源",sources,"人日")}${ranking("热门页面",collect("pages"),"次")}
        ${ranking("AI 引荐",referrals,"人日")}${ranking("爬虫请求",collect("crawlers"),"次")}</div>
      <p>访客和演示按 IP 与浏览器标识每日估算去重，跨日累加为人日。来源按当天首次访问统计，AI 引荐已计入来源。爬虫按标识分类。缺失日期留空，今天的数据尚未完整。</p>`;
      result.querySelectorAll(".df-kpis button").forEach((button,index) => {
        button.onclick = () => {
          metric = index;
          draw();
          result.querySelectorAll(".df-kpis button")[index].focus({preventScroll:true});
        };
      });
      download.onclick = () => {
        const csv = [["日期", ...metrics], ...rows.map(row => [row.date, ...(row.values || ["","","",""])])];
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
    generation++;
    root.replaceChildren();
  }

  async function open(api) {
    const selection = previousSelection;
    previousSelection = null;
    const request = ++generation;
    root.textContent = "正在加载站点统计…";
    try {
      const data = await api("/api/owner/analytics");
      if (request !== generation) return;
      if (data.rows.length) dashboard(data, selection);
      else root.textContent = "站点统计 · 暂无汇总数据，请检查统计任务。";
    } catch (error) {
      if (request === generation) root.textContent = error.message;
    }
  }
  return {open, clear};
})();
