# 6. Delivery portal (web interface)

The portal is the customer interface for the whole lifecycle in [05 – Quality-gated delivery](05-quality-gates.md). People enter requirements and design inputs, the system generates and checks the draft model, and the approver reviews the numbers and the 3D model before deciding. Every action is recorded with the person and the role they acted in.

![Projects](img/portal-projects.png)

## Run it

```bash
pip install -e ".[web]"
```

```bash
ifcgen-seed --data data --reset
```

```bash
ifcgen-portal --data data
```

`ifcgen-seed` loads the sample data in about a minute, because it generates and checks every model it creates. `ifcgen-portal` serves the portal at http://127.0.0.1:8000. Choose who you are in **Acting as** (top right). The sample people hold different roles, so switching between them shows what each role can and cannot do.

> **Identity is a demo stand-in.** The acting person is sent as an `X-User-Id` header, and anyone can pick anyone. Put the portal behind your organisation's sign-in (for example a reverse proxy that sets the header from the authenticated user) before using it with real projects.

## Screens

| Screen | Who uses it | What it does |
|---|---|---|
| **Projects** | everyone | All projects, each with a mini staircase showing gate states, latest issued revision and data maturity. "Start a project" creates one with its team and first targets. |
| **Review and decide** (per gate) | approver, reviewer | The gate's question, **why approval is blocked** (failed checks, an earlier gate, four-eyes), the inputs with their maturity, the results they produce, the automatic checks, changes since the last approval, decisions and comments. On the right is the **draft IFC model** in 3D: click an element to see its type, material, property sets and quantities; toggle windows and spaces, cut by storey, download the IFC. |
| **Brief** | customer contributor, design lead | Every input grouped by the gate that owns it, with its maturity. Inputs you are not allowed to change are read-only and name who can. The footprint has a corner-point editor with a live plan. Before you save, the panel lists your changes and **which approvals they will expire**. |
| **Issued models** | information manager, everyone | Issue a stage once its gates are current, then view or download every issued revision. |
| **Team and roles** | information manager | The project team and the full permission matrix (who may edit, approve, accept deviations, request changes, issue or comment at each gate). |
| **History** | everyone | Every brief version (who, role, which inputs, which gates) and the audit log, including refused attempts. |

![Review](img/portal-review.png)

![Brief](img/portal-brief.png)

## Roles and what they may do

| Role | Party | Edit inputs | Approve / accept deviation | Request changes | Issue |
|---|---|---|---|---|---|
| Customer representative | customer | G0 | G0–G3 | G0–G3 | – |
| Customer contributor | customer | G0, G1 | – | – | – |
| Design lead | design | G1, G2, G3 | – | – | – |
| Technical reviewer | delivery | – | – | G0–G3 | – |
| Information manager | delivery | G0 | – | – | feasibility, concept, developed |
| Observer | customer | – | – | – | – |

Everyone on the team except observers may run checks and comment. The matrix is stored in the `gate_permissions` table, so a project can adapt it to its own appointments without code changes.

### Rules the server enforces on every action

1. **Role permission:** the action needs a role that `gate_permissions` allows. Refused attempts are written to the audit log.
2. **Edit ownership:** each changed input is checked against the gate that owns it. One save may not mix gates the person cannot all edit.
3. **Approve what you reviewed:** approval needs a check run on the *current* brief version for that gate. Change the brief and the checks must run again before anyone can approve.
4. **Four-eyes:** nobody approves a gate whose inputs they changed since its last approval (it can be turned off per project with `projects.four_eyes`).
5. **Gate rules from `process.py`:** gates in order, blocking checks pass or are waived with a reason, technical checks never waivable, approvals expire when their inputs change.
6. **Issue:** only the information manager, only when the stage's gates are current. The model is regenerated from the approved brief, checked again and stamped ISSUED with a revision.

## Database

SQLite at `<data>/ifcgen.sqlite3` (schema in `src/ifcgen/web/db.py`). Every table that records an action stores **the user and the role they acted in**.

| Table | Records |
|---|---|
| `users` | people and their organisation |
| `roles` | role catalogue (customer / design / delivery party) |
| `gate_permissions` | gate × action × role: the permission matrix |
| `projects` | project, four-eyes setting, creator |
| `project_members` | who holds which role on which project (a person may hold several) |
| `brief_versions` | every saved brief: JSON, hash, changed inputs, gates touched, note, author and role |
| `check_runs` / `check_results` | each check run: gate, brief version, who ran it, the draft model file, every check result |
| `decisions` | approve / request changes: gate, brief version, check run reviewed, fingerprint, waivers, comment, decider and role |
| `issues` | issued revisions: stage, revision, brief version, file, issuer and role |
| `comments` | review comments per gate, optionally pinned to a model element |
| `audit_log` | every action and refused attempt, with role |

