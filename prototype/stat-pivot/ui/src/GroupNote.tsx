// Shown on an incident that an analyst grouped: who grouped it, what the system would have called it, and the two things
// that can be done to the grouping: rename it, or dissolve it (the findings go back to being grouped automatically).
import { useState } from 'react';
import { api } from './api';
import { when } from './format';
import { go } from './router';
import type { IncidentGroup } from './types';

export function GroupNote({ group, onChanged }: { group: IncidentGroup; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(group.title ?? '');
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    try {
      await api.renameGroup(group.group_id, title.trim() || null);
      setEditing(false);
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const dissolve = async () => {
    if (!window.confirm('Put these findings back to being grouped automatically? Nothing is closed or lost.')) return;
    try {
      const gone = await api.ungroup(group.group_id);
      go(gone.incident_ids.length === 1 ? { name: 'incident', incidentId: gone.incident_ids[0], step: null, focus: null }
        : { name: 'overview' });
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <aside className="group-note small" aria-label="Grouped by an analyst">
      <span className="badge source">grouped by {group.user}</span>{' '}
      <span className="muted">{when(group.created)} · {group.present === group.members
        ? `${group.members} finding${group.members === 1 ? '' : 's'}`
        : `${group.present} of the ${group.members} findings grouped are still findings`}</span>
      {group.title && <span className="muted"> · the system's own headline would be "{group.auto_headline}"</span>}{' '}
      {editing ? (
        <>
          <input value={title} maxLength={200} placeholder={group.auto_headline} aria-label="Name for the incident"
            onChange={(e) => setTitle(e.target.value)} />{' '}
          <button type="button" onClick={save}>Save name</button>{' '}
          <button type="button" className="link" onClick={() => setEditing(false)}>cancel</button>
        </>
      ) : (
        <>
          <button type="button" className="link" onClick={() => setEditing(true)}>Rename</button>{' '}
          <button type="button" className="link" onClick={dissolve}>Ungroup</button>
        </>
      )}
      {error && <span className="error-text"> {error}</span>}
    </aside>
  );
}
