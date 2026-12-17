const planner = document.querySelector("#planner");
const copyButton = planner.querySelector("button");
const fallback = planner.querySelector("textarea");

function summarizeWeek() {
  let total = 0;
  const lines = [];
  for (const row of planner.querySelectorAll("div")) {
    const [course, duration] = row.querySelectorAll("input");
    const minutes = duration.valueAsNumber || 0;
    total += minutes;
    const title = course.value.trim() || (minutes ? "待选课" : "休息或机动");
    lines.push(`${course.parentElement.textContent} · ${title} · ${minutes} 分钟`);
  }
  const result = planner.querySelector("output");
  result.value = planner.matches(":invalid") ? "请检查分钟数" : `合计 ${total} 分钟`;
  return [...lines, result.value].join("\n");
}

planner.addEventListener("input", () => {
  fallback.hidden = true;
  copyButton.textContent = "复制课表";
  summarizeWeek();
});
copyButton.addEventListener("click", async () => {
  if (!planner.reportValidity()) return;
  const text = summarizeWeek();
  try {
    await navigator.clipboard.writeText(text);
    copyButton.textContent = "已复制";
  } catch {
    fallback.value = text;
    fallback.hidden = false;
    fallback.select();
    copyButton.textContent = "请手动复制";
  }
});
summarizeWeek();
