# Interior Design Studio: SPEC v1.10 (draft)

**Status:** v1.10 draft (soffits and the height check, photo checks of scan labels, and the new CAP-53). Merging its PR is the owner's approval. v1.9 (the decision log, sync and applying feedback, and the viewer's corners, feedback and ghost labels: Phase 4 parts 1 to 3, with the end-of-phase review round) was merged through PR #31. v1.8 (scenarios and the re-check, Phase 3 part 2) was merged through PR #26. v1.7 (the counter model and landing-area rules, Phase 3 part 1b) is approved by merging PR #17 to PR #19. v1.6 (kitchen rule sources and values for Phase 3; test regime) is approved by merging PR #15 and PR #16. v1.5 (scan review thresholds, as built; delegation rule) is approved by merging PR #13. v1.4 (viewer layout; scan review, CAP-52) is approved by merging PR #11. v1.3 was approved by merging PR #8. v1.2 was approved by the owner in chat on 2026-12-06 (question card on PR #6). v1.1 was approved on 2026-12-05 with all [DEF] defaults accepted. Changes from here on go through the change log (§18).
**Home:** This file at the root of the engine repo is the canonical copy. The owner's Claude project keeps a mirror at `claude/SPEC.md`.
**Public-safe:** no house-specific data appears here. Address, measurements, photos and documents live only in the private data repo.

**Legend:** **[D]** decided by the owner · **[DEF]** default chosen by Claude; change it freely · **[OPEN]** still needs a decision.

**How to change it:** give a section number and the change (e.g. "5.1: use metric"). Each change is logged in §18.

---

## 1. Purpose

Interior Design Studio is a system run by Claude. It keeps an accurate, living model of one house and uses it to plan upgrades, renovations, furniture and decor, including mock-ups, cost and value impact. It learns the household's taste from photos and reactions, and it gets measurably better the more it is used.

### 1.1 Goals
- **G1** A high-fidelity model of the house as it stands, with the source of every value recorded.
- **G2** View the model on a phone, in 2D and 3D.
- **G3** Plan "what if" scenarios that are checked against cited rules.
- **G4** Learn taste through low-effort feedback.
- **G5** Improve itself over time in ways that can be measured.
- **G6** Be useful every day between projects: quick answers, fit checks, reminders.
- **G7** Plan over the full 10+ year horizon and bring ideas forward on its own, not only when asked.

### 1.2 Non-goals
- MVP: the whole house, taste profiles, cost estimates, product sourcing and photo-realistic renders. These come in later releases (§13).
- At any stage, the studio is not an appraisal, engineering advice or a code-compliance sign-off. Structural, electrical and plumbing changes go to licensed professionals.

## 2. Users and constraints
- **[D]** Owner: the only MVP user. Skilled at DIY, not an interior designer.
- **[DEF]** Spouse: joins in R3 for her own taste profile and feedback, via a shared viewer link.
- **[D]** Phone-first.
- **[D]** Owner time is 1–2 hours a week, so:
  - each PR can be reviewed on a phone in about 20 minutes;
  - each phase needs at most 2 owner sessions;
  - each review gets one question card.
- **[D]** The owner plans to stay 10+ years, so recommendations weight livability over resale. Value Impact acts as a guardrail against over-improving.

## 3. Principles
- **P1 One canonical model.** The model lives in the private data repo, and only the orchestrator commits to it.
- **P2 Facts come from tools, judgment from the model.** Geometry, areas, clearances and quantities are computed by scripts, never estimated in prose.
- **P3 Provenance on every value:** its source, date and confidence.
- **P4 Workers propose; the orchestrator decides.** Helper models return structured proposals; they never write to the model.
- **P5 Nothing reviews its own work.** An independent reviewer with fresh context critiques proposals.
- **P6 Fidelity follows the job.** Rooms tied to the next real project get high detail first.
- **P7 Documents age.** Facts taken from documents are dated and re-confirmed before they drive a decision.
- **P8 The feedback loop ships in the MVP**, not as a later add-on.
- **P9 Questions are easy to answer:** multiple choice, with the recommended option first (§7.1).

## 4. Architecture

### 4.1 Components
| Component | What it is | Status |
|---|---|---|
| Engine repo (public) | SKILL.md, agents, schema, rules, scripts, tests, viewer source, synthetic sample house | [D] public · [DEF] name `interior-design-studio` |
| Data repo (private) | House model YAML, scenarios (as branches), decision log, evidence index, photos and scans (regular Git files; see §16.9) | [D] private · [DEF] name `interior-design-studio-data` |
| Orchestrator | Opus, running in the owner's Claude Project with both repos attached | [D] |
| Helper models | Haiku / Sonnet / Opus reviewer, assigned per §4.3 | [D] |
| Viewer | Claude-hosted page: SVG 2D plan plus three.js 3D view. Reads a model snapshot published with the page; feedback is stored in the page's database. | [D] shape · [DEF] tech |
| Scripts | Python with minimal dependencies: pyyaml, jsonschema, numpy, shapely; usd-core only if USDZ parsing is needed | [DEF] |

### 4.2 Data flow
```
capture (scan · photos · tape · documents)
  → worker extraction (JSON proposals with confidence)
  → orchestrator merge (schema validation + conflict rules, §4.4)
  → commit to data repo → validate (scripts, rules)
  → publish snapshot to viewer
  → owner feedback (thumbs + chips) → page database
  → orchestrator sync → decision log commit
  → next suggestions cite the decisions that shaped them
```

### 4.3 Model routing [D]
| Task | Model |
|---|---|
| Interviewing, design judgment, merging, resolving conflicts, owning SPEC.md | Opus (orchestrator) |
| Extracting data from photos and documents, lookups, arithmetic checks | Haiku |
| Drafting layout alternatives, research, code and build tasks | Sonnet |
| Reviewing proposals and PRs | Opus, fresh context |

**Escalation [DEF]:** if a Haiku result fails the schema or comes back with low confidence, it is retried once and then escalated to Sonnet.

