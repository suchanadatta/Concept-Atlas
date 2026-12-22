/* Concept Atlas — the detail panels for the rebuilt concept map (atlas-graph/2).

   The map draws from data/atlas-graph.json; everything a concept's entry holds —
   the map's definition, the senses the period gave the word, the debate, every
   source that discusses it with that source's own definition and quotations, its
   relations with each author's explanation, the claims that use it and the
   readers' notes — lives in data/atlas/c/<id>.json and is fetched when the concept
   is opened. app.js hands over to renderAtlasDetail / renderAtlasEdge when the
   loaded data is in the new format; the v1 panels are untouched. */
"use strict";

const ATLAS_INVERSE = {
  causes: "caused by", requires: "required by", enables: "enabled by", grounds: "grounded in",
  motivates: "motivated by", regulates: "regulated by", perfects: "perfected by",
  corrupts: "corrupted by", prevents: "prevented by", is_a: "has as a kind", part_of: "has as a part",
  defined_as: "defines", reduces_to: "what reduces to it", derived_from: "source of",
  exemplifies: "exemplified by", expresses: "expressed by", aims_at: "aimed at by",
};
const POSITION_LABEL = {
  endorses: "endorses", rejects: "rejects", qualifies: "qualifies", reports: "reports",
  neutral: "neutral", mixed: "mixed",
};

function atlasFile(id) {
  return (S.data.meta.detail_dir || "data/atlas/c/") + encodeURIComponent(String(id).replace(/[^A-Za-z0-9_.-]/g, "_")) + ".json";
}

/* one concept's entry, fetched once and kept (the 60 most recent) */
async function atlasDetail(id) {
  if (!S.detail) S.detail = new Map();
  if (S.detail.has(id)) {
    const d = S.detail.get(id);
    S.detail.delete(id); S.detail.set(id, d);      // most recent last
    return d;
  }
  const r = await fetch(atlasFile(id));
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const d = await r.json();
  S.detail.set(id, d);
  while (S.detail.size > 60) S.detail.delete(S.detail.keys().next().value);
  return d;
}

const relPhrase = (rel, dir) => {
  const base = (rel || "").replace(/_/g, " ");
  return dir === "in" && ATLAS_INVERSE[rel] ? ATLAS_INVERSE[rel] : base;
};
const yearSpan = (ys) => (ys && ys.length ? (ys[0] === ys[ys.length - 1] ? `${ys[0]}` : `${ys[0]}–${ys[ys.length - 1]}`) : "");
const surname = (a) => String(a || "").split(",")[0];
function groupColor(g) {
  return (window.Authors && Authors.GROUP && Authors.GROUP[g]) ? Authors.GROUP[g].color : "#948B7B";
}

/* where a quotation sits, as a reader would cite it */
function evPlace(e) {
  if (e.page != null) return `p. ${e.page}${e.printed ? ` <span class="ev-printed">(book p. ${esc(e.printed)})</span>` : ""}`;
  if (e.section != null) return `§ ${e.section} <span class="ev-printed">(text ed.)</span>`;
  return "";
}

/* the quotations a panel shows, by index, so their buttons can open them */
function evCard(e, i, opts = {}) {
  const who = opts.noAuthor ? "" : `<b>${esc(e.author)}</b>${e.year ? " · " + esc(e.year) : ""} · `;
  return `<div class="evidence-item ev-click" data-ev="${i}">
      <div class="q">“${esc(e.text)}”</div>
      <div class="cite">${who}${evPlace(e)}${!opts.noTitle && e.title ? `<br>${esc(e.title)}` : ""}</div>
      ${e.note ? `<div class="ev-note">${esc(e.note)}</div>` : ""}
      <div class="ev-actions">
        ${e.has_pdf ? `<button class="ev-open" data-ev="${i}" title="Open the page with this passage marked">📖 Open in PDF</button>`
                    : `<button class="ev-open ev-txt" data-ev="${i}" title="Open the text at this passage">📄 Open text</button>`}
      </div>
    </div>`;
}
function wireEvidence(root, list, conceptId) {
  root.querySelectorAll(".ev-open").forEach(btn => {
    btn.onclick = (ev) => {
      ev.stopPropagation();
      const e = list[+btn.dataset.ev];
      if (e && typeof openEvidenceInReader === "function") openEvidenceInReader({ ...e, concept_id: conceptId });
    };
  });
}

