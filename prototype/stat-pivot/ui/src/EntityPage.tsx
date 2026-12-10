// One entity: what is open about it (the findings about it, those in an incident that involves it, and some that are
// only context, each saying why it is shown), with what was closed before below it for context.
import { useEffect, useState } from 'react';
import { api } from './api';
import { KIND_ONE } from './Entities';
import { GroupBar } from './GroupBar';
import { go } from './router';
import { rememberSelection } from './SelectionPage';
import { findingSummary, findingTitle, when } from './format';
import { ConcernBadge } from './Overview';
import type { BackgroundGroup, EntityFinding, EntityGroup, EntityView, Finding } from './types';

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

interface Pick { picked: Set<string>; toggle: (ids: string[], on: boolean) => void }

function FindingLine({ f, pick, indent }: { f: EntityFinding; pick: Pick; indent: boolean }) {
  return (
    <li className={`finding-line ${f.state} ${indent ? 'indented' : ''}`}>
      <input type="checkbox" className="pick" aria-label={`Select ${findingTitle(asFinding(f))}`}
        checked={pick.picked.has(f.finding_id)} onChange={(e) => pick.toggle([f.finding_id], e.target.checked)} />
      <span className="when-col">{when(f.bucket)}</span>
      <a href={linkOf(f)}>{findingTitle(asFinding(f))}</a>
      <span className="muted small"> · {findingSummary(asFinding(f))}</span>
      {f.source_health === 'degraded' && <span className="badge degraded">partly unseen</span>}
      {f.state === 'exceeded' && <span className="badge exceeded">beat a rule</span>}
    </li>
  );
}

/** Earlier activity by the same person: not part of the incident until the one tick adds the whole group. */
function BackgroundBlock({ b, incidentId, onChanged }: { b: BackgroundGroup; incidentId: string; onChanged: () => Promise<void> }) {
  const [want, setWant] = useState<boolean | null>(null);       // what the analyst just chose, until the server agrees
  const [open, setOpen] = useState(false);
  const added = want ?? b.added;
  const flip = async (on: boolean) => {
    setWant(on);
    try { await api.setBackground(incidentId, b.key, on); await onChanged(); } finally { setWant(null); }
  };
  const day = (iso: string) => when(iso).split(',').slice(0, 2).join(',');
  return (
    <div className={`background ${added ? 'added' : ''}`}>
      <label>
        <input type="checkbox" checked={added} disabled={want !== null} onChange={(e) => void flip(e.target.checked)} />
        <strong>{b.label}</strong>
        <span className="muted small"> · {b.open} finding{b.open === 1 ? '' : 's'}, {day(b.first)} to {day(b.last)}</span>
      </label>
      <p className="muted small">{added ? 'Part of this incident: a decision on it covers these too.'
        : 'Not part of this incident. Tick to add all of these to it.'}{' '}
        <button type="button" className="link" onClick={() => setOpen(!open)}>{open ? 'hide' : 'show'} the findings</button></p>
      {open && <ul>{b.findings.map((f) => (
        <li key={f.finding_id} className="finding-line"><span className="when-col">{when(f.bucket)}</span>
          <a href={linkOf(f)}>{findingTitle(asFinding(f))}</a>
          <span className="muted small"> · {findingSummary(asFinding(f))}</span></li>))}</ul>}
    </div>
  );
}

