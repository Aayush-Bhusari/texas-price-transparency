// Renders the site from the JSON files exported by `pricetx export` (and `pricetx eval` for the Q&A).
// Every number is computed from the data, never typed in by hand.
// All data text goes in through textContent (never innerHTML), so file contents cannot inject markup.

const NUM = new Intl.NumberFormat("en-US");
const money = (v) => "$" + NUM.format(Math.round(v));
const times = (v) => (v >= 10 ? String(Math.round(v)) : v.toFixed(1));
const $ = (selector) => document.querySelector(selector);
const DEFAULT_NETWORK = "blue_choice_ppo";
const EXAMPLE_PROCEDURE = "74177";
const ALL_TEXAS = "All Texas";
const MIN_STAR_GROUP = 5;
const MAX_SUGGESTIONS = 8;
const FINDINGS_SHOWN = 10;
const POPULAR = ["73721", "45378", "80053", "77067", "99203", "59400", "470"];
const QA_FEATURED_KINDS = ["price", "comparison", "cheapest_network", "refuse", "sql"];

const SHORT_METRO = {
  "Dallas-Fort Worth-Arlington, TX": "Dallas-Fort Worth",
  "Houston-Pasadena-The Woodlands, TX": "Houston",
  "Austin-Round Rock-San Marcos, TX": "Austin",
  "San Antonio-New Braunfels, TX": "San Antonio",
  "McAllen-Edinburg-Mission, TX": "McAllen",
  "El Paso, TX": "El Paso",
  "Non-metro": "Rural Texas",
};
const shortMetro = (m) => (m === ALL_TEXAS ? "all of Texas" : SHORT_METRO[m] ?? m.split(",")[0]);

const CATEGORY_NAMES = {
  imaging: "Imaging", lab: "Lab test", surgery: "Procedure or surgery",
  maternity: "Pregnancy and delivery", therapy: "Therapy", visit: "Office visit", inpatient: "Hospital stay",
};

// Everyday words people type, so "blood work" or "knee mri" find the right procedure.
const EVERYDAY_WORDS = {
  74177: "cat scan belly stomach abdominal", 70450: "cat scan brain", 72193: "cat scan hip",
  77066: "breast", 77065: "breast", 77067: "breast", 93000: "ekg heart test",
  70553: "head", 73721: "leg", 72148: "spine", 95810: "sleep apnea",
  76805: "baby sonogram", 76830: "pelvic sonogram", 76700: "belly stomach sonogram", 72110: "xray spine",
  216: "heart valve bypass", 470: "joint", 473: "spine", 460: "spine",
  743: "hysterectomy", 80048: "blood work bmp", 85610: "blood inr", 85730: "blood",
  80061: "blood work lipid", 85027: "blood work cbc", 85025: "blood work cbc", 80053: "blood work cmp",
  80069: "blood renal", 80076: "blood", 84154: "blood", 84153: "blood", 80055: "blood pregnancy",
  84443: "blood", 81001: "urinalysis", 81003: "urinalysis", 81000: "urinalysis", 81002: "urinalysis",
  59510: "baby birth c section", 59610: "baby birth vbac", 59400: "baby birth normal",
  66984: "eye", 45378: "colon", 45380: "colon", 45385: "colon", 45391: "colon",
  47562: "gall bladder", 49505: "groin", 29881: "scope", 66821: "eye yag",
  93452: "heart cath cardiac", 62322: "shot steroid back pain", 62323: "shot steroid back pain",
  64483: "shot steroid back pain", 55866: "prostatectomy", 19120: "lumpectomy",
  29826: "scope", 42820: "tonsillectomy adenoids", 43235: "egd stomach scope", 43239: "egd stomach scope",
  90847: "counseling", 90846: "counseling", 90853: "counseling", 97110: "pt rehab",
  90832: "counseling mental health therapist", 90834: "counseling mental health therapist",
  90837: "counseling mental health therapist", 99205: "doctor appointment", 99203: "doctor appointment",
  99204: "doctor appointment", 99385: "physical annual exam", 99386: "physical annual exam",
  99243: "doctor appointment", 99244: "doctor appointment",
};

