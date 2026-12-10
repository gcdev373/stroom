// Pieces of the incident page: the story, who is involved (from the statistics, with no pivot needed) and the
// automatic pivots with their one-line takeaways.
import { BaselineChart, StepChart } from './charts';
import { ConcernBadge } from './Overview';
import { num, when } from './format';
import type { AutoPivot, Incident } from './types';

export function Story({ incident, centres = [], closed = 0 }: { incident: Incident; centres?: string[]; closed?: number }) {
  return (
    <section className="panel story">
      <div className="story-head">
        <ConcernBadge level={incident.concern_level} />
        <span className={`category-tag ${incident.category}`}>{incident.category.replace('_', ' ')}</span>
        {incident.secondary_categories.map((c) => <span key={c} className="badge">{c.replace('_', ' ')}</span>)}
        {incident.source_degraded && <span className="badge degraded" title="Part of this depends on a feed we could not fully see">partly unseen</span>}
        <span className="muted small">{(incident.core_finding_ids ?? []).length || incident.finding_count} finding{((incident.core_finding_ids ?? []).length || incident.finding_count) === 1 ? '' : 's'} · {when(incident.start)} – {when(incident.end)}</span>
      </div>
      <h1 className="story-headline">{incident.headline}</h1>
      {closed > 0 && (
        <p className="part-closed small"><strong>{closed} of {incident.finding_count} findings are closed</strong> by earlier
          decisions; the other {incident.finding_count - closed} are still open. <a href="#/closed">See what was closed and why</a>.</p>
      )}
      <ul className="facts">{incident.facts.map((f, i) => <li key={i}>{f}</li>)}</ul>
      {centres.length > 0 && (
        <p className="small involves">Involves:{' '}
          {centres.map((n, i) => (
            <span key={n}>{i > 0 ? ', ' : ''}<a href={`#/entity/${encodeURIComponent(n)}`}
              title="Everything open about it">{n.slice(n.indexOf(':') + 1)}</a></span>))}
          <span className="muted"> (open one to see everything else open about it)</span></p>
      )}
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

const SHOWN = 6;

/** The first few rows of a table-style result, so the card shows its evidence without a click. */
function PivotTable({ columns, rows, total }: { columns: string[]; rows: AutoPivot['rows']; total: number }) {
  const shown = rows.slice(0, SHOWN);
  return (
    <div className="table-wrap compact">
      <table>
        <thead><tr>{columns.map((c) => <th key={c} className={c === 'value' ? 'num' : ''}>{c.replace(/_/g, ' ')}</th>)}</tr></thead>
        <tbody>
          {shown.map((row, i) => (
            <tr key={i}>{columns.map((c) => (
              <td key={c} className={c === 'value' ? 'num' : ''}>
                {c === 'bucket' ? when(String(row[c])) : c === 'value' && typeof row[c] === 'number' ? num(row[c] as number) : String(row[c] ?? '∅')}
              </td>
            ))}</tr>
          ))}
        </tbody>
      </table>
      {total > shown.length && <p className="muted small">Top {shown.length} of {total} rows.</p>}
    </div>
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
      {!pivot.error && !(pivot.overlay && pivot.overlay.length > 0) && pivot.rows.length > 0 && pivot.spec.view === 'table'
        && <PivotTable columns={pivot.columns} rows={pivot.rows} total={pivot.row_count} />}
      {!pivot.error && pivot.rows.length === 0 && <p className="muted small">No matching events.</p>}
      <button className="link" onClick={onOpen}>{pivot.row_count > SHOWN ? `Show all ${pivot.row_count} rows and refine` : 'Open and refine'}</button>
    </article>
  );
}