function Group({ g, pick, onChanged }: { g: EntityGroup; pick: Pick; onChanged: () => Promise<void> }) {
  const ids = g.findings.map((f) => f.finding_id);
  const all = ids.every((id) => pick.picked.has(id)), some = ids.some((id) => pick.picked.has(id));
  const about = g.findings.filter((f) => f.tier === 'about');
  const rest = g.findings.filter((f) => f.tier !== 'about');
  return (
    <article className={`panel entity-group tier-${g.tier}`}>
      <header>
        <input type="checkbox" className="pick" aria-label={`Select all ${g.findings.length} findings of this incident`}
          checked={all} ref={(el) => { if (el) el.indeterminate = some && !all; }}
          onChange={(e) => pick.toggle(ids, e.target.checked)} />
        <ConcernBadge level={g.concern_level || 1} />{' '}
        {g.incident_id ? <a href={`#/incident/${g.incident_id}`}><strong>{g.headline}</strong></a> : <strong>{g.headline}</strong>}
        {g.grouped && <span className="badge source" title={`Grouped by ${g.grouped.user}`}>grouped</span>}
        <span className="muted small"> · {g.findings.length} finding{g.findings.length === 1 ? '' : 's'}</span>
        {g.why && g.tier === 'context' && <p className="muted small group-why">Shown because {g.why}.</p>}
      </header>
      {about.length > 0 && <ul>{about.map((f) => <FindingLine key={f.finding_id} f={f} pick={pick} indent={false} />)}</ul>}
      {rest.length > 0 && (
        <>
          {about.length > 0 && <p className="muted small indent-note">Also part of this incident:</p>}
          <ul>{rest.map((f) => <FindingLine key={f.finding_id} f={f} pick={pick} indent={about.length > 0} />)}</ul>
        </>
      )}
      {g.incident_id && g.background.length > 0 && (
        <div className="background-list">
          <p className="small"><strong>Earlier activity</strong> <span className="muted">by the same person, for context</span></p>
          {g.background.map((b) => <BackgroundBlock key={b.key} b={b} incidentId={g.incident_id!} onChanged={onChanged} />)}
        </div>
      )}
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
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const split = node.indexOf(':');
  const kind = node.slice(0, split), name = node.slice(split + 1);
  useEffect(() => {
    setView(null); setError(null); setShown(20); setPicked(new Set());
    api.entityView(kind, name).then(setView).catch((e) => setError((e as Error).message));
  }, [kind, name]);
  // After adding or taking back earlier activity: refresh in place, keeping what is ticked.
  const reload = () => api.entityView(kind, name).then(setView).catch((e) => setError((e as Error).message));
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!view) return <p className="muted">Loading…</p>;
  const c = view.counts;
  // Only the open findings about the entity or in its incidents can be ticked in bulk; context is ticked one at a time.
  const bulk = view.groups.filter((g) => g.tier !== 'context').flatMap((g) => g.findings.map((f) => f.finding_id));
  const toggle = (ids: string[], on: boolean) => setPicked((now) => {
    const next = new Set(now);
    ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
    return next;
  });
  const pick: Pick = { picked, toggle };
  const firstTicked = view.groups.find((g) => g.findings.some((f) => picked.has(f.finding_id)));
  // Ticked findings that an analyst has already grouped: grouping them again moves them, so say so before it happens.
  const moving = view.groups.filter((g) => g.grouped).map((g) => ({
    title: g.grouped!.title ?? g.headline, ticked: g.findings.filter((f) => picked.has(f.finding_id)).length,
    of: g.size,
  })).filter((m) => m.ticked > 0);
  const tiers = (['about', 'incident', 'context'] as const).filter((t) => view.groups.some((g) => g.tier === t));
  return (
    <section className="entity-page">
      <a href="#/entities" className="link">← Entities</a>
      <h1>{view.name} <span className="muted small">{KIND_ONE[view.kind] ?? view.kind}</span></h1>
      <p className="muted">
        <strong>{c.open}</strong> open ({c.about} about it, {c.incident} elsewhere in those incidents
        {c.earlier > 0 && <>, {c.earlier} earlier activity by the same person</>})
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
      {view.groups.length > 0 && (
        <GroupBar picked={[...picked]} total={bulk.length} moving={moving}
          nameHint={firstTicked?.headline ?? 'Name for the incident (optional)'}
          onSelectAll={() => setPicked(new Set(bulk))} onClear={() => setPicked(new Set())}
          onDeal={() => { rememberSelection(view.node, [...picked]); go({ name: 'together', node: view.node }); }} />
      )}
      {view.groups.length === 0 && <p className="muted">Nothing is open about {view.name}.</p>}
      {tiers.filter((t) => t !== 'context').map((t) => (
        <div key={t} className={`tier tier-${t}`}>
          <h3>{TIER_NAME[t]} <span className="muted small">{TIER_NOTE[t]}</span></h3>
          {view.groups.filter((g) => g.tier === t).map((g) => <Group key={g.incident_id ?? g.headline} g={g} pick={pick} onChanged={reload} />)}
        </div>
      ))}
      {tiers.includes('context') && (
        <details className="tier tier-context">
          <summary><strong>{TIER_NAME.context}</strong>{' '}
            <span className="muted small">{view.groups.filter((g) => g.tier === 'context').length} incident(s),
              {' '}{c.context} finding(s). {TIER_NOTE.context}</span></summary>
          {view.groups.filter((g) => g.tier === 'context').map((g) => <Group key={g.incident_id ?? g.headline} g={g} pick={pick} onChanged={reload} />)}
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
