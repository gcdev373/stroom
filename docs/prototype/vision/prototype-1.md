# Stroom Prototype: Self-Building World Model with Automated Baselines

**Status:** Prototype concept to guide the next stage of elaboration
**Scope:** General-purpose event analytics (operations, service usage, observability)

---

## 1. Intent

Build a working prototype on Stroom that:

1. builds a **model of the world** from event data, using an ontology to shape it;
2. **creates statistics automatically and ahead of time** across that model;
3. **checks those statistics for outliers** against a baseline held in the model;
4. uses **AI to explain** each outlier and suggest where to look next;
5. shows the results in a **fast-pivoting UI** that overlays the baseline on the actual data.

The aim is to test the core concepts quickly, not to build a finished product.

---

## 2. Concepts

### 2.1 Ontology-driven world model
- The **event-logging XML schema** is the first ontology. Its structure tells the model which **entities** exist (for example user, device, service, resource or location), what **actions** they perform and how they **relate**.
- Entities and relationships are filled in **automatically** as events arrive. Nothing is modelled by hand.
- The model stores **what normal looks like** for each entity and relationship, alongside the entities themselves.

### 2.2 Automatic, proactive statistics
- The ontology is used to list every meaningful combination of entity, action, related entity and time bucket. Statistics are then generated for those combinations.
- Two core measures are calculated:
  - **counts**: how much;
  - **distinct counts**: how many different things.
- Statistics roll up over several time windows (hour, day, week) and are calculated **before anyone asks for them**.

### 2.3 Baselines and outlier trawling
- Each statistic is compared with:
  - its **own history**, including time-of-day and day-of-week patterns;
  - its **peer group**: similar entities, as identified by the model.
- A background process scores deviations and ranks them by how unusual they are and how much the entity matters.
- Small deviations that persist over a long period are tracked as well as sudden spikes.
- Outliers are written back into the model as **findings**.

### 2.4 AI-assisted triage
For each finding, the AI:
- summarises what changed and by how much;
- suggests **possible explanations**, both routine and less routine;
- states **why the finding might matter**;
- recommends **which pivots to open next**.

The AI only reads from the model and the statistics. It proposes; a person decides. Every suggestion links back to the supporting statistics and events.

### 2.5 Fast-pivot UI
- **Ghosted baseline:** the expected range is drawn behind the actual series, and the outlier is clearly marked.
- **Named pivots:** each finding offers ready-made pivots that open with a single click, for example:
  - *Who else does this?*
  - *Has this happened before?*
  - *What does normal look like for its peers?*
  - *What else did it do at the same time?*
  - *What changed just before?*
- Every pivot opens with the time range and scope already set. Back and forward navigation keeps the analytical trail.

---

## 3. Same capability, applied to the data sources themselves

A data source is just another entity in the world model, so the same machinery can check that each source is **sending what we expect**:

- the expected volume of events, by time of day and day of week;
- the expected **mix of event types** and the expected number of distinct reporting systems;
- event types, attributes or values that have never been seen before;
- a drop in how often attributes are populated, or a rise in validation failures;
- the delay between when an event happened and when it was received.

### Design points worth fixing now
1. **Absence must be measurable.** Statistics must record zero when nothing arrives (dense series, not sparse ones). Otherwise a source that has gone quiet is invisible.
2. **Keep both event time and receipt time** on every statistic.
3. **Do not hard-code what an entity is.** Feed, source system, event type and schema version should be pivotable dimensions, just like any business entity.
4. **Expectations can be declared as well as learned.** A newly onboarded source may arrive with a stated expectation before it has enough history for a learned baseline.
5. **Source health qualifies other outliers.** If an outlier depends on a source that is degraded, late or incomplete, it should be flagged as such. The model must tell the difference between *nothing happened* and *we cannot see*.

---

## 4. Illustrative example

A reporting service normally serves around **200 distinct users a day**. On Tuesday it serves **1,900**.

- The trawler flags a distinct-count outlier against both the service's own baseline and its peer group.
- The AI suggests possible causes: a new dashboard rollout, a scheduled export, a misconfigured client or a link shared widely. It recommends *"What changed just before?"* and *"Who else does this?"*
- The user clicks a pivot. The chart shows Tuesday's spike against the ghosted normal band, and the change record is linked alongside it.

---

## 5. Prototype scope (first increment)

| Area | In scope |
|---|---|
| Ontology | Event-logging XML schema only |
| Data | One or two synthetic or non-sensitive event feeds |
| Statistics | Count and distinct count over a small set of auto-generated combinations |
| Baseline | Own history plus a simple peer group |
| Outliers | One scoring method, ranked list |
| Source checks | Volume and event-type mix per feed, with dense (zero-filled) series |
| AI | Explanation and next-pivot suggestions for the top findings |
| UI | One chart type with ghosted baseline, plus three to five named pivots |

---

## 6. Questions for the next stage of elaboration

1. How should the schema be mapped to entities and relationships? How much can be inferred, and how much needs a light curation layer?
2. How do we stop the number of auto-generated statistics growing out of control? Options include pruning, sampling or usefulness scoring.
3. Where should statistics and baselines be stored? Options include Stroom statistics, ClickHouse or a separate store.
4. How should peer groups be defined automatically?
5. What is the minimum context the AI needs to produce useful explanations?
6. How are named pivots defined? As templates derived from the ontology, or written by hand?
7. How are declared expectations for a source captured, and how do they hand over to learned baselines?
8. How should source-health status be attached to, and shown against, other findings?

---

## 7. What the prototype should demonstrate

- Useful entities and relationships can be derived from the schema with little manual curation.
- A large number of statistics can be generated and kept without cost or noise becoming a problem.
- At least one outlier-scoring approach produces a short, relevant list.
- AI explanations and named pivots measurably shorten the time it takes a user to understand an outlier.
- Security must be considered although not all security features need to be delivered immediately.