// Order and names of the groups when browsing every procedure.
const GROUPS = [
  ["visit", "Office visits"], ["lab", "Lab tests"], ["imaging", "Imaging"], ["surgery", "Procedures and surgery"],
  ["maternity", "Pregnancy and delivery"], ["therapy", "Therapy"], ["inpatient", "Hospital stays"],
];

const WHO = {
  imaging: "hospitals", inpatient: "hospitals", maternity: "hospitals",
  lab: "hospitals and labs", surgery: "hospitals and surgery centers",
};

const NOTES = {
  inpatient: "A whole hospital stay paid as one flat amount.",
  imaging: "Hospital prices, before the radiologist's fee.",
  lab: "Prices paid to hospitals and independent labs.",
  surgery: "The facility fee. The surgeon is paid separately.",
  maternity: "The hospital's fee for the delivery. The obstetrician is paid separately.",
};

// What the visitor is looking at; kept in the address bar so a view can be shared as a link.
const state = { code: EXAMPLE_PROCEDURE, network: DEFAULT_NETWORK, area: ALL_TEXAS };

const cache = new Map();
function load(path) {
  if (!cache.has(path)) {
    cache.set(path, fetch(`data/${path}`).then((r) => {
      if (!r.ok) throw new Error(`${path} (${r.status})`);
      return r.json();
    }));
  }
  return cache.get(path);
}

function h(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key === "style") Object.assign(node.style, value);
    else node.setAttribute(key, value);
  }
  node.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  return node;
}

// Makes a row act like a button: mouse, Enter and Space all work, and it shows keyboard focus.
function clickable(node, label, onSelect) {
  node.classList.add("clickable");
  node.setAttribute("role", "button");
  node.setAttribute("tabindex", "0");
  node.setAttribute("aria-label", label);
  node.addEventListener("click", onSelect);
  node.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelect();
    }
  });
  return node;
}

function median(values) {
  const s = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!s.length) return NaN;
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function fillSelect(select, options, value) {
  select.replaceChildren(...options.map(([v, label]) => h("option", { value: v }, label)));
  if (options.some(([v]) => v === value)) select.value = value;
}

function readHash(procedures, networks, areas) {
  const params = new URLSearchParams(location.hash.slice(1));
  if (procedures.some((p) => p.code === params.get("procedure"))) state.code = params.get("procedure");
  if (networks.has(params.get("network"))) state.network = params.get("network");
  if (areas.includes(params.get("area"))) state.area = params.get("area");
}

function writeHash() {
  const params = new URLSearchParams({ procedure: state.code, network: state.network, area: state.area });
  history.replaceState(null, "", `#${params}`);
}

// ---- search ------------------------------------------------------------------------------

const words = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim().split(" ").filter(Boolean);

function searchIndex(procedures) {
  return procedures.map((p) => ({
    p,
    label: words(p.label),
    all: words(`${p.label} ${EVERYDAY_WORDS[p.code] ?? ""} ${CATEGORY_NAMES[p.category] ?? ""}`),
  }));
}

// Every typed word must start some word of the procedure; words can come in any order.
function search(index, text) {
  const typed = words(text);
  if (!typed.length) return [];
  const starts = (list, t) => list.some((w) => w.startsWith(t));
  return index
    .filter((e) => typed.every((t) => starts(e.all, t)))
    .map((e) => ({ p: e.p, score: typed.filter((t) => starts(e.label, t)).length }))
    .sort((a, b) => b.score - a.score || a.p.label.length - b.p.label.length)
    .slice(0, MAX_SUGGESTIONS)
    .map((r) => r.p);
}

