const planner = document.querySelector("#planner");
const copyButton = planner.querySelector("button");
const fallback = planner.querySelector("textarea");

function t(key, vars, fb) {
  const i18n = window.DailyFitI18n;
  if (i18n && typeof i18n.t === "function") {
    const out = i18n.t(key, vars);
    if (out !== key) return out;
  }
  return fb != null ? fb : key;
}

function summarizeWeek() {
  let total = 0;
  const lines = [];
  const unit = t("week.minUnit", null, "分钟");
  for (const row of planner.querySelectorAll("div")) {
    const [course, duration] = row.querySelectorAll("input");
    const minutes = duration.valueAsNumber || 0;
    total += minutes;
    const title = course.value.trim() || (minutes ? t("week.tbd", null, "待选课") : t("week.restOrFlex", null, "休息或机动"));
    lines.push(`${course.parentElement.textContent.trim()} · ${title} · ${minutes} ${unit}`);
  }
  const result = planner.querySelector("output");
  result.value = planner.matches(":invalid")
    ? t("week.invalidMin", null, "请检查分钟数")
    : t("week.totalMin", { n: total }, `合计 ${total} 分钟`);
  return [...lines, result.value].join("\n");
}

planner.addEventListener("input", () => {
  fallback.hidden = true;
  copyButton.textContent = t("week.copyBtn", null, "复制课表");
  summarizeWeek();
});
copyButton.addEventListener("click", async () => {
  if (!planner.reportValidity()) return;
  const text = summarizeWeek();
  try {
    await navigator.clipboard.writeText(text);
    copyButton.textContent = t("week.copiedBtn", null, "已复制");
  } catch {
    fallback.value = text;
    fallback.hidden = false;
    fallback.select();
    copyButton.textContent = t("week.manualCopyBtn", null, "请手动复制");
  }
});
window.addEventListener("dailyfit:langchange", () => {
  copyButton.textContent = t("week.copyBtn", null, "复制课表");
  summarizeWeek();
});
summarizeWeek();
