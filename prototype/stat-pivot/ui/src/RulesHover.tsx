// What pops up when the pointer rests on a node that has rules recorded (the green dashed ring): each rule in words,
// the reason the analyst gave, and a link to its page. It stays open while the pointer is on the node or on it, so the
// links can be clicked.
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import type { EntityNote, EntityRule } from './types';

const NOTE_NAME: Record<string, string> = { watch: 'Being watched', source_quality_issue: 'Source-quality problem' };

export interface HoverAt { id: string; kind: string; name: string; x: number; y: number }

export function RulesHover({ at, onEnter, onLeave }: { at: HoverAt; onEnter: () => void; onLeave: () => void }) {
  const [rules, setRules] = useState<EntityRule[] | null>(null);
  const [notes, setNotes] = useState<EntityNote[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setRules(null);
    setError(null);
    api.entity(at.kind, at.name).then((p) => { setRules(p.rules ?? []); setNotes(p.notes ?? []); }).catch((e) => setError((e as Error).message));
  }, [at.id, at.kind, at.name]);

  return (
    <div className="rules-hover" role="dialog" aria-label={`Rules recorded for ${at.name}`}
      style={{ left: at.x, top: at.y }} onPointerEnter={onEnter} onPointerLeave={onLeave}>
      <strong>{at.name}</strong>
      <span className="muted small"> · {rules ? `${rules.length} rule${rules.length === 1 ? '' : 's'} recorded` : 'loading…'}</span>
      {error && <p className="error-text small">{error}</p>}
      {notes.length > 0 && <span className="muted small"> · {notes.length} note{notes.length === 1 ? '' : 's'}</span>}
      <ul>
        {notes.map((n) => (
          <li key={n.annotation_id} className="note">
            <strong>{NOTE_NAME[n.label] ?? n.label}</strong>
            <span className="why">{n.note ?? 'No reason recorded.'}</span>
            <span className="muted small">{n.user}, {when(n.created)}{n.incident_id && <> · <a href={`#/incident/${n.incident_id}`}>incident</a></>}</span>
          </li>
        ))}
        {rules?.map((r) => (
          <li key={r.rule_id}>
            <a href={`#/rules/${r.rule_id}`}>{r.summary}</a>
            <span className="why">{r.reason ?? 'No reason recorded.'}</span>
            <span className="muted small">{r.user}, {when(r.created)}{r.incident_id && <> · <a href={`#/incident/${r.incident_id}`}>incident</a></>}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