function setupSearch(procedures, onPick) {
  const input = $("#procedure");
  const list = $("#procedure-list");
  const index = searchIndex(procedures);
  const popular = POPULAR.map((c) => procedures.find((p) => p.code === c)).filter(Boolean);
  let options = [];
  let active = -1;

  const current = () => procedures.find((p) => p.code === state.code);
  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  };
  const highlight = (i) => {
    active = i;
    list.querySelectorAll('[role="option"]').forEach((li, j) => li.setAttribute("aria-selected", String(j === i)));
    if (i >= 0) input.setAttribute("aria-activedescendant", `option-${i}`);
  };
  const choose = (p) => {
    input.value = p.label;
    close();
    input.blur();  // done typing: closes the phone keyboard, and the next click starts a fresh search
    if (p.code !== state.code) onPick(p.code);
  };
  // Nothing typed yet: popular searches first, then every procedure grouped by type, so people can browse.
  const browseGroups = () => [
    ["Popular searches", popular],
    ...GROUPS
      .map(([cat, name]) => [name, procedures.filter((p) => p.category === cat && !popular.includes(p))])
      .filter(([, items]) => items.length),
  ];
  const open = () => {
    const typed = input.value.trim();
    const browsing = !typed || typed === current()?.label;
    const groups = browsing ? browseGroups() : [[null, search(index, typed)]];
    options = groups.flatMap(([, items]) => items);
    let i = 0;
    const optionItem = (p) => {
      const li = h("li", { id: `option-${i++}`, role: "option", "aria-selected": "false" },
        h("span", {}, p.label), browsing ? null : h("span", { class: "muted" }, CATEGORY_NAMES[p.category] ?? ""));
      li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(p); });
      return li;
    };
    list.replaceChildren(...(options.length
      ? groups.flatMap(([name, items]) => [
        name ? h("li", { class: "list-heading", role: "presentation" }, name) : null,
        ...items.map(optionItem),
      ]).filter(Boolean)
      : [h("li", { class: "list-empty", role: "presentation" }, "No match. Try a simpler word, like MRI, blood or visit.")]));
    list.hidden = false;
    list.scrollTop = 0;
    input.setAttribute("aria-expanded", "true");
    highlight(options.length ? 0 : -1);
  };

  input.addEventListener("focus", () => { input.select(); open(); });
  input.addEventListener("click", () => { if (list.hidden) { input.select(); open(); } });
  input.addEventListener("input", open);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (list.hidden) open();
      else if (options.length) {
        const step = e.key === "ArrowDown" ? 1 : -1;
        highlight((active + step + options.length) % options.length);
        document.getElementById(`option-${active}`)?.scrollIntoView({ block: "nearest" });
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (!list.hidden && options[active]) choose(options[active]);
    } else if (e.key === "Escape") {
      input.value = current().label;
      close();
    }
  });
  input.addEventListener("blur", () => {
    close();
    input.value = current().label;  // unfinished text: keep showing the procedure on screen
  });
}

// ---- the answer ----------------------------------------------------------------------------

function rangeTrack(m, max) {
  const pct = (v) => `${(v / max) * 100}%`;
  return h("div", {
    class: "track",
    title: `Low end ${money(m.p10)}, middle half ${money(m.p25)} to ${money(m.p75)}, typical ${money(m.p50)}, high end ${money(m.p90)}`,
  },
  h("div", { class: "span outer", style: { left: pct(m.p10), width: pct(m.p90 - m.p10) } }),
  h("div", { class: "span inner", style: { left: pct(m.p25), width: pct(m.p75 - m.p25) } }),
  h("div", { class: "median", style: { left: pct(m.p50) } }));
}

