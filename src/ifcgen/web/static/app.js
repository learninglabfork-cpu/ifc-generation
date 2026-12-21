// Delivery portal UI: projects, brief editing, gate reviews with model viewer, issues, team and history.
import { ModelViewer } from "/static/viewer.js";

const $app = document.getElementById("app");
const $crumbs = document.getElementById("crumbs");
const $acting = document.getElementById("acting-as");

const GATES = ["G0", "G1", "G2", "G3"];
const GATE_FIELDS = {
  G0: ["project", "ifc_schema", "location", "requirements", "stage"],
  G1: ["footprint", "storeys"],
  G2: ["envelope.wall_thickness", "envelope.slab_thickness"],
  G3: ["envelope.window_to_wall_ratio", "envelope.window_width", "envelope.sill_height", "envelope.wall_material", "envelope.slab_material"],
};
const ROLE_SHORT = {
  CUSTOMER_REP: "Customer rep", CUSTOMER_CONTRIBUTOR: "Customer contributor", DESIGN_LEAD: "Design lead",
  REVIEWER: "Reviewer", INFO_MANAGER: "Information manager", OBSERVER: "Observer",
};
const STATE_TEXT = { approved: "Approved", stale: "Approval expired", changes_requested: "Changes requested", open: "Not yet approved" };
const MATURITY_TEXT = { assumed: "System default", provided: "Entered", confirmed: "Confirmed" };

// Field definitions for the brief form. `def` is the system default shown as a placeholder.
const FIELDS = {
  G0: [
    { path: "project.site_name", label: "Site name", type: "text", def: "Default Site" },
    { path: "project.building_name", label: "Building name", type: "text", def: "Building A" },
    { path: "project.occupancy", label: "Building use", type: "text", def: "office" },
    { path: "requirements.gfa_min", label: "Minimum gross floor area", unit: "m²", type: "number", step: 10 },
    { path: "requirements.gfa_max", label: "Maximum gross floor area", unit: "m²", type: "number", step: 10 },
    { path: "requirements.max_height", label: "Height limit", unit: "m", type: "number", step: 0.1 },
    { path: "requirements.wwr_min", label: "Minimum window-to-wall ratio", unit: "0–1", type: "number", step: 0.01 },
    { path: "requirements.wwr_max", label: "Maximum window-to-wall ratio", unit: "0–1", type: "number", step: 0.01 },
    { path: "location.latitude", label: "Latitude", unit: "°", type: "number", step: 0.0001 },
    { path: "location.longitude", label: "Longitude", unit: "°", type: "number", step: 0.0001 },
    { path: "location.elevation", label: "Site elevation", unit: "m", type: "number", step: 0.1, def: 0 },
    { path: "ifc_schema", label: "IFC version", type: "select", options: ["IFC4", "IFC4X3"], def: "IFC4" },
  ],
  G1: [
    { path: "storeys.count", label: "Number of storeys", type: "number", step: 1, required: true },
    { path: "storeys.height", label: "Floor-to-floor height", unit: "m", type: "number", step: 0.05, required: true },
  ],
  G2: [
    { path: "envelope.wall_thickness", label: "External wall thickness", unit: "m", type: "number", step: 0.01, def: 0.3 },
    { path: "envelope.slab_thickness", label: "Slab thickness", unit: "m", type: "number", step: 0.01, def: 0.25 },
  ],
  G3: [
    { path: "envelope.window_to_wall_ratio", label: "Target window-to-wall ratio", unit: "0–0.8", type: "number", step: 0.01, def: 0.35 },
    { path: "envelope.window_width", label: "Window width", unit: "m", type: "number", step: 0.05, def: 1.5 },
    { path: "envelope.sill_height", label: "Sill height", unit: "m", type: "number", step: 0.05, def: 0.9 },
    { path: "envelope.wall_material", label: "Wall material", type: "text", def: "Concrete" },
    { path: "envelope.slab_material", label: "Slab material", type: "text", def: "Concrete" },
  ],
};

let state = { users: [], permissions: null, me: Number(localStorage.getItem("actingAs")) || null };
let viewer = null;

// ------------------------------------------------------------------ utilities

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (strings, ...vals) => strings.reduce((a, s, i) => a + s + (i < vals.length ? vals[i] : ""), "");
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
const fmtDay = (iso) => iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
const clone = (o) => JSON.parse(JSON.stringify(o));
const get = (o, path) => path.split(".").reduce((a, k) => (a == null ? undefined : a[k]), o);
function set(o, path, v) {
  const keys = path.split(".");
  let cur = o;
  keys.slice(0, -1).forEach((k) => { if (typeof cur[k] !== "object" || cur[k] === null) cur[k] = {}; cur = cur[k]; });
  if (v === undefined || v === "") delete cur[keys.at(-1)]; else cur[keys.at(-1)] = v;
  // drop emptied blocks so "not entered" stays "not entered"
  for (let i = keys.length - 1; i > 0; i--) {
    const parent = get(o, keys.slice(0, i - 1).join(".")) ?? o;
    const node = get(o, keys.slice(0, i).join("."));
    if (node && typeof node === "object" && !Array.isArray(node) && !Object.keys(node).length) {
      delete (i === 1 ? o : parent)[keys[i - 1]];
    }
  }
}
function flatten(o, prefix = "", out = {}) {
  if (o && typeof o === "object" && !Array.isArray(o)) {
    const ks = Object.keys(o);
    if (!ks.length && prefix) out[prefix.slice(0, -1)] = {};
    ks.forEach((k) => flatten(o[k], prefix + k + ".", out));
  } else out[prefix.slice(0, -1)] = JSON.stringify(o);
  return out;
}
const gateOf = (path) => GATES.find((g) => GATE_FIELDS[g].some((f) => path === f || path.startsWith(f + "."))) || "G0";

function toast(msg, error = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "show" + (error ? " error" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = ""), error ? 7000 : 3500);
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: { "Content-Type": "application/json", ...(state.me ? { "X-User-Id": String(state.me) } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) {
    const err = new Error(data?.detail || res.statusText);
    err.status = res.status; err.data = data;
    throw err;
  }
  return data;
}

async function busy(button, label, fn) {
  const old = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `<span class="spinner" aria-hidden="true"></span> ${label}`;
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { button.disabled = false; button.innerHTML = old; }
}

