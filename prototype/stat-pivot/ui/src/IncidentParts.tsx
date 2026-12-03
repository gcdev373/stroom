// Pieces of the incident page: the story, who is involved (from the statistics, with no pivot needed) and the
// automatic pivots with their one-line takeaways.
import { BaselineChart, StepChart } from './charts';
import { ConcernBadge } from './Overview';
import { num, when } from './format';
import type { AutoPivot, Incident } from './types';

const SHAPE_TEXT: Record<string, string> = {
  one_actor: 'One actor',
  few_actors: 'A few people',
  broad: 'Many people',
  minor: 'Very little activity',
};

export function Story({ incident }: { incident: Incident }) {
  return (
    <section className="panel story">
      <div className="story-head">
        <ConcernBadge level={incident.concern_level} />
        <span className={`category-tag ${incident.category}`}>{incident.category.replace('_', ' ')}</span>
        {incident.secondary_categories.map((c) => <span key={c} className="badge">{c.replace('_', ' ')}</span>)}
        {incident.source_degraded && <span className="badge degraded" title="Part of this depends on a feed we could not fully see">partly unseen</span>}
        <span className="muted small">{incident.finding_count} finding{incident.finding_count === 1 ? '' : 's'} · {when(incident.start)} – {when(incident.end)}</span>
      </div>
      <h1 className="story-headline">{incident.headline}</h1>
      <ul className="facts">{incident.facts.map((f, i) => <li key={i}>{f}</li>)}</ul>
    </section>
  );
}

const STAGES = ['Reconnaissance', 'Credential access', 'Execution', 'Exfiltration', 'Detection'];

/** The kill chain as a sequence: which stages the statistics found, with the time of each. */
export function ChainTimeline({ incident }: { incident: Incident }) {
  const chain = incident.chain;
  if (!chain) return null;
  const found = new Map(chain.stages.map((s) => [s.stage, s]));
  if (chain.exfil) found.set('Exfiltration', { stage: 'Exfiltration', time: '', finding_id: '', kind: 'exfil', entity: chain.exfil.to, what: `${chain.exfil.connections} outbound connections to ${chain.exfil.to}` });
  return (
    <section className="panel chain" aria-label="Attack chain">
      <h3>The sequence</h3>
      <ol className="stages">
        {STAGES.map((name) => {
          const stage = found.get(name);
          return (
            <li key={name} className={stage ? 'seen' : 'unseen'}>
              <strong>{name}</strong>
              <span>{stage ? stage.what : 'not seen'}</span>
              {stage && stage.time && <span className="muted small">{when(stage.time)}</span>}
            </li>
          );
        })}
      </ol>
      {chain.alert && chain.alert.late_minutes >= 5 && (
        <p className="muted small">The alert reached the log {chain.alert.late_minutes} minutes after it happened: the
          data source was running late, so a quiet period here should not be read as nothing happening.</p>
      )}
    </section>
  );
}

/** What we cannot see: event types a running system has stopped sending, with what is still arriving. */
export function EventHealthPanel({ incident }: { incident: Incident }) {
  const health = incident.event_health;
  if (!health) return null;
  return (
    <section className="panel event-health" aria-label="Missing event types">
      <h2>What we cannot see from {health.system}</h2>
      <table>
        <thead><tr><th>Event type</th><th>Since</th><th>Expected</th><th>Seen</th><th>Last at a normal level</th></tr></thead>
        <tbody>
          {health.items.map((item) => (
            <tr key={`${item.kind}-${item.action}-${item.start}`}>
              <td>{item.action} <span className={`badge ${item.kind === 'event_quiet' ? 'silent' : 'low'}`}>
                {item.kind === 'event_quiet' ? 'none' : 'far fewer'}</span></td>
              <td>{when(item.start)}{item.ongoing ? ' (still missing)' : ''}</td>
              <td>{num(item.expected_events)}</td>
              <td>{num(item.actual_events)}</td>
              <td>{item.last_seen ? when(item.last_seen) : '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {health.still_sending.length > 0 && (
        <p className="muted small">Still arriving from {health.system}: {health.still_sending.slice(0, 5).join(', ')}.
          The system and its feed look healthy, so this is about what is logged, not about the system being down.</p>
      )}
    </section>
  );
}

export function WhoIsInvolved({ incident }: { incident: Incident }) {
  const e = incident.evidence;
  return (
    <section className="panel who">
      <h3>Who is involved</h3>
      <p><strong>{SHAPE_TEXT[e.shape] ?? e.shape}</strong> · {num(e.distinct_users)} user{e.distinct_users === 1 ? '' : 's'}
        {e.top_share > 0 && ` · the busiest accounts for ${(e.top_share * 100).toFixed(e.top_share < 0.1 ? 1 : 0)}% of the activity`}</p>
      {e.contributors.length > 0 && e.shape !== 'broad' && (
        <table className="contributors">
          <thead><tr><th>User</th><th>Dept</th><th>Events</th><th>Objects</th><th>Share</th><th>Active</th></tr></thead>
          <tbody>
            {e.contributors.map((c) => (
              <tr key={c.user}>
                <td>{c.user}</td><td>{c.department ?? '-'}</td><td>{num(c.events)}</td><td>{num(c.objects)}</td>
                <td><span className="bar" style={{ width: `${Math.max(2, c.share * 100)}%` }} /> {(c.share * 100).toFixed(0)}%</td>
                <td className="small">{when(c.first)} – {when(c.last).split(', ').pop()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {e.actor && (e.off_hours_score ?? 0) > 0 && (
        <ul className="actor-stats">
          {(e.off_hours_score ?? 0) >= 0.3 && <li>Unusual hours: {Math.round((e.off_hours_score ?? 0) * 100)}% unlike their normal pattern</li>}
          {(e.objects_peers_never_touch ?? 0) > 0 && <li>{e.objects_peers_never_touch} of {e.objects_touched} objects: nobody else in their department has touched them</li>}
          {(e.new_objects_for_actor ?? 0) > 0 && <li>{e.new_objects_for_actor} objects they had never used before</li>}
        </ul>
      )}
    </section>
  );
}

export function AutoPivotCard({ pivot, onOpen }: { pivot: AutoPivot; onOpen: () => void }) {
  return (
    <article className="panel auto-pivot">
      <header>
        <h3>{pivot.title}</h3>
        <span className="muted small">ran automatically · {pivot.ms} ms</span>
      </header>
      {pivot.error
        ? <p className="error-text">{pivot.error}</p>
        : <p className="takeaway">{pivot.takeaway || 'No result.'}</p>}
      {!pivot.error && pivot.overlay && pivot.overlay.length > 0
        && <BaselineChart points={pivot.overlay} label={pivot.spec.measure} height={150} />}
      {!pivot.error && !pivot.overlay && pivot.rows.length > 0 && pivot.spec.view !== 'table'
        && <StepChart columns={pivot.columns} rows={pivot.rows} view={pivot.spec.view} />}
      <button className="link" onClick={onOpen}>Show the full table and refine</button>
    </article>
  );
}