function renderAnswer(proc, detail, findings, networkNames) {
  const plan = networkNames.get(state.network);
  const mine = detail.metros.filter((m) => m.network === state.network);
  const row = mine.find((m) => m.metro === state.area) ?? mine.find((m) => m.metro === ALL_TEXAS);
  const professional = proc.compare_class === "professional";
  const who = professional ? "doctors" : WHO[proc.category] ?? "providers";

  if (!row) {
    $("#answer").replaceChildren(h("h2", {}, proc.label),
      h("p", { class: "summary" }, `Not enough ${plan} prices for this procedure. Try another plan.`));
    return;
  }
  const fellBack = row.metro !== state.area;
  const comparison = findings.find((f) => f.code === proc.code && f.network === state.network);
  $("#answer").replaceChildren(...[
    h("h2", {}, proc.label),
    h("p", { class: "answer-price" }, money(row.p50)),
    h("p", { class: "answer-label" }, `typical price paid to ${who} on ${plan} in ${shortMetro(row.metro)}`),
    h("div", { class: "answer-range" },
      rangeTrack(row, row.p90 * 1.05),
      h("div", { class: "range-ends" },
        h("span", {}, h("strong", {}, money(row.p10)), " low end"),
        h("span", {}, "high end ", h("strong", {}, money(row.p90))))),
    h("p", { class: "summary" },
      `Most ${who} are paid between ${money(row.p10)} and ${money(row.p90)}, based on ${NUM.format(row.businesses)} providers. `
      + `The highest-priced are paid ${times(row.spread)} times what the lowest-priced are.`),
    fellBack ? h("p", { class: "muted small" }, `Too few providers in ${shortMetro(state.area)} for this plan, so this shows all of Texas.`) : null,
    comparison
      ? h("p", { class: "cheaper" },
        `Cheaper option: ${comparison.compared_with.toLowerCase()}s are typically paid ${money(comparison.other_median)} for this across Texas. `
        + `Hospitals are paid ${times(comparison.ratio)} times as much.`)
      : null,
    h("p", { class: "muted small" },
      `${professional ? "Doctor fees across all providers." : NOTES[proc.category] ?? ""} These are amounts the insurer pays, not your out-of-pocket cost.`),
  ].filter(Boolean));
}

function renderNetworks(detail, networkNames, onSelect) {
  let rows = detail.metros.filter((m) => m.metro === state.area);
  if (rows.length < 2) rows = detail.metros.filter((m) => m.metro === ALL_TEXAS);
  rows.sort((a, b) => a.p50 - b.p50);
  const max = Math.max(...rows.map((r) => r.p50));
  $("#network-chart").replaceChildren(...rows.map((r, i) => clickable(
    h("div", { class: `net-row${r.network === state.network ? " active" : ""}` },
      h("div", { class: "range-label" }, networkNames.get(r.network)),
      h("div", { class: "track" }, h("div", { class: "net-bar", style: { width: `${(r.p50 / max) * 100}%` } })),
      h("div", { class: "range-values" }, `typical ${money(r.p50)}`,
        i === 0 && rows.length > 1 ? h("span", { class: "muted" }, ", lowest") : null)),
    `Switch to ${networkNames.get(r.network)}`,
    () => onSelect(r.network))));
}

function renderMetros(detail, areas, onSelect) {
  const metros = detail.metros.filter((m) => m.network === state.network);
  const max = Math.max(...metros.map((m) => m.p90));
  $("#metro-chart").replaceChildren(...metros.map((m) => {
    const row = h("div", { class: `range${m.metro === state.area ? " active" : ""}` },
      h("div", { class: "range-label" }, m.metro === ALL_TEXAS ? ALL_TEXAS : shortMetro(m.metro),
        h("span", { class: "muted" }, `${NUM.format(m.businesses)} providers`)),
      rangeTrack(m, max),
      h("div", { class: "range-values" }, `${money(m.p10)} to ${money(m.p90)}`,
        h("span", { class: "muted" }, `, typical ${money(m.p50)}`)));
    return areas.includes(m.metro) ? clickable(row, `Switch to ${shortMetro(m.metro)}`, () => onSelect(m.metro)) : row;
  }));
}

function tierItem(t) {
  const names = t.examples.map((n) => h("span", { class: "name" }, n.toLowerCase()));
  const who = t.businesses === 1
    ? [names[0]]
    : [`${NUM.format(t.businesses)} providers, including `, names[0], names[1] ? [" and ", names[1]] : null];
  return h("li", {}, h("span", { class: "tier-price" }, money(t.rate)), h("span", { class: "tier-who" }, ...who));
}

function renderExtremes(detail) {
  const list = detail.extremes.filter((e) => e.network === state.network && e.metro === state.area);
  for (const side of ["lowest", "highest"]) {
    const tiers = list.filter((e) => e.side === side)
      .sort((a, b) => (side === "lowest" ? a.rate - b.rate : b.rate - a.rate));
    $(`#${side}`).replaceChildren(...(tiers.length
      ? tiers.map(tierItem)
      : [h("li", { class: "muted" }, "Fewer than 10 providers with prices in this area")]));
  }
}