**Delegation [D]** (owner, 2026-12-07): the orchestrator hands work to the lowest model in the table that can do it, and does itself only what needs its judgment.
- **The orchestrator keeps:** conversation with the owner and question cards; design judgment and decisions; owning SPEC.md; briefing helpers and checking what they return; merging and committing to the data repo; small follow-ups (about 30 lines or less, such as a wording fix or a one-line bug found while checking a helper's work).
- **It hands off:** writing or fixing code for a phase task, and acting on a reviewer's findings, to `builder` (Sonnet); pulling data out of photos and documents, lookups and arithmetic checks to Haiku; drafting layouts and research to Sonnet; every review of a PR or proposal to `reviewer` (Opus, fresh context, never the agent that did the work).
- **Each hand-off is a written brief:** the task, the SPEC sections, the files to touch, what "done" means (tests, validator, privacy guard), and what the helper must not touch (the data repo, other branches). A brief to a helper who writes to the engine repo carries no house data: real findings are restated with made-up numbers and labels (2026-12-08: real output quoted in a brief reached SPEC.md and was scrubbed before push).
- **PR descriptions say who did what:** which parts a helper built, and which rounds of review ran.

### 4.4 Write and merge rules [DEF]
- Only the orchestrator commits to the data repo's `main`. Workers return patches.
- **Precedence:** tape (H) > scan (starts at M; promoted to H if the bake-off shows it is within tolerance) > dated document > photo estimate (L) > assumed. Owner statements rank with dated documents. A derived value takes the lowest confidence of its inputs.
- A conflict larger than the tolerance (default ±1 in) is flagged and goes to the owner as a question card. It is never silently overwritten.
- Every commit message states what changed and lists the evidence IDs behind it.

## 5. Data model (schema v1)

### 5.1 Conventions [DEF]
- YAML files, validated against JSON Schema (draft 2020-12).
- Units: decimal inches, degrees, ISO dates.
- Coordinates: one house frame. x = east, y = north, z = up. The origin is a reference corner fixed during the first scan, and each floor has an elevation.
- IDs: kebab-case, stable and unique within the house (e.g. `kitchen`, `kitchen-w3`, `kitchen-w3-win1`).
- Provenance:
  - Each entity has a default `prov` block. Any field can override it with `{v, src, ref, date, conf}`.
  - `src` ∈ `tape | scan | photo | doc | owner | assumed | derived | proposal` (`proposal` marks a planned item from a layout proposal, on the whole entity or on one field; everything else describes the house as built)
  - `conf` ∈ `H | M | L`
  - `ref` points to an evidence ID.

### 5.2 Entities
`house`, `site`, `floor`, `room`, `wall`, `opening` (door / window / passage), `fixture` (built-ins: cabinets, counters, appliances, plumbing fixtures), `object` (movable), `system` (HVAC, water heater, electrical, etc.), `evidence` (photo, scan, document, tape session), `measurement` (tape check), `scenario`, `decision`, `rule`.

Added in v1.1:
- `finish`: paint, flooring, tile, hardware (brand, product, color, sheen, room, date).
- `asset`: appliances and equipment (model, serial, manual, warranty, filter and bulb sizes).
- `infrastructure`: supply, drain and vent lines, gas, ducts, bearing lines, circuits.
- `idea`
- `household`: room uses and expected changes. Private.
- `roadmap_item`
- `reminder`
- `journal_entry`
- `product`: for fit checks.

Added in v1.3:
- `zone`: a named area inside a room (`id`, `name`, `kind`, `polygon`), for open-plan spaces where several areas share one outline with no walls between them. Fixtures and objects may name their `zone`. Rules for a kind of space (e.g. the kitchen rules) apply inside zones of that `kind`, or to the whole room when it has no zones. Zone boundaries drawn where there's no wall are `src: assumed`, conf L, until the owner confirms them.

Added in v1.9 (the owner's first feedback on a proposal):
- `corners` on a fixture, optional: `{front-left | front-right | back-left | back-right: {clip: <in>} or {radius: <in>}}`. `clip` is the length of each leg of a 45-degree cut, `radius` a rounded corner, both lengths (a plain number or a measured value). Corners are named as you see the fixture facing it from its front: for a wall fixture the front is the room side and left and right are as you face the wall (the same convention as the namer, §8.2); a freestanding fixture's front is its -y side before `rotation`, so at rotation 0 you face it from the south and the west corner is on your left. One of `clip` or `radius` per corner, each more than 0 and at most half the fixture's width and half its depth (`validate.py`, `VAL-CORNER`; the schema refuses both at once). **Scope** (`corner_scope: top | box`, optional): by default the shape is the countertop's only on a base cabinet, counter, island, peninsula or vanity, and the cabinet below stays square (the owner chose "angled corner on the countertop"); on any other fixture it shapes the whole box. `corner_scope: box` on a counter kind cuts the whole unit (an angled end cabinet), and the plan, 3D and the detail panel draw the body cut too; `top` is refused on any other kind, and a `corner_scope` without `corners` is refused (`VAL-CORNER`). **Stands out (WARN `VAL-CORNER-OVERHANG`, from `validate.py`, since it is a fact about the model's own geometry and not a layout rule):** when the square cabinet corner is not covered by the countertop's cut or rounding, given the recorded `overhang` on that corner's two sides (a side with none recorded counts as 0; the corner's sides are the compass sides its front/back and left/right edges face; `f` and `s` below are the overhangs on the two sides, both measured inward from the top's edges, so the cabinet corner is `s` in along one edge and `f` in along the other). For a `clip` of size `c` it stands out when `f + s < c` (the cut line is `x + y = c`); for a `radius` `r` it stands out when `f < r`, `s < r` and `(r - f)² + (r - s)² > r²` (the rounding is a circle of radius `r` centred `r` in from both edges, and a side overhang of `r` or more reaches the straight part of the edge). Overhang on one side alone covers a clip only when it is at least `c`, and a rounding only when it is at least `r`. The warning says so and names `corner_scope: box`; the detail panel shows the same line (`corner_warnings` in the snapshot). The top is the fixture's width by depth, so an `overhang` is inside the size limit, not added to it. Objects have no `corners`. **Documented limit:** the rules never see a corner shape. The clearance, aisle and walkway checks (§8.2) keep using the full rectangle, so a cut only ever adds room that the checker doesn't count, and a finding is never cleared by cutting a corner. Corners have no tape target (`<id>.corners` is refused as a measurement target).

Added in v1.10:
- `soffit`: a boxed-in part hanging below the ceiling over part of a room (`id`, `polygon`, `bottom` = floor to its underside). Scans based on RoomPlan don't report soffits, so they are added by hand from a mesh scan, a photo or a tape, and a re-import keeps them. `<soffit-id>.bottom` is a tape target, and an untaped soffit is a capture-checklist item. The validator refuses one that isn't below the ceiling (`VAL-SOFFIT`).
- `mount_height` on an object, for something movable that hangs on a wall (a floating shelf). The importer records it for any box whose underside is 6 in or more off the floor; before, such a box was put on the floor and read as a double count.

### 5.3 Example (illustrative values)
```yaml
# rooms/kitchen.yaml (data repo)
id: kitchen
floor: f1
prov: {src: scan, ref: ev-scan-k1, date: 2026-12-05, conf: M}
ceiling_height: 96
polygon: [[0, 0], [150.5, 0], [150.5, 132], [0, 132]]
walls:
  - id: kitchen-w1
    from: [0, 0]
    to: [150.5, 0]
    thickness: 4.5
    length: {v: 150.25, src: tape, ref: ev-tape-k1, date: 2026-12-05, conf: H}
openings:
  - id: kitchen-w1-win1
    kind: window
    wall: kitchen-w1
    offset: 42        # from wall start
    width: 36
    sill: 42
    head: 80
    operable: true
fixtures:
  - id: kitchen-range
    kind: range
    fuel: gas
    wall: kitchen-w2
    offset: 60
    width: 30
    depth: 26
    prov: {src: doc, ref: ev-doc-1, date: 2021-05-01, conf: M}
```

### 5.4 Repo layouts [DEF]
```
engine (public)                      data (private)
├─ SPEC.md                           ├─ house.yaml  site.yaml
├─ SKILL.md                          ├─ floors/  rooms/  systems/
├─ THIRD_PARTY_NOTICES.md            ├─ evidence/index.yaml
├─ agents/                           ├─ evidence/photos/  evidence/scans/
├─ schema/                           ├─ measurements/
├─ rules/  (scan.yaml now; kitchen.yaml, general.yaml in Phase 3)  ├─ scenarios/  (briefs; one branch each)
├─ scripts/                          ├─ decisions/log.yaml
│                                    ├─ decisions/lessons.yaml  scan-answers.yaml
│                                    ├─ library/  (finishes, assets, manuals)
│                                    ├─ infrastructure/
│                                    ├─ ideas/   household.yaml   roadmap.yaml
│                                    └─ journal/  (photos)
├─ viewer/
├─ tests/  (golden/, unit/)
├─ sample-house/  (synthetic only)
└─ .githooks/ + CI privacy guard
```

## 6. Capability backlog
Releases after the MVP were re-sequenced in v1.1 so that no release carries too much (§13). Rows marked ★ were added in v1.1, and ◆ in v1.4.

| ID | Capability | Release |
|---|---|---|
| CAP-01 | Schema v1 + validation | MVP |
| CAP-02 | Scan import (RoomPlan JSON / USDZ) | MVP |
| CAP-03 | Photo extraction worker | MVP |
| CAP-04 | Document ingestion | MVP (formalize) · R2 (generalize) |
| CAP-05 | Tape spot-check workflow + delta log | MVP |
| CAP-06 | Viewer: 2D plan | MVP |
| CAP-07 | Viewer: 3D orbit | MVP |
| CAP-08 | Viewer: detail panel showing provenance | MVP |
| CAP-09 | Scenario branches (as-built vs. proposed) | MVP (one) · R2 (general) |
| CAP-10 | Rules engine + kitchen rule set | MVP |
| CAP-11 | Reviewer agent | MVP |
| CAP-12 | Feedback capture (thumbs + chips) | MVP |
| CAP-13 | Decision log + applying feedback | MVP |
| CAP-14 | Golden tests v0 | MVP |
| CAP-15 | Interview protocol (question cards) | MVP |
| CAP-16 | Privacy guard | MVP |
| CAP-37 ★ | Capture checklists | MVP |
| CAP-52 ◆ | Scan review against building practice and other scans (§6.2) | MVP |
| CAP-17 | Whole-house capture + stitching floors together | R2 |
| CAP-18 | Exterior, lot, footprint closure check against the assessor sketch | R2 |
| CAP-21 | Systems & maintenance watchlist | R2 |
| CAP-38 ★ | Ask the house + house library | R2 |
| CAP-39 ★ | Voice capture | R2 |
| CAP-40 ★ | Google Drive drop folder | R2 |
| CAP-41 ★ | Maintenance calendar (phone reminders) | R2 |
| CAP-42 ★ | Idea inbox | R2 (capture) · R3 (taste tags) |
| CAP-53 ★ | Behind the walls: studs, pipes, ducts and wiring, each with a confidence (added in v1.10) | R2 (first map) · R4 (feeds CAP-46) |
| CAP-19 | Taste profiles (owner, spouse, overlap) | R3 |
| CAP-20 | Photo intake for taste + this-or-that rounds | R3 |
| CAP-22 | Spouse access + feedback tagged by person | R3 |
| CAP-23 | Room design phases (zones → circulation → layout) | R3 |
| CAP-27 | Mood boards | R3 |
| CAP-43 ★ | Life-stage planning | R3 |
| CAP-44 ★ | Will-it-fit check (room + delivery path) | R3 |
| CAP-45 ★ | Sun & light study | R3 |
| CAP-24 | Estimator (quantities, contractor vs. DIY, local price multipliers) | R4 |
| CAP-25 | Value impact guardrail (regional Cost vs Value data) | R4 |
| CAP-26 | Permit, code & HOA flags (jurisdiction and HOA from the data repo) | R4 |
| CAP-28 | Budget sheets | R4 |
| CAP-46 ★ | Cost-to-change map (data captured in R2) | R4 |
| CAP-47 ★ | Multi-year home roadmap | R4 |
| CAP-48 ★ | Contractor scope packet | R4 |
| CAP-49 ★ | DIY quick wins | R4 |
| CAP-50 ★ | Energy upgrades + rebates | R4 |
| CAP-29 | Product sourcing with gate-then-score selection | R5 |
| CAP-30 | Project ledger (quotes, actuals, retrospectives) | R5 |
| CAP-31 | Contractor bid comparison (uses CAP-48 packets) | R5 |
| CAP-51 ★ | Before/after journal | R5 |
| CAP-32 | Estimates calibrated against actuals | R6 |
| CAP-33 | Repeated corrections promoted to rules automatically | R6 |
| CAP-34 | Regression runs whenever instructions change | R6 |
| CAP-35 | Sweet Home 3D / Blender export | R6 (optional) |
| CAP-36 | Photo-realistic renders via an outside image model | R6 (optional) |

### 6.1 How the v1.1 capabilities work [DEF]
- **CAP-37 Capture checklists.**
  - Built from the model's missing or lowest-confidence values that block the next decision.
  - At most 10 items, about 15 minutes. Each item says exactly what to photograph or measure, and where.
  - Shown as a checklist in the viewer, ready for dictation.
- **CAP-38 Ask the house + house library.**
  - Plain-language questions ("what furnace filter size?", "which paint is in the hall?") are answered only from the model and library, with the source and date.
  - If the answer isn't recorded, the studio says "not recorded yet" and adds the item to the next capture checklist. It never guesses.
  - The library holds paint (brand, color, sheen, room, date), flooring, tile, hardware, filters, bulbs, appliance models and serials, manuals and warranties.
- **CAP-39 Voice capture.**
  - The viewer's dictation turns speech like "kitchen, north wall, twelve feet three" into a structured measurement tagged as `src: tape`.
  - It reads the value back before saving.
- **CAP-40 Google Drive drop folder.**
  - The owner drops receipts, manuals, documents, utility bills and photos into one Drive folder.
  - At the start of each session, the studio extracts them, files them as evidence and links them to the model.
  - Uses the owner's Google Drive connector.
- **CAP-41 Maintenance calendar.**
  - Built from the systems watchlist, open inspection items and manufacturer intervals (filters, sump test, alarm replacement, gutter cleaning).
  - Sends reminders to the owner's phone. Each reminder links to the "ask the house" answer it needs, such as the filter size.
- **CAP-42 Idea inbox.**
  - Any photo, link, screenshot or voice note becomes an idea record: room, tags, rough cost band, source.
  - Ideas are reviewed in batches with thumbs and chips. Taste tagging arrives with the R3 profiles.
- **CAP-53 Behind the walls** (owner request, 2026-12-22).
  - A map per wall of what is probably inside it: studs and headers, blocking, supply, drain and vent pipes, gas, ducts and registers, wiring runs and outlet boxes. Stored in the `infrastructure` layer and shown in the viewer as a layer that can be turned on and off, in plan and on each wall's elevation.
  - Every item carries a **likelihood: High, Medium or Low**, its position with a ± range, and the reason in one line. High: found directly (a stud finder, a magnet on drywall screws, an outlet box, an open wall, a photo taken before the drywall). Medium: follows from two or more independent clues (16 or 24 in spacing from a known stud, a register below a chase that lines up on both floors). Low: usual building practice only. A likelihood is about being right, separate from `conf`, which is about how a number was measured.
  - Clues it reasons from: doors and windows (doubled studs and a header at each side), corners, outlets and switches (fixed to a stud's side), fixtures on each floor (wet walls stack), registers, returns, the furnace, water heater and panel, exposed joists and pipes in any unfinished basement or attic, the age of the house, and which walls carry load.
  - It learns: each time the owner confirms or misses one, the result is logged and the rest of that wall is worked out again. Hit rates per likelihood are reported, so High can be shown to mean about 9 in 10, and a level that turns out worse is relabelled.
  - **Never a clearance to drill or cut.** Any answer about a spot names the likelihood, what else could be there, and the check to do first (a stud finder with live-wire detection, power off at the panel, a small pilot hole). Bearing walls, gas and panel work go to a licensed professional.
  - Order: after the whole-house capture (CAP-17), because lining up floors is the best clue; one wall of the test room first, checked with a stud finder, then the rest.
- **CAP-43 Life-stage planning.**
  - A private household profile records who uses each room, how, and the changes expected over 10+ years (kids growing, guests, working from home, aging in place).
  - It flags rooms whose use will change and when, and feeds the roadmap.
- **CAP-44 Will-it-fit check.**
  - Product dimensions come from a link or are typed in. They are checked against the room's placement rules and against the delivery path from an exterior door: door clear widths, halls, turns, stair width and headroom (PATH rules, §8.3).
  - The answer is fits, tight or won't fit, naming the pinch point.
- **CAP-45 Sun & light study.**
  - A script computes the sun's position for the house's orientation and location (stored privately), per room and window, by month and time of day.
  - Shown in 3D. Guides paint undertones, window treatments, and screen or desk glare.
- **CAP-46 Cost-to-change map.**
  - The infrastructure layer (supply, drain and vent lines, gas, ducts, beams and bearing walls, circuits) is captured in R2.
  - R4 adds cost bands per type of change, shown as a color-coded overlay in the viewer: cheap, moderate or expensive to move.
- **CAP-47 Multi-year home roadmap.**
  - Combines projects, system end-of-life dates and life-stage changes into a sequenced yearly plan, with a budget per year, dependencies (e.g. finish plumbing work above a room before new flooring below it) and the best season for each job.
  - Shown as a timeline in the viewer, with a budget sheet.
- **CAP-48 Contractor scope packet.**
  - One document per project, exportable to PDF or Word: scope, inclusions and exclusions, dimensions, photos, finish specs, allowances and schedule constraints.
  - Every bidder gets the same packet, so the quotes are comparable (feeds CAP-31).
- **CAP-49 DIY quick wins.**
  - Weekend projects under a budget the owner sets, matched to the owner's DIY skills and ranked by everyday payoff.
  - Each comes with a materials list and steps.
- **CAP-50 Energy upgrades + rebates.**
  - Utility bills (via CAP-40) set a usage baseline.
  - Candidate upgrades come with a rough cost and savings estimate.
  - Rebates and incentives are looked up when the plan is made, with sources and dates, never from memory.
- **CAP-51 Before/after journal.**
  - Dated photos per room, linked to projects. Shown as a timeline, with an exportable summary of upgrades for resale.
- **Folded in:**
  - HOA rules are part of CAP-26.
  - Big A-vs-B choices (e.g. countertop materials) reuse the decision-helper skill already in the owner's Claude account instead of building a new one.
- **Declined (v1.1):** weekly digest. The owner passed on it, so don't propose it again unless asked.

### 6.2 Scan review (CAP-52, added in v1.4) [D] scope · [DEF] details
The owner asked for it on 2026-12-07, after spotting cabinets that looked crooked in the viewer mockups. A mesh scan of the same room showed they weren't.
- **What it does.** After every scan import, the studio checks the scan against normal building practice and against the other scans of the same space. When something looks off, it asks the owner to confirm it: a fact question on a question card, a tape item on the capture checklist, or a request to rescan part of the room, with instructions for how.
- **Why.** RoomPlan-based scans can force every wall square, and they fit cabinet and appliance boxes on their own, so a scan can look tidy and still be wrong, or look crooked when the house is fine. Mesh scans (e.g. Polycam) measure the real surfaces but label nothing. The two catch each other's mistakes.
- **Checks v0 [DEF]:** thresholds are defaults the owner can change; the full table is `rules/scan.yaml` in the engine repo.

| ID | Check | Flag when |
|---|---|---|
| SCAN-01 | Corners are square. RoomPlan-based exports can square every wall, so this is judged from a mesh scan or a 3-4-5 tape check. When every wall of a scan sits exactly on the house axes, each corner with built-ins on both walls gets a 3-4-5 tape item; a mesh scan judges every corner it shows clearly. | A corner is more than 0.5° off 90° |
| SCAN-02 | Built-ins the scan placed run parallel to the wall they sit on | More than 0.5° off. A box turned more than 15° is set at an angle on purpose (a corner cabinet) and isn't checked |
| SCAN-03 | Built-ins sit against their wall | Most built-ins more than 1 in off the wall, or reaching more than 1 in into it; refrigerators 2 in (they need a vent gap); wall cabinets, hoods and microwaves 0.5 in. Anything reaching more than 2 in past the room's outline is left to SCAN-05 |
| SCAN-04 | Sizes are in the usual range for their kind | E.g. an island between counter height (34.5–37 in) and bar height (40–43 in); a wall cabinet deeper than 15 in, or with its bottom outside 50–60 in off the floor (higher, and over a refrigerator deeper, when it hangs over a refrigerator, range or cooktop); a door narrower than 23.5 in; a ceiling outside 90–110 in |
| SCAN-05 | Labels fit the house | A "window" over a fireplace (one within 24 in of that wall), where a chimney or flue usually runs; an item reaching more than 2 in past the room's outline; a wall more than 6 in shorter than the ceiling (a soffit?) |
| SCAN-06 | Scans of the same space agree | Two scans differ by more than the ±1 in tolerance (§4.4) |

- **What happens to a flag.** Each one becomes a finding (`SEVERITY SCAN-ID: detail`). A single doubtful number becomes a tape item on the capture checklist (CAP-37), where it sorts with the rest by confidence and comes first among items of the same confidence; when several items ask the same reading, the one with the most context keeps it (a mesh run item, then a SCAN-03/SCAN-02 item, then a SCAN-04 item, with the earlier item winning a tie). Three or more doubtful built-ins on one wall put that run in doubt, so it becomes a rescan request (the whole room, slowly along that wall). A question about what something is becomes a fact question. Anything already taped is settled and isn't asked again, and so is a fact question the owner has answered: the answer is logged in the data repo's `decisions/scan-answers.yaml` (what it is about, which check, the answer, date and evidence), and the flag stays in the review as INFO with that answer. A malformed answer is reported (`ANSWER`), never a crash. Nothing in the model changes until the owner answers.
- **Owner corrections survive re-imports.** A correction such as "that window is a TV" is logged in the lessons file (§10, L4) with an action (today: `remove-opening`) and where to find it again (kind, position and size, within 6 in). After a re-import, the review flags anything that came back (`LESSON`) and re-applies the correction when asked. A lesson without an action, or one that would remove something that has tape values, is reported for a check by hand and never applied.
- **Photo checks (v1.10).** A scan's labels are guesses: it can call tall windows a door and it doesn't see a soffit. RoomTrace exports carry a few photos with camera positions. After an import, `scripts/scan_photos.py extract` writes them to a private folder with what should be in each view; the orchestrator (or `photo-extractor`) looks at each scanned opening, built-in and storage box and logs the result in `decisions/photo-checks.yaml` (`{item, kind, scan, result: confirmed | corrected | not-visible, photo, date, note?}`; a check counts only for that scan and that kind, so a rescan or a new label is checked again). `scan_photos.py status` lists what nobody has checked; no layout is proposed in a room until that list is empty or the owner has said to go on. `not-visible` items go on the owner's photo list.
- **Phase:** MVP Phase 2b, after the viewer and before the kitchen rules (§12), because the rules need numbers the owner can trust. Built in two parts: the model checks (SCAN-01 squared-scan detection, SCAN-02 to SCAN-05, lessons) first, then the mesh checks. The mesh is lined up with the room by its walls, and by the built-ins' fronts when the room looks the same turned half a revolution; a mesh that won't line up, whose orientation stays ambiguous, that shows too few of the model's built-ins (a mirrored scan, or another room) or whose built-ins sit nowhere near the model's is reported and changes nothing. Then SCAN-01 judges every corner whose two walls the mesh shows clearly: more than 0.5° off 90° is a WARN (a tape item where both walls carry built-ins, which keeps or adds the 3-4-5 check with the mesh's number), a square corner is an INFO and drops the 3-4-5 item, and a model that isn't squared has its own angle compared with the mesh's; every angle shown to the owner is the real angle inside the room at the corner, so the two corners at the ends of a wall that is turned a little read, say, 88.5° and 91.5°. SCAN-02 checks each run of built-ins for parallel to its wall, and SCAN-06 compares wall positions (the lining-up can't tell which of two opposite walls moved, so a disagreement reads "from wall A to wall B the mesh has the room 2.0 in shorter" and asks nothing; a wall with no opposite wall is named alone), run depths (read from the wall's fitted line where the run stands, and only when both the wall and the run are seen clearly) and island or peninsula countertop heights; a run that is off parallel or whose depth differs by more than ±1 in becomes one tape item (wall to front face at both ends), and a countertop height one tape item; every wall-to-front-face reading has one name, `<room>:<short id>-wall-to-face-left` or `<room>:<short id>-wall-to-face-right` (the built-in's id without its room prefix; left and right as the owner faces the wall), and every item asks it by that name: a run's left end is its first built-in's `-left` and its right end its last built-in's `-right`, and a SCAN-02/SCAN-03 item asks its own cabinet's two. A built-in's SCAN-04 depth, measured wall to the front of the doors, is its `-wall-to-face-left` reading; `<id>.depth` (the built-in's full id) is accepted only as another name for it, so a tape recorded under either settles both and nothing else. When several items ask one reading it stays in the item with the most context (a mesh run item, then a SCAN-03/SCAN-02 item, then a SCAN-04 item) and the others give it up; readings already taped leave every item, and a flag whose readings are all taped stops asking for tape. The item that keeps a left-end reading whose depth is off carries the SCAN-04 note ("the scan says 19.0 in there; usual is 11–15 in", the scan's wall-to-front-face at that end, not the bare box depth); with no such item the SCAN-04 depth item asks that reading on its own, so a deep cabinet at the right end of a run gets its own item for its left end, a different spot from the run's right end. Such an item names its end ("at its own left end (as you face the wall)") and, when that cabinet's right end is already taped or asked by another item, says the right end is measured separately. An island's depth item asks the countertop width, front edge to back edge, since an island stands clear of the walls. An item's rules are those of the readings it holds, and a rescan request mentions the tape measure once. A flag on a run already in a rescan request (one that overlaps the rescan's items) says rescan, not tape, for a depth disagreement; a tilt the mesh itself shows stays a tape item, since a rescan won't settle a tilt that is real, and the rescan's reason mentions it. A mesh measurement that isn't clear enough (too little of a wall in view, a surface too scattered to be a straight wall, face angles that don't back up the positions) changes nothing: the tape check stays.

