// What a benign decision applies to: ONE set of ticked dimensions (the user, their machine, the department, the server,
// the application...) that drives the wording of every benign outcome. The server works the sentences out afresh for
// whatever is ticked, so the page never guesses. The assistant's recommended combination is ticked to start with.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from './api';
import type { NewNormalDimension, NewNormalEvaluation, NewNormalOptions } from './types';

export interface ScopeState {
  options: NewNormalOptions | null;
  error: string | null;
  dimensions: NewNormalDimension[];
  ticked: string[];
  scope: { column: string; value: string }[];
  window: string;
  level: string;
  days: number[];
  hours: [number, number] | null;
  /** What the ticked combination records, worked out by the server (null until it answers, or when nothing is ticked). */
  result: NewNormalEvaluation | null;
  pending: boolean;
  tick: (column: string, on: boolean) => void;
  preset: (index: number) => void;
  setWindow: (window: string) => void;
  /** Change the level, days or hours: the analyst's own numbers are kept when the ticks change. */
  edit: (change: () => void) => void;
  setLevel: (level: string) => void;
  setDays: (days: number[]) => void;
  setHours: (hours: [number, number] | null) => void;
}

export function useScope(sessionId: string): ScopeState {
  const [options, setOptions] = useState<NewNormalOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ticked, setTicked] = useState<string[]>([]);
  const [window, setWindowName] = useState('all');
  const [level, setLevel] = useState('');
  const [days, setDays] = useState<number[]>([]);
  const [hours, setHours] = useState<[number, number] | null>(null);
  const [custom, setCustom] = useState(false);          // the analyst has typed their own level, days or hours
  const [result, setResult] = useState<NewNormalEvaluation | null>(null);
  const [pending, setPending] = useState(false);
  const touched = useRef(false);                          // the analyst has chosen: the model's advice must not move it
  const latest = useRef(0);

  // Every dimension that can be ticked: what the activity was by, from and against, plus anything a preset names.
  const dimensions = useMemo<NewNormalDimension[]>(() => {
    if (!options) return [];
    const out = [...options.dimensions];
    options.candidates.forEach((c) => c.scope.forEach((item) => {
      if (!out.some((d) => d.column === item.column)) {
        out.push({ column: item.column, name: item.column.replace('_', ' '), value: item.value, share: c.share, values: 1 });
      }
    }));
    return out;
  }, [options]);

  const adopt = (opts: NewNormalOptions, index: number, win?: string) => {
    const c = opts.candidates[index];
    setTicked(c.scope.map((s) => s.column)); setWindowName(win ?? c.window); setCustom(false);
  };

  // The options come back at once (no model call). The engine's own recommendation arrives afterwards and replaces the
  // rule-based one, unless the analyst has already chosen something.
  useEffect(() => {
    let cancelled = false;
    touched.current = false;
    api.newNormal(sessionId, true).then((o) => {
      if (cancelled) return;
      setOptions(o);
      if (o.advice.choice >= 0) adopt(o, o.advice.choice, o.advice.window);
      else if (o.dimensions.length) setTicked([o.dimensions[0].column]);       // nothing suggested: the finding's own entity
      api.newNormal(sessionId).then((full) => {
        if (cancelled) return;
        setOptions((now) => (now ? { ...now, advice: full.advice, engine: full.engine } : full));
        if (!touched.current && full.advice.choice >= 0) adopt(full, full.advice.choice, full.advice.window);
      }).catch(() => undefined);
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; };
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // What the ticked combination records. Without the analyst's own numbers the server supplies the defaults for it (and
  // they replace what is shown); with them, only the sentences and the preview are refreshed.
  const scope = dimensions.filter((d) => ticked.includes(d.column)).map((d) => ({ column: d.column, value: d.value }));
  const key = `${scope.map((s) => `${s.column}=${s.value}`).join(',')}|${window}|${custom ? `${level}|${days}|${hours}` : ''}`;
  useEffect(() => {
    if (scope.length === 0) { setResult(null); setPending(false); return; }
    const mine = ++latest.current;
    setPending(true);
    const timer = setTimeout(() => {
      const own = custom && Number(level) > 0 ? { level: Number(level), weekdays: days.length ? days : null, hours } : null;
      api.newNormalEvaluate(sessionId, scope, window, own).then((r) => {
        if (mine !== latest.current) return;
        setResult(r); setPending(false);
        if (!custom) {
          setLevel(String(r.chosen.level)); setDays(r.chosen.weekdays ?? []);
          setHours(r.chosen.hours ? [r.chosen.hours[0], r.chosen.hours[1]] : null);
        }
      }).catch((e) => { if (mine === latest.current) { setError((e as Error).message); setPending(false); } });
    }, 250);
    return () => clearTimeout(timer);
  }, [key, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    options, error, dimensions, ticked, scope, window, level, days, hours, result, pending, setLevel, setDays, setHours,
    tick: (column, on) => { touched.current = true; setCustom(false); setTicked(on ? [...ticked, column] : ticked.filter((c) => c !== column)); },
    preset: (index) => { if (options) { touched.current = true; adopt(options, index); } },
    setWindow: (w) => { touched.current = true; setCustom(false); setWindowName(w); },
    edit: (change) => { touched.current = true; setCustom(true); change(); },
  };
}