async function renderProcedure(procedures, findings, networkNames, areas) {
  const proc = procedures.find((p) => p.code === state.code);
  $("#procedure").value = proc.label;
  $("#network").value = state.network;
  $("#area").value = state.area;
  writeHash();

  const detail = await load(`procedure/${proc.code}.json`);
  if (proc.code !== state.code) return;  // a newer selection arrived while this one was loading
  const rerender = () => renderProcedure(procedures, findings, networkNames, areas).catch(showError);
  renderAnswer(proc, detail, findings, networkNames);
  renderNetworks(detail, networkNames, (network) => { state.network = network; rerender(); });
  renderMetros(detail, areas, (area) => { state.area = area; rerender(); });
  renderExtremes(detail);
  $("#more-detail").hidden = false;
}

// ---- go deeper -----------------------------------------------------------------------------

function renderExample(findings, networkName) {
  const f = findings.find((x) => x.network === DEFAULT_NETWORK && x.code === EXAMPLE_PROCEDURE)
    ?? findings.find((x) => x.network === DEFAULT_NETWORK);
  if (!f) return;
  $("#example").replaceChildren(
    h("p", { class: "example-title" }, `Example: ${f.label}, ${networkName}`),
    h("div", { class: "figures" },
      h("div", {}, h("div", { class: "figure-value" }, money(f.hospital_median)),
        h("div", { class: "figure-label" }, "typical price paid to a hospital, before the radiologist's fee")),
      h("div", {}, h("div", { class: "figure-value" }, money(f.other_median)),
        h("div", { class: "figure-label" }, `typical all-in price at an ${f.compared_with.toLowerCase()}`))),
    h("p", { class: "example-note" },
      `Same insurance, same scan. The hospital is paid ${times(f.ratio)} times as much.`));
}

function renderStats(meta) {
  const items = [
    [NUM.format(meta.pipeline.rate_rows), "price records analyzed"],
    [NUM.format(meta.warehouse.businesses_in_texas), "Texas providers, by tax ID"],
    [String(meta.networks.length), "insurance networks"],
    [meta.pipeline.snapshots.join(", "), "price file dates"],
  ];
  $("#stats").replaceChildren(...items.map(([value, label]) => h("div", {}, h("dt", {}, label), h("dd", {}, value))));
}

function renderTakeaways(findings, procedures) {
  const main = findings.filter((f) => f.network === DEFAULT_NETWORK);
  const ratios = (cats) => main.filter((f) => cats.includes(f.category)).map((f) => f.ratio);
  const scans = ratios(["imaging", "lab"]);
  const surgery = ratios(["surgery"]);
  const spreadFor = (cls) => median(procedures
    .filter((p) => p.compare_class === cls)
    .map((p) => p.statewide.find((s) => s.network === DEFAULT_NETWORK)?.spread));

  const items = [
    ["Prices vary widely between hospitals",
      `For a typical procedure, the highest-priced facilities in Texas are paid about ${times(spreadFor("institutional"))} times what the lowest-priced ones are, for exactly the same service under the same insurance.`],
    ["Hospitals are paid far more than other settings",
      `For the same scan or lab test, hospitals are typically paid ${times(Math.min(...scans))} to ${times(Math.max(...scans))} times what an imaging center or independent lab is paid. Outpatient surgery costs ${times(Math.min(...surgery))} to ${times(Math.max(...surgery))} times more at a hospital than at a surgery center.`],
    ["Doctor fees are nearly the same everywhere",
      `For office visits and therapy, the highest-paid doctors get only about ${times(spreadFor("professional"))} times what the lowest-paid do, because most are paid from one standard fee list.`],
  ];
  $("#takeaways").replaceChildren(...items.map(([title, text]) =>
    h("div", { class: "takeaway" }, h("h3", {}, title), h("p", {}, text))));
}