const mark = (cls, text) => `<span class="mark ${cls}">${esc(text)}</span>`;
const myRoles = (status) => status.members.filter((m) => m.user_id === state.me).map((m) => m.role_code);
const allowedRoles = (gate, action) => action === "run_checks" ? state.permissions.run_checks
  : state.permissions.matrix.filter((r) => r.gate === gate && r.action === action).map((r) => r.role_code);
const can = (status, gate, action) => myRoles(status).some((r) => allowedRoles(gate, action).includes(r));
const meName = () => state.users.find((u) => u.id === state.me)?.name || "nobody";
function whyNot(status, gate, action) {
  const need = allowedRoles(gate, action).map((r) => ROLE_SHORT[r]).join(" or ");
  const mine = myRoles(status).map((r) => ROLE_SHORT[r]).join(", ") || "not on this project";
  return `Needs ${need}. ${esc(meName())} is ${esc(mine)}.`;
}

// ------------------------------------------------------------------ shell

async function boot() {
  [state.users, state.permissions] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/permissions")]);
  if (!state.users.some((u) => u.id === state.me)) state.me = state.users[0]?.id ?? null;
  $acting.innerHTML = state.users.map((u) => `<option value="${u.id}" ${u.id === state.me ? "selected" : ""}>${esc(u.name)} (${esc(u.organisation)})</option>`).join("");
  $acting.onchange = () => { state.me = Number($acting.value); localStorage.setItem("actingAs", state.me); route(); };
  window.addEventListener("hashchange", route);
  route();
}

function setCrumbs(parts) {
  $crumbs.innerHTML = parts.map((p, i) => (i ? '<span class="sep" aria-hidden="true">/</span>' : "") +
    (p.href ? `<a href="${p.href}">${esc(p.label)}</a>` : `<span>${esc(p.label)}</span>`)).join("");
}

async function route() {
  if (viewer) { viewer.dispose(); viewer = null; }
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  try {
    if (parts[0] === "p" && parts[1]) await projectView(Number(parts[1]), parts[2] || "review", parts[3]);
    else await projectsView();
  } catch (e) {
    $app.innerHTML = `<div class="sheet"><h2>Could not load this page</h2><p>${esc(e.message)}</p><a href="#/">Back to projects</a></div>`;
  }
  $app.focus({ preventScroll: true });
}

// ------------------------------------------------------------------ project list

function miniStair(gates) {
  return `<div class="mini-stair" aria-label="${gates.map((g) => g.id + " " + STATE_TEXT[g.state]).join(", ")}">${
    gates.map((g, i) => `<span class="${g.state}" style="height:${30 + i * 23}%"></span>`).join("")}</div>`;
}

async function projectsView() {
  setCrumbs([{ label: "Projects" }]);
  const projects = await api("GET", "/api/projects");
  const mine = new Set((await api("GET", "/api/me").catch(() => ({ projects: [] }))).projects.map((p) => p.project_id));
  $app.innerHTML = h`
    <section class="hero-line">
      <div>
        <h1>Projects</h1>
        <p>Each project climbs four approvals, from agreed requirements to an approved facade. You decide at each step. The model and its checks are produced for you.</p>
      </div>
      <button id="new-project">Start a project</button>
    </section>
    <div id="new-form"></div>
    <div class="projects">
      ${projects.map((p) => {
        const next = p.gates.find((g) => g.state !== "approved");
        return h`<a class="project-row" href="#/p/${p.id}/review/${next ? next.id : "G3"}">
          <div><h2>${esc(p.name)}</h2><div class="muted small">${esc(p.description)}</div>
            ${mine.has(p.id) ? "" : '<div class="small muted">You are not on this project team</div>'}</div>
          <div>${miniStair(p.gates)}<div class="small muted" style="margin-top:.3rem">${
            !p.brief_valid ? "Brief incomplete" : next ? `Waiting at ${next.id}: ${STATE_TEXT[next.state].toLowerCase()}` : "All gates approved"}</div></div>
          <div class="small">${p.latest_issue ? `<strong>${esc(p.latest_issue.revision)}</strong> ${esc(p.latest_issue.stage)}<br><span class="muted">issued ${fmtDay(p.latest_issue.issued_at)}</span>` : '<span class="muted">Nothing issued</span>'}</div>
          <div class="small">${maturityText(p.maturity)}</div>
        </a>`;
      }).join("") || '<div class="sheet">No projects yet. Start one to enter the first requirements.</div>'}
    </div>`;
  document.getElementById("new-project").onclick = () => newProjectForm();
}

function maturityText(m) {
  const total = (m.assumed || 0) + (m.provided || 0) + (m.confirmed || 0);
  if (!total) return '<span class="muted">No data yet</span>';
  return `${m.confirmed}/${total} inputs confirmed<div class="maturity-bar" style="width:100%;margin-top:.3rem">${maturitySpans(m, total)}</div>`;
}
const maturitySpans = (m, total) =>
  `<span style="width:${(100 * m.confirmed) / total}%;background:var(--confirmed)"></span>` +
  `<span style="width:${(100 * m.provided) / total}%;background:var(--provided)"></span>` +
  `<span style="width:${(100 * m.assumed) / total}%;background:var(--assumed)"></span>`;

