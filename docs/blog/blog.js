const root = document.documentElement;
const theme = document.querySelector("#theme");
function setDark(dark) {
  root.classList.toggle("dark", dark);
  theme.setAttribute("aria-pressed", String(dark));
  theme.querySelector("use").setAttribute("href", dark ? "#sun" : "#moon");
}
theme.onclick = () => setDark(!root.classList.contains("dark"));

const menu = document.querySelector("#menu");
const toc = document.querySelector("#toc");
function setMenu(open) {
  toc.classList.toggle("open", open);
  menu.setAttribute("aria-expanded", String(open));
}
menu.onclick = () => setMenu(!toc.classList.contains("open"));
document.addEventListener("click", event => {
  if (!menu.contains(event.target)) setMenu(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && toc.classList.contains("open")) {
    setMenu(false);
    menu.focus();
  }
});

const links = [...toc.querySelectorAll("a")];
const sections = links.map(link => document.querySelector(link.hash));
const navigation = document.querySelectorAll(".bar nav a");
function followReading() {
  const bottom = window.innerHeight + window.scrollY >= root.scrollHeight - 2;
  const current = bottom ? sections.at(-1) :
    sections.findLast(section => section.getBoundingClientRect().top <= 140) ?? sections[0];
  for (const link of links) {
    if (link.hash === "#" + current.id) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
  const prompts = document.querySelector("#prompts").getBoundingClientRect();
  const active = current.id === "results" ? 2 : prompts.top <= 140 && prompts.bottom > 100 ? 1 : 0;
  navigation.forEach((link, i) => link.classList.toggle("current", i === active));
}
window.addEventListener("scroll", followReading, { passive: true });
window.addEventListener("resize", followReading);
followReading();

function bindChoices(selector, select) {
  const buttons = document.querySelectorAll(selector + " .tabs button");
  buttons.forEach((button, index) => {
    button.onclick = () => {
      buttons.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
      select(index);
    };
  });
  select(0);
}
bindChoices("#prompts", index => {
  document.querySelectorAll(".examples > div").forEach((example, i) => {
    example.hidden = index !== i;
  });
});

// M5 formal summary. Delegation had zero passes, so both scopes share pass counts.
// Each row holds the label, passes, matched runner tokens and full runner tokens.
const variants = [
  ["工具调用", 43, 2870073, 3535444],
  ["高准确率", 42, 3625717, 4321540],
  ["均衡组合", 38, 3262443, 3937207],
  ["推理预算", 37, 3068700, 3915553],
  ["轻量组合", 32, 2778639, 3629891],
  ["文本压缩", 31, 2889462, 3680322],
  ["详细基线", 29, 2870458, 3870133],
  ["子 Agent 隔离", 28, 2858564, 3820779],
  ["分层缓存", 25, 3126146, 4096005],
  ["标准基线", 25, 2780863, 3973150],
];
bindChoices("figure", scope => {
  const count = scope ? 75 : 60;
  const tokens = scope + 2;
  const baseline = variants.at(-1);
  const change = row => (row[tokens] / baseline[tokens] - 1) * 100;
  document.querySelector("#chart").innerHTML = variants.map(row => {
    const rate = row[1] / count * 100;
    const delta = change(row);
    return `<div class="row"><span>${row[0]}</span><span>${row[1]}/${count}</span>
      <span class="rate"><span><i style="width:${rate}%"></i></span><b>${rate.toFixed(1)}%</b></span>
      <span>${row === baseline ? "基线" : (delta > 0 ? "+" : "") + delta.toFixed(2) + "%"}</span></div>`;
  }).join("");
  const gain = (variants[0][1] - baseline[1]) / count * 100;
  const delta = change(variants[0]);
  document.querySelector("#difference").textContent =
    `与标准基线相比，工具调用版一次通过率提高 ${gain} 个百分点，执行端 Token ${delta > 0 ? "增加" : "减少"} ${Math.abs(delta).toFixed(2)}%。`;
});
