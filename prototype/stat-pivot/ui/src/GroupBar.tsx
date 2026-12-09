// What can be done with the findings ticked on an entity page. For now: treat them as one incident, with a name. Grouping
// records no decision and closes nothing; it changes which findings are looked at together. It is exact and survives a
// re-trawl, and it can be dissolved from the incident's page.
import { useState } from 'react';
import { api } from './api';
import { go } from './router';

export function GroupBar({ picked, total, nameHint, moving, onDeal, onSelectAll, onClear }: {
  picked: string[];
  /** Groups an analyst made earlier that some ticked findings are in: grouping again takes them out of those. */
  moving: { title: string; ticked: number; of: number }[];
  /** Every finding that could be ticked (the open ones about the entity or in its incidents; not the context). */
  total: number;
  /** The headline of the first ticked finding's incident, offered as the starting name. */
  nameHint: string;
  onSelectAll: () => void;
  onClear: () => void;
  /** Deal with the ticked findings in one decision (closing exactly these). */
  onDeal: () => void;
}) {
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (picked.length === 0) {
    return (
      <div className="group-bar idle">
        <span className="muted small">Tick findings to deal with them together.</span>{' '}
        <button type="button" className="link" onClick={onSelectAll}>Tick all {total} open</button>
      </div>
    );
  }
  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await api.groupFindings(picked, title.trim() || null);
      go({ name: 'incident', incidentId: made.incident_id, step: null, focus: null });
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="group-bar" role="region" aria-label="Actions on the ticked findings">
      <strong>{picked.length} finding{picked.length === 1 ? '' : 's'} ticked</strong>
      <button type="button" className="link" onClick={onSelectAll}>all {total}</button>
      <button type="button" className="link" onClick={onClear}>none</button>
      <label>Name it <input value={title} maxLength={200} placeholder={nameHint} aria-label="Name for the incident"
        onChange={(e) => setTitle(e.target.value)} /></label>
      <button type="button" className="secondary" onClick={make} disabled={busy}>
        {busy ? 'Grouping…' : 'Group as one incident'}</button>
      <button type="button" onClick={onDeal} disabled={busy}>Deal with these {picked.length} together…</button>
      <span className="muted small">Grouping closes nothing. Dealing with them records one decision for exactly these;
        what you did not tick stays open.</span>
      {moving.map((m) => (
        <span key={m.title} className="warn small group-move">
          {m.ticked} of these {m.ticked === 1 ? 'is' : 'are'} already in the group "{m.title}"
          {m.ticked < m.of ? `, which keeps its other ${m.of - m.ticked}` : ', which will be removed as it would be left empty'}.
        </span>
      ))}
      {error && <span className="error-text small" role="alert"> {error}</span>}
    </div>
  );
}
