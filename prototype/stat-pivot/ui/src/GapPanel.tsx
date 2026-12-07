// A data gap on an incident page: an unhealthy period of a feed (silent, low or late), with the feed's own series
// against its learned normal, what that means for what we can see, and the findings it left us unable to judge.
import { BaselineChart } from './charts';
import { num, when } from './format';
import type { GapView, Incident } from './types';

const MEANING: Record<string, string> = {
  silent: 'Nothing arrived. Anything that should have happened in this period is missing from what we can see.',
  low: 'Far fewer events arrived than normal. Counts for this period understate what happened.',
  late: 'Events arrived, but well after they happened. For the period itself the picture was incomplete until they did.',
};

function duration(seconds: number | null): string {
  if (seconds === null) return '-';
  return seconds >= 120 ? `${num(seconds / 60)} min` : `${num(seconds)} s`;
}

export function GapPanel({ incident, gaps }: { incident: Incident; gaps: GapView[] }) {
  if (!gaps.length) return null;
  return (
    <section className="panel gap" aria-label="Data gap">
      <h3>What we could not see</h3>
      {gaps.map((g) => (
        <div key={`${g.feed}-${g.start}`} className="gap-item">
          <p><strong>{g.feed}</strong> <span className={`badge ${g.status}`}>{g.status}</span>{' '}
            {when(g.start)} \u2013 {when(g.end)} ({g.hours} hour{g.hours === 1 ? '' : 's'})</p>
          <p className="muted">{MEANING[g.status]}</p>
          <ul className="facts">
            {g.status === 'late'
              ? <li>Worst delay {duration(g.peak_delay_s)}; normally {duration(g.expected_delay_s)}.</li>
              : <li>{num(g.events)} events arrived; about {num(g.expected_events)} were expected.</li>}
            <li>{g.dependent.count === 0
              ? 'No finding was marked "cannot see" because of it.'
              : `${g.dependent.count} finding${g.dependent.count === 1 ? '' : 's'} marked "cannot see" because of it.`}</li>
          </ul>
          <BaselineChart points={g.series.points} highlight={g.series.highlight}
            label={g.status === 'late' ? 'receipt delay (s)' : 'events per hour'} height={190} />
          {g.dependent.items.length > 0 && (
            <details open>
              <summary>Findings we cannot be sure of ({g.dependent.count})</summary>
              <ul className="small">
                {g.dependent.items.map((f) => (
                  <li key={f.finding_id}><a href={`#/finding/${f.finding_id}`}>{f.entity} {f.action !== '*' ? `\u00b7 ${f.action} ` : ''}\u00b7 {f.measure.replace(/_/g, ' ')}</a>{' '}
                    <span className="muted">{f.kind} {when(f.bucket)}</span></li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ))}
      {incident.source_periods.length > gaps.length && (
        <p className="muted small">{incident.source_periods.length - gaps.length} other unhealthy period(s) on this feed
          overlap this incident; see Source health.</p>
      )}
    </section>
  );
}
