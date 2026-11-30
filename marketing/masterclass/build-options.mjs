// Three alternative design directions for the launch card. Run: node marketing/masterclass/build-options.mjs
import { mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "graphics", "options");
mkdirSync(out, { recursive: true });
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const rawLogo = readFileSync(join(here, "..", "..", "frontend", "public", "logo.svg"), "utf8");
const logo = (a, b = a) => rawLogo.replace('stroke="url(#purple)"', `stroke="${a}"`).replaceAll("#b581ff", b);

const base = `*{box-sizing:border-box;margin:0;padding:0}html,body{width:1080px;height:1350px;overflow:hidden}
body{-webkit-font-smoothing:antialiased;position:relative;display:flex;flex-direction:column}
header svg{height:30px;width:auto;display:block}`;

const phases = [["Foundation", "1–5"], ["Core", "6–10"], ["Full-stack", "11–16"], ["Advanced", "17–20"], ["Business", "21–24"]];

// A — light editorial
const A = `<!doctype html><html><head><meta charset="utf-8"><style>
@import url("https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Manrope:wght@500;600;700;800&display=swap");
${base}
body{background:#f4f0e8;color:#17151f;font-family:"Manrope",Arial,sans-serif;padding:72px}
header{display:flex;justify-content:space-between;align-items:center}
.tag{font:700 17px "Manrope";letter-spacing:.16em;text-transform:uppercase;color:#5b3fd6}
main{flex:1;display:flex;flex-direction:column;justify-content:center}
.eye{font:700 20px "Manrope";letter-spacing:.16em;text-transform:uppercase;color:#6c6878;margin-bottom:30px}
h1{font:800 104px/0.98 "Manrope";letter-spacing:-.045em}
h1 i{font:italic 400 124px/0.92 "Instrument Serif",serif;letter-spacing:-.02em;color:#5b3fd6;display:block;margin-top:14px}
p{font-size:30px;line-height:1.42;color:#4a4755;margin-top:38px;max-width:820px;font-weight:500}
.bar{display:grid;grid-template-columns:5fr 5fr 6fr 4fr 4fr;gap:8px;margin-top:8px}
.seg{border-top:8px solid #17151f;padding-top:14px}
.seg:first-child{border-color:#1f9d74}
.seg b{display:block;font:800 22px "Manrope";letter-spacing:-.01em}
.seg span{font:600 18px "Manrope";color:#6c6878}
.seg:first-child span{color:#1f9d74}
footer{display:flex;justify-content:space-between;align-items:center;margin-top:44px;font:600 21px "Manrope";color:#4a4755}
.cta{background:#17151f;color:#f4f0e8;border-radius:999px;padding:14px 26px;font-weight:700}
</style></head><body>
<header>${logo("#17151f", "#5b3fd6")}<span class="tag">New programme</span></header>
<main><div class="eye">24 weeks · Project-based · Beginner to advanced</div>
<h1>Learn to build AI.<i>And to sell<br>what you build.</i></h1>
<p>A six-month masterclass in AI agents, automations and full-stack AI applications, with the client and career skills to put them to work.</p></main>
<div class="bar">${phases.map((p, i) => `<div class="seg"><b>${p[0]}</b><span>Weeks ${p[1]}${i ? "" : " · Free"}</span></div>`).join("")}</div>
<footer><span>AI Engineering &amp; Automation Masterclass</span><span class="cta">Weeks 1–5 are free</span></footer>
</body></html>`;

// B — bold colour block
const B = `<!doctype html><html><head><meta charset="utf-8"><style>
@import url("https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@75..125,500..900&display=swap");
${base}
body{background:#5a2df0;color:#fff;font-family:"Archivo",Arial,sans-serif;padding:64px 64px 0}
header{display:flex;justify-content:space-between;align-items:center}
.tag{font:800 18px "Archivo";letter-spacing:.14em;text-transform:uppercase;background:#fff;color:#5a2df0;padding:10px 16px;border-radius:6px}
.ghost{position:absolute;right:-40px;top:120px;font:900 620px/0.8 "Archivo";font-stretch:80%;color:rgba(255,255,255,.07);letter-spacing:-.06em}
main{flex:1;display:flex;flex-direction:column;justify-content:center;position:relative}
h1{font:900 148px/0.9 "Archivo";font-stretch:82%;letter-spacing:-.035em;text-transform:uppercase}
h1 span{color:#d6ff3f}
p{font:500 30px/1.38 "Archivo";margin-top:36px;max-width:780px;color:#e6deff}
.stick{position:absolute;right:0;bottom:36px;transform:rotate(-7deg);background:#d6ff3f;color:#17151f;border-radius:18px;padding:20px 28px;text-align:center;box-shadow:10px 10px 0 #17151f}
.stick b{display:block;font:900 66px/0.95 "Archivo";font-stretch:82%;text-transform:uppercase;letter-spacing:-.02em}
.stick span{font:800 19px "Archivo";letter-spacing:.14em;text-transform:uppercase}
footer{margin:0 -64px;background:#17151f;padding:30px 64px;display:flex;justify-content:space-between;align-items:center;font:700 22px "Archivo"}
footer span:last-child{color:#d6ff3f;letter-spacing:.1em;text-transform:uppercase;font-size:19px}
</style></head><body>
<div class="ghost">24</div>
<header>${logo("#ffffff", "#d6ff3f")}<span class="tag">New programme</span></header>
<main><h1>Build AI.<br><span>Sell what<br>you build.</span></h1>
<p>A 24-week, project-based masterclass in AI agents, automations and full-stack AI applications.</p>
<div class="stick"><b>5 weeks<br>free</b><span>Start with the foundation</span></div></main>
<footer><span>AI Engineering &amp; Automation Masterclass</span><span>8 portfolio projects</span></footer>
</body></html>`;

