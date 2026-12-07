// What pops up when the pointer rests on a node that has rules recorded (the green dashed ring): each rule in words,
// the reason the analyst gave, and a link to its page. It stays open while the pointer is on the node or on it, so the
// links can be clicked.
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import type { EntityRule } from './types';

export interface HoverAt { id: string; kind: string; name: string; x: number; y: number }

export function RulesHover({ at, onEnter, onLeave }: { at: HoverAt; onEnter: () => void; onLeave: () => void }) {
  const [rules, setRules] = useState<EntityRule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setRules(null);
    setError(null);
    api.entity(at.kind, at.name).then((p) => setRules(p.rules ?? [])).catch((e) => setError((e as Error).message));
  }, [at.id, at.kind, at.name]);

  return (
    <div className="rules-hover" role="dialog" aria-label={`Rules recorded for ${at.name}`}
      style={{ left: at.x, top: at.y }} onPointerEnter={onEnter} onPointerLeave={onLeave}>
      <strong>{at.name}</strong>
      <span className="muted small"> · {rules ? `${rules.length} rule${rules.length === 1 ? '' : 's'} recorded` : 'loading…'}</span>
      {error && <p className="error-text small">{error}</p>}
      <ul>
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
