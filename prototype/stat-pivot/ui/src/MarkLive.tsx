// The "mark live" form for a new system: a rationale, the date its statistics start, and what it should send.
import { useState } from 'react';
import { api } from './api';
import type { NewSystem } from './types';

export function MarkLive({ system, onDone }: { system: NewSystem; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [rationale, setRationale] = useState('');
  const [start, setStart] = useState(system.suggested_live_from.slice(0, 10));
  const [expected, setExpected] = useState(system.actions.map((a) => a.action).join(', '));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!open) return <button onClick={() => setOpen(true)}>Mark live…</button>;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const actions = expected.split(',').map((a) => a.trim()).filter(Boolean);
      await api.markLive(system.system, rationale, `${start}T00:00:00`, actions);
      onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="mark-live" onSubmit={submit}>
      <p className="muted small">Declare {system.system} a live, monitored system. Its statistics start on the date
        below, so the ramp-up before it is not mistaken for an anomaly; from then on a missing or new event type
        appears under Data source health. Applies at the next re-trawl.</p>
      <label>Live from<input type="date" value={start} onChange={(e) => setStart(e.target.value)} required /></label>
      <label>Event types it should send (optional, comma separated)
        <input value={expected} onChange={(e) => setExpected(e.target.value)} /></label>
      <label>Why is it live?
        <textarea value={rationale} onChange={(e) => setRationale(e.target.value)} rows={2} required minLength={3}
          placeholder="For example: go-live was on Friday and the ramp-up week is over" /></label>
      {error && <p className="error-text" role="alert">{error}</p>}
      <button type="submit" disabled={busy || rationale.trim().length < 3}>{busy ? 'Saving…' : 'Mark live'}</button>{' '}
      <button type="button" className="secondary" onClick={() => setOpen(false)}>Cancel</button>
    </form>
  );
}
