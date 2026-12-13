// Renders the site from the JSON files exported by `pricetx export` (and `pricetx eval` for the Q&A).
// Headline numbers and takeaways are computed from the data, never typed in by hand.
// All data text goes in through textContent (never innerHTML), so file contents cannot inject markup.

const NUM = new Intl.NumberFormat("en-US");
const money = (v) => "$" + NUM.format(Math.round(v));
const times = (v) => (v >= 10 ? String(Math.round(v)) : v.toFixed(1));
const $ = (selector) => document.querySelector(selector);
const DEFAULT_NETWORK = "blue_choice_ppo";
const EXAMPLE_PROCEDURE = "74177";
const ALL_TEXAS = "All Texas";
const MIN_STAR_GROUP = 5;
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
const shortMetro = (m) => SHORT_METRO[m] ?? m.split(",")[0];

const CATEGORY_NAMES = {
  imaging: "Imaging", lab: "Lab tests", surgery: "Procedures and surgery",
  maternity: "Pregnancy and delivery", therapy: "Therapy", visit: "Office visits", inpatient: "Hospital stays",
};

const WHO = {
  imaging: "hospitals", inpatient: "hospitals", maternity: "hospitals",
  lab: "hospitals and labs", surgery: "hospitals and surgery centers",
};

const NOTES = {
  inpatient: "A whole hospital stay paid as one flat amount. Contracts paid per day of stay are left out because they cannot be compared with a flat price.",
  imaging: "Hospital prices only. Imaging centers charge one all-in price instead, so they are compared in the section further down.",
  lab: "Prices paid to hospitals and independent labs.",
  surgery: "Prices paid to hospitals and surgery centers for the facility. The surgeon is paid separately.",
  maternity: "Hospital prices for the delivery. The obstetrician is paid separately.",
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
  $("#finding-chart").replaceChildren(...rows.map((r) => clickable(
    h("div", { class: "pair" },
      h("div", { class: "pair-label" }, r.label, h("span", { class: "muted" }, `vs ${r.compared_with.toLowerCase()}`)),
      h("div", { class: "pair-bars" },
        h("div", { class: "bar hospital", style: { width: "100%" } }, h("span", {}, money(r.hospital_median))),
        h("div", { class: "bar other", style: { width: `${(r.other_median / r.hospital_median) * 100}%` } },
          h("span", {}, money(r.other_median)))),
      h("div", { class: "pair-ratio" }, `${times(r.ratio)}×`)),
    `Look up ${r.label}`,
    () => onPick(r.code, network))));
}

function fillProcedures(procedures) {
  $("#procedure-options").replaceChildren(...procedures.map((p) =>
    h("option", { value: p.label }, CATEGORY_NAMES[p.category] ?? p.category)));
}

// Accepts an exact label, or any text that matches exactly one procedure.
function findProcedure(procedures, text) {
  const wanted = text.trim().toLowerCase();
  if (!wanted) return null;
  const exact = procedures.find((p) => p.label.toLowerCase() === wanted);
  if (exact) return exact;
  const partial = procedures.filter((p) => p.label.toLowerCase().includes(wanted));
  return partial.length === 1 ? partial[0] : null;
}

function rangeRow(m, max, onSelect) {
  const pct = (v) => `${(v / max) * 100}%`;
  const row = h("div", { class: `range${m.metro === state.area ? " active" : ""}` },
    h("div", { class: "range-label" }, shortMetro(m.metro),
      h("span", { class: "muted" }, `${NUM.format(m.businesses)} providers`)),
    h("div", {
      class: "track",
      title: `Low end ${money(m.p10)}, middle half ${money(m.p25)} to ${money(m.p75)}, typical ${money(m.p50)}, high end ${money(m.p90)}`,
    },
    h("div", { class: "span outer", style: { left: pct(m.p10), width: pct(m.p90 - m.p10) } }),
    h("div", { class: "span inner", style: { left: pct(m.p25), width: pct(m.p75 - m.p25) } }),
    h("div", { class: "median", style: { left: pct(m.p50) } })),
    h("div", { class: "range-values" }, `${money(m.p10)} to ${money(m.p90)}`,
      h("span", { class: "muted" }, `, typical ${money(m.p50)}`)));
  return onSelect ? clickable(row, `Show networks and price lists for ${shortMetro(m.metro)}`, onSelect) : row;
}