## 7. Interaction design

### 7.1 Interview protocol [D]
- Multiple choice wherever it applies.
- 2–4 options. For a decision, the recommended option comes first, labeled "(Recommended)". A fact question (e.g. "How many floors?") carries no recommendation. "Other" is always available.
- Each question makes sense on its own. At most 4 questions per card, batched per review.
- Never re-ask something already in the model; check the model first.

### 7.2 Feedback protocol [D] format · [DEF] details
- Every suggestion (layout, product, color, idea) has an ID and gets a thumbs up or down, plus optional chips.
- **Chip vocabulary v0 [DEF]:**
  - Down: too modern · too traditional · too pricey · too busy · wrong color · won't fit · not practical · don't need
  - Up: love the color · love the style · great value · practical · more like this
- **Chips as data [DEF]:** the vocabulary above lives in `rules/feedback.yaml`: each chip has a stable id (`too-modern`, `love-the-color`, ...), a label and the verdict it goes with. The sync script, `validate.py`, the proposal checker and (through the snapshot) the viewer all read it. Three down chips name a style tag (`too-modern` → `modern`, `too-traditional` → `traditional`, `too-busy` → `busy`).
- **Targets [DEF]:** a suggestion is a scenario option, its id is the scenario's id (`<scenario-id>`), and each planned (added or changed) item in it is `<scenario-id>/<item-id>`. `target_kind` says which.
- **Feedback row [DEF]:** what the viewer page stores, one document per target (`schema/feedback-row.schema.json`): `{target, target_kind (scenario|item), verdict (up|down), chips[], note? (≤ 280 characters), scenario, option, room, date (local, YYYY-MM-DD), updated (ISO time)}`. Changing a verdict writes the same document again with a new `updated`.
- **Decision record [DEF]** (`decisions/log.yaml` in the data repo, a `decisions:` list; `schema/decision.schema.json`): `{id, target, target_kind, verdict, chips[], note?, user, date, updated?, scenario, option, room, source (viewer|chat), supersedes?}`. IDs are `dec-<date>-<n>`, numbered through the day. The log is append-only: a later decision on the same target names the earlier one in `supersedes`, and only decisions nothing supersedes are current. `validate.py` checks the schema, that chips are in the vocabulary and go with the verdict, unique ids, that `supersedes` names an earlier decision on the same target, and (a WARN, since a branch may not carry every brief) that the scenario has a brief in `scenarios/`.
- **Sync [DEF]:** `scripts/feedback_sync.py <data-repo> --input rows.json [--user owner] [--dry-run]`. The orchestrator fetches the rows from the viewer page's `feedback` collection and saves them as JSON; the script makes no network calls. Database metadata (any key starting with `_`, `id`, `created_at`, `updated_at`) is dropped and `note: null` counts as no note, before the rows are checked. `updated` is compared as a time (`Z`, an offset and fractional seconds all match), and a chat decision keeps its `updated`, so an older viewer row never lands over it. A row whose target and `updated` are already in the log is skipped, so running it twice changes nothing; every other row is appended with a fresh id, `source: viewer` and `supersedes` set to the latest earlier decision on its target. An unknown chip, a chip of the wrong direction, a target outside its scenario (an item target must start with `<scenario>/` exactly, so `bev-bar/x` is not under `bev`), a malformed row or an `updated` that isn't a time, in a row or in a log entry, stops the whole run (one line, exit 2, nothing written); the log's validation and `sync` use one function for the chip and target checks. It prints `N new, M already logged`. `--add` records a decision given in chat (`source: chat`). The file is edited in place, keeping comments and order.
- **How feedback is applied [DEF]:** `scripts/decisions.py context <data-repo> --room <id>` prints the room's current decisions (with `avoid_tags` for a thumbs-down that named a style chip) as the drafter's input. Every new set of suggestions states which past decisions shaped it: the proposal lists every decision of the context in `decisions_considered`, and each option lists its own in `shaped_by` (§9). `scripts/decisions.py check-proposal <data-repo> <proposal.json>` checks that mechanically (§11.1, GT-07) before a proposal is applied; the reviewer judges whether the decisions really shaped the options (`docs/rubrics/layout-review.md`).

### 7.3 Viewer [D] shape · [DEF] details
- **Screens:**
  - Plan: 2D, with dimensions that can be toggled on and off.
  - 3D: orbit view, with a floor toggle. One finger orbits, two fingers slide and pinch zooms; a Move button switches one finger (and the mouse) to sliding. The point the view circles stays inside the floor's bounding box.
  - Detail panel: tap anything to see its dimensions, source, confidence and date.
  - Scenario toggle: as-built / proposed.
  - Findings list: rule ID, severity and message; tapping a finding highlights it.
  - Feedback: thumbs and chips on proposals and on their planned items (below).