function newProjectForm() {
  const slots = [
    ["CUSTOMER_REP", "Customer representative (approves)"], ["CUSTOMER_CONTRIBUTOR", "Customer contributor"],
    ["DESIGN_LEAD", "Design lead"], ["INFO_MANAGER", "Information manager (issues)"], ["REVIEWER", "Technical reviewer"],
  ];
  const opts = (sel) => `<option value="">Nobody</option>` + state.users.map((u) => `<option value="${u.id}" ${u.id === sel ? "selected" : ""}>${esc(u.name)}</option>`).join("");
  const box = document.getElementById("new-form");
  box.innerHTML = h`
    <form class="sheet stack" id="np" style="margin-bottom:1.25rem">
      <h2>Start a project</h2>
      <p class="muted">Enter what you know now. Massing can follow: the design lead proposes it and you approve it at G1.</p>
      <div class="grid-fields">
        <label class="field"><span>Project name</span><input name="name" required></label>
        <label class="field"><span>Short description</span><input name="description"></label>
        <label class="field"><span>Building use</span><input name="occupancy" placeholder="office"></label>
        <label class="field"><span>Minimum GFA (m²)</span><input name="gfa_min" type="number"></label>
        <label class="field"><span>Maximum GFA (m²)</span><input name="gfa_max" type="number"></label>
        <label class="field"><span>Height limit (m)</span><input name="max_height" type="number" step="0.1"></label>
      </div>
      <h3>Team</h3>
      <div class="grid-fields">${slots.map(([code, label]) => `<label class="field"><span>${label}</span><select name="${code}">${opts(code === "CUSTOMER_CONTRIBUTOR" ? state.me : null)}</select></label>`).join("")}</div>
      <div class="row"><button>Create project</button><button type="button" class="secondary" id="np-cancel">Cancel</button></div>
    </form>`;
  document.getElementById("np-cancel").onclick = () => (box.innerHTML = "");
  document.getElementById("np").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const members = slots.map(([c]) => [Number(f.get(c)), c]).filter(([u]) => u);
    const req = {};
    ["gfa_min", "gfa_max", "max_height"].forEach((k) => f.get(k) && (req[k] = Number(f.get(k))));
    const brief = { project: f.get("occupancy") ? { occupancy: f.get("occupancy") } : {}, ...(Object.keys(req).length ? { requirements: req } : {}) };
    try {
      const st = await api("POST", "/api/projects", { name: f.get("name"), description: f.get("description"), brief, members });
      location.hash = `#/p/${st.project.id}/brief`;
      toast("Project created");
    } catch (err) { toast(err.message, true); }
  };
}

// ------------------------------------------------------------------ project shell

function staircase(status, currentGate) {
  const issuedBy = {};
  status.issues.forEach((i) => (issuedBy[i.stage] = i.revision));
  const m = status.maturity;
  const total = (m.assumed || 0) + (m.provided || 0) + (m.confirmed || 0);
  return h`<div class="stair-wrap">
    <nav class="stair" aria-label="Approval gates">
      ${status.gates.map((g, i) => h`<a class="tread" href="#/p/${status.project.id}/review/${g.id}" data-state="${g.state}"
          aria-current="${g.id === currentGate}" title="${esc(g.question)}">
        ${g.unlocks && issuedBy[g.unlocks] ? `<span class="issued">${esc(issuedBy[g.unlocks])}</span>` : ""}
        <span class="riser" style="height:${18 + i * 22}px"></span>
        <span class="label"><span class="gid">${g.id}</span><span class="title">${esc(g.title)}</span>
          <span class="state">${mark(g.state, STATE_TEXT[g.state])}</span></span>
      </a>`).join("")}
    </nav>
    <div class="stair-meta small">
      ${total ? `<div><strong>${m.confirmed}</strong> of ${total} inputs confirmed, ${m.provided} entered, ${m.assumed} system defaults</div>
      <div class="maturity-bar" role="img" aria-label="Data maturity">${maturitySpans(m, total)}</div>` : ""}
      <div class="muted">Brief v${status.version.version_no}, saved by ${esc(status.version.created_by)} ${fmtDay(status.version.created_at)}</div>
    </div>
  </div>`;
}