function renderNetworks(detail, networkNames, onSelect) {
  const rows = detail.metros.filter((m) => m.metro === state.area).sort((a, b) => a.p50 - b.p50);
  if (!rows.length) {
    $("#network-chart").replaceChildren(h("p", { class: "muted" }, "Fewer than 10 providers have prices in this area for any network."));
    return;
  }
  const max = Math.max(...rows.map((r) => r.p50));
  $("#network-chart").replaceChildren(...rows.map((r, i) => clickable(
    h("div", { class: `net-row${r.network === state.network ? " active" : ""}` },
      h("div", { class: "range-label" }, networkNames.get(r.network),
        h("span", { class: "muted" }, `${NUM.format(r.businesses)} providers`)),
      h("div", { class: "track" }, h("div", { class: "net-bar", style: { width: `${(r.p50 / max) * 100}%` } })),
      h("div", { class: "range-values" }, `typical ${money(r.p50)}`,
        i === 0 && rows.length > 1 ? h("span", { class: "muted" }, ", lowest here") : null)),
    `Show ${networkNames.get(r.network)} prices`,
    () => onSelect(r.network))));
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

async function renderProcedure(procedures, networkNames, areas) {
  const proc = procedures.find((p) => p.code === state.code);
  $("#procedure").value = proc.label;
  $("#network").value = state.network;
  $("#area").value = state.area;
  writeHash();

  const professional = proc.compare_class === "professional";
  $("#procedure-note").textContent = professional
    ? "Doctor fees across all providers. Hospitals rarely carry a separate price for this service."
    : NOTES[proc.category] ?? "";

  const detail = await load(`procedure/${proc.code}.json`);
  if (proc.code !== state.code) return;  // a newer selection arrived while this one was loading
  const rerender = () => renderProcedure(procedures, networkNames, areas).catch(showError);
  const metros = detail.metros.filter((m) => m.network === state.network);
  const texas = metros.find((m) => m.metro === ALL_TEXAS);
  $("#summary").textContent = texas
    ? `For ${proc.label} in ${networkNames.get(state.network)}, most ${professional ? "doctors" : WHO[proc.category] ?? "providers"} in Texas are paid between ${money(texas.p10)} and ${money(texas.p90)}, and the typical price is ${money(texas.p50)}. The highest-priced are paid ${times(texas.spread)} times what the lowest-priced are.`
    : "";
  if (!metros.length) {
    $("#metro-chart").replaceChildren(h("p", { class: "muted" }, "Not enough prices for this procedure in this network."));
  } else {
    const max = Math.max(...metros.map((m) => m.p90));
    $("#metro-chart").replaceChildren(...metros.map((m) => rangeRow(m, max,
      areas.includes(m.metro) ? () => { state.area = m.metro; rerender(); } : null)));
  }
  renderNetworks(detail, networkNames, (network) => {
    state.network = network;
    rerender();
    $("#lookup").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  renderExtremes(detail);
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

  // One featured question of each kind, then the rest behind a button.
  const featured = QA_FEATURED_KINDS.map((kind) => qa.items.find((i) => i.kind === kind)).filter(Boolean);
  const shown = featured.length ? featured : qa.items.slice(0, 5);
  const rest = qa.items.filter((i) => !shown.includes(i));
  $("#qa-list").replaceChildren(...shown.map((item, i) => qaCard(item, i === 0)));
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

  renderExample(findings, networkNames.get(DEFAULT_NETWORK));
  renderStats(meta);
  renderTakeaways(findings, procedures);
  fillSelect($("#finding-network"), networks.filter(([n]) => findings.some((f) => f.network === n)), DEFAULT_NETWORK);
  fillSelect($("#network"), networks, DEFAULT_NETWORK);
  fillSelect($("#area"), areas.map((a) => [a, a === ALL_TEXAS ? a : shortMetro(a)]), ALL_TEXAS);
  fillProcedures(procedures);
  readHash(procedures, networkNames, areas);

  const refresh = () => renderProcedure(procedures, networkNames, areas).catch(showError);
  const search = $("#procedure");
  const pickTyped = (commit) => {
    const found = findProcedure(procedures, search.value);
    if (found && found.code !== state.code) {
      state.code = found.code;
      refresh();
    } else if (commit && !found) {
      search.value = procedures.find((p) => p.code === state.code).label;  // unclear text: keep the current procedure
    }
  };
  search.addEventListener("focus", () => search.select());
  search.addEventListener("input", () => pickTyped(false));
  search.addEventListener("change", () => pickTyped(true));
  $("#network").addEventListener("change", (e) => { state.network = e.target.value; refresh(); });
  $("#area").addEventListener("change", (e) => { state.area = e.target.value; refresh(); });

  const lookUp = (code, network) => {
    if (!procedures.some((p) => p.code === code)) return;
    state.code = code;
    state.network = network;
    refresh();
    $("#lookup").scrollIntoView({ behavior: "smooth", block: "start" });
  };
  $("#finding-network").addEventListener("change", (e) => renderFindings(findings, e.target.value, lookUp));
  renderFindings(findings, $("#finding-network").value, lookUp);

  await refresh();
  const quality = await load("quality.json").catch(() => null);  // optional until `pricetx quality` has run
  if (quality) renderQuality(quality);
  await renderQA();
}

function showError(err) {
  $("main").prepend(h("p", { class: "error" }, `Could not load data: ${err.message}`));
}

init().catch(showError);
