// Generates the masterclass campaign graphics as HTML, then renders PNGs with headless Chrome.
// Run: node marketing/masterclass/build-graphics.mjs
import { mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const htmlDir = join(here, "graphics", "html");
const pngDir = join(here, "graphics", "png");
mkdirSync(htmlDir, { recursive: true });
mkdirSync(pngDir, { recursive: true });

const W = 1080;
const H = 1350;
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PROGRAMME = "AI Engineering &amp; Automation Masterclass";

const logo = readFileSync(join(here, "..", "..", "frontend", "public", "logo.svg"), "utf8");

const css = `
@import url("https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap");
:root{
  --bg:#0e0f17; --panel:#181a27; --panel2:#1f2132; --line:#2c2f45;
  --ink:#f5f3ff; --muted:#a3a5ba; --purple:#8b6ee9; --violet:#b581ff; --lav:#e3d9ff;
  --green:#4fd6a8; --amber:#ffc56b;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:${W}px;height:${H}px;overflow:hidden}
body{
  background:
    radial-gradient(900px 620px at 88% -6%, rgba(149,75,255,.34), transparent 62%),
    radial-gradient(700px 560px at -8% 104%, rgba(119,96,223,.26), transparent 60%),
    var(--bg);
  color:var(--ink); font-family:"DM Sans","Avenir Next",Arial,sans-serif;
  -webkit-font-smoothing:antialiased; position:relative;
  display:flex; flex-direction:column; padding:68px 72px 60px;
}
body::before{content:"";position:absolute;inset:0;
  background-image:radial-gradient(rgba(255,255,255,.075) 1.4px, transparent 1.6px);
  background-size:36px 36px;
  -webkit-mask-image:linear-gradient(160deg,#000 0%,transparent 55%);
  mask-image:linear-gradient(160deg,#000 0%,transparent 55%);}
body>*{position:relative}
h1,h2,h3,.display{font-family:"Manrope","Avenir Next",Arial,sans-serif}
header{display:flex;align-items:center;justify-content:space-between}
header svg{height:30px;width:auto}
.tag{font:700 17px "Manrope";letter-spacing:.16em;text-transform:uppercase;color:var(--lav);
  border:1.5px solid rgba(181,129,255,.5);border-radius:999px;padding:9px 18px;background:rgba(139,110,233,.12)}
main{flex:1;display:flex;flex-direction:column;justify-content:center;min-height:0}
footer{display:flex;align-items:center;justify-content:space-between;gap:24px;
  border-top:1.5px solid var(--line);padding-top:26px;font-size:21px;color:var(--muted)}
footer b{color:var(--ink);font-weight:600}
.cta{font:700 20px "Manrope";color:#0e0f17;background:var(--green);border-radius:999px;padding:13px 24px;white-space:nowrap}
.eyebrow{font:700 21px "Manrope";letter-spacing:.18em;text-transform:uppercase;color:var(--violet);margin-bottom:26px}
h1{font-weight:800;font-size:92px;line-height:1.03;letter-spacing:-.035em}
h1 em{font-style:normal;background:linear-gradient(95deg,#e3d9ff,#b581ff 55%,#954bff);-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{font-size:31px;line-height:1.4;color:#c9cbdc;margin-top:30px;max-width:860px}
.chips{display:flex;flex-wrap:wrap;gap:14px;margin-top:40px}
.chip{font:600 23px "Manrope";padding:13px 22px;border-radius:14px;background:var(--panel2);border:1.5px solid var(--line);color:var(--lav)}
.free{color:var(--green)} .paid{color:var(--amber)}
.pill{font:800 15px "Manrope";letter-spacing:.14em;text-transform:uppercase;border-radius:8px;padding:6px 11px}
.pill.free{background:rgba(79,214,168,.14);border:1.5px solid rgba(79,214,168,.5)}
.pill.paid{background:rgba(255,197,107,.12);border:1.5px solid rgba(255,197,107,.45)}
.card{background:var(--panel);border:1.5px solid var(--line);border-radius:22px}
.num{font:800 20px "Manrope";color:var(--violet);letter-spacing:.08em}
`;

const page = (tag, body, cta = "Free weeks 1–5 · Starts December 1") => `<!doctype html><html><head><meta charset="utf-8"><style>${css}</style></head><body>
<header>${logo}<span class="tag">${tag}</span></header>
<main>${body}</main>
<footer><span><b>${PROGRAMME}</b></span><span class="cta">${cta}</span></footer>
</body></html>`;

const cards = [];
const add = (name, tag, body, cta) => cards.push({ name, html: page(tag, body, cta) });

// 01 — launch announcement
add("01-launch", "New programme", `
<div class="eyebrow">24 weeks · Project-based · Beginner to advanced</div>
<h1>Learn to build AI.<br><em>And to sell<br>what you build.</em></h1>
<p class="sub">A six-month masterclass in AI agents, automations and full-stack AI applications, with the client and career skills to put them to work.</p>
<div class="chips"><span class="chip">8 portfolio projects</span><span class="chip">Live teaching + live coding</span><span class="chip">Weekly mentorship</span></div>
`);

// 02 — roadmap
const phases = [
  ["Foundation", "Weeks 1–5", "free", "AI fundamentals, prompting, APIs, AI-assisted coding and n8n."],
  ["Professional Core", "Weeks 6–10", "paid", "Python, APIs, LLM development, agents, RAG and automation."],
  ["Full-Stack AI", "Weeks 11–16", "paid", "FastAPI, databases, Next.js, authentication, deployment and voice AI."],
  ["Advanced Systems", "Weeks 17–20", "paid", "Production RAG, multi-agent systems, SaaS and integrations."],
  ["Business & Career", "Weeks 21–24", "paid", "Selling AI, client acquisition, freelancing, remote jobs and capstone."],
];
add("02-roadmap", "The roadmap", `
<style>
.rm h2{font-size:62px;font-weight:800;letter-spacing:-.03em;line-height:1.05;margin-bottom:38px}
.tl{position:relative;display:flex;flex-direction:column;gap:16px}
.tl::before{content:"";position:absolute;left:29px;top:30px;bottom:30px;width:3px;background:linear-gradient(var(--green),var(--purple) 22%,var(--violet))}
.row{display:grid;grid-template-columns:60px 1fr;gap:22px;align-items:center}
.dot{width:60px;height:60px;border-radius:50%;background:var(--bg);border:3px solid var(--purple);display:grid;place-items:center;font:800 25px "Manrope";color:var(--lav);z-index:1}
.row:first-child .dot{border-color:var(--green);color:var(--green)}
.box{padding:20px 26px}
.top{display:flex;align-items:center;gap:14px;margin-bottom:7px}
.top h3{font-size:31px;font-weight:800;letter-spacing:-.02em}
.wk{font:600 20px "Manrope";color:var(--muted);margin-left:auto}
.box p{font-size:22.5px;line-height:1.35;color:#c1c3d6}
</style>
<div class="rm"><h2>From first prompt<br>to <em style="font-style:normal;color:var(--violet)">capstone demo</em> in 24 weeks</h2>
<div class="tl">${phases.map((p, i) => `<div class="row"><div class="dot">${i + 1}</div><div class="card box"><div class="top"><h3>${p[0]}</h3><span class="pill ${p[2]}">${p[2]}</span><span class="wk">${p[1]}</span></div><p>${p[3]}</p></div></div>`).join("")}</div></div>
`);

// 03 — free foundation
const freeWeeks = [
  ["Understanding AI & the modern AI stack", "AI Research Assistant"],
  ["Prompting, context & AI-assisted building", "AI Business Assistant"],
  ["n8n fundamentals", "Email & Admin Automation"],
  ["APIs, webhooks & AI in n8n", "Lead Enrichment Workflow"],
  ["Business automation & showcase", "AI Lead Qualification & Follow-up System"],
];
add("03-free-foundation", "Free foundation", `
<style>
.big{font:800 150px/0.95 "Manrope";letter-spacing:-.05em}
.big span{color:var(--green)}
.lead{font-size:29px;color:#c9cbdc;margin:22px 0 34px;line-height:1.38;max-width:860px}
.wkrow{display:grid;grid-template-columns:118px 1fr;align-items:center;padding:19px 26px;border-bottom:1.5px solid var(--line)}
.wkrow:last-child{border-bottom:0}
.wkrow .w{font:800 19px "Manrope";letter-spacing:.12em;color:var(--green);text-transform:uppercase}
.wkrow h3{font-size:26px;font-weight:700;letter-spacing:-.01em}
.wkrow p{font-size:21px;color:var(--muted);margin-top:3px}
</style>
<div class="big">5 weeks. <span>Free.</span></div>
<p class="lead">Starts December 1. Start with the foundation at no cost. Five weeks, five working projects, then decide whether the full programme is for you.</p>
<div class="card">${freeWeeks.map((w, i) => `<div class="wkrow"><span class="w">Week ${i + 1}</span><div><h3>${w[0]}</h3><p>You build: ${w[1]}</p></div></div>`).join("")}</div>
`, "Register for the free foundation");

// 04 — weekly rhythm
const days = [
  ["Mon", "Recorded lessons", "Notes and practice tasks"],
  ["Tue", "Live teaching", "Concepts, demos and Q&amp;A"],
  ["Wed", "Live coding", "Build a project feature"],
  ["Thu", "Independent assignment", "Submit a project milestone"],
  ["Fri", "Review & mentorship", "Feedback, fixes and next steps"],
];
add("04-weekly-rhythm", "How it runs", `
<style>
.wr h2{font-size:70px;font-weight:800;letter-spacing:-.035em;line-height:1.04}
.wr .lead{font-size:28px;color:#c9cbdc;margin:20px 0 38px}
.day{display:grid;grid-template-columns:128px 1fr;gap:0;margin-bottom:14px;overflow:hidden}
.day .d{display:grid;place-items:center;font:800 32px "Manrope";background:linear-gradient(140deg,rgba(139,110,233,.42),rgba(149,75,255,.16));color:var(--lav);letter-spacing:.02em}
.day .t{padding:22px 28px}
.day h3{font-size:30px;font-weight:800;letter-spacing:-.02em}
.day p{font-size:22.5px;color:var(--muted);margin-top:4px}
</style>
<div class="wr"><h2>One week,<br>five clear steps</h2>
<p class="lead">Plan for 8–12 hours a week. Every week ends with something that works.</p>
${days.map(d => `<div class="card day"><div class="d">${d[0]}</div><div class="t"><h3>${d[1]}</h3><p>${d[2]}</p></div></div>`).join("")}</div>
`);

// 05 — build + sell
add("05-build-and-sell", "Why this one", `
<style>
.bs h2{font-size:66px;font-weight:800;letter-spacing:-.035em;line-height:1.06;margin-bottom:16px}
.bs .lead{font-size:28px;color:#c9cbdc;line-height:1.4;margin-bottom:36px;max-width:880px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.col{padding:30px 30px 26px}
.col h3{font-size:42px;font-weight:800;letter-spacing:-.03em;margin-bottom:6px}
.col .k{font:700 17px "Manrope";letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin-bottom:20px}
.col li{list-style:none;font-size:24px;line-height:1.3;padding:13px 0;border-top:1.5px solid var(--line);color:#dcdcec}
.col.b h3{color:var(--violet)} .col.s h3{color:var(--green)}
.col.s{border-color:rgba(79,214,168,.4)}
</style>
<div class="bs"><h2>Most courses stop at the build.<br>This one doesn't.</h2>
<p class="lead">A working demo is half the job. You also learn how to find the customer, price the work and close it.</p>
<div class="cols">
<div class="card col b"><h3>Build</h3><div class="k">Weeks 1–20</div><ul><li>n8n automations with APIs and webhooks</li><li>Agents and RAG applications</li><li>FastAPI, Postgres and Next.js</li><li>Deployed, tested, documented</li></ul></div>
<div class="card col s"><h3>Sell</h3><div class="k">Weeks 21–24</div><ul><li>Pick a niche and package an offer</li><li>Run discovery calls and demos</li><li>Scope, price and write proposals</li><li>Portfolio, CV and client pipeline</li></ul></div>
</div></div>
`);

// 06–10 — phase cards
const phaseDetail = [
  ["Free Foundation", "Weeks 1–5", "free", [
    ["1", "Understanding AI & the modern AI stack", "AI Research Assistant"],
    ["2", "Prompting, context & AI-assisted building", "AI Business Assistant"],
    ["3", "n8n fundamentals", "Email & Admin Automation"],
    ["4", "APIs, webhooks & AI in n8n", "Lead Enrichment Workflow"],
    ["5", "Business automation & foundation showcase", "AI Lead Qualification & Follow-up System"]]],
  ["Professional AI Engineering Core", "Weeks 6–10", "paid", [
    ["6", "Python foundations for AI engineers", "Python Lead Manager"],
    ["7", "Python APIs, web data & async", "Lead Research & Enrichment App"],
    ["8", "LLM application development", "AI Business Assistant in Python"],
    ["9", "AI agents & tool use", "AI Research Agent"],
    ["10", "RAG & multi-agent foundations", "Multi-Agent Business Workflow"]]],
  ["Full-Stack AI Engineering", "Weeks 11–16", "paid", [
    ["11", "Backend development with FastAPI", "AI CRM Backend"],
    ["12", "Databases & authentication", "CRM Data Layer"],
    ["13", "Frontend development with Next.js", "CRM Frontend"],
    ["14", "Full-stack integration", "Full-Stack AI CRM"],
    ["15", "Deployment, Docker & production basics", "Deployed AI CRM"],
    ["16", "Voice AI & conversational interfaces", "AI Voice Receptionist"]]],
  ["Advanced AI Systems", "Weeks 17–20", "paid", [
    ["17", "Production RAG & knowledge assistants", "Company Knowledge Assistant"],
    ["18", "Multi-agent business systems", "Business Operations Agent System"],
    ["19", "SaaS architecture & productisation", "AI SaaS MVP"],
    ["20", "Integrations, reliability & quality", "Integrated Business Automation Platform"]]],
  ["Business & Career Accelerator", "Weeks 21–24", "paid", [
    ["21", "Learn to sell AI solutions", "Niche, offer, proposal and pricing sheet"],
    ["22", "Prospecting, outreach & demonstrations", "Prospect list, outreach campaign and demo video"],
    ["23", "Freelancing & remote job readiness", "Portfolio, CV, GitHub profile and case studies"],
    ["24", "Capstone, demo day & graduation", "Capstone project, documentation and sales plan"]]],
];
phaseDetail.forEach((p, i) => {
  const dense = p[3].length > 5;
  add(`${String(6 + i).padStart(2, "0")}-phase-${i + 1}`, `Phase ${i + 1} of 5`, `
<style>
.ph .hd{display:flex;align-items:flex-end;gap:30px;margin-bottom:${dense ? 30 : 40}px}
.ph .n{font:800 ${dense ? 190 : 220}px/0.8 "Manrope";letter-spacing:-.06em;background:linear-gradient(160deg,#e3d9ff,#954bff);-webkit-background-clip:text;background-clip:text;color:transparent}
.ph .meta{display:flex;align-items:center;gap:14px;margin-bottom:14px}
.ph .meta span.w{font:700 22px "Manrope";letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.ph h2{font-size:${p[0].length > 26 ? 50 : 58}px;font-weight:800;letter-spacing:-.035em;line-height:1.05}
.wk{display:grid;grid-template-columns:76px 1fr;align-items:center;padding:${dense ? 15 : 21}px 26px;border-bottom:1.5px solid var(--line)}
.wk:last-child{border-bottom:0}
.wk .w{font:800 34px "Manrope";color:var(--violet)}
.wk h3{font-size:${dense ? 25 : 27}px;font-weight:700;letter-spacing:-.01em}
.wk p{font-size:${dense ? 20 : 21.5}px;color:var(--muted);margin-top:3px}
.wk p b{color:var(--lav);font-weight:500}
</style>
<div class="ph"><div class="hd"><div class="n">${i + 1}</div><div><div class="meta"><span class="w">${p[1]}</span><span class="pill ${p[2]}">${p[2]}</span></div><h2>${p[0]}</h2></div></div>
<div class="card">${p[3].map(w => `<div class="wk"><span class="w">${w[0]}</span><div><h3>${w[1]}</h3><p>${i === 4 ? "You leave with" : "You build"}: <b>${w[2]}</b></p></div></div>`).join("")}</div></div>
`);
});

// 11–18 — portfolio project cards
const projects = [
  ["AI Lead Generation System", "Captures a lead, enriches its details, qualifies it and follows up.", ["Lead research", "n8n", "APIs", "Qualification", "Follow-up"]],
  ["AI Customer Support Agent", "Answers support questions from your documents and escalates to a human when it should.", ["Prompting", "Retrieval", "Escalation", "Support workflows"]],
  ["AI Sales Agent", "Qualifies leads in conversation, updates the CRM and books appointments.", ["Qualification", "Conversation design", "CRM updates", "Appointments"]],
  ["AI SaaS Dashboard", "A deployed full-stack product: frontend, backend, database and an AI feature.", ["Next.js", "FastAPI", "Database", "Authentication", "Deployment"]],
  ["AI Voice Receptionist", "Handles a defined set of enquiries by voice and routes requests appropriately.", ["Voice APIs", "Conversation flow", "Integrations", "Human handoff"]],
  ["Company Knowledge Assistant", "Answers questions over a controlled knowledge base, with source references.", ["Ingestion", "Embeddings", "Vector search", "RAG", "Citations"]],
  ["Agentic Operations System", "Automates a bounded process across multiple business functions.", ["Tool use", "Orchestration", "Approvals", "Monitoring"]],
  ["Business Automation Platform", "Connects multiple workflows into one coherent business solution.", ["End-to-end architecture", "Integrations", "Product thinking"]],
];
projects.forEach((p, i) => {
  add(`${String(11 + i).padStart(2, "0")}-project-${i + 1}`, "Portfolio project", `
<style>
.pj .count{display:flex;gap:10px;margin-bottom:34px}
.pj .count i{width:54px;height:8px;border-radius:8px;background:var(--line)}
.pj .count i.on{background:linear-gradient(90deg,var(--purple),var(--violet))}
.pj .k{font:700 22px "Manrope";letter-spacing:.16em;text-transform:uppercase;color:var(--violet);margin-bottom:18px}
.pj h2{font-size:86px;font-weight:800;letter-spacing:-.04em;line-height:1.02}
.pj .desc{font-size:31px;line-height:1.4;color:#c9cbdc;margin:28px 0 44px;max-width:860px}
.pj .lbl{font:700 18px "Manrope";letter-spacing:.16em;text-transform:uppercase;color:var(--muted);margin-bottom:18px}
.flow{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.node{display:flex;align-items:center;gap:16px;font:700 27px "Manrope";padding:22px 24px;border-radius:16px;background:var(--panel);border:1.5px solid var(--line);color:var(--lav)}
.node::before{content:"";flex:none;width:14px;height:14px;border-radius:4px;background:linear-gradient(135deg,var(--violet),#954bff)}
.node.wide{grid-column:1/-1}
</style>
<div class="pj"><div class="count">${projects.map((_, j) => `<i class="${j <= i ? "on" : ""}"></i>`).join("")}</div>
<div class="k">Project ${i + 1} of 8</div><h2>${p[0]}</h2><p class="desc">${p[1]}</p>
<div class="lbl">Skills it proves</div>
<div class="flow">${p[2].map((s, j) => `<span class="node${p[2].length % 2 && j === p[2].length - 1 ? " wide" : ""}">${s}</span>`).join("")}</div></div>
`);
});

// 19 — who it's for + the honest note
const who = [
  ["Beginners", "No coding background needed. The foundation starts from zero."],
  ["Developers", "Add agents, RAG and production AI to what you already build."],
  ["Career switchers", "Leave with a portfolio, a CV and a plan for the next 90 days."],
  ["Aspiring automation engineers", "Learn to scope, price and deliver work for real businesses."],
];
add("19-who-its-for", "Who it's for", `
<style>
.wh h2{font-size:70px;font-weight:800;letter-spacing:-.035em;line-height:1.05;margin-bottom:36px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.g{padding:28px}
.g h3{font-size:31px;font-weight:800;letter-spacing:-.02em;margin:10px 0 10px;line-height:1.15}
.g p{font-size:23px;line-height:1.38;color:#c1c3d6}
.note{margin-top:22px;padding:26px 30px;border-color:rgba(181,129,255,.5);background:rgba(139,110,233,.1)}
.note h3{font-size:27px;font-weight:800;margin-bottom:6px}
.note p{font-size:23px;line-height:1.4;color:#c9cbdc}
</style>
<div class="wh"><h2>Built for people<br>who want to <em style="font-style:normal;color:var(--violet)">ship</em></h2>
<div class="grid">${who.map((w, i) => `<div class="card g"><span class="num">0${i + 1}</span><h3>${w[0]}</h3><p>${w[1]}</p></div>`).join("")}</div>
<div class="card note"><h3>The honest part</h3><p>No guaranteed jobs, clients or income. What you get is skills, working projects and honest feedback.</p></div></div>
`);

for (const c of cards) {
  const file = join(htmlDir, `${c.name}.html`);
  writeFileSync(file, c.html);
  execFileSync(CHROME, [
    "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
    `--window-size=${W},${H}`, "--virtual-time-budget=6000",
    `--screenshot=${join(pngDir, `${c.name}.png`)}`, pathToFileURL(file).href,
  ], { stdio: "ignore" });
  console.log("rendered", c.name);
}