async function projectView(pid, tab, gate) {
  const status = await api("GET", `/api/projects/${pid}`);
  const nextGate = status.gates.find((g) => g.state !== "approved")?.id || "G3";
  gate = gate && GATES.includes(gate) ? gate : nextGate;
  setCrumbs([{ label: "Projects", href: "#/" }, { label: status.project.name }]);
  const tabs = [["review", "Review and decide"], ["brief", "Brief"], ["issues", "Issued models"], ["team", "Team and roles"], ["history", "History"]];
  $app.innerHTML = h`
    <div class="spread" style="margin-bottom:1rem">
      <div><h1>${esc(status.project.name)}</h1><div class="muted">${esc(status.project.description)}</div></div>
      <div class="small muted">${myRoles(status).length ? "You: " + myRoles(status).map((r) => ROLE_SHORT[r]).join(", ") : "You are not on this project team (read only)"}</div>
    </div>
    ${staircase(status, tab === "review" ? gate : null)}
    <nav class="tabs" aria-label="Project sections">${tabs.map(([k, l]) =>
      `<a href="#/p/${pid}/${k}${k === "review" ? "/" + gate : ""}" ${k === tab ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>
    <div id="tab"></div>`;
  const el = document.getElementById("tab");
  if (tab === "brief") return briefTab(el, status);
  if (tab === "issues") return issuesTab(el, status);
  if (tab === "team") return teamTab(el, status);
  if (tab === "history") return historyTab(el, status);
  return reviewTab(el, status, gate);
}

// ------------------------------------------------------------------ review tab

function fmtValue(v) {
  if (v === null || v === undefined) return '<span class="muted">none</span>';
  if (Array.isArray(v)) return `${v.length} corner points`;
  if (typeof v === "object") {
    const e = Object.entries(v).filter(([, x]) => x !== null);
    return e.length ? e.map(([k, x]) => `${esc(k.replaceAll("_", " "))} ${esc(x)}`).join(", ") : '<span class="muted">none</span>';
  }
  return esc(v);
}

async function reviewTab(el, status, gate) {
  const pid = status.project.id;
  const r = await api("GET", `/api/projects/${pid}/gates/${gate}`);
  const g = r.gate;
  const run = r.run;
  const current = run?.current;
  const failingWaivable = r.checks.filter((c) => !c.passed && c.waivable);
  const blockers = r.checks.filter((c) => !c.passed && c.blocking);
  const ownChange = r.changes_since_approval.filter((c) => c.user_id === state.me);
  const fourEyes = status.project.four_eyes && ownChange.length;
  const canApprove = can(status, gate, "approve");
  const canRun = can(status, gate, "run_checks");
  const canRequest = can(status, gate, "request_changes");
  const prevOpen = status.gates.slice(0, GATES.indexOf(gate)).find((x) => x.state !== "approved");

  let decision;
  if (!status.brief_valid) {
    decision = `<p>The brief is incomplete, so there is nothing to review yet.</p><a class="button" href="#/p/${pid}/brief">Complete the brief</a>`;
  } else if (!current) {
    decision = h`<p>${run ? `The last checks ran on brief v${run.version_no}. The brief has changed since, so the evidence is out of date.` : "No checks have run for this gate yet."}
      Running them generates the draft model and checks it.</p>
      <button id="run" ${canRun ? "" : "disabled"}>Run checks for ${gate}</button>
      ${canRun ? "" : `<div class="why-not">${whyNot(status, gate, "run_checks")}</div>`}`;
  } else if (g.state === "approved") {
    const d = g.last_decision;
    decision = h`<p>${mark("approved", "Approved")} by <strong>${esc(d.decided_by_name)}</strong> (${ROLE_SHORT[d.role_code]}) on ${fmtDate(d.decided_at)}.</p>
      ${d.comment ? `<p class="muted">“${esc(d.comment)}”</p>` : ""}
      ${JSON.parse(d.waivers_json).length ? `<p class="small">Accepted deviations: ${JSON.parse(d.waivers_json).map(esc).join(", ")}</p>` : ""}
      <p class="small muted">Changing any of these inputs, or an earlier gate's, will expire this approval.</p>`;
  } else {
    const unwaivable = blockers.filter((c) => !c.waivable);
    decision = h`
      ${blockers.length ? `<div class="blockers"><strong>Not ready to approve as it stands</strong><ul>${blockers.map((c) =>
        `<li>${esc(c.description)}: ${esc(c.detail)}${c.waivable ? " (your target: you may accept the deviation)" : " (must be fixed in the brief)"}</li>`).join("")}</ul></div>` : ""}
      ${prevOpen ? `<div class="blockers">${prevOpen.id} must be approved first.</div>` : ""}
      ${fourEyes ? `<div class="blockers">You changed these inputs in v${ownChange.at(-1).version_no}, so another authorised person must approve them.</div>` : ""}
      <form id="decide" class="stack" style="gap:.75rem">
        ${failingWaivable.length ? `<fieldset style="border:0;padding:0;margin:0"><legend class="small muted">Accept a missed target</legend>
          ${failingWaivable.map((c) => `<label class="row small"><input type="checkbox" name="waive" value="${c.id}" style="width:auto"> ${esc(c.description)} (${esc(c.detail)})</label>`).join("")}</fieldset>` : ""}
        <label class="field"><span>Comment ${failingWaivable.length ? "(required when you accept a missed target or request changes)" : "(required when you request changes)"}</span>
          <textarea name="comment" placeholder="${failingWaivable.length ? "Why the deviation is acceptable, or what must change" : "What you checked, or what must change"}"></textarea></label>
        <div class="row">
          <button name="approve" value="approved" ${canApprove && !unwaivable.length && !prevOpen && !fourEyes ? "" : "disabled"}>Approve ${gate}</button>
          <button name="changes" value="changes_requested" class="secondary" ${canRequest ? "" : "disabled"}>Request changes</button>
        </div>
        ${canApprove ? "" : `<div class="why-not">Approving: ${whyNot(status, gate, "approve")}</div>`}
      </form>`;
  }

  el.innerHTML = h`
    <div class="review">
      <div class="stack">
        <section class="sheet decision ${g.state === "approved" ? "locked" : ""}">
          <div class="spread"><h2>${gate} ${esc(g.title)}</h2>${mark(g.state, STATE_TEXT[g.state])}</div>
          <p class="question">${esc(g.question)}</p>
          ${decision}
        </section>

        <section class="sheet">
          <h3>Inputs you are deciding on</h3>
          <table><tbody>${r.fields.map((f) => `<tr><td><span class="path">${esc(f.path)}</span></td><td>${fmtValue(f.value)}</td><td class="num">${mark(f.maturity, MATURITY_TEXT[f.maturity])}</td></tr>`).join("")}</tbody></table>
          ${r.fields.some((f) => f.maturity === "assumed") ? `<p class="small muted" style="margin-top:.6rem">System defaults are shown so you can accept or change them. Approving makes them your decision.</p>` : ""}
          <a class="small" href="#/p/${pid}/brief">Change inputs in the brief</a>
        </section>

        ${r.results.length ? h`<section class="sheet"><div class="spread"><h3>What these inputs produce</h3>${current ? "" : mark("stale", "out of date")}</div>
          <table><tbody>${r.results.map((x) => `<tr><td>${esc(x.label)}</td><td class="num">${esc(x.value)}</td></tr>`).join("")}</tbody></table></section>` : ""}

        ${r.checks.length ? h`<section class="sheet"><div class="spread"><h3>Automatic checks</h3><span class="small muted">run by ${esc(run.run_by)} on v${run.version_no}, ${fmtDay(run.run_at)}</span></div>
          <table class="checks"><tbody>${r.checks.map((c) => `<tr><td>${c.passed ? mark("pass", "Pass") : c.blocking ? mark("fail", "Fail") : mark("warn", "Note")}</td>
            <td>${esc(c.description)}<div class="small muted">${esc(c.detail)}</div></td>
            <td class="small muted nowrap">${c.waivable ? "your target" : c.blocking ? "required" : "advice"}</td></tr>`).join("")}</tbody></table>
          ${current && canRun ? `<button class="ghost small" id="rerun">Run again</button>` : ""}</section>` : ""}

        ${r.changes_since_approval.length ? h`<section class="sheet"><h3>Changes since the last approval</h3><ul class="timeline">${r.changes_since_approval.map((c) =>
          `<li><time>${fmtDate(c.at)}</time><div>v${c.version_no} by ${esc(c.by)} <span class="role">${ROLE_SHORT[c.role]}</span><div class="small muted">${c.paths.map(esc).join(", ")}${c.note ? ": " + esc(c.note) : ""}</div></div></li>`).join("")}</ul></section>` : ""}

        <section class="sheet"><h3>Decisions and comments</h3>
          <ul class="timeline" style="margin:.6rem 0 1rem">${[
            ...r.history.map((d) => ({ at: d.decided_at, html: `${mark(d.decision, d.decision === "approved" ? "Approved" : "Changes requested")} by ${esc(d.decided_by_name)} <span class="role">${ROLE_SHORT[d.role_code]}</span>${d.comment ? `<div class="small">${esc(d.comment)}</div>` : ""}` })),
            ...r.comments.map((c) => ({ at: c.created_at, html: `<strong>${esc(c.name)}</strong> <span class="role">${ROLE_SHORT[c.role_code]}</span><div class="small">${esc(c.text)}</div>` })),
          ].sort((a, b) => a.at.localeCompare(b.at)).map((x) => `<li><time>${fmtDate(x.at)}</time><div>${x.html}</div></li>`).join("") || '<li class="muted small">Nothing yet.</li>'}</ul>
          ${can(status, gate, "comment") ? `<form id="comment" class="row"><input name="text" placeholder="Add a comment for the team" aria-label="Comment"><button class="secondary">Post</button></form>` : ""}
        </section>
      </div>

      <div class="viewer" id="viewer">
        ${run ? h`<div class="overlay">
            <div class="chip"><span class="${run.current ? "draft-stamp" : ""}">Draft ${esc(run.stage)} model</span>, brief v${run.version_no}
              ${run.current ? "" : ` ${mark("stale", "out of date")}`}</div>
            <div class="chip controls">
              <label><input type="checkbox" id="t-win" checked> Windows</label>
              <label><input type="checkbox" id="t-space"> Spaces</label>
              <select id="t-storey" aria-label="Show storeys up to"><option value="">All storeys</option></select>
              <a href="/api/projects/${pid}/runs/${run.id}/model.ifc" download>Download IFC</a>
            </div></div>
            <div class="inspector" id="inspector" hidden></div>`
          : `<div class="empty"><div><h3>No model yet</h3><p>Run the checks for ${gate} to generate the draft model you will review here.</p></div></div>`}
      </div>
    </div>`;

  const reload = () => route();
  const runBtn = document.getElementById("run") || document.getElementById("rerun");
  if (runBtn) runBtn.onclick = () => busy(runBtn, "Generating model and checking", async () => {
    await api("POST", `/api/projects/${pid}/gates/${gate}/checks`); toast(`${gate} checks finished`); reload();
  });
  const form = document.getElementById("decide");
  if (form) form.onsubmit = (e) => {
    e.preventDefault();
    const btn = e.submitter;
    const f = new FormData(form);
    busy(btn, btn.value === "approved" ? "Approving" : "Sending", async () => {
      await api("POST", `/api/projects/${pid}/gates/${gate}/decision`, { decision: btn.value, comment: f.get("comment") || "", waivers: f.getAll("waive") });
      toast(btn.value === "approved" ? `${gate} approved` : "Changes requested");
      reload();
    });
  };
  const cf = document.getElementById("comment");
  if (cf) cf.onsubmit = async (e) => {
    e.preventDefault();
    const text = new FormData(cf).get("text");
    try { await api("POST", `/api/projects/${pid}/gates/${gate}/comments`, { text, element_guid: viewer?.selected?.userData.guid || null }); toast("Comment posted"); reload(); }
    catch (err) { toast(err.message, true); }
  };
  if (run) await mountViewer(`/api/projects/${pid}/runs/${run.id}`);
}