function posBadge(p) {
  if (!p) return "";
  return `<span class="pos-badge pos-${esc(p)}">${esc(POSITION_LABEL[p] || p)}</span>`;
}

/* a horizontal bar of who attests the concept, by group of writer */
function groupBar(groups) {
  const order = ["women", "men", "joint", "unattributed"];
  const tot = order.reduce((s, g) => s + (groups[g] || 0), 0);
  if (!tot) return "";
  const label = (g) => (window.Authors && Authors.GROUP && Authors.GROUP[g] ? Authors.GROUP[g].label : g);
  return `<div class="grp-bar">${order.filter(g => groups[g]).map(g =>
      `<i style="flex:${groups[g]};background:${groupColor(g)}" title="${esc(label(g))}: ${groups[g]} source${groups[g] > 1 ? "s" : ""}"></i>`).join("")}</div>
    <div class="grp-legend">${order.filter(g => groups[g]).map(g =>
      `<span><i class="qdot" style="background:${groupColor(g)}"></i>${esc(label(g))} ${groups[g]}</span>`).join("")}</div>`;
}

function atlasHead(n, d) {
  const cat = (d && d.category) || n.category || [];
  const def = (d && d.definition) || n.definition || "";
  const from = !(d && d.definition) && n.def_from ? `<div class="def-from">as ${esc(n.def_from)} has it — one work discusses this concept, so the map has no entry of its own yet</div>` : "";
  const aliases = ((d && d.aliases) || n.aliases || []).filter(a => a.toLowerCase() !== n.label.toLowerCase());
  return `
    <button class="close" title="Close (Esc)">×</button>
    <div class="crumb">${cat.map((c, i) => i === cat.length - 1 ? `<b>${esc(c)}</b>` : esc(c)).join(" › ")}</div>
    <h2>${esc(n.label)}</h2>
    <div class="kind-row">${n.kind ? `<span class="kind-tag">${esc(n.kind.replace(/_/g, " "))}</span>` : ""}
      ${n.years && n.years.length ? `<span class="years">${esc(yearSpan(n.years))}</span>` : ""}</div>
    ${aliases.length ? `<div class="aliases">${aliases.slice(0, 10).map(a => `<span class="alias">${esc(a)}</span>`).join("")}${aliases.length > 10 ? `<span class="alias more" title="${esc(aliases.slice(10).join(", "))}">+${aliases.length - 10}</span>` : ""}</div>` : ""}
    <p class="definition">${esc(def)}</p>${from}`;
}