function renderQuality(q) {
  const g = q.groups;
  const premium = Math.round((g.top_rated_index / g.low_rated_index - 1) * 100);
  $("#quality-answer").textContent =
    `Somewhat, but not reliably. Hospitals rated 4 or 5 stars are typically paid about ${premium}% more than hospitals rated 1 or 2 stars. ` +
    `Yet ${g.top_rated_below_typical} of ${g.top_rated} top-rated hospitals are paid less than the typical price, ` +
    `and ${g.low_rated_above_typical} of ${g.low_rated} low-rated hospitals are paid more than it.`;
  const c = q.correlation_single_hospital;
  const m = q.correlation_within_metro;
  $("#quality-stats").textContent =
    `The statistical link is weak: a rank correlation of ${c.rho.toFixed(2)} on a scale where 0 means no link and 1 means a perfect one. ` +
    `Comparing hospitals only with others in the same metro, it drops to ${m.rho.toFixed(2)}, which is too small to tell apart from no link at all.`;

  const max = Math.max(...q.by_stars.map((s) => s.p75 ?? s.median_index), 1.5);
  const pct = (v) => `${(v / max) * 100}%`;
  $("#quality-chart").replaceChildren(...q.by_stars.map((s) => {
    const thin = s.hospitals < MIN_STAR_GROUP;
    return h("div", { class: `star-row${thin ? " thin" : ""}` },
      h("div", { class: "star-label" }, `${s.stars} star${s.stars > 1 ? "s" : ""}`,
        h("span", { class: "muted" }, `${s.hospitals} hospitals${thin ? ", too few to judge" : ""}`)),
      h("div", { class: "star-track" },
        h("div", { class: "star-bar", style: { width: pct(s.median_index) } }),
        h("div", { class: "star-typical", style: { left: pct(1) } })),
      h("div", { class: "star-value" }, `${s.median_index.toFixed(2)} times the typical price`));
  }));

  const byMetro = new Map();
  for (const v of q.value_list) {
    if (!byMetro.has(v.metro)) byMetro.set(v.metro, []);
    byMetro.get(v.metro).push(v);
  }
  $("#value-list").replaceChildren(...[...byMetro].map(([metro, items]) => h("div", {},
    h("h3", {}, shortMetro(metro)),
    h("ul", {}, items.map((v) => h("li", {},
      h("span", { class: "name" }, v.hospital_name.toLowerCase()),
      h("span", { class: "muted" }, `, ${v.stars} stars, paid ${Math.round((1 - v.price_index) * 100)}% below typical`)))))));

  const cov = q.coverage;
  $("#quality-coverage").textContent =
    `Based on ${cov.single_rated_hospital} Texas hospitals that match exactly one Medicare-rated hospital, out of ${cov.hospitals_with_price_index} hospitals with enough prices. ` +
    `Hospital systems that negotiate for many hospitals under one tax ID are left out; including them with an averaged rating gives a similar link (${q.correlation_all_rated_avg.rho.toFixed(2)}).`;
  $("#quality").hidden = false;
}

function renderFindings(findings, network, onPick) {
  const rows = findings.filter((f) => f.network === network).sort((a, b) => b.ratio - a.ratio);
  const row = (r) => clickable(
    h("div", { class: "pair" },
      h("div", { class: "pair-label" }, r.label, h("span", { class: "muted" }, `vs ${r.compared_with.toLowerCase()}`)),
      h("div", { class: "pair-bars" },
        h("div", { class: "bar hospital", style: { width: "100%" } }, h("span", {}, money(r.hospital_median))),
        h("div", { class: "bar other", style: { width: `${(r.other_median / r.hospital_median) * 100}%` } },
          h("span", {}, money(r.other_median)))),
      h("div", { class: "pair-ratio" }, `${times(r.ratio)}×`)),
    `Look up ${r.label}`,
    () => onPick(r.code, network));
  const toggle = $("#finding-toggle");
  let all = false;
  const draw = () => {
    $("#finding-chart").replaceChildren(...(all ? rows : rows.slice(0, FINDINGS_SHOWN)).map(row));
    toggle.hidden = rows.length <= FINDINGS_SHOWN;
    toggle.textContent = all ? "Show fewer procedures" : `Show all ${rows.length} procedures`;
  };
  toggle.onclick = () => { all = !all; draw(); };
  draw();
}