```
users ─┬─< project_members >─ projects ─┬─< brief_versions ─┬─< check_runs ─< check_results
roles ─┘        │                       │                  ├─< decisions
   └─< gate_permissions                 │                  └─< issues
                                        ├─< comments
                                        └─< audit_log
```

## Sample data

`ifcgen-seed` creates fictional organisations and people, then drives four projects through the real service layer. The rules are therefore exercised and the audit logs show both decisions and refusals.

| Project | State it is left in | What it demonstrates |
|---|---|---|
| **Riverside Office** | all gates approved; P01–P03 issued | the full journey; height limit missed → change request → fix → approval; refused attempts (contributor approving, approving without fresh checks, design lead issuing, contributor editing the envelope) |
| **Canal Street Residences** | G0–G1 approved with a **GFA waiver**; G2 waiting for the customer | a waiver refused without a reason, then accepted with one; a reviewer comment on clear height |
| **Northgate Primary School** | G1 and G2 **expired** after the footprint was extended; checks re-run; waiting for Grace | change control after issue; **four-eyes** refusal (Omar changed the footprint, so he may not approve it) |
| **Eastside Logistics Depot** | brief incomplete (no massing) | the empty state: requirements entered, massing still to be proposed |

| Person | Organisation | Roles |
|---|---|---|
| Maya Okafor | Harbourline Developments | customer representative (Riverside, Canal, Eastside) |
| Tom Reyes | Harbourline Developments | customer contributor |
| Eve Martin | Harbourline Developments | observer (Riverside) |
| Grace Lin | Northgate Schools Trust | customer representative (Northgate) |
| Omar Haddad | Northgate Schools Trust | customer contributor and representative (Northgate) |
| Lena Fischer | Atelier Nine Architects | design lead (Riverside, Northgate) |
| Sam Patel | Atelier Nine Architects | design lead (Canal, Eastside) |
| Priya Nair | Calder BIM Services | information manager (all) |
| Jonas Berg | Calder BIM Services | technical reviewer |

## API

All write calls need the `X-User-Id` header. Errors come back as `{"detail": "..."}` with 403 (role), 409 (process rule) or 422 (invalid brief, with `errors`).

| Method and path | Purpose |
|---|---|
| `GET /api/projects` · `POST /api/projects` | list / create (name, description, brief, members) |
| `GET /api/projects/{id}` | full status: brief, gates, maturity, can-issue, team, issues, decisions |
| `PUT /api/projects/{id}/brief` | save a new brief version |
| `GET /api/projects/{id}/gates/{gate}` | review bundle for a gate |
| `POST /api/projects/{id}/gates/{gate}/checks` | generate the draft model and run the checks |
| `POST /api/projects/{id}/gates/{gate}/decision` | `approved` or `changes_requested`, with comment and waivers |
| `POST /api/projects/{id}/gates/{gate}/comments` | comment, optionally pinned to an element GUID |
| `GET /api/projects/{id}/runs/{run}/mesh` · `/elements/{guid}` · `/model.ifc` | draft model for the viewer, element properties, download |
| `POST /api/projects/{id}/issues` · `GET /api/projects/{id}/issues/{rev}/model.ifc` · `/mesh` | issue a stage, download or view a revision |
| `GET /api/projects/{id}/versions` · `/audit` | brief versions, audit log |
| `POST /api/projects/{id}/members` | add a team member (information manager only) |
| `GET /api/users` · `/api/permissions` · `/api/schema` | reference data |

## Implementation notes

* The IFC is tessellated server-side by IfcOpenShell (openings already cut) and sent as compact base64 meshes, cached next to each IFC. The browser only needs three.js, which is vendored under `static/vendor/` (MIT), as is the Archivo font (OFL). Nothing is loaded from a CDN.
* The UI is plain ES modules with no build step: `static/app.js` (screens), `static/viewer.js` (3D).
* Writes are serialised with a lock, which is enough for SQLite and a small team. For many concurrent users, move to PostgreSQL and run generation in a worker queue, because a developed-stage check takes a few seconds.