async function renderAtlasDetail(n) {
  const tok = (S._detailTok = (S._detailTok || 0) + 1);
  detail.innerHTML = atlasHead(n, null) + `<div class="d-sec"><p class="hint">Loading the entry…</p></div>`;
  detail.classList.remove("hidden");
  detail.querySelector(".close").onclick = clearSelection;
  detail.scrollTop = 0;
  let d;
  try {
    d = await atlasDetail(n.id);
  } catch (err) {
    if (tok !== S._detailTok) return;
    detail.querySelector(".d-sec").innerHTML = `<p class="hint">The entry could not be loaded (${esc(err.message)}).</p>`;
    return;
  }
  if (tok !== S._detailTok) return;       // another concept was opened meanwhile
  if (typeof setReaderHighlights === "function") setReaderHighlights(n.id);

  const adjm = S.adj.get(n.id) || new Map();
  const impPct = Math.round(n.importance * 100);
  const pos = d.positions || {};
  const posLine = Object.keys(pos).sort((a, b) => pos[b] - pos[a])
    .map(p => `${posBadge(p)} ${pos[p]}`).join(" ");

  // relations, grouped by how they read from this concept
  const groups = new Map();
  for (const r of d.relations || []) {
    const key = (r.symmetric ? "" : r.dir) + ":" + r.type;
    if (!groups.has(key)) groups.set(key, { type: r.type, dir: r.symmetric ? "out" : r.dir, items: [] });
    groups.get(key).items.push(r);
  }
  const relGroups = [...groups.values()].sort((a, b) =>
    b.items.reduce((s, x) => s + x.w, 0) - a.items.reduce((s, x) => s + x.w, 0));
  const REL_SHOW = 6;     // per group, before "more"
  const relHtml = relGroups.map((g, gi) => {
    const pol = polarity(g.type);
    const rows = g.items.map((r, ri) => {
      const t = S.byId.get(r.other);
      const contested = r.consensus != null && r.consensus < 0.5;
      return `<div class="rel-row-a${ri >= REL_SHOW ? " extra hidden" : ""}" data-rel="${esc(r.id)}">
        <div class="rel-target" data-id="${esc(r.other)}">
          <span class="dot" style="background:${t ? t.color : "#999"}"></span>
          <span>${esc(t ? t.label : r.other)}</span>
          ${contested ? `<span class="contested" title="consensus ${(+r.consensus).toFixed(2)}: some authors reject this link">contested</span>` : ""}
          <span class="w" title="${r.n_works} work${r.n_works > 1 ? "s" : ""}"><span class="wbar"><i style="width:${Math.round(r.w * 100)}%"></i></span>${r.n_works}</span>
        </div>
        <button class="rel-why mini" data-gi="${gi}" data-ri="${ri}" title="Who says so, and why">why ▸</button>
        <div class="rel-att hidden"></div>
      </div>`;
    }).join("");
    return `<div class="rel-group">
      <div class="rel-head"><span class="rel-badge ${pol}">${esc(relPhrase(g.type, g.dir))}</span>
        <span class="n">${g.items.length}</span></div>
      ${rows}
      ${g.items.length > REL_SHOW ? `<button class="mini rel-more">${g.items.length - REL_SHOW} more</button>` : ""}
    </div>`;
  }).join("");

  // the sources that discuss it, most central first
  const SRC_SHOW = 6;
  const evAll = [];
  const srcHtml = (d.attestations || []).map((a, i) => {
    const evs = (a.evidence || []).map(e => { evAll.push(e); return evCard(e, evAll.length - 1, { noAuthor: true, noTitle: true }); }).join("");
    return `<div class="src-card${i >= SRC_SHOW ? " extra hidden" : ""}">
      <div class="src-head"><i class="qdot" style="background:${groupColor(a.group)}"></i>
        <b>${esc(a.author)}</b>${a.year ? ` · ${esc(a.year)}` : ""} ${posBadge(a.position)}
        <span class="sal" title="how central the concept is to this work (salience)">${(+a.salience || 0).toFixed(2)}</span></div>
      <div class="src-title">${esc(a.title || a.source_id)}${a.n_units ? ` · ${a.n_units} ${a.n_units > 1 ? "places" : "place"}` : ""}</div>
      ${a.definition ? `<p class="src-def">${esc(a.definition)}</p>` : ""}
      ${(a.senses || []).length ? `<div class="src-senses">${a.senses.map(s => `<span class="alias">${esc(typeof s === "string" ? s : (s.gloss || s.sense || ""))}</span>`).join("")}</div>` : ""}
      ${evs}
    </div>`;
  }).join("");

  // claims that use it
  const claimEv = [];
  const claimHtml = (d.claims || []).slice(0, 12).map(c => {
    const evs = (c.evidence || []).map(e => { claimEv.push(e); return evCard(e, claimEv.length - 1, { noAuthor: true }); }).join("");
    return `<div class="claim">
      <div class="claim-text">${esc(c.text)}</div>
      <div class="claim-who"><i class="qdot" style="background:${groupColor(c.group)}"></i><b>${esc(c.author)}</b>${c.year ? " · " + esc(c.year) : ""}${c.asserted_by && c.asserted_by !== "author" ? ` · <span class="hint">${esc(c.asserted_by.replace("reported:", "reports "))}</span>` : ""}</div>
      ${c.argument ? `<details class="claim-arg"><summary>argument</summary><p>${esc(c.argument)}</p></details>` : ""}
      ${evs}
    </div>`;
  }).join("");

  const comments = d.comments || [];
  const commentHtml = comments.map(c => `<div class="note-row"><span class="note-kind">${esc(c.kind || "note")}</span>
      ${esc(c.comment)}<span class="note-who">— reader of ${esc(surname(c.author) || c.source_id)}${c.year ? ", " + esc(c.year) : ""}${c.unit ? `, ${esc(c.unit)}` : ""}</span></div>`).join("");

  detail.innerHTML = atlasHead(n, d) + `
    <div class="stat-chips">
      <div class="chip" title="how much the period discusses it: per work, salience × depth, summed (log scale)"><div class="k">Weight</div><div class="v">${n.importance.toFixed(2)}</div>
        <div class="impbar"><i style="width:${impPct}%;background:${n.color}"></i></div></div>
      <div class="chip" title="distinct works (a text held twice counts once)"><div class="k">Works</div><div class="v">${d.n_works}</div></div>
      <div class="chip"><div class="k">Quotations</div><div class="v">${n.evidence}</div></div>
      <div class="chip"><div class="k">Links</div><div class="v">${adjm.size}</div></div>
      ${d.n_claims ? `<div class="chip"><div class="k">Claims</div><div class="v">${d.n_claims}</div></div>` : ""}
    </div>
    <div class="d-sec">
      <h4>Who writes about it</h4>
      ${groupBar(d.groups || {})}
      ${posLine ? `<div class="pos-line">${posLine}</div>` : ""}
      ${(d.key_authors || []).length ? `<div class="key-authors"><span class="k">key authors</span> ${d.key_authors.map(a => `<span class="alias">${esc(surname(a))}</span>`).join("")}</div>` : ""}
    </div>
    ${(d.senses || []).length ? `<div class="d-sec"><h4>Senses</h4>${d.senses.map(s => `
      <div class="sense"><div class="gloss">${esc(s.gloss)}</div>
        ${(s.authors || []).length ? `<div class="sense-who">${s.authors.map(a => esc(surname(a))).join(", ")}</div>` : ""}</div>`).join("")}</div>` : ""}
    ${d.debate ? `<div class="d-sec"><h4>The debate</h4><p class="debate">${esc(d.debate)}</p></div>` : ""}
    <div class="d-sec">
      <h4>Related concepts <span class="hint">${(d.relations || []).length}</span></h4>
      ${relHtml || `<p class="hint">No relations recorded.</p>`}
    </div>
    <div class="d-sec">
      <h4>Where it is discussed — ${(d.attestations || []).length} source${(d.attestations || []).length === 1 ? "" : "s"}
        ${(d.attestations || []).length > SRC_SHOW ? `<button class="mini src-more" style="margin-left:8px">show all</button>` : ""}</h4>
      <div class="src-list">${srcHtml}</div>
    </div>
    ${claimHtml ? `<div class="d-sec"><h4>Claims that use it${d.n_claims > 12 ? ` <span class="hint">12 of ${d.n_claims}</span>` : ""}</h4><div class="claim-list">${claimHtml}</div></div>` : ""}
    ${commentHtml ? `<div class="d-sec"><details class="notes"><summary>Readers' notes on this concept (${comments.length})</summary>${commentHtml}</details></div>` : ""}`;

  detail.querySelector(".close").onclick = clearSelection;
  detail.querySelectorAll(".rel-target").forEach(el => { el.onclick = () => selectById(el.dataset.id, false); });
  detail.querySelectorAll(".rel-more").forEach(btn => {
    btn.onclick = () => { btn.parentElement.querySelectorAll(".rel-row-a.extra").forEach(x => x.classList.remove("hidden")); btn.remove(); };
  });
  const srcMore = detail.querySelector(".src-more");
  if (srcMore) srcMore.onclick = () => { detail.querySelectorAll(".src-card.extra").forEach(x => x.classList.remove("hidden")); srcMore.remove(); };
  wireEvidence(detail.querySelector(".src-list"), evAll, n.id);
  const cl = detail.querySelector(".claim-list");
  if (cl) wireEvidence(cl, claimEv, n.id);
  detail.querySelectorAll(".rel-why").forEach(btn => {
    btn.onclick = () => {
      const box = btn.nextElementSibling;
      if (!box.classList.contains("hidden")) { box.classList.add("hidden"); btn.textContent = "why ▸"; return; }
      const r = relGroups[+btn.dataset.gi].items[+btn.dataset.ri];
      box.innerHTML = relAttestations(r);
      wireEvidence(box, relEvidence(r), n.id);
      box.classList.remove("hidden");
      btn.textContent = "why ▾";
    };
  });
  detail.scrollTop = 0;
}