function qaCard(item, open) {
  const verdict = item.passed ? "Correct" : "Incorrect";
  const tools = item.tools.length ? `looked up with ${item.tools.join(", ")}` : "no lookups needed";
  const card = h("details", { class: "qa-item" },
    h("summary", {}, item.question),
    h("div", { class: "qa-body" },
      h("p", { class: "qa-a" }, item.answer.replaceAll("**", "")),
      h("p", { class: "muted small" }, `${verdict}, ${tools}, answered in ${Math.round(item.seconds)} seconds`)));
  card.open = open;
  return card;
}

async function renderQA() {
  const qa = await load("qa.json").catch(() => null);  // written by `pricetx eval`
  if (!qa?.items?.length) return;
  $("#qa-score").replaceChildren(h("strong", {}, `${qa.passed} of ${qa.questions}`), "test questions answered correctly");
  $("#qa-note").textContent = "Code checks every answer: each number must come from the data and match the published figures. "
    + "These are saved answers from one run; no AI model runs on this page.";
  const featured = QA_FEATURED_KINDS.map((kind) => qa.items.find((i) => i.kind === kind)).filter(Boolean);
  const shown = featured.length ? featured : qa.items.slice(0, 5);
  const rest = qa.items.filter((i) => !shown.includes(i));
  $("#qa-list").replaceChildren(...shown.map((item) => qaCard(item, false)));
  $("#qa-more").replaceChildren(...rest.map((item) => qaCard(item, false)));
  if (rest.length) {
    const toggle = $("#qa-toggle");
    const label = () => ($("#qa-more").hidden ? `Show all ${qa.items.length} questions` : "Show fewer questions");
    toggle.textContent = label();
    toggle.setAttribute("aria-expanded", "false");
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      $("#qa-more").hidden = !$("#qa-more").hidden;
      toggle.setAttribute("aria-expanded", String(!$("#qa-more").hidden));
      toggle.textContent = label();
    });
  }
  $("#qa").hidden = false;
}

async function init() {
  const [meta, allProcedures, findings] = await Promise.all([
    load("meta.json"), load("procedures.json"), load("findings.json"),
  ]);
  const procedures = allProcedures.filter((p) => p.statewide.length);
  const networks = meta.networks.map((n) => [n.network, n.display_name]);
  const networkNames = new Map(networks);
  const areas = [ALL_TEXAS, ...meta.metros];

  fillSelect($("#network"), networks, DEFAULT_NETWORK);
  fillSelect($("#area"), areas.map((a) => [a, a === ALL_TEXAS ? ALL_TEXAS : shortMetro(a)]), ALL_TEXAS);
  readHash(procedures, networkNames, areas);

  const refresh = () => renderProcedure(procedures, findings, networkNames, areas).catch(showError);
  setupSearch(procedures, (code) => { state.code = code; refresh(); });
  $("#network").addEventListener("change", (e) => { state.network = e.target.value; refresh(); });
  $("#area").addEventListener("change", (e) => { state.area = e.target.value; refresh(); });

  const lookUp = (code, network) => {
    if (!procedures.some((p) => p.code === code)) return;
    state.code = code;
    state.network = network;
    refresh();
    $("#lookup").scrollIntoView({ behavior: "smooth", block: "start" });
  };
  fillSelect($("#finding-network"), networks.filter(([n]) => findings.some((f) => f.network === n)), DEFAULT_NETWORK);
  $("#finding-network").addEventListener("change", (e) => renderFindings(findings, e.target.value, lookUp));
  renderFindings(findings, $("#finding-network").value, lookUp);
  renderExample(findings, networkNames.get(DEFAULT_NETWORK));
  renderTakeaways(findings, procedures);
  renderStats(meta);

  await refresh();
  const quality = await load("quality.json").catch(() => null);  // optional until `pricetx quality` has run
  if (quality) renderQuality(quality);
  await renderQA();
}

function showError(err) {
  $("main").prepend(h("p", { class: "error" }, `Could not load data: ${err.message}`));
}

init().catch(showError);