- Phone-first, tested on iPhone. Private to the owner.
- **Sync [DEF]:** Claude republishes the snapshot after every model commit. It pulls feedback at the start of every studio session and whenever the owner says "sync".
- **Layout [D]** (owner's mockup review, 2026-12-07):
  - Bottom tabs: **Plan · 3D · Capture · Review**. Review holds the findings list and feedback, and turns on in Phase 3.
  - The plan opens colored by zone. A Confidence layer recolors it by how sure each value is, and a Dimensions layer toggles wall lengths.
  - Capture shows the current capture checklist (CAP-37) as a list the owner ticks off. Ticks stay on that phone. Tape values go to Claude in chat, which keeps the model's single writer (P1).
  - Units: feet and inches on the plan; decimal inches (with feet and inches beside them) in the detail panel.
- **Snapshot [DEF]:** `scripts/build_snapshot.py` turns the model into one JSON snapshot (schema `viewer-snapshot.schema.json`): geometry the viewer only has to draw, every value with its resolved source, date and confidence, island clearances, and the capture checklist. A taped value more than ±1 in from the model keeps the model's value beside it as a conflict, which the page flags (§4.4). The page carries it inline, so the house data lives only in the private published page, never in the engine repo.
- **Scenarios and findings [DEF]** (Phase 3 part 3): `build_viewer.py` and `build_snapshot.py` take `--scenario <dir>` (repeatable): a checked-out scenario branch of the data repo, a full model folder whose `scenarios/<id>.yaml` records the applied `option` (the orchestrator checks the branches out; the builder reads git only to export a scenario's recorded base commit, below). The snapshot (version 2) holds the house as built, its rule findings (rule ID, severity, message, the entity IDs and room), and per scenario: its ID, the brief's title, the option, the rooms whose items differ (every item of the room, each planned one marked `added` or `changed`; the as-built items it removes), its findings, and the re-check against the scenario's base, paired by the same function `scenario.py check` uses (each finding is `new`, `changed` with what it said before, or unchanged; the base's findings that are gone are listed). **The base is the brief's `base` commit, resolved as `scenario.py check` does (§8.4): exported with `git archive` from the scenario folder when that is a git checkout (a commit the checkout lacks is an error, one line, exit 2); a brief with no `base` is re-checked against the model as built. When the folder is not a git checkout the commit can't be read, so the model passed in stands in and the scenario carries `base_note`, one line saying so (the viewer shows it under the re-check counts).** The removed-item ghosts come from the same base. A planned item is `scenario.planned_items` (§8.4), the one definition the snapshot and `scenario.py check` share. The header's scenario button becomes a menu (As-built, then each scenario by title; off with no scenarios). In a scenario, the plan and 3D draw the scenario's model, planned items with a dashed accent outline and fill (a different color in 3D), removed items as a faint dashed ghost (translucent in 3D) labelled "Removed: <name>" on the plan, and a banner under the title says "Proposed: <title> — not built" with a link back and, under it, a one-line key: "Magenta = new or changed · dashed = removed". The detail panel gives a planned item the source "Proposed (planned)", a New or Changed tag and its notes, and a tapped ghost opens "Removed in this proposal". **Corner shapes and ghost labels [DEF]** (v1.9): the snapshot item carries `outline` (the shaped outline; `footprint` stays the rectangle the rules use) and `corners` (corner, shape, size and scope `top` or `box`) when a fixture has `corners` (§5.2). The plan draws the outline. 3D draws a cut countertop as a 1.5 in slab with the cut over a square cabinet shaded a little darker, so the cut reads from above (a whole-box corner is one extruded outline); both pick as the same item. The detail panel lists each corner ("Front-right corner: 3 in angled cut", with "countertop only" or "whole unit") and, for a countertop-only cut that leaves the cabinet corner standing out, the warning line. A ghost's label goes inside it when the text fits, else in the nearest free spot (it avoids other labels, walls and, as far as it can, items), with a thin leader line when it is not beside its ghost; tapping the label opens the ghost's detail like tapping the ghost. Ghost labels are placed once for the whole floor (labels, walls and wall-length strings of every room are obstacles) and a leader never runs through a planned item; a removed cut countertop keeps its faint edges in 3D. The name is the detail panel's title. The Review tab lists the findings of the current view by severity (SKIP collapsed), with a New, Changed or Gone marker and the new ones first in a scenario, and a count of errors and warnings on the tab; tapping one switches to the Plan and highlights its items. **Feedback in the viewer [DEF]** (Phase 4 part 2): the snapshot (version 3) carries the chip vocabulary (`feedback.chips`, from `rules/feedback.yaml`) and, for each scenario, its feedback `targets`: the scenario itself (`<scenario-id>`) and each planned (added or changed) item (`<scenario-id>/<item-id>`). In a scenario view the Review tab opens with a feedback card for the proposal, and the detail panel of a planned item carries the same control, compact: thumbs up and thumbs down as 44 px buttons with inline icons (pressed state shown and announced), then the chips of that verdict's direction only, an optional note (280 characters) and Save, with "Saved Dec 18" once stored; changing a verdict or chips and saving again writes the same document with a new `updated` time. Nothing shows on the as-built view. Storage is the page's database (`const db = await claude.use("db")`, which resolves `null` when signed out or unavailable, and never on the first script run): one document per target in the collection `feedback`, document id the target with `/` replaced by `__`, fields exactly the feedback row (§7.2). It subscribes to the collection once (`onSnapshot`) and shows saved state, and the card stays "Getting feedback ready…" with Save disabled until a snapshot that is not from the cache arrives (an empty or cached read proves nothing); a 10 s limit, started once the database has answered, turns the card to the disabled message (a late answer still enables it). It never writes on load, writes one document at a time and only on Save, and uses the viewer's local date. With no database, or after a failed call, the control is disabled and says "Feedback can't be saved here"; the rest of the viewer is unchanged. Stored values are shown as text, and chips not in the vocabulary for the verdict are ignored. `sync` (§7.2) turns the rows into decisions.

## 8. Rules engine

### 8.1 Format (adapted from planhaus, MIT)
```yaml
- id: KIT-01
  name: Work aisle, one cook
  applies: pair
  min_in: 36       # below → ERROR
  ideal_in: 42     # below → WARN
  source: NKBA Kitchen Planning Guidelines (edition recorded in the rules file)
  notes: Measured between counter edges and appliance or cabinet faces. Scans don't capture handles, which take about 1–2 in more; tape items measure face to face too, so tape and scan compare.
```
- **Severity:** below `min` → ERROR · below `ideal` → WARN · missing data → SKIP (never ERROR).
- **Output:** `SEVERITY RULE-ID: detail`. Every finding cites its rule.
- NKBA guidance is best practice, not code, so it defaults to WARN. ERROR is reserved for physical conflicts: collisions, blocked doors, and aisles under 36 in.

### 8.2 MVP kitchen rules [D] source · [DEF] values
- **Source [D]** (owner, 2026-12-08): NKBA's current guidelines are the 5th edition (2026, *Kitchen & Bath Planning Guidelines with Support Spaces and Accessibility*), sold only as a book. Until the owner gets it, the values come from NKBA's older free kitchen planning guide (it cites the 2015 IRC and names no edition). `rules/kitchen.yaml` cites that guide and marks each value "not yet checked against the 5th edition". NKBA's published 5th-edition errata redraws the landing area on one side of a sink as 24 × 18 in (it was 25 × 18 in), which confirms KIT-07's 24 in side; nothing else is confirmed yet. The 5th edition renames some guidelines (the work triangle became work route distance; aisles moved under circulation clearances), so the IDs here stay this studio's own.
- KIT-01's ERROR below 36 in is this studio's line for a physical conflict (§8.1), not an NKBA value.
- Rows marked ★ were added in v1.6 at the owner's choice (2026-12-08).

| ID | Rule | Check |
|---|---|---|
| KIT-01 | Work aisle, one cook | WARN < 42 in · ERROR < 36 in |
| KIT-02 | Work aisle, 2+ cooks | WARN < 48 in |
| KIT-03 | Walkway (not a work aisle) | WARN < 36 in |
| KIT-04 | Doorway clear width | WARN < 32 in |
| KIT-05 | Refrigerator landing area | ≥ 15 in on the latch side, or ≥ 15 in within 48 in across |
| KIT-06 | Cooktop landing area | ≥ 12 in on one side and ≥ 15 in on the other |
| KIT-07 | Sink landing area | ≥ 24 in on one side and ≥ 18 in on the other |
| KIT-08 | Prep area | ≥ 36 in wide × 24 in deep, continuous, next to a sink |
| KIT-09 | Dishwasher | Within 36 in of the sink edge; ≥ 21 in of standing space to perpendicular cabinets |
| KIT-10 | Work triangle | Sum of legs ≤ 26 ft; ★ each leg 4–9 ft; no leg cuts through an island or peninsula by more than 12 in |
| KIT-11 | Tall towers | No full-height, full-depth unit between two primary work centers (a recessed tall corner unit is fine) |
| KIT-12 | Seating | 24 in of width per seat, with knee space 18 in deep at a 30 in table, 15 in at a 36 in counter, 12 in at a 42 in counter; behind a seated diner ≥ 32 in where no one walks behind, 36 in where people edge past, 44 in where they walk past |
| KIT-13 | Door conflicts | Dishwasher, oven, refrigerator, freezer and wine-cooler (beverage fridge) doors don't collide when open, with each other or with an entry door |
| KIT-14 ★ | Oven landing area | ≥ 15 in next to or above the oven, or ≥ 15 in within 48 in across when the oven doesn't open into a walkway |
| KIT-15 ★ | Microwave landing area | ≥ 15 in above, below, or next to the handle side of the microwave |

**As built (Phase 3, parts 1a and 1b)** in `scripts/check_rules.py` and `scripts/counters.py`:
- A **work aisle** (KIT-01/02) is the clear distance between two facing work fixtures: counters, cabinets, appliances and islands in the kitchen. A **walkway** (KIT-03) is any other passage: the front of a fixture, or the part of one, that no work fixture faces, up to a wall, a passage opening or loose furniture (an appliance, sink or cooktop set into the fixture, nested as in GEOM-01, is part of it, not something in front of it; the walkway is measured from the fixture's front). KIT-01 is used when one cook is recorded or none is; KIT-02 when `household.cooks` (optional, in house.yaml) is 2 or more, and it is a SKIP when the count isn't recorded.
- KIT-02 has the same studio ERROR line below 36 in as KIT-01 (§8.1: aisles under 36 in). KIT-03 and KIT-04 have no ERROR line, so they only WARN.
- A value within the ±1 in tolerance (§4.4) of a threshold, from a scan and not taped, keeps its severity and gets a note that a tape check would settle it. A taped island aisle replaces the scan's value for the pair it was measured for: the one the capture checklist asked about, which is the nearest fixture facing that island side (a shared helper, `island_aisle_pairs`, gives both tools the same pair and uses the checker's own facing rule, `facing.py` with KIT-01's cutoff, 6 in overlap and look-ahead, so the capture checklist never asks about a pair the checker won't evaluate and a scan error can't move a tape to another pair; a finding for any other pair carries no island target and no tape note; another fixture facing the same side, such as a counter farther off than a tall cabinet, keeps its own scanned value). Whenever the tape and the scan differ by more than the tolerance, an INFO says so ("scan and tape differ by N in, tape is used").
- KIT-13 reads each appliance's `door` block (type, swing depth); no door data is a SKIP. A door is checked against the other unit's body first and against the other unit's open door too; per pair the worse is reported (an ERROR body collision stands in for the door check, but a body that is only touched, INFO, doesn't hide a door-against-door ERROR). An appliance on no wall faces by its recorded `rotation` (0 faces plan south, counterclockwise), but only when the owner or a proposal recorded it: a scanner folds rotations into (-90, 90], so a scanned rotation can't tell front from back and the appliance is a SKIP. An appliance set inside an island, peninsula or cabinet (90% contained) is nested, not a collision. Other-side doors swinging into the kitchen against appliance doors are not yet checked. DOOR-01 reads the opening's `swing`; a door with none is a SKIP. A fixture standing in a doorway (within `doorway_strip_in` of the wall line, across the opening) is judged first, as a static conflict, and isn't arc-checked as well; the text says how far it reaches into the doorway. It needs no swing, so it is found even when the swing isn't recorded (that door is still a SKIP for its arc).
- **Counter model** (`scripts/counters.py`, part 1b(1)), shared by the landing rules and KIT-09 to KIT-12. A **landing surface** is a base cabinet, counter, dishwasher, wine cooler, island or peninsula at least 16 in deep whose top is 28 to 45 in above the floor (NKBA; a height that isn't recorded counts as counter height). Wall-hung pieces (wall cabinets, hoods, anything mounted above 45 in) aren't in the runs. Every other floor-standing piece ends a run, except an undercounter unit (a beverage fridge, an undercounter oven, a microwave drawer) whose top is more than `undercounter_drop_in` (1 in, studio) below a counter it is set into or touches (on either side, whatever ends the run on its other side): the counter carries on over it, since a scan records no separate countertop; a chain of such units is carried whole, and one touching an island (and no wall) joins the island's run. A dishwasher or wine cooler counts at its neighbours' countertop height (a scan records its body). A range never carries, whatever its scanned height. A sink, cooktop or range set into a counter or island (`set_in_fraction`, 0.5, studio), standing under a counter slab, or standing over a carried unit, always cuts the run, whatever its recorded height. An appliance in a housing (a wall oven in a tall cabinet) is measured from the housing's sides. A piece is placed on its wall by its centre and the side of its rectangle that runs along the wall, never by `offset` (scans place fixtures by position and rotation with the wall as a tag), so a piece turned a degree off its wall reads within 0.1 in of a square one. A **run** is everything standing in one wall's counter band (the strip from the wall to the counters' front), whichever wall a piece is tagged to, so a corner cabinet or a pantry on the return wall counts the same either way; landing pieces join across gaps of up to `join_gap_in` (1 in, studio), and a piece within `attach_in` (3 in, studio) of a wall belongs to it. Walls meet when their ends are within `corner_in` (1 in, studio). At an inside joint a run continues onto the next wall when the end pieces are within `join_gap_in` and the next wall's first stretch holds more than a copy of the piece the run ends with and the walk goes on from it (so an empty wall makes no corner, while a split wall still chains); a chamfer wall with no counter of its own is stepped over, clipping where the two outer front lines cross (exact along the front faces for chamfers up to 24 in at 24 in deep; when the counters don't meet, no corner); frontage is measured along the front faces, so each wall's stretch is clipped where the two front lines cross, exactly for any angle (the NKBA corner reading: the frontage on a return counts from the inside corner of the countertop; the clip shrinks to nothing near straight). A joint within `straight_joint_deg` (10 degrees, studio) of straight doesn't count as a corner (scans split a wall into slightly bent pieces): it sets no "round the corner" note, doesn't end KIT-08's straight run, an item straddling or ending at it measures on through it, across several short pieces if need be, and a blocker that doesn't cross the joint on its own wall cuts nothing beyond it. Chains may pass several corners, never an outside corner. An island, a peninsula or a landing piece with no wall is a freestanding run along its long side, with compass ends; touching collinear pieces (a scan's island of several boxes) are one run, and a sink or dishwasher between them joins it. An item in no run can't be judged: a SKIP. Known limits: a peninsula's run doesn't join the wall run it touches; a piece turned more than a few degrees is read by its centre and sides only; a corner cabinet reads the same whichever wall it's tagged to at or under 90 degrees, and drifts by about 0.006 × its depth per degree over 90 (at 100 degrees: 1.4, 1.8 and 2.2 in for 24, 30 and 36 in deep); an item straddling a straight joint is off by up to depth × sin(bend) (0.4 in at 24 in deep and 1 degree); an outward bend within `straight_joint_deg` continues unclipped and one past it ends the run (a cliff); a shallow bay reads short by about 0.84 in per degree of bend for 24 in deep counters; corners are exact to about 162 degrees; past that, with very unequal depths (36 then 16 in), the front-line crossing falls behind a counter's start and is clamped to it (short by 1.6 in at 163 degrees, growing fast after); a fully closed ring of counter can count a corner piece from both ends. A chamfer under about 16 in that holds a counter of its own reads no corner or up to 14 in long, and two chamfers in a row (a corner cut into two short walls) aren't stepped over.
- **Landing rules** (KIT-05 to KIT-08, KIT-14, KIT-15) are best practice: WARN or nothing, never ERROR; missing data is a SKIP; a length within the tolerance of its line that isn't taped gets the tape note. KIT-06 (range or cooktop) needs 12 in on one side and 15 in on the other, counting only counter at the cooking surface's height (NKBA: same height): a scanned box top is read as an upper bound (backguards, scan noise), so a counter drops out only when it is more than `same_level_in` (1 in, studio) above a range's box top (no lower bound for a range, whose box doesn't show its cooking height: a known limit) or, for a cooktop, more than that plus the scan tolerance below it; the text then names it, with the tape note when it is within the scan tolerance of the line; a cooktop recorded with only its thickness counts as level, and a cooking surface in an island or peninsula level with its top also needs `island_behind_in` (9 in, NKBA) of countertop behind it. KIT-07 (sink) needs 24 and 18 in (known limit: NKBA's clause for counter at a different height from the sink isn't checked). KIT-08 needs, on one side of a sink, a straight run (not round a corner) of at least 36 in whose pieces are all at least 24 in deep over those 36 in. KIT-05 (refrigerator) passes with 15 in on the latch side (from `door.type`: hinged left means the latch is on the right as you face it; a french or drawer door takes either side), or a counter with 15 in of frontage facing the fridge's front within 48 in across (KIT-01's facing rule), or, for an undercounter fridge, counter over it or 15 in beside it on either side. KIT-14 applies to wall ovens (a range's oven is KIT-06's): 15 in beside it, counter over an undercounter oven, or 15 in facing it within 48 in, which is read as "doesn't open into a walkway" because a counter facing the oven makes that space a work aisle (KIT-01/KIT-03); known limit: a work aisle that is also a main route still counts. KIT-15 (microwave): 15 in of counter over it (at or below counter height), under its span (hung), or beside its handle side (beside either side for a drawer or drop-down door, whose handle runs across the top); a microwave with no mounting height is a SKIP. When a door type isn't recorded, or is recorded but gives no side (none, a fridge's drop-down, a side-hinged item in an island), the rule and the combining rule are worked out for each possible handle side: when every reading agrees, that is the finding; when every reading falls short it is a WARN naming each reading's shortfall with its handle side; otherwise it is a SKIP that names the side that would pass. A WARN that needs two lengths at once (KIT-06, KIT-07, KIT-08) gets the tape note only when every short length is within the tolerance of its line. **Combining** (NKBA): a counter stretch between two items that each pass alone and each need it must be at least the larger need plus `shared_extra_in` (12 in); an item's need on a side is 0 when it passes without that side, else its smaller line when its other side meets the larger, else the larger. The WARN is reported once, under the rule of the larger need. No sink in the kitchen is one SKIP under KIT-07 that also covers KIT-08 ("the scan didn't find one" is added for a scanned room; the capture checklist asks where it is).
- **Layout rules** (KIT-09 to KIT-12, part 1b(2)) are best practice too: WARN or nothing; missing data is a SKIP. **KIT-09:** each dishwasher's nearest edge is within 36 in of the nearest sink's, measured along the counter when the sink ends the dishwasher's stretch, else in plan; and each side has 21 in of standing space to anything at a right angle to it (the return run's front line at an inside corner, or a freestanding or peninsula face across its side, within the strip beside its open door: its swing depth, else 24 in). A neighbour in its own run (the same run, or one joined at a straight joint) is never at a right angle, however deep; an island or peninsula never counts as its own run. **KIT-10:** the triangle joins the center-front points of the sink, the cooking surface and the fridge: the middle of the face away from the wall the item stands against (by where it stands, not its tag); for a sink or cooktop set into an island, its centre projected onto the island's nearest long edge. With several of a kind, the combination with the smallest total is used. Each leg is 4 to 9 ft, the total at most 26 ft, and no leg runs through the inside of an island or peninsula (touching boxes as one) for more than 12 in. Legs are straight lines; the traffic guideline isn't checked. **KIT-11:** a tall unit (top at least `tall_min_in`, 60 in, studio) of full depth (at least `full_depth_min_in`, 20 in, studio), or a bank of abutting ones, mustn't stand between two primary work centers of different kinds on one run chain (between: its centre lies between them and inside neither). A fridge counts as tall when it stands between two other centers. A unit lying inside the corner square of an inside corner is a recessed corner unit (NKBA) and is fine; a unit housed in a bigger tower isn't reported separately; a tall cabinet, pantry or freezer with no height is a SKIP. **KIT-12:** seating surfaces are islands, peninsulas, counters, and tables or desks of listed kinds (not side, end, coffee, console or night tables); touching boxes are one surface and nearly straight edges one side. Each seat goes to the nearest surface anywhere in the room within `seat_reach_in` (24 in, studio), ties going to the side it faces; a side shorter than KIT-01's facing overlap gets no seat, and only kitchen-scope surfaces are checked: 24 in per seat along the side; knee space from the surface's optional `overhang` (per compass side; tape target `<id>.overhang.<side>`), 18, 15 or 12 in for a 30, 36 or 42 in high surface (nearest height; a tie takes the higher), each box with a seat in front judged at its own height; and the clear distance behind the seats to the nearest wall, fixture or furniture, graded against `behind_default` (`edge_past`, 36 in, studio), with the text saying what 32 in (no one passes) and 44 in (walk past) allow. No overhang recorded is a SKIP that asks for a tape. GEOM-01's tucks rule uses the same table kinds, so a stool overlapping a coffee table is reported. Known limits: a bench is one seat; table kinds are a fixed list; a seat is judged by its centre; a merged side runs from its first start to its last end, so a bent side reads slightly short; touching boxes merge with no alignment test; boxes almost a full join gap apart and also tilted can read as two seating sides.
- **Capture and the checker share their facts** (part 1b(3), `scripts/roomfacts.py`): seat assignment, seating sides, knee space, KIT-11's towers and KIT-15's microwave reading are one code path, so every SKIP part 1b can give has a matching capture item: the fridge's door item also serves KIT-05; a microwave's mounting height (tape) and, when the verdict depends on it, its door type (answer); a seating side's overhang (tape `<id>.overhang.<side>`, worded with the side and the seats); a tall unit's height (tape). Every capture and scan-review item is named by the one namer (which names a hung unit over the only fridge, range or cooktop "the wall cabinet over the fridge"), with each hint once per line. Known limit: a taped height or mounting height ends its capture item but reaches the checker only once the measured value is written into the room file.
- **As-built policy**, one function (`conflict_severity`): if any item involved is planned (`src: proposal` anywhere inside the item: its prov, a field's provenance, a nested block such as `door.swing_depth`; an item in another room, such as one a door swings into, is judged by that room's own provenance and the INFO names that room's source: "the dining room's scan is probably off there"), a conflict is an ERROR. If all items are as built (src `scan`, `tape`, `photo`, `doc`, `owner`, `derived`, or `assumed` or missing), a conflict is a data problem, and it depends on the kind. A static conflict (GEOM-01 overlaps and overhangs, a fixture in a doorway) is INFO. An in-use conflict (a DOOR-01 arc, a KIT-13 appliance door, a WIN-01 covered window) is an ERROR only above `as_built_margin_in` (2 in, studio), and INFO at or under it. INFO text says "the scan is probably off there" when the geometry's src is scan and "the model is probably off there" otherwise, and adds that a tape check would settle it where the reading could be taped. WIN-01 applies the margin across the window and up (a counter top up to 2 in above a scanned sill is INFO). CIRC-01 stays width-based.
- GEOM-01: overlaps and overhangs of 0.25 in or less are ignored (`ignore_in`). Items at different heights don't overlap, and stools or chairs pulled in under a counter or table are not overlaps.
- CIRC-01 is blocked (ERROR) below `min_in` (24 in) and WARN below `ideal_in` (36 in, studio: it matches NKBA's 36 in walkway; planhaus's 90 cm is 35.4 in), graded on the unrounded width; only the text rounds (to 0.5 in), and the JSON `values` keep two decimals. The width search is exact to about 0.01 in, so a width within 0.02 in of the minimum is on the line: a true 24.0 in is a WARN, not an ERROR. A route can't be wider than its narrower doorway, so each route's lines are held to that width less the 1 in tolerance (a narrow door is KIT-04's business). Each route starts in the strip outside its doorway (`mouth_in` 60 deep, seeded `seed_in` 30 out), clipped so it never re-enters the room, never crosses another room's outline, and never overlaps another doorway's strip, so a fixture reaching into a doorway narrows it by its depth and strips can't make a route of their own. Each pinch point is one finding (pinches within `pinch_group_in`, 12 in, are one), named by the two things that pinch it. The expectation is the strictest route through the pinch (the largest ideal). The text states the comparison and names that route: "Between wall W2 and the chair north of the table there's 30 in to walk through, less than the 33 in the doors on the route from the door to the hall on wall W1 to the passage on wall W3 allow (36 in is ideal); the narrower door is the door to the hall on wall W1. 2 other routes from the door to the hall on wall W1 pass here too." The narrower door is named only when the route's two doors differ in width; when both doors are wider than the line it says "below the 36 in ideal" plainly; other routes are counted (and at most one common door named), never listed. Width 0 reads "there's no way through". `ignore_above_in` (30 in, studio): an item whose underside is higher than this doesn't block walking.
- WIN-01: an item flush against the wall (within `flush_in`, 2 in) that covers part of an operable window's opening (between sill and head) by more than `as_built_margin_in` is an ERROR (as built; any amount when planned). The margin applies up the glass and in the approach path too: an as-built counter rising no more than the margin above a scanned sill doesn't count as a tall obstruction. A clear approach that is only too narrow, or a counter lower than the sill but too deep to reach over (`reach_over_max_in`, 27 in), is a WARN. A low counter counts for the reach-over check when it is at least `reach_over_width_in` (12 in, studio) wide, or the window's width if less. The approach text gives the gap and names both neighbours.
- Owner-facing text names every fixture, object and opening by kind plus wall or position, one namer per room (`scripts/names.py`) shared by the checker and the capture checklist. Every name is built from structured parts (kind, wall, position along the wall, landmark, compass, cluster) and only rendered to text at the end; nothing is composed as a string and cut back with a pattern. Every rendered name in a room is unique (cluster members share their cluster's name), checked against the names already taken at every step, and a name has no comma inside it. Left and right are as you face the wall from inside the room, the same whichever way the outline or a wall is listed, and the text outputs say so once ("Left and right mean as you face the wall from inside the room."). What a name says is true among every unit of that kind in the room, fixtures and objects together, a cluster counting as one unit: "nearest L" only for the unit nearest L, "<side> of L" only when no nearer unit of the kind is on that side, compass tags and orders (including "from the left" on a wall) counted against all of them. A landmark's kind is counted across every opening of that kind when any of them has no `to`. Wall hints read as describing the wall: "(the wall behind the range)", "(the wall with the window)", "(next to the wall behind the sink)". Names tell things apart only by what someone in the room can find: width only when every pair differs by 3 in or more (whole inches); things on one wall by their order along it, left to right as you face the wall ("the left door on wall W1", "the 2nd base cabinet from the left on wall W3"); loose things by a landmark on their own wall (doors, windows and passages count) with a name of its own ("the chair nearest the door to the hall", "the storage unit left of the fireplace", "the stool at the peninsula's west end"), never a landmark on another wall for a thing that stands on a wall; when the landmark's kind repeats in the room its own unique name goes in ("left of the 36-in base cabinet on wall W3"); else their order along the wall, else the nearer wall, then compass position ("the north-west chair"; in a row "the southernmost chair", "the chair 2nd from the south"). Items of one kind whose largest centre-to-centre distance is 6 in or less are a cluster (a scanner counting one unit twice); a chain of boxes, each within 6 in of the next but not of the rest, is not one cluster. The cluster is named by where it is ("left of the fireplace"; else its position among that kind's units on the wall; else "on wall W4"), different for every cluster of that kind, its members are "one of the two storage units left of the fireplace" (the count is the cluster's size), and GEOM-01 says once, as INFO, that the scan shows two units on top of each other and "probably counted one unit twice" (three or more: "one unit three times"), closing with "check whether one unit stands there" (a tape doesn't settle a double count). Clusters count as one item when the others are told apart. A wall hint in brackets is given once per line for every rule. Loose items within 6 in of a wall are ordered along it like fixtures. There is no "(1st of 4)" fallback. Rooms are shown by name ("the door to the hall"). Never a scanner label or an ID; IDs are in `entities` only. `--format json` is always a list of room objects, even for one room. An unexpected exception prints one line, "internal error in RULE-ID: ...", and exits 2.
- A DOOR-01 SKIP (door swing not recorded) or KIT-13 SKIP (appliance door not recorded) also becomes a capture-checklist item (targets `<opening-id>.swing`, `<fixture-id>.door`). The owner's answer goes in the room file's `opening.swing` or `fixture.door` block, never in a tape session: the item is settled only from the room file, and `validate.py` reports a measurement target ending `.swing` or `.door` as an error that says so. Rank: scan-review items first (whatever their confidence), then missing-data items, then everything else by confidence.
- Values in `rules/general.yaml` are planhaus's, converted to inches and rounded to the whole inch. Studio values, marked `_source: studio`, all live in the rules files: `flush_in` (WIN-01, 2), `as_built_margin_in` (DOOR-01, WIN-01 and KIT-13, 2), WIN-01's approach width (24), `reach_over_max_in` (27) and `reach_over_width_in` (12), DOOR-01's `doorway_strip_in` (3), the counter model's values on KIT-07, shared by every landing rule: `join_gap_in` (1), `attach_in` (3), `corner_in` (1), `set_in_fraction` (0.5), `straight_joint_deg` (10), `undercounter_drop_in` (1) and `height_slack_in` (1, how far a piece's top may sit below another's and still stand over it); KIT-06's `same_level_in` (1); KIT-11's `tall_min_in` (60) and `full_depth_min_in` (20); KIT-12's `seat_reach_in` (24) and `behind_default` (`edge_past`); GEOM-01's `ignore_in` (0.25), `nested_fraction` (0.9) and `low_z_in` (30), CIRC-01's `ideal_in` (36), `ignore_above_in` (30), `mouth_in` (60), `seed_in` (30) and `pinch_group_in` (12), KIT-03's `min_span_in` (12), and KIT-01's facing cutoff (10 degrees), minimum facing overlap (6 in) and look-ahead (72 in). Known limits: a tape recorded for one pair can later cover a nearer new item, since the tape records no far-side entity; CIRC-01 reports each route's bottleneck only, so pinches in series show only the tightest; two fixtures turned more than 10 degrees from square don't count as facing, so a skewed island is read as a walkway; CIRC-01's doorway strips can bridge a wall into a narrow slot of a U-shaped room (a slot narrower than about 30 in joins the two arms); a fixture's `rotation` is a bare number with no path for an owner-recorded rotation; the checker takes the tightest gap across the whole run in both directions, so a skewed or multi-fixture run can differ from capture's reading by a fraction of an inch; capture has no `--rules` option and reads the default rules directory (the same as the checker's today). Still in code, not in a rules file: the ±1 in scan tolerance (§4.4, a command-line option), the default door height (80 in, used when a door has none), the 0.25 in search resolution and 0.3 in notch used to locate a CIRC-01 pinch, the capture checklist's 60 in cutoff for island aisles, and the counter model's numeric tolerances: float noise (1e-6), a front edge within about 45 degrees of a run's axis read as along it (`PARALLEL_COS` 0.7), a clip under 0.05 sq in read as a touch, freestanding pieces collinear when their centre lines are within a quarter of the smaller depth, 2 in probes for a wall's inside and a corner's bisector, and KIT-06's 20 in cutoff below which a cooktop's recorded height is read as its thickness. A test checks that every rule value is read by the code (`check_rules.py` or `counters.py`); `_source` keys are documentation.

Adapted from planhaus and converted to inches:
- DOOR-01: door swing arc is clear
- WIN-01: operable windows can be reached
- GEOM-01: no overlapping items, nothing outside the room, nothing going up into a soffit or the ceiling (v1.10: ERROR when planned, INFO between as-built items; a planned item over by less than the noise, or one that fits by less than the scan tolerance under a height nobody has taped, is a WARN; a planned item with no height, or a hung kind with no `mount_height`, is a SKIP; a tape reading replaces the model's height)
- CIRC-01: main walking route between doorways is clear

### 8.3 Later rule sets [DEF] (values set in the release that needs them)
- **PATH-01 to PATH-03 (R3, will-it-fit):**
  - PATH-01: door clear width vs. the item's smallest cross-section.
  - PATH-02: hall turns (item length vs. hall widths at the corner).
  - PATH-03: stair width and headroom.
- **General room rules (R3):** the rest of the planhaus table (seating, dining, bed, TV, rugs, proportions), converted to inches.
- **Code, permit and HOA flags (R4):** each flag cites its jurisdiction or HOA document and the date it was checked.

### 8.4 Scenarios and the re-check (Phase 3 part 2) [DEF]
- **A scenario is a branch** of the data repo, `scenario/<id>`, cut from `main`. Its brief is `scenarios/<id>.yaml` on `main`: `{id, room, title, brief, status, date}`, where `status` is one of `draft`, `reviewed`, `presented`, `accepted`, `declined`. On the branch the same file also records the option that was applied (`option`, `base`: the `main` commit it was cut from, `applied`: date). The model on `main` never holds planned items; a scenario's edits live only on its branch until the owner accepts it. `validate.py` checks every brief against `scenario.schema.json` (valid YAML, the required fields, a known status, an existing room, `id` matching the file name, and `base` and `applied` whenever `option` is set); a brief holds no facts or entities.
- **Patch format** (the `layout-drafter`'s output, `schema/agents/layout-drafter.output.schema.json`): `{room, scenario, options[2..3]}`. The proposal also has `decisions_considered` (every current decision of the room's context, §7.2). Each option has `id`, `title`, `rationale`, `shaped_by` (the decision IDs that shaped it; empty only when the room's context is empty), optional `tags` (style tags) and `decisions_note`, `expected_findings` (plain text, never computed clearances), `structural` (each change that touches a bearing wall, plumbing, gas or a new circuit, for a licensed pro; empty when none) and `patch`:
  - `add`: new fixtures or objects (`list: fixtures | objects`, then the room schema's fields for that list, without `prov`). IDs must be new in the house.
  - `remove`: IDs of fixtures or objects in the room.
  - `change`: `{id, set: {...}}`, where `set` may hold `position`, `offset`, `rotation`, `wall`, `zone`, `width`, `depth`, `height`, `mount_height`, `overhang`, `corners`, `corner_scope`, `door`, `notes`. A changed `overhang` is merged side by side, changed `corners` corner by corner (a corner named is replaced whole, so a `clip` can become a `radius`; corners not named keep their shape; a corner size is a measured value stamped `src: proposal`; an object has no `corners`) and a changed `door` field by field: sides or fields not named keep their values. A changed `door.type` marks the item's provenance like a position does, and a door change on an item that has no door must give the `type` (a swing depth alone would leave a door with no type, which KIT-13 skips silently; `apply` refuses it); `notes` replaces the item's notes and leaves its provenance alone. An item can't be both removed and changed, or changed twice.
  - Walls, openings and zones are not patched in the MVP.
- **A planned item (one definition, `scenario.planned_items`):** an item (fixture, object or opening) with `src: proposal` anywhere inside it (the checker's `has_proposal`, §8.2) that the base does not have (`added`) or that differs from the base's item in anything but its provenance and `notes` (`changed`). A proposal the scenario inherited from its base and did not touch is not planned, so a scenario cut from a base that already holds planned items marks only its own. With no base to compare, every proposal is `added`. `scenario.py check` and `apply` mark findings "(planned)" by it and the viewer snapshot's `plan` marks and feedback targets use it.
- **Corners and the re-check:** `add` may carry `corners` (plain numbers). An oversize or doubled corner fails validation, so `apply` restores the room file. Because the rules read the full rectangle (§5.2), the re-check never reports a change in findings from a corner shape alone.
- **Applying** (`scripts/scenario.py apply <model> --proposal <json> --option <id>`) is all or nothing. It checks the proposal against its schema and the model (the room exists; added IDs are new; removed and changed IDs exist in the room; walls and zones named exist in the room), patches the room file in place (only the touched items' lines change; a comment inside a changed item is not kept), runs `validate.py`, and restores the room file on any validation ERROR (exit 2, one line). Rules-checker ERRORs don't stop an apply: they are what the report shows. Every added item gets `prov: {src: proposal, date, conf: L, note: <option id>}`. A changed number is written as a measured value with the same provenance; a changed `position`, `rotation`, `wall` or `zone` (which can't carry their own provenance) sets the item's `prov` to `proposal` and keeps the old provenance in its `note`. So every planned geometry edit is `src: proposal` somewhere inside its item (a `notes`-only change is not a planned edit), and the checker's as-built policy (§8.2) treats it as planned. `apply` refuses a git checkout on `main`. `--dry-run` runs every check and writes nothing (the orchestrator lints a drafter's output this way before a retry).
- **Re-check after every edit.** `scripts/scenario.py check <model> [--base <dir or git ref>] [--room <id>] [--format text|json]` runs the validator and the rules checker on the scenario and on its base (default: the `base` commit in the scenario's file when the branch is `scenario/<id>` or `scenario/<id>-<suffix>`, else the merge base with `main`; exported with `git archive`, and named in the report; the viewer's re-check reads the brief's `base` the same way, §7.3) and reports the change: **new**, **gone** and **changed** findings (same rule and items, different severity or values), and how many are unchanged. Findings are matched by room, rule, the items they name and the checker's `target` value, identical text pairing first; findings left over on both sides are then paired by room, rule and items alone (a `target` can come and go with the tape facing rule), so an unchanged finding is never shown as both new and gone. A finding naming a planned item says so. `apply` ends with the same report against the model just before the edit, the data repo's post-commit hook prints it on every commit to a `scenario/*` branch, and the data repo's CI runs it there too. Exit codes follow the checker: 0 with no ERROR in the scenario, 1 with one, 2 for a usage or data problem.
- **Propose flow** (`propose <room>`, SKILL.md): the orchestrator writes the brief; the `layout-drafter` (Sonnet) returns 2–3 options; each is linted (`--dry-run`), applied on its own branch (`scenario/<id>-<option suffix>`) and re-checked; a fresh `reviewer` (Opus) judges each option with the re-check report, the rules and the decision log (`docs/rubrics/layout-review.md`); only then does the owner see the options, each with its new findings worst first, citing rule IDs.
- **The viewer** shows each scenario next to the house as built, with its findings and the re-check marked on them (§7.3). The orchestrator checks out each presented or accepted scenario branch and passes it to `build_viewer.py --scenario`; the viewer page reads the checker's results from the snapshot, so it needs no git.

## 9. Agents and skills
- **SKILL.md (engine):** when to use the studio, the interview protocol, phase discipline and session commands.
- **Agent contracts:** every agent returns JSON that is validated against the schema, and no agent writes to a repo.
  - `photo-extractor` (Haiku)
    - In: a photo plus room context.
    - Out: `{room_id_guess, items[{kind, finish, color, est_dims_in?, conf}], features[], issues[], questions[]}`
  - `doc-extractor` (Haiku)
    - In: document pages.
    - Out: `facts[{path, value, unit, page, doc_date, conf}]`
  - `layout-drafter` (Sonnet)
    - In: room model, rules, brief and the decision context (`scripts/decisions.py context`, §7.2).
    - Out: 2–3 scenario patches, each with its rationale, the decisions that shaped it (`shaped_by`) and optional style `tags`; the proposal lists every decision of the context in `decisions_considered` (format in §8.4).
  - `reviewer` (Opus, fresh context)
    - In: scenario, checker output, rules and evidence.
    - Out: pass/warn/fail per item, with evidence. It can send work back a phase.
  - `builder` (Sonnet)
    - Code tasks, delivered as PRs. The orchestrator reviews each PR before it reaches the owner.
  - `idea-scout` (Sonnet, R3+)
    - In: model, taste profiles, decision log, roadmap and idea inbox.
    - Out: ranked ideas, each with a cost band, payoff score, rationale and the decisions it took into account.
  - `price-researcher` (Sonnet, R4+)
    - Looks up current prices, rebates and permit or HOA rules.
    - Every figure comes with its source and the date it was checked.
- **Session commands [DEF]:**
  - MVP: `sync` · `status` · `ingest <files>` · `check <scenario>` · `propose <room>` · `review` · `capture`
  - Added later: `ask <question>` (R2) · `fit <link or dimensions>` (R3) · `idea <note>` (R2) · `roadmap` (R4)

## 10. Feedback and self-improvement
**MVP**
- **L1 Decision log → next suggestions** (§7.2): `sync` appends the viewer's thumbs and chips to `decisions/log.yaml`; `decisions.py context` feeds the current ones to the next layout-drafter run; `decisions.py check-proposal` refuses a proposal that leaves one out or keeps a style the owner passed on; the reviewer judges that the decisions really shaped each option. GT-07 covers the mechanics.
- **L2 Measurement deltas:** every tape check is logged against the model, along with error statistics per capture method. Scan precedence is adjusted from this data.
- **L3 Golden tests** (§11.1) run on every PR that touches SKILL.md, agents, rules or scripts.
- **L4 Lessons file:** owner corrections are logged. When the same correction happens a second time, the next PR proposes a rule or skill edit for the owner to approve.

**Later**
- R2: every "not recorded yet" answer from "ask the house" feeds the next capture checklist, so the model fills its own gaps.
- R3: taste profiles built from decisions, which the owner can read and correct. Feedback on ideas re-ranks the idea scout's suggestions.
- R4: roadmap changes are logged with their reasons.
- R5: actual costs and hours captured per project.
- R6: estimates calibrated from actuals, lessons promoted automatically, regression suite.

**Metrics [DEF]**
| Metric | Target |
|---|---|
| Share of suggestions given a thumbs up | Rising |
| Median tape-vs-model error | ≤ 0.5 in |
| Repeated corrections | Falling |
| Golden test pass rate | 100% to merge |

## 11. Quality

### 11.1 Golden tests v0 [DEF]
| ID | Check |
|---|---|
| GT-01 | Closure: the kitchen outline closes, and its computed area matches the scan within 1% |
| GT-02 | Tape agreement: ≥ 6 tape checks (2 walls, 2 openings, ceiling height, 1 aisle), all within ±1 in |
| GT-03 | Aisle rule: a synthetic 40 in aisle gives a KIT-01 WARN, not an ERROR; 34 in gives an ERROR |
| GT-04 | Missing data: with no appliance door data, KIT-13 gives SKIP, never ERROR |
| GT-05 | Door swing: a synthetic blocked door produces a DOOR-01 finding |
| GT-06 | Provenance: every numeric field in the data repo has source, date and confidence (schema check) |
| GT-07 | Feedback applied: after a thumbs down marked "too modern", the next suggestion set cites that decision and leaves out modern-tagged picks (the citing and the tags are checked by `decisions.py check-proposal`; whether the decision really shaped the options is the reviewer's, against `docs/rubrics/layout-review.md`) |
| GT-08 | Privacy: a commit to the engine repo containing a photo, a scan or a private string is blocked |
| GT-09 | Question format: a generated question card follows §7.1 (judged against a rubric) |
| GT-10 | Capture checklist: targets the missing or lowest-confidence values that block the next step; at most 10 items |
| GT-15 | Scan review: a synthetic cabinet run tilted 1.5° and set 2.5 in off its wall gets SCAN-02 and SCAN-03 flags and a tape or rescan request; a square, flush run gets none |
| GT-16 | Re-check after an edit: on the sample house, a synthetic option that sets a base cabinet into the island aisle gives a new ERROR naming the planned cabinet; an option that adds counter along a free wall gives no new ERROR; a patch naming a missing ID is refused (exit 2) and leaves the model byte-for-byte unchanged |
| GT-17 | Heights: a planned cabinet taller than the soffit or the ceiling above it gives a GEOM-01 ERROR; one that fits gives none |

**Tests added with later releases [DEF]:**
- GT-11 (R2): "Ask the house" answers with source and date, and says "not recorded yet" instead of guessing.
- GT-12 (R3): Will-it-fit names the correct pinch point on a synthetic delivery path.
- GT-18 (R2): Behind the walls: every item has a likelihood, a ± range and a reason; an answer about drilling always names the check to do first; logged hit rates are High ≥ 85%, Medium ≥ 60%.
- GT-13 (R3): Computed sun position matches a reference solar table within 1°.
- GT-14 (R4): The roadmap never schedules a project before one it depends on.

Synthetic tests use `sample-house/`. Tests on the real house run only in the data repo's CI.

### 11.2 Test regime [D] (owner, 2026-12-08)
Each level runs only what it needs. Coverage is guaranteed where the code changed, not by rerunning everything.

| When | Runs | Typical time |
|---|---|---|
| Every commit | Privacy guard, `validate.py sample-house`, and the tests mapped to the changed files (`scripts/test_select.py`) | A leaf script (rules checker, question card, guard): seconds (measured 2 to 8 s). A core module (`validate`, `names`, `capture_checklist`, `scan_review`, `scan_mesh`, `import_roomtrace`, `yamlio`, `rules/*`): about 40 to 50 s, still less than the full suite. Docs only: none |
| Each review-fix round | The above, plus the golden tests and the default naming fuzz | About 10 s more than the commit level |
| Before a PR (CI) | The full suite in parallel, and at least 90% coverage of the lines the PR changed | About 1 to 1.5 min (70 s measured with coverage on 2 cores) |
| End of a phase | The full suite with the slow tests; the reviewer's mutation pass on every changed function; a smoke run on the real house (data repo CI) | a few min |

- **The map:** `tests/impact.yaml` links each source file to the test files that exercise it. It is rebuilt from coverage contexts (`scripts/test_select.py --rebuild`) at the end of each phase, and whenever a new test file or script is added. Changes to `tests/conftest.py`, `pytest.ini`, `requirements*.txt`, CI or `sample-house/` select the full suite. Changes to a mapped file in `rules/`, `schema/` or `agents/` select its consumers; a new, unmapped file there selects the full suite, as an unmapped script does. A changed test file always runs, with the test files that import it. Tests that read a repo file by name (for example the notices file) are mapped to it. The hook tests the working tree, not the staged snapshot, and a commit made with `IDS_SKIP_TESTS=1` or `--no-verify` is not re-tested by later hooks; CI is the backstop. A change-tracking plugin (testmon) was measured and rejected: the session memo of mesh registration hides real dependencies from it.
- **Slow tests** are marked `slow`, excluded by default, and run at phase end. These are the large naming fuzz and the extra mesh-registration angles.
- **Mutation pass:** the reviewer changes the key comparisons of each changed function. Every surviving change gets a test, or a written reason in the PR.
- **Independent checks:** a property test works out its answer without calling the code under test (as the naming fuzz does for left/right).
- **Real-house smoke (data repo CI, `.github/workflows/smoke.yaml` on the data repo's `phase3-data` branch):** every data-repo push runs validate, scan review, the capture checklist and the rules checker on the real model. It fails on a crash or exit code 2. Findings are expected and don't fail it.
- **Privacy fingerprints:** besides the denylist, the guard blocks a private list of the real house's precise values (numbers with 2 or more decimals, from every text file of the data repo) anywhere in the engine repo. The list is built from the data repo (`scripts/make_fingerprints.py`) and kept outside the engine repo, like the denylist.

### 11.3 Definition of done (each PR)
- The schema validates.
- Golden tests pass, and so does the full suite in CI, with ≥ 90% coverage of changed lines (§11.2).
- The reviewer has passed it.
- The owner can review it in about 20 minutes.
- Any UI change has been tested on a phone.

## 12. MVP plan
| Phase | Claude builds | Owner does | Exit |
|---|---|---|---|
| **0 Foundations** | Repos (created after the owner approves), SPEC.md, schema v1, SKILL.md, privacy guard, golden test harness, sample house, planhaus fit test | One session (about 60 min): scan the kitchen with 2–3 RoomPlan apps, take 6+ tape measurements, shoot the kitchen photo set | Scanner chosen on error data; fit-test verdict recorded |
| **1 Capture + import** | Scan parser (non-right-angle walls supported), photo and document extraction, merge rules, validation scripts, capture-checklist generator | Answer one question card on conflicts; work through one capture checklist (about 15 min) | GT-01, GT-02, GT-06, GT-10 pass |
| **2 Viewer** | Hosted page: plan, 3D, detail panel, capture tab; snapshot builder | Phone test (about 20 min) | Exit criterion 2 |
| **2b Scan review** | Scan review (CAP-52, §6.2), owner corrections re-applied after re-import | Rescan the kitchen; answer one question card | GT-15 passes; flags on the kitchen resolved |
| **3 Scenario + rules** | Proposed-layout branch (test scenario: beverage bar on the opposite kitchen wall), rules table, checker, automatic re-check after edits, reviewer | Review the proposal and its findings | GT-03 to GT-05 pass; exit criterion 3 |
| **4 Feedback loop** | Thumbs and chips in the viewer, sync, decision log, applying feedback | Give feedback on 2 rounds of suggestions | GT-07 passes; exit criterion 4 |
| **MVP review** | Retrospective, lessons promoted into SKILL.md and rules | Answer one retrospective card | R2 scope confirmed |

**MVP exit criteria [D]** (all four required):
1. The model matches tape within ±1 in.
2. The viewer works on a phone.
3. There is one proposed layout whose warnings cite rule IDs.
4. Feedback visibly shapes the next pick.

**Scanner bake-off [DEF]:** 2–3 RoomPlan-based apps that export JSON or USDZ, picked in Phase 0 on price and export format.

## 13. Releases after MVP
| Release | Theme | Capabilities |
|---|---|---|
| R2 | Whole house + everyday use | CAP-17, 18, 21, 38, 39, 40, 41, 42, 53 · CAP-04 and CAP-09 generalized |
| R3 | Taste + ideas | CAP-19, 20, 22, 23, 27, 43, 44, 45 · taste tags for CAP-42 |
| R4 | Plan + price | CAP-24, 25, 26, 28, 46, 47, 48, 49, 50 |
| R5 | Source + track | CAP-29, 30, 31, 51 |
| R6 | Self-improving | CAP-32 – CAP-36 |

**Why this order:**
- R2 gets the whole house in and makes it useful every day.
- R3 adds taste and ideas, which need the whole house and its paths.
- R4 prices things, and needs the R2 infrastructure data and the R3 household profile for the roadmap.
- R5 executes projects and tracks them.
- R6 learns from the actual results.

Each release starts with a scope card (multiple choice) where the owner can cut or defer items, and ends with a retrospective.

## 14. Privacy and security [DEF]
- The house address, photos, scans, documents and model data live only in the private data repo.
- The engine repo holds only the synthetic sample house.
- **Guard:** pre-commit and commit-msg hooks plus a CI scan block:
  - images, scans, documents and archives (by extension or file signature), other binaries and LFS pointers;
  - data files outside the sample house, and files with real-capture provenance;
  - street addresses, coordinates, and a denylist of private strings, which is kept outside the engine repo.
  - a private fingerprint list of the real model's precise numbers (2 or more decimals, read from every `.yaml`, `.json` and `.md` file of the data repo and built by `scripts/make_fingerprints.py`), matched only as whole numbers in files, commit messages and history, and kept outside the engine repo like the denylist (rule PRIV-PRINT).
- CI scans every commit in the range, including commit messages, and fails until the `PRIVACY_DENYLIST` secret is set. Its output never shows what matched.
- Private to the data repo only: the household profile (CAP-43), utility bills (CAP-50), the house location used for the sun study (CAP-45), library receipts and warranties, and journal photos.
- The Drive drop folder is read by the owner's own Drive connector. Files are copied into the private data repo, never the engine repo.
- The viewer page is private to the owner. The owner shares it with the spouse in R3.
- No secrets go in either repo. Outside API keys (e.g. an R6 image model) go in a secrets store.

## 15. Third-party code and references
- **planhaus** (github.com/pepuscz/planhaus, MIT): rules format, check ideas and agent patterns. The Phase 0 fit test (`docs/planhaus-fit-test.md`) found its data model and code don't fit, so the checks are reimplemented on the studio schema with shapely. Credited in THIRD_PARTY_NOTICES.md, with the license header kept in any adapted file. Treated as a reference, not a dependency.
- **Apple RoomPlan-based scanning apps:** chosen through the bake-off.
- **NKBA Kitchen Planning Guidelines:** the kitchen rule set.
- **Cost vs Value report:** value impact (R4).
- **Sweet Home 3D, blender-mcp:** optional export (R6).

## 16. Defaults to review (all in one place)
1. Repo names: `interior-design-studio` (public) / `interior-design-studio-data` (private).
2. Golden tests GT-01 to GT-09 (§11.1).
3. Rule sources: NKBA for the kitchen (the older free guide until checked against the 5th edition, §8.2), the planhaus table for general rules, code minimums where they exist.
4. Sync: snapshot after every commit; feedback pulled at the start of each session and on "sync".
5. Privacy guard design (§14).
6. Spouse joins in R3 via the shared viewer, with feedback tagged by person.
7. Chip vocabulary v0 (§7.2).
8. Python with minimal dependencies; three.js viewer.
9. Photos and scans stored as regular Git files in the data repo (changed in v1.2: Git LFS uploads are blocked from Claude's build environment). Revisit if the repo nears ~1 GB or a single file nears GitHub's 100 MB limit.
10. Merge precedence and the ±1 in conflict tolerance (§4.4).
11. Release re-sequencing to six releases (§13). Spouse moves to R3 with the taste profiles.
12. How the v1.1 capabilities work (§6.1), especially that maintenance reminders go to the owner's phone.
13. New entities (§5.2) and data repo folders (§5.4).
14. Golden tests GT-10 (MVP) and GT-11 to GT-14 (later releases).
15. Scan review checks and thresholds SCAN-01 to SCAN-06 (§6.2), and GT-15.
16. The viewer snapshot (§7.3): built by a script, inlined in the private page, conflicts shown rather than resolved.
17. Scenarios (§8.4): one data-repo branch each, brief on `main`; planned edits at confidence L; walls, openings and zones not patched in the MVP; the re-check compares against the scenario's recorded base commit (else the merge base with `main`); GT-16.
18. Behind-the-walls likelihood levels and targets (CAP-53, GT-18), and its place in R2.

## 17. Risks
| Risk | Mitigation |
|---|---|
| Scan accuracy worse than ±1 in | Tape first for critical dimensions; precedence learned from measured deltas |
| Viewer limits (page size, 3D performance on a phone) | Simple geometry and no textures in the MVP |
| Owner time (1–2 hours a week) | Strict PR sizing; one question card per review |
| Helper models extracting data wrongly | Schema validation, confidence levels, escalation, and the reviewer |
| House data leaking into the public repo | Pre-commit guard plus CI scan |
| planhaus has no tests | Adapt its logic into tested modules; never copy the script in wholesale |
| Project docs and repo drifting apart | The repo is canonical; the project mirror is regenerated from it |
| Scope creep: 53 capabilities against 1–2 hours a week | MVP scope is frozen (adds only CAP-37 and, at the owner's request, CAP-52). Each release opens with a cut/defer card. |
| Stale prices, rebates or rules | Looked up when needed, with source and date; never stated from memory |

## 18. Change log
- **v1.0 draft** (2026-11-28): first complete spec, from the planning interview.
- **v1.1 draft** (2026-12-05):
  - Added 15 capabilities (CAP-37 to CAP-51) from a gap review covering everyday use, long-range planning, idea generation and contractor handoff.
  - HOA rules folded into CAP-26. Big A-vs-B choices reuse the decision-helper skill.
  - Releases re-sequenced from five to six (R2 whole house + everyday use, R3 taste + ideas, R4 plan + price, R5 source + track, R6 self-improving).
  - The only MVP change is CAP-37 (capture checklists).
  - New goals G6 and G7, new entities, PATH rules and golden tests GT-10 to GT-14.
  - Declined: weekly digest.
- **v1.1 approved** (2026-12-05): approved by the owner with all defaults accepted. Phase 0 starts once the two repos exist.
- **v1.2** (2026-12-05; owner approved in chat 2026-12-06, merged as PR #6):
  - Default 9 changed: evidence is stored as regular Git files, because Git LFS uploads are blocked from Claude's build environment.
  - §7.1: fact questions carry no recommendation (clarification from the Phase 0 review).
  - §4.4: owner statements rank with dated documents; derived values take the lowest confidence of their inputs (new default).
  - §14: the guard also covers commit messages, full history, file signatures, data files and coordinates; CI requires the denylist secret.
  - §5.3: the example date no longer matches any real document.
- **v1.3 draft** (2026-12-07):
  - §5.2: new `zone` entity, for open-plan rooms (owner decision, 2026-12-06).
  - §15: planhaus fit test done. Its ideas are adopted and its code is not (`docs/planhaus-fit-test.md`).
- **v1.3 approved** (2026-12-07): merged as PR #8.
- **v1.4 draft** (2026-12-07):
  - §7.3: viewer layout from the owner's mockup review: bottom tabs (Plan · 3D · Capture · Review), plan colored by zone, a read-only capture checklist, feet and inches on the plan. Snapshot builder named.
  - §6.2 and §6: new CAP-52, scan review, in the MVP as Phase 2b (§12), with checks SCAN-01 to SCAN-06 and golden test GT-15 (§11.1). The owner asked for it after spotting cabinets that looked crooked in the viewer mockups; a mesh scan of the same room showed they weren't.
  - §16: defaults 15 (scan review) and 16 (viewer snapshot). §17: the scope-creep row counts CAP-52.
- **v1.5 draft** (2026-12-07): §6.2 as built and run on the first real scan. SCAN-01: a scan whose walls all sit on the house axes gets a 3-4-5 tape item per corner with built-ins on both walls. SCAN-02: boxes turned more than 15° are deliberate. SCAN-03: refrigerators 2 in; wall cabinets, hoods and microwaves 0.5 in; everything else 1 in. SCAN-04: the full table moves to `rules/scan.yaml` (door widths 23.5–36.5 in, or 46–74 in for double doors; higher wall cabinets over a refrigerator, range or cooktop, and fridge-deep ones over a refrigerator). SCAN-05: its three concrete triggers. SCAN-03 also flags a built-in reaching into its wall. Three or more doubtful built-ins on one wall make a rescan request; taped values settle flags, and so do the owner's answers to fact questions (`decisions/scan-answers.yaml`, §5.4); lessons need an action and never remove taped items. Phase 2b is built in two parts (model checks, then mesh checks). Mesh checks only settle what they measure clearly. Mesh checks as reviewed: corner angles are the real interior angle at the corner (not its supplement); a wall-position disagreement names the pair of opposite walls, since the registration can't tell which moved; every wall-to-front-face reading has one name (`<room>:<short id>-wall-to-face-left` or `-right`) and is asked once, in the item with the most context (mesh run item, then SCAN-03/SCAN-02 item, then SCAN-04 item); `<id>.depth` is only another name for a built-in's left-end reading, and the item that keeps that reading carries the SCAN-04 note; a depth flag on a run already in a rescan request says rescan, while a mesh-confirmed tilt keeps its tape item; a SCAN-04 depth item for a built-in on a wall says which end it asks (its own left end as the owner faces the wall) and, when its right end is taped or asked by another item, that the right end is measured separately, and an island's depth item asks the countertop width.
  - §4.3: delegation rule (owner request, 2026-12-07): the orchestrator keeps the owner conversation, judgment, SPEC.md, briefing and checking helpers, and small follow-ups; code and review fixes go to `builder` (Sonnet), extraction and lookups to Haiku, research and layout drafts to Sonnet, reviews to a fresh Opus `reviewer`.
- **v1.6 draft** (2026-12-08): §8.2 kitchen rules for Phase 3. As built after review: one namer built from structured parts with unique names, landmarks on the item's own wall, strict clusters (6 in span, no chains) and a GEOM-01 double-count line that asks to check rather than tape; a taped island aisle applies to the pair the capture item asked about (shared `island_aisle_pairs`); CIRC-01 text states the comparison against the strictest route and counts other routes; wall hints once per line for every rule; a fixture in a doorway is found without a recorded swing; JSON values keep two decimals; WIN-01's 12 in reach-over width is in the rules file. Round 4: names are true among every unit of their kind, left and right do not depend on how the outline is listed, wall hints read "(the wall behind ...)", capture and checker share one facing rule, and CIRC-01 gives the width search's precision as slack. Round 5: a side phrase ("left of", "south-west of") is checked in its own frame against every unit of the kind, fixtures and objects together, so a nearer unit on the other side of the left/right split on the landmark's wall is counted; a lone unit is told apart from the same kind in the other list; one shared function (`kitchen_scope`) says where kitchen rules apply, so capture asks no island-aisle, island-size, sink, doorway or appliance-door items where the checker runs no KIT rule, and capture's missing-sink item agrees with KIT-07's SKIP; a double-counted cluster is one obstacle in CIRC-01 (no pinch between its own members) and one DOOR-01 line; the text output and capture markdown carry the left/right legend; a wall with two or more windows is "the wall with the windows".
  - Source (owner decision): NKBA's 5th edition (2026) is current but sold only as a book. The rules cite NKBA's older free guide and mark each value as not yet checked against the 5th edition. Its errata confirm KIT-07's 24 in side (the sink landing area drawn as 24 × 18 in).
  - Added at the owner's choice: KIT-14 oven landing, KIT-15 microwave landing, and KIT-10's 4–9 ft per leg. Other guidelines the older guide has (total countertop length, outlets, lighting, ventilation) stay on the backlog.
  - Clarified from the guide: KIT-11's recessed tall corner unit is fine; KIT-12's knee space by counter height and the 36/44 in clearances behind seating; KIT-13 covers entry doors too. KIT-01's ERROR below 36 in is marked as this studio's own line.
  - Phase 3 part 1a as built (see the "As built" list in §8.2): the rules checker with KIT-01 to KIT-04, KIT-13, DOOR-01, GEOM-01, CIRC-01 and WIN-01; `rules/kitchen.yaml` and `rules/general.yaml`; optional `household.cooks` in house.yaml. Additions to §8: KIT-02 gets KIT-01's studio ERROR line below 36 in; KIT-03 and KIT-04 only WARN; the tolerance note for values within 1 in of a line; the as-built policy (a planned item makes a conflict an ERROR; between as-built items a static conflict is INFO and an in-use conflict is INFO within 2 in and an ERROR above; a fixture in a doorway is judged before the arc); `proposal` (anywhere inside an item) added to the provenance `src` list; a taped island aisle replaces the scan for the pair it was measured for; a scanned rotation gives no appliance front; CIRC-01 graded on the unrounded width and named by the strictest route; one name per item in a room, told apart only by what can be found on site; JSON output is always a list; capture items for missing door data, answered in the room file, ranked after scan review; GT-03 to GT-05 implemented.
- **v1.6 draft, test regime** (owner decision, 2026-12-08): new §11.2 sets four test levels (commit, fix round, PR, phase end), with tests selected by a map of changed files, a 90% coverage gate on changed lines, slow tests at phase end, a mutation pass, a real-house smoke run in the data repo's CI, and privacy fingerprints. The definition of done becomes §11.3.
- **v1.7 draft** (2026-12-09; review rounds 1–5: exact corners at any angle, runs read from each wall's counter band, undercounter units carried at any run end and beside islands, scanned islands of several boxes, housings, split walls, chamfers stepped over along the front faces, items at and across wall joints, unknown door types worked out both ways with an all-short reading a WARN, KIT-06 level bounds with ranges open below, drawer and drop-down microwaves either side, new studio keys on KIT-07 and KIT-06): §8.2 Phase 3 part 1b(1) as built: the counter model (`scripts/counters.py`: landing surfaces, runs along walls joined round inside corners and measured along the front faces, islands as their own runs) and the landing rules KIT-05 to KIT-08, KIT-14 and KIT-15, with NKBA's combining rule for a counter two items share. New rule keys: KIT-07 holds the values every landing rule shares (16 in deep, 28 to 45 in high, NKBA; 12 in shared extra, NKBA; 1 in join gap, studio); KIT-06's 9 in behind an island cooking surface (NKBA). Interpretations: KIT-14 is for wall ovens; a counter facing an oven means it doesn't open into a walkway; a missing door type is a SKIP only when the answer depends on it; a missing sink is one SKIP. KIT-09 to KIT-12 follow in part 1b(2) (see the next entry).
- **v1.7 draft, part 1b(2)** (2026-12-10; three review rounds and a re-check): §8.2 KIT-09 to KIT-12 as built (dishwasher distance and standing space, work triangle with island intrusion, tall towers with recessed corner units and banks, seating width, knee space from a new optional `overhang` field, clearance behind seats); GEOM-01's tucks rule uses explicit table kinds; new studio keys `tall_min_in`, `full_depth_min_in`, `seat_reach_in`, `behind_default`.
- **v1.7 draft, part 1b(3)** (2026-12-10): one namer for every capture and scan-review item; kitchen-scope gating of the island-size, sink, doorway and appliance-door items; capture items for every part 1b SKIP, sharing their logic with the checker (`scripts/roomfacts.py`).
- **v1.8 draft** (2026-12-11): new §8.4, Phase 3 part 2: scenarios as data-repo branches with briefs on `main`, the layout-drafter's patch format (add, remove, change), all-or-nothing `apply` that stamps every planned edit `src: proposal`, the re-check report (new, gone, changed findings against the merge base) after every apply and commit, and the propose flow with a fresh reviewer per option. `validate.py` checks scenario briefs, and `change.set` takes `door` and `notes`. New GT-16 (§11.1) and default 17 (§16). Viewer findings follow in a later part. Phase 3 part 3 (viewer): `--scenario <dir>` (repeatable) on `build_viewer.py` and `build_snapshot.py`; snapshot version 2 (findings, optional scenarios); a scenario menu, planned and removed items drawn on the plan and in 3D, and a working Review tab with the re-check markers (§7.3, §8.4).
- **v1.9 draft** (2026-12-18): Phase 4 part 1, the decision log and applying feedback (§7.2, §9, §10, §11.1). The chip vocabulary moves to `rules/feedback.yaml` with stable ids and the three style-tag mappings; new feedback row and decision record formats (`schema/feedback-row.schema.json`, `schema/decision.schema.json`), `decisions/log.yaml` in the data repo with append-only supersession, checked by `validate.py`; `scripts/feedback_sync.py` (idempotent, all or nothing, `--add` for chat); `scripts/decisions.py` (`context` and `check-proposal`). The layout-drafter contract changes: the per-option `decisions_considered` and `decisions_note` rule become `shaped_by` (required, empty only when the context is empty) with optional `tags`, and the proposal gains a top-level `decisions_considered`. GT-07 implemented (deterministic part). The viewer's thumbs and chips follow in part 2.
- **v1.9 draft, part 2** (2026-12-18): §7.3 feedback in the viewer: snapshot version 3 (chip vocabulary, per-scenario feedback targets), a feedback card on the Review tab and a compact control in a planned item's detail panel, stored one document per target in the page's `feedback` collection; disabled when the database is unavailable.
- **v1.9 draft, part 3** (2026-12-19): the owner's first feedback on a proposal (§5.2, §7.3, §8.4). Optional per-fixture `corners` (45-degree `clip` or `radius` at front-left, front-right, back-left, back-right; countertop only on base cabinets, counters, islands, peninsulas and vanities, the whole box on other fixtures; at most half the width and depth; the rules keep the full rectangle) with `VAL-CORNER`, `change.set` and `add` support, `corner_scope` (`top | box`) and `VAL-CORNER-OVERHANG`, the snapshot's `outline` and `corners`, the plan and 3D drawing it and a Corners block in the detail panel. In a scenario every removed item's ghost is labelled "Removed: <name>", and a one-line key sits under the banner.
- **v1.9 draft, end-of-phase review** (2026-12-19): the Phase 3–4 review's fixes. A malformed `updated` time in a feedback row or in the log is a one-line exit 2 (§7.2); chip and target checks are one function shared by the log's validation and `sync`; the viewer's scenario re-check uses the brief's base commit (a one-line `base_note` when the folder isn't a git checkout) and one definition of a planned item (§7.3, §8.4); the corner stand-out test is geometric: `f + s < c` for a clip, a circle test for a radius (§5.2); dead code and duplicate corner text removed; boundary tests (a 36 in aisle is a WARN, the tolerance note at exactly the tolerance, a DOOR-01 swing with no hinge is a SKIP).
- **v1.10 draft** (2026-12-22): from an independent re-check of the real model. §5.2: `soffit`, and `mount_height` on objects. §8.2: GEOM-01 checks heights against soffits and the ceiling (before this, no rule looked at height). §6.2: photo checks of scan labels (`scripts/scan_photos.py`, `decisions/photo-checks.yaml`). §11.1: GT-17. The importer keeps the height of boxes hung on a wall, and a re-import keeps measured offsets and `overhang`. The viewer draws soffits on the plan and in 3D. New CAP-53, behind the walls, planned for R2 at the owner's request, with GT-18 and default 18; nothing is built for it yet.
