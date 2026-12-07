// New systems: applications first seen recently, profiled for review. Until one is declared live its events are
// held out of the statistics (it raises no findings and does not disturb its feed's baseline).
import { useEffect, useState } from 'react';
import { api } from './api';
import { num, when } from './format';
import { MarkLive } from './MarkLive';
import type { NewSystem } from './types';

function DailyBars({ system }: { system: NewSystem }) {
  const top = Math.max(...system.daily.map((d) => d.events), 1);
  return (
    <div className="daily-bars" role="img" aria-label={`Events per day for ${system.system}`}>
      {system.daily.map((d) => (
        <span key={d.day} title={`${d.day.slice(0, 10)}: ${num(d.events)} events, ${num(d.users)} users`}
          style={{ height: `${Math.max((d.events / top) * 100, 3)}%` }} />
      ))}
    </div>
  );
}

function SystemCard({ system, onChange, page = false }: { system: NewSystem; onChange: () => void; page?: boolean }) {
  const live = system.status === 'live';
  return (
    <article className={`panel new-system ${live ? 'live' : ''}`}>
      <header className="panel-head">
        {page ? <h1>{system.system}</h1> : <h2><a href={`#/new-systems/${encodeURIComponent(system.system)}`}>{system.system}</a></h2>}
        <span className={`badge ${live ? 'source' : 'late'}`}>{live ? `live from ${when(system.live_from)}` : 'new'}</span>
        {system.held_back && <span className="badge">held out of the statistics</span>}
      </header>
      <p className="muted small">First seen {when(system.first_seen)} on {system.feeds.join(', ')} · {num(system.events)} events
        (about {num(system.per_day)} a day) · {num(system.users)} users · {system.device_count} device{system.device_count === 1 ? '' : 's'}
        {system.devices.length ? ` (${system.devices.slice(0, 3).join(', ')})` : ''}</p>
      <div className="new-system-grid">
        <div>
          <h3>What it sends</h3>
          <table>
            <thead><tr><th>Action</th><th>Events</th><th>Share</th><th>Users</th><th>First seen</th></tr></thead>
            <tbody>
              {system.actions.map((a) => (
                <tr key={a.action}><td>{a.action}</td><td>{num(a.events)}</td><td>{(a.share * 100).toFixed(0)}%</td>
                  <td>{num(a.users)}</td><td>{when(a.first_seen)}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">Event types: {system.type_ids.map((t) => `${t.type_id} (${num(t.events)})`).join(', ')}
            {system.object_types.length ? ` · Objects: ${system.object_types.map((o) => `${o.object_type} (${num(o.distinct_objects)})`).join(', ')}` : ''}</p>
        </div>
        <div>
          <h3>Per day</h3>
          <DailyBars system={system} />
          <p className="muted small">{system.history_days} day{system.history_days === 1 ? '' : 's'} of history</p>
        </div>
      </div>
      {system.notes.length > 0 && <ul className="notes">{system.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
      <details>
        <summary>Latest events</summary>
        <table>
          <thead><tr><th>Time</th><th>User</th><th>Action</th><th>Type</th><th>Object</th><th>Device</th></tr></thead>
          <tbody>
            {system.sample.map((s, i) => (
              <tr key={i}><td>{when(s.time)}</td><td>{s.user ?? '-'}</td><td>{s.action}</td><td>{s.type_id}</td>
                <td>{s.object_type ?? ''} {s.object_name ?? ''}</td><td>{s.device}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
      {!live && system.held_back && <MarkLive system={system} onDone={onChange} />}
    </article>
  );
}

/** One new system on a page of its own: the whole profile and the declare-live form. */
export function NewSystemPage({ system }: { system: string }) {
  const [found, setFound] = useState<NewSystem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = () => api.newSystem(system).then(setFound).catch((e) => setError((e as Error).message));
  useEffect(() => { setFound(null); setError(null); load(); }, [system]); // eslint-disable-line react-hooks/exhaustive-deps
  const retrawl = async () => {
    try { await api.retrawl(); setMessage('Re-trawled with the current declarations.'); await load(); } catch (e) { setError((e as Error).message); }
  };
  return (
    <section>
      <a href="#/" className="link">← Overview</a>{' '}
      <a href="#/new-systems" className="link">All new systems</a>
      {error && <p className="error-text" role="alert">{error}</p>}
      {!found && !error && <p className="muted">Loading…</p>}
      {message && <p role="status">{message}</p>}
      {found && (
        <>
          <SystemCard page system={found} onChange={() => { setMessage('Saved. It takes effect at the next re-trawl.'); load(); }} />
          <p><button className="secondary" onClick={retrawl}>Re-trawl now</button>{' '}
            <a href={`#/graph/${encodeURIComponent(`system:${found.system}`)}`}>See what it is connected to →</a></p>
        </>
      )}
    </section>
  );
}

export function NewSystems() {
  const [systems, setSystems] = useState<NewSystem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.newSystems().then(setSystems).catch((e) => setError((e as Error).message));
  useEffect(() => { load(); }, []);
  const retrawl = async () => {
    setBusy(true);
    try {
      await api.retrawl();
      setMessage('Re-trawled with the current declarations.');
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const changed = () => { setMessage('Saved. It takes effect at the next re-trawl.'); load(); };
  return (
    <section>
      <header className="list-head">
        <h1>New systems</h1>
        <button className="secondary" onClick={retrawl} disabled={busy}>{busy ? 'Trawling…' : 'Re-trawl now'}</button>
      </header>
      <p className="muted">Applications that first appeared recently. With no history there is nothing to compare them
        against, so until you declare one live it is held out of the statistics: it raises no findings and does not
        disturb its feed. Security sources are listed but never held back.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {systems === null && !error && <p className="muted">Loading…</p>}
      {systems?.length === 0 && <p className="muted">No system has appeared recently.</p>}
      {systems?.map((s) => <SystemCard key={s.system} system={s} onChange={changed} />)}
    </section>
  );
}