function relEvidence(r) {
  const out = [];
  for (const a of r.attestations || []) for (const e of a.evidence || []) out.push(e);
  return out;
}
/* who asserts a relation, why, and where */
function relAttestations(r) {
  let i = 0;
  const people = (xs) => xs.map(a => esc(surname(a))).join(", ");
  const head = `${r.endorsed_by.length ? `<div class="rel-sides"><span class="pos-badge pos-endorses">endorsed</span> ${people(r.endorsed_by)}</div>` : ""}
    ${r.rejected_by.length ? `<div class="rel-sides"><span class="pos-badge pos-rejects">rejected</span> ${people(r.rejected_by)}</div>` : ""}
    ${r.reported_views.length ? `<div class="rel-sides"><span class="pos-badge pos-reports">reported view</span> ${r.reported_views.map(esc).join(", ")}</div>` : ""}`;
  const rows = (r.attestations || []).map(a => {
    const evs = (a.evidence || []).map(e => evCard(e, i++, { noAuthor: true, noTitle: true })).join("");
    return `<div class="rel-att-row">
      <div class="src-head"><i class="qdot" style="background:${groupColor(a.group)}"></i><b>${esc(a.author)}</b>${a.year ? " · " + esc(a.year) : ""} ${posBadge(a.position)}
        ${a.asserted_by && a.asserted_by !== "author" ? `<span class="hint">${esc(a.asserted_by.replace("reported:", "reporting "))}</span>` : ""}</div>
      ${a.explanation ? `<p class="src-def">${esc(a.explanation)}</p>` : ""}
      ${a.qualification ? `<p class="src-def qual">but: ${esc(a.qualification)}</p>` : ""}
      ${evs}
    </div>`;
  }).join("");
  return head + rows;
}

