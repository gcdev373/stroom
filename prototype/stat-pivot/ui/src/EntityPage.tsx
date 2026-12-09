// One entity: what is open about it (the findings about it, those in an incident that involves it, and some that are
// only context, each saying why it is shown), with what was closed before below it for context.
import { useEffect, useState } from 'react';
import { api } from './api';
import { KIND_ONE } from './Entities';
import { findingSummary, findingTitle, when } from './format';
import { ConcernBadge } from './Overview';
import type { EntityFinding, EntityGroup, EntityView, Finding } from './types';

// Headings describe the incident (the unit you act on): it is "about" the entity when one of its findings is, and
// "involves" it when the entity only comes in through the incident (a machine in an attack, say).
const TIER_NAME = {
  about: 'Incidents about it', incident: 'Incidents that involve it',
  context: 'Context: nearby, but a separate matter',
} as const;
const TIER_NOTE = {
  about: 'A finding here is about this entity itself.',
  incident: 'This entity is part of the incident, though no finding is about it on its own.',
  context: 'Worth knowing about, but not the same matter. Dimmed, and never grouped in unless you choose to.',
} as const;

const asFinding = (f: EntityFinding) => f as unknown as Finding;
const linkOf = (f: EntityFinding) => (f.incident_id ? `#/incident/${f.incident_id}/finding/${f.finding_id}` : `#/finding/${f.finding_id}`);

function FindingLine({ f, showWhy }: { f: EntityFinding; showWhy: boolean }) {
  return (
    <li className={`finding-line ${f.state} tier-${f.tier}`}>
      <a href={linkOf(f)}>{findingTitle(asFinding(f))}</a>
      <span className="muted small"> · {findingSummary(asFinding(f))}</span>
      {f.source_health === 'degraded' && <span className="badge degraded">partly unseen</span>}
      {f.state === 'exceeded' && <span className="badge exceeded">beat a rule</span>}
      {showWhy && <><br /><span className="muted small">Shown because {f.why}.</span></>}
    </li>
  );
}

function Group({ g }: { g: EntityGroup }) {
  return (
    <article className={`panel entity-group tier-${g.tier}`}>
      <header>
        <ConcernBadge level={g.concern_level || 1} />{' '}
        {g.incident_id ? <a href={`#/incident/${g.incident_id}`}><strong>{g.headline}</strong></a> : <strong>{g.headline}</strong>}
        <span className="muted small"> · {g.findings.length === g.size
          ? `${g.size} finding${g.size === 1 ? '' : 's'}`
          : `${g.findings.length} of its ${g.size} findings relate to this`}</span>
        {g.why && <p className="muted small group-why">Shown because {g.why}.</p>}
      </header>
      <ul>{g.findings.map((f) => <FindingLine key={f.finding_id} f={f} showWhy={!g.why} />)}</ul>
    </article>
  );
}

function HistoryLine({ f }: { f: EntityFinding }) {
  return (
    <li className={`finding-line ${f.state}`}>
      <a href={linkOf(f)}>{findingTitle(asFinding(f))}</a>
      <span className="muted small"> · {findingSummary(asFinding(f))}</span>
      <br /><span className="small">
        {f.state === 'closed' && f.closure
          ? <>{f.closure.summary ?? f.closure.decision.replace(/_/g, ' ')}{f.closure.active ? '' : ' (no longer holds)'} · {f.closure.user}, {when(f.closure.created)}
            {f.closure.rule_id && <> · <a href={`#/rules/${f.closure.rule_id}`}>rule</a></>}
            {f.closure.rationale && <><br /><span className="muted">{f.closure.rationale}</span></>}</>
          : <span className="muted">Covered by a rule{f.suppressed_by ? <> · <a href={`#/rules/${f.suppressed_by}`}>{f.suppressed_by}</a></> : ''}.</span>}
      </span>
    </li>
  );
}

export function EntityPage({ node }: { node: string }) {
  const [view, setView] = useState<EntityView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState(20);
  const split = node.indexOf(':');
  const kind = node.slice(0, split), name = node.slice(split + 1);
  useEffect(() => {
    setView(null); setError(null); setShown(20);
    api.entityView(kind, name).then(setView).catch((e) => setError((e as Error).message));
  }, [kind, name]);
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!view) return <p className="muted">Loading…</p>;
  const c = view.counts;
  const tiers = (['about', 'incident', 'context'] as const).filter((t) => view.groups.some((g) => g.tier === t));
  return (
    <section className="entity-page">
      <a href="#/entities" className="link">← Entities</a>
      <h1>{view.name} <span className="muted small">{KIND_ONE[view.kind] ?? view.kind}</span></h1>
      <p className="muted">
        <strong>{c.open}</strong> open ({c.about} about it, {c.incident} in incidents that involve it)
        {c.context > 0 && <> · {c.context} more nearby, for context</>} · {c.closed} closed{c.suppressed ? ` · ${c.suppressed} covered by rules` : ''}
        {view.profile.events ? ` · ${view.profile.events.toLocaleString()} events` : ''}
        {' · '}<a href={`#/graph/${encodeURIComponent(view.node)}`}>Show it in the graph</a></p>
      {(view.notes.length > 0 || view.rules.length > 0) && (
        <aside className="panel small">
          {view.notes.map((n) => (
            <p key={n.annotation_id}><span className="badge late">{n.label === 'watch' ? 'being watched' : n.label.replace(/_/g, ' ')}</span>{' '}
              {n.note ?? ''} <span className="muted">{n.user}, {when(n.created)}</span></p>
          ))}
          {view.rules.map((r) => (
            <p key={r.rule_id}><span className="badge source">rule</span>{' '}
              <a href={`#/rules/${r.rule_id}`}>{r.kind.replace(/_/g, ' ')}</a>{r.reason ? <span className="muted"> · {r.reason}</span> : null}</p>
          ))}
        </aside>
      )}
      <h2 className="section-title">Open now</h2>
      {view.groups.length === 0 && <p className="muted">Nothing is open about {view.name}.</p>}
      {tiers.filter((t) => t !== 'context').map((t) => (
        <div key={t} className={`tier tier-${t}`}>
          <h3>{TIER_NAME[t]} <span className="muted small">{TIER_NOTE[t]}</span></h3>
          {view.groups.filter((g) => g.tier === t).map((g) => <Group key={g.incident_id ?? g.headline} g={g} />)}
        </div>
      ))}
      {tiers.includes('context') && (
        <details className="tier tier-context">
          <summary><strong>{TIER_NAME.context}</strong>{' '}
            <span className="muted small">{view.groups.filter((g) => g.tier === 'context').length} incident(s),
              {' '}{c.context} finding(s). {TIER_NOTE.context}</span></summary>
          {view.groups.filter((g) => g.tier === 'context').map((g) => <Group key={g.incident_id ?? g.headline} g={g} />)}
        </details>
      )}
      <h2 className="section-title">History, for context</h2>
      {view.history.length === 0 && <p className="muted">Nothing has been closed about {view.name} yet.</p>}
      <ul className="history">{view.history.slice(0, shown).map((f) => <HistoryLine key={f.finding_id} f={f} />)}</ul>
      {view.history.length > shown && <button className="secondary" onClick={() => setShown(shown + 40)}>
        Show more ({view.history.length - shown} more)</button>}
    </section>
  );
}