// C — technical diagram
const nodes = [["Prompt", "Wk 1–2"], ["Automation", "Wk 3–5"], ["Agent + RAG", "Wk 6–10"], ["Full-stack app", "Wk 11–20"], ["Offer + pitch", "Wk 21–24"]];
const ny = i => 150 + i * 132;
const C = `<!doctype html><html><head><meta charset="utf-8"><style>
@import url("https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&family=Manrope:wght@600;700;800&display=swap");
${base}
body{background:#0a0c14;color:#eef0ff;font-family:"Manrope",Arial,sans-serif;padding:68px 72px 60px;
 background-image:linear-gradient(rgba(139,110,233,.09) 1px,transparent 1px),linear-gradient(90deg,rgba(139,110,233,.09) 1px,transparent 1px);background-size:54px 54px}
header{display:flex;justify-content:space-between;align-items:center}
.tag{font:500 18px "JetBrains Mono";color:#8f93ad}
main{flex:1;display:grid;grid-template-columns:1fr 400px;gap:20px;align-items:center}
.eye{font:500 20px "JetBrains Mono";color:#4fd6a8;margin-bottom:26px}
h1{font:800 66px/1.05 "Manrope";letter-spacing:-.04em;white-space:nowrap}
h1 em{font-style:normal;color:#b581ff}
p{font-size:26px;line-height:1.45;color:#b4b7cc;margin-top:28px;font-weight:600}
svg.d{width:400px;height:820px}
.n{fill:#141726;stroke:#8b6ee9;stroke-width:2}
.n.g{stroke:#4fd6a8}
.nt{font:700 25px "Manrope";fill:#eef0ff}
.nw{font:500 17px "JetBrains Mono";fill:#8f93ad}
.e{stroke:#8b6ee9;stroke-width:2.5;stroke-dasharray:3 9;stroke-linecap:round}
footer{display:flex;justify-content:space-between;align-items:center;border-top:1.5px solid #262a40;padding-top:26px;font:600 21px "Manrope";color:#b4b7cc}
.cta{font:700 19px "JetBrains Mono";color:#0a0c14;background:#4fd6a8;border-radius:8px;padding:13px 20px}
</style></head><body>
<header>${rawLogo}<span class="tag">// new programme</span></header>
<main><div><div class="eye">$ 24 weeks · 8 projects</div>
<h1>Learn to build AI.<br><em>And to sell<br>what you build.</em></h1>
<p>A project-based masterclass in AI agents, automations and full-stack AI applications.</p></div>
<svg class="d" viewBox="0 0 400 820">
${nodes.map((n, i) => `${i ? `<line class="e" x1="200" y1="${ny(i) - 44}" x2="200" y2="${ny(i) - 4}"/><path d="M192 ${ny(i) - 12} L200 ${ny(i) - 1} L208 ${ny(i) - 12}" fill="none" stroke="#b581ff" stroke-width="2.5"/>` : ""}
<rect class="n${i < 2 ? " g" : ""}" x="40" y="${ny(i)}" width="320" height="86" rx="14"/>
<text class="nt" x="64" y="${ny(i) + 38}">${n[0]}</text><text class="nw" x="64" y="${ny(i) + 66}">${n[1]}${i < 2 ? " · free" : ""}</text>
<circle cx="332" cy="${ny(i) + 43}" r="6" fill="${i < 2 ? "#4fd6a8" : "#b581ff"}"/>`).join("")}
</svg></main>
<footer><span>AI Engineering &amp; Automation Masterclass</span><span class="cta">weeks 1–5: free</span></footer>
</body></html>`;

for (const [name, html] of [["option-a-light-editorial", A], ["option-b-bold-block", B], ["option-c-technical-diagram", C]]) {
  const f = join(out, `${name}.html`);
  writeFileSync(f, html);
  execFileSync(CHROME, ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
    "--window-size=1080,1350", "--virtual-time-budget=6000", `--screenshot=${join(out, `${name}.png`)}`, pathToFileURL(f).href], { stdio: "ignore" });
  console.log("rendered", name);
}