async function mountViewer(base) {
  const box = document.getElementById("viewer");
  const insp = document.getElementById("inspector");
  viewer = new ModelViewer(box, {
    onPick: async (el) => {
      if (!el) { insp.hidden = true; return; }
      insp.hidden = false;
      insp.innerHTML = `<div class="muted small">Loading properties</div>`;
      const p = await api("GET", `${base}/elements/${el.guid}`);
      insp.innerHTML = h`<div class="spread"><h3>${esc(p.attributes.Name || p.class)}</h3><button class="ghost small" id="close-insp">Close</button></div>
        <div class="small muted">${esc(p.class)}${p.type ? ", type " + esc(p.type) : ""}${p.material ? ", " + esc(p.material) : ""}</div>
        <div class="small muted">GlobalId ${esc(p.guid)}</div>
        ${Object.entries(p.psets).map(([name, props]) => `<h3 style="margin-top:.6rem;font-size:.85rem">${esc(name)}</h3><table><tbody>${
          Object.entries(props).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${esc(typeof v === "number" ? +v.toFixed(3) : v)}</td></tr>`).join("")}</tbody></table>`).join("")}`;
      document.getElementById("close-insp").onclick = () => { insp.hidden = true; viewer.select(null); };
    },
  });
  try {
    const data = await api("GET", `${base}/mesh`);
    viewer.load(data);
    const spaces = document.getElementById("t-space");
    spaces.checked = viewer.massing;
    viewer.setVisible("IfcSpace", viewer.massing);
    const sel = document.getElementById("t-storey");
    viewer.storeys.forEach((s) => sel.insertAdjacentHTML("beforeend", `<option>${esc(s)}</option>`));
    sel.onchange = () => viewer.showUpToStorey(sel.value || null);
    document.getElementById("t-win").onchange = (e) => viewer.setVisible("IfcWindow", e.target.checked);
    document.getElementById("t-space").onchange = (e) => viewer.setVisible("IfcSpace", e.target.checked);
  } catch (e) { toast("Could not load the model: " + e.message, true); }
}

// ------------------------------------------------------------------ brief tab

function planSvg(points, saved) {
  if (!points?.length) return `<svg class="plan" viewBox="0 0 100 75"><text x="50" y="40" text-anchor="middle" font-size="5" fill="#7c898e">Add corner points to see the outline</text></svg>`;
  const all = [...points, ...(saved || [])];
  const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
  const [minx, maxx, miny, maxy] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const w = maxx - minx || 1, hh = maxy - miny || 1, pad = 0.12;
  const s = Math.min(100 / w, 75 / hh) * (1 - 2 * pad);
  const ox = (100 - w * s) / 2, oy = (75 - hh * s) / 2;
  const tx = (p) => [ox + (p[0] - minx) * s, 75 - (oy + (p[1] - miny) * s)];
  const poly = (pts) => pts.map((p) => tx(p).join(",")).join(" ");
  let area = 0;
  points.forEach((p, i) => { const q = points[(i + 1) % points.length]; area += p[0] * q[1] - q[0] * p[1]; });
  const svgPts = points.map(tx);
  const cx = svgPts.reduce((a, p) => a + p[0], 0) / svgPts.length, cy = svgPts.reduce((a, p) => a + p[1], 0) / svgPts.length;
  const labels = points.map((p, i) => {
    const q = points[(i + 1) % points.length];
    const len = Math.hypot(q[0] - p[0], q[1] - p[1]);
    const [ax, ay] = svgPts[i], [bx, by] = svgPts[(i + 1) % points.length];
    const mx = (ax + bx) / 2, my = (ay + by) / 2, el = Math.hypot(bx - ax, by - ay) || 1;
    let nx = (by - ay) / el, ny = -(bx - ax) / el;
    if ((mx + nx - cx) ** 2 + (my + ny - cy) ** 2 < (mx - cx) ** 2 + (my - cy) ** 2) { nx = -nx; ny = -ny; }
    const anchor = nx > 0.5 ? "start" : nx < -0.5 ? "end" : "middle";
    return `<text x="${mx + nx * 2}" y="${my + ny * 3 + 1}" font-size="3" text-anchor="${anchor}" fill="#4b5a61">${len.toFixed(1)} m</text>`;
  }).join("");
  const corners = points.map((p, i) => { const [x, y] = tx(p); return `<circle cx="${x}" cy="${y}" r=".9" fill="#1f5f7a"/><text x="${x + 1.4}" y="${y + 1.2}" font-size="2.6" fill="#1f5f7a">${i + 1}</text>`; }).join("");
  return `<svg class="plan" viewBox="0 0 100 75" role="img" aria-label="Footprint plan, ${Math.abs(area / 2).toFixed(0)} square metres">
    ${saved ? `<polygon points="${poly(saved)}" fill="none" stroke="#a9b2b4" stroke-dasharray="1.2 1" stroke-width=".4"/>` : ""}
    <polygon points="${poly(points)}" fill="#dcece3" stroke="#2f7d5b" stroke-width=".6"/>${labels}${corners}
    <text x="2" y="72" font-size="3.2" fill="#1d2a30">${Math.abs(area / 2).toFixed(1)} m² footprint${saved ? ", saved outline dashed" : ""}</text></svg>`;
}

function briefTab(el, status) {
  const pid = status.project.id;
  const saved = status.brief;
  let draft = clone(saved);
  const fieldState = Object.fromEntries(status.fields.map((f) => [f.path, f.maturity]));
  const canEdit = Object.fromEntries(GATES.map((g) => [g, can(status, g, "edit")]));
  const errors = Object.fromEntries(status.brief_errors.map((e) => [e.loc, e.msg]));
  const maturityFor = (path) => fieldState[path] || fieldState[path.split(".")[0]] || (get(saved, path) !== undefined ? "provided" : "assumed");

  const fieldHtml = (gate, f) => {
    const v = get(draft, f.path);
    const dis = canEdit[gate] ? "" : "disabled";
    const input = f.type === "select"
      ? `<select data-path="${f.path}" ${dis}><option value="">${f.def ? "Default: " + f.def : "Not set"}</option>${f.options.map((o) => `<option ${v === o ? "selected" : ""}>${o}</option>`).join("")}</select>`
      : `<input data-path="${f.path}" type="${f.type}" ${f.step ? `step="${f.step}"` : ""} value="${v ?? ""}" placeholder="${f.def !== undefined ? "Default " + f.def : f.required ? "Required" : "Not set"}" ${dis}>`;
    const err = Object.entries(errors).find(([k]) => k === f.path || k.startsWith(f.path));
    const changed = JSON.stringify(v) !== JSON.stringify(get(saved, f.path));
    return `<label class="field ${changed ? "changed" : ""}" data-field="${f.path}"><span class="meta"><span>${esc(f.label)} ${f.unit ? `<span class="unit">${f.unit}</span>` : ""}</span>${changed ? mark("provided", "Changed, not saved") : mark(maturityFor(f.path), MATURITY_TEXT[maturityFor(f.path)])}</span>${input}${err ? `<span class="err">${esc(err[1])}</span>` : ""}</label>`;
  };

  const sectionHtml = (gate) => {
    const g = status.gates.find((x) => x.id === gate);
    const editors = allowedRoles(gate, "edit").map((r) => ROLE_SHORT[r]).join(", ");
    const pts = draft.footprint || [];
    return h`<section class="sheet gate-section">
      <header><h2>${gate} ${esc(g.title)}</h2>${mark(g.state, STATE_TEXT[g.state])}</header>
      <div class="owner">${canEdit[gate] ? "You can edit these inputs." : `<span class="lock">Read only for you. Edited by: ${editors}.</span>`}</div>
      ${gate === "G1" ? h`<div>
          <div class="spread"><h3>Footprint corner points (metres, outer face of walls)</h3>${JSON.stringify(draft.footprint) !== JSON.stringify(saved.footprint) ? mark("provided", "Changed, not saved") : mark(maturityFor("footprint"), MATURITY_TEXT[maturityFor("footprint")])}</div>
          ${errors.footprint ? `<div class="err small">${esc(errors.footprint)}</div>` : ""}
          <table class="vertices"><thead><tr><th>#</th><th>x</th><th>y</th><th></th></tr></thead><tbody>
          ${pts.map((p, i) => `<tr><td>${i + 1}</td><td><input type="number" step="0.1" data-vx="${i}" value="${p[0]}" aria-label="Point ${i + 1} x" ${canEdit.G1 ? "" : "disabled"}></td>
            <td><input type="number" step="0.1" data-vy="${i}" value="${p[1]}" aria-label="Point ${i + 1} y" ${canEdit.G1 ? "" : "disabled"}></td>
            <td>${canEdit.G1 ? `<button type="button" class="ghost small" data-del="${i}">Remove</button>` : ""}</td></tr>`).join("")}
          </tbody></table>
          ${canEdit.G1 ? `<div class="row" style="margin-top:.5rem"><button type="button" class="secondary" id="add-pt">Add point</button>
            <span class="small muted">or a rectangle</span><input id="rw" type="number" placeholder="width" style="width:6rem" aria-label="Rectangle width"><input id="rd" type="number" placeholder="depth" style="width:6rem" aria-label="Rectangle depth"><button type="button" class="secondary" id="rect">Use rectangle</button></div>` : ""}
        </div>` : ""}
      <div class="grid-fields">${FIELDS[gate].map((f) => fieldHtml(gate, f)).join("")}</div>
    </section>`;
  };

  const render = () => {
    const a = flatten(saved), b = flatten(draft);
    const changed = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((k) => a[k] !== b[k] && k !== "project.name").sort();
    const changedGates = [...new Set(changed.map(gateOf))].sort();
    const first = changedGates.length ? GATES.indexOf(changedGates[0]) : 99;
    const reopen = status.gates.filter((g, i) => i >= first && g.state === "approved");
    const blocked = changedGates.filter((g) => !canEdit[g]);
    el.innerHTML = h`<div class="brief">
      <div class="stack">${status.brief_valid ? "" : `<div class="blockers"><strong>The brief is not complete yet.</strong> ${status.brief_errors.map((e) => esc(e.loc + ": " + e.msg)).join("; ")}</div>`}
        ${GATES.map(sectionHtml).join("")}</div>
      <aside class="stack impact">
        <section class="sheet">${planSvg(draft.footprint, JSON.stringify(draft.footprint) !== JSON.stringify(saved.footprint) ? saved.footprint : null)}</section>
        <section class="sheet">
          <h3>Save a new version</h3>
          ${changed.length ? h`<p class="small">${changed.length} change${changed.length > 1 ? "s" : ""}:</p><ul class="small">${changed.map((p) => `<li><span class="path">${esc(p)}</span> (${gateOf(p)})</li>`).join("")}</ul>
            ${reopen.length ? `<div class="blockers small">Saving expires ${reopen.map((g) => `<strong>${g.id}</strong>`).join(", ")}. The customer must review and approve ${reopen.length > 1 ? "them" : "it"} again before the stage can be issued.</div>` : `<p class="small muted">No approved gate is affected.</p>`}
            ${blocked.length ? `<div class="blockers small">You cannot change ${blocked.join(", ")} inputs. Undo those changes or ask someone with that role.</div>` : ""}
            <label class="field"><span>What changed and why</span><textarea id="note"></textarea></label>
            <div class="row" style="margin-top:.6rem"><button id="save" ${blocked.length ? "disabled" : ""}>Save version ${status.version.version_no + 1}</button><button class="secondary" id="discard">Discard changes</button></div>`
          : `<p class="small muted">Edit any input you are responsible for. Before saving, this panel shows which approvals the change would expire.</p>`}
        </section>
      </aside></div>`;
    bind();
    if (render.focus) { const t = el.querySelector(render.focus); if (t) { t.focus(); const v = t.value; if (t.setSelectionRange && t.type === "text") t.setSelectionRange(v.length, v.length); } render.focus = null; }
  };

  const num = (v) => (v === "" ? undefined : Number(v));
  const bind = () => {
    el.querySelectorAll("[data-path]").forEach((inp) => {
      inp.onchange = () => {
        const f = Object.values(FIELDS).flat().find((x) => x.path === inp.dataset.path);
        set(draft, inp.dataset.path, f.type === "number" ? num(inp.value) : inp.value || undefined);
        render.focus = `[data-path="${inp.dataset.path}"]`;
        render();
      };
    });
    el.querySelectorAll("[data-vx],[data-vy]").forEach((inp) => {
      inp.onchange = () => {
        const i = Number(inp.dataset.vx ?? inp.dataset.vy), axis = inp.dataset.vx !== undefined ? 0 : 1;
        draft.footprint[i][axis] = Number(inp.value);
        render.focus = `[data-v${axis ? "y" : "x"}="${i}"]`;
        render();
      };
    });
    el.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { draft.footprint.splice(Number(b.dataset.del), 1); render(); }));
    const add = document.getElementById("add-pt");
    if (add) add.onclick = () => { draft.footprint = [...(draft.footprint || []), draft.footprint?.length ? [...draft.footprint.at(-1)] : [0, 0]]; render(); };
    const rect = document.getElementById("rect");
    if (rect) rect.onclick = () => {
      const w = Number(document.getElementById("rw").value), d = Number(document.getElementById("rd").value);
      if (w > 0 && d > 0) { draft.footprint = [[0, 0], [w, 0], [w, d], [0, d]]; render(); } else toast("Enter a width and depth in metres", true);
    };
    const discard = document.getElementById("discard");
    if (discard) discard.onclick = () => { draft = clone(saved); render(); };
    const save = document.getElementById("save");
    if (save) save.onclick = () => busy(save, "Saving", async () => {
      const res = await api("PUT", `/api/projects/${pid}/brief`, { brief: draft, note: document.getElementById("note").value });
      if (res.saved.errors.length) toast(`Saved v${res.status.version.version_no}, but the brief is not complete: ${res.saved.errors[0].loc}: ${res.saved.errors[0].msg}`, true);
      else toast(`Saved v${res.status.version.version_no}`);
      route();
    });
  };
  render();
}

// ------------------------------------------------------------------ issues tab

async function issuesTab(el, status) {
  const pid = status.project.id;
  const stages = [["feasibility", "G1"], ["concept", "G2"], ["developed", "G3"]];
  el.innerHTML = h`<div class="review">
    <div class="stack">
      <section class="sheet"><h2>Issue a stage</h2>
        <p class="small muted">A stage can be issued once its gates are approved and still current. Issuing regenerates the model from the approved brief, checks it again and stamps it ISSUED with a revision.</p>
        <table><tbody>${stages.map(([s, g]) => {
          const ci = status.can_issue[s];
          const allowed = can(status, g, "issue");
          return h`<tr><td><strong>${s[0].toUpperCase() + s.slice(1)}</strong><div class="small muted">${ci.ok ? `Ready: ${GATES.slice(0, GATES.indexOf(g) + 1).join(", ")} approved` : ci.reasons.map(esc).join("; ")}</div>
            ${!allowed ? `<div class="why-not">${whyNot(status, g, "issue")}</div>` : ""}</td>
            <td class="num"><button data-issue="${s}" ${ci.ok && allowed ? "" : "disabled"}>Issue ${s}</button></td></tr>`;
        }).join("")}</tbody></table></section>
      <section class="sheet"><h2>Issued revisions</h2>
        <table class="team-table"><thead><tr><th>Revision</th><th>Stage</th><th>From</th><th>Issued by</th><th></th></tr></thead><tbody>
        ${status.issues.slice().reverse().map((i) => `<tr><td><strong>${esc(i.revision)}</strong></td><td>${esc(i.stage)}</td><td>brief v${i.version_no}</td>
          <td>${esc(i.issued_by_name)}<div class="small muted">${fmtDate(i.issued_at)}</div></td>
          <td class="num nowrap"><button class="ghost" data-view="${esc(i.revision)}">View</button> <a href="/api/projects/${pid}/issues/${esc(i.revision)}/model.ifc" download>Download</a></td></tr>`).join("")
          || '<tr><td colspan="5" class="muted">Nothing issued yet. Approve G0 and G1, then issue feasibility.</td></tr>'}</tbody></table></section>
    </div>
    <div class="viewer" id="viewer"><div class="empty"><div><h3>Choose a revision</h3><p>Select View next to an issued revision to inspect the model that was issued.</p></div></div></div>
  </div>`;
  el.querySelectorAll("[data-issue]").forEach((b) => (b.onclick = () => busy(b, "Issuing", async () => {
    const r = await api("POST", `/api/projects/${pid}/issues`, { stage: b.dataset.issue });
    toast(`Issued ${r.revision} (${r.stage})`);
    route();
  })));
  el.querySelectorAll("[data-view]").forEach((b) => (b.onclick = async () => {
    if (viewer) viewer.dispose();
    const box = document.getElementById("viewer");
    box.innerHTML = `<div class="overlay"><div class="chip"><span class="issued-stamp">Issued ${esc(b.dataset.view)}</span></div>
      <div class="chip controls"><label><input type="checkbox" id="t-win" checked> Windows</label><label><input type="checkbox" id="t-space"> Spaces</label>
      <select id="t-storey" aria-label="Show storeys up to"><option value="">All storeys</option></select></div></div><div class="inspector" id="inspector" hidden></div>`;
    await mountViewer(`/api/projects/${pid}/issues/${b.dataset.view}`);
  }));
}

// ------------------------------------------------------------------ team tab

function teamTab(el, status) {
  const pid = status.project.id;
  const { roles, matrix } = state.permissions;
  const actions = [["edit", "Edit inputs"], ["approve", "Approve"], ["waive", "Accept deviation"], ["request_changes", "Request changes"], ["issue", "Issue"], ["comment", "Comment"]];
  const isIM = myRoles(status).includes("INFO_MANAGER");
  const has = (g, a, r) => matrix.some((m) => m.gate === g && m.action === a && m.role_code === r);
  el.innerHTML = h`<div class="stack">
    <section class="sheet"><h2>Project team</h2>
      <table class="team-table"><thead><tr><th>Person</th><th>Organisation</th><th>Role on this project</th><th>Party</th></tr></thead><tbody>
      ${status.members.map((m) => `<tr><td>${esc(m.name)}</td><td>${esc(m.organisation)}</td><td>${esc(m.role_name)}</td><td class="muted">${esc(m.party)}</td></tr>`).join("")}</tbody></table>
      ${isIM ? h`<form id="add-member" class="row" style="margin-top:1rem">
        <select name="user" aria-label="Person">${state.users.map((u) => `<option value="${u.id}">${esc(u.name)}</option>`).join("")}</select>
        <select name="role" aria-label="Role">${roles.map((r) => `<option value="${r.code}">${esc(r.name)}</option>`).join("")}</select>
        <button class="secondary">Add to team</button></form>` : `<p class="small muted" style="margin-top:.75rem">The information manager maintains the team.</p>`}
    </section>
    <section class="sheet"><h2>Who may do what at each gate</h2>
      <p class="small muted">Rules applied by the server on every action. Approvals also follow the four-eyes rule${status.project.four_eyes ? "" : " (off for this project)"}: nobody approves inputs they changed themselves.</p>
      <div style="overflow-x:auto"><table class="matrix"><thead><tr><th>Role</th>${GATES.map((g) => `<th class="gstart" colspan="${actions.length}">${g}</th>`).join("")}</tr>
        <tr><th></th>${GATES.map(() => actions.map(([, l], j) => `<th class="small ${j ? "" : "gstart"}" style="writing-mode:vertical-rl;transform:rotate(180deg);height:8rem">${l}</th>`).join("")).join("")}</tr></thead>
        <tbody>${roles.map((r) => `<tr><td>${esc(r.name)}<div class="small muted">${esc(r.description)}</div></td>${GATES.map((g) => actions.map(([a, l], j) =>
          `<td class="${j ? "" : "gstart"}">${has(g, a, r.code) ? `<span class="dot" role="img" aria-label="${g} ${l}"></span>` : ""}</td>`).join("")).join("")}</tr>`).join("")}</tbody></table></div>
    </section></div>`;
  const f = document.getElementById("add-member");
  if (f) f.onsubmit = async (e) => {
    e.preventDefault();
    const d = new FormData(f);
    try { await api("POST", `/api/projects/${pid}/members`, { user_id: Number(d.get("user")), role: d.get("role") }); toast("Added to team"); route(); }
    catch (err) { toast(err.message, true); }
  };
}

// ------------------------------------------------------------------ history tab

async function historyTab(el, status) {
  const pid = status.project.id;
  const [versions, audit] = await Promise.all([api("GET", `/api/projects/${pid}/versions`), api("GET", `/api/projects/${pid}/audit`)]);
  el.innerHTML = h`<div class="two-col">
    <section class="sheet"><h2>Brief versions</h2>
      <ul class="timeline" style="margin-top:.75rem">${versions.map((v) => `<li><time>${fmtDate(v.created_at)}</time><div><strong>v${v.version_no}</strong> by ${esc(v.created_by)} <span class="role">${ROLE_SHORT[v.role_code]}</span>
        <div class="small">${v.changed_gates.map((g) => `<span class="role">${g}</span>`).join(" ")} ${v.note ? esc(v.note) : ""}</div>
        <div class="small muted">${v.changed_paths.slice(0, 8).map(esc).join(", ")}${v.changed_paths.length > 8 ? ` and ${v.changed_paths.length - 8} more` : ""}</div></div></li>`).join("")}</ul></section>
    <section class="sheet"><h2>Audit log</h2><p class="small muted">Every action and every refused attempt, with the role used.</p>
      <ul class="timeline">${audit.map((a) => `<li><time>${fmtDate(a.at)}</time><div class="${a.action.startsWith("denied") ? "denied" : ""}">
        <strong>${esc(a.name || "system")}</strong> ${a.role_code ? `<span class="role">${esc(a.role_code.split(",").map((r) => ROLE_SHORT[r] || r).join(", "))}</span>` : ""}
        <div class="small">${esc(a.action.replace("denied.", "refused: ").replace(".", " ").replace("_", " "))}${a.detail ? ": " + esc(a.detail.replace(/[A-Z]+_[A-Z_]+/g, (c) => ROLE_SHORT[c] || c)) : ""}</div></div></li>`).join("")}</ul></section></div>`;
}

boot().catch((e) => { $app.innerHTML = `<div class="sheet"><h2>The portal could not start</h2><p>${esc(e.message)}</p></div>`; });