/* an edge clicked in the map: the relation's own record, from its source concept's entry */
async function renderAtlasEdge(e) {
  const sid = e.source?.id ?? e.s?.id ?? e.source ?? e.s;
  const tid = e.target?.id ?? e.t?.id ?? e.target ?? e.t;
  const a = S.byId.get(sid), b = S.byId.get(tid);
  const rs = relStyle(e.r);
  const tok = (S._detailTok = (S._detailTok || 0) + 1);
  const head = `<button class="close" title="Close (Esc)">×</button>
    <div class="crumb">relation</div>
    <h2 style="font-size:20px">${esc(a ? a.label : sid)} <span style="color:${rs.color}">—[${esc(rs.desc)}]→</span> ${esc(b ? b.label : tid)}</h2>`;
  detail.innerHTML = head + `<div class="d-sec"><p class="hint">Loading…</p></div>`;
  detail.classList.remove("hidden");
  detail.querySelector(".close").onclick = clearSelection;
  let r = null;
  try {
    const d = await atlasDetail(sid);
    r = (d.relations || []).find(x => x.type === e.r && ((x.source === sid && x.target === tid) || (x.symmetric && x.source === tid && x.target === sid)));
  } catch (err) { /* shown below */ }
  if (tok !== S._detailTok) return;
  const ends = [a, b].filter(Boolean).map(x => `<div class="rel-target" data-id="${esc(x.id)}"><span class="dot" style="background:${x.color}"></span><span>${esc(x.label)}</span></div>`).join("");
  detail.innerHTML = head + (r ? `
    <div class="stat-chips">
      <div class="chip"><div class="k">Relation</div><div class="v">${esc(r.type.replace(/_/g, " "))}</div></div>
      <div class="chip" title="how much the period discusses the link (log scale)"><div class="k">Weight</div><div class="v">${(+r.w).toFixed(2)}</div></div>
      <div class="chip"><div class="k">Works</div><div class="v">${r.n_works}</div></div>
      <div class="chip" title="(endorsing − rejecting) / (endorsing + rejecting)"><div class="k">Consensus</div><div class="v">${r.consensus == null ? "–" : (+r.consensus).toFixed(2)}</div></div>
    </div>
    <div class="d-sec"><h4>Endpoints</h4>${ends}</div>
    <div class="d-sec"><h4>Who says so</h4>${relAttestations(r)}</div>`
    : `<div class="d-sec"><h4>Endpoints</h4>${ends}</div><p class="hint">This relation's record could not be loaded.</p>`);
  detail.querySelector(".close").onclick = clearSelection;
  detail.querySelectorAll(".rel-target").forEach(el => { el.onclick = () => selectById(el.dataset.id, false); });
  if (r) wireEvidence(detail, relEvidence(r), sid);
  detail.scrollTop = 0;
}
